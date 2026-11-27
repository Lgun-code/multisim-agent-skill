"""Read-only SQLite parts & samples index built from local-pack and user's Multisim samples.

Never accesses or attempts to bypass password-protected .prd/.prj/.usr databases.
"""

from __future__ import annotations

import importlib.resources as importlib_resources
import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional

from .environment import Environment


def _strip_asc(value: str) -> str:
    if value.startswith("&ASC"):
        return value[4:]
    return value


def _load_compat_map(env: Environment) -> dict[str, dict[str, Any]]:
    compat_map: dict[str, dict[str, Any]] = {}
    ver = env.detected_version or "14.3"
    candidates: list[str] = [f"components-{ver}.json", "components-14.3.json"]

    # 1. Try package resources inside installed multisim_mcp
    try:
        pkg_compat = importlib_resources.files("multisim_mcp").joinpath("compatibility")
        for fname in candidates:
            target = pkg_compat.joinpath(fname)
            if target.is_file():
                compat_data = json.loads(target.read_text(encoding="utf-8"))
                for entry in compat_data.get("components", []):
                    compat_map[str(entry.get("native_name", "")).upper()] = entry
                if compat_map:
                    return compat_map
        for item in pkg_compat.iterdir():
            if item.name.startswith("components-") and item.name.endswith(".json") and item.is_file():
                compat_data = json.loads(item.read_text(encoding="utf-8"))
                for entry in compat_data.get("components", []):
                    compat_map[str(entry.get("native_name", "")).upper()] = entry
                if compat_map:
                    return compat_map
    except Exception:
        pass

    # 2. Fallback to upstream checkout paths
    for base_dir in (
        env.root / "upstream" / "multisim-mcp" / "compatibility",
        env.root / "upstream" / "multisim-mcp" / "mcp_server" / "multisim_mcp" / "compatibility",
    ):
        if not base_dir.is_dir():
            continue
        for fname in candidates:
            cand = base_dir / fname
            if cand.is_file():
                compat_data = json.loads(cand.read_text(encoding="utf-8"))
                for entry in compat_data.get("components", []):
                    compat_map[str(entry.get("native_name", "")).upper()] = entry
                return compat_map
        for cand in sorted(base_dir.glob("components-*.json"), reverse=True):
            compat_data = json.loads(cand.read_text(encoding="utf-8"))
            for entry in compat_data.get("components", []):
                compat_map[str(entry.get("native_name", "")).upper()] = entry
            return compat_map

    return compat_map


