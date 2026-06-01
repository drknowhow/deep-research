# Approved protocol — cholesterol primary prevention

Approved at Gate 1 on 2026-06-01.

```json
{
  "question": "Does pharmacological LDL-lowering reduce all-cause mortality in strict primary prevention (no prior CV events, no known CVD, no familial hypercholesterolemia)?",
  "pico": {
    "population":   "Adults age 40+ with elevated LDL-C, no prior cardiovascular event, no diagnosed cardiovascular disease, no familial hypercholesterolemia.",
    "intervention": "Pharmacological LDL-lowering (statin, ezetimibe, PCSK9 inhibitor, bempedoic acid).",
    "comparator":   "Placebo or usual care without LDL-lowering pharmacotherapy.",
    "outcome":      "All-cause mortality (primary). MACE, MI, stroke, revascularization (secondary)."
  },
  "search_strategy": {
    "primary_sources":   ["openalex", "semantic_scholar", "pubmed"],
    "secondary_sources": ["arxiv", "europe_pmc", "crossref"],
    "queries": [
      {"q": "statin primary prevention all-cause mortality randomized",
       "rationale": "Direct hit on primary-outcome RCTs."},
      {"q": "LDL lowering meta-analysis primary prevention mortality",
       "rationale": "Pulls aggregate effect estimates."},
      {"q": "PCSK9 inhibitor primary prevention outcomes",
       "rationale": "Newer-class drugs; smaller evidence base."},
      {"q": "ezetimibe monotherapy mortality primary prevention",
       "rationale": "Often combined with statin; isolating monotherapy effect."},
      {"q": "bempedoic acid CLEAR Outcomes statin-intolerant",
       "rationale": "Recent (2023) primary-prevention-adjacent trial."},
      {"q": "absolute risk reduction statin low-risk primary prevention",
       "rationale": "Probes the effect-size-in-low-risk-population angle."},
      {"q": "cholesterol guideline industry funding bias",
       "rationale": "Source-quality / conflict-of-interest sweep."}
    ],
    "date_range": {"from": "2000-01-01", "to": null},
    "languages": ["en"],
    "max_pass1_per_source": 50
  },
  "inclusion_criteria": [
    "RCTs, systematic reviews, meta-analyses, or large prospective cohorts.",
    "Population is at least 80% primary-prevention by the trial's own enrollment criteria.",
    "Reports either all-cause mortality OR a primary-outcome MACE composite.",
    "Published in or indexed by a peer-reviewed venue (tier 1-3)."
  ],
  "exclusion_criteria": [
    "Secondary-prevention populations (prior MI, prior stroke, prior revascularization).",
    "Familial hypercholesterolemia trials.",
    "Animal or in-vitro studies.",
    "Case reports, editorials, narrative reviews without quantitative synthesis.",
    "Retracted articles (Skeptic will catalog these as separate refute-side rows)."
  ],
  "effect_measure": "RR",
  "analysis_plan": "Aggregate RR for all-cause mortality across cited RCTs and meta-analyses. Where ≥2 cited rows have effect_size populated, render a forest plot. Stratify by drug class (statin vs PCSK9 vs ezetimibe vs bempedoic acid) where the corpus supports it. The bottom-line answer must distinguish 'reduces ACM in this population' from 'reduces MACE but ACM CI crosses 1.0'. If the corpus shows the latter, say so.",
  "source_priority": "tier1 > tier2 > tier3; tier4 only as background; tier5 excluded.",
  "gate_thresholds": {
    "pass1_min_unique_hits": 30,
    "pass1_max_unique_hits": 200,
    "pass2_max_full_text_retrievals": 20
  }
}
```

## Gate 1 log

```json
{
  "gate": "protocol",
  "decided_by": "user",
  "decision": "approve",
  "decided_at": "2026-06-01T11:14:00Z",
  "notes": "Pre-registered the bempedoic-acid query explicitly so CLEAR Outcomes is in scope."
}
```
