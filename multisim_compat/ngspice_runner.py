"""Analog metrics extraction, requirement checking, and offline ngspice simulation runner."""

from __future__ import annotations

import math
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import numpy as np

from .environment import Environment


def compute_ac_metrics(
    freqs_hz: Sequence[float],
    vout_mag: Sequence[float],
    vin_mag: Optional[Sequence[float]] = None,
    vout_phase_deg: Optional[Sequence[float]] = None,
) -> dict[str, Any]:
    """Compute passband gain, -3 dB cutoffs, and rolloff slope from AC sweep vectors."""
    freqs = np.asarray(freqs_hz, dtype=float)
    vout = np.asarray(vout_mag, dtype=float)
    if vin_mag is not None and len(vin_mag) == len(vout):
        vin = np.where(np.asarray(vin_mag, dtype=float) == 0.0, 1.0, np.asarray(vin_mag, dtype=float))
        gain = vout / vin
    else:
        gain = vout
    gain_db = 20.0 * np.log10(np.maximum(np.abs(gain), 1e-15))
    peak_idx = int(np.argmax(gain_db))
    peak_gain = float(gain[peak_idx])
    peak_db = float(gain_db[peak_idx])
    dc_gain = float(gain[0])
    dc_db = float(gain_db[0])

    # Midband at ~1kHz if present
    idx_1k = int(np.argmin(np.abs(freqs - 1000.0)))
    gain_1k = float(gain[idx_1k])
    gain_1k_db = float(gain_db[idx_1k])
    phase_1k = float(vout_phase_deg[idx_1k]) if vout_phase_deg is not None and len(vout_phase_deg) == len(freqs) else None

    target_db = peak_db - 3.0103
    f_low_3db: Optional[float] = None
    f_high_3db: Optional[float] = None

    # Search upward from peak for -3 dB high cutoff
    for i in range(peak_idx, len(freqs) - 1):
        if gain_db[i] >= target_db >= gain_db[i + 1]:
            denom = gain_db[i] - gain_db[i + 1]
            frac = (gain_db[i] - target_db) / denom if abs(denom) > 1e-12 else 0.0
            f_high_3db = float(10.0 ** (math.log10(freqs[i]) + frac * (math.log10(freqs[i + 1]) - math.log10(freqs[i]))))
            break

    # Search downward from peak for -3 dB low cutoff
    for i in range(peak_idx, 0, -1):
        if gain_db[i] >= target_db >= gain_db[i - 1]:
            denom = gain_db[i] - gain_db[i - 1]
            frac = (gain_db[i] - target_db) / denom if abs(denom) > 1e-12 else 0.0
            f_low_3db = float(10.0 ** (math.log10(freqs[i]) - frac * (math.log10(freqs[i]) - math.log10(freqs[i - 1]))))
            break

    # Estimate high-frequency rolloff slope in the active stopband (2*fc..20*fc if available)
    rolloff_db_per_dec: Optional[float] = None
    if len(freqs) >= 4 and freqs[-1] > freqs[-2] > 0:
        if f_high_3db is not None and freqs[-1] >= f_high_3db * 4.0:
            f1 = f_high_3db * 2.0
            f2 = min(freqs[-1], f_high_3db * 15.0)
            i1 = int(np.argmin(np.abs(freqs - f1)))
            i2 = int(np.argmin(np.abs(freqs - f2)))
        else:
            f_top = freqs[-1]
            i1 = int(np.argmin(np.abs(freqs - f_top / 10.0)))
            i2 = len(freqs) - 1
        if i2 > i1 and freqs[i2] > freqs[i1]:
            decs = math.log10(freqs[i2] / freqs[i1])
            if decs >= 0.3:
                rolloff_db_per_dec = float((gain_db[i2] - gain_db[i1]) / decs)

    return {
        "n_points": int(len(freqs)),
        "f_min_hz": float(freqs[0]),
        "f_max_hz": float(freqs[-1]),
        "dc_gain": dc_gain,
        "dc_gain_db": dc_db,
        "peak_gain": peak_gain,
        "peak_gain_db": peak_db,
        "peak_freq_hz": float(freqs[peak_idx]),
        "gain_1khz": gain_1k,
        "gain_1khz_db": gain_1k_db,
        "phase_1khz_deg": phase_1k,
        "f_low_3db_hz": f_low_3db,
        "f_high_3db_hz": f_high_3db,
        "rolloff_db_per_dec": rolloff_db_per_dec,
        "gain_db_series": [float(x) for x in gain_db],
    }


