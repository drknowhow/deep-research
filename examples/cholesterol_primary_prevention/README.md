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
| `run.log` | Phase-by-phase counts from the actual run (project id `216f7599-1c1b-487c-a269-e67277da0e42`, completed 2026-06-01). |
| `synthesis.md` | The Synthesizer's output, content-faithful markdown (image-free). |
| `synthesis.docx` | The same content as a Word document with forest plot, stance × tier heat-table, PRISMA flow, and effect-size table embedded. This is the artifact the protocol actually produced. |
| `synthesis.pdf` | PDF export of `synthesis.docx`, for read-only sharing. |

## What the protocol caught

Three things worth calling out for anyone using this as a model:

1. **The Skeptic surfaced strict-PP-only meta-analyses (Morsell 2026,
   Pignone 2000) and the ALLHAT-LLT older-adult subgroup (Han 2017)** —
   all showing null ACM in true primary prevention. The popular
   narrative leans on broader meta-analyses (CTT/Fulcher and similar)
   that pool primary + secondary prevention; the Skeptic's counter-
   queries were what brought the strict-PP evidence into the corpus.
2. **The "supports" stance row ended empty by design.** No row in the
   corpus directly supports an ACM benefit of pharmacological LDL-C
   lowering in true primary prevention. Broader-PP analyses that show
   ACM benefit live as `background` because they don't match the PICO.
   The synthesis names this explicitly rather than hiding it.
3. **Of 20 Pass-2 candidates, 11 were retrievable at full text.**
   The seven paywalled-with-no-numerics candidates are named in the
   synthesis's Limitations section, so the reader can see exactly
   where the corpus is thin (CTT overestimation abstract, JUPITER
   reanalysis, Tonelli/Ray-era PP meta-analyses, BMJ 2021 statin
   adverse-events meta-analysis).

## What to read in what order

1. `protocol.md` — to see what was agreed BEFORE any search ran.
2. `run.log` — to see the corpus shape at each phase.
3. `synthesis.docx` (or `synthesis.pdf` / `synthesis.md`) — the
   no-fabrication output.

## Reproducing

The corpus was assembled in June 2026 using OpenAlex, Semantic Scholar,
PubMed, arXiv, Europe PMC, Crossref, and Unpaywall. Running the protocol
again on a later date will find more recent studies (use the `refresh`
continuation mode for that).

The agent runtime used was the Claude Agent SDK with concurrent Pass-1
subagents (Scout + Skeptic for this run) and one sequential Synthesizer.
Other agent runtimes should be able to reproduce the workflow given the
prompts in `agents/`.

## A caveat

This is a real synthesis on a real medical question. It is presented
here as a **technical demonstration of the protocol**, not as medical
advice or as a definitive answer. If you are making cholesterol
decisions for yourself or a patient, consult a qualified clinician who
can weigh your specific risk profile.
