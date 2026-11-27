"""Safe 32-bit COM Automation session wrapper for NI Multisim."""

from __future__ import annotations

import csv
import math
import os
import struct
import subprocess
import time
from pathlib import Path
from typing import Any, Optional, Sequence

from .environment import Environment, apply_runtime_env


def _multisim_pids() -> set[int]:
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq Multisim.exe", "/FO", "CSV", "/NH"],
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        pids: set[int] = set()
        for line in out.splitlines():
            parts = [p.strip('"') for p in line.split(",")]
            if len(parts) >= 2 and parts[0].lower() == "multisim.exe" and parts[1].isdigit():
                pids.add(int(parts[1]))
        return pids
    except Exception:
        return set()


class MultisimSession:
    """Context-managed Multisim COM automation session (requires 32-bit Python)."""

    def __init__(self, env: Optional[Environment] = None) -> None:
        if struct.calcsize("P") * 8 != 32:
            raise RuntimeError("MultisimSession requires 32-bit Python (.venv32/Scripts/python.exe)")
        self.env = env or apply_runtime_env()
        from multisim_mcp.multisim_client import MultisimClient

        self._client = MultisimClient()
        self.connection_info: dict[str, Any] = {}
        self._pids_before: set[int] = set()

    def __enter__(self) -> "MultisimSession":
        self._pids_before = _multisim_pids()
        self.connection_info = self._client.connect()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        try:
            self._client.disconnect()
        except Exception:
            pass
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            spawned = _multisim_pids() - self._pids_before
            if not spawned:
                break
            time.sleep(0.2)
        for pid in sorted(_multisim_pids() - self._pids_before):
            try:
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=5)
            except Exception:
                pass

    def open(self, ms14_path: Path | str) -> dict[str, Any]:
        return self._client.open_circuit(str(Path(ms14_path).expanduser().resolve()))

    def save_as(self, out_path: Path | str) -> str:
        return self._client.save_circuit(str(Path(out_path).expanduser().resolve()))

    def components(self) -> list[str]:
        return self._client.enum_components(0)

    def inputs(self) -> list[str]:
        return self._client.enum_inputs(0)

    def outputs(self) -> list[str]:
        return self._client.enum_outputs(0)

    def get_rlc(self, ref: str) -> float:
        return float(self._client.get_rlc_value(ref)["value"])

    def set_rlc(self, ref: str, value: float) -> float:
        return float(self._client.set_rlc_value(ref, value)["value"])

    def export_netlist(self, out_path: Path | str) -> str:
        target = Path(out_path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        self._client.report_netlist(str(target), False, 0)
        return str(target)

    def export_bom(self, out_path: Path | str) -> str:
        target = Path(out_path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        self._client.report_bom(str(target), False, 0)
        return str(target)

    def export_image_png(self, out_path: Path | str) -> dict[str, Any]:
        target = Path(out_path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        self._client.get_circuit_image(str(target), 0)
        sig = target.read_bytes()[:8] if target.is_file() else b""
        is_png = sig == b"\x89PNG\r\n\x1a\n"
        return {"path": str(target), "exists": target.is_file(), "is_png": is_png, "size": target.stat().st_size if target.is_file() else 0}

    def run_op(self, output_names: Sequence[str], timeout: float = 30.0) -> dict[str, Any]:
        res = self._client.run_dc_operating_point(list(output_names), timeout=timeout)
        values: dict[str, Optional[float]] = {}
        if len(output_names) == 1:
            rows = res.get("rows") or []
            values[output_names[0]] = float(rows[1][0]) if len(rows) >= 2 and rows[1] else None
        else:
            per = res.get("results", {})
            for name in output_names:
                rows = (per.get(name) or {}).get("rows") or []
                values[name] = float(rows[1][0]) if len(rows) >= 2 and rows[1] else None
        return {"ready": bool(res.get("ready")), "values": values, "raw": res}

    def run_ac_sweep(
        self,
        output_names: Sequence[str],
        start_hz: float = 10.0,
        stop_hz: float = 100_000.0,
        points_per_decade: int = 40,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        res = self._client.run_ac_sweep(
            list(output_names),
            sweep_type=0,
            num_points=int(points_per_decade),
            start_frequency=float(start_hz),
            stop_frequency=float(stop_hz),
            timeout=timeout,
            max_points=20000,
        )
        channels: dict[str, dict[str, list[float]]] = {}
        items = {output_names[0]: res} if len(output_names) == 1 else res.get("results", {})
        for name, item in items.items():
            rows = item.get("rows") or []
            if len(rows) >= 3:
                freqs = [float(x) for x in rows[0]]
                reals = [float(x) for x in rows[1]]
                imags = [float(x) for x in rows[2]]
                mags = [math.hypot(r, im) for r, im in zip(reals, imags)]
                phases = [math.degrees(math.atan2(im, r)) for r, im in zip(reals, imags)]
                channels[name] = {
                    "freqs_hz": freqs,
                    "real": reals,
                    "imag": imags,
                    "mag": mags,
                    "phase_deg": phases,
                }
        return {"ready": bool(res.get("ready")), "channels": channels, "raw": res}

    def run_transient(
        self,
        output_names: Sequence[str],
        sample_rate: float = 100_000.0,
        num_samples: int = 1000,
        duration: float = 0.01,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        res = self._client.run_transient_outputs(
            list(output_names),
            sample_rate=float(sample_rate),
            num_samples=int(num_samples),
            duration=float(duration),
            timeout=timeout,
            max_points=max(2000, int(num_samples)),
        )
        channels: dict[str, dict[str, list[float]]] = {}
        items = {output_names[0]: res} if len(output_names) == 1 else res.get("results", {})
        for name, item in items.items():
            rows = item.get("rows") or []
            if len(rows) >= 2:
                channels[name] = {
                    "times_s": [float(x) for x in rows[0]],
                    "values": [float(x) for x in rows[1]],
                }
        return {"ready": bool(res.get("ready")), "channels": channels, "raw": res}


def write_csv_columns(out_csv: Path | str, columns: dict[str, Sequence[float]]) -> str:
    target = Path(out_csv).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    headers = list(columns.keys())
    n = min((len(v) for v in columns.values()), default=0)
    with target.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(headers)
        for i in range(n):
            writer.writerow([columns[h][i] for h in headers])
    return str(target)


Session143 = MultisimSession
