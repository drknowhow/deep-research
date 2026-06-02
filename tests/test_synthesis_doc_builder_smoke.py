"""Smoke tests for lib.synthesis_doc_builder.

stdlib-unittest only. Uses tempfile.mkdtemp() + pathlib.Path so paths
work identically on Windows, macOS, and Linux CI. matplotlib/python-docx
are soft deps — tests that need them ``SkipTest`` cleanly when absent.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lib import synthesis_doc_builder as sdb  # noqa: E402


def _has_python_docx() -> bool:
    try:
        import docx  # noqa: F401
        return True
    except ImportError:
        return False


def _has_matplotlib() -> bool:
    try:
        import matplotlib  # noqa: F401
        import numpy  # noqa: F401
        return True
    except ImportError:
        return False


def _minimal_inputs(out_dir: Path) -> sdb.SynthesisInputs:
    return sdb.SynthesisInputs(
        project_id="00000000-0000-0000-0000-000000000000",
        project_slug="smoke-test",
        title="Smoke synthesis",
        subtitle="unit-test subtitle",
        question="Does the smoke test produce a .docx?",
        headline_paragraphs=["Yes. The smoke test produces a .docx."],
        calibrated_bottom_line="Pass.",
        cited=[
            sdb.CitedEvidence(
                study_label="Smith et al.",
                year=2024,
                design="Meta-analysis",
                outcome="All-cause mortality",
                estimate_str="RR 0.98 (0.89-1.07)",
                population="Adults",
                doi="10.1234/example",
                quote_span="No statistically significant reduction.",
            )
        ],
        forest_acm=[],  # skip the forest plot in the no-matplotlib case
        body_sections=[
            sdb.BodySection(
                heading="Findings",
                prose="Some prose.\n\nA second paragraph.",
                quote="Verbatim quote",
                quote_source="- Smith 2024",
            )
        ],
        references=["Smith et al. (2024). Example. J. Examples."],
        output_dir=str(out_dir),
    )


class DataModelTests(unittest.TestCase):
    """These don't require matplotlib/python-docx — pure dataclass smoke."""

    def test_cited_evidence_defaults(self):
        c = sdb.CitedEvidence(
            study_label="x", year=2024, design="d", outcome="o",
            estimate_str="e", population="p", doi="10.1/x", quote_span="q",
        )
        self.assertFalse(c.is_acm_no_benefit)

    def test_stance_tier_default_axes(self):
        m = sdb.StanceTierMatrix()
        self.assertEqual(len(m.stances), 4)
        self.assertEqual(len(m.tiers), 4)

    def test_uploader_type_present(self):
        # Just confirm the Uploader alias and Sentinel constant exist
        self.assertTrue(hasattr(sdb, "Uploader"))
        self.assertTrue(hasattr(sdb, "build_synthesis_doc"))


class BuildDocxSmokeTests(unittest.TestCase):
    def setUp(self):
        if not _has_python_docx():
            raise unittest.SkipTest("python-docx not installed (viz extra)")
        self.tmp = Path(tempfile.mkdtemp(prefix="dr_smoke_"))

    def test_build_produces_local_docx_no_uploader(self):
        inputs = _minimal_inputs(self.tmp)
        result = sdb.build_synthesis_doc(inputs)
        self.assertIn("local_docx_path", result)
        docx_path = Path(result["local_docx_path"])
        self.assertTrue(docx_path.exists())
        self.assertGreater(docx_path.stat().st_size, 1000)

        # No uploader -> doc_id/web_url None, uploaded False.
        self.assertIsNone(result["doc_id"])
        self.assertIsNone(result["web_url"])
        self.assertFalse(result["uploaded"])

        # Verify the docx is a valid zip containing the expected XML part
        # and that our heading text + a table tag both appear.
        with zipfile.ZipFile(docx_path) as zf:
            names = set(zf.namelist())
            self.assertIn("word/document.xml", names)
            doc_xml = zf.read("word/document.xml").decode("utf-8")
        self.assertIn("Smoke synthesis", doc_xml)
        self.assertIn("Findings", doc_xml)
        # python-docx emits a <w:tbl> for any add_table().
        self.assertIn("<w:tbl", doc_xml)

    def test_uploader_called_with_correct_args(self):
        inputs = _minimal_inputs(self.tmp)
        captured: dict = {}

        def fake_uploader(local_path: Path, name: str, mime_type: str) -> dict:
            captured["local_path"] = local_path
            captured["name"] = name
            captured["mime_type"] = mime_type
            return {"doc_id": "DOC123", "web_url": "https://example.org/doc/DOC123"}

        result = sdb.build_synthesis_doc(inputs, uploader=fake_uploader)
        self.assertEqual(captured.get("name"), "SYNTHESIS__smoke-test")
        self.assertTrue(
            captured["mime_type"].endswith("wordprocessingml.document"),
            captured["mime_type"],
        )
        # local_path passed to uploader is the same as result['local_docx_path'].
        self.assertEqual(
            str(captured["local_path"]),
            result["local_docx_path"],
        )
        self.assertTrue(result["uploaded"])
        self.assertEqual(result["doc_id"], "DOC123")
        self.assertEqual(result["web_url"], "https://example.org/doc/DOC123")
        self.assertIsNone(result["upload_error"])

    def test_uploader_exception_does_not_lose_local_artifact(self):
        inputs = _minimal_inputs(self.tmp)

        def boom(local_path: Path, name: str, mime_type: str) -> dict:
            raise RuntimeError("network down")

        result = sdb.build_synthesis_doc(inputs, uploader=boom)
        self.assertFalse(result["uploaded"])
        self.assertIn("network down", result["upload_error"])
        # Local artifact survives the upload failure.
        self.assertTrue(Path(result["local_docx_path"]).exists())


class ForestPlotSmokeTests(unittest.TestCase):
    def setUp(self):
        if not _has_matplotlib():
            raise unittest.SkipTest("matplotlib not installed (viz extra)")
        if not _has_python_docx():
            raise unittest.SkipTest("python-docx not installed (viz extra)")
        self.tmp = Path(tempfile.mkdtemp(prefix="dr_forest_"))

    def test_build_with_forest_plot_embeds_image(self):
        inputs = _minimal_inputs(self.tmp)
        inputs.forest_acm = [
            sdb.ForestRow(label="Smith 2024", metric="RR",
                          point=0.98, ci_low=0.89, ci_high=1.07),
        ]
        result = sdb.build_synthesis_doc(inputs)
        self.assertIn("forest", result["plots"])
        forest_png = Path(result["plots"]["forest"])
        self.assertTrue(forest_png.exists())
        self.assertGreater(forest_png.stat().st_size, 1000)

        # The image is embedded in the docx zip under word/media/.
        with zipfile.ZipFile(result["local_docx_path"]) as zf:
            media = [n for n in zf.namelist() if n.startswith("word/media/")]
        self.assertTrue(media, "expected embedded media in docx")


if __name__ == "__main__":
    unittest.main()