def _extract_component_records(xml_path: Path, source_label: str, sample_rel: str) -> list[dict[str, Any]]:
    raw = xml_path.read_bytes().replace(b"\x00", b"").decode("utf-8", errors="replace")
    root = ET.fromstring(raw)
    records: list[dict[str, Any]] = []

    for item in root.iter("CiComponent"):
        if item.get("Class") != "CiComponent":
            continue
        local_name = _strip_asc(item.get("LocalName", ""))
        attrs = item.find("Attributes")
        if attrs is None:
            continue

        spice_tmpl = ""
        for elem in item.iter("CiaSpiceTmpltExprt"):
            spice_tmpl = _strip_asc(elem.get("String", "")).strip()
            break

        strings_lists: list[list[str]] = []
        for cs in item.iter("CiaCollString"):
            vals = [_strip_asc(s.get("Value", "")) for s in cs.findall("./strings/Item")]
            if vals:
                strings_lists.append(vals)

        primary = next((lst for lst in strings_lists if len(lst) >= 6), strings_lists[0] if strings_lists else [])
        family = primary[0] if len(primary) > 0 else ""
        part_name = primary[1] if len(primary) > 1 else ""
        model_type = primary[2] if len(primary) > 2 else ""
        model_name = primary[3] if len(primary) > 3 else ""
        spice_card = primary[5] if len(primary) > 5 else ""
        manufacturer = ""
        description = ""
        package = ""
        pins: list[str] = []

        for lst in strings_lists:
            for val in lst:
                if "Package=" in val and not package:
                    m = re.search(r"Package=([^;]+)", val)
                    if m:
                        package = m.group(1).strip()
                if val.startswith(("Single ", "Dual ", "Quad ", "General ", "Low ", "High ", "NPN", "PNP", "Rectifier", "Fast ", "Switching", "Operational", "Precision")):
                    if not description:
                        description = val
            if len(lst) > 10 and not manufacturer and lst[8]:
                manufacturer = lst[8]

        for val in primary:
            if "\n" in val and not val.lstrip().startswith((".", "*", "+")) and len(val.splitlines()) >= 2:
                lines = [ln.strip() for ln in val.splitlines() if ln.strip()]
                if lines and all(len(ln) <= 24 for ln in lines) and not all(ln.isdigit() for ln in lines):
                    pins = lines
                    break

        if not part_name and not model_name and not spice_tmpl:
            continue
        display_name = part_name or model_name or family or local_name
        has_spice = bool(spice_tmpl or spice_card)
        is_virtual = ("VIRTUAL" in display_name.upper()) or ("VIRTUAL" in family.upper())
        records.append(
            {
                "name": display_name,
                "family": family,
                "model_name": model_name,
                "model_type": model_type,
                "package": package,
                "manufacturer": manufacturer,
                "description": description,
                "pins_json": json.dumps(pins, ensure_ascii=False),
                "spice_template": spice_tmpl,
                "spice_card": spice_card[:2000],
                "has_spice": 1 if has_spice else 0,
                "is_virtual": 1 if is_virtual else 0,
                "source": source_label,
                "sample_path": sample_rel,
                "refdes_example": local_name,
            }
        )
    return records


