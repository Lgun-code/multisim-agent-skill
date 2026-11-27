"""Build and inspect native Multisim 14.3 .ms14 schematics using local-pack + ewd/ewe."""

from __future__ import annotations

import shutil
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional, Sequence

from .environment import Environment, apply_runtime_env


def _strip_asc(val: str) -> str:
    return val[4:] if val.startswith("&ASC") else val


def build_ms14(
    netlist_text: str,
    output_ms14: Path | str,
    probe_nets: Optional[Sequence[str]] = None,
    overwrite: bool = True,
    component_positions: Optional[dict[str, Any]] = None,
    component_orientations: Optional[dict[str, str]] = None,
    min_sheet_size: Optional[tuple[float, float]] = None,
    keep_xml: bool = False,
) -> dict[str, Any]:
    """Compile SPICE netlist to XML via multisim_mcp and encode to .ms14 via ewe.js."""
    env = apply_runtime_env()
    from multisim_mcp.multisim_client import Ms14Codec
    from multisim_mcp.schematic_builder import build_schematic

    out_ms14 = Path(output_ms14).expanduser().resolve()
    if out_ms14.suffix.lower() != ".ms14":
        raise ValueError(f"Expected .ms14 path: {out_ms14}")
    if out_ms14.exists() and not overwrite:
        raise FileExistsError(f"Refusing to overwrite existing .ms14: {out_ms14}")
    out_ms14.parent.mkdir(parents=True, exist_ok=True)

    xml_path = out_ms14.with_suffix(".ms14.xml")
    build_res = build_schematic(
        netlist_text,
        xml_path,
        probe_nets=list(probe_nets or []),
        component_positions=component_positions,
        min_sheet_size=min_sheet_size,
        component_orientations=component_orientations,
    )
    if build_res.get("unsupported"):
        raise ValueError(f"Unsupported netlist lines: {build_res['unsupported']}")

    codec_res = Ms14Codec().encode(str(xml_path), str(out_ms14))
    if not keep_xml:
        xml_path.unlink(missing_ok=True)

    probes = build_res.get("probes", [])
    probe_map = {str(p.get("net")): str(p.get("voltage_output") or p.get("probe_output")) for p in probes if p.get("net")}
    return {
        "ms14": str(out_ms14),
        "size": codec_res.get("size", out_ms14.stat().st_size),
        "layout_validation": build_res.get("layout_validation", {}),
        "probes": probes,
        "probe_map": probe_map,
        "components": build_res.get("components", []),
        "template_dir": str(env.local_pack_dir),
    }


def build_clean_ms14(
    netlist_text: str,
    output_ms14: Path | str,
    layout_spec: dict[str, Any],
    probe_nets: Optional[Sequence[str]] = None,
    overwrite: bool = True,
    keep_xml: bool = False,
) -> dict[str, Any]:
    """Compile SPICE netlist using textbook-clean bus/T layout_spec and encode to .ms14."""
    env = apply_runtime_env()
    from multisim_mcp.multisim_client import Ms14Codec
    from .clean_schematic import build_clean_schematic

    out_ms14 = Path(output_ms14).expanduser().resolve()
    if out_ms14.suffix.lower() != ".ms14":
        raise ValueError(f"Expected .ms14 path: {out_ms14}")
    if out_ms14.exists() and not overwrite:
        raise FileExistsError(f"Refusing to overwrite existing .ms14: {out_ms14}")
    out_ms14.parent.mkdir(parents=True, exist_ok=True)

    xml_path = out_ms14.with_suffix(".ms14.xml")
    build_res = build_clean_schematic(
        netlist_text,
        xml_path,
        layout_spec=layout_spec,
        probe_nets=probe_nets,
    )
    codec_res = Ms14Codec().encode(str(xml_path), str(out_ms14))
    if not keep_xml:
        xml_path.unlink(missing_ok=True)

    probes = build_res.get("probes", [])
    probe_map = {str(p.get("net")): str(p.get("voltage_output") or p.get("probe_output")) for p in probes if p.get("net")}
    return {
        "ms14": str(out_ms14),
        "size": codec_res.get("size", out_ms14.stat().st_size),
        "layout_validation": build_res.get("layout_validation", {}),
        "probes": probes,
        "probe_map": probe_map,
        "components": build_res.get("components", []),
        "template_dir": str(env.local_pack_dir),
    }


def inspect_ms14(ms14_path: Path | str, decode_xml: bool = True) -> dict[str, Any]:
    """Read-only inspection of .ms14 magic header and optional decoded component summary."""
    path = Path(ms14_path).expanduser().resolve(strict=True)
    header = path.read_bytes()[:32]
    magic_ascii = "".join(chr(b) if 32 <= b <= 126 else "." for b in header)
    info: dict[str, Any] = {
        "path": str(path),
        "size": path.stat().st_size,
        "magic_ascii": magic_ascii,
        "valid_header": magic_ascii.startswith("MSMCompressedElectronicsWorkbenc"),
    }
    if not decode_xml:
        return info

    env = apply_runtime_env()
    if env.ewd_js is None or env.node_exe is None:
        info["xml_decoded"] = False
        return info

    from multisim_mcp.multisim_client import Ms14Codec

    with tempfile.TemporaryDirectory(prefix="ms14_inspect_") as tmp_dir:
        copy_p = Path(tmp_dir) / path.name
        shutil.copy2(path, copy_p)
        dec = Ms14Codec().decode(str(copy_p))
        xml_p = Path(dec["xml"])
        raw = xml_p.read_bytes().replace(b"\x00", b"").decode("utf-8", errors="replace")
        root = ET.fromstring(raw)
        comps: list[dict[str, str]] = []
        for comp in root.iter("CiComponent"):
            if comp.get("Class") != "CiComponent":
                continue
            ref = _strip_asc(comp.get("LocalName", ""))
            strings = []
            for cs in comp.iter("CiaCollString"):
                vals = [_strip_asc(s.get("Value", "")) for s in cs.findall("./strings/Item")]
                if len(vals) >= 4:
                    strings = vals
                    break
            comps.append(
                {
                    "ref": ref,
                    "family": strings[0] if len(strings) > 0 else "",
                    "part": strings[1] if len(strings) > 1 else "",
                    "model": strings[3] if len(strings) > 3 else "",
                }
            )
        info["xml_decoded"] = True
        info["component_count"] = len(comps)
        info["components"] = comps
    return info
