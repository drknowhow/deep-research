---
name: deep_research
description: Protocol-first, gated, multi-agent literature investigation. Use when a question warrants citation-grade synthesis with traceable provenance — "what does the evidence say about X", "meta-analysis on Y", "systematic review of Z". Two human gates, four-role crew, no-fabrication enforced via verbatim quote spans.
version: 0.2.0
license: Apache-2.0
homepage: https://github.com/drknowhow/deep-research
---

# deep_research — systematic literature investigation

A reusable protocol for agents that need to produce defensible, citation-grade
answers to empirical questions. Wraps a scholarly search adapter, three database
tables, and a four-role subagent crew into a single pipeline with two
human-in-the-loop gates.

Every claim a synthesis ships must be backed by a row in `research_evidence`
with a DOI/URL and a **verbatim quote_span**. If a claim can't produce its
quote, the claim gets cut. That is the entire point.

## When to invoke

**Use when:**
- The user asks for a literature review, meta-analysis, or "evidence base on Y".
- A claim the user wants to make in public needs citation backing.
- A decision hinges on external empirical evidence and the cost of being wrong
  exceeds the cost of two-gate review.

**Do NOT use when:**
- The question can be answered from a single source the user already has.
- The user wants opinion or recall, not synthesis.
- Time pressure rules out two-gate review.
- The question is non-empirical (philosophy, math proofs, code design).

## Agent-runtime compatibility

This protocol is runtime-agnostic. The reference implementation uses the Claude
Agent SDK, but the workflow only requires:

| Capability | What's needed |
|---|---|
| Subagent fan-out | Spawn 3 sibling agents in parallel with isolated contexts. |
| Persistent KV | Read/write the three `research_*` tables (PostgreSQL or SQLite). |
| Scholarly HTTP | Reach OpenAlex / Semantic Scholar / PubMed / arXiv / Crossref / Unpaywall. PDF fetch + extract-to-text. |
| Human-in-loop | Two checkpoints where execution blocks until the user approves. |

The `agents/` directory contains role prompts as plain text. Pipe them through
whatever orchestration layer your agent runtime provides.

## Pre-flight

1. **Schema check.** Confirm the three `research_*` tables exist (run
   `schema/schema.sql` for PostgreSQL, `schema/schema_sqlite.sql` for SQLite).
   If absent, surface the error and stop — don't auto-create.

2. **Create the project row.** Status starts at `planned`:
   ```sql
   INSERT INTO research_projects (name, title, question, status)
   VALUES ($1, $2, $3, 'planned') RETURNING id;
   ```

3. **(Optional) Checkpoint.** If your agent runtime supports long-running task
   recovery, write a checkpoint with `phase=planned` and the
   `research_project_id`. Recovery key convention: `task.checkpoint.research_<slug>`.

## Phase 1 — Protocol pre-registration

The protocol is a written contract with the user that fixes the rules
**before** any searches run. Drift after this point gets logged in `gate_log`,
not silently absorbed.

Build the protocol JSON:

```json
{
  "question": "<one-sentence falsifiable form of the research question>",
  "pico": {
    "population":   "<who/what is studied — null if N/A>",
    "intervention": "<what's done to them — null if N/A>",
    "comparator":   "<baseline — null if N/A>",
    "outcome":      "<what's measured>"
  },
  "search_strategy": {
    "primary_sources":   ["openalex", "semantic_scholar", "pubmed"],
    "secondary_sources": ["arxiv", "europe_pmc", "crossref"],
    "queries": [
      {"q": "<exact query string>", "rationale": "<why this query>"}
    ],
    "date_range": {"from": "YYYY-MM-DD or null", "to": "YYYY-MM-DD or null"},
    "languages": ["en"],
    "max_pass1_per_source": 50
  },
  "inclusion_criteria": ["<one criterion per entry; concrete enough to apply blind>"],
  "exclusion_criteria": ["<same; no overlap with inclusion>"],
  "effect_measure": "OR | RR | MD | SMD | HR | descriptive | null",
  "analysis_plan": "<one paragraph: how findings will be aggregated and what counts as a positive answer>",
  "source_priority": "tier1 > tier2 > tier3; tier4 only as background; tier5 excluded",
  "gate_thresholds": {
    "pass1_min_unique_hits": 5,
    "pass1_max_unique_hits": 200,
    "pass2_max_full_text_retrievals": 20
  }
}
```

Persist to `research_projects.protocol`. Move status to `protocol_gated`.

### GATE 1 — User approves the protocol

Surface a compact view (PICO + queries + inclusion/exclusion + analysis plan)
and ask: **"Approve protocol? Reply `approve` to proceed to Pass-1, or send
edits."** Block until the user responds. On approval, append to `gate_log`:

```json
{"gate": "protocol", "decided_by": "user", "decision": "approve",
 "decided_at": "<iso>", "notes": "<any clarifications>"}
```

## Phase 2 — Pass-1 triage (the three search-oriented roles)

