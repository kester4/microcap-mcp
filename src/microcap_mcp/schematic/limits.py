"""[Limits]/[WaveForm] fixing for generated .cir files.

_finish() and its helpers: replace waveforms and limits for the
requested analyses, enable Dynamic display flags, write model lines
and (re)insert stepping.  Pure text edits, no template lookup.
"""

from __future__ import annotations

import re

from ..core.units import norm_meg


WAVEFORM_COLORS = ["#0000FF", "#FF0000", "#008000", "#FF00FF", "#FF8000", "#00FFFF"]


def _set_waveforms(text: str, analysis: str, xexp: str, yexprs: list[str],
                   xrng: str | None = None, yrng: str | None = None) -> str:
    """Replace all [WaveForm] blocks for *analysis* with one per expression.

    The first template block is cloned for each expression (AliasID
    1..n, colors cycle blue/red/green/...), matching the multi-curve
    plots used in lab work (e.g. v(V1) + v(R1), v(out) + ph(v(out))).
    """
    pattern = re.compile(
        r"\[WaveForm\]\nAnalysis=" + re.escape(analysis) + r"\n.*?(?=\n\[|\Z)", re.S
    )
    first = pattern.search(text)
    if not first:
        return text

    def make(idx: int, yexp: str) -> str:
        body = first.group(0)
        body = re.sub(r"^AliasID=.*$", f"AliasID={idx + 1}", body, flags=re.M)
        body = re.sub(r"^XExp=.*$", f"XExp={xexp}", body, flags=re.M)
        body = re.sub(r"^YExp=.*$", f"YExp={yexp}", body, flags=re.M)
        if xrng:
            body = re.sub(r"^XRng=.*$", f"XRng={xrng}", body, flags=re.M)
        if yrng:
            body = re.sub(r"^YRng=.*$", f"YRng={yrng}", body, flags=re.M)
        color = WAVEFORM_COLORS[idx % len(WAVEFORM_COLORS)]
        body = re.sub(r"^Line Color=.*$", f"Line Color={color}", body, flags=re.M)
        body = re.sub(r"^Text Color=.*$", f"Text Color={color}", body, flags=re.M)
        return body

    blocks = "\n".join(make(i, y) for i, y in enumerate(yexprs))
    state = {"done": False}

    def repl(m: re.Match) -> str:
        if state["done"]:
            return ""
        state["done"] = True
        return blocks

    return pattern.sub(repl, text)


def _insert_stepping(text: str, stepping: dict) -> str:
    """Insert a [Stepping] block before the first [Limits]."""
    block = (
        "[Stepping]\n"
        f"Analysis={stepping.get('analysis', 'Transient')}\n"
        "Index=1\nStatus=On\n"
        f"Parameter Type={stepping.get('parameter_type', 'Component')}\n"
        f"Name={stepping['name']}\n"
        f"Param={stepping.get('param', 'value')}\n"
        f"From={stepping['from']}\n"
        f"To={stepping['to']}\n"
        f"Value={stepping.get('value', stepping['from'])}\n\n"
    )
    idx = text.find("[Limits]")
    if idx < 0:
        return text
    return text[:idx] + block + text[idx:]


def _set_limits(text: str, analysis: str, values: dict[str, str]) -> str:
    """Update key=value pairs inside the first [Limits] for *analysis*."""
    def repl_section(m: re.Match) -> str:
        body = m.group(1)
        for key, value in values.items():
            if re.search(rf"^{re.escape(key)}=.*$", body, flags=re.M):
                body = re.sub(rf"^{re.escape(key)}=.*$", f"{key}={value}", body, flags=re.M)
            else:
                # Templates often carry only a subset (e.g. DynamicDC
                # has just PlaceText); add the missing keys.
                body = body.rstrip("\n") + f"\n{key}={value}\n"
        return body
    pattern = re.compile(
        r"(\[Limits\]\nAnalysis=" + re.escape(analysis) + r"\n.*?)(?=\n\[|\Z)", re.S
    )
    return pattern.sub(repl_section, text, count=1)


def _normalize_page_colors(text: str) -> str:
    """Use the hand-built-file display colors in the first [Page].

    Templates often carry red attribute text (#FF0000); the user's
    own .cir files use green attribute text, blue components and
    magenta node numbers.
    """
    page = re.compile(r"(\[Page\]\nIndex=0\n.*?)(?=\n\[Page\]|\n\[Text Area\]|\Z)", re.S)
    replacements = {
        "Attribute Text": "Height=-12,FStyle=0,Color=#008000,Name=Verdana",
        "Component Color": "#0000FF",
        "Grid Text Color": "Height=-12,FStyle=0,Color=#0000FF,Name=Verdana",
        "Node Number": "Height=-11,FStyle=0,Color=#FF00FF,Name=Arial",
    }

    def repl(m: re.Match) -> str:
        body = m.group(1)
        for key, value in replacements.items():
            body = re.sub(rf"^{re.escape(key)}=.*$", f"{key}={value}", body, flags=re.M)
        return body

    return page.sub(repl, text, count=1)


