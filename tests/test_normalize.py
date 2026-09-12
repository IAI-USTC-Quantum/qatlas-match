"""Normalization fidelity tests.

The expected outputs are cross-checked against the canonical Go
implementations in QuantumAtlas (internal/paperassets/doi.go, path.go,
parse.go; internal/registry/identity.go) — when Go behavior changes,
these cases must change with it.
"""

from __future__ import annotations

import pytest

from qatlas_match.normalize import (
    detect,
    force_kind,
    normalize_arxiv,
    normalize_doi,
    normalize_openalex,
    normalize_qatlas_id,
    title_tokens,
)


class TestDOI:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("10.1103/PhysRevLett.123.070501", "10.1103/physrevlett.123.070501"),
            ("  https://doi.org/10.1103/X.Y  ", "10.1103/x.y"),
            ("http://doi.org/10.1/x", "10.1/x"),
            ("https://dx.doi.org/10.1/x", "10.1/x"),
            ("doi.org/10.1/x", "10.1/x"),
            ("dx.doi.org/10.1/x", "10.1/x"),
            ("doi:10.1/x", "10.1/x"),
            ("DOI:10.1/X", "10.1/x"),
            ("10.1/x", "10.1/x"),
            # only the FIRST matching prefix strips; no percent-decode
            ("https://doi.org/10.1/x%20y", "10.1/x%20y"),
            ("not a doi", "not a doi"),
        ],
    )
    def test_normalize(self, raw, expected):
        assert normalize_doi(raw) == expected

    def test_shape(self):
        assert detect("10.1103/physrevlett.123.070501").kind == "doi"
        assert detect("https://doi.org/10.1103/PhysRevLett.123.070501").kind == "url"
        assert detect("https://doi.org/10.1103/PhysRevLett.123.070501").derived_kind == "doi"
        # malformed suffix-less doi is NOT a doi
        assert detect("10.1103").kind != "doi"


class TestArxiv:
    @pytest.mark.parametrize(
        "raw,bare,version",
        [
            ("2401.12345", "2401.12345", ""),
            ("2401.12345v2", "2401.12345", "v2"),
            ("arXiv:2401.12345", "2401.12345", ""),
            ("ARXIV: 2401.12345V3", "2401.12345", "v3"),
            ("quant-ph/9508027", "quant-ph/9508027", ""),
            ("quant-ph/9508027v1", "quant-ph/9508027", "v1"),
            ("Quant-Ph/9508027", "quant-ph/9508027", ""),
            ("9508027", "9508027", ""),
            ("physics.atom-ph/0001001", "physics.atom-ph/0001001", ""),
        ],
    )
    def test_normalize(self, raw, bare, version):
        arx = normalize_arxiv(raw)
        assert (arx.bare, arx.version) == (bare, version)

    def test_detection(self):
        assert detect("arXiv:2401.12345v2").kind == "arxiv"
        assert detect("2401.12345").kind == "arxiv"
        # 7-digit bare ids are old-style arxiv, not a year
        assert detect("9508027").kind == "arxiv"
        # new-style sequence may be 4-6 digits
        assert detect("2501.100001").kind == "arxiv"
        # malformed
        assert detect("240112345").kind != "arxiv"
        assert detect("quant-ph/9508").kind != "arxiv"


class TestOpenAlex:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("W2741809807", "W2741809807"),
            ("  w2741809807 ", "w2741809807"),
            ("https://openalex.org/W2741809807", "W2741809807"),
            ("openalex:W2741809807", "W2741809807"),
        ],
    )
    def test_normalize(self, raw, expected):
        assert normalize_openalex(raw) == expected

    def test_detection(self):
        assert detect("W2741809807").kind == "openalex"
        assert detect("openalex:W2741809807").kind == "openalex"


class TestQatlasID:
    def test_normalize(self):
        qid = "qa_01h2x8gzw9yb3q2v7d5r6c8te0"
        assert normalize_qatlas_id(" " + qid.upper() + " ") == qid

    def test_detection(self):
        assert detect("qa_01h2x8gzw9yb3q2v7d5r6c8te0").kind == "qatlas_id"
        assert detect("QA_01h2x8gzw9yb3q2v7d5r6c8te0").kind == "qatlas_id"
        assert detect("qa_123").kind != "qatlas_id"  # too short


class TestURL:
    @pytest.mark.parametrize(
        "raw,derived,value,version",
        [
            ("https://arxiv.org/abs/2401.12345", "arxiv", "2401.12345", ""),
            ("http://arxiv.org/pdf/2401.12345v2", "arxiv", "2401.12345", "v2"),
            ("https://arxiv.org/pdf/2401.12345.pdf", "arxiv", "2401.12345", ""),
            ("https://export.arxiv.org/abs/quant-ph/9508027", "arxiv", "quant-ph/9508027", ""),
            ("www.arxiv.org/abs/2401.12345", "arxiv", "2401.12345", ""),
            ("https://doi.org/10.1103/PhysRevLett.123.070501", "doi", "10.1103/physrevlett.123.070501", ""),
            ("https://openalex.org/W2741809807", "openalex", "W2741809807", ""),
        ],
    )
    def test_known_hosts(self, raw, derived, value, version):
        det = detect(raw)
        assert det.kind == "url"
        assert det.derived_kind == derived
        assert det.value == value
        assert det.arxiv_version == version

    def test_unknown_hosts_are_unknown(self):
        assert detect("https://www.nature.com/articles/s41586-021-03802-1").kind == "unknown"
        assert detect("https://example.com/10.1/x").kind == "unknown"
        # arxiv.org but a non-paper path
        assert detect("https://arxiv.org/list/quant-ph/recent").kind == "unknown"


class TestDetectionPrecedence:
    def test_namespaced_refs(self):
        det = detect("arxiv:2401.12345")
        assert det.kind == "arxiv" and det.value == "2401.12345"
        det = detect("doi:10.1/x")
        assert det.kind == "doi" and det.value == "10.1/x"
        det = detect("openalex:W123")
        assert det.kind == "openalex"

    def test_titles_need_whitespace(self):
        assert detect("Quantum Error Correction for Beginners").kind == "title"
        # single tokens are never silently titles
        assert detect("supersymmetry").kind == "unknown"

    def test_forced_kinds(self):
        assert force_kind("title", "supersymmetry").kind == "title"
        assert force_kind("doi", "https://doi.org/10.1/X").value == "10.1/x"
        assert force_kind("url", "https://arxiv.org/abs/2401.12345").derived_kind == "arxiv"
        assert force_kind("qatlas_id", "QA_01H2X8GZW9YB3Q2V7D5R6C8TE0").value.startswith("qa_")


class TestTitleTokens:
    def test_unicode_alnum_runs(self):
        assert title_tokens("A  Quantum--Leap: The Title!") == [
            "a", "quantum", "leap", "the", "title",
        ]
        assert title_tokens("") == []
        assert title_tokens("café öl") == ["café", "öl"]
