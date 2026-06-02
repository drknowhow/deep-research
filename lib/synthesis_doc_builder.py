"""synthesis_doc_builder — build a formatted .docx synthesis with optional upload.

Reference implementation for the ``deep_research`` protocol's Phase 4
synthesis artifact. Replaces the prior "append plain text" path, which
produced unstructured docs without visuals, tables, or heading hierarchy.

The helper takes structured synthesis content (sections, cited rows with
effect_size + quote_span, corpus counts) and produces a Word ``.docx``
that contains:

  - Native Word heading hierarchy (Heading 1/2/3).
  - Effect-size summary table (native Word table — converts to a real
    Google Docs table on upload, not ASCII).
  - Forest plot of point estimates + 95% CIs across cited quantitative rows.
  - PRISMA-style flow diagram for Pass-1 → Pass-2 selected → retrieved → cited.
  - Stance × evidence-tier heat-table for corpus composition.
  - Blockquote-styled verbatim quote_span snippets per cited row.
  - References list with DOI per row.

Optional upload is handled via dependency injection — pass an ``uploader``
callable to :func:`build_synthesis_doc` and the local ``.docx`` will be
shipped wherever you wire it (Google Drive, S3, internal API). The local
file is always retained.

Soft imports: ``matplotlib`` and ``python-docx`` are NOT mandatory runtime
deps. Install them via the ``[viz]`` extra::

    pip install "deep-research[viz]"

The helpers raise a clear ``RuntimeError`` if either is missing, rather
than ImportError-ing at module load time.

Usage (orchestrator-side)::

    from lib.synthesis_doc_builder import (
        SynthesisInputs, CitedEvidence, ForestRow, build_synthesis_doc,
    )

    def my_uploader(local_path, name, mime_type):
        # ship to Drive / S3 / wherever
        return {"doc_id": "...", "web_url": "https://..."}

    result = build_synthesis_doc(
        SynthesisInputs(...),
        uploader=my_uploader,
    )
    # result['local_docx_path']
    # result['doc_id']  -> uploader-provided id (None if no uploader)
    # result['web_url'] -> uploader-provided URL (None if no uploader)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Sequence


# ────────────────────────────────────────────────────────────────────────────
# Uploader contract (dependency injection)
# ────────────────────────────────────────────────────────────────────────────

# An uploader is any callable matching:
#   uploader(local_path: Path, name: str, mime_type: str) -> dict
# The returned dict SHOULD include "doc_id" and "web_url" when upload
# succeeds. Any extra keys are merged into the build result.
Uploader = Callable[[Path, str, str], dict]

_DOCX_MIME = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)


# ────────────────────────────────────────────────────────────────────────────
# Data model — what the synthesizer hands us
# ────────────────────────────────────────────────────────────────────────────


@dataclass
class CitedEvidence:
    """One cited row from research_evidence."""
    study_label: str             # e.g. "Smith et al."
    year: int                    # 2026
    design: str                  # "Meta-analysis (10 RCTs, n=85,829)"
    outcome: str                 # "All-cause mortality"
    estimate_str: str            # "RR 0.98 (0.89–1.07)"
    population: str              # "Strict primary prevention"
    doi: str                     # "10.x/example"
    quote_span: str              # verbatim quote from the source
    is_acm_no_benefit: bool = False   # True → table cell shaded warning-color


@dataclass
class ForestRow:
    """One row on the forest plot."""
    label: str                   # "Smith 2026 (k=10, n=85,829)"
    metric: str                  # "RR" / "OR" / "HR"
    point: float                 # 0.98
    ci_low: float                # 0.89
    ci_high: float               # 1.07


@dataclass
class BodySection:
    """A thematic body section with prose + optional verbatim quote + source."""
    heading: str
    prose: str                                   # one or more paragraphs (\n\n separates)
    quote: Optional[str] = None                  # verbatim quote_span
    quote_source: Optional[str] = None           # e.g. "— Smith 2026, DOI:..."


@dataclass
class PrismaCounts:
    """PRISMA-style flow counts."""
    pass1_total: int
    pass2_selected: int
    pass2_retrieved_full_text: int
    pass2_abstract_only: int
    pass2_unavailable: int
    cited: int


@dataclass
class StanceTierMatrix:
    """4×4 matrix of corpus composition. Rows = stances, columns = tiers."""
    # Order: stances ["background","supports","refutes","mixed"];
    #        tiers   ["Tier 1","Tier 2","Tier 3","Tier 4"]
    stances: list[str] = field(default_factory=lambda: ["background", "supports", "refutes", "mixed"])
    tiers:   list[str] = field(default_factory=lambda: ["Tier 1\nmeta-analysis / RCT", "Tier 2", "Tier 3", "Tier 4"])
    counts:  list[list[int]] = field(default_factory=list)   # 4 rows × 4 cols


@dataclass
class PriorVersion:
    """One earlier synthesis revision, surfaced in the lineage block."""
    doc_id: str
    doc_url: str
    headline: Optional[str] = None
    completed_at: Optional[str] = None    # iso timestamp string
    mode: str = "original"                # original | refresh | deepen | rescope | critique


@dataclass
class SynthesisInputs:
    """Everything the helper needs to produce a synthesis doc."""
    project_id: str                              # research_projects.id
    project_slug: str                            # short identifier
    title: str                                   # main doc title
    subtitle: str                                # one-line subtitle (italic)
    question: str                                # verbatim PICO question
    headline_paragraphs: list[str]               # 2–4 paragraphs of headline answer
    calibrated_bottom_line: str                  # one-sentence calibrated takeaway
    cited: list[CitedEvidence]                   # for the effect-size table
    forest_acm: list[ForestRow]                  # top panel of forest plot
    forest_mace: list[ForestRow] = field(default_factory=list)   # bottom panel (optional)
    body_sections: list[BodySection] = field(default_factory=list)
    stance_tier: Optional[StanceTierMatrix] = None     # heat-table input (optional)
    prisma: Optional[PrismaCounts] = None              # PRISMA flow (optional)
    limitations: list[str] = field(default_factory=list)
    bottom_line_paragraphs: list[str] = field(default_factory=list)
    references: list[str] = field(default_factory=list)   # full citations
    # ── Lineage (populated when this synthesis is a continuation, not v1) ──
    prior_versions: list[PriorVersion] = field(default_factory=list)
    change_summary: Optional[str] = None               # "what changed since v<N>"
    continuation_mode: Optional[str] = None            # refresh|deepen|rescope|critique
    # ── Output config ──
    output_dir: Optional[str] = None                   # where to stash docx + PNGs
    upload_name: Optional[str] = None                  # name handed to the uploader; defaults to "SYNTHESIS__<slug>"


# ────────────────────────────────────────────────────────────────────────────
# Soft-import guards
# ────────────────────────────────────────────────────────────────────────────


def _import_matplotlib():
    try:
        import matplotlib                      # noqa: F401
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt        # noqa: F401
        import matplotlib.patches              # noqa: F401
        import matplotlib.colors               # noqa: F401
        import numpy as np                     # noqa: F401
    except ImportError as e:
        raise RuntimeError(
            "synthesis_doc_builder requires matplotlib + numpy. "
            "Install via `pip install \"deep-research[viz]\"`. "
            f"Underlying ImportError: {e}"
        )


def _import_docx():
    try:
        import docx                            # noqa: F401
        from docx.shared import Pt             # noqa: F401
    except ImportError as e:
        raise RuntimeError(
            "synthesis_doc_builder requires python-docx. "
            "Install via `pip install \"deep-research[viz]\"`. "
            f"Underlying ImportError: {e}"
        )


# ────────────────────────────────────────────────────────────────────────────
# Plot builders
# ────────────────────────────────────────────────────────────────────────────


def render_forest_plot(
    acm: Sequence[ForestRow],
    mace: Sequence[ForestRow],
    output_path: Path,
    title: str = "Forest plot — effect estimates with 95% CI",
) -> Path:
    """Render a one- or two-panel forest plot to PNG. Returns the path."""
    _import_matplotlib()
    import matplotlib.pyplot as plt
    import numpy as np

    panels = [("All-cause mortality / primary outcome", acm)]
    if mace:
        panels.append(("Secondary outcomes (MACE / MI / stroke / revasc)", mace))
    height = 1.4 + 0.55 * sum(len(p[1]) for p in panels) + 1.6 * (len(panels) - 1)
    fig, axes = plt.subplots(
        len(panels), 1, figsize=(10, max(4.0, height)),
        gridspec_kw={"height_ratios": [max(2, len(p[1])) for p in panels]},
    )
    if len(panels) == 1:
        axes = [axes]

    for ax, (subtitle, rows) in zip(axes, panels):
        rows = list(rows)
        n = len(rows)
        ys = np.arange(n)[::-1]
        # Figure out x-limits dynamically (with sensible log defaults).
        lo_min = min(r.ci_low for r in rows) if rows else 0.5
        hi_max = max(r.ci_high for r in rows) if rows else 2.0
        xlim = (max(0.3, lo_min * 0.85), min(3.0, hi_max * 1.15))
        for y, r in zip(ys, rows):
            color = "#2a8f3e" if r.ci_high < 1.0 else ("#b8443e" if r.ci_low > 1.0 else "#555555")
            ax.plot([r.ci_low, r.ci_high], [y, y], color=color, lw=2.2, solid_capstyle="round")
            ax.plot([r.point], [y], marker="s", markersize=11,
                    color=color, markeredgecolor="black", markeredgewidth=0.5)
            ax.text(xlim[1] * 1.02, y,
                    f"  {r.metric} {r.point:.2f} ({r.ci_low:.2f}–{r.ci_high:.2f})",
                    va="center", ha="left", fontsize=9, family="monospace")
        ax.axvline(1.0, color="black", lw=0.9, linestyle="--", alpha=0.7)
        ax.set_yticks(ys)
        ax.set_yticklabels([r.label for r in rows], fontsize=9)
        ax.set_xlim(*xlim)
        ax.set_xscale("log")
        ax.set_xlabel("Effect estimate (log scale) — point + 95% CI", fontsize=9)
        ax.set_title(subtitle, fontsize=11, fontweight="bold", loc="left")
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    fig.suptitle(title, fontsize=12, fontweight="bold", y=0.995)
    plt.tight_layout(rect=(0, 0, 1, 0.97))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(output_path, dpi=180, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return output_path


def render_prisma_flow(counts: PrismaCounts, output_path: Path, title: str = "PRISMA-style flow") -> Path:
    """Render a PRISMA-style 4-stage flow diagram to PNG."""
    _import_matplotlib()
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyBboxPatch

    fig, ax = plt.subplots(figsize=(9, 8))
    ax.set_xlim(0, 10); ax.set_ylim(0, 12); ax.axis("off")

    def box(x, y, w, h, text, fc="#dfeaf7", ec="#1f4e79"):
        rect = FancyBboxPatch((x - w/2, y - h/2), w, h,
                              boxstyle="round,pad=0.05,rounding_size=0.15",
                              linewidth=1.3, edgecolor=ec, facecolor=fc)
        ax.add_patch(rect)
        ax.text(x, y, text, ha="center", va="center", fontsize=10)

    def label_box(x, y, w, h, text):
        rect = FancyBboxPatch((x - w/2, y - h/2), w, h,
                              boxstyle="round,pad=0.05,rounding_size=0.15",
                              linewidth=1.3, edgecolor="#1f4e79", facecolor="#1f4e79")
        ax.add_patch(rect)
        ax.text(x, y, text, color="white", ha="center", va="center",
                fontsize=11, fontweight="bold")

    label_box(2, 11.2, 3.4, 0.7, "Identification")
    label_box(2,  8.6, 3.4, 0.7, "Screening")
    label_box(2,  5.8, 3.4, 0.7, "Eligibility")
    label_box(2,  2.5, 3.4, 0.7, "Included (cited)")

    box(6.5, 11.2, 4.6, 0.95,
        f"Pass-1 corpus assembled\n(Scout · Skeptic · Methodologist)\nn = {counts.pass1_total} evidence rows")
    box(6.5,  8.6, 4.6, 0.95,
        f"Pass-2 candidates selected\n(top-ranked by stance × tier × methodology)\nn = {counts.pass2_selected}")
    box(6.5,  5.8, 4.6, 1.30,
        f"Pass-2 full-text retrieval\nRetrieved (full text): {counts.pass2_retrieved_full_text}\n"
        f"Abstract only: {counts.pass2_abstract_only}\n"
        f"Paywalled / failed: {counts.pass2_unavailable}")
    box(6.5,  2.5, 4.6, 0.95,
        f"Directly cited in synthesis\n(verbatim quote_span + numerics)\nn = {counts.cited}")

    for y1, y2 in [(10.7, 9.1), (8.1, 6.5), (5.1, 3.0)]:
        ax.annotate("", xy=(6.5, y2), xytext=(6.5, y1),
                    arrowprops=dict(arrowstyle="->", lw=1.4, color="#333"))

    not_selected = max(0, counts.pass1_total - counts.pass2_selected)
    ax.annotate("", xy=(8.9, 8.6), xytext=(8.9, 11.0),
                arrowprops=dict(arrowstyle="-", lw=0.8, color="#888"))
    ax.text(9.4, 9.9, f"{not_selected} not selected\n(stance · tier · scope)",
            fontsize=8.5, color="#666", va="center")
    not_cited = max(0, counts.pass2_retrieved_full_text + counts.pass2_abstract_only - counts.cited)
    ax.annotate("", xy=(8.9, 2.5), xytext=(8.9, 5.0),
                arrowprops=dict(arrowstyle="-", lw=0.8, color="#888"))
    ax.text(9.4, 3.7,
            f"{not_cited} retrieved but\nnot quotable\nfor primary outcome",
            fontsize=8.5, color="#666", va="center")

    ax.set_title(title, fontsize=12, fontweight="bold", loc="left")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(output_path, dpi=180, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return output_path


def render_stance_heat(matrix: StanceTierMatrix, output_path: Path,
                       title: str = "Corpus composition — stance × evidence tier") -> Path:
    """Render the stance × tier heat-table to PNG."""
    _import_matplotlib()
    import matplotlib.pyplot as plt
    import matplotlib.colors as mcolors
    import numpy as np

    arr = np.array(matrix.counts) if matrix.counts else np.zeros((len(matrix.stances), len(matrix.tiers)), dtype=int)
    fig, ax = plt.subplots(figsize=(8, 4))
    cmap = mcolors.LinearSegmentedColormap.from_list("custom", ["#f5f7fa", "#1f4e79"])
    ax.imshow(arr, cmap=cmap, aspect="auto")
    ax.set_xticks(range(len(matrix.tiers)))
    ax.set_xticklabels(matrix.tiers, fontsize=9)
    ax.set_yticks(range(len(matrix.stances)))
    ax.set_yticklabels(matrix.stances, fontsize=10)
    cap = max(arr.max() if arr.size else 1, 1)
    for i in range(len(matrix.stances)):
        for j in range(len(matrix.tiers)):
            v = int(arr[i, j])
            color = "white" if v > cap * 0.45 else "black"
            ax.text(j, i, str(v), ha="center", va="center", color=color,
                    fontsize=11, fontweight="bold" if v > 0 else "normal")
    ax.set_title(f"{title} (n={int(arr.sum())})", fontsize=11, fontweight="bold", loc="left")
    plt.tight_layout()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(output_path, dpi=180, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return output_path


# ────────────────────────────────────────────────────────────────────────────
# docx assembly
# ────────────────────────────────────────────────────────────────────────────


def _set_cell_bg(cell, hex_color: str) -> None:
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color)
    tc_pr.append(shd)


def build_docx(inputs: SynthesisInputs, plots: dict[str, Path], docx_path: Path) -> Path:
    """Build the .docx synthesis. `plots` keys: 'forest', 'prisma', 'heat' (optional)."""
    _import_docx()
    from docx import Document
    from docx.shared import Pt, Inches, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_ALIGN_VERTICAL

    doc = Document()
    for section in doc.sections:
        section.left_margin = Inches(0.9)
        section.right_margin = Inches(0.9)
        section.top_margin = Inches(0.8)
        section.bottom_margin = Inches(0.8)
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)

    # ---- Title block
    t = doc.add_heading(inputs.title, level=0)
    t.alignment = WD_ALIGN_PARAGRAPH.LEFT
    sub = doc.add_paragraph()
    r = sub.add_run(inputs.subtitle)
    r.italic = True
    r.font.size = Pt(12)
    r.font.color.rgb = RGBColor(0x55, 0x55, 0x55)

    meta = doc.add_paragraph()
    meta.add_run("Project id: ").bold = True
    meta.add_run(f"{inputs.project_id}    ")
    meta.add_run("Slug: ").bold = True
    meta.add_run(f"{inputs.project_slug}")

    # ---- Continuation banner + Prior versions (only when this is v2+)
    if inputs.prior_versions or inputs.continuation_mode or inputs.change_summary:
        doc.add_heading("Revision context", level=1)
        if inputs.continuation_mode:
            banner = doc.add_paragraph()
            br = banner.add_run(
                f"This synthesis is a continuation of an earlier deep_research project "
                f"(mode: {inputs.continuation_mode}). The prior versions of the "
                f"synthesis are preserved and listed below."
            )
            br.italic = True
        if inputs.change_summary:
            sp = doc.add_paragraph()
            sp.add_run("What changed since the previous version: ").bold = True
            sp.add_run(inputs.change_summary)
        if inputs.prior_versions:
            sub = doc.add_paragraph()
            sub.add_run("Prior versions").bold = True
            for v in inputs.prior_versions:
                p = doc.add_paragraph(style="List Bullet")
                tag = f"[{v.mode}]"
                when = f" — completed {v.completed_at}" if v.completed_at else ""
                head = f" — \u201c{v.headline}\u201d" if v.headline else ""
                p.add_run(f"{tag}{when}{head}  ")
                link = p.add_run(v.doc_url or f"https://docs.google.com/document/d/{v.doc_id}/edit")
                link.italic = True
                link.font.color.rgb = RGBColor(0x1F, 0x4E, 0x79)

    # ---- Question + Headline
    doc.add_heading("Question", level=1)
    q = doc.add_paragraph()
    qr = q.add_run(inputs.question)
    qr.italic = True

    doc.add_heading("Headline answer", level=1)
    for p in inputs.headline_paragraphs:
        doc.add_paragraph(p)
    if inputs.calibrated_bottom_line:
        p = doc.add_paragraph()
        p.add_run("Calibrated bottom line: ").bold = True
        p.add_run(inputs.calibrated_bottom_line)

    # ---- Effect-size table
    if inputs.cited:
        doc.add_heading("Effect-size summary — cited evidence", level=1)
        doc.add_paragraph(
            "All numerics below are verbatim from the cited row's quote_span field in "
            "research_evidence. DOIs link to source."
        )
        cols = ("Study", "Year", "Design", "Outcome", "Estimate (95% CI)", "Population")
        tbl = doc.add_table(rows=len(inputs.cited) + 1, cols=len(cols))
        tbl.style = "Light Grid Accent 1"
        widths = [Inches(1.2), Inches(0.5), Inches(1.7), Inches(1.1), Inches(1.6), Inches(1.4)]
        for j, col in enumerate(cols):
            cell = tbl.rows[0].cells[j]
            cell.width = widths[j]
            p = cell.paragraphs[0]
            run = p.add_run(col)
            run.bold = True
            run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
            run.font.size = Pt(10)
            _set_cell_bg(cell, "1F4E79")
        for i, c in enumerate(inputs.cited, start=1):
            row = tbl.rows[i].cells
            for j, val in enumerate([c.study_label, str(c.year), c.design, c.outcome,
                                     c.estimate_str, c.population]):
                row[j].width = widths[j]
                row[j].vertical_alignment = WD_ALIGN_VERTICAL.CENTER
                p = row[j].paragraphs[0]
                run = p.add_run(val)
                run.font.size = Pt(9.5)
                if c.is_acm_no_benefit and c.outcome.lower().startswith("all-cause"):
                    _set_cell_bg(row[j], "FDECEA")

    # ---- Forest plot
    if "forest" in plots:
        doc.add_heading("Forest plot — effect estimates with 95% CI", level=1)
        doc.add_paragraph(
            "Point estimates with 95% confidence intervals for each cited row whose "
            "effect_size was populated. Estimates whose CI crosses 1.0 are drawn in "
            "grey; clear-benefit intervals in green; harm-side intervals in red."
        )
        doc.add_picture(str(plots["forest"]), width=Inches(6.8))

    # ---- Body sections
    for sec in inputs.body_sections:
        doc.add_heading(sec.heading, level=1)
        for para in (sec.prose or "").split("\n\n"):
            if para.strip():
                doc.add_paragraph(para.strip())
        if sec.quote:
            p = doc.add_paragraph(style="Intense Quote")
            p.add_run(sec.quote)
            if sec.quote_source:
                sp = doc.add_paragraph()
                sp.add_run(sec.quote_source).italic = True

    # ---- Stance × tier heat-table
    if "heat" in plots:
        doc.add_heading("Corpus composition — stance × evidence tier", level=1)
        doc.add_paragraph(
            "Distribution of evidence rows after the synthesis pass updated stance labels "
            "based on quote-spanned numerics."
        )
        doc.add_picture(str(plots["heat"]), width=Inches(6.5))

    # ---- PRISMA
    if "prisma" in plots:
        doc.add_heading("Evidence flow (PRISMA-style)", level=1)
        doc.add_paragraph(
            "Identification → screening → eligibility → inclusion counts for this project."
        )
        doc.add_picture(str(plots["prisma"]), width=Inches(6.0))

    # ---- Limitations
    if inputs.limitations:
        doc.add_heading("Limitations", level=1)
        for li in inputs.limitations:
            doc.add_paragraph(li, style="List Bullet")

    # ---- Bottom-line revisited
    if inputs.bottom_line_paragraphs:
        doc.add_heading("Bottom-line answer", level=1)
        for p in inputs.bottom_line_paragraphs:
            doc.add_paragraph(p)

    # ---- References
    if inputs.references:
        doc.add_heading("References (cited)", level=1)
        for ref in inputs.references:
            p = doc.add_paragraph(ref, style="List Number")
            for run in p.runs:
                run.font.size = Pt(9.5)

    docx_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(docx_path)
    return docx_path


# ────────────────────────────────────────────────────────────────────────────
# Top-level
# ────────────────────────────────────────────────────────────────────────────


def build_synthesis_doc(
    inputs: SynthesisInputs,
    *,
    uploader: Optional[Uploader] = None,
) -> dict[str, Any]:
    """Build local PNGs + ``.docx``, optionally hand the docx to an uploader.

    Args:
        inputs: structured synthesis content.
        uploader: optional callable ``fn(local_path, name, mime_type) -> dict``
            invoked after the local ``.docx`` is built. The returned dict
            is merged into the result; ``doc_id`` and ``web_url`` keys are
            surfaced specifically. When ``None`` (the default), no upload
            is attempted and ``doc_id`` / ``web_url`` come back as ``None``.

    Returns:
        ``{
          "local_docx_path": str,
          "plots":           {"forest": str, "prisma": str | None, "heat": str | None},
          "doc_id":          str | None,
          "web_url":         str | None,
          "uploaded":        bool,
          "upload_error":    str | None,
        }``

    The local ``.docx`` is always written before any upload is attempted,
    so a network/upload failure never loses the artifact.
    """
    out_dir = Path(inputs.output_dir or f".scratch/synthesis_{inputs.project_slug}")
    out_dir.mkdir(parents=True, exist_ok=True)

    plots: dict[str, Path] = {}
    # Forest plot is required for any input with cited rows (Phase 4 mandate).
    if inputs.forest_acm:
        forest_path = render_forest_plot(
            inputs.forest_acm, inputs.forest_mace, out_dir / "forest_plot.png",
            title=f"Forest plot — {inputs.title}",
        )
        plots["forest"] = forest_path
    if inputs.prisma is not None:
        prisma_path = render_prisma_flow(
            inputs.prisma, out_dir / "prisma_flow.png",
            title=f"PRISMA-style flow — {inputs.title}",
        )
        plots["prisma"] = prisma_path
    if inputs.stance_tier is not None and inputs.stance_tier.counts:
        heat_path = render_stance_heat(
            inputs.stance_tier, out_dir / "stance_heat.png",
            title=f"Corpus composition — {inputs.title}",
        )
        plots["heat"] = heat_path

    docx_path = out_dir / f"{inputs.project_slug}_synthesis.docx"
    build_docx(inputs, plots, docx_path)

    result: dict[str, Any] = {
        "local_docx_path": str(docx_path),
        "plots": {k: str(v) for k, v in plots.items()},
        "doc_id": None,
        "web_url": None,
        "uploaded": False,
        "upload_error": None,
    }

    if uploader is not None:
        upload_name = inputs.upload_name or f"SYNTHESIS__{inputs.project_slug}"
        try:
            up = uploader(docx_path, upload_name, _DOCX_MIME) or {}
            if isinstance(up, dict):
                # Merge any uploader-provided fields. Surface doc_id/web_url
                # specifically; pass through anything else under upload_extra.
                doc_id = up.get("doc_id") or up.get("id")
                web_url = up.get("web_url") or up.get("webViewLink") or up.get("url")
                result["doc_id"] = doc_id
                result["web_url"] = web_url
                result["uploaded"] = bool(doc_id or web_url)
                extras = {
                    k: v for k, v in up.items()
                    if k not in {"doc_id", "id", "web_url", "webViewLink", "url"}
                }
                if extras:
                    result["upload_extra"] = extras
            else:
                result["upload_error"] = (
                    f"uploader returned non-dict: {type(up).__name__}"
                )
        except Exception as e:  # noqa: BLE001
            result["upload_error"] = f"{type(e).__name__}: {e}"

    return result


__all__ = [
    "Uploader",
    "CitedEvidence",
    "ForestRow",
    "BodySection",
    "PrismaCounts",
    "StanceTierMatrix",
    "PriorVersion",
    "SynthesisInputs",
    "build_synthesis_doc",
    "build_docx",
    "render_forest_plot",
    "render_prisma_flow",
    "render_stance_heat",
]