def compute_tran_metrics(
    times_s: Sequence[float],
    values: Sequence[float],
    steady_fraction: float = 0.5,
    vcc: Optional[float] = None,
    vee: float = 0.0,
) -> dict[str, Any]:
    """Compute Vpp, DC mean, frequency, THD (harmonics 2..5), and rail margin."""
    t = np.asarray(times_s, dtype=float)
    y = np.asarray(values, dtype=float)
    n = len(t)
    if n < 8:
        raise ValueError("Need at least 8 transient samples")
    start_idx = int(max(0, min(n - 8, round(n * (1.0 - steady_fraction)))))
    ts = t[start_idx:]
    ys = y[start_idx:]

    y_min = float(np.min(ys))
    y_max = float(np.max(ys))
    vpp = y_max - y_min
    dc_mean = float(np.mean(ys))
    v_rms_ac = float(np.sqrt(np.mean((ys - dc_mean) ** 2)))

    # Uniformly resample steady window for clean FFT & frequency/THD estimate
    n_fft = min(4096, max(256, len(ts)))
    tu = np.linspace(ts[0], ts[-1], n_fft)
    yu = np.interp(tu, ts, ys) - np.mean(np.interp(tu, ts, ys))
    dt = float((tu[-1] - tu[0]) / (n_fft - 1))

    freq_hz: Optional[float] = None
    thd_percent: Optional[float] = None
    if dt > 0 and vpp > 1e-9:
        win = np.hanning(n_fft)
        spec = np.abs(np.fft.rfft(yu * win))
        spec[0] = 0.0
        freqs = np.fft.rfftfreq(n_fft, d=dt)
        k_fund = int(np.argmax(spec))
        if k_fund > 0 and spec[k_fund] > 0:
            freq_hz = float(freqs[k_fund])
            harm_sq = 0.0
            for h in range(2, 6):
                target_f = freq_hz * h
                if target_f >= freqs[-1]:
                    break
                idx_h = int(np.argmin(np.abs(freqs - target_f)))
                lo = max(k_fund + 3, idx_h - 1)
                hi = min(len(spec), idx_h + 2)
                if lo < hi:
                    harm_sq += float(np.max(spec[lo:hi]) ** 2)
            thd_percent = float(100.0 * math.sqrt(harm_sq) / spec[k_fund])

    metrics: dict[str, Any] = {
        "samples_total": n,
        "samples_steady": int(len(ys)),
        "v_min": y_min,
        "v_max": y_max,
        "vpp": vpp,
        "dc_mean": dc_mean,
        "vrms_ac": v_rms_ac,
        "freq_hz": freq_hz,
        "thd_percent": thd_percent,
    }
    if vcc is not None:
        metrics["min_margin_to_vcc_v"] = float(vcc - y_max)
        metrics["min_margin_to_vee_v"] = float(y_min - vee)
    return metrics


