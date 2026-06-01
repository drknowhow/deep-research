-- deep-research — SQLite schema (for local development / tests)
--
-- Equivalent to schema.sql but uses SQLite-friendly types. SQLite doesn't
-- have native uuid / jsonb / timestamptz / text[]; we store them as TEXT
-- and let the application layer handle marshaling.
--
-- For production deployments use schema.sql (PostgreSQL).

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS research_projects (
    id            TEXT PRIMARY KEY,                -- uuid as text
    name          TEXT NOT NULL,
    title         TEXT NOT NULL,
    question      TEXT NOT NULL,
    protocol      TEXT NOT NULL DEFAULT '{}',      -- json as text
    status        TEXT NOT NULL DEFAULT 'planned',
    gate_log      TEXT NOT NULL DEFAULT '[]',      -- json as text
    metadata      TEXT NOT NULL DEFAULT '{}',      -- json as text
    created_by    TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at    TEXT,
    completed_at  TEXT,
    CHECK (status IN (
        'planned', 'protocol_gated', 'pass1_running', 'pass1_gated',
        'pass2_running', 'synthesizing', 'complete', 'abandoned'
    ))
);

CREATE INDEX IF NOT EXISTS research_projects_status_idx ON research_projects (status);
CREATE INDEX IF NOT EXISTS research_projects_created_at_idx ON research_projects (created_at DESC);

CREATE TABLE IF NOT EXISTS research_searches (
    id                   TEXT PRIMARY KEY,
    research_project_id  TEXT NOT NULL REFERENCES research_projects(id) ON DELETE CASCADE,
    source               TEXT NOT NULL,
    query                TEXT NOT NULL,
    params               TEXT NOT NULL DEFAULT '{}',
    hits_returned        INTEGER NOT NULL DEFAULT 0,
    hits_kept            INTEGER NOT NULL DEFAULT 0,
    pass                 INTEGER NOT NULL DEFAULT 1,
    subagent_role        TEXT,
    subagent_run_id      TEXT,
    error                TEXT,
    created_at           TEXT NOT NULL DEFAULT (datetime('now')),
    CHECK (source IN (
        'openalex', 'semantic_scholar', 'pubmed', 'arxiv',
        'europe_pmc', 'crossref', 'unpaywall',
        'web', 'memory', 'other'
    )),
    CHECK (pass IN (1, 2)),
    CHECK (subagent_role IS NULL OR subagent_role IN (
        'scout', 'skeptic', 'methodologist', 'synthesizer',
        'critic', 'orchestrator'
    ))
);

CREATE INDEX IF NOT EXISTS research_searches_project_idx
    ON research_searches (research_project_id, created_at DESC);
CREATE INDEX IF NOT EXISTS research_searches_source_idx ON research_searches (source);

CREATE TABLE IF NOT EXISTS research_evidence (
    id                            TEXT PRIMARY KEY,
    research_project_id           TEXT NOT NULL REFERENCES research_projects(id) ON DELETE CASCADE,
    claim                         TEXT NOT NULL,
    source_doi                    TEXT,
    source_url                    TEXT,
    source_title                  TEXT,
    source_authors                TEXT,             -- json-encoded list
    source_year                   INTEGER,
    source_venue                  TEXT,
    source_tier                   INTEGER NOT NULL,
    supports_or_refutes           TEXT NOT NULL DEFAULT 'background',
    confidence                    REAL,
    quote_span                    TEXT,
    quote_locator                 TEXT,
    retrieved_by_role             TEXT,
    retrieved_by_subagent_run_id  TEXT,
    methodology_grade             TEXT,
    effect_size                   TEXT,             -- json as text
    superseded_by                 TEXT REFERENCES research_evidence(id) ON DELETE SET NULL,
    notes                         TEXT,
    created_at                    TEXT NOT NULL DEFAULT (datetime('now')),
    CHECK (source_tier BETWEEN 1 AND 5),
    CHECK (supports_or_refutes IN ('supports', 'refutes', 'mixed', 'background')),
    CHECK (retrieved_by_role IS NULL OR retrieved_by_role IN (
        'scout', 'skeptic', 'methodologist', 'synthesizer',
        'critic', 'orchestrator'
    )),
    CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1))
);

CREATE INDEX IF NOT EXISTS research_evidence_project_idx
    ON research_evidence (research_project_id, created_at DESC);
CREATE INDEX IF NOT EXISTS research_evidence_doi_idx
    ON research_evidence (source_doi) WHERE source_doi IS NOT NULL;
CREATE INDEX IF NOT EXISTS research_evidence_stance_idx
    ON research_evidence (research_project_id, supports_or_refutes);
CREATE INDEX IF NOT EXISTS research_evidence_tier_idx
    ON research_evidence (research_project_id, source_tier);
