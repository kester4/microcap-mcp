"""Micro-Cap installation detection and configuration.

Micro-Cap 12 stores absolute paths to its component/shape/title-block
files in ``<install>/mcap.dat`` (keys COMPONENT_FILE, SHAPE_FILE,
TITLE_BLOCK_FILE).  If the program was moved after installation, those
paths go stale and every batch run fails with
``No such file or directory '<old>\\standard.shp'``.  This module
detects that situation; :func:`repair_mcap_dat_paths` fixes it (with a
backup) and is only ever called from the explicit MCP repair tool.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_CANDIDATES = [
    r"C:\MC12",
    r"C:\forcpp\past\Micro-Cap 12.2.0.5",
    r"C:\Micro-Cap 12.2.0.5",
    r"C:\Program Files\Micro-Cap",
    r"C:\Program Files (x86)\Micro-Cap",
]


def _env_path(name: str) -> Path | None:
    v = os.environ.get(name)
    return Path(v) if v else None


@dataclass
class MicroCapInstall:
    home: Path | None = None
    exe64: Path | None = None
    exe32: Path | None = None
    mcap_dat: Path | None = None
    data_dir: Path | None = None
    library_dir: Path | None = None
    broken_paths: list[dict] = field(default_factory=list)

    @property
    def exe(self) -> Path | None:
        return self.exe64 or self.exe32

    @property
    def found(self) -> bool:
        return self.exe is not None

    def to_dict(self) -> dict:
        return {
            "found": self.found,
            "home": str(self.home) if self.home else None,
            "exe": str(self.exe) if self.exe else None,
            "exe64": str(self.exe64) if self.exe64 else None,
            "exe32": str(self.exe32) if self.exe32 else None,
            "mcap_dat": str(self.mcap_dat) if self.mcap_dat else None,
            "data_dir": str(self.data_dir) if self.data_dir else None,
            "library_dir": str(self.library_dir) if self.library_dir else None,
            "broken_paths": self.broken_paths,
        }


def _check_broken_paths(home: Path) -> list[dict]:
    dat = home / "mcap.dat"
    if not dat.is_file():
        return []
    broken: list[dict] = []
    try:
        text = dat.read_text(errors="ignore")
    except OSError:
        return []
    for line in text.splitlines():
        for key in ("COMPONENT_FILE", "SHAPE_FILE", "TITLE_BLOCK_FILE"):
            if line.startswith(key + "="):
                value = line.split("=", 1)[1].strip()
                if value and not Path(value).is_file():
                    broken.append({"key": key, "path": value})
    return broken


def detect_install() -> MicroCapInstall:
    candidates: list[Path] = []
    env_home = _env_path("MICROCAP_HOME")
    if env_home:
        candidates.append(env_home)
    candidates += [Path(p) for p in DEFAULT_CANDIDATES]
    # Fallback: scan common roots for mc12_64.exe
    for root in (Path(r"C:\MC12"), Path(r"C:\forcpp")):
        if root.is_dir():
            for p in root.glob("*/mc12_64.exe"):
                candidates.append(p.parent)
    seen: set[str] = set()
    for home in candidates:
        if str(home).lower() in seen:
            continue
        seen.add(str(home).lower())
        exe64 = home / "mc12_64.exe"
        exe32 = home / "mc12.exe"
        if exe64.is_file() or exe32.is_file():
            inst = MicroCapInstall(
                home=home,
                exe64=exe64 if exe64.is_file() else None,
                exe32=exe32 if exe32.is_file() else None,
                mcap_dat=home / "mcap.dat" if (home / "mcap.dat").is_file() else None,
                data_dir=home / "DATA" if (home / "DATA").is_dir() else None,
                library_dir=home / "LIBRARY" if (home / "LIBRARY").is_dir() else None,
            )
            inst.broken_paths = _check_broken_paths(home)
            return inst
    return MicroCapInstall()


def repair_mcap_dat_paths(install: MicroCapInstall) -> dict:
    """Point COMPONENT_FILE/SHAPE_FILE/TITLE_BLOCK_FILE at the real home.

    A backup ``mcap.dat.bak-agent`` is written next to the original.
    """
    if not install.home or not install.mcap_dat:
        return {"ok": False, "error": "Micro-Cap installation not found"}
    dat = install.mcap_dat
    backup = dat.with_name("mcap.dat.bak-agent")
    if not backup.exists():
        shutil.copy2(dat, backup)
    text = dat.read_text(errors="ignore")
    replacements = {
        "COMPONENT_FILE": install.home / "Standard.cmp",
        "SHAPE_FILE": install.home / "standard.shp",
        "TITLE_BLOCK_FILE": install.home / "standard.tbk",
    }
    lines = []
    changed = []
    for line in text.splitlines():
        done = False
        for key, target in replacements.items():
            if line.startswith(key + "=") and Path(line.split("=", 1)[1].strip()) != target:
                lines.append(f"{key}={target}")
                changed.append(key)
                done = True
                break
        if not done:
            lines.append(line)
    dat.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    return {
        "ok": True,
        "backup": str(backup),
        "changed": changed,
        "remaining_broken": _check_broken_paths(install.home),
    }


def workdir() -> Path:
    """Default directory for generated circuits and analysis output."""
    env = _env_path("MICROCAP_WORKDIR")
    if env:
        return env
    return Path.cwd() / "out" / "microcap"


def ensure_workdir() -> Path:
    d = workdir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def safe_output_path(filename: str, subdir: str | None = None) -> Path:
    """Resolve *filename* inside the workdir (no path traversal)."""
    root = ensure_workdir()
    dest = (root / subdir / filename) if subdir else (root / filename)
    dest = dest.resolve()
    if root.resolve() not in dest.parents and dest != root.resolve():
        raise ValueError(f"output path escapes workdir: {filename}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    return dest
