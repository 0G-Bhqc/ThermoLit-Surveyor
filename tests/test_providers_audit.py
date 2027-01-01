"""Unit tests for offline --audit CLI, OpenAlex/Crossref providers, and SQLite stage resume."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import thermolit
from thermolit import cli, graph
from thermolit.cache import ResultCache
from thermolit.providers import (
    CrossrefProvider,
    OpenAlexProvider,
    SearchProvider,
    get_search_provider,
    reconstruct_abstract,
)


class TestPublicExports(unittest.TestCase):
    def test_expected_symbols_exported(self):
        for name in (
            "audit_records", "physics", "evaluate_hypotheses",
            "DomainProfile", "THERMOELECTRIC_PROFILE",
            "SearchProvider", "OpenAlexProvider", "CrossrefProvider",
            "build_survey_app", "run_agent",
        ):
            self.assertTrue(hasattr(thermolit, name), name)
        self.assertIsInstance(OpenAlexProvider(), SearchProvider)
        self.assertIsInstance(CrossrefProvider(), SearchProvider)


class TestOfflineAuditCLI(unittest.TestCase):
    SAMPLE = [{
        "material_system": "Bi2Te3",
        "doi": "10.1000/bi2te3",
        "seebeck_coefficient": "-180 uV/K",
        "electrical_conductivity": "1200 S/cm",
        "thermal_conductivity": "1.3 W/mK",
        "zT_value": "1.0 @ 350 K",
        "temperature_k": 350,
    }]

    def _run_cli(self, path: Path) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["thermolit", "--audit", str(path)]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main()
        return code, out.getvalue(), err.getvalue()

    def test_audit_accepts_list_and_wrapped_dict(self):
        with tempfile.TemporaryDirectory() as d:
            p_list = Path(d) / "list.json"
            p_dict = Path(d) / "dict.json"
            p_list.write_text(json.dumps(self.SAMPLE), encoding="utf-8")
            p_dict.write_text(json.dumps({"all_records": self.SAMPLE}), encoding="utf-8")
            for path in (p_list, p_dict):
                code, stdout, stderr = self._run_cli(path)
                self.assertEqual(code, 0, stderr)
                self.assertIn("records=1", stdout)
                self.assertIn("10.1000/bi2te3", stdout)
                self.assertIn("1.05", stdout)

    def test_audit_rejects_invalid_shape(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.json"
            p.write_text(json.dumps({"not_records": []}), encoding="utf-8")
            code, _, stderr = self._run_cli(p)
            self.assertEqual(code, 2)
            self.assertIn("all_records", stderr)


class TestProviders(unittest.TestCase):
    def test_reconstruct_abstract(self):
        inv = {"Bi2Te3": [0], "shows": [1], "zT": [2, 4], "high": [3]}
        self.assertEqual(reconstruct_abstract(inv), "Bi2Te3 shows zT high zT")
        self.assertEqual(reconstruct_abstract({}), "")
        self.assertEqual(reconstruct_abstract(None), "")

    def test_openalex_parsing_density_ranking_and_cache(self):
        payload = {
            "results": [
                {
                    "title": "Review of <i>thermoelectrics</i>",
                    "abstract_inverted_index": {"Overview": [0], "of": [1], "materials": [2]},
                    "doi": "https://doi.org/10.1000/REV",
                    "relevance_score": 9.9,
                    "publication_year": 2024,
                    "primary_location": {"source": {"display_name": "Review J"}},
                },
                {
                    "title": "Measured PbTe transport",
                    "abstract_inverted_index": {
                        "PbTe": [0], "zT": [1], "=": [2, 5, 9, 13], "1.2": [3],
                        "S": [4], "-180": [6], "uV/K": [7],
                        "sigma": [8], "1200": [10], "S/cm": [11],
                        "kappa": [12], "1.3": [14], "W/mK": [15],
                    },
                    "doi": "https://doi.org/10.1000/DATA",
                    "relevance_score": 5.0,
                    "publication_year": 2025,
                    "primary_location": {"source": {"display_name": "Phys Rev"}},
                },
            ]
        }
        provider = OpenAlexProvider(cache_namespace="test-oa")
        with ResultCache(":memory:") as cache, \
                patch("thermolit.cache.get_global_cache", return_value=cache), \
                patch("thermolit.providers._http_get_json", return_value=payload) as mock_get:
            first = provider.search_sync("PbTe", top_k=1)
            second = provider.search_sync("PbTe", top_k=1)
        self.assertEqual(mock_get.call_count, 1)
        self.assertEqual(first, second)
        self.assertEqual(first[0]["doi"], "10.1000/data")
        self.assertEqual(first[0]["venue"], "Phys Rev")
        self.assertEqual(first[0]["year"], 2025)
        self.assertIn("uV/K", first[0]["text"])

    def test_crossref_strips_jats_and_ranks_by_density(self):
        payload = {
            "message": {
                "items": [
                    {
                        "title": ["Overview <jats:italic>paper</jats:italic>"],
                        "abstract": "<jats:p>General perspective without numbers.</jats:p>",
                        "DOI": "10.1000/CR-REV",
                        "container-title": ["Perspective"],
                        "score": 99.0,
                        "issued": {"date-parts": [[2023]]},
                    },
                    {
                        "title": ["SnSe &lt;sub&gt;transport&lt;/sub&gt;"],
                        "abstract": "<jats:p>zT = 1.5, S = 200 uV/K, kappa = 0.8 W/mK.</jats:p>",
                        "DOI": "10.1000/CR-DATA",
                        "container-title": ["Nature Mater"],
                        "score": 40.0,
                        "published-print": {"date-parts": [[2025, 1]]},
                    },
                ]
            }
        }
        provider = CrossrefProvider()
        with patch("thermolit.cache.get_global_cache", return_value=None), \
                patch("thermolit.providers._http_get_json", return_value=payload):
            results = provider.search_sync("SnSe", top_k=1)
        self.assertEqual(results[0]["doi"], "10.1000/cr-data")
        self.assertEqual(results[0]["year"], 2025)
        self.assertNotIn("<", results[0]["text"])
        self.assertNotIn("&lt;", results[0]["title"])

    def test_get_search_provider_selection(self):
        with patch.dict("os.environ", {"THERMOLIT_PROVIDER": ""}, clear=False):
            self.assertIsInstance(get_search_provider(), OpenAlexProvider)
        self.assertIsInstance(get_search_provider("crossref"), CrossrefProvider)
        with patch.dict("os.environ", {"THERMOLIT_PROVIDER": "crossref"}, clear=False):
            self.assertIsInstance(get_search_provider(), CrossrefProvider)
        with self.assertRaises(ValueError):
            get_search_provider("unknown-backend")


class TestPipelineSQLiteResume(unittest.TestCase):
    def test_resumes_from_failed_stage_without_replaying_completed_stages(self):
        calls: list[str] = []
        fail_once = {"flag": True}

        def stage_a(state):
            calls.append("a")
            return {"step_a": state["initial_query"] + "-A"}

        def stage_b(state):
            calls.append("b")
            if fail_once["flag"]:
                fail_once["flag"] = False
                raise RuntimeError("transient stage b failure")
            return {"step_b": state["step_a"] + "-B"}

        with tempfile.TemporaryDirectory() as d:
            db = str(Path(d) / "resume.db")
            pipeline = graph.SurveyPipeline([("a", stage_a), ("b", stage_b)], checkpoint_path=db)
            cfg = {"configurable": {"thread_id": "t1"}}
            with self.assertRaises(RuntimeError):
                pipeline.invoke({"initial_query": "PbTe"}, config=cfg)
            self.assertEqual(calls, ["a", "b"])
            result = pipeline.invoke({"initial_query": "PbTe"}, config=cfg)
            self.assertEqual(calls, ["a", "b", "b"])
            self.assertEqual(result["step_a"], "PbTe-A")
            self.assertEqual(result["step_b"], "PbTe-A-B")


if __name__ == "__main__":
    unittest.main()
