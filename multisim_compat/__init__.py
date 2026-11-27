"""Version-adaptive compatibility layer for NI Multisim analog circuit automation."""

from .bootstrap import bootstrap_user_multisim
from .clean_schematic import build_clean_schematic
from .database_index import PartsLibrary, build_index
from .environment import Environment, apply_runtime_env
from .ms14_builder import build_clean_ms14, build_ms14, inspect_ms14
from .ngspice_runner import (
    check_requirements,
    compute_ac_metrics,
    compute_tran_metrics,
    run_ngspice_analyses,
)
from .plot_svg import render_bode_svg, render_waveform_svg
from .session143 import MultisimSession, Session143, write_csv_columns

evaluate_spec = check_requirements
plot_bode_svg = render_bode_svg
plot_waveform_svg = render_waveform_svg

__all__ = [
    "Environment",
    "apply_runtime_env",
    "bootstrap_user_multisim",
    "PartsLibrary",
    "build_index",
    "build_ms14",
    "build_clean_ms14",
    "build_clean_schematic",
    "inspect_ms14",
    "MultisimSession",
    "Session143",
    "write_csv_columns",
    "run_ngspice_analyses",
    "compute_ac_metrics",
    "compute_tran_metrics",
    "check_requirements",
    "evaluate_spec",
    "render_bode_svg",
    "render_waveform_svg",
    "plot_bode_svg",
    "plot_waveform_svg",
]
