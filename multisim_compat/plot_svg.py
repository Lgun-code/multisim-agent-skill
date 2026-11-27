"""Zero-dependency pure Python SVG plotters for Bode diagrams and time-domain waveforms."""

from __future__ import annotations

import html
import math
from pathlib import Path
from typing import Iterable, Mapping, Optional, Sequence


_PALETTE = ["#2563eb", "#dc2626", "#16a34a", "#9333ea", "#ea580c", "#0891b2"]


def _nice_bounds(values: Sequence[float], pad_ratio: float = 0.08) -> tuple[float, float]:
    finite = [v for v in values if math.isfinite(v)]
    if not finite:
        return -1.0, 1.0
    lo, hi = min(finite), max(finite)
    if abs(hi - lo) < 1e-12:
        delta = max(abs(lo) * 0.1, 1.0)
        return lo - delta, hi + delta
    pad = (hi - lo) * pad_ratio
    return lo - pad, hi + pad


def _fmt_eng(val: float, unit: str = "") -> str:
    if val == 0:
        return f"0{unit}"
    a = abs(val)
    for scale, prefix in ((1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n")):
        if a >= scale * 0.999:
            return f"{val / scale:.3g}{prefix}{unit}"
    return f"{val:.2e}{unit}"


def render_bode_svg(
    freqs_hz: Sequence[float],
    mag_db: Sequence[float],
    phase_deg: Optional[Sequence[float]],
    out_path: Path | str,
    title: str = "AC Frequency Response (Bode)",
    fc_hz: Optional[float] = None,
) -> str:
    """Render Bode magnitude (dB) and optional phase (deg) plot as crisp SVG."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    pairs = [
        (f, m, phase_deg[i] if phase_deg is not None and i < len(phase_deg) else None)
        for i, (f, m) in enumerate(zip(freqs_hz, mag_db))
        if f > 0 and math.isfinite(f) and math.isfinite(m)
    ]
    if not pairs:
        raise ValueError("No valid frequency points for Bode SVG")

    has_phase = any(p[2] is not None and math.isfinite(p[2]) for p in pairs)
    W, H = 860, 560 if has_phase else 340
    left, right, top = 74, 30, 48
    pw = W - left - right
    mag_top, mag_h = top, 210
    ph_top, ph_h = 305, 195

    f_min, f_max = min(p[0] for p in pairs), max(p[0] for p in pairs)
    lf_min, lf_max = math.log10(f_min), math.log10(f_max)
    if lf_max <= lf_min:
        lf_max = lf_min + 1.0

    def x_map(f: float) -> float:
        return left + ((math.log10(f) - lf_min) / (lf_max - lf_min)) * pw

    m_lo, m_hi = _nice_bounds([p[1] for p in pairs])

    def ym_map(m: float) -> float:
        return mag_top + mag_h - ((m - m_lo) / (m_hi - m_lo)) * mag_h

    lines: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{W/2:.1f}" y="26" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-size="16" font-weight="bold" fill="#111827">{html.escape(title)}</text>',
    ]

    # Decade vertical grid lines
    d_start = math.floor(lf_min)
    d_end = math.ceil(lf_max)
    for d in range(d_start, d_end + 1):
        f_tick = 10.0 ** d
        if f_min * 0.999 <= f_tick <= f_max * 1.001:
            x = x_map(f_tick)
            lines.append(f'<line x1="{x:.1f}" y1="{mag_top}" x2="{x:.1f}" y2="{mag_top+mag_h}" stroke="#e5e7eb" stroke-width="1"/>')
            if has_phase:
                lines.append(f'<line x1="{x:.1f}" y1="{ph_top}" x2="{x:.1f}" y2="{ph_top+ph_h}" stroke="#e5e7eb" stroke-width="1"/>')
                lines.append(f'<text x="{x:.1f}" y="{ph_top+ph_h+18}" text-anchor="middle" font-family="Segoe UI, Arial" font-size="11" fill="#4b5563">{_fmt_eng(f_tick, "Hz")}</text>')
            else:
                lines.append(f'<text x="{x:.1f}" y="{mag_top+mag_h+18}" text-anchor="middle" font-family="Segoe UI, Arial" font-size="11" fill="#4b5563">{_fmt_eng(f_tick, "Hz")}</text>')

    # Magnitude grid & frame
    for k in range(5):
        v = m_lo + (m_hi - m_lo) * (k / 4.0)
        y = ym_map(v)
        lines.append(f'<line x1="{left}" y1="{y:.1f}" x2="{left+pw}" y2="{y:.1f}" stroke="#e5e7eb" stroke-width="1"/>')
        lines.append(f'<text x="{left-8}" y="{y+4:.1f}" text-anchor="end" font-family="Segoe UI, Arial" font-size="11" fill="#4b5563">{v:.1f}</text>')
    lines.append(f'<rect x="{left}" y="{mag_top}" width="{pw}" height="{mag_h}" fill="none" stroke="#9ca3af" stroke-width="1.2"/>')
    lines.append(f'<text x="18" y="{mag_top+mag_h/2:.1f}" text-anchor="middle" transform="rotate(-90 18 {mag_top+mag_h/2:.1f})" font-family="Segoe UI, Arial" font-size="12" fill="#1f2937">Magnitude (dB)</text>')

    pts = " ".join(f"{x_map(p[0]):.2f},{ym_map(p[1]):.2f}" for p in pairs)
    lines.append(f'<polyline fill="none" stroke="#2563eb" stroke-width="2.2" points="{pts}"/>')

    if fc_hz is not None and f_min <= fc_hz <= f_max:
        xfc = x_map(fc_hz)
        lines.append(f'<line x1="{xfc:.1f}" y1="{mag_top}" x2="{xfc:.1f}" y2="{mag_top+mag_h}" stroke="#dc2626" stroke-dasharray="5,4" stroke-width="1.5"/>')
        lines.append(f'<text x="{min(xfc+6, left+pw-90):.1f}" y="{mag_top+16}" font-family="Segoe UI, Arial" font-size="11" font-weight="bold" fill="#dc2626">fc={_fmt_eng(fc_hz, "Hz")}</text>')

    if has_phase:
        p_vals = [p[2] for p in pairs if p[2] is not None]
        p_lo, p_hi = _nice_bounds(p_vals)

        def yp_map(ph: float) -> float:
            return ph_top + ph_h - ((ph - p_lo) / (p_hi - p_lo)) * ph_h

        for k in range(5):
            v = p_lo + (p_hi - p_lo) * (k / 4.0)
            y = yp_map(v)
            lines.append(f'<line x1="{left}" y1="{y:.1f}" x2="{left+pw}" y2="{y:.1f}" stroke="#e5e7eb" stroke-width="1"/>')
            lines.append(f'<text x="{left-8}" y="{y+4:.1f}" text-anchor="end" font-family="Segoe UI, Arial" font-size="11" fill="#4b5563">{v:.0f}</text>')
        lines.append(f'<rect x="{left}" y="{ph_top}" width="{pw}" height="{ph_h}" fill="none" stroke="#9ca3af" stroke-width="1.2"/>')
        lines.append(f'<text x="18" y="{ph_top+ph_h/2:.1f}" text-anchor="middle" transform="rotate(-90 18 {ph_top+ph_h/2:.1f})" font-family="Segoe UI, Arial" font-size="12" fill="#1f2937">Phase (deg)</text>')
        p_pts = " ".join(f"{x_map(p[0]):.2f},{yp_map(p[2]):.2f}" for p in pairs if p[2] is not None)
        lines.append(f'<polyline fill="none" stroke="#16a34a" stroke-width="2.0" points="{p_pts}"/>')
        lines.append(f'<text x="{left+pw/2:.1f}" y="{H-10}" text-anchor="middle" font-family="Segoe UI, Arial" font-size="12" fill="#1f2937">Frequency</text>')
    else:
        lines.append(f'<text x="{left+pw/2:.1f}" y="{H-10}" text-anchor="middle" font-family="Segoe UI, Arial" font-size="12" fill="#1f2937">Frequency</text>')

    lines.append("</svg>")
    out.write_text("\n".join(lines), encoding="utf-8")
    return str(out)


def render_waveform_svg(
    times_s: Sequence[float],
    series: Mapping[str, Sequence[float]],
    out_path: Path | str,
    title: str = "Transient Waveforms",
    ylabel: str = "Voltage (V)",
) -> str:
    """Render multi-channel transient waveforms as SVG."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not times_s or not series:
        raise ValueError("times_s and series must be non-empty")

    t_min, t_max = min(times_s), max(times_s)
    if t_max <= t_min:
        t_max = t_min + 1e-6

    all_y: list[float] = []
    for vals in series.values():
        all_y.extend(v for v in vals if math.isfinite(v))
    y_lo, y_hi = _nice_bounds(all_y)

    W, H = 860, 420
    left, right, top, bottom = 74, 30, 56, 52
    pw, ph = W - left - right, H - top - bottom

    def x_map(t: float) -> float:
        return left + ((t - t_min) / (t_max - t_min)) * pw

    def y_map(v: float) -> float:
        return top + ph - ((v - y_lo) / (y_hi - y_lo)) * ph

    lines: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{W/2:.1f}" y="24" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-size="16" font-weight="bold" fill="#111827">{html.escape(title)}</text>',
    ]

    for k in range(6):
        t = t_min + (t_max - t_min) * (k / 5.0)
        x = x_map(t)
        lines.append(f'<line x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{top+ph}" stroke="#e5e7eb" stroke-width="1"/>')
        lines.append(f'<text x="{x:.1f}" y="{top+ph+18}" text-anchor="middle" font-family="Segoe UI, Arial" font-size="11" fill="#4b5563">{_fmt_eng(t, "s")}</text>')

    for k in range(5):
        v = y_lo + (y_hi - y_lo) * (k / 4.0)
        y = y_map(v)
        lines.append(f'<line x1="{left}" y1="{y:.1f}" x2="{left+pw}" y2="{y:.1f}" stroke="#e5e7eb" stroke-width="1"/>')
        lines.append(f'<text x="{left-8}" y="{y+4:.1f}" text-anchor="end" font-family="Segoe UI, Arial" font-size="11" fill="#4b5563">{v:.3g}</text>')

    lines.append(f'<rect x="{left}" y="{top}" width="{pw}" height="{ph}" fill="none" stroke="#9ca3af" stroke-width="1.2"/>')
    lines.append(f'<text x="18" y="{top+ph/2:.1f}" text-anchor="middle" transform="rotate(-90 18 {top+ph/2:.1f})" font-family="Segoe UI, Arial" font-size="12" fill="#1f2937">{html.escape(ylabel)}</text>')
    lines.append(f'<text x="{left+pw/2:.1f}" y="{H-10}" text-anchor="middle" font-family="Segoe UI, Arial" font-size="12" fill="#1f2937">Time</text>')

    lx = left + 10
    for idx, (label, vals) in enumerate(series.items()):
        color = _PALETTE[idx % len(_PALETTE)]
        n = min(len(times_s), len(vals))
        step = max(1, n // 1500)
        pts = " ".join(
            f"{x_map(times_s[i]):.2f},{y_map(vals[i]):.2f}"
            for i in range(0, n, step)
            if math.isfinite(vals[i])
        )
        lines.append(f'<polyline fill="none" stroke="{color}" stroke-width="1.8" points="{pts}"/>')
        lines.append(f'<line x1="{lx}" y1="42" x2="{lx+18}" y2="42" stroke="{color}" stroke-width="2.5"/>')
        lines.append(f'<text x="{lx+23}" y="46" font-family="Segoe UI, Arial" font-size="11" fill="#111827">{html.escape(label)}</text>')
        lx += 28 + max(len(label) * 7, 50)

    lines.append("</svg>")
    out.write_text("\n".join(lines), encoding="utf-8")
    return str(out)
