"""Bootstrap user-local Multisim templates and parts index from their own NI installation."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from .database_index import build_index
from .environment import Environment


def _find_upstream_bootstrap_script(env: Environment) -> Optional[Path]:
    candidates = [
        env.root / "upstream" / "multisim-mcp" / "tools" / "bootstrap_local_component_pack.py",
        Path(__file__).resolve().parents[1] / "upstream" / "multisim-mcp" / "tools" / "bootstrap_local_component_pack.py",
    ]
    try:
        import multisim_mcp

        pkg_root = Path(multisim_mcp.__file__).resolve().parents[2]
        candidates.append(pkg_root / "tools" / "bootstrap_local_component_pack.py")
    except Exception:
        pass
    return next((p for p in candidates if p.is_file()), None)


def bootstrap_user_multisim(env: Optional[Environment] = None, force: bool = False) -> dict[str, Any]:
    """Parse the user's own installed Multisim samples into cache/local-pack and SQLite parts index.

    Never reads or modifies password-protected NI databases (.prd/.prj/.usr).
    """
    env = env or Environment.discover()
    env.apply_runtime_env()

    if not env.install_dir.is_dir():
        return {
            "status": "error",
            "error": f"Multisim installation directory not found: {env.install_dir}. Set MULTISIM_INSTALL_DIR if installed in a custom path.",
        }
    if not env.samples_dir.is_dir():
        return {
            "status": "error",
            "error": f"Licensed Multisim samples directory not found: {env.samples_dir}. Set MULTISIM_SAMPLES_DIR to parse local templates.",
        }

    manifest_path = env.local_pack_dir / "local-pack-manifest.json"
    pack_result: dict[str, Any] = {"status": "existing", "local_pack_dir": str(env.local_pack_dir)}

    if force or not manifest_path.is_file():
        script = _find_upstream_bootstrap_script(env)
        if script is None:
            return {
                "status": "error",
                "error": "Upstream bootstrap_local_component_pack.py not found. Run scripts/setup.ps1 to clone multisim-mcp and initialize tools/ewd.",
            }
        env.local_pack_dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            sys.executable,
            "-X",
            "utf8",
            str(script),
            "--samples-dir",
            str(env.samples_dir),
            "--output-dir",
            str(env.local_pack_dir),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        if proc.returncode != 0:
            return {
                "status": "error",
                "error": f"bootstrap_local_component_pack.py exited {proc.returncode}: {(proc.stderr or proc.stdout).strip()[:1000]}",
            }
        pack_result = {
            "status": "extracted",
            "local_pack_dir": str(env.local_pack_dir),
            "script": str(script),
            "files": len(list(env.local_pack_dir.glob("*"))),
        }

    index_result = build_index(env, force=True if force or not env.parts_db.is_file() else False)

    profile_path = env.root / "cache" / "version_profile.json"
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    profile = {
        "detected_version": env.detected_version,
        "all_installs": list(env.all_installs),
        "install_dir": str(env.install_dir),
        "samples_dir": str(env.samples_dir),
        "local_pack_dir": str(env.local_pack_dir),
        "local_pack_files": len(list(env.local_pack_dir.glob("*"))) if env.local_pack_dir.is_dir() else 0,
        "parts_db": str(env.parts_db),
        "stats": {
            k: index_result[k]
            for k in ("parts_count", "generatable_count", "samples_count")
            if k in index_result
        },
    }
    profile_path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "status": "ok",
        "detected_version": env.detected_version,
        "local_pack": pack_result,
        "parts_index": index_result,
        "version_profile": str(profile_path),
    }
