# Changelog

All notable changes to this project will be documented in this file.

The format is loosely based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0] - 2026-06-02

### Added
- `lib/scholar.py` — stdlib-urllib adapter over OpenAlex, Semantic Scholar,
  PubMed, arXiv, Europe PMC, Crossref, and Unpaywall. Five actions:
  `search`, `multi_search`, `get`, `find_doi`, `resolve_oa`. Returns a
  uniform normalized hit schema across all sources.
- `lib/synthesis_doc_builder.py` — `python-docx` + `matplotlib` helper
  that renders the synthesis doc (forest plot, PRISMA flow, stance
  heat-table) with a pluggable upload callback.
- `pyproject.toml` — installable package. Core is stdlib-only; the
  `[viz]` extra adds `python-docx`, `matplotlib`, and `numpy` for the
  synthesis doc builder.
- `tests/test_scholar_smoke.py` — stdlib `unittest` coverage with
  monkeypatched `urllib.request.urlopen`. Network-free.
- `tests/test_synthesis_doc_builder_smoke.py` — stdlib `unittest`
  coverage; tests that require `python-docx` or `matplotlib` skip
  cleanly when those soft deps are absent.

### Changed
- `lib/scholar.py` exposes `configure(contact_email, app_name)` and
  honors `SCHOLAR_CONTACT_EMAIL` env at import-time. Without it,
  polite-pool `mailto=` params are omitted and a generic User-Agent
  is sent. Embedding-based dedup in `multi_search` is now pluggable
  via `set_embedding_deduper(fn)`; without a registered deduper,
  embedding modes degrade to no-op.
- `lib/synthesis_doc_builder.py` decouples Drive/upload concerns
  behind an `Uploader = Callable[[Path, str, str], dict]` parameter
  on `build_synthesis_doc`. Without an uploader, the helper returns
  the local `.docx` path and the result is `uploaded=False`.
- `manifests/deep-research.v0.4.json` bumps `tool.version` to `0.2.0`.
- `SKILL.md` drops the v0.1 hedge — `lib/synthesis_doc_builder.py`
  is now part of the shipped reference implementation.
- `README.md` "What ships" tables updated for v0.2.0; "Quickstart"
  shows the new `pip install "deep-research[viz]"` form.

### Notes
- No runtime breaking changes for skill-bundle consumers — the SKILL
  protocol surface is unchanged. The library additions are reference
  code that orchestrators can wire into their own runtime.

## [0.1.1] - 2026-06-01

### Fixed
- Redacted author surname from `LICENSE`, `README.md`, and the manifest
  to comply with the project's public_identity rule.
- Removed `$schema` property from `manifests/deep-research.v0.4.json`
  to satisfy `additionalProperties: false` in the v0.4 manifest schema.

## [0.1.0] - 2026-06-01

### Added
- Initial public release.
- `SKILL.md`: full protocol, agent-runtime-agnostic.
- `schema/schema.sql` + `schema/schema_sqlite.sql`: three append-only
  research tables.
- `agents/{scout,skeptic,methodologist,synthesizer,critic}.md`: role
  prompts as plain text.
- `manifests/deep-research.v0.4.json`: install-manifest-spec v0.4
  declaration.
- `examples/cholesterol_primary_prevention/`: a real run, end to end.

[0.2.0]: https://github.com/drknowhow/deep-research/releases/tag/v0.2.0
[0.1.1]: https://github.com/drknowhow/deep-research/releases/tag/v0.1.1
[0.1.0]: https://github.com/drknowhow/deep-research/releases/tag/v0.1.0
