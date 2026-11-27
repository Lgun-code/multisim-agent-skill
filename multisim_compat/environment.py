"""Version-adaptive environment discovery for NI Multisim, Python, ewd/ewe, and ngspice."""

from __future__ import annotations

import os
import re
import shutil
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

try:
    import winreg
except ImportError:  # Non-Windows host
    winreg = None  # type: ignore[assignment]


_VERSION_RE = re.compile(r"(\d+(?:\.\d+)?)")


def _parse_version_tuple(ver: Optional[str]) -> tuple[int, ...]:
    if not ver:
        return (0,)
    parts = [int(p) for p in re.findall(r"\d+", ver)]
    return tuple(parts) if parts else (0,)


def _extract_version_str(text: str) -> Optional[str]:
    m = _VERSION_RE.search(text or "")
    return m.group(1) if m else None


def _clean_reg_exe_dir(raw: str) -> Optional[Path]:
    text = (raw or "").strip()
    if not text:
        return None
    if text.startswith('"') and '"' in text[1:]:
        exe_str = text[1 : text.index('"', 1)]
    else:
        lower = text.lower()
        idx_exe = lower.find(".exe")
        idx_dll = lower.find(".dll")
        cut = max(idx_exe, idx_dll)
        exe_str = text[: cut + 4] if cut != -1 else text.split()[0]
    p = Path(exe_str)
    cand = p.parent if p.suffix.lower() in {".exe", ".dll"} else p
    return cand if cand.is_dir() else None


def _is_multisim_dir(path: Path) -> bool:
    return path.is_dir() and (
        (path / "Multisim.exe").is_file() or (path / "MSInterface.dll").is_file()
    )


def _discover_multisim_installs() -> list[tuple[tuple[int, ...], Optional[str], Path]]:
    """Discover installed NI Multisim directories sorted newest-first."""
    found: dict[Path, tuple[tuple[int, ...], Optional[str]]] = {}

    def register(path: Path, version_hint: Optional[str] = None) -> None:
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        if not _is_multisim_dir(resolved):
            return
        ver = version_hint or _extract_version_str(resolved.name)
        vtuple = _parse_version_tuple(ver)
        prev = found.get(resolved)
        if prev is None or vtuple > prev[0]:
            found[resolved] = (vtuple, ver)

    env_dir = os.environ.get("MULTISIM_INSTALL_DIR", "").strip()
    if env_dir:
        register(Path(env_dir))

    if winreg is not None:
        # 1. COM ProgID -> CLSID -> LocalServer32 / InprocServer32
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"MultisimInterface.MultisimApp\CLSID") as key:
                clsid, _ = winreg.QueryValueEx(key, None)
            for sub in ("LocalServer32", "InprocServer32"):
                try:
                    with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\{sub}") as srv:
                        cmd, _ = winreg.QueryValueEx(srv, None)
                    cdir = _clean_reg_exe_dir(str(cmd))
                    if cdir is not None:
                        register(cdir)
                except OSError:
                    pass
        except OSError:
            pass

        # 2. HKLM National Instruments\Circuit Design Suite\*
        reg_roots = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\National Instruments\Circuit Design Suite"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\National Instruments\Circuit Design Suite"),
        ]
        for hive, subkey in reg_roots:
            try:
                with winreg.OpenKey(hive, subkey) as root_key:
                    idx = 0
                    while True:
                        try:
                            sub_name = winreg.EnumKey(root_key, idx)
                            idx += 1
                        except OSError:
                            break
                        try:
                            with winreg.OpenKey(root_key, sub_name) as vkey:
                                for val_name in ("Path", "InstallDir", "InstallPath", None):
                                    try:
                                        val, _ = winreg.QueryValueEx(vkey, val_name)
                                        if val:
                                            register(Path(str(val)), _extract_version_str(sub_name))
                                    except OSError:
                                        pass
                        except OSError:
                            pass
            except OSError:
                pass

    # 3. Standard Program Files directories scan
    pf_roots = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
    ]
    for pf in pf_roots:
        ni_dir = pf / "National Instruments"
        if not ni_dir.is_dir():
            continue
        try:
            for child in ni_dir.iterdir():
                if child.is_dir() and "circuit design suite" in child.name.lower():
                    register(child)
        except OSError:
            pass

    items = [(vt, vs, p) for p, (vt, vs) in found.items()]
    items.sort(key=lambda item: (item[0], str(item[2])), reverse=True)
    return items


def _discover_samples_dir(detected_version: Optional[str]) -> Path:
    env_samples = os.environ.get("MULTISIM_SAMPLES_DIR", "").strip()
    if env_samples:
        return Path(env_samples)

    public_dir = Path(os.environ.get("PUBLIC", r"C:\Users\Public"))
    ni_docs = public_dir / "Documents" / "National Instruments"
    if detected_version:
        preferred = ni_docs / f"Circuit Design Suite {detected_version}" / "samples"
        if preferred.is_dir():
            return preferred

    candidates: list[tuple[tuple[int, ...], Path]] = []
    if ni_docs.is_dir():
        try:
            for child in ni_docs.iterdir():
                if child.is_dir() and "circuit design suite" in child.name.lower():
                    samp = child / "samples"
                    if samp.is_dir():
                        candidates.append((_parse_version_tuple(_extract_version_str(child.name)), samp))
        except OSError:
            pass
    if candidates:
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1]

    ver_label = detected_version or "14.3"
    return ni_docs / f"Circuit Design Suite {ver_label}" / "samples"


