-- deep-research — PostgreSQL schema
--
-- Three append-only tables that back a protocol-first, gated, multi-agent
-- literature-research workflow. Every claim a synthesis makes lands in
-- research_evidence first, with a DOI/URL and a verbatim quote_span. If a
-- claim can't produce its quote, the claim gets cut.
--
-- Apply order: projects → searches → evidence.
-- Tested on PostgreSQL 15+. Uses gen_random_uuid() from pgcrypto.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ---------------------------------------------------------------------------
-- 1. research_projects — one row per investigation
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS research_projects (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name          text        NOT NULL,
    title         text        NOT NULL,
    question      text        NOT NULL,
    -- Pre-registered protocol: search strings, inclusion/exclusion, effect
    -- measure, analysis plan, source priority, gate thresholds.
    protocol      jsonb       NOT NULL DEFAULT '{}'::jsonb,
    -- Lifecycle. Enforced by check constraint below.
    status        text        NOT NULL DEFAULT 'planned',
    -- Append-only audit of gate decisions:
    --   [{"gate":"protocol","decided_at":"...","decided_by":"user",
    --     "decision":"approve","notes":"..."}, ...]
    gate_log      jsonb       NOT NULL DEFAULT '[]'::jsonb,
    -- Free-form: synthesis_doc_id, synthesis_history, linked artifacts.
    metadata      jsonb       NOT NULL DEFAULT '{}'::jsonb,
    created_by    text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz,
    completed_at  timestamptz,
    CONSTRAINT research_projects_status_chk CHECK (
        status IN (
            'planned', 'protocol_gated', 'pass1_running', 'pass1_gated',
            'pass2_running', 'synthesizing', 'complete', 'abandoned'
        )
    )
);

CREATE INDEX IF NOT EXISTS research_projects_status_idx
    ON research_projects (status);
CREATE INDEX IF NOT EXISTS research_projects_created_at_idx
    ON research_projects (created_at DESC);

-- ---------------------------------------------------------------------------
-- 2. research_searches — append-only audit of every query
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS research_searches (
    id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    research_project_id  uuid        NOT NULL
        REFERENCES research_projects(id) ON DELETE CASCADE,
    source               text        NOT NULL,
    query                text        NOT NULL,
    params               jsonb       NOT NULL DEFAULT '{}'::jsonb,
    hits_returned        int         NOT NULL DEFAULT 0,
    hits_kept            int         NOT NULL DEFAULT 0,
    -- 1=triage (title+abstract), 2=full-text retrieval.
    pass                 int         NOT NULL DEFAULT 1,
    subagent_role        text,
    subagent_run_id      uuid,
    error                text,
    created_at           timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT research_searches_source_chk CHECK (
        source IN (
            'openalex', 'semantic_scholar', 'pubmed', 'arxiv',
            'europe_pmc', 'crossref', 'unpaywall',
            'web', 'memory', 'other'
        )
    ),
    CONSTRAINT research_searches_pass_chk CHECK (pass IN (1, 2)),
    CONSTRAINT research_searches_role_chk CHECK (
        subagent_role IS NULL OR subagent_role IN (
            'scout', 'skeptic', 'methodologist', 'synthesizer',
            'critic', 'orchestrator'
        )
    )
);

CREATE INDEX IF NOT EXISTS research_searches_project_idx
    ON research_searches (research_project_id, created_at DESC);
CREATE INDEX IF NOT EXISTS research_searches_source_idx
    ON research_searches (source);

-- ---------------------------------------------------------------------------
-- 3. research_evidence — the provenance-tracked claim ledger
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS research_evidence (
    id                            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    research_project_id           uuid        NOT NULL
        REFERENCES research_projects(id) ON DELETE CASCADE,
    -- One-sentence claim — what the row asserts.
    claim                         text        NOT NULL,
    -- Source identifiers. Prefer DOI; fall back to URL.
    source_doi                    text,
    source_url                    text,
    source_title                  text,
    source_authors                text[],
    source_year                   int,
    source_venue                  text,
    -- Source quality tier:
    --   1 = primary peer-reviewed journal article
    --   2 = preprint (arXiv, bioRxiv, medRxiv, SSRN)
    --   3 = secondary peer-reviewed (review, meta-analysis)
    --   4 = blog post / news / institutional report
    --   5 = unverified or non-attributable
    source_tier                   int         NOT NULL,
    supports_or_refutes           text        NOT NULL DEFAULT 'background',
    confidence                    numeric,
    -- VERBATIM quote span from the source. Enforces no-fabrication.
    quote_span                    text,
    -- Locator inside the source: "p. 12", "Methods §3.2", "char 1840-1922".
    quote_locator                 text,
    retrieved_by_role             text,
    retrieved_by_subagent_run_id  uuid,
    methodology_grade             text,
    -- Structured effect-size payload:
    --   {"measure":"OR","value":1.23,"ci_low":0.91,"ci_high":1.67,
    --    "n":412,"model":"random_effects_REML"}
    effect_size                   jsonb,
    superseded_by                 uuid        REFERENCES research_evidence(id) ON DELETE SET NULL,
    notes                         text,
    created_at                    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT research_evidence_tier_chk CHECK (source_tier BETWEEN 1 AND 5),
    CONSTRAINT research_evidence_stance_chk CHECK (
        supports_or_refutes IN ('supports', 'refutes', 'mixed', 'background')
    ),
    CONSTRAINT research_evidence_role_chk CHECK (
        retrieved_by_role IS NULL OR retrieved_by_role IN (
            'scout', 'skeptic', 'methodologist', 'synthesizer',
            'critic', 'orchestrator'
        )
    ),
    CONSTRAINT research_evidence_confidence_chk CHECK (
        confidence IS NULL OR (confidence >= 0 AND confidence <= 1)
    )
);

CREATE INDEX IF NOT EXISTS research_evidence_project_idx
    ON research_evidence (research_project_id, created_at DESC);
CREATE INDEX IF NOT EXISTS research_evidence_doi_idx
    ON research_evidence (source_doi)
    WHERE source_doi IS NOT NULL;
CREATE INDEX IF NOT EXISTS research_evidence_stance_idx
    ON research_evidence (research_project_id, supports_or_refutes);
CREATE INDEX IF NOT EXISTS research_evidence_tier_idx
    ON research_evidence (research_project_id, source_tier);