def build_index(env: Optional[Environment] = None, force: bool = False) -> dict[str, Any]:
    env = env or Environment.discover()
    db_path = env.parts_db
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists() and not force:
        lib = PartsLibrary(db_path)
        stats = lib.stats()
        if stats["parts_count"] > 0:
            return {"status": "existing", "db_path": str(db_path), **stats}

    tmp_db = db_path.with_suffix(".sqlite.tmp")
    if tmp_db.exists():
        tmp_db.unlink()

    conn = sqlite3.connect(tmp_db)
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE parts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            family TEXT,
            model_name TEXT,
            model_type TEXT,
            package TEXT,
            manufacturer TEXT,
            description TEXT,
            pins_json TEXT,
            spice_template TEXT,
            spice_card TEXT,
            has_spice INTEGER NOT NULL DEFAULT 0,
            is_virtual INTEGER NOT NULL DEFAULT 0,
            can_generate INTEGER NOT NULL DEFAULT 0,
            generator_kind TEXT,
            template_file TEXT,
            source TEXT NOT NULL,
            sample_path TEXT,
            refdes_example TEXT
        );
        CREATE INDEX idx_parts_name ON parts(name);
        CREATE INDEX idx_parts_model ON parts(model_name);
        CREATE INDEX idx_parts_gen ON parts(can_generate);

        CREATE TABLE samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL,
            rel_path TEXT NOT NULL UNIQUE,
            filename TEXT NOT NULL,
            component_count INTEGER NOT NULL DEFAULT 0,
            key_parts TEXT,
            decode_status TEXT NOT NULL
        );
        """
    )

    compat_map = _load_compat_map(env)

    manifest_path = env.local_pack_dir / "local-pack-manifest.json"
    gen_kinds: set[str] = set()
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for item in manifest.get("families", []):
            kind = str(item.get("kind", "")).strip()
            if not kind:
                continue
            gen_kinds.add(kind.upper())
            elem_file = env.local_pack_dir / f"{kind.lower()}_element.xml"
            recs = _extract_component_records(elem_file, "local_pack", item.get("sample", "")) if elem_file.is_file() else []
            compat_entry = compat_map.get(kind.upper(), {})
            if recs:
                for rec in recs:
                    if kind.upper() == "LM324AJ":
                        pins = ["1IN+", "1IN-", "VS-", "VS+", "1OUT"]
                    else:
                        pins = json.loads(rec["pins_json"]) or compat_entry.get("pin_signature", [])
                    cur.execute(
                        """
                        INSERT INTO parts (name, family, model_name, model_type, package, manufacturer, description,
                                           pins_json, spice_template, spice_card, has_spice, is_virtual,
                                           can_generate, generator_kind, template_file, source, sample_path, refdes_example)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            kind if kind.upper() in ("R", "C", "L", "V", "VDC", "VPULSE", "I", "OPAMP5", "LM324AJ", "QNPN", "QPNP", "D", "MNMOS", "MPMOS") else rec["name"],
                            rec["family"],
                            rec["model_name"],
                            rec["model_type"],
                            rec["package"],
                            rec["manufacturer"],
                            rec["description"],
                            json.dumps(pins, ensure_ascii=False),
                            rec["spice_template"],
                            rec["spice_card"],
                            rec["has_spice"],
                            1 if kind.upper() == "OPAMP5" else rec["is_virtual"],
                            1,
                            kind,
                            elem_file.name,
                            "local_pack",
                            item.get("sample", ""),
                            rec["refdes_example"],
                        ),
                    )
            else:
                cur.execute(
                    """
                    INSERT INTO parts (name, family, model_name, pins_json, has_spice, is_virtual,
                                       can_generate, generator_kind, template_file, source, sample_path)
                    VALUES (?, ?, ?, ?, 1, 0, 1, ?, ?, 'local_pack', ?)
                    """,
                    (
                        kind,
                        kind,
                        compat_entry.get("model_source", ""),
                        json.dumps(compat_entry.get("pin_signature", []), ensure_ascii=False),
                        kind,
                        elem_file.name if elem_file.is_file() else "",
                        item.get("sample", ""),
                    ),
                )

    # Scan user's licensed official samples across .ms14 / .ms13 / .ms12 (read-only copy to temp dir + ewd.js)
    decoded_ok = 0
    decoded_fail = 0
    seen_sample_parts: set[tuple[str, str, str]] = set()
    if env.samples_dir.is_dir() and env.ewd_js and env.node_exe:
        raw_samples: dict[Path, Path] = {}
        for pattern in ("*.ms14", "*.ms13", "*.ms12"):
            for sp in env.samples_dir.rglob(pattern):
                raw_samples[sp.resolve()] = sp
        sample_files = sorted(raw_samples.values())
        with tempfile.TemporaryDirectory(prefix="ms_scan_") as tmp_dir:
            tmp_root = Path(tmp_dir)
            for idx, sample_path in enumerate(sample_files):
                rel = str(sample_path.relative_to(env.samples_dir)).replace("\\", "/")
                category = rel.split("/")[0] if "/" in rel else "Root"
                copy_ms = tmp_root / f"s_{idx}{sample_path.suffix.lower()}"
                shutil.copy2(sample_path, copy_ms)
                proc = subprocess.run(
                    [str(env.node_exe), str(env.ewd_js), str(copy_ms)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                )
                xml_file = Path(str(copy_ms) + ".xml")
                if proc.returncode != 0 or not xml_file.is_file():
                    decoded_fail += 1
                    cur.execute(
                        "INSERT INTO samples (category, rel_path, filename, component_count, key_parts, decode_status) VALUES (?, ?, ?, 0, '', 'decode_failed')",
                        (category, rel, sample_path.name),
                    )
                    continue
                decoded_ok += 1
                try:
                    recs = _extract_component_records(xml_file, "official_sample", rel)
                except Exception:
                    recs = []
                key_names = []
                for rec in recs:
                    nm = rec["name"]
                    if nm and nm not in key_names and not nm.startswith(("RESISTOR", "CAPACITOR", "GROUND")):
                        key_names.append(nm)
                    sig = (rec["name"], rec["model_name"], rec["family"])
                    if sig in seen_sample_parts:
                        continue
                    seen_sample_parts.add(sig)
                    can_gen = 1 if (rec["name"].upper() in gen_kinds or rec["model_name"].upper() in gen_kinds) else 0
                    cur.execute(
                        """
                        INSERT INTO parts (name, family, model_name, model_type, package, manufacturer, description,
                                           pins_json, spice_template, spice_card, has_spice, is_virtual,
                                           can_generate, generator_kind, template_file, source, sample_path, refdes_example)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            rec["name"],
                            rec["family"],
                            rec["model_name"],
                            rec["model_type"],
                            rec["package"],
                            rec["manufacturer"],
                            rec["description"],
                            rec["pins_json"],
                            rec["spice_template"],
                            rec["spice_card"],
                            rec["has_spice"],
                            rec["is_virtual"],
                            can_gen,
                            rec["name"].upper() if can_gen else None,
                            None,
                            "official_sample",
                            rel,
                            rec["refdes_example"],
                        ),
                    )
                cur.execute(
                    "INSERT INTO samples (category, rel_path, filename, component_count, key_parts, decode_status) VALUES (?, ?, ?, ?, ?, 'ok')",
                    (category, rel, sample_path.name, len(recs), ", ".join(key_names[:8])),
                )
                xml_file.unlink(missing_ok=True)
                copy_ms.unlink(missing_ok=True)

    conn.commit()
    conn.close()
    if db_path.exists():
        db_path.unlink()
    tmp_db.replace(db_path)
    stats = PartsLibrary(db_path).stats()
    return {
        "status": "rebuilt",
        "db_path": str(db_path),
        "samples_decoded_ok": decoded_ok,
        "samples_decoded_fail": decoded_fail,
        **stats,
    }


class PartsLibrary:
    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path else Environment.discover().parts_db

    def _connect(self) -> sqlite3.Connection:
        if not self.db_path.is_file():
            raise FileNotFoundError(f"Parts SQLite index not found: {self.db_path}")
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        return conn

    def stats(self) -> dict[str, int]:
        with self._connect() as conn:
            parts_count = conn.execute("SELECT COUNT(*) FROM parts").fetchone()[0]
            gen_count = conn.execute("SELECT COUNT(*) FROM parts WHERE can_generate=1").fetchone()[0]
            samples_count = conn.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
        return {
            "parts_count": int(parts_count),
            "generatable_count": int(gen_count),
            "samples_count": int(samples_count),
        }

    def search(self, query: str, can_generate_only: bool = False, limit: int = 20) -> list[dict[str, Any]]:
        raw_q = query.strip()
        q = f"%{raw_q}%"
        sql = """
            SELECT name, family, model_name, package, manufacturer, description,
                   pins_json, has_spice, is_virtual, can_generate, generator_kind,
                   source, sample_path
            FROM parts
            WHERE (name LIKE ? OR model_name LIKE ? OR family LIKE ? OR description LIKE ?)
        """
        params: list[Any] = [q, q, q, q]
        if can_generate_only:
            sql += " AND can_generate = 1"
        sql += """
            ORDER BY
                CASE WHEN UPPER(name) = UPPER(?) THEN 0
                     WHEN UPPER(model_name) = UPPER(?) THEN 1
                     ELSE 2 END,
                can_generate DESC, has_spice DESC, is_virtual ASC, name ASC
            LIMIT ?
        """
        params.extend([raw_q, raw_q, limit])
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["pins"] = json.loads(item.pop("pins_json") or "[]")
            item["has_spice"] = bool(item["has_spice"])
            item["is_virtual"] = bool(item["is_virtual"])
            item["can_generate"] = bool(item["can_generate"])
            results.append(item)
        return results

    def get(self, name: str) -> Optional[dict[str, Any]]:
        matches = self.search(name, limit=5)
        exact = [m for m in matches if m["name"].upper() == name.strip().upper()]
        return exact[0] if exact else (matches[0] if matches else None)

    def list_samples(self, category: Optional[str] = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if category:
                rows = conn.execute(
                    "SELECT category, rel_path, filename, component_count, key_parts, decode_status FROM samples WHERE category = ? ORDER BY rel_path",
                    (category,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT category, rel_path, filename, component_count, key_parts, decode_status FROM samples ORDER BY category, rel_path"
                ).fetchall()
        return [dict(r) for r in rows]
