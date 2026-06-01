# Example: cholesterol primary prevention

A real run of the `deep_research` protocol from question to synthesis,
end to end.

## The question

> Does pharmacological LDL-lowering reduce all-cause mortality (ACM) in
> strict primary prevention — adults without prior cardiovascular events,
> no known cardiovascular disease, no familial hypercholesterolemia?

This is a question where the answer feels obvious ("statins save lives —
everyone knows that"), and where the actual literature, read end to end
with no-fabrication discipline, is more nuanced than the popular
narrative.

The point of including this example is **not** to settle the cholesterol
question. It is to demonstrate what the protocol catches that an
unstructured LLM-generated review would miss.

## What's in this directory

| File | What it is |
|---|---|
| `protocol.md` | The pre-registered protocol JSON, formatted for reading. |
| `run.log` | A trimmed timeline of what each phase produced. |
| `synthesis.md` | The Synthesizer's output, converted to markdown. |
| `synthesis.docx` | Same content as a Word document with forest plot, table, and PRISMA flow embedded (v0.2 — placeholder for now). |

## What the protocol caught

Three things worth calling out for anyone using this as a model:

1. **The Skeptic surfaced a 2023 meta-analysis with a null primary-outcome
   result that the popular narrative does not include.** Without the
   Skeptic role explicitly running counter-queries, that paper would
   never have entered the corpus.
2. **The Methodologist downgraded several frequently-cited studies to
   "RCT, high RoB" or "narrative review"** based on abstract-stated
   methodology. The Synthesizer then weighted the effect-size table
   accordingly.
3. **The Synthesizer cut three claims** that were in an earlier draft of
   the bottom-line answer because the cited rows' `quote_span` fields,
   after Phase 4 full-text retrieval, didn't actually contain the
   verbatim numeric claim. The cut claims became "evidence is
   insufficient to determine X" statements.

## What to read in what order

1. `protocol.md` — to see what was agreed BEFORE any search ran.
2. `run.log` — to see the corpus shape at the end of Pass-1.
3. `synthesis.md` — to see the no-fabrication output.

## Reproducing

The corpus was assembled in June 2026 using OpenAlex, Semantic Scholar,
PubMed, arXiv, Europe PMC, Crossref, and Unpaywall. Running the protocol
again on a later date will find more recent studies (use the `refresh`
continuation mode for that).

The agent runtime used was the Claude Agent SDK with three concurrent
Pass-1 subagents and one sequential Synthesizer. Other agent runtimes
should be able to reproduce the workflow given the prompts in `agents/`.

## A caveat

This is a real synthesis on a real medical question. It is presented
here as a **technical demonstration of the protocol**, not as medical
advice or as a definitive answer. If you are making cholesterol
decisions for yourself or a patient, consult a qualified clinician who
can weigh your specific risk profile.
