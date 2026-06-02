"""scholar — unified search adapter across six free academic APIs.

Reference implementation for the ``deep_research`` protocol. One module,
five actions, six sources. Returns a uniform normalized hit schema across
all sources so subagents (Scout / Skeptic / Methodologist / Synthesizer)
don't have to learn six response shapes.

Actions
-------
- ``search``       — one query against one source.
- ``multi_search`` — fan out the same query across N sources concurrently,
                     dedupe by DOI (fallback: title hash), return merged hits.
- ``get``          — fetch one record by source-native id (DOI/PMID/arxiv id/…)
- ``find_doi``     — best-match DOI for a paper title (uses openalex+crossref).
- ``resolve_oa``   — DOI -> Unpaywall OA-location lookup.

Sources (all free, no API keys; "polite-pool" contact email is sent in
queries so the APIs queue you favourably — call :func:`configure` to set
your own contact email):

- ``openalex``         — broadest metadata, citation graph, abstract-via-inverted-index.
- ``semantic_scholar`` — unique TLDR one-liners; citation counts; OA PDF links.
- ``pubmed``           — biomedical gold standard. esearch + esummary (no efetch in v1
                         — abstract is left null and Pass-2 full-text retrieval handles it).
- ``arxiv``            — preprints. Atom XML parsed with stdlib xml.etree.
- ``europe_pmc``       — DOI/PMID/PMC IDs, abstracts, citation counts.
- ``crossref``         — DOI-first, good for verification.

Returns
-------
On success: ``{"ok": True, "action": ..., "source": ..., "query": ..., "hits": [...], ...}``.
On failure: ``{"ok": False, "error": ..., ...}``.

Normalized hit schema (uniform across all sources)::

    {
      "id":               "<source>:<source-native-id>",
      "doi":              "10.x/..." | None,
      "title":            str,
      "authors":          [str, ...],
      "year":             int | None,
      "venue":            str,
      "abstract":         str | None,
      "citation_count":   int | None,
      "url":              str,
      "open_access_url":  str | None,
      "tldr":             str | None,   # semantic_scholar only
      "source_tier_hint": 1 | 2 | 3 | None,
      "raw":              {original-source-response-fragment},
    }

Design rules
------------
- **stdlib urllib only** — no third-party HTTP deps.
- **Direct HTTPS, never proxy.** Routing scholarly traffic through a generic
  HTTP proxy interferes with polite-pool routing — reach upstream APIs
  directly.
- Per-request timeout: 15s. On socket.timeout / HTTP-5xx, one retry with 1s
  backoff, then surface ``{ok: False, source, error}``. In ``multi_search``
  partial failure is fine — successful sources' hits + an ``errors`` list.
- Hard limits: query length 1000, per-source limit 100, raw response 5 MB
  (``truncated=True`` flag when cut).
- Concurrent fan-out: ``concurrent.futures.ThreadPoolExecutor`` — stdlib
  urllib is sync.

Configuration
-------------
Set the polite-pool contact email and the User-Agent string via
:func:`configure` at import time, or via the ``SCHOLAR_CONTACT_EMAIL``
environment variable. With no configuration the module sends a generic
User-Agent and omits the contact email from polite-pool params — APIs
still work but you forfeit the polite-pool benefits.

    from lib import scholar
    scholar.configure(contact_email="me@example.org", app_name="my-agent")
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Optional


# ---------------------------------------------------------------------------
# Configuration (module-global; set via configure() or env)
# ---------------------------------------------------------------------------

_DEFAULT_APP_NAME = "deep-research-scholar/1.0"
_USER_AGENT = _DEFAULT_APP_NAME
_CONTACT_EMAIL: Optional[str] = None


def configure(contact_email: Optional[str] = None,
              app_name: Optional[str] = None) -> None:
    """Set the polite-pool contact email and User-Agent string.

    Args:
        contact_email: address sent in ``mailto=`` query params for the
            APIs that support it (OpenAlex, Crossref, Unpaywall, PubMed).
            When None, polite-pool params are omitted.
        app_name: User-Agent string. When None, keeps the prior value
            (or the default ``deep-research-scholar/1.0``).

    Calling configure() with no arguments leaves the current configuration
    unchanged. Call it again later to update — module-global state is
    mutated in place.
    """
    global _USER_AGENT, _CONTACT_EMAIL
    if contact_email is not None:
        _CONTACT_EMAIL = contact_email.strip() or None
    if app_name is not None:
        _USER_AGENT = app_name.strip() or _DEFAULT_APP_NAME


# Honor SCHOLAR_CONTACT_EMAIL as a fallback at import-time.
_env_email = os.environ.get("SCHOLAR_CONTACT_EMAIL")
if _env_email:
    _CONTACT_EMAIL = _env_email.strip() or None


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

REQUEST_TIMEOUT_S = 15
RETRY_BACKOFF_S = 1.0
MAX_QUERY_LEN = 1000
MAX_PER_SOURCE_LIMIT = 100
DEFAULT_LIMIT = 20
MAX_RAW_BYTES = 5 * 1024 * 1024  # 5 MB

SOURCES: tuple[str, ...] = (
    "openalex",
    "semantic_scholar",
    "pubmed",
    "arxiv",
    "europe_pmc",
    "crossref",
)

# Unpaywall (DOI -> OA-PDF resolver) — free, no key, polite-pool via email.
UNPAYWALL_BASE = "https://api.unpaywall.org/v2"

# Valid values for multi_search's ``dedupe_mode`` parameter.
#   - "hash":  DOI / title-hash dedup only (the default).
#   - "none":  skip dedup — return the raw merged list.
# Embedding-based dedup is supported when a caller-provided embedding
# dedup function is wired in; see _dedupe_hits_with_embedding for the
# extension point.
_DEDUPE_MODES: tuple[str, ...] = ("hash", "embedding", "both", "none")


# ---------------------------------------------------------------------------
# Result envelope helpers
# ---------------------------------------------------------------------------

def _ok(**payload: Any) -> dict:
    return {"ok": True, **payload}


def _err(msg: str, **extra: Any) -> dict:
    return {"ok": False, "error": msg, **extra}


# ---------------------------------------------------------------------------
# HTTP helper with timeout + single retry + byte cap.
#
# Returns (body_bytes, truncated_flag, raised_exception_or_None).
# Failures come back as a {ok: False} envelope so multi_search can collect
# partial results cleanly.
# ---------------------------------------------------------------------------

def _http_get(
    url: str,
    *,
    extra_headers: Optional[dict[str, str]] = None,
    accept: str = "application/json",
) -> tuple[Optional[bytes], bool, Optional[str]]:
    headers = {"User-Agent": _USER_AGENT, "Accept": accept}
    if extra_headers:
        headers.update(extra_headers)

    last_err: Optional[str] = None
    for attempt in (1, 2):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_S) as resp:
                # Cap the read to MAX_RAW_BYTES + 1 so we can detect overflow.
                raw = resp.read(MAX_RAW_BYTES + 1)
            truncated = len(raw) > MAX_RAW_BYTES
            if truncated:
                raw = raw[:MAX_RAW_BYTES]
            return raw, truncated, None
        except (socket.timeout, urllib.error.URLError) as e:
            # urllib.error.HTTPError is a subclass of URLError — branch on
            # whether the server responded with a 5xx (retryable) or not.
            if isinstance(e, urllib.error.HTTPError):
                if e.code < 500:
                    return None, False, f"HTTP {e.code}: {e.reason}"
                last_err = f"HTTP {e.code}: {e.reason}"
            else:
                last_err = f"{type(e).__name__}: {e}"
        except Exception as e:  # noqa: BLE001
            last_err = f"{type(e).__name__}: {e}"

        if attempt == 1:
            time.sleep(RETRY_BACKOFF_S)
    return None, False, last_err


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

def _validate_query(query: Any) -> Optional[str]:
    if not isinstance(query, str) or not query.strip():
        return "query must be a non-empty string"
    if len(query) > MAX_QUERY_LEN:
        return f"query exceeds {MAX_QUERY_LEN} chars"
    return None


def _validate_source(source: Any) -> Optional[str]:
    if source not in SOURCES:
        return (
            f"unknown source {source!r}; available: {list(SOURCES)}"
        )
    return None


def _validate_limit(limit: Any) -> tuple[int, Optional[str]]:
    try:
        n = int(limit) if limit is not None else DEFAULT_LIMIT
    except (TypeError, ValueError):
        return DEFAULT_LIMIT, "limit must be an integer"
    if n < 1:
        return DEFAULT_LIMIT, "limit must be >= 1"
    if n > MAX_PER_SOURCE_LIMIT:
        n = MAX_PER_SOURCE_LIMIT
    return n, None


# ---------------------------------------------------------------------------
# Shared normalization helpers
# ---------------------------------------------------------------------------

def _reconstruct_openalex_abstract(inverted: Optional[dict]) -> Optional[str]:
    """Invert OpenAlex's abstract_inverted_index back into a string.

    The format is ``{"word": [position, ...]}`` — sort all (position, word)
    pairs by position and join. Returns None when the input is empty/falsy.
    """
    if not inverted or not isinstance(inverted, dict):
        return None
    positions: list[tuple[int, str]] = []
    for word, idxs in inverted.items():
        if not isinstance(idxs, list):
            continue
        for idx in idxs:
            if isinstance(idx, int):
                positions.append((idx, word))
    if not positions:
        return None
    positions.sort()
    return " ".join(w for _, w in positions)


def _normalize_doi(raw: Any) -> Optional[str]:
    """Strip URL prefix and lowercase the registrant. None when not a DOI."""
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    s = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", s, flags=re.IGNORECASE)
    s = re.sub(r"^doi:\s*", "", s, flags=re.IGNORECASE)
    if not s.startswith("10."):
        return None
    return s.lower()


def _title_hash_key(title: Optional[str]) -> Optional[str]:
    """Normalized title for dedup: lowercase, alphanumeric only."""
    if not title:
        return None
    return re.sub(r"[^a-z0-9]+", "", title.lower()) or None


def _polite_email_param(extra: Optional[dict] = None) -> dict[str, str]:
    """Inject ``mailto=`` into a params dict when the contact email is set."""
    params = dict(extra) if extra else {}
    if _CONTACT_EMAIL:
        params["mailto"] = _CONTACT_EMAIL
    return params


# ---------------------------------------------------------------------------
# Per-source: OpenAlex
# ---------------------------------------------------------------------------

OPENALEX_BASE = "https://api.openalex.org/works"


def _build_openalex_search_url(query: str, limit: int, filters: dict) -> str:
    params = _polite_email_param({
        "search": query,
        "per-page": str(limit),
    })
    f_parts: list[str] = []
    if filters.get("date_from"):
        f_parts.append(f"from_publication_date:{filters['date_from']}")
    if filters.get("date_to"):
        f_parts.append(f"to_publication_date:{filters['date_to']}")
    if filters.get("open_access") is True:
        f_parts.append("is_oa:true")
    if f_parts:
        params["filter"] = ",".join(f_parts)
    return f"{OPENALEX_BASE}?{urllib.parse.urlencode(params)}"


def _openalex_tier_hint(work: dict) -> Optional[int]:
    """1 if journal article; 3 if review; 2 if posted-content (preprint)."""
    work_type = (work.get("type") or "").lower()
    if work_type == "review":
        return 3
    if work_type in ("posted-content", "preprint"):
        return 2
    loc = (work.get("primary_location") or {}).get("source") or {}
    if (loc.get("type") or "").lower() == "journal" and work_type == "article":
        return 1
    return None


def _normalize_openalex_work(work: dict) -> dict:
    doi = _normalize_doi(work.get("doi"))
    authorships = work.get("authorships") or []
    authors = [
        (a.get("author") or {}).get("display_name")
        for a in authorships
        if isinstance(a, dict)
    ]
    authors = [a for a in authors if a]
    venue = ""
    loc = work.get("primary_location") or {}
    if isinstance(loc, dict):
        src = loc.get("source") or {}
        if isinstance(src, dict):
            venue = src.get("display_name") or ""
    oa = work.get("open_access") or {}
    return {
        "id": f"openalex:{(work.get('id') or '').rsplit('/', 1)[-1]}",
        "doi": doi,
        "title": work.get("title") or work.get("display_name") or "",
        "authors": authors,
        "year": work.get("publication_year"),
        "venue": venue,
        "abstract": _reconstruct_openalex_abstract(
            work.get("abstract_inverted_index")
        ),
        "citation_count": work.get("cited_by_count"),
        "url": work.get("id") or "",
        "open_access_url": (oa.get("oa_url") if isinstance(oa, dict) else None),
        "tldr": None,
        "source_tier_hint": _openalex_tier_hint(work),
        "raw": work,
    }


def _search_openalex(query: str, limit: int, filters: dict) -> dict:
    url = _build_openalex_search_url(query, limit, filters)
    body, truncated, err = _http_get(url)
    if err is not None:
        return _err(err, source="openalex")
    try:
        data = json.loads(body or b"{}")
    except json.JSONDecodeError as e:
        return _err(f"json parse failed: {e}", source="openalex")
    works = data.get("results") or []
    return _ok(
        source="openalex",
        total=(data.get("meta") or {}).get("count"),
        hits=[_normalize_openalex_work(w) for w in works],
        truncated=truncated,
    )


def _get_openalex(id_: str) -> dict:
    """``id_`` accepts a bare openalex id (Wxxxxx), full URL, or DOI."""
    doi = _normalize_doi(id_)
    if doi is not None:
        ident = f"doi:{doi}"
    elif id_.startswith("http"):
        ident = id_.rsplit("/", 1)[-1]
    else:
        ident = id_
    suffix = f"?mailto={_CONTACT_EMAIL}" if _CONTACT_EMAIL else ""
    url = f"{OPENALEX_BASE}/{urllib.parse.quote(ident, safe='')}{suffix}"
    body, truncated, err = _http_get(url)
    if err is not None:
        return _err(err, source="openalex")
    try:
        work = json.loads(body or b"{}")
    except json.JSONDecodeError as e:
        return _err(f"json parse failed: {e}", source="openalex")
    return _ok(source="openalex", hit=_normalize_openalex_work(work), truncated=truncated)


# ---------------------------------------------------------------------------
# Per-source: Semantic Scholar
# ---------------------------------------------------------------------------

SS_BASE = "https://api.semanticscholar.org/graph/v1"
SS_FIELDS = (
    "title,abstract,authors,year,venue,externalIds,"
    "citationCount,tldr,openAccessPdf"
)


def _normalize_ss_paper(p: dict) -> dict:
    external = p.get("externalIds") or {}
    doi = _normalize_doi(external.get("DOI"))
    authors = [
        a.get("name") for a in (p.get("authors") or [])
        if isinstance(a, dict) and a.get("name")
    ]
    tldr = (p.get("tldr") or {}).get("text") if isinstance(p.get("tldr"), dict) else None
    oa = p.get("openAccessPdf") or {}
    oa_url = oa.get("url") if isinstance(oa, dict) else None
    pid = p.get("paperId") or ""
    return {
        "id": f"semantic_scholar:{pid}",
        "doi": doi,
        "title": p.get("title") or "",
        "authors": authors,
        "year": p.get("year"),
        "venue": p.get("venue") or "",
        "abstract": p.get("abstract"),
        "citation_count": p.get("citationCount"),
        "url": f"https://www.semanticscholar.org/paper/{pid}" if pid else "",
        "open_access_url": oa_url,
        "tldr": tldr,
        # We can't tell tier reliably from SS metadata alone; leave null.
        "source_tier_hint": None,
        "raw": p,
    }


def _search_semantic_scholar(query: str, limit: int, filters: dict) -> dict:
    params = {"query": query, "limit": str(limit), "fields": SS_FIELDS}
    if filters.get("date_from") or filters.get("date_to"):
        lo = filters.get("date_from") or ""
        hi = filters.get("date_to") or ""
        # SS uses "year" param with "YYYY:YYYY" range or "YYYY-".
        lo_y = lo.split("-")[0] if lo else ""
        hi_y = hi.split("-")[0] if hi else ""
        params["year"] = f"{lo_y}-{hi_y}".strip("-") or ""
        if not params["year"]:
            params.pop("year")
    if filters.get("open_access") is True:
        params["openAccessPdf"] = ""
    url = f"{SS_BASE}/paper/search?{urllib.parse.urlencode(params)}"
    body, truncated, err = _http_get(url)
    if err is not None:
        return _err(err, source="semantic_scholar")
    try:
        data = json.loads(body or b"{}")
    except json.JSONDecodeError as e:
        return _err(f"json parse failed: {e}", source="semantic_scholar")
    papers = data.get("data") or []
    return _ok(
        source="semantic_scholar",
        total=data.get("total"),
        hits=[_normalize_ss_paper(p) for p in papers],
        truncated=truncated,
    )


def _get_semantic_scholar(id_: str) -> dict:
    doi = _normalize_doi(id_)
    if doi is not None:
        ident = f"DOI:{doi}"
    elif id_.lower().startswith("pmid:") or id_.isdigit():
        # SS supports PMID:nnn lookup
        ident = id_ if ":" in id_ else f"PMID:{id_}"
    elif id_.lower().startswith("arxiv:"):
        ident = id_  # SS accepts ARXIV:xxx but also arxiv:xxx
    else:
        ident = id_
    url = f"{SS_BASE}/paper/{urllib.parse.quote(ident, safe=':')}?fields={SS_FIELDS}"
    body, truncated, err = _http_get(url)
    if err is not None:
        return _err(err, source="semantic_scholar")
    try:
        paper = json.loads(body or b"{}")
    except json.JSONDecodeError as e:
        return _err(f"json parse failed: {e}", source="semantic_scholar")
    return _ok(
        source="semantic_scholar",
        hit=_normalize_ss_paper(paper),
        truncated=truncated,
    )


# ---------------------------------------------------------------------------
# Per-source: PubMed (esearch + esummary; no efetch in v1)
# ---------------------------------------------------------------------------

PUBMED_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def _pubmed_polite_params() -> dict[str, str]:
    params = {"tool": "deep-research-scholar"}
    if _CONTACT_EMAIL:
        params["email"] = _CONTACT_EMAIL
    return params


def _normalize_pubmed_summary(pmid: str, s: dict) -> dict:
    authors = [
        a.get("name") for a in (s.get("authors") or [])
        if isinstance(a, dict) and a.get("name")
    ]
    article_ids = s.get("articleids") or []
    doi = None
    for aid in article_ids:
        if isinstance(aid, dict) and (aid.get("idtype") or "").lower() == "doi":
            doi = _normalize_doi(aid.get("value"))
            if doi:
                break
    year: Optional[int] = None
    pub_date = s.get("pubdate") or ""
    m = re.match(r"(\d{4})", pub_date)
    if m:
        try:
            year = int(m.group(1))
        except ValueError:
            year = None
    return {
        "id": f"pubmed:{pmid}",
        "doi": doi,
        "title": s.get("title") or "",
        "authors": authors,
        "year": year,
        "venue": s.get("fulljournalname") or s.get("source") or "",
        # v1 deliberately skips efetch (XML abstract retrieval); the Pass-2
        # full-text step will populate abstract via europe_pmc / openalex.
        "abstract": None,
        "citation_count": None,
        "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        "open_access_url": None,
        "tldr": None,
        "source_tier_hint": 1,  # PubMed-indexed = peer-reviewed by default.
        "raw": s,
    }


def _search_pubmed(query: str, limit: int, filters: dict) -> dict:
    esearch_params = {
        "db": "pubmed",
        "term": query,
        "retmode": "json",
        "retmax": str(limit),
        **_pubmed_polite_params(),
    }
    if filters.get("date_from") or filters.get("date_to"):
        # Use mindate/maxdate (YYYY/MM/DD) with date_type=pdat by convention.
        if filters.get("date_from"):
            esearch_params["mindate"] = filters["date_from"].replace("-", "/")
        if filters.get("date_to"):
            esearch_params["maxdate"] = filters["date_to"].replace("-", "/")
        esearch_params["datetype"] = "pdat"
    esearch_url = f"{PUBMED_BASE}/esearch.fcgi?{urllib.parse.urlencode(esearch_params)}"
    body, truncated_es, err = _http_get(esearch_url)
    if err is not None:
        return _err(err, source="pubmed")
    try:
        es_data = json.loads(body or b"{}")
    except json.JSONDecodeError as e:
        return _err(f"esearch json parse failed: {e}", source="pubmed")
    es_result = es_data.get("esearchresult") or {}
    pmids = es_result.get("idlist") or []
    total_raw = es_result.get("count")
    try:
        total = int(total_raw) if total_raw is not None else None
    except (TypeError, ValueError):
        total = None
    if not pmids:
        return _ok(source="pubmed", total=total, hits=[], truncated=truncated_es)

    esummary_params = {
        "db": "pubmed",
        "id": ",".join(pmids),
        "retmode": "json",
        **_pubmed_polite_params(),
    }
    esummary_url = f"{PUBMED_BASE}/esummary.fcgi?{urllib.parse.urlencode(esummary_params)}"
    body2, truncated_su, err2 = _http_get(esummary_url)
    if err2 is not None:
        return _err(err2, source="pubmed")
    try:
        su_data = json.loads(body2 or b"{}")
    except json.JSONDecodeError as e:
        return _err(f"esummary json parse failed: {e}", source="pubmed")
    result = su_data.get("result") or {}
    hits = []
    for pmid in pmids:
        s = result.get(pmid)
        if isinstance(s, dict):
            hits.append(_normalize_pubmed_summary(pmid, s))
    return _ok(
        source="pubmed",
        total=total,
        hits=hits,
        truncated=(truncated_es or truncated_su),
    )


def _get_pubmed(id_: str) -> dict:
    # Strip "pubmed:" / "PMID:" prefix; what's left should be digits.
    pmid = id_
    pmid = re.sub(r"^(?:pubmed|pmid):", "", pmid, flags=re.IGNORECASE)
    if not pmid.isdigit():
        return _err(f"pubmed id must be numeric PMID, got {id_!r}", source="pubmed")
    params = {
        "db": "pubmed",
        "id": pmid,
        "retmode": "json",
        **_pubmed_polite_params(),
    }
    url = f"{PUBMED_BASE}/esummary.fcgi?{urllib.parse.urlencode(params)}"
    body, truncated, err = _http_get(url)
    if err is not None:
        return _err(err, source="pubmed")
    try:
        data = json.loads(body or b"{}")
    except json.JSONDecodeError as e:
        return _err(f"json parse failed: {e}", source="pubmed")
    s = (data.get("result") or {}).get(pmid)
    if not isinstance(s, dict):
        return _err(f"PMID {pmid} not found", source="pubmed")
    return _ok(source="pubmed", hit=_normalize_pubmed_summary(pmid, s), truncated=truncated)


# ---------------------------------------------------------------------------
# Per-source: arXiv (Atom XML over export.arxiv.org)
# ---------------------------------------------------------------------------

ARXIV_BASE = "http://export.arxiv.org/api/query"
ARXIV_NS = {
    "a": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
    "opensearch": "http://a9.com/-/spec/opensearch/1.1/",
}


def _normalize_arxiv_entry(entry: ET.Element) -> dict:
    def _text(path: str) -> str:
        el = entry.find(path, ARXIV_NS)
        return (el.text or "").strip() if el is not None and el.text else ""

    arxiv_url = _text("a:id")
    arxiv_id = arxiv_url.rsplit("/", 1)[-1] if arxiv_url else ""
    title = _text("a:title").replace("\n", " ").strip()
    summary = _text("a:summary").replace("\n", " ").strip()
    published = _text("a:published")
    year: Optional[int] = None
    if len(published) >= 4 and published[:4].isdigit():
        year = int(published[:4])
    authors = []
    for a in entry.findall("a:author/a:name", ARXIV_NS):
        if a.text:
            authors.append(a.text.strip())
    doi_el = entry.find("arxiv:doi", ARXIV_NS)
    doi = _normalize_doi(doi_el.text) if doi_el is not None and doi_el.text else None
    # arXiv categories live in <category term="..."/> attributes; capture the
    # primary one as the "venue" surrogate so the field isn't empty.
    primary_cat = entry.find("arxiv:primary_category", ARXIV_NS)
    venue = (primary_cat.get("term") if primary_cat is not None else "") or "arXiv"
    return {
        "id": f"arxiv:{arxiv_id}",
        "doi": doi,
        "title": title,
        "authors": authors,
        "year": year,
        "venue": venue,
        "abstract": summary or None,
        "citation_count": None,  # arXiv API doesn't expose citations.
        "url": arxiv_url or (f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else ""),
        "open_access_url": (
            f"https://arxiv.org/pdf/{arxiv_id}" if arxiv_id else None
        ),
        "tldr": None,
        "source_tier_hint": 2,  # arXiv = preprint by definition.
        "raw": {
            "arxiv_id": arxiv_id,
            "primary_category": primary_cat.get("term") if primary_cat is not None else None,
            "published": published,
        },
    }


def _search_arxiv(query: str, limit: int, filters: dict) -> dict:
    # arXiv search supports field-prefixed queries; we pass the user query
    # through `all:` which matches title + abstract + authors + comment.
    search_query = f"all:{query}"
    # date filtering is supported via submittedDate window:
    #   submittedDate:[YYYYMMDDhhmm TO YYYYMMDDhhmm]
    if filters.get("date_from") or filters.get("date_to"):
        df = (filters.get("date_from") or "1900-01-01").replace("-", "")
        dt = (filters.get("date_to") or "2099-12-31").replace("-", "")
        search_query += f" AND submittedDate:[{df}0000 TO {dt}2359]"
    params = {
        "search_query": search_query,
        "max_results": str(limit),
        "sortBy": "relevance",
        "sortOrder": "descending",
    }
    url = f"{ARXIV_BASE}?{urllib.parse.urlencode(params)}"
    body, truncated, err = _http_get(url, accept="application/atom+xml")
    if err is not None:
        return _err(err, source="arxiv")
    try:
        root = ET.fromstring(body or b"<feed/>")
    except ET.ParseError as e:
        return _err(f"atom parse failed: {e}", source="arxiv")
    total_el = root.find("opensearch:totalResults", ARXIV_NS)
    total: Optional[int] = None
    if total_el is not None and total_el.text and total_el.text.isdigit():
        total = int(total_el.text)
    entries = root.findall("a:entry", ARXIV_NS)
    return _ok(
        source="arxiv",
        total=total,
        hits=[_normalize_arxiv_entry(e) for e in entries],
        truncated=truncated,
    )


def _get_arxiv(id_: str) -> dict:
    # Accept "arxiv:2401.12345v1", "2401.12345", or full URL.
    raw_id = id_
    raw_id = re.sub(r"^arxiv:", "", raw_id, flags=re.IGNORECASE)
    raw_id = raw_id.rsplit("/", 1)[-1]
    params = {"id_list": raw_id, "max_results": "1"}
    url = f"{ARXIV_BASE}?{urllib.parse.urlencode(params)}"
    body, truncated, err = _http_get(url, accept="application/atom+xml")
    if err is not None:
        return _err(err, source="arxiv")
    try:
        root = ET.fromstring(body or b"<feed/>")
    except ET.ParseError as e:
        return _err(f"atom parse failed: {e}", source="arxiv")
    entries = root.findall("a:entry", ARXIV_NS)
    if not entries:
        return _err(f"arxiv id {raw_id!r} not found", source="arxiv")
    return _ok(
        source="arxiv",
        hit=_normalize_arxiv_entry(entries[0]),
        truncated=truncated,
    )


# ---------------------------------------------------------------------------
# Per-source: Europe PMC
# ---------------------------------------------------------------------------

EUROPE_PMC_BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest"


def _normalize_europe_pmc_result(r: dict) -> dict:
    doi = _normalize_doi(r.get("doi"))
    pmid = r.get("pmid") or ""
    pmcid = r.get("pmcid") or ""
    authors_str = r.get("authorString") or ""
    authors = [a.strip() for a in authors_str.split(",") if a.strip()]
    year: Optional[int] = None
    pub_year = r.get("pubYear")
    if pub_year:
        try:
            year = int(pub_year)
        except (TypeError, ValueError):
            year = None
    venue = ""
    ji = r.get("journalInfo") or {}
    if isinstance(ji, dict):
        j = ji.get("journal") or {}
        if isinstance(j, dict):
            venue = j.get("title") or j.get("medlineAbbreviation") or ""
    if not venue:
        venue = r.get("bookOrReportDetails", {}).get("publisher", "") if isinstance(r.get("bookOrReportDetails"), dict) else ""

    # Build canonical URL: PMC if available, else PMID, else DOI.
    if pmcid:
        url = f"https://europepmc.org/article/PMC/{pmcid.lstrip('PMC')}"
        oa_url = f"https://europepmc.org/backend/ptpmcrender.fcgi?accid={pmcid}&blobtype=pdf"
    elif pmid:
        url = f"https://europepmc.org/article/MED/{pmid}"
        oa_url = None
    elif doi:
        url = f"https://doi.org/{doi}"
        oa_url = None
    else:
        url = ""
        oa_url = None
    return {
        "id": f"europe_pmc:{r.get('id') or pmid or pmcid or doi or ''}",
        "doi": doi,
        "title": r.get("title") or "",
        "authors": authors,
        "year": year,
        "venue": venue,
        "abstract": r.get("abstractText"),
        "citation_count": r.get("citedByCount"),
        "url": url,
        "open_access_url": oa_url,
        "tldr": None,
        # Source field discriminates: MED (PubMed-indexed) -> tier 1;
        # PPR (preprint) -> tier 2; CTX (CiteSeerX), ETH, NBK -> null.
        "source_tier_hint": (
            1 if r.get("source") == "MED" else
            (2 if r.get("source") == "PPR" else None)
        ),
        "raw": r,
    }


def _search_europe_pmc(query: str, limit: int, filters: dict) -> dict:
    q = query
    if filters.get("date_from") or filters.get("date_to"):
        df = filters.get("date_from") or "1900-01-01"
        dt = filters.get("date_to") or "2099-12-31"
        q = f"({q}) AND (FIRST_PDATE:[{df} TO {dt}])"
    if filters.get("open_access") is True:
        q = f"({q}) AND OPEN_ACCESS:Y"
    params = {
        "query": q,
        "format": "json",
        "pageSize": str(limit),
        "resultType": "core",
    }
    url = f"{EUROPE_PMC_BASE}/search?{urllib.parse.urlencode(params)}"
    body, truncated, err = _http_get(url)
    if err is not None:
        return _err(err, source="europe_pmc")
    try:
        data = json.loads(body or b"{}")
    except json.JSONDecodeError as e:
        return _err(f"json parse failed: {e}", source="europe_pmc")
    results = ((data.get("resultList") or {}).get("result")) or []
    return _ok(
        source="europe_pmc",
        total=data.get("hitCount"),
        hits=[_normalize_europe_pmc_result(r) for r in results],
        truncated=truncated,
    )


def _get_europe_pmc(id_: str) -> dict:
    """Resolve by DOI / PMID / PMCID — issue a search query that targets it."""
    doi = _normalize_doi(id_)
    if doi is not None:
        q = f"DOI:{doi}"
    elif id_.upper().startswith("PMC"):
        q = f"PMCID:{id_.upper()}"
    elif id_.lower().startswith("pmid:"):
        q = f"EXT_ID:{id_.split(':', 1)[1]} AND SRC:MED"
    elif id_.isdigit():
        q = f"EXT_ID:{id_} AND SRC:MED"
    else:
        q = id_
    res = _search_europe_pmc(q, limit=1, filters={})
    if not res.get("ok"):
        return res
    hits = res.get("hits") or []
    if not hits:
        return _err(f"europe_pmc id {id_!r} not found", source="europe_pmc")
    return _ok(source="europe_pmc", hit=hits[0], truncated=res.get("truncated"))


# ---------------------------------------------------------------------------
# Per-source: Crossref
# ---------------------------------------------------------------------------

CROSSREF_BASE = "https://api.crossref.org/works"


def _normalize_crossref_item(it: dict) -> dict:
    doi = _normalize_doi(it.get("DOI"))
    title_arr = it.get("title") or []
    title = title_arr[0] if title_arr else ""
    authors_arr = it.get("author") or []
    authors = []
    for a in authors_arr:
        if not isinstance(a, dict):
            continue
        name_parts = []
        if a.get("given"):
            name_parts.append(a["given"])
        if a.get("family"):
            name_parts.append(a["family"])
        if name_parts:
            authors.append(" ".join(name_parts))
        elif a.get("name"):
            authors.append(a["name"])
    venue_arr = it.get("container-title") or []
    venue = venue_arr[0] if venue_arr else ""
    year: Optional[int] = None
    # issued.date-parts is the most reliable year locator.
    parts = ((it.get("issued") or {}).get("date-parts")) or []
    if parts and isinstance(parts[0], list) and parts[0]:
        try:
            year = int(parts[0][0])
        except (TypeError, ValueError):
            year = None
    crossref_type = (it.get("type") or "").lower()
    tier_hint: Optional[int] = None
    if crossref_type in ("journal-article",):
        tier_hint = 1
    elif crossref_type in ("posted-content", "preprint"):
        tier_hint = 2
    elif crossref_type in ("review-article",):
        tier_hint = 3
    return {
        "id": f"crossref:{doi or ''}",
        "doi": doi,
        "title": title,
        "authors": authors,
        "year": year,
        "venue": venue,
        # Crossref includes abstract for some records as JATS XML embedded
        # in a string. We surface it as-is; the consumer can strip tags.
        "abstract": it.get("abstract"),
        "citation_count": it.get("is-referenced-by-count"),
        "url": (f"https://doi.org/{doi}" if doi else (it.get("URL") or "")),
        "open_access_url": None,
        "tldr": None,
        "source_tier_hint": tier_hint,
        "raw": it,
    }


def _search_crossref(query: str, limit: int, filters: dict) -> dict:
    params = _polite_email_param({
        "query": query,
        "rows": str(limit),
    })
    filt_parts: list[str] = []
    if filters.get("date_from"):
        filt_parts.append(f"from-pub-date:{filters['date_from']}")
    if filters.get("date_to"):
        filt_parts.append(f"until-pub-date:{filters['date_to']}")
    if filters.get("open_access") is True:
        filt_parts.append("has-full-text:true")
    if filt_parts:
        params["filter"] = ",".join(filt_parts)
    url = f"{CROSSREF_BASE}?{urllib.parse.urlencode(params)}"
    body, truncated, err = _http_get(url)
    if err is not None:
        return _err(err, source="crossref")
    try:
        data = json.loads(body or b"{}")
    except json.JSONDecodeError as e:
        return _err(f"json parse failed: {e}", source="crossref")
    items = ((data.get("message") or {}).get("items")) or []
    return _ok(
        source="crossref",
        total=((data.get("message") or {}).get("total-results")),
        hits=[_normalize_crossref_item(it) for it in items],
        truncated=truncated,
    )


def _get_crossref(id_: str) -> dict:
    doi = _normalize_doi(id_) or id_
    suffix = f"?mailto={_CONTACT_EMAIL}" if _CONTACT_EMAIL else ""
    url = f"{CROSSREF_BASE}/{urllib.parse.quote(doi, safe='/')}{suffix}"
    body, truncated, err = _http_get(url)
    if err is not None:
        return _err(err, source="crossref")
    try:
        data = json.loads(body or b"{}")
    except json.JSONDecodeError as e:
        return _err(f"json parse failed: {e}", source="crossref")
    msg = data.get("message")
    if not isinstance(msg, dict):
        return _err(f"crossref id {id_!r} not found", source="crossref")
    return _ok(source="crossref", hit=_normalize_crossref_item(msg), truncated=truncated)


# ---------------------------------------------------------------------------
# Dispatch tables
# ---------------------------------------------------------------------------

_SEARCH_DISPATCH = {
    "openalex":        _search_openalex,
    "semantic_scholar": _search_semantic_scholar,
    "pubmed":          _search_pubmed,
    "arxiv":           _search_arxiv,
    "europe_pmc":      _search_europe_pmc,
    "crossref":        _search_crossref,
}

_GET_DISPATCH = {
    "openalex":        _get_openalex,
    "semantic_scholar": _get_semantic_scholar,
    "pubmed":          _get_pubmed,
    "arxiv":           _get_arxiv,
    "europe_pmc":      _get_europe_pmc,
    "crossref":        _get_crossref,
}


# ---------------------------------------------------------------------------
# Action: search
# ---------------------------------------------------------------------------

def _action_search(p: dict) -> dict:
    source = p.get("source")
    err = _validate_source(source)
    if err:
        return _err(err)
    err = _validate_query(p.get("query"))
    if err:
        return _err(err, source=source)
    limit, lerr = _validate_limit(p.get("limit"))
    if lerr:
        return _err(lerr, source=source)
    filters = p.get("filters") or {}
    if not isinstance(filters, dict):
        return _err("filters must be a dict", source=source)
    res = _SEARCH_DISPATCH[source](p["query"], limit, filters)
    res.setdefault("action", "search")
    res.setdefault("query", p["query"])
    return res


# ---------------------------------------------------------------------------
# Action: multi_search (concurrent fan-out + dedupe)
# ---------------------------------------------------------------------------

def _dedupe_hits(hits: list[dict]) -> list[dict]:
    """Dedupe by DOI when present, else by normalized-title hash.

    Preserves first-occurrence order. When a duplicate is encountered, we
    record the duplicate's source in the kept hit's ``also_found_in`` list
    so multi_search can show cross-source corroboration without dropping
    the audit trail.
    """
    seen: dict[str, int] = {}
    out: list[dict] = []
    for h in hits:
        key = (
            f"doi:{h.get('doi')}" if h.get("doi") else
            (f"title:{_title_hash_key(h.get('title'))}" if h.get("title") else None)
        )
        if key is None:
            out.append(h)
            continue
        if key in seen:
            idx = seen[key]
            also = out[idx].setdefault("also_found_in", [])
            src = (h.get("id") or "").split(":", 1)[0]
            if src and src not in also:
                also.append(src)
            continue
        seen[key] = len(out)
        out.append(h)
    return out


def _dedupe_key_title(h: dict) -> Optional[str]:
    """Embedding key for a hit: title + first-author surname when available.

    The first author disambiguates papers with near-identical titles
    (review vs original) — embedding sees the author as part of the
    signature, not just the topic words.
    """
    title = h.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    authors = h.get("authors") or []
    first = ""
    if isinstance(authors, list) and authors:
        a0 = authors[0]
        if isinstance(a0, str):
            first = a0.strip()
    if first:
        return f"{title.strip()} | {first}"
    return title.strip()


# Pluggable embedding-dedup hook. Default is a no-op pass-through. Wire a
# real implementation via ``set_embedding_deduper`` if your runtime offers
# an embeddings provider.
EmbeddingDeduper = Any  # Callable[[list[dict], threshold, key_fn], list[dict]]
_embedding_deduper: Optional[Any] = None


def set_embedding_deduper(fn: Any) -> None:
    """Register a callable ``fn(hits, threshold, key_fn) -> list[dict]``.

    When registered, ``multi_search(dedupe_mode="embedding"|"both")`` will
    invoke it after the hash-dedup pass. Callers without an embeddings
    provider can leave it unregistered — those modes degrade to no-op.
    """
    global _embedding_deduper
    _embedding_deduper = fn


def _dedupe_hits_with_embedding(
    hits: list[dict],
    threshold: float,
) -> list[dict]:
    """Embedding fold via the registered deduper (if any).

    Without a registered deduper this is a pass-through. Any exception
    from the registered function falls back to passing the list through
    unchanged — the hash pass is the safety net.
    """
    if _embedding_deduper is None:
        return list(hits)
    try:
        return _embedding_deduper(
            hits, threshold=threshold, key_fn=_dedupe_key_title,
        )
    except Exception:  # noqa: BLE001
        return list(hits)


def _action_multi_search(p: dict) -> dict:
    err = _validate_query(p.get("query"))
    if err:
        return _err(err)
    sources = p.get("sources") or list(SOURCES)
    if not isinstance(sources, (list, tuple)) or not sources:
        return _err("sources must be a non-empty list")
    bad = [s for s in sources if s not in SOURCES]
    if bad:
        return _err(f"unknown source(s): {bad}; available: {list(SOURCES)}")
    limit, lerr = _validate_limit(p.get("limit_per_source"))
    if lerr:
        return _err(lerr)
    filters = p.get("filters") or {}
    if not isinstance(filters, dict):
        return _err("filters must be a dict")

    # Dedup mode: legacy ``dedupe`` bool maps to {True -> "hash", False -> "none"}.
    # New ``dedupe_mode`` takes precedence when supplied.
    raw_mode = p.get("dedupe_mode")
    if raw_mode is None:
        raw_mode = "hash" if p.get("dedupe", True) else "none"
    if raw_mode not in _DEDUPE_MODES:
        return _err(
            f"unknown dedupe_mode {raw_mode!r}; "
            f"valid: {list(_DEDUPE_MODES)}"
        )
    embedding_threshold = p.get("embedding_threshold", 0.88)
    if not isinstance(embedding_threshold, (int, float)):
        return _err("embedding_threshold must be a number in [-1.0, 1.0]")
    if not (-1.0 <= float(embedding_threshold) <= 1.0):
        return _err(
            f"embedding_threshold must be in [-1.0, 1.0], "
            f"got {embedding_threshold!r}"
        )

    results: dict[str, dict] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(sources)) as ex:
        futures = {
            ex.submit(_SEARCH_DISPATCH[s], p["query"], limit, filters): s
            for s in sources
        }
        for fut in concurrent.futures.as_completed(futures):
            s = futures[fut]
            try:
                results[s] = fut.result()
            except Exception as e:  # noqa: BLE001
                results[s] = _err(f"{type(e).__name__}: {e}", source=s)

    merged: list[dict] = []
    per_source: dict[str, dict] = {}
    errors: list[dict] = []
    for s in sources:
        r = results.get(s) or {"ok": False, "error": "no result"}
        per_source[s] = {
            "ok": bool(r.get("ok")),
            "hit_count": len(r.get("hits") or []),
            "total": r.get("total"),
            "error": r.get("error"),
            "truncated": r.get("truncated", False),
        }
        if r.get("ok"):
            merged.extend(r.get("hits") or [])
        else:
            errors.append({"source": s, "error": r.get("error")})

    if raw_mode == "hash":
        merged = _dedupe_hits(merged)
    elif raw_mode == "embedding":
        merged = _dedupe_hits_with_embedding(merged, float(embedding_threshold))
    elif raw_mode == "both":
        merged = _dedupe_hits(merged)
        merged = _dedupe_hits_with_embedding(merged, float(embedding_threshold))
    # "none" → no-op

    return _ok(
        action="multi_search",
        query=p["query"],
        sources=list(sources),
        hits=merged,
        per_source=per_source,
        errors=errors,
        dedupe_mode=raw_mode,
        embedding_threshold=float(embedding_threshold),
    )


# ---------------------------------------------------------------------------
# Action: get
# ---------------------------------------------------------------------------

def _action_get(p: dict) -> dict:
    source = p.get("source")
    err = _validate_source(source)
    if err:
        return _err(err)
    id_ = p.get("id")
    if not isinstance(id_, str) or not id_.strip():
        return _err("id must be a non-empty string", source=source)
    res = _GET_DISPATCH[source](id_.strip())
    res.setdefault("action", "get")
    return res


# ---------------------------------------------------------------------------
# Action: find_doi (title-search across openalex + crossref, best-match score)
# ---------------------------------------------------------------------------

def _normalize_title_for_match(s: Optional[str]) -> str:
    if not isinstance(s, str):
        return ""
    return re.sub(r"[^a-z0-9 ]+", "", s.lower()).strip()


def _title_match_score(query_title: str, candidate_title: str) -> float:
    """Crude Jaccard-on-tokens. Good enough to discriminate match vs no-match.

    Range [0, 1]. We avoid pulling in rapidfuzz/Levenshtein to stay stdlib.
    """
    qa = set(_normalize_title_for_match(query_title).split())
    ca = set(_normalize_title_for_match(candidate_title).split())
    if not qa or not ca:
        return 0.0
    inter = qa & ca
    union = qa | ca
    return len(inter) / len(union)


def _action_find_doi(p: dict) -> dict:
    title = p.get("title")
    if not isinstance(title, str) or not title.strip():
        return _err("title must be a non-empty string")
    if len(title) > MAX_QUERY_LEN:
        return _err(f"title exceeds {MAX_QUERY_LEN} chars")
    year = p.get("year")
    try:
        year_int = int(year) if year is not None else None
    except (TypeError, ValueError):
        year_int = None

    candidates: list[dict] = []
    errors: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        f_oa = ex.submit(_search_openalex, title, 5, {})
        f_cr = ex.submit(_search_crossref, title, 5, {})
        for fut, src in ((f_oa, "openalex"), (f_cr, "crossref")):
            try:
                r = fut.result()
            except Exception as e:  # noqa: BLE001
                errors.append({"source": src, "error": f"{type(e).__name__}: {e}"})
                continue
            if not r.get("ok"):
                errors.append({"source": src, "error": r.get("error")})
                continue
            for h in r.get("hits") or []:
                if not h.get("doi"):
                    continue
                score = _title_match_score(title, h.get("title") or "")
                if year_int is not None and h.get("year") is not None:
                    if abs(h["year"] - year_int) > 1:
                        score *= 0.5  # year mismatch is a strong penalty
                candidates.append({"doi": h["doi"], "source": src, "score": round(score, 4),
                                   "title": h.get("title"), "year": h.get("year")})

    if not candidates:
        return _ok(action="find_doi", doi=None, confidence=0.0,
                   candidates=[], errors=errors)
    candidates.sort(key=lambda c: c["score"], reverse=True)
    best = candidates[0]
    return _ok(
        action="find_doi",
        doi=best["doi"],
        confidence=best["score"],
        best=best,
        candidates=candidates[:5],
        errors=errors,
    )


# ---------------------------------------------------------------------------
# Action: resolve_oa (Unpaywall DOI -> Open-Access PDF/HTML)
# ---------------------------------------------------------------------------

def _normalize_oa_location(loc: dict) -> dict:
    """Flatten an Unpaywall ``oa_locations[]`` entry to the fields we care
    about in Pass-2 (full-text retrieval).
    """
    return {
        "url":             loc.get("url"),
        "url_for_pdf":     loc.get("url_for_pdf"),
        "url_for_landing": loc.get("url_for_landing_page"),
        "host_type":       loc.get("host_type"),       # publisher | repository
        "version":         loc.get("version"),          # publishedVersion | acceptedVersion | submittedVersion
        "license":         loc.get("license"),
        "is_best":         bool(loc.get("is_best")),
        "evidence":        loc.get("evidence"),
        "repository_institution": loc.get("repository_institution"),
    }


def _action_resolve_oa(p: dict) -> dict:
    """DOI -> Unpaywall OA-location lookup.

    Params::

        {
          "doi":   "10.x/y" | "https://doi.org/10.x/y" | "doi:10.x/y",
          "email": "<polite-pool contact>" (required if configure() was
                   not called with a contact email; Unpaywall requires it)
        }

    Returns success envelope with ``is_oa``, ``oa_status``,
    ``best_oa_location`` (flattened), and ``oa_locations`` (list of
    flattened entries) — these feed the deep_research skill's Pass-2
    full-text retrieval step.
    """
    raw_doi = p.get("doi")
    doi = _normalize_doi(raw_doi)
    if not doi:
        return _err("doi must look like 10.x/y", source="unpaywall")
    email = p.get("email") or _CONTACT_EMAIL
    if not isinstance(email, str) or not email.strip():
        return _err(
            "email must be a non-empty string (or configure a contact email "
            "via scholar.configure(contact_email=...))",
            source="unpaywall",
        )
    email = email.strip()

    url = (
        f"{UNPAYWALL_BASE}/{urllib.parse.quote(doi, safe='/:')}"
        f"?email={urllib.parse.quote(email)}"
    )
    body, truncated, err = _http_get(url, extra_headers={}, accept="application/json")
    if err is not None:
        # _http_get returns STRING errors like "HTTP 404: Not Found".
        status: Optional[int] = None
        if isinstance(err, str) and err.startswith("HTTP "):
            try:
                status = int(err.split(" ", 2)[1].rstrip(":"))
            except (ValueError, IndexError):
                status = None
        return _err(
            f"unpaywall HTTP error: {err}",
            source="unpaywall",
            doi=doi,
            status=status,
        )
    if truncated:
        return _err(
            "unpaywall response truncated (>5MB)",
            source="unpaywall",
            doi=doi,
        )
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        return _err(
            f"unpaywall parse error: {type(e).__name__}: {e}",
            source="unpaywall",
            doi=doi,
        )
    if not isinstance(data, dict):
        return _err(
            "unpaywall returned non-object payload",
            source="unpaywall",
            doi=doi,
        )

    best = data.get("best_oa_location")
    locations = data.get("oa_locations") or []
    return _ok(
        action="resolve_oa",
        source="unpaywall",
        doi=doi,
        is_oa=bool(data.get("is_oa")),
        oa_status=data.get("oa_status"),
        best_oa_location=(
            _normalize_oa_location(best) if isinstance(best, dict) else None
        ),
        oa_locations=[
            _normalize_oa_location(loc)
            for loc in locations
            if isinstance(loc, dict)
        ],
        title=data.get("title"),
        published_date=data.get("published_date"),
        journal_name=data.get("journal_name"),
        publisher=data.get("publisher"),
        genre=data.get("genre"),
    )


# ---------------------------------------------------------------------------
# Top-level dispatcher
# ---------------------------------------------------------------------------

_ACTIONS = {
    "search":       _action_search,
    "multi_search": _action_multi_search,
    "get":          _action_get,
    "find_doi":     _action_find_doi,
    "resolve_oa":   _action_resolve_oa,
}


def scholar(action: str, params: Optional[dict] = None) -> dict:
    """Composite ``scholar`` tool entry point.

    Args:
        action: one of ``_ACTIONS`` keys.
        params: action-specific dict. See per-action docstrings / handlers.

    Returns:
        ``{"ok": True, ...}`` on success, ``{"ok": False, "error": ...}`` on
        validation / HTTP / parse error.
    """
    fn = _ACTIONS.get(action)
    if fn is None:
        return _err(
            f"unknown action {action!r}",
            available=sorted(_ACTIONS.keys()),
        )
    try:
        return fn(params or {})
    except Exception as e:  # noqa: BLE001
        return _err(f"{type(e).__name__}: {e}", action=action)


__all__ = [
    "scholar",
    "configure",
    "set_embedding_deduper",
    "SOURCES",
]