Pass-1 is **broad recall + skeptical counter-search + methodology grading**,
with the synthesizer NOT yet running. Output: a graded candidate corpus in
`research_evidence` (most rows `supports_or_refutes='background'` at this
stage), plus a complete audit trail in `research_searches`.

Status → `pass1_running`. Fan out three subagents **concurrently**. Each
subagent's prompt MUST include:

- `research_project_id`
- The approved protocol JSON (verbatim — no summarization)
- The role's specific job (see `agents/`)
- A hard cap on tool calls (e.g. 30) so a stuck subagent terminates
- Instruction to write `research_searches` rows for every query, with the
  correct `subagent_role`

Roles (full prompts in `agents/`):
- **Scout** — maximize coverage across the source-tier hierarchy.
- **Skeptic** — invert queries; look for refuting evidence, retractions,
  selection-bias warnings.
- **Methodologist** — grade design + extract effect sizes from abstracts.

The synthesizer runs LATER (Phase 4), not in Pass-1, to avoid premature claim
generation.

### Reconciliation

After all three Pass-1 subagents return:

```sql
SELECT supports_or_refutes, source_tier, COUNT(*)
  FROM research_evidence
 WHERE research_project_id = $1
 GROUP BY 1, 2 ORDER BY 1, 2;
```

Roll up: stance × tier counts, retraction count, top-graded methodologies,
queries with zero hits (signals a gap).

## GATE 2 — User approves Pass-2 spend

Pass-2 retrieves full text (Unpaywall → OA PDF → extract-to-text). This is
where compute cost shows up.

Surface to the user:
1. Pass-1 roll-up (rows by stance × tier × methodology).
2. Top 20 candidates by methodology grade + tier.
3. Gaps: queries with zero hits, retractions found, refute-side sparse?
4. Estimated Pass-2 work: `min(unique_candidates, pass2_max_full_text_retrievals)`
   × (1 Unpaywall ping + 1 PDF fetch + 1 extract + N tokens to synthesizer).
5. Ask: **"Approve Pass-2? `approve` to retrieve full text and synthesize,
   `revise` to revise the protocol and re-run Pass-1, `abort` to write up
   what we have."**

Append the gate decision to `gate_log`. Update status to `pass2_running` on
approval, `abandoned` on abort.

## Phase 3 — Pass-2 full-text retrieval

For each candidate (selected by methodology_grade DESC, source_tier ASC,
LIMIT `gate_thresholds.pass2_max_full_text_retrievals`):

1. Refresh the record via the scholar `get` action.
2. If `pdf_url` populated → fetch PDF → extract to markdown.
3. Else → resolve OA copy via Unpaywall.
4. Else → mark `notes='full text unavailable'` and skip.

Write one `research_searches` row per retrieval. Stage extracted text where
the synthesizer can read it.

Status → `synthesizing` when retrieval is done.

## Phase 4 — Synthesis (the no-fabrication phase)

Spawn ONE Synthesizer subagent (not a fan-out — synthesis is sequential).
Prompt in `agents/synthesizer.md`.

### Hard rules (violations terminate the run)

1. Every claim in the synthesis MUST cite a `research_evidence` row.
2. Every cited row MUST have a `quote_span`. If `quote_span IS NULL`, the
   synthesizer must first UPDATE the row with a verbatim quote from the
   full-text source + the `quote_locator` (page, section §, or character
   range). If no verbatim quote supports the claim, the claim is cut.
3. Numeric claims (effect sizes, p-values, sample sizes) MUST come from a
   row with `effect_size` populated AND `quote_span` containing the number
   verbatim. No paraphrased numbers.
