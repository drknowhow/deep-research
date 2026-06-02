"""deep-research reference implementation library.

Two modules:

- ``lib.scholar``                — stdlib-urllib adapter over OpenAlex, Semantic
                                   Scholar, PubMed, arXiv, Europe PMC, Crossref,
                                   and Unpaywall.
- ``lib.synthesis_doc_builder``  — python-docx + matplotlib helper that renders
                                   the synthesis doc (forest plot, PRISMA flow,
                                   stance heat-table) with a pluggable upload
                                   callback.

Both are agent-runtime-agnostic. Wire them into your own orchestration layer.
"""
__version__ = "0.2.0"