def _discover_workspace_root(explicit_root: Optional[Path | str] = None) -> Path:
    if explicit_root is not None:
        return Path(explicit_root).expanduser().resolve()
    env_root = os.environ.get("MULTISIM_AI_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser().resolve()

    pkg_parent = Path(__file__).resolve().parents[1]
    if any((pkg_parent / marker).exists() for marker in ("cache", "tools", ".venv32", "upstream")):
        return pkg_parent

    legacy_default = Path(r"D:\MultisimAI")
    if legacy_default.is_dir() and any((legacy_default / m).exists() for m in ("cache", "tools", ".venv32")):
        return legacy_default

    return (Path.home() / "MultisimAI").resolve()


@dataclass(frozen=True)
class Environment:
    root: Path
    install_dir: Path
    executable: Path
    ms_interface_dll: Path
    samples_dir: Path
    python32: Path
    ngspice_exe: Optional[Path]
    ewd_js: Optional[Path]
    ewe_js: Optional[Path]
    node_exe: Optional[Path]
    local_pack_dir: Path
    parts_db: Path
    projects_dir: Path
    archive_dir: Path
    detected_version: Optional[str] = None
    all_installs: tuple[str, ...] = ()

    @classmethod
    def discover(cls, root: Optional[Path | str] = None) -> "Environment":
        base = _discover_workspace_root(root)
        installs = _discover_multisim_installs()
        if installs:
            _, detected_version, install_dir = installs[0]
            all_installs = tuple(f"{ver or 'unknown'} @ {path}" for _, ver, path in installs)
        else:
            env_dir = os.environ.get("MULTISIM_INSTALL_DIR", "").strip()
            install_dir = Path(env_dir) if env_dir else Path(r"C:\Program Files (x86)\National Instruments\Circuit Design Suite 14.3")
            detected_version = _extract_version_str(install_dir.name)
            all_installs = ()

        executable = install_dir / "Multisim.exe"
        ms_interface_dll = install_dir / "MSInterface.dll"
        samples_dir = _discover_samples_dir(detected_version)

        python32 = base / ".venv32" / "Scripts" / "python.exe"
        ngspice_candidates = [
            base / "tools" / "ngspice" / "Spice64" / "bin" / "ngspice_con.exe",
            base / "tools" / "ngspice" / "bin" / "ngspice_con.exe",
        ]
        ngspice_exe = next((p for p in ngspice_candidates if p.is_file()), None)
        if ngspice_exe is None:
            found = shutil.which("ngspice_con") or shutil.which("ngspice")
            if found:
                ngspice_exe = Path(found)

        ewd_dist = base / "tools" / "ewd" / "node_modules" / "electronics-workbench-decoder" / "dist"
        ewd_js = (ewd_dist / "ewd.js") if (ewd_dist / "ewd.js").is_file() else None
        ewe_js = (ewd_dist / "ewe.js") if (ewd_dist / "ewe.js").is_file() else None
        node_raw = shutil.which("node")
        node_exe = Path(node_raw) if node_raw else None

        cache_dir = base / "cache"
        parts_db = cache_dir / "parts_index.sqlite"
        if not parts_db.is_file() and (cache_dir / "parts_143.sqlite").is_file():
            parts_db = cache_dir / "parts_143.sqlite"

        return cls(
            root=base,
            install_dir=install_dir,
            executable=executable,
            ms_interface_dll=ms_interface_dll,
            samples_dir=samples_dir,
            python32=python32,
            ngspice_exe=ngspice_exe,
            ewd_js=ewd_js,
            ewe_js=ewe_js,
            node_exe=node_exe,
            local_pack_dir=cache_dir / "local-pack",
            parts_db=parts_db,
            projects_dir=base / "projects",
            archive_dir=base / "archive",
            detected_version=detected_version,
            all_installs=all_installs,
        )

    def apply_runtime_env(self) -> dict[str, str]:
        applied: dict[str, str] = {}
        if self.local_pack_dir.is_dir():
            os.environ["MULTISIM_MCP_TEMPLATE_DIR"] = str(self.local_pack_dir)
            applied["MULTISIM_MCP_TEMPLATE_DIR"] = str(self.local_pack_dir)
        if self.ewd_js is not None:
            os.environ["MULTISIM_MCP_EWD"] = str(self.ewd_js)
            applied["MULTISIM_MCP_EWD"] = str(self.ewd_js)
        if self.ewe_js is not None:
            os.environ["MULTISIM_MCP_EWE"] = str(self.ewe_js)
            applied["MULTISIM_MCP_EWE"] = str(self.ewe_js)
        return applied

    def summary(self) -> dict[str, object]:
        return {
            "root": str(self.root),
            "detected_version": self.detected_version,
            "all_installs": list(self.all_installs),
            "install_dir": str(self.install_dir),
            "multisim_exe_exists": self.executable.is_file(),
            "ms_interface_dll_exists": self.ms_interface_dll.is_file(),
            "samples_dir": str(self.samples_dir),
            "samples_dir_exists": self.samples_dir.is_dir(),
            "python_bits": struct.calcsize("P") * 8,
            "python32": str(self.python32),
            "python32_exists": self.python32.is_file(),
            "ngspice_exe": str(self.ngspice_exe) if self.ngspice_exe else None,
            "ewd_js": str(self.ewd_js) if self.ewd_js else None,
            "ewe_js": str(self.ewe_js) if self.ewe_js else None,
            "node_exe": str(self.node_exe) if self.node_exe else None,
            "local_pack_dir": str(self.local_pack_dir),
            "local_pack_files": len(list(self.local_pack_dir.glob("*"))) if self.local_pack_dir.is_dir() else 0,
            "parts_db": str(self.parts_db),
            "parts_db_exists": self.parts_db.is_file(),
            "projects_dir": str(self.projects_dir),
        }


def apply_runtime_env(root: Optional[Path | str] = None) -> Environment:
    env = Environment.discover(root)
    env.apply_runtime_env()
    return env
