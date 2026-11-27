"""Offline ngspice pre-verification and analog metrics evaluation."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "multisim_compat").is_dir() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def _compact_summary(res: dict) -> dict:
    out: dict = {"engine": res.get("engine"), "returncode": res.get("returncode")}
    if res.get("error"):
        out["error"] = res["error"]
    if "op" in res:
        out["op"] = res["op"]
    if "ac" in res:
        ac = dict(res["ac"])
        for k in ("freqs_hz", "vout_mag", "vout_phase_deg", "vin_mag", "gain_db_series"):
            ac.pop(k, None)
        out["ac"] = ac
    if "tran" in res:
        tr = dict(res["tran"])
        for k in ("times_s", "vout", "vin"):
            tr.pop(k, None)
        out["tran"] = tr
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cir", type=Path, required=True, help="Input SPICE .cir netlist")
    parser.add_argument("--analyses", default="op,ac", help="Comma-separated analyses: op,ac,tran")
    parser.add_argument("--in-node", default="in", help="Input node name for gain reference")
    parser.add_argument("--out-node", default="out", help="Output node name")
    parser.add_argument("--ac-start", type=float, default=10.0)
    parser.add_argument("--ac-stop", type=float, default=100_000.0)
    parser.add_argument("--ac-ppd", type=int, default=40)
    parser.add_argument("--tran-duration", type=float, default=0.005)
    parser.add_argument("--tran-tstep", type=float, default=None)
    parser.add_argument("--tran-uic", action="store_true")
    parser.add_argument("--vcc", type=float, default=None, help="Supply voltage for rail margin check")
    parser.add_argument("--spec", type=Path, default=None, help="Optional JSON requirements file")
    parser.add_argument("--out-dir", type=Path, default=None, help="Directory to write SVG plots and precheck.json")
    args = parser.parse_args()

    from multisim_compat import check_requirements, render_bode_svg, render_waveform_svg, run_ngspice_analyses

    netlist_text = args.cir.read_text(encoding="utf-8", errors="replace")
    analyses = [a.strip().lower() for a in args.analyses.split(",") if a.strip()]
    ac_spec = {
        "start_hz": args.ac_start,
        "stop_hz": args.ac_stop,
        "points_per_decade": args.ac_ppd,
        "out_node": args.out_node,
        "in_node": args.in_node,
    }
    tran_spec = {
        "duration": args.tran_duration,
        "tstep": args.tran_tstep or (args.tran_duration / 600.0),
        "tmax": args.tran_tstep or (args.tran_duration / 600.0),
        "uic": args.tran_uic,
        "out_node": args.out_node,
        "in_node": args.in_node,
        "vcc": args.vcc,
    }

    res = run_ngspice_analyses(
        netlist_text,
        analyses=analyses,
        ac_spec=ac_spec,
        tran_spec=tran_spec,
    )
    summary = _compact_summary(res)

    if args.out_dir:
        out_dir = args.out_dir.expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        plots: dict[str, str] = {}
        if "ac" in res and res["ac"].get("freqs_hz"):
            ac = res["ac"]
            plots["bode_svg"] = render_bode_svg(
                ac["freqs_hz"],
                ac["gain_db_series"],
                ac.get("vout_phase_deg"),
                out_dir / "precheck_bode.svg",
                title=f"Precheck Bode ({args.cir.stem})",
                fc_hz=ac.get("f_high_3db_hz") or ac.get("f_low_3db_hz"),
            )
        if "tran" in res and res["tran"].get("times_s"):
            tr = res["tran"]
            series = {f"V({args.out_node})": tr["vout"]}
            if tr.get("vin"):
                series[f"V({args.in_node})"] = tr["vin"]
            plots["waveform_svg"] = render_waveform_svg(
                tr["times_s"],
                series,
                out_dir / "precheck_waveform.svg",
                title=f"Precheck Transient ({args.cir.stem})",
            )
        summary["plots"] = plots

    exit_code = 0
    if res.get("error"):
        summary["status"] = "error"
        exit_code = 1
    elif args.spec:
        spec_data = json.loads(args.spec.read_text(encoding="utf-8"))
        reqs = spec_data.get("requirements", spec_data if isinstance(spec_data, list) else [])
        verdict = check_requirements(summary, reqs)
        summary["verification"] = verdict
        summary["status"] = verdict["status"]
        if not verdict["passed"]:
            exit_code = 1
    else:
        summary["status"] = "ok"

    if args.out_dir:
        (args.out_dir.expanduser().resolve() / "precheck.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
