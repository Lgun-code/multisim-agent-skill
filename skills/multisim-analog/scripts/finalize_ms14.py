"""Single-session Multisim build, native COM simulation, waveform export, and acceptance."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "multisim_compat").is_dir() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def _match_probe_output(net: str, probe_map: dict[str, str], available_outputs: list[str]) -> str | None:
    if net in probe_map and probe_map[net] in available_outputs:
        return probe_map[net]
    for k, v in probe_map.items():
        if k.lower() == net.lower() and v in available_outputs:
            return v
    for out in available_outputs:
        if out.lower() in {f"v({net.lower()})", net.lower()}:
            return out
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cir", type=Path, help="Input SPICE netlist to compile into .ms14")
    parser.add_argument("--ms14", type=Path, help="Existing .ms14/.ms13 project to verify in Multisim COM")
    parser.add_argument("--out-dir", type=Path, required=True, help="Clean project delivery directory")
    parser.add_argument("--name", default="circuit", help="Output stem name (e.g. CE_Amplifier)")
    parser.add_argument("--probe-nets", default="in,out", help="Comma-separated net names to attach probes")
    parser.add_argument("--in-net", default="in", help="Input reference net")
    parser.add_argument("--out-net", default="out", help="Primary output net")
    parser.add_argument("--analyses", default="op,ac,tran", help="Comma-separated analyses: op,ac,tran")
    parser.add_argument("--ac-start", type=float, default=10.0)
    parser.add_argument("--ac-stop", type=float, default=100_000.0)
    parser.add_argument("--ac-ppd", type=int, default=40)
    parser.add_argument("--tran-duration", type=float, default=0.005)
    parser.add_argument("--tran-rate", type=float, default=200_000.0)
    parser.add_argument("--tran-samples", type=int, default=1000)
    parser.add_argument("--vcc", type=float, default=None, help="Optional supply voltage for rail margin check")
    parser.add_argument("--spec", type=Path, default=None, help="JSON requirements file")
    parser.add_argument("--layout", type=Path, default=None, help="Optional textbook layout JSON for build_clean_ms14")
    parser.add_argument("--no-schematic-png", action="store_true", help="Skip native schematic PNG export")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing output files")
    args = parser.parse_args()

    if not args.cir and not args.ms14:
        parser.error("Provide --cir or --ms14")

    from multisim_compat import (
        MultisimSession,
        build_clean_ms14,
        build_ms14,
        check_requirements,
        compute_ac_metrics,
        compute_tran_metrics,
        render_bode_svg,
        render_waveform_svg,
        write_csv_columns,
    )

    out_dir = args.out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    ms14_path = out_dir / f"{args.name}.ms14"
    cir_dest = out_dir / f"{args.name}.cir"

    probe_nets = [n.strip() for n in args.probe_nets.split(",") if n.strip()]
    analyses = [a.strip().lower() for a in args.analyses.split(",") if a.strip()]

    build_info: dict[str, Any] = {}
    probe_map: dict[str, str] = {}
    if args.cir:
        cir_text = args.cir.read_text(encoding="utf-8", errors="replace")
        cir_dest.write_text(cir_text, encoding="utf-8")
        if args.layout:
            layout_spec = json.loads(args.layout.read_text(encoding="utf-8"))
            build_info = build_clean_ms14(cir_text, ms14_path, layout_spec=layout_spec, probe_nets=probe_nets, overwrite=args.overwrite or True)
        else:
            build_info = build_ms14(cir_text, ms14_path, probe_nets=probe_nets, overwrite=args.overwrite or True)
        probe_map = dict(build_info.get("probe_map", {}))
    else:
        src_ms14 = args.ms14.expanduser().resolve(strict=True)
        if src_ms14 != ms14_path:
            shutil.copy2(src_ms14, ms14_path)

    acceptance: dict[str, Any] = {
        "name": args.name,
        "ms14": str(ms14_path),
        "cir": str(cir_dest) if cir_dest.is_file() else None,
        "build": {k: build_info[k] for k in ("size", "layout_validation", "probe_map") if k in build_info},
        "analyses_requested": analyses,
    }

    with MultisimSession() as sess:
        acceptance["multisim_connection"] = sess.connection_info
        acceptance["open"] = sess.open(ms14_path)
        native_components = sess.components()
        native_outputs = sess.outputs()
        acceptance["native_components"] = native_components
        acceptance["native_outputs"] = native_outputs

        netlist_out = out_dir / f"{args.name}_native.net"
        try:
            sess.export_netlist(netlist_out)
            acceptance["native_netlist_exported"] = netlist_out.is_file()
        except Exception as exc:
            acceptance["native_netlist_exported"] = False
            acceptance["native_netlist_error"] = str(exc)

        if not args.no_schematic_png:
            png_res = sess.export_image_png(out_dir / f"{args.name}_schematic.png")
            acceptance["schematic_png"] = png_res

        channel_by_net: dict[str, str] = {}
        for net in probe_nets:
            matched = _match_probe_output(net, probe_map, native_outputs)
            if matched:
                channel_by_net[net] = matched
        if not channel_by_net and native_outputs:
            v_outs = [o for o in native_outputs if o.upper().startswith("V(")] or native_outputs
            for idx, out in enumerate(v_outs):
                channel_by_net[probe_nets[idx] if idx < len(probe_nets) else out] = out
        acceptance["channel_map"] = channel_by_net
        selected_outputs = list(dict.fromkeys(channel_by_net.values()))
        if not selected_outputs:
            raise RuntimeError(f"No native simulation outputs available in {ms14_path}")

        in_ch = channel_by_net.get(args.in_net)
        out_ch = channel_by_net.get(args.out_net) or selected_outputs[-1]

        if "op" in analyses:
            op_res = sess.run_op(selected_outputs)
            rev = {v: k for k, v in channel_by_net.items()}
            op_nodes = {rev.get(ch, ch): val for ch, val in op_res["values"].items()}
            acceptance["op"] = {"ready": op_res["ready"], "nodes": op_nodes}

        if "ac" in analyses:
            ac_res = sess.run_ac_sweep(
                selected_outputs,
                start_hz=args.ac_start,
                stop_hz=args.ac_stop,
                points_per_decade=args.ac_ppd,
            )
            ch_out = ac_res["channels"].get(out_ch)
            if ch_out:
                ch_in = ac_res["channels"].get(in_ch) if in_ch else None
                metrics = compute_ac_metrics(
                    ch_out["freqs_hz"],
                    ch_out["mag"],
                    vin_mag=ch_in["mag"] if ch_in else None,
                    vout_phase_deg=ch_out["phase_deg"],
                )
                csv_cols: dict[str, Any] = {
                    "freq_hz": ch_out["freqs_hz"],
                    f"{args.out_net}_mag": ch_out["mag"],
                    f"{args.out_net}_phase_deg": ch_out["phase_deg"],
                    "gain_db": metrics["gain_db_series"],
                }
                if ch_in:
                    csv_cols[f"{args.in_net}_mag"] = ch_in["mag"]
                ac_csv = write_csv_columns(out_dir / f"{args.name}_ac.csv", csv_cols)
                bode_svg = render_bode_svg(
                    ch_out["freqs_hz"],
                    metrics["gain_db_series"],
                    ch_out["phase_deg"],
                    out_dir / f"{args.name}_bode.svg",
                    title=f"{args.name} AC Frequency Response",
                    fc_hz=metrics.get("f_high_3db_hz") or metrics.get("f_low_3db_hz"),
                )
                metrics_clean = {k: v for k, v in metrics.items() if k != "gain_db_series"}
                acceptance["ac"] = {
                    "ready": ac_res["ready"],
                    "csv": Path(ac_csv).name,
                    "bode_svg": Path(bode_svg).name,
                    **metrics_clean,
                }
            else:
                acceptance["ac"] = {"ready": ac_res["ready"], "error": f"Missing output {out_ch}"}

        if "tran" in analyses:
            tr_res = sess.run_transient(
                selected_outputs,
                sample_rate=args.tran_rate,
                num_samples=args.tran_samples,
                duration=args.tran_duration,
            )
            ch_out = tr_res["channels"].get(out_ch)
            if ch_out:
                metrics = compute_tran_metrics(ch_out["times_s"], ch_out["values"], vcc=args.vcc)
                csv_cols = {"time_s": ch_out["times_s"]}
                series: dict[str, list[float]] = {}
                rev = {v: k for k, v in channel_by_net.items()}
                for ch_name, ch_data in tr_res["channels"].items():
                    label = rev.get(ch_name, ch_name)
                    csv_cols[f"V({label})"] = ch_data["values"]
                    series[f"V({label})"] = ch_data["values"]
                tr_csv = write_csv_columns(out_dir / f"{args.name}_tran.csv", csv_cols)
                wave_svg = render_waveform_svg(
                    ch_out["times_s"],
                    series,
                    out_dir / f"{args.name}_waveform.svg",
                    title=f"{args.name} Transient Waveforms",
                )
                acceptance["tran"] = {
                    "ready": tr_res["ready"],
                    "csv": Path(tr_csv).name,
                    "waveform_svg": Path(wave_svg).name,
                    **metrics,
                }
            else:
                acceptance["tran"] = {"ready": tr_res["ready"], "error": f"Missing output {out_ch}"}

    exit_code = 0
    if args.spec:
        spec_data = json.loads(args.spec.read_text(encoding="utf-8"))
        reqs = spec_data.get("requirements", spec_data if isinstance(spec_data, list) else [])
        verdict = check_requirements(acceptance, reqs)
        acceptance["verification"] = verdict
        acceptance["status"] = verdict["status"]
        if not verdict["passed"]:
            exit_code = 1
    else:
        acceptance["status"] = "pass"

    (out_dir / "acceptance.json").write_text(
        json.dumps(acceptance, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    ms_ver = str((acceptance.get("multisim_connection") or {}).get("version") or "Multisim")
    md = [f"# {args.name} — {ms_ver} 原生验收报告", ""]
    md.append(f"- 验收状态：**{acceptance['status'].upper()}**")
    md.append(f"- 工程文件：`{ms14_path.name}`")
    if "op" in acceptance:
        md.append(f"- 静态工作点 (OP)：`{json.dumps(acceptance['op']['nodes'], ensure_ascii=False)}`")
    if "ac" in acceptance:
        ac = acceptance["ac"]
        md.append(
            f"- 交流扫描 (AC)：1 kHz 增益 `{ac.get('gain_1khz', 'N/A'):.4g}` (`{ac.get('gain_1khz_db', 'N/A'):.2f} dB`), "
            f"f_low(-3dB)=`{ac.get('f_low_3db_hz')}`, f_high(-3dB)=`{ac.get('f_high_3db_hz')}`"
        )
    if "tran" in acceptance:
        tr = acceptance["tran"]
        md.append(
            f"- 瞬态波形 (TRAN)：Vpp=`{tr.get('vpp', 0):.4g} V`, f=`{tr.get('freq_hz')}`, THD=`{tr.get('thd_percent')}%`"
        )
    (out_dir / "README.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    compact = {
        "status": acceptance["status"],
        "ms14": acceptance["ms14"],
        "schematic_png": (acceptance.get("schematic_png") or {}).get("is_png"),
        "op": acceptance.get("op"),
        "ac": acceptance.get("ac"),
        "tran": acceptance.get("tran"),
        "verification": acceptance.get("verification"),
    }
    print(json.dumps(compact, ensure_ascii=False, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
