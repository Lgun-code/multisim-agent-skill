"""Sweep a circuit parameter via offline ngspice or native Multisim COM to optimize an analog metric."""

from __future__ import annotations

import argparse
import csv
import json
import math
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "multisim_compat").is_dir() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def _resolve_nested(data: dict[str, Any], key: str) -> Any:
    cur: Any = data
    for part in key.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def _parse_values(args: argparse.Namespace) -> list[str]:
    if args.values:
        return [v.strip() for v in args.values.split(",") if v.strip()]
    if args.start is not None and args.stop is not None and args.steps >= 2:
        step = (args.stop - args.start) / (args.steps - 1)
        return [f"{args.start + i * step:g}" for i in range(args.steps)]
    raise ValueError("Provide either --values v1,v2,... or --start/--stop/--steps")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cir", type=Path, help="Template .cir with {{PARAM}} placeholder (ngspice mode)")
    parser.add_argument("--ms14", type=Path, help="Existing .ms14/.ms13 file (COM RLC sweep mode)")
    parser.add_argument("--param", required=True, help="Placeholder name (in .cir) or RLC refdes (in schematic)")
    parser.add_argument("--values", help="Comma-separated candidate values, e.g. 1k,2.2k,4.7k or 1000,2200")
    parser.add_argument("--start", type=float, default=None)
    parser.add_argument("--stop", type=float, default=None)
    parser.add_argument("--steps", type=int, default=5)
    parser.add_argument("--analyses", default="op,ac")
    parser.add_argument("--in-node", default="in")
    parser.add_argument("--out-node", default="out")
    parser.add_argument("--ac-start", type=float, default=10.0)
    parser.add_argument("--ac-stop", type=float, default=100_000.0)
    parser.add_argument("--metric", required=True, help="Dotted metric path, e.g. ac.f_high_3db_hz or op.nodes.vc")
    parser.add_argument("--target", type=float, required=True, help="Target numeric value to minimize |actual - target|")
    parser.add_argument("--out-dir", type=Path, default=None)
    args = parser.parse_args()

    from multisim_compat import MultisimSession, compute_ac_metrics, run_ngspice_analyses

    candidates = _parse_values(args)
    rows: list[dict[str, Any]] = []

    if args.cir:
        tmpl = args.cir.read_text(encoding="utf-8", errors="replace")
        token = "{{" + args.param + "}}"
        if token not in tmpl:
            raise ValueError(f"Placeholder {token} not found in {args.cir}")
        analyses = [a.strip().lower() for a in args.analyses.split(",") if a.strip()]
        for cand in candidates:
            cir_text = tmpl.replace(token, cand)
            res = run_ngspice_analyses(
                cir_text,
                analyses=analyses,
                ac_spec={
                    "start_hz": args.ac_start,
                    "stop_hz": args.ac_stop,
                    "points_per_decade": 40,
                    "out_node": args.out_node,
                    "in_node": args.in_node,
                },
            )
            actual = _resolve_nested(res, args.metric)
            err = abs(float(actual) - args.target) if isinstance(actual, (int, float)) and math.isfinite(actual) else None
            rel = (err / abs(args.target)) if (err is not None and abs(args.target) > 1e-15) else err
            rows.append({"param_value": cand, "actual": actual, "abs_error": err, "rel_error": rel})
    elif args.ms14:
        with tempfile.TemporaryDirectory(prefix="ms_sweep_") as tmp_dir:
            copy_proj = Path(tmp_dir) / args.ms14.name
            shutil.copy2(args.ms14, copy_proj)
            with MultisimSession() as sess:
                sess.open(copy_proj)
                outputs = sess.outputs()
                out_ch = next((o for o in outputs if args.out_node.lower() in o.lower()), outputs[-1] if outputs else None)
                if out_ch is None:
                    raise RuntimeError(f"No simulation outputs found in {args.ms14}")
                for cand in candidates:
                    sess.set_rlc(args.param, float(cand))
                    if args.metric.startswith("ac."):
                        ac_raw = sess.run_ac_sweep([out_ch], start_hz=args.ac_start, stop_hz=args.ac_stop, points_per_decade=30)
                        ch = ac_raw["channels"][out_ch]
                        metrics = {"ac": compute_ac_metrics(ch["freqs_hz"], ch["mag"], vout_phase_deg=ch["phase_deg"])}
                    else:
                        op_raw = sess.run_op([out_ch])
                        metrics = {"op": {"nodes": {args.out_node: op_raw["values"].get(out_ch)}}}
                    actual = _resolve_nested(metrics, args.metric)
                    err = abs(float(actual) - args.target) if isinstance(actual, (int, float)) and math.isfinite(actual) else None
                    rel = (err / abs(args.target)) if (err is not None and abs(args.target) > 1e-15) else err
                    rows.append({"param_value": cand, "actual": actual, "abs_error": err, "rel_error": rel})
    else:
        raise ValueError("Provide either --cir or --ms14")

    valid = [r for r in rows if r["abs_error"] is not None]
    best = min(valid, key=lambda r: r["abs_error"]) if valid else None

    if args.out_dir:
        out_dir = args.out_dir.expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        csv_path = out_dir / "sweep.csv"
        with csv_path.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=["param_value", "actual", "abs_error", "rel_error"])
            w.writeheader()
            w.writerows(rows)

    result = {
        "status": "ok" if best is not None else "failed",
        "param": args.param,
        "metric": args.metric,
        "target": args.target,
        "best": best,
        "candidates": rows,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if best is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
