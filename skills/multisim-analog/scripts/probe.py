"""Probe local NI Multisim installation, parts index, COM connectivity, and .ms14 projects."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "multisim_compat").is_dir() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-com", action="store_true", help="Connect to Multisim COM briefly and verify version")
    parser.add_argument("--bootstrap", action="store_true", help="Parse local Multisim samples into cache/local-pack and build SQLite parts index")
    parser.add_argument("--rebuild-index", action="store_true", help="Rebuild SQLite parts index from local-pack and official samples")
    parser.add_argument("--device", action="append", default=[], metavar="QUERY", help="Search local SQLite parts index")
    parser.add_argument("--can-generate-only", action="store_true", help="Restrict --device search to templates supporting schematic generation")
    parser.add_argument("--project", type=Path, help="Read-only inspect a .ms14/.ms13 project")
    args = parser.parse_args()

    try:
        from multisim_compat import (
            Environment,
            MultisimSession,
            PartsLibrary,
            bootstrap_user_multisim,
            build_index,
            inspect_ms14,
        )
    except ImportError as exc:
        print(json.dumps({"status": "error", "error": f"multisim_compat import failed: {exc}"}, ensure_ascii=False))
        return 2

    env = Environment.discover()
    env.apply_runtime_env()
    out: dict[str, object] = {
        "status": "ok",
        "python": sys.executable,
        "env": env.summary(),
    }

    if args.bootstrap:
        boot_res = bootstrap_user_multisim(env, force=True)
        out["bootstrap"] = boot_res
        if boot_res.get("status") != "ok":
            out["status"] = "error"
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1
        env = Environment.discover()
        env.apply_runtime_env()
    elif args.rebuild_index:
        out["index_build"] = build_index(env, force=True)

    if env.parts_db.is_file():
        lib = PartsLibrary(env.parts_db)
        out["parts_index"] = lib.stats()
        if args.device:
            out["devices"] = {
                q: lib.search(q, can_generate_only=args.can_generate_only, limit=8)
                for q in args.device
            }
    elif args.device:
        out["devices_error"] = f"Parts SQLite index missing at {env.parts_db}; run with --bootstrap or --rebuild-index"

    if args.project:
        out["project"] = inspect_ms14(args.project, decode_xml=True)

    if args.check_com:
        try:
            with MultisimSession(env) as sess:
                out["com"] = {"ok": True, **sess.connection_info}
        except Exception as exc:
            out["com"] = {"ok": False, "error": str(exc)}
            out["status"] = "error"
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
