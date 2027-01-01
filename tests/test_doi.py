"""DOI 注册库校验测试(mock urllib,离线可跑)。"""
import io
import json
import unittest
import urllib.error
from unittest.mock import patch

from thermolit import doi as doi_mod


class _FakeResponse:
    def __init__(self, status=200, payload=None):
        self.status = status
        self._body = json.dumps(payload).encode("utf-8") if payload is not None else b""

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _http_error(code):
    return urllib.error.HTTPError(
        url="https://example.test", code=code, msg=f"HTTP {code}", hdrs=None, fp=io.BytesIO(b""))


class TestExtractDois(unittest.TestCase):
    def test_filters_placeholders_and_invalid(self):
        records = [{"doi": "10.1000/a"}, {"doi": "N/A"}, {"doi": ""},
                   {"doi": "https://doi.org/10.2000/B"}, {"doi": "not-a-doi"}]
        self.assertEqual(doi_mod.extract_dois(records),
                         ["10.1000/a", "10.2000/b"])

    def test_collects_hypothesis_evidence(self):
        hyps = [{"evidence_dois": ["10.1000/a", "bogus"]}]
        self.assertEqual(doi_mod.extract_dois([], hyps), ["10.1000/a"])

    def test_dedup_preserves_order(self):
        records = [{"doi": "10.1000/a"}, {"doi": "10.1000/A"},
                   {"doi": "10.1000/b"}]
        self.assertEqual(doi_mod.extract_dois(records),
                         ["10.1000/a", "10.1000/b"])


class TestCheckDois(unittest.TestCase):
    @patch("thermolit.doi.urllib.request.urlopen")
    def test_ok_when_handle_exists(self, mock_open):
        mock_open.return_value = _FakeResponse(200, {"responseCode": 1})
        out = doi_mod.check_dois(["10.1000/real"])
        self.assertEqual(out["10.1000/real"]["status"], "ok")
        self.assertEqual(out["10.1000/real"]["http"], 200)

    @patch("thermolit.doi.urllib.request.urlopen", side_effect=_http_error(404))
    def test_missing_on_404(self, mock_open):
        out = doi_mod.check_dois(["10.1000/fake"])
        self.assertEqual(out["10.1000/fake"]["status"], "missing")
        self.assertEqual(out["10.1000/fake"]["http"], 404)

    @patch("thermolit.doi.urllib.request.urlopen", side_effect=_http_error(429))
    def test_rate_limit_429_stops_batch_as_unknown(self, mock_open):
        out = doi_mod.check_dois(["10.1000/a", "10.1000/b"])
        self.assertEqual(list(out.keys()), ["10.1000/a"])
        self.assertEqual(out["10.1000/a"], {"status": "unknown", "http": 429})

    @patch("thermolit.doi.urllib.request.urlopen")
    def test_missing_on_response_code_100(self, mock_open):
        mock_open.return_value = _FakeResponse(200, {"responseCode": 100})
        self.assertEqual(
            doi_mod.check_dois(["10.1000/fake"])["10.1000/fake"]["status"],
            "missing")

    @patch("thermolit.doi.urllib.request.urlopen", side_effect=urllib.error.URLError("timeout"))
    def test_network_error_unknown(self, mock_open):
        out = doi_mod.check_dois(["10.1000/x"])
        self.assertEqual(out["10.1000/x"], {"status": "unknown", "http": 0})

    @patch("thermolit.doi.urllib.request.urlopen")
    def test_max_check_truncates(self, mock_open):
        mock_open.return_value = _FakeResponse(200, {"responseCode": 1})
        out = doi_mod.check_dois(["10.1000/a", "10.1000/b", "10.1000/c"],
                                 max_check=2)
        self.assertEqual(len(out), 2)

    def test_summarize_groups(self):
        summary = doi_mod.summarize({"10.1/a": {"status": "ok"},
                                     "10.1/b": {"status": "missing"}})
        self.assertEqual(summary["ok"], ["10.1/a"])
        self.assertEqual(summary["missing"], ["10.1/b"])
        self.assertEqual(summary["unknown"], [])


class TestCrossrefResolution(unittest.TestCase):
    """Crossref 标题→DOI 解析(真实命中无 DOI 字段的锚点修复)。"""

    def _resp(self, status=200, doi="10.1000/real",
              title="Key Properties of Inorganic Thermoelectric Materials"):
        return _FakeResponse(status, {"message": {"items": [{"DOI": doi, "title": [title]}]}})

    @patch("thermolit.providers.urllib.request.urlopen")
    def test_similar_title_resolved(self, mock_open):
        from thermolit.adapter import resolve_doi_by_title
        mock_open.return_value = self._resp()
        out = resolve_doi_by_title("key properties of inorganic thermoelectric materials tables")
        self.assertEqual(out, "10.1000/real")

    @patch("thermolit.providers.urllib.request.urlopen")
    def test_dissimilar_title_rejected(self, mock_open):
        from thermolit.adapter import resolve_doi_by_title
        mock_open.return_value = self._resp(title="Completely Unrelated Paper About Biology")
        self.assertIsNone(resolve_doi_by_title("PbTe thermoelectric transport"))

    @patch("thermolit.providers.urllib.request.urlopen", side_effect=_http_error(500))
    def test_http_error_returns_none(self, mock_open):
        from thermolit.adapter import resolve_doi_by_title
        self.assertIsNone(resolve_doi_by_title("some title"))

    @patch("thermolit.providers.urllib.request.urlopen",
           side_effect=urllib.error.URLError("connection refused"))
    def test_network_error_returns_none(self, mock_open):
        from thermolit.adapter import resolve_doi_by_title
        self.assertIsNone(resolve_doi_by_title("some title"))

    def test_empty_title_short_circuit(self):
        from thermolit.adapter import resolve_doi_by_title
        self.assertIsNone(resolve_doi_by_title(""))

    def test_sanitize_title_strips_mathml(self):
        from thermolit.adapter import sanitize_title
        dirty = ("valence-band structure of highly efficient<mml:math xmlns:mml="
                 '"http://www.w3.org/1998/Math/MathML"><mml:mrow>p-type</mml:mrow'
                 "></mml:math> thermoelectric pbte")
        clean = sanitize_title(dirty)
        self.assertNotIn("<", clean)
        self.assertIn("p-type thermoelectric pbte", clean)

    def test_sanitize_title_unescapes_entities(self):
        from thermolit.adapter import sanitize_title
        self.assertEqual(sanitize_title("p-type (bi&lt;sub&gt;2&lt;/sub&gt;te&lt;sub&gt;3"),
                         "p-type (bi 2 te 3")


if __name__ == "__main__":
    unittest.main()
