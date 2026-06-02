"""Smoke tests for lib.scholar.

stdlib-unittest only. No network. urllib.request.urlopen is monkeypatched
with per-source fake responses so the tests run identically on Windows,
macOS, and Linux CI.
"""
from __future__ import annotations

import io
import json
import sys
import unittest
import urllib.request
from pathlib import Path
from typing import Any
from unittest import mock

# Make `lib.scholar` importable when running the test file directly.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lib import scholar  # noqa: E402


# ────────────────────────────────────────────────────────────────────────────
# Fake-response helpers
# ────────────────────────────────────────────────────────────────────────────


class _FakeResponse(io.BytesIO):
    """Minimal urlopen() context-manager-compatible response."""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


def _fake_openalex_works() -> bytes:
    body = {
        "meta": {"count": 1},
        "results": [
            {
                "id": "https://openalex.org/W123",
                "doi": "https://doi.org/10.1234/example",
                "title": "Example study",
                "display_name": "Example study",
                "publication_year": 2024,
                "type": "article",
                "primary_location": {
                    "source": {"type": "journal", "display_name": "J. Examples"}
                },
                "authorships": [
                    {"author": {"display_name": "Alice A."}},
                    {"author": {"display_name": "Bob B."}},
                ],
                "cited_by_count": 42,
                "open_access": {"oa_url": "https://example.org/oa.pdf"},
                "abstract_inverted_index": {"hello": [0], "world": [1]},
            }
        ],
    }
    return json.dumps(body).encode("utf-8")


def _fake_crossref_works() -> bytes:
    body = {
        "message": {
            "total-results": 1,
            "items": [
                {
                    "DOI": "10.1234/example",
                    "title": ["Example study"],
                    "type": "journal-article",
                    "container-title": ["J. Examples"],
                    "author": [{"given": "Alice", "family": "A."}],
                    "issued": {"date-parts": [[2024, 1, 1]]},
                    "is-referenced-by-count": 42,
                    "URL": "https://doi.org/10.1234/example",
                }
            ],
        }
    }
    return json.dumps(body).encode("utf-8")


def _fake_unpaywall() -> bytes:
    body = {
        "is_oa": True,
        "oa_status": "gold",
        "title": "Example study",
        "best_oa_location": {
            "url": "https://example.org/oa.pdf",
            "url_for_pdf": "https://example.org/oa.pdf",
            "host_type": "publisher",
            "version": "publishedVersion",
            "license": "cc-by",
            "is_best": True,
        },
        "oa_locations": [
            {
                "url": "https://example.org/oa.pdf",
                "url_for_pdf": "https://example.org/oa.pdf",
                "host_type": "publisher",
                "version": "publishedVersion",
                "license": "cc-by",
                "is_best": True,
            }
        ],
    }
    return json.dumps(body).encode("utf-8")


def _route(req_or_url: Any, *args: Any, **kwargs: Any) -> _FakeResponse:
    """Pick a fake response based on the URL host/path.

    scholar.py builds a ``urllib.request.Request`` and passes that to
    ``urlopen``, so the first arg here can be a Request or a string.
    """
    if hasattr(req_or_url, "full_url"):
        url = req_or_url.full_url
    elif hasattr(req_or_url, "get_full_url"):
        url = req_or_url.get_full_url()
    else:
        url = str(req_or_url)
    if "api.openalex.org" in url:
        return _FakeResponse(_fake_openalex_works())
    if "api.crossref.org" in url:
        return _FakeResponse(_fake_crossref_works())
    if "api.unpaywall.org" in url:
        return _FakeResponse(_fake_unpaywall())
    # Default: empty JSON object
    return _FakeResponse(b"{}")


# ────────────────────────────────────────────────────────────────────────────
# Tests
# ────────────────────────────────────────────────────────────────────────────


class ConfigureTests(unittest.TestCase):
    def test_configure_mutates_user_agent_and_email(self):
        # snapshot original values
        orig_ua = scholar._USER_AGENT
        orig_email = scholar._CONTACT_EMAIL
        try:
            scholar.configure(contact_email="alice@example.org",
                              app_name="my-agent/1.2")
            self.assertEqual(scholar._USER_AGENT, "my-agent/1.2")
            self.assertEqual(scholar._CONTACT_EMAIL, "alice@example.org")

            # configure() with no args leaves values unchanged.
            scholar.configure()
            self.assertEqual(scholar._USER_AGENT, "my-agent/1.2")
            self.assertEqual(scholar._CONTACT_EMAIL, "alice@example.org")
        finally:
            scholar._USER_AGENT = orig_ua
            scholar._CONTACT_EMAIL = orig_email

    def test_configure_passes_email_into_polite_param(self):
        orig_email = scholar._CONTACT_EMAIL
        try:
            scholar.configure(contact_email="bob@example.org")
            params = scholar._polite_email_param({"q": "x"})
            self.assertEqual(params.get("mailto"), "bob@example.org")
            self.assertEqual(params.get("q"), "x")

            scholar.configure(contact_email="")
            # Empty string clears the contact email.
            params = scholar._polite_email_param({"q": "x"})
            self.assertNotIn("mailto", params)
        finally:
            scholar._CONTACT_EMAIL = orig_email