4. If the corpus does not support a claim, say so explicitly ("evidence is
   insufficient to determine X"). Do not fall back on training intuition.

### Output format

The synthesis ships as a structured document with:

- Native heading hierarchy (H1 / H2 / H3) — never ASCII separators.
- Effect-size summary table — one row per cited quantitative claim.
- **Forest plot** — required when ≥2 cited rows have `effect_size` populated.
- **PRISMA-style flow diagram** — required when
  `protocol.gate_thresholds.pass1_min_unique_hits ≥ 50`.
- **Stance × evidence-tier heat-table** — required when ≥30 evidence rows
  are in the corpus.
- Body sections present each verbatim quote as a blockquote, followed by
  `— Author Year, DOI:...` in italic.
- References list with full DOI per row.

`lib/synthesis_doc_builder.py` produces a `.docx` with all of the above
via `python-docx` + `matplotlib`. Install the optional `[viz]` extra
(`pip install "deep-research[viz]"`) and pass an `Uploader` callable —
`(local_path, name, mime_type) -> {"doc_id": ..., "web_url": ...}` —
to wire upload into your runtime. Without an uploader, the helper
returns the local `.docx` path and lets you ship it yourself.

UPDATE `research_evidence` rows the synthesizer cites to set
`supports_or_refutes` to the correct stance.

## Phase 5 — Delivery & closure

1. Persist the synthesis artifact wherever your runtime delivers documents.
2. Store the artifact ID on `research_projects.metadata.synthesis_doc_id`.
3. Status → `complete`, `completed_at = now()`.
4. (Optional) Write a closure record to your agent's memory layer.

## Continuing a prior project

When the user revisits an already-completed project — "continue the
cholesterol research", "what's new since we last looked", "rescope to X",
"audit the prior synthesis" — DO NOT spin up a brand-new `research_projects`
row. Use the continuation flow. Lineage is preserved; the prior synthesis
stays as immutable record; a new one references it.

### Phase 0 — Resolve & snapshot

1. **Resolve.** Search `research_projects` by UUID, slug, or fuzzy topic
   match. Multiple hits → surface candidates and stop. Zero hits → fall
   through to "new project" pre-flight.

2. **Snapshot.** Surface to the user: original question, current synthesis
   headline + link, corpus size (n_evidence, n_quote_spanned, tier rollup,
   stance rollup), count of prior revisions.

3. **Gate 0 — mode selection.** Cheap clarifying gate so Pass-1 / Pass-2
   budgets don't get spent on the wrong frame.

   | Mode | What it does | Skips | Typical cost |
   |---|---|---|---|
   | `refresh` | Same question; pull literature since last cutoff; merge into corpus; fresh synthesis with "what changed" section. | nothing — Pass-1 with tight date filter, Pass-2 on new candidates only. | 30–50% of original |
   | `deepen` | Same question + same corpus; retry paywalled rows; push effect-size extraction harder; fresh synthesis. | Pass-1. | 50–70% |
   | `rescope` | Same corpus; **new sub-question**. | Pass-1 + Pass-2 retrieval. | 20–30% |
   | `critique` | Adversarial re-read of current synthesis against its quote_spans; fabrication / overreach / gap audit. | Pass-1 + Pass-2 + new doc. | 15–25% |

4. **Open the continuation.** Append a `gate_log` entry, set
   `metadata.continuation`, bump status to the mode's target phase
   (`pass1_running` for refresh, `pass2_running` for deepen,
   `synthesizing` for rescope and critique). Do NOT touch evidence rows or
   the prior synthesis — they live on.

5. **Phase 1–4 deltas:**
   - `refresh`: Phase 1 protocol diff = original + `date_from = new_cutoff`.
     Pass-1 fan-out on the delta. Methodologist grades only NEW rows.
   - `deepen`: skip Phase 1 entirely. Phase 2 candidate set = prior Pass-2
     candidates whose full text was unavailable, plus any tier-1/2 row whose
     `quote_span` is NULL.
   - `rescope`: skip Phase 1 and Pass-2 retrieval. Phase 4 reframes analysis
     around the new sub-question over the existing corpus.
   - `critique`: skip Phase 1 and Phase 2. Single Skeptic-class subagent
     reads the current synthesis + cited evidence; produces an audit doc
     titled `CRITIQUE__<slug>__v<N>` listing fabrication risks, overreach
     claims, quote-mismatches, and gaps.

6. **Doc lineage.** Every continuation that ships a new doc records prior
   versions in `metadata.synthesis_history`. The new doc renders a
   "Revision context" section at the top: mode banner + change summary +
   linked list of prior versions. Prior docs are NOT trashed.

### When NOT to continue

If the revisit is really a different question that happens to share keywords
(e.g. LDL-C → ACM is different from Lp(a) → CVD), open a fresh project with
`metadata.parent_project_id` pointing at the original.

## Failure modes — surface, don't paper over

- **Pass-1 returns < `pass1_min_unique_hits`.** Stop. Corpus too sparse.
  Revise protocol or accept and write an "insufficient evidence" doc.
- **Skeptic finds 0 refutes after exhausting counter-queries.** Suspicious.
  Note as a limitation; don't paper over with "consensus exists".
- **Methodologist flags >50% as `unclear from abstract`.** Pass-1 was too
  noisy. Revise protocol queries before Pass-2.
- **Full text unavailable for >50% of candidates.** Surface the
  cost-vs-coverage trade before continuing synthesis.
- **Synthesizer hits its tool-call cap.** Treat the partial doc as a draft;
  surface before marking complete.

## Drift caution

The point of this protocol is **verifiable claims**. The most dangerous
failure mode is a synthesis that reads beautifully but contains a claim
whose `quote_span` doesn't actually support it. If the synthesizer seems
to be paraphrasing rather than quoting, pause and re-read the HARD RULES
block at it. If a claim can't produce its quote, the claim gets cut — not
softened, not hedged, cut.

## See also

- `agents/` — full role prompts as plain text.
- `schema/` — PostgreSQL and SQLite DDL.
- `manifests/deep-research.v0.4.json` — install-manifest declaration.
- `examples/cholesterol_primary_prevention/` — a real run, end to end.
