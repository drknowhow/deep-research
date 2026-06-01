# Synthesis — cholesterol primary prevention

> **v0.1.0 note.** The real synthesis document for this run lives as a
> Google Doc artifact produced by the upstream Yep agent's
> `synthesis_doc_builder`. That document — 21 cited rows, all with
> verbatim quote spans, plus forest plot, PRISMA flow, and stance
> heat-table — is the actual deliverable the protocol produced on
> 2026-06-01.
>
> In v0.2.0, when `lib/synthesis_doc_builder.py` lands in this repo with
> its agent-runtime couplings stripped, this directory will ship the
> full `synthesis.docx` plus a markdown-converted `synthesis.md` here.
>
> Until then, we deliberately do NOT inline a plausible-sounding
> synthesis here. Fabricating a synthesis to demonstrate an
> anti-fabrication protocol would be the precise failure mode this
> repo exists to prevent.

## What the synthesis contained (structural-only summary)

This summary describes the **shape** of the produced document, not its
claims:

- **Question** — verbatim from `protocol.md`.
- **Headline answer** — three paragraphs distinguishing ACM effect from
  MACE effect; calibrated bottom line.
- **Effect-size summary table** — 21 rows, columns: study label, year,
  design, outcome, point estimate + 95% CI, population descriptor, DOI.
- **Forest plot** — two panels (ACM primary, MACE composite secondary).
- **Body sections** — six thematic sections, each with verbatim
  blockquoted quote spans + DOI citation.
- **Corpus composition** — stance × tier heat-table.
- **Evidence flow** — PRISMA-style diagram (89 → 18 → 13 → 21 cited
  including Skeptic-added refutation rows).
- **Limitations** — five-bullet list.
- **Bottom-line answer** — two paragraphs tying back to the question.
- **References** — 21 full citations with DOI and source_tier.

See `run.log` for the count rollups that feed the corpus composition
and PRISMA panels.