def check_requirements(
    measured: Mapping[str, Any],
    requirements: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Evaluate declarative pass/fail requirements against measured flat/nested dict."""
    checks: list[dict[str, Any]] = []
    all_passed = True

    def resolve_metric(key: str) -> Any:
        cur: Any = measured
        for part in key.split("."):
            if isinstance(cur, Mapping) and part in cur:
                cur = cur[part]
            else:
                return None
        return cur

    for req in requirements:
        rid = str(req.get("id") or req.get("metric"))
        metric_key = str(req["metric"])
        op = str(req["operator"]).lower()
        actual = resolve_metric(metric_key)
        passed = False
        reason = ""
        if actual is None or not isinstance(actual, (int, float)) or not math.isfinite(float(actual)):
            passed = False
            reason = f"metric '{metric_key}' unavailable"
        else:
            val = float(actual)
            if op in ("at_least", "min", ">="):
                target = float(req["target"])
                passed = val >= target
            elif op in ("at_most", "max", "<="):
                target = float(req["target"])
                passed = val <= target
            elif op == "between":
                lo, hi = float(req["min"]), float(req["max"])
                passed = lo <= val <= hi
            elif op == "approximately":
                target = float(req["target"])
                tol_pct = float(req.get("tolerance_percent", 5.0))
                abs_tol = float(req.get("tolerance_abs", 0.0))
                allowed = max(abs(target) * (tol_pct / 100.0), abs_tol)
                passed = abs(val - target) <= allowed
            else:
                reason = f"unsupported operator '{op}'"
        if not passed:
            all_passed = False
        checks.append(
            {
                "id": rid,
                "metric": metric_key,
                "operator": op,
                "actual": actual,
                "passed": passed,
                **({} if not reason else {"reason": reason}),
                **{k: req[k] for k in ("target", "min", "max", "tolerance_percent", "tolerance_abs") if k in req},
            }
        )

    return {
        "status": "pass" if all_passed else "fail",
        "passed": all_passed,
        "checks": checks,
    }


def _parse_wrdata(path: Path) -> np.ndarray:
    rows: list[list[float]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s or s.startswith(("#", "*")):
            continue
        parts = s.split()
        try:
            rows.append([float(p) for p in parts])
        except ValueError:
            continue
    return np.asarray(rows, dtype=float) if rows else np.empty((0, 0), dtype=float)


_BUILTIN_SPICE_MODELS = {
    "2N3904": (
        ".MODEL 2N3904 NPN(Is=6.734f Xti=3 Eg=1.11 Vaf=74.03 Bf=416.4 Ne=1.259 "
        "Ise=6.734f Ikf=66.78m Xtb=1.5 Br=.7371 Nc=2 Isc=0 Ikr=0 Rc=1 "
        "Cjc=3.638p Mjc=.3085 Vjc=.75 Fc=.5 Cje=4.493p Mje=.2593 Vje=.75 "
        "Tr=239.5n Tf=301.2p Itf=.4 Vtf=4 Xtf=2 Rb=10)"
    ),
    "2N3906": (
        ".MODEL 2N3906 PNP(Is=1.41f Xti=3 Eg=1.11 Vaf=18.7 Bf=180.7 Ne=1.5 "
        "Ise=0 Ikf=80m Xtb=1.5 Br=4.977 Nc=2 Isc=0 Ikr=0 Rc=2.5 "
        "Cjc=9.728p Mjc=.5776 Vjc=.75 Fc=.5 Cje=8.063p Mje=.3677 Vje=.75 "
        "Tr=33.42n Tf=179.3p Itf=.4 Vtf=4 Xtf=2 Rb=10)"
    ),
    "D1N4001GP": ".MODEL D1N4001GP D(IS=6.698e-7 RS=0.04255 N=2.412 CJO=1.949e-11 VJ=0.3905 TT=4.933e-6 M=0.3576 BV=50 IBV=5.177m)",
    "OPAMP5": (
        ".SUBCKT OPAMP5 inp inn vp vn out\n"
        "Rin inp inn 10MEG\n"
        "Egain int 0 inp inn 1e5\n"
        "Rpole int out 100\n"
        "Cpole out 0 1.59e-10\n"
        ".ENDS OPAMP5"
    ),
    "LM324AJ": (
        ".SUBCKT LM324AJ 1 2 50 99 28\n"
        "IOS 2 1 5N\nR1 1 3 500K\nR2 3 2 500K\nI1 99 4 100U\nR3 5 50 517\nR4 6 50 517\n"
        "Q1 5 2 4 QX\nQ2 6 7 4 QX\nC4 5 6 128.27P\nI2 99 50 75U\n"
        "EOS 7 1 POLY(1) 16 49 2E-3 1\nR8 99 49 60K\nR9 49 50 60K\n"
        "V2 99 8 1.63\nD1 9 8 DX\nD2 10 9 DX\nV3 10 50 .635\n"
        "EH 99 98 99 49 1\nG1 98 9 POLY(1) 5 6 0 9.8772E-4 0 .3459\nR5 98 9 101.2433MEG\nC3 98 9 200P\n"
        "G3 98 15 9 49 1E-6\nR12 98 15 1MEG\nC5 98 15 7.9577E-14\n"
        "G4 98 16 3 49 5.6234E-8\nL2 98 17 15.9M\nR13 17 16 1K\n"
        "F6 50 99 POLY(1) V6 300U 1\nE1 99 23 99 15 1\n"
        "R16 24 23 17.5\nD5 26 24 DX\nV6 26 22 .63V\nR17 23 25 17.5\nD6 25 27 DX\nV7 22 27 .63V\n"
        "V5 22 21 0.27V\nD4 21 15 DX\nV4 20 22 0.27V\nD3 15 20 DX\n"
        "L3 22 28 500P\nRL3 22 28 100K\n"
        ".MODEL DX D(IS=1E-15)\n.MODEL QX PNP(BF=1.111E3)\n"
        ".ENDS LM324AJ"
    ),
}


def _strip_end(netlist_text: str) -> str:
    out_lines = []
    for line in netlist_text.splitlines():
        stripped = line.strip()
        low_line = stripped.lower()
        if low_line == ".end":
            continue
        if low_line.startswith((".op", ".ac ", ".tran ", ".dc ", ".print ", ".plot ")):
            continue
        parts = stripped.split()
        if parts:
            p0 = parts[0].upper()
            if len(parts) == 8 and p0.startswith("XSC") and parts[-1].upper() in {"OSC", "OSCILLOSCOPE", "XSC"}:
                continue
            if len(parts) >= 5 and p0.startswith("XFG") and parts[4].upper() in {"FGEN", "FUNCTION_GENERATOR", "XFG"}:
                continue
        out_lines.append(line)
    body = "\n".join(out_lines)
    low = body.lower()
    inject: list[str] = []
    for token, card in _BUILTIN_SPICE_MODELS.items():
        if re.search(rf"\b{re.escape(token)}\b", body, re.I):
            if f".model {token.lower()}" not in low and f".subckt {token.lower()}" not in low:
                inject.append(card)
    if inject:
        body = body + "\n" + "\n".join(inject)
    return body


def run_ngspice_analyses(
    netlist_text: str,
    analyses: Sequence[str] = ("op",),
    op_nodes: Sequence[str] = (),
    ac_spec: Optional[Mapping[str, Any]] = None,
    tran_spec: Optional[Mapping[str, Any]] = None,
    env: Optional[Environment] = None,
) -> dict[str, Any]:
    """Run batch ngspice OP/AC/TRAN via .control wrdata and return structured metrics."""
    env = env or Environment.discover()
    if env.ngspice_exe is None or not env.ngspice_exe.is_file():
        raise FileNotFoundError("ngspice_con.exe not found; fallback to Multisim 14.3 COM")

    body = _strip_end(netlist_text)
    ac_spec = dict(ac_spec or {})
    tran_spec = dict(tran_spec or {})

    results: dict[str, Any] = {"engine": "ngspice", "ngspice_exe": str(env.ngspice_exe)}
    with tempfile.TemporaryDirectory(prefix="ngspice_run_") as tmp_dir:
        tmp = Path(tmp_dir)
        ctrl_lines = ["* Auto-generated control script", ".control", "set filetype=ascii"]

        op_file = tmp / "op.txt"
        ac_file = tmp / "ac.txt"
        tran_file = tmp / "tran.txt"

        if "op" in analyses:
            ctrl_lines.append("op")
            ctrl_lines.append(f"print all > {op_file.as_posix()}")

        if "ac" in analyses:
            ppd = int(ac_spec.get("points_per_decade", 40))
            f_start = float(ac_spec.get("start_hz", 10.0))
            f_stop = float(ac_spec.get("stop_hz", 1e5))
            v_out = str(ac_spec.get("out_node", "out"))
            v_in = ac_spec.get("in_node")
            ctrl_lines.append(f"ac dec {ppd} {f_start} {f_stop}")
            if v_in:
                ctrl_lines.append(f"wrdata {ac_file.as_posix()} vm({v_out}) vp({v_out}) vm({v_in})")
            else:
                ctrl_lines.append(f"wrdata {ac_file.as_posix()} vm({v_out}) vp({v_out})")

        if "tran" in analyses:
            duration = float(tran_spec.get("duration", 0.005))
            tstep = float(tran_spec.get("tstep", duration / 500.0))
            tmax = float(tran_spec.get("tmax", duration / 500.0))
            uic = " uic" if tran_spec.get("uic") else ""
            t_out = str(tran_spec.get("out_node", "out"))
            t_in = tran_spec.get("in_node")
            ctrl_lines.append(f"tran {tstep:g} {duration:g} 0 {tmax:g}{uic}")
            if t_in:
                ctrl_lines.append(f"wrdata {tran_file.as_posix()} v({t_out}) v({t_in})")
            else:
                ctrl_lines.append(f"wrdata {tran_file.as_posix()} v({t_out})")

        ctrl_lines.extend(["quit 0", ".endc", ".end", ""])
        cir_path = tmp / "run.cir"
        cir_path.write_text(body + "\n" + "\n".join(ctrl_lines), encoding="utf-8")

        proc = subprocess.run(
            [str(env.ngspice_exe), "-b", str(cir_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        results["returncode"] = proc.returncode
        log_tail = (proc.stdout + "\n" + proc.stderr).strip()
        if proc.returncode != 0 or "Simulation interrupted" in log_tail or "singular matrix" in log_tail.lower():
            results["error"] = log_tail[-1500:]
            return results

        if "op" in analyses and op_file.is_file():
            node_voltages: dict[str, float] = {}
            for line in op_file.read_text(encoding="utf-8", errors="replace").splitlines():
                m = re.match(r"^\s*(?:v\(([^)]+)\)|([^\s=]+))\s*=\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*$", line, re.I)
                if m:
                    key = (m.group(1) or m.group(2)).strip()
                    node_voltages[key] = float(m.group(3))
            if op_nodes:
                filtered = {k: v for k, v in node_voltages.items() if k.lower() in {n.lower() for n in op_nodes}}
                if filtered:
                    node_voltages.update(filtered)
            results["op"] = {"nodes": node_voltages}

        if "ac" in analyses and ac_file.is_file():
            arr = _parse_wrdata(ac_file)
            if arr.shape[0] > 0 and arr.shape[1] >= 4:
                # wrdata format per vector: freq val ... (pairs of x, y)
                freqs = arr[:, 0].tolist()
                vm_out = arr[:, 1].tolist()
                vp_rad = arr[:, 3]
                vp_deg = np.degrees(np.unwrap(vp_rad)).tolist()
                vm_in = arr[:, 5].tolist() if arr.shape[1] >= 6 else None
                metrics = compute_ac_metrics(freqs, vm_out, vm_in, vp_deg)
                results["ac"] = {
                    **metrics,
                    "freqs_hz": freqs,
                    "vout_mag": vm_out,
                    "vout_phase_deg": vp_deg,
                    **({"vin_mag": vm_in} if vm_in is not None else {}),
                }

        if "tran" in analyses and tran_file.is_file():
            arr = _parse_wrdata(tran_file)
            if arr.shape[0] > 0 and arr.shape[1] >= 2:
                times = arr[:, 0].tolist()
                vout_t = arr[:, 1].tolist()
                vin_t = arr[:, 3].tolist() if arr.shape[1] >= 4 else None
                metrics = compute_tran_metrics(
                    times,
                    vout_t,
                    steady_fraction=float(tran_spec.get("steady_fraction", 0.5)),
                    vcc=tran_spec.get("vcc"),
                )
                results["tran"] = {
                    **metrics,
                    "times_s": times,
                    "vout": vout_t,
                    **({"vin": vin_t} if vin_t is not None else {}),
                }
    return results