class NormalizationTests(unittest.TestCase):
    def test_normalize_doi_strips_url_prefix(self):
        self.assertEqual(
            scholar._normalize_doi("https://doi.org/10.1234/Foo-BAR"),
            "10.1234/foo-bar",
        )
        self.assertEqual(
            scholar._normalize_doi("doi:10.1234/abc"),
            "10.1234/abc",
        )
        self.assertIsNone(scholar._normalize_doi("not-a-doi"))
        self.assertIsNone(scholar._normalize_doi(None))

    def test_title_hash_collapses_punctuation(self):
        self.assertEqual(
            scholar._title_hash_key("Hello, World!"),
            "helloworld",
        )
        self.assertIsNone(scholar._title_hash_key(""))
        self.assertIsNone(scholar._title_hash_key(None))

    def test_reconstruct_openalex_abstract(self):
        # word -> list of positions
        inverted = {"hello": [1], "world": [0]}
        self.assertEqual(
            scholar._reconstruct_openalex_abstract(inverted),
            "world hello",
        )
        self.assertIsNone(scholar._reconstruct_openalex_abstract(None))


class SearchOpenAlexTests(unittest.TestCase):
    @mock.patch("urllib.request.urlopen", side_effect=_route)
    def test_search_openalex_normalizes_hit_shape(self, _patch):
        res = scholar.scholar("search", {
            "source": "openalex",
            "query": "example",
            "limit": 5,
        })
        self.assertTrue(res.get("ok"), msg=res)
        self.assertEqual(res["source"], "openalex")
        self.assertEqual(len(res["hits"]), 1)
        h = res["hits"][0]
        # Every required field on the normalized schema.
        for key in (
            "id", "doi", "title", "authors", "year", "venue", "abstract",
            "citation_count", "url", "open_access_url", "tldr",
            "source_tier_hint", "raw",
        ):
            self.assertIn(key, h, msg=f"missing key {key!r}")
        self.assertEqual(h["doi"], "10.1234/example")
        self.assertEqual(h["year"], 2024)
        self.assertEqual(h["source_tier_hint"], 1)  # journal-article
        self.assertEqual(h["authors"], ["Alice A.", "Bob B."])
        self.assertEqual(h["abstract"], "hello world")


class FindDoiTests(unittest.TestCase):
    @mock.patch("urllib.request.urlopen", side_effect=_route)
    def test_find_doi_returns_best_candidate(self, _patch):
        res = scholar.scholar("find_doi", {
            "title": "Example study",
            "year": 2024,
        })
        self.assertTrue(res.get("ok"), msg=res)
        self.assertEqual(res["doi"], "10.1234/example")
        self.assertGreater(res["confidence"], 0.5)


class ResolveOaTests(unittest.TestCase):
    @mock.patch("urllib.request.urlopen", side_effect=_route)
    def test_resolve_oa_requires_email(self, _patch):
        orig_email = scholar._CONTACT_EMAIL
        try:
            scholar._CONTACT_EMAIL = None
            res = scholar.scholar("resolve_oa", {"doi": "10.1234/example"})
            self.assertFalse(res.get("ok"))
            self.assertIn("email", res["error"])
        finally:
            scholar._CONTACT_EMAIL = orig_email

    @mock.patch("urllib.request.urlopen", side_effect=_route)
    def test_resolve_oa_returns_flattened_locations(self, _patch):
        res = scholar.scholar("resolve_oa", {
            "doi": "10.1234/example",
            "email": "qa@example.org",
        })
        self.assertTrue(res.get("ok"), msg=res)
        self.assertTrue(res["is_oa"])
        self.assertEqual(res["oa_status"], "gold")
        self.assertEqual(res["best_oa_location"]["url"], "https://example.org/oa.pdf")
        self.assertEqual(len(res["oa_locations"]), 1)


class DedupeTests(unittest.TestCase):
    def test_dedupe_hits_collapses_by_doi(self):
        hits = [
            {"id": "openalex:A", "doi": "10.1/x", "title": "X"},
            {"id": "crossref:A", "doi": "10.1/x", "title": "X"},
        ]
        out = scholar._dedupe_hits(hits)
        # Two DOI-identical hits collapse to one; the duplicate's source
        # gets recorded in also_found_in for the survivor.
        self.assertEqual(len(out), 1)
        self.assertIn("also_found_in", out[0])
        self.assertIn("crossref", out[0]["also_found_in"])

    def test_dedupe_hits_falls_back_to_title_hash(self):
        # No DOIs on either hit; identical normalized title collapses them.
        hits = [
            {"id": "arxiv:A", "doi": None, "title": "Hello, World!"},
            {"id": "openalex:B", "doi": None, "title": "hello world"},
        ]
        out = scholar._dedupe_hits(hits)
        self.assertEqual(len(out), 1)

    def test_embedding_deduper_pass_through_when_unregistered(self):
        hits = [{"id": "x", "title": "Y"}, {"id": "z", "title": "Y"}]
        out = scholar._dedupe_hits_with_embedding(hits, threshold=0.9)
        # No registered deduper -> pass-through (length preserved)
        self.assertEqual(len(out), 2)


class ActionDispatchTests(unittest.TestCase):
    def test_unknown_action_returns_error(self):
        res = scholar.scholar("not-a-real-action", {})
        self.assertFalse(res.get("ok"))
        self.assertIn("available", res)

    def test_search_with_bad_source(self):
        res = scholar.scholar("search", {"source": "nope", "query": "x"})
        self.assertFalse(res.get("ok"))


if __name__ == "__main__":
    unittest.main()
