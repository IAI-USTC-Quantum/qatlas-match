"""qatlas-match: high-precision paper identity matching for QuantumAtlas.

Given qatlas-ids, DOIs, arXiv ids, OpenAlex ids, paper URLs or titles,
decide whether a work is already inside the qatlas registry and return
the unified ``qa_…`` paper id. Registry-only lookups with strict
normalization — see README.md.
"""

from qatlas_match.normalize import (  # noqa: F401 — re-exported API
    ArxivID,
    Detection,
    detect,
    normalize_arxiv,
    normalize_doi,
    normalize_openalex,
    normalize_qatlas_id,
    title_tokens,
)

__version__ = "0.1.1rc1"

__all__ = [
    "__version__",
    "ArxivID",
    "Detection",
    "detect",
    "normalize_arxiv",
    "normalize_doi",
    "normalize_openalex",
    "normalize_qatlas_id",
    "title_tokens",
]
