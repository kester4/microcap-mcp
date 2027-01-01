"""Run Micro-Cap in batch mode (``mc12 @batch.bat``).

Empirically verified batch grammar for Micro-Cap 12.2: every batch
line must end with an image command (``/IA``, ``/IC``, ``/IP``,
``/IF``, ``/I3``, ``/IH``), otherwise the run is rejected with
"Did not specify what to run".  Global flags ``/S`` (save analysis)
and ``/quiet`` go on the program command line, not in the batch
file.  Numeric output goes to ``<circuit>.TNO/.ANO/.DNO`` (or the
``/NOF`` name), the run log to ``<batch>.DOC``.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from . import numeric
from ..core.config import MicroCapInstall
from ..core.cirfile import parse_cir

ANALYSIS_FLAGS = {
    "transient": "/T",
    "ac": "/A",
    "dc": "/D",
    "hd": "/HD",
    "harmonic_distortion": "/HD",
    "id": "/ID",
    "intermodulation": "/ID",
    "stability": "/STABILITY",
    "wc": "/WC",
    "worst_case": "/WC",
}

EXT_BY_FLAG = {"/T": "TNO", "/A": "ANO", "/D": "DNO", "/HD": "HNO",
               "/ID": "INO", "/STABILITY": "SNO", "/WC": "OWC"}


def analysis_page_name(circuit_path: Path) -> str:
    if circuit_path.suffix.lower() == ".cir":
        try:
            pages = _apage_names(circuit_path)
            if pages:
                return next(iter(pages.values()))
        except OSError:
            pass
    return "MAIN"


def build_batch_lines(
    circuit_name: str,
    analyses: list[str],
    defs: list[dict] | None = None,
    nof: str | None = None,
    image_output: str | dict[str, str] = "plot.jpg",
    wc_output: str | None = None,
    pages: dict[str, str] | None = None,
) -> list[str]:
    """One batch line per analysis, each ending with /IA.

    image_output may be a single filename (all analyses share it) or
    a dict keyed by analysis name so multi-analysis runs keep one
    plot file per analysis instead of overwriting each other.
    """
    lines: list[str] = []
    for analysis in analyses:
        flag = ANALYSIS_FLAGS.get(analysis.lower())
        if not flag:
            raise ValueError(f"unsupported batch analysis: {analysis}")
        page = (pages or {}).get(analysis.lower(), "MAIN")
        output = image_output.get(analysis.lower(), "plot.jpg") \
            if isinstance(image_output, dict) else image_output
        parts = [circuit_name]
        for d in defs or []:
            parts.append(f'/DEF "{d["name"]} {d["value"]}"')
        # /NOF is accepted by the API but Micro-Cap 12.2 ignores it
        # (verified: the numeric file is always named after the
        # circuit stem), so it is not emitted.
        parts.append(flag)
        if flag == "/WC":
            if not wc_output:
                raise ValueError("worst_case analysis requires wc_output (expression)")
            parts.append(f"/Output={wc_output}")
        parts.append(f'/IA Page="{page}" Output="{output}"')
        lines.append(" ".join(parts))
    return lines


def _find_output_file(directory: Path, stem: str, ext: str) -> Path | None:
    matches = [p for p in directory.iterdir()
               if p.is_file() and p.stem.lower() == stem.lower()
               and p.suffix.lower() == "." + ext.lower()]
    if not matches:
        return None
    # Prefer the freshest file: a stale <nof>.TNO from an earlier run
    # must never shadow the file this run just produced.
    return max(matches, key=lambda p: p.stat().st_mtime)


def _apage_names(circuit_path: Path) -> dict[str, str]:
    """Map analysis key (transient/ac/dc) to the first [APage] Name in a .cir."""
    try:
        text = circuit_path.read_text(errors="ignore")
    except OSError:
        return {}
    by_analysis = {"transient": "Transient", "ac": "AC", "dc": "DC"}
    pages: dict[str, str] = {}
    # .cir files separate entries with blank lines, so allow any
    # whitespace between the [APage] header and its fields.
    for m in re.finditer(
            r"\[APage\]\s*Analysis=(\w+)\s*Name=\"?([^\n\"]+)\"?", text):
        for key, name in by_analysis.items():
            if m.group(1).lower() == name.lower() and key not in pages:
                pages[key] = m.group(2).strip()
    return pages


def run_batch(
    install: MicroCapInstall,
    circuit_path: Path,
    analyses: list[str],
    defs: list[dict] | None = None,
    nof: str | None = None,
    save_analysis: bool = False,
    timeout: int = 120,
    wc_output: str | None = None,
) -> dict:
    if not install.exe:
        return {"ok": False, "error": "Micro-Cap executable not found", "install": install.to_dict()}
    circuit_path = Path(circuit_path).resolve()
    if not circuit_path.is_file():
        return {"ok": False, "error": f"circuit file not found: {circuit_path}"}
    workdir = circuit_path.parent
    batch_name = f"{circuit_path.stem}_batch.bat"
    batch_path = workdir / batch_name
    # One plot file per analysis when running several, so later
    # analyses do not overwrite earlier plots.
    if len(analyses) > 1:
        image_outputs: str | dict[str, str] = {
            a.lower(): f"{circuit_path.stem}_{a.lower()}_plot.jpg" for a in analyses
        }
    else:
        image_outputs = f"{circuit_path.stem}_plot.jpg"
    pages = _apage_names(circuit_path) if circuit_path.suffix.lower() == ".cir" else {}
    lines = build_batch_lines(circuit_path.name, analyses, defs, nof, image_outputs, wc_output, pages)
    # Park any previous plot image: on a failed run Micro-Cap may
    # overwrite it with an empty plot, destroying the last good one.
    backups: dict[str, Path] = {}
    for name in ({image_outputs} if isinstance(image_outputs, str) else set(image_outputs.values())):
        target = workdir / name
        if target.is_file():
            backup = target.with_name(target.stem + ".prev" + target.suffix)
            target.replace(backup)
            backups[str(target)] = backup
    # Remove stale numeric outputs for this circuit/nof before the
    # run: Micro-Cap ignores /NOF and names the output after the
    # circuit stem, so a leftover <nof>.<ext> would otherwise be
    # parsed as if it were this run's result.
    for stem in {circuit_path.stem, nof} - {None}:
        for analysis in analyses:
            ext = EXT_BY_FLAG.get(ANALYSIS_FLAGS.get(analysis.lower(), ""), "")
            stale = _find_output_file(workdir, stem, ext) if ext else None
            if stale:
                stale.unlink(missing_ok=True)
    batch_path.write_text("\r\n".join(lines) + "\r\n", encoding="ascii")
    args = [str(install.exe)]
    if save_analysis:
        args.append("/S")
    # NOTE: /quiet suppresses /IA image output, so it must not be used
    # when plot images are wanted (they are always requested).
    args.append("@" + str(batch_path))
    try:
        proc = subprocess.run(args, cwd=str(workdir), capture_output=True, text=True, timeout=timeout)
        exit_code = proc.returncode
        timed_out = False
    except subprocess.TimeoutExpired:
        exit_code = None
        timed_out = True
    doc_path = workdir / (batch_path.stem + ".DOC")
    doc_text = doc_path.read_text(errors="ignore") if doc_path.is_file() else ""
    doc = numeric.parse_batch_doc(doc_text) if doc_text else {}
    outputs: dict[str, dict] = {}
    for analysis in analyses:
        flag = ANALYSIS_FLAGS.get(analysis.lower())
        ext = EXT_BY_FLAG.get(flag or "", "TNO")
        # Micro-Cap sometimes names the numeric file after the circuit
        # even when /NOF was given; fall back to the circuit stem.
        out_file = _find_output_file(workdir, nof or circuit_path.stem, ext)
        if not out_file and nof:
            out_file = _find_output_file(workdir, circuit_path.stem, ext)
        if out_file:
            outputs[analysis] = {
                "file": str(out_file),
                "parsed": numeric.parse_numeric_output(out_file.read_text(errors="ignore")),
            }
        else:
            outputs[analysis] = {"file": None, "parsed": None}
    images: dict[str, str | None] = {}
    for analysis in analyses:
        name = image_outputs[analysis.lower()] if isinstance(image_outputs, dict) \
            else image_outputs
        found = _find_output_file(workdir, Path(name).stem, "jpg")
        images[analysis] = str(found) if found else None
    first_image = next((v for v in images.values() if v), None)
    ok = (not timed_out) and bool(doc.get("simulations")) and not doc.get("errors")
    if not ok:
        # Failed run: drop whatever plot was (re)written and restore
        # the previous good image, if there was one.
        for target_name, backup in backups.items():
            target = Path(target_name)
            if target.is_file():
                target.unlink()
            backup.replace(target)
        images = {k: str(Path(v)) if v and Path(v).is_file() else None
                  for k, v in images.items()}
        first_image = next((v for v in images.values() if v), None)
    else:
        for backup in backups.values():
            backup.unlink(missing_ok=True)
    result = {
        "ok": ok,
        "timed_out": timed_out,
        "exit_code": exit_code,
        "circuit": str(circuit_path),
        "batch_file": str(batch_path),
        "batch_lines": lines,
        "doc_file": str(doc_path) if doc_path.is_file() else None,
        "doc": doc,
        "outputs": outputs,
        "images": images,
        "image": first_image,
    }
    if nof and ok:
        # Micro-Cap ignores /NOF (numeric output is named after the
        # circuit stem), so rename the generated file ourselves -
        # callers can then use nof for non-overwriting runs.
        for entry in outputs.values():
            f = entry.get("file")
            if f and Path(f).stem.lower() != nof.lower():
                dest = Path(f).with_name(f"{nof}{Path(f).suffix}")
                Path(f).replace(dest)
                entry["file"] = str(dest)
    return result
