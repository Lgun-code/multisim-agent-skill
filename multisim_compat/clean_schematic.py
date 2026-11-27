"""Textbook-clean Multisim XML schematic builder with pin-aligned placement,
multi-local GROUND symbols, and deterministic orthogonal bus/T routing.

Builds on multisim_mcp.schematic_builder primitives without modifying upstream.
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional, Sequence

from .environment import apply_runtime_env


_EXTENDED_ORIENTATIONS: dict[str, dict[str, str]] = {
    "native": {"M00": "1", "M01": "0", "M10": "0", "M11": "1"},
    "vertical": {"M00": "0", "M01": "1", "M10": "-1", "M11": "0"},
    "vertical-flip": {"M00": "0", "M01": "-1", "M10": "1", "M11": "0"},
    "horizontal-flip": {"M00": "-1", "M01": "0", "M10": "0", "M11": "-1"},
    "mirror-y": {"M00": "1", "M01": "0", "M10": "0", "M11": "-1"},
    "mirror-x": {"M00": "-1", "M01": "0", "M10": "0", "M11": "1"},
}

_ORIENTATION_ALIASES: dict[str, str] = {
    "": "native",
    "native": "native",
    "h": "native",
    "horizontal": "native",
    "0": "native",
    "v": "vertical",
    "vertical": "vertical",
    "90": "vertical",
    "v-flip": "vertical-flip",
    "vertical-flip": "vertical-flip",
    "270": "vertical-flip",
    "h-flip": "horizontal-flip",
    "horizontal-flip": "horizontal-flip",
    "180": "horizontal-flip",
    "mirror-y": "mirror-y",
    "flip-y": "mirror-y",
    "mirror-x": "mirror-x",
    "flip-x": "mirror-x",
}


def _snap9(val: float) -> float:
    return round(val / 9.0) * 9.0


def _apply_orientation(sym: ET.Element, orientation: str) -> dict[str, str]:
    key = _ORIENTATION_ALIASES.get((orientation or "").strip().lower())
    if key is None:
        raise ValueError(f"Unsupported orientation: {orientation!r}")
    mat = _EXTENDED_ORIENTATIONS[key]
    for k, v in mat.items():
        sym.set(f"Transformer-{k}", v)
    return mat


def _counter_transform_labels(
    sym: ET.Element,
    mat: dict[str, str],
    kind: str,
    center_x: float,
    center_y: float,
    orientation: str,
    label_offsets: Optional[dict[str, tuple[float, float]]] = None,
    label_align: Optional[str] = None,
) -> None:
    canon = _ORIENTATION_ALIASES.get((orientation or "").strip().lower(), "native")
    a, b, c, d = (float(mat[k]) for k in ("M00", "M01", "M10", "M11"))
    det = a * d - b * c
    inv_scale = 1.0 / det if abs(det) > 1e-9 else 1.0
    # Row-vector inverse: [[d, -b], [-c, a]] / det
    ia, ib, ic, id_ = d * inv_scale, -b * inv_scale, -c * inv_scale, a * inv_scale

    side_labels = kind in {"R", "L", "C", "D", "POT"} and canon in {"vertical", "vertical-flip"}
    is_transformed = canon != "native"

    for tag, default_off in (("CIITSymTextCompName", -9.0), ("CIITSymTextCompValue", 9.0)):
        label = sym.find("./Objects/Item/" + tag)
        if label is None:
            continue
        if is_transformed or (label_offsets and tag in label_offsets):
            if label_offsets and tag in label_offsets:
                wx, wy = center_x + label_offsets[tag][0], center_y + label_offsets[tag][1]
            elif side_labels:
                wx, wy = center_x + 18.0, center_y + default_off
            else:
                wx, wy = center_x, center_y + (-27.0 if default_off < 0 else 27.0)
            # Row-vector: [lx, ly] = [wx, wy] * M^{-1}
            lx = wx * ia + wy * ic
            ly = wx * ib + wy * id_
            for k, val in {"M00": ia, "M01": ib, "M10": ic, "M11": id_, "M20": lx, "M21": ly}.items():
                label.set(f"Transformer-{k}", f"{val:g}")
            if label_align is not None:
                label.set("HorizontalAlign", str(label_align))
            elif side_labels or (label_offsets and tag in label_offsets):
                label.set("HorizontalAlign", "0" if (not label_offsets or label_offsets[tag][0] >= 0) else "2")

    # Counter-mirror internal pin text for mirror-y / mirror-x / horizontal-flip so pin numbers/names stay upright
    if canon in {"mirror-y", "mirror-x", "horizontal-flip"}:
        for ptag in ("CIITPinSymTextCompName", "CIITPinSymTextCompNumber"):
            for ptext in sym.iter(ptag):
                ptext.set("Transformer-M00", f"{ia:g}")
                ptext.set("Transformer-M01", f"{ib:g}")
                ptext.set("Transformer-M10", f"{ic:g}")
                ptext.set("Transformer-M11", f"{id_:g}")


def _ortho_path(
    p1: tuple[float, float],
    p2: tuple[float, float],
    elbow: str = "hv",
    via_x: Optional[float] = None,
    via_y: Optional[float] = None,
) -> list[tuple[float, float]]:
    x1, y1 = p1
    x2, y2 = p2
    if abs(x1 - x2) < 1e-6 and abs(y1 - y2) < 1e-6:
        return [(x1, y1), (x2, y2)]
    if abs(x1 - x2) < 1e-6 or abs(y1 - y2) < 1e-6:
        return [(x1, y1), (x2, y2)]
    if via_x is not None:
        return [(x1, y1), (via_x, y1), (via_x, y2), (x2, y2)]
    if via_y is not None:
        return [(x1, y1), (x1, via_y), (x2, via_y), (x2, y2)]
    if elbow == "vh":
        return [(x1, y1), (x1, y2), (x2, y2)]
    if elbow == "mid_x":
        mx = _snap9((x1 + x2) / 2.0)
        return [(x1, y1), (mx, y1), (mx, y2), (x2, y2)]
    if elbow == "mid_y":
        my = _snap9((y1 + y2) / 2.0)
        return [(x1, y1), (x1, my), (x2, my), (x2, y2)]
    return [(x1, y1), (x2, y1), (x2, y2)]


def _simplify_path(pts: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for x, y in pts:
        if out and abs(out[-1][0] - x) < 1e-6 and abs(out[-1][1] - y) < 1e-6:
            continue
        out.append((x, y))
        while len(out) >= 3:
            (x0, y0), (x1, y1), (x2, y2) = out[-3], out[-2], out[-1]
            if (abs(x0 - x1) < 1e-6 and abs(x1 - x2) < 1e-6) or (abs(y0 - y1) < 1e-6 and abs(y1 - y2) < 1e-6):
                out.pop(-2)
            else:
                break
    return out


def build_clean_schematic(
    netlist_text: str,
    output_xml: str | Path,
    layout_spec: dict[str, Any],
    probe_nets: Optional[Sequence[str]] = None,
) -> dict[str, Any]:
    """Compile a SPICE netlist to Multisim XML using explicit textbook layout_spec."""
    apply_runtime_env()
    from multisim_mcp.layout_validation import validate_schematic_geometry
    from multisim_mcp.native_xml import write_native_xml
    from multisim_mcp.schematic_builder import (
        COMPONENT_DEFINITIONS,
        NATIVE_MODEL_CARRIERS,
        NATIVE_OPAMP_MODELS,
        ComponentSpec,
        IdAllocator,
        _add_component_refdes_map,
        _add_placeholder,
        _add_probes,
        _add_virtual_instrument_state,
        _apply_native_model_card,
        _asc,
        _bind_component_native_model,
        _bind_port_native_model,
        _clear,
        _configure_component_semantics,
        _deepcopy,
        _find_main_diagram,
        _link_symbol_connector,
        _link_symbol_port,
        _load_template,
        _make_external_pin,
        _make_junction_pins,
        _normalize_net,
        _remap_subtree,
        _rename_bound_model,
        _set_component_value,
        _set_symbol_labels,
        _symbol_pin_info,
        _template_available,
        _wire_item,
        parse_netlist,
        parse_spice_value,
        voltage_pin_order,
        voltage_source_stem,
    )

    parsed = parse_netlist(netlist_text)
    if parsed.unsupported:
        raise ValueError(f"Unsupported netlist lines: {parsed.unsupported}")

    root = _load_template("minimal.ms14.xml")
    for el in root.iter():
        if "User" in el.attrib:
            el.set("User", _asc("multisim-compat"))
        if "OwnerName" in el.attrib:
            el.set("OwnerName", _asc("multisim-compat"))

    diagram, composite, elements, circuit_item = _find_main_diagram(root)
    objects = composite.find("./Objects")
    refs = composite.find("./ReferencedComponents")
    circuit = circuit_item.find("./CiCircuit")
    models = next(root.iter("Models"), None)
    _clear(objects)
    _clear(refs)
    for child in list(elements):
        if child is not circuit_item:
            elements.remove(child)
    elements.remove(circuit_item)
    _clear(circuit.find("./Nodes"))
    _clear(circuit.find("./Components"))

    ids = IdAllocator()
    _remap_subtree(circuit_item, ids)

    comp_layout = layout_spec.get("components", {})
    split_ground = bool(layout_spec.get("split_ground", True))
    routes_spec = layout_spec.get("routes", {})
    probe_anchors = layout_spec.get("probe_anchors", {})

    specs = list(parsed.components)
    # If not splitting ground, attach single GND spec
    if parsed.grounded and not split_ground:
        specs.append(ComponentSpec(kind="GND", refdes="0", nodes=["0"]))

    model_refs: set[str] = set()
    native_models: dict[str, ET.Element] = {}
    native_model_cache: dict[str, ET.Element] = {}
    model_sequence: dict[tuple[str, str], int] = {}
    port_model_sequence: dict[tuple[str, str], int] = {}
    node_records: dict[str, dict[str, Any]] = {}
    connections: dict[str, list[dict[str, Any]]] = {}
    component_items: list[ET.Element] = []
    port_items: list[ET.Element] = []
    net_wires: dict[str, list[list[tuple[float, float]]]] = {}
    net_pin_points: dict[str, list[tuple[float, float]]] = {}
    placements: list[dict[str, Any]] = []
    ground_pins: list[dict[str, Any]] = []

    def get_node(name: str, force_new: bool = False) -> dict[str, Any]:
        if force_new or name not in node_records:
            tmpl = "node_v0.xml" if name == "0" else "node_named.xml"
            node_item = _deepcopy(_load_template(tmpl))
            _remap_subtree(node_item, ids)
            node = node_item.find("./CiNode")
            node.set("LocalName", _asc(name))
            _clear(node.find("./Ports"))
            rec = {"item": node_item, "ports": node.find("./Ports")}
            if not force_new:
                node_records[name] = rec
            return rec
        return node_records[name]

    max_x = 0.0
    max_y = 0.0

    def make_clean_junction(x: float, y: float, deg: int) -> tuple[ET.Element, list[str]]:
        owner_item, mem_ids = _make_junction_pins(refs, x, y, deg, ids)
        owner = owner_item.find("./CODPinComp")
        if owner is not None:
            owner.set("CenterX", "0")
            owner.set("CenterY", "0")
        return owner_item, mem_ids

    def place_component(spec: ComponentSpec, x_pos: float, y_pos: float, orientation: str,
                        pin_at: Optional[dict[str, Any]] = None,
                        label_offsets: Optional[dict[str, tuple[float, float]]] = None,
                        label_align: Optional[str] = None,
                        gnd_node_rec: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
        nonlocal max_x, max_y
        defn = COMPONENT_DEFINITIONS[spec.kind]
        elem_tmpl = defn.element_template
        sym_tmpl = defn.symbol_template
        port_tmpl_names = list(defn.port_templates)
        if spec.kind == "V":
            vstem = voltage_source_stem(spec)
            elem_tmpl = f"{vstem}_element.xml"
            sym_tmpl = f"sym_{vstem}.xml"
            p_order = voltage_pin_order(spec)
            port_tmpl_names = [f"{vstem}_port{i}.xml" for i in p_order]

        elem_item = _deepcopy(_load_template(elem_tmpl))
        sym_item = _deepcopy(_load_template(sym_tmpl))
        _remap_subtree(elem_item, ids)
        _remap_subtree(sym_item, ids)

        comp = elem_item.find("./CiComponent")
        sym = sym_item.find("./CIITSymbolComp")
        comp.set("Circuit", circuit_item.get("CiID"))
        comp.set("LocalName", _asc(spec.refdes))
        comp.set("SymCompID", sym_item.get("ID"))
        sym.set("CiComponent", elem_item.get("CiID"))

        # Bind native model
        port_model_cache: dict[str, ET.Element] = {}
        native_model_file = spec.kind.lower() + "_model.xml"
        carrier_bound = False
        if (spec.kind in NATIVE_OPAMP_MODELS or spec.kind in NATIVE_MODEL_CARRIERS or (spec.kind == "QNPN" and not spec.model_definition)) and _template_available(native_model_file):
            if spec.kind not in native_models:
                m_item = _deepcopy(_load_template(native_model_file))
                _remap_subtree(m_item, ids)
                m_item.find("CiModel").set("Scope", circuit_item.get("CiID"))
                native_models[spec.kind] = m_item
                elements.append(m_item)
            comp.set("Model", native_models[spec.kind].get("CiID"))
            carrier_bound = True
        if comp is not None and comp.get("Model") and not carrier_bound:
            comp.set("Model", _bind_component_native_model(comp, native_model_cache, model_sequence, ids, circuit_item, elements, model_refs))
        if comp is not None and comp.get("Model"):
            model_refs.add(comp.get("Model"))

        # Display labels & component values
        sym_display = spec.value
        if spec.kind == "V" and spec.value is not None and not spec.model:
            sym_display = f"DC {spec.value}"
        elif spec.kind in NATIVE_OPAMP_MODELS:
            sym_display = spec.model
        elif spec.kind in {"V", "I"} and spec.model:
            sym_display = spec.model if len(spec.model) <= 28 else spec.model[:25] + "..."
        _set_symbol_labels(sym_item, spec.kind, spec.refdes + ("A" if spec.kind in NATIVE_OPAMP_MODELS else ""), sym_display)

        if spec.kind in {"QNPN", "QPNP"} and spec.model and _apply_native_model_card(elem_item, spec.model):
            _rename_bound_model(root, str(comp.get("Model") or ""), spec.model)
            _set_symbol_labels(sym_item, spec.kind, spec.refdes, spec.model.strip().upper())

        if spec.value is not None:
            num_val, disp_val = parse_spice_value(spec.value)
            _set_component_value(elem_item, spec.kind, disp_val, num_val, spec.parameters)
        _configure_component_semantics(elem_item, spec)
        if spec.kind in {"OSC6", "XFG3"}:
            _add_virtual_instrument_state(root, spec, circuit_item)

        # Hide GND label text so only clean GND symbol shows
        if spec.kind == "GND":
            for ttag in ("CIITSymTextCompName", "CIITSymTextCompValue"):
                lbl = sym.find("./Objects/Item/" + ttag)
                if lbl is not None:
                    lbl.set("Output", "")

        # Apply orientation and compute normalized pin coordinates
        mat = _apply_orientation(sym, orientation)
        sym.set("Transformer-M20", "0")
        sym.set("Transformer-M21", "0")
        pin_info = _symbol_pin_info(sym_item)
        dx, dy = 0.0, 0.0
        if pin_info:
            cx = (min(p["local_x"] for p in pin_info.values()) + max(p["local_x"] for p in pin_info.values())) / 2.0
            cy = (min(p["local_y"] for p in pin_info.values()) + max(p["local_y"] for p in pin_info.values())) / 2.0
            _counter_transform_labels(sym, mat, spec.kind, cx, cy, orientation, label_offsets, label_align=label_align)
            dx = round((cx - 63.0) / 9.0) * 9.0
            dy = round((cy - 54.0) / 9.0) * 9.0
            for p in pin_info.values():
                p["local_x"] -= dx
                p["local_y"] -= dy

        port_templates = [_deepcopy(_load_template(pt)) for pt in port_tmpl_names]
        # Resolve exact origin if pin_at is provided
        if pin_at is not None and pin_info:
            p_idx = int(pin_at.get("pin_index", 0))
            if 0 <= p_idx < len(port_templates):
                old_cid = port_templates[p_idx].get("CiID")
                if old_cid in pin_info:
                    p_off = pin_info[old_cid]
                    x_pos = float(pin_at["x"]) - p_off["local_x"]
                    y_pos = float(pin_at["y"]) - p_off["local_y"]

        sym.set("Transformer-M20", f"{x_pos - dx:g}")
        sym.set("Transformer-M21", f"{y_pos - dy:g}")
        max_x = max(max_x, x_pos + 126.0)
        max_y = max(max_y, y_pos + 108.0)
        placements.append({"refdes": spec.refdes, "kind": spec.kind, "x": x_pos, "y": y_pos})

        objects.append(sym_item)
        _add_placeholder(refs, sym_item)
        component_items.append(elem_item)

        comp_ports = comp.find("./Ports")
        if comp_ports is None:
            comp_ports = ET.SubElement(comp, "Ports")
        else:
            _clear(comp_ports)

        created_conns: list[dict[str, Any]] = []
        for idx, pt in enumerate(port_templates):
            old_pid = pt.get("CiID")
            p_item = pt
            _remap_subtree(p_item, ids)
            port = p_item.find("./CiPort")
            pid = p_item.get("CiID")
            port.set("Component", elem_item.get("CiID"))
            _bind_port_native_model(port, port_model_cache, port_model_sequence, ids, circuit_item, elements, model_refs)
            comp_ports.append(ET.Element("Item", {"CiID": pid}))
            _link_symbol_port(sym_item, old_pid, pid)

            net_name = spec.nodes[idx] if idx < len(spec.nodes) else None
            if net_name is None or net_name.lower() in {"nc", "open"} or net_name.lower().startswith("nc_"):
                _clear(port.find("./Nodes"))
                port_items.append(p_item)
                continue

            node_rec = gnd_node_rec if (net_name == "0" and gnd_node_rec is not None) else get_node(net_name)
            _clear(port.find("./Nodes"))
            port.find("./Nodes").append(ET.Element("Item", {"CiID": node_rec["item"].get("CiID")}))
            node_rec["ports"].append(ET.Element("Item", {"CiID": pid}))

            pin = pin_info.get(old_pid)
            if pin is not None:
                conn_rec = {
                    "x": x_pos + pin["local_x"],
                    "y": y_pos + pin["local_y"],
                    "connector_id": pin["connector_id"],
                    "port_id": pid,
                    "symbol": sym_item,
                    "refdes": spec.refdes,
                    "pin_index": idx,
                    "direction": pin.get("direction"),
                }
                if net_name == "0" and split_ground and spec.kind != "GND":
                    ground_pins.append(conn_rec)
                elif net_name != "0" or not split_ground:
                    connections.setdefault(net_name, []).append(conn_rec)
                net_pin_points.setdefault(net_name, []).append((conn_rec["x"], conn_rec["y"]))
                created_conns.append(conn_rec)
            port_items.append(p_item)
        return created_conns

    # 1. Place all circuit components according to layout_spec
    for spec in specs:
        cfg = comp_layout.get(spec.refdes, {})
        ori = str(cfg.get("orientation", "native"))
        pos = cfg.get("pos", (100.0, 100.0))
        pin_at = cfg.get("pin_at")
        lbl_off = cfg.get("label_offsets")
        lbl_align = cfg.get("label_align")
        place_component(spec, float(pos[0]), float(pos[1]), ori, pin_at=pin_at, label_offsets=lbl_off, label_align=lbl_align)

    # Helper to emit a wire between two endpoints / junctions
    def emit_wire(
        net_name: str,
        node_rec: dict[str, Any],
        node_text_item: ET.Element,
        links_el: ET.Element,
        p1: dict[str, Any],
        p2: dict[str, Any],
        path: Sequence[tuple[float, float]],
    ) -> None:
        if "extpin_id" not in p1 and "symbol" in p1:
            p1["extpin_id"] = _make_external_pin(refs, p1["connector_id"], p1["x"], p1["y"], ids)
            _link_symbol_connector(p1["symbol"], p1["connector_id"], p1["extpin_id"])
        if "extpin_id" not in p2 and "symbol" in p2:
            p2["extpin_id"] = _make_external_pin(refs, p2["connector_id"], p2["x"], p2["y"], ids)
            _link_symbol_connector(p2["symbol"], p2["connector_id"], p2["extpin_id"])

        w_item = _wire_item(named=True)
        _remap_subtree(w_item, ids)
        w = w_item.find("./CIITLinkComp")
        w.set("Connect1", p1["extpin_id"])
        w.set("Connect2", p2["extpin_id"])
        w.set("Node", node_rec["item"].get("CiID"))
        w.set("NodeText", node_text_item.get("ID"))
        pts_el = w.find("./Points")
        _clear(pts_el)
        clean_path = _simplify_path(path)
        for px, py in clean_path:
            pts_el.append(ET.Element("Item", {"X": f"{px:g}", "Y": f"{py:g}"}))
        mod = w.find("./ElectricalObject/ModifierInfo/Element")
        val_el = mod.find("./Item")
        if net_name == "0":
            mod.set("NetModifier", "&ASCNI_EWB_NET_AUTONAMED")
            val_el.set("Value", "")
        else:
            mod.set("NetModifier", "&ASCNI_EWB_NET_NAME")
            val_el.set("Value", _asc(net_name))
        objects.append(w_item)
        _add_placeholder(refs, w_item)
        links_el.append(ET.Element("Item", {"ID": w_item.get("ID"), "Class": "CIITLinkComp"}))
        net_wires.setdefault(net_name, []).append(clean_path)

    # 2. Place dedicated local GROUND symbols and short vertical wires for each grounded pin
    extra_gnd_nodes: list[dict[str, Any]] = []
    if split_ground and ground_pins:
        gnd_dirs = layout_spec.get("ground_directions", {})
        gnd_offsets = layout_spec.get("ground_offsets", {})
        gnd_elbows = layout_spec.get("ground_elbows", {})
        for idx, gpin in enumerate(ground_pins):
            # Each local GND gets its own CiNode (&ASC0) to keep 1:1 pin-to-ground clean without crossing wires
            gnode = get_node("0", force_new=True)
            extra_gnd_nodes.append(gnode)
            # Re-bind the component port's Nodes link from shared node_records["0"] to gnode
            g_port_id = gpin["port_id"]
            for p_item in port_items:
                if p_item.get("CiID") == g_port_id:
                    port_el = p_item.find("./CiPort")
                    _clear(port_el.find("./Nodes"))
                    port_el.find("./Nodes").append(ET.Element("Item", {"CiID": gnode["item"].get("CiID")}))
                    gnode["ports"].append(ET.Element("Item", {"CiID": g_port_id}))
                    break

            key_pin = f"{gpin['refdes']}:{gpin['pin_index']}"
            direction = str(gnd_dirs.get(key_pin, gnd_dirs.get(gpin["refdes"], "down"))).lower()
            off = gnd_offsets.get(key_pin, gnd_offsets.get(gpin["refdes"]))
            if off is not None:
                dx_g, dy_g = float(off[0]), float(off[1])
                g_ori = "horizontal-flip" if (direction == "up" or dy_g < 0) else "native"
                gx, gy = gpin["x"] + dx_g, gpin["y"] + dy_g
            elif direction == "up":
                g_ori = "horizontal-flip"
                gx, gy = gpin["x"], gpin["y"] - 18.0
            else:
                g_ori = "native"
                gx, gy = gpin["x"], gpin["y"] + 18.0
            g_elbow = str(gnd_elbows.get(key_pin, gnd_elbows.get(gpin["refdes"], "vh")))

            g_spec = ComponentSpec(kind="GND", refdes=f"0_{idx}", nodes=["0"])
            g_conns = place_component(g_spec, 0.0, 0.0, g_ori, pin_at={"pin_index": 0, "x": gx, "y": gy}, gnd_node_rec=gnode)
            # Clean node text hidden for ground
            nt_item = _deepcopy(_load_template("nodetext.xml"))
            _remap_subtree(nt_item, ids)
            nt = nt_item.find("./CODNodeTextComp")
            nt.set("Transformer-M20", f"{gx:g}")
            nt.set("Transformer-M21", f"{gy:g}")
            links_el = nt.find("./Links")
            _clear(links_el)
            emit_wire("0", gnode, nt_item, links_el, gpin, g_conns[0], _ortho_path((gpin["x"], gpin["y"]), (gx, gy), elbow=g_elbow))
            objects.append(nt_item)
            _add_placeholder(refs, nt_item)
        # Drop unused shared "0" node_record if all ground pins were moved
        node_records.pop("0", None)

    # 3. Route all non-ground (or unified) nets cleanly using bus / tap / ortho rules
    for net_name, conns in connections.items():
        if len(conns) < 2:
            continue
        node_rec = node_records[net_name]
        nt_item = _deepcopy(_load_template("nodetext.xml"))
        _remap_subtree(nt_item, ids)
        nt = nt_item.find("./CODNodeTextComp")
        nt.set("Transformer-M20", f"{conns[0]['x'] + 6:g}")
        nt.set("Transformer-M21", f"{conns[0]['y'] - 8:g}")
        links_el = nt.find("./Links")
        _clear(links_el)

        r_cfg = routes_spec.get(net_name, {})
        r_type = str(r_cfg.get("type", "auto")).lower()

        if len(conns) == 2 and r_type in {"auto", "direct"}:
            c0, c1 = conns[0], conns[1]
            p = _ortho_path(
                (c0["x"], c0["y"]),
                (c1["x"], c1["y"]),
                elbow=str(r_cfg.get("elbow", "hv")),
                via_x=r_cfg.get("via_x"),
                via_y=r_cfg.get("via_y"),
            )
            emit_wire(net_name, node_rec, nt_item, links_el, c0, c1, p)
        elif r_type in {"hbus", "vbus"}:
            is_h = (r_type == "hbus")
            bus_coord = float(r_cfg["y"] if is_h else r_cfg["x"])
            # Sort pins along the bus axis
            ordered = sorted(conns, key=lambda c: c["x"] if is_h else c["y"])
            # Group pins that share exact same coordinate along bus axis? Usually distinct, handle gently
            # Build spine points at each distinct coordinate along bus
            taps: list[tuple[float, float]] = []
            grouped: list[list[dict[str, Any]]] = []
            for c in ordered:
                coord = c["x"] if is_h else c["y"]
                if grouped and abs((grouped[-1][0]["x"] if is_h else grouped[-1][0]["y"]) - coord) < 1e-6:
                    grouped[-1].append(c)
                else:
                    grouped.append([c])
                    taps.append((coord, bus_coord) if is_h else (bus_coord, coord))

            # If only 1 tap position on bus, star at that single tap
            if len(grouped) == 1:
                tx, ty = taps[0]
                owner, mem_ids = make_clean_junction(tx, ty, len(ordered))
                objects.append(owner)
                for c, mid in zip(ordered, mem_ids):
                    emit_wire(net_name, node_rec, nt_item, links_el, c, {"extpin_id": mid, "x": tx, "y": ty}, [(c["x"], c["y"]), (tx, ty)])
            else:
                # For each tap index i along the bus:
                # degree = (1 if i > 0 else 0) + (1 if i < len-1 else 0) + len(grouped[i])
                tap_endpoints: list[list[str]] = []
                for i, grp in enumerate(grouped):
                    tx, ty = taps[i]
                    deg = (1 if i > 0 else 0) + (1 if i < len(grouped) - 1 else 0) + len(grp)
                    if deg == 2 and len(grp) == 1 and abs((grp[0]["y"] if is_h else grp[0]["x"]) - bus_coord) > 1e-6:
                        # Endpoint with 1 pin off-bus -> simple corner, no junction dot needed, link directly at next step
                        tap_endpoints.append([])
                    elif deg >= 3:
                        owner, mem_ids = make_clean_junction(tx, ty, deg)
                        objects.append(owner)
                        tap_endpoints.append(mem_ids)
                    else:
                        tap_endpoints.append([])

                # Connect pins and spine cleanly: track active spine segment
                spine_prev_ep: Optional[dict[str, Any]] = None
                spine_prefix_pts: list[tuple[float, float]] = []
                for i, grp in enumerate(grouped):
                    tx, ty = taps[i]
                    mems = tap_endpoints[i]
                    if mems:
                        idx_m = 0
                        if spine_prev_ep is not None:
                            mid = mems[idx_m]
                            idx_m += 1
                            seg_pts = [(spine_prev_ep["x"], spine_prev_ep["y"])] + spine_prefix_pts + [(tx, ty)]
                            emit_wire(
                                net_name, node_rec, nt_item, links_el,
                                spine_prev_ep, {"extpin_id": mid, "x": tx, "y": ty},
                                seg_pts,
                            )
                            spine_prefix_pts = []
                        for c in grp:
                            mid = mems[idx_m]
                            idx_m += 1
                            emit_wire(
                                net_name, node_rec, nt_item, links_el,
                                c, {"extpin_id": mid, "x": tx, "y": ty},
                                [(c["x"], c["y"]), (tx, ty)],
                            )
                        if i < len(grouped) - 1:
                            spine_prev_ep = {"extpin_id": mems[idx_m], "x": tx, "y": ty}
                    else:
                        # deg == 2 endpoint (either i==0 or i==last)
                        c = grp[0]
                        if i == 0:
                            spine_prev_ep = c
                            spine_prefix_pts = [(tx, ty)]
                        else:
                            seg_pts = [(spine_prev_ep["x"], spine_prev_ep["y"])] + spine_prefix_pts + [(tx, ty), (c["x"], c["y"])]
                            emit_wire(
                                net_name, node_rec, nt_item, links_el,
                                spine_prev_ep, c,
                                seg_pts,
                            )
        elif r_type == "multi_tap":
            # Chain of explicit T-junctions: taps=[{"point":[x,y], "refs":["RE1","RE2"]}, ...]
            tap_defs = r_cfg.get("taps", [])
            elbows = r_cfg.get("elbows", {})
            prev_ep: Optional[dict[str, Any]] = None
            by_ref = {c["refdes"]: c for c in conns}
            for t_idx, td in enumerate(tap_defs):
                tx, ty = float(td["point"][0]), float(td["point"][1])
                t_conns = [by_ref[r] for r in td.get("refs", []) if r in by_ref]
                deg = len(t_conns) + (1 if t_idx > 0 else 0) + (1 if t_idx < len(tap_defs) - 1 else 0)
                owner, mem_ids = make_clean_junction(tx, ty, deg)
                objects.append(owner)
                mi = 0
                if prev_ep is not None:
                    emit_wire(net_name, node_rec, nt_item, links_el, prev_ep, {"extpin_id": mem_ids[mi], "x": tx, "y": ty}, [(prev_ep["x"], prev_ep["y"]), (tx, ty)])
                    mi += 1
                for c in t_conns:
                    eb = elbows.get(c["refdes"], {})
                    if eb.get("waypoints"):
                        p = [(c["x"], c["y"])] + [(float(pt[0]), float(pt[1])) for pt in eb["waypoints"]] + [(tx, ty)]
                    else:
                        p = _ortho_path((c["x"], c["y"]), (tx, ty), elbow=str(eb.get("elbow", "hv")), via_x=eb.get("via_x"), via_y=eb.get("via_y"))
                    emit_wire(net_name, node_rec, nt_item, links_el, c, {"extpin_id": mem_ids[mi], "x": tx, "y": ty}, p)
                    mi += 1
                if t_idx < len(tap_defs) - 1:
                    prev_ep = {"extpin_id": mem_ids[mi], "x": tx, "y": ty}
        elif r_type == "tap" and "point" in r_cfg:
            jx, jy = float(r_cfg["point"][0]), float(r_cfg["point"][1])
            owner, mem_ids = make_clean_junction(jx, jy, len(conns))
            objects.append(owner)
            elbows = r_cfg.get("elbows", {})
            for c, mid in zip(conns, mem_ids):
                eb = elbows.get(c["refdes"], {})
                if eb.get("waypoints"):
                    p = [(c["x"], c["y"])] + [(float(pt[0]), float(pt[1])) for pt in eb["waypoints"]] + [(jx, jy)]
                else:
                    p = _ortho_path(
                        (c["x"], c["y"]), (jx, jy),
                        elbow=str(eb.get("elbow", "hv")),
                        via_x=eb.get("via_x"),
                        via_y=eb.get("via_y"),
                    )
                emit_wire(net_name, node_rec, nt_item, links_el, c, {"extpin_id": mid, "x": jx, "y": jy}, p)
        else:
            # Generic clean orthogonal star at centroid snapped to 9
            jx = _snap9(sum(c["x"] for c in conns) / len(conns))
            jy = _snap9(sum(c["y"] for c in conns) / len(conns))
            owner, mem_ids = make_clean_junction(jx, jy, len(conns))
            objects.append(owner)
            for c, mid in zip(conns, mem_ids):
                emit_wire(net_name, node_rec, nt_item, links_el, c, {"extpin_id": mid, "x": jx, "y": jy}, _ortho_path((c["x"], c["y"]), (jx, jy)))

        objects.append(nt_item)
        _add_placeholder(refs, nt_item)

    # Append all XML elements in Multisim's exact expected order
    all_nodes = list(node_records.values()) + extra_gnd_nodes
    for item in component_items + port_items + [r["item"] for r in all_nodes]:
        elements.append(item)
    elements.append(circuit_item)

    model_items = [el for el in list(elements) if el.get("Class") == "CiModel"]
    if model_items:
        for el in model_items:
            elements.remove(el)
        for el in model_items:
            elements.append(el)

    if models is not None:
        existing_refs = {item.get("CiID") for item in models.findall("./Item") if item.get("CiID")}
        for mr in sorted(model_refs - existing_refs):
            models.append(ET.Element("Item", {"CiID": mr}))

    for rec in all_nodes:
        circuit.find("./Nodes").append(ET.Element("Item", {"CiID": rec["item"].get("CiID")}))
    for elem_item in component_items:
        circuit.find("./Components").append(ET.Element("Item", {"CiID": elem_item.get("CiID")}))

    # Probes
    if probe_nets is None:
        probe_list = [n for n in node_records if n != "0"][-1:]
    else:
        probe_list = [_normalize_net(n)[0] for n in probe_nets if _normalize_net(n)[0] != "0"]

    # Provide clean net_wires override points for probe anchors (>= 24 units so _pick_probe_point picks exact midpoint)
    probe_wires = dict(net_wires)
    for net, anchor in probe_anchors.items():
        ax, ay = float(anchor[0]), float(anchor[1])
        probe_wires[net] = [[(ax - 18.0, ay), (ax + 18.0, ay)]]

    probes = _add_probes(
        root, composite, elements, circuit_item, circuit_item.get("CiID"),
        ids, probe_wires, probe_list, str(Path(output_xml).with_suffix(".ms14")),
        net_pin_points, set(probe_list),
    )

    new_cid = circuit_item.get("CiID")
    cname = str(circuit_item.get("LocalName") or "minimal").removeprefix("&ASC")
    _add_component_refdes_map(root, [s for s in specs if s.kind != "GND"], str(Path(output_xml).with_suffix(".ms14")), cname)
    for el in root.iter():
        if "Circuit" in el.attrib:
            el.set("Circuit", new_cid)

    ext_x = [max_x] + [p[0] for paths in net_wires.values() for path in paths for p in path]
    ext_y = [max_y] + [p[1] for paths in net_wires.values() for path in paths for p in path]
    sheet_w = max(960, math.ceil((max(ext_x) + 144) / 96) * 96)
    sheet_h = max(672, math.ceil((max(ext_y) + 96) / 96) * 96)
    for setting in diagram.findall("./CircPrefs/CIITCircuitPrefs/Settings/Element"):
        key = setting.get("Key", "").removeprefix("&ASC")
        mp = {"Sheet Width": sheet_w, "Sheet Height": sheet_h, "Sheet Width In Inch": sheet_w / 96, "Sheet Height In Inch": sheet_h / 96}
        if key in mp and setting.find("Item") is not None:
            setting.find("Item").set("Value", _asc(f"{mp[key]:g}"))
    diagram.set("PageWidth", f"{sheet_w / 96:g}")
    diagram.set("PageHeight", f"{sheet_h / 96:g}")
    half_w_nm = round(sheet_w / 96 * 25.4 / 2 * 1_000_000)
    half_h_nm = round(sheet_h / 96 * 25.4 / 2 * 1_000_000)
    for sheet in root.iter("DesignSheet"):
        sheet.set("WorkAreaLeft", f"{-half_w_nm}")
        sheet.set("WorkAreaRight", f"{half_w_nm}")
        sheet.set("WorkAreaBottom", f"{-half_h_nm}")
        sheet.set("WorkAreaTop", f"{half_h_nm}")

    out_path = Path(output_xml)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(root, space="  ")
    write_native_xml(ET.ElementTree(root), out_path)

    pin_hull: dict[str, list[tuple[float, float]]] = {}
    for conns_list in list(connections.values()) + [[g] for g in ground_pins]:
        for c in conns_list:
            pin_hull.setdefault(c["refdes"], []).append((float(c["x"]), float(c["y"])))
    boxes = []
    for p in placements:
        pts = pin_hull.get(p["refdes"])
        if pts:
            xs = [pt[0] for pt in pts]
            ys = [pt[1] for pt in pts]
            boxes.append({
                "refdes": p["refdes"],
                "kind": p.get("kind"),
                "x": min(xs) - 9,
                "y": min(ys) - 9,
                "width": (max(xs) - min(xs)) + 18,
                "height": (max(ys) - min(ys)) + 18,
            })
        else:
            boxes.append({"refdes": p["refdes"], "kind": p.get("kind"), "x": p["x"] - 9, "y": p["y"] - 9, "width": 36, "height": 36})
    layout_val = validate_schematic_geometry(boxes, net_wires, pin_points=net_pin_points)

    return {
        "xml": str(out_path),
        "layout_profile": "clean_schematic",
        "placements": placements,
        "layout_validation": layout_val,
        "probes": probes,
        "components": [{"refdes": s.refdes, "kind": s.kind, "nodes": s.nodes, "value": s.value, "model": s.model} for s in specs],
    }