def _finish(out: str, analysis_limits: dict | None, model_lines: list[str] | None,
            plot_part: str, stepping: dict | None = None) -> str:
    """Fix waveforms/limits for requested analyses and write model lines."""
    out = _normalize_page_colors(out)
    # Hand-built files show node numbers by default; templates hide them.
    out = re.sub(r"^Show Nodes=False$", "Show Nodes=True", out, flags=re.M)
    # Likewise Dynamic DC/AC annotations: render_schematic only draws
    # node-voltage / current boxes when Show Voltages / Show Current
    # are on, and templates often have them off (past4 lab_3: the
    # generated .cir rendered without any dynamic values).
    out = re.sub(r"^Show Voltages=False$", "Show Voltages=True", out, flags=re.M)
    out = re.sub(r"^Show Current=False$", "Show Current=True", out, flags=re.M)
    # Analysis window background: some templates (Counter.cir etc.)
    # set the Transient page to black (#000000), so batch /IA plots
    # come out black-backed; hand-built files use white everywhere.
    out = re.sub(r"^Graph Background=.*$", "Graph Background=#FFFFFF",
                 out, flags=re.M)
    # Fix the waveforms for each requested analysis so the batch
    # run does not abort on a stale expression from the template.
    if analysis_limits:
        if "transient" in analysis_limits:
            lim = analysis_limits["transient"]
            tstop = lim.get("tstop", lim.get("tmax", "10m"))
            out = _set_limits(out, "Transient", {
                "TMax": str(tstop),
                "TStart": str(lim.get("tstart", 0)),
                "TStep": str(lim.get("tstep", 0)),
                "NPts": str(lim.get("npts", 51)),
                "Temp": str(lim.get("temp", 27)),
            })
            out = _set_waveforms(
                out, "Transient", "T",
                lim.get("waveforms") or [f"v({plot_part})"],
                f"{tstop},0",
                lim.get("yrng", "80,-80"),
            )
        if "ac" in analysis_limits:
            lim = analysis_limits["ac"]
            fmax, fmin = norm_meg(lim.get("fmax", "100k")), norm_meg(lim.get("fmin", 1))
            out = _set_limits(out, "AC", {
                "FRange": f"{fmax},{fmin}",
                "NPts": str(lim.get("npts", 101)),
                "Sweep type": str(lim.get("sweep", "Log")),
                "Temp": str(lim.get("temp", 27)),
            })
            out = _set_waveforms(
                out, "AC", "F",
                lim.get("waveforms") or [f"v({plot_part})"],
                xrng=f"{fmax},{fmin}",
                yrng=lim.get("yrng"),
            )
        if "dc" in analysis_limits:
            lim = analysis_limits["dc"]
            dc_values: dict[str, str] = {
                "I1Range": f"{lim.get('stop', 5)},{lim.get('start', 0)},{lim.get('step', 1)}",
                "NPts": str(lim.get("npts", 51)),
                "Temp": str(lim.get("temp", 27)),
            }
            # Without a sweep variable the batch run fails with
            # "Error Source not found. For Limit Field: Variable 1 Name".
            source = lim.get("source") or lim.get("variable1") or lim.get("var")
            if source:
                dc_values["I1"] = str(source)
            out = _set_limits(out, "DC", dc_values)
            out = _set_waveforms(
                out, "DC", "DCINPUT1",
                lim.get("waveforms") or [f"v({plot_part})"],
                xrng=f"{lim.get('stop', 5)},{lim.get('start', 0)}",
                yrng=lim.get("yrng"),
            )
        if "dynamicac" in analysis_limits:
            lim = analysis_limits["dynamicac"]
            out = _set_limits(out, "DynamicAC", {
                "Temp": str(lim.get("temp", 27)),
                "FreqList": str(lim.get("freq", 50)),
                "SliderPer": str(lim.get("slider_per", 10)),
                "FirstValueDisplay": str(lim.get("first_display", "Mag")),
                "SecondValueDisplay": str(lim.get("second_display", "PhaseDeg")),
            })
        if "dynamicdc" in analysis_limits:
            lim = analysis_limits["dynamicdc"]
            out = _set_limits(out, "DynamicDC", {
                "Temp": str(lim.get("temp", 27)),
                "SliderPer": str(lim.get("slider_per", 10)),
            })
    if model_lines:
        # Write model lines into the first [Text Area] (Page=1)
        def repl_text_area(m: re.Match) -> str:
            body = m.group(0)
            lines = [line for line in body.splitlines() if not line.startswith("Text=")]
            for model in model_lines:
                lines.append(f"Text={model}")
            return "\n".join(lines)
        out = re.sub(r"\[Text Area\]\nSection=0\nPage=1\n.*?(?=\n\[|\Z)", repl_text_area, out, count=1, flags=re.S)
    # Drop template [Stepping] blocks (they reference components of
    # the template circuit, e.g. THY2's RT, and abort the run).
    out = re.sub(r"\n\[Stepping\]\n.*?(?=\n\[|\Z)", "", out, flags=re.S)
    if stepping:
        out = _insert_stepping(out, stepping)
    return out

