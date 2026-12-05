"""金标评测：一次抽取、零值、草稿隔离、失败不伪装成零编造。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from eval.evaluate import check_disjoint_papers, evaluate, load_gold, main


def _entry(**extra):
    doc = {
        "id": "g1",
        "profile": "thermoelectric",
        "excerpt": "The sample shows sigma = 0 S/cm.",
        "source": {"title": "A Paper", "doi": "10.1000/a", "needs_human_review": False},
        "expected": {"values": {
            "electrical_conductivity": {"text": "0 S/cm", "si": 0.0},
        }},
    }
    doc.update(extra)
    return doc


class EvalIntegrityTest(unittest.TestCase):
    def test_historical_conflicted_excerpt_is_blocked_in_formal_mode(self):
        path = Path(__file__).parents[1] / "eval/golden/thermoelectric_pbte_verified.jsonl"
        with self.assertRaisesRegex(SystemExit, "待人工审核"):
            load_gold(path, mode="formal")
        pending = next(x for x in load_gold(path, mode="demo")
                       if x["id"] == "draft-002-10.2320/jinstmet1952")
        self.assertTrue(pending["source"]["needs_human_review"])
        self.assertIn("373~\\\\mathrm{nm}", pending["excerpt"])

    def test_composite_sample_conflict_stays_pending(self):
        path = Path(__file__).parents[1] / "eval/golden/thermoelectric_pbte_verified.jsonl"
        record = next(x for x in load_gold(path, mode="demo")
                      if x["id"] == "draft-006-10.1016/j.jeurcerams")
        self.assertTrue(record["source"]["needs_human_review"])
        self.assertIn("单相 PbTe", record["verification"]["recheck_2026_11_11"])
        with tempfile.TemporaryDirectory() as tmp:
            isolated = Path(tmp) / "record.jsonl"
            isolated.write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "待人工审核"):
                load_gold(isolated, mode="formal")
    def test_split_rejects_doi_aliases_duplicate_ids_and_missing_doi(self):
        dev = [_entry()]
        same_paper = _entry(id="other", source={"doi": " HTTPS://doi.org/10.1000/A "})
        with self.assertRaisesRegex(ValueError, "DOI="):
            check_disjoint_papers(dev, [same_paper])
        other = _entry(id="g2", source={"doi": "doi:10.1000/b"})
        self.assertEqual(check_disjoint_papers(dev, [other])["confirmation_papers"], 1)
        with self.assertRaisesRegex(ValueError, "编号重复"):
            check_disjoint_papers(dev + dev, [other])
        with self.assertRaisesRegex(ValueError, "缺少 DOI"):
            check_disjoint_papers(dev, [_entry(id="g2", source={})])
        with self.assertRaisesRegex(ValueError, "为空"):
            check_disjoint_papers(dev, [])

    def test_cli_blocks_overlapping_papers_before_extraction(self):
        with tempfile.TemporaryDirectory() as tmp:
            dev, confirm = Path(tmp) / "dev.jsonl", Path(tmp) / "confirm.jsonl"
            dev.write_text(json.dumps(_entry()), encoding="utf-8")
            other = _entry(id="g2")
            other["source"]["doi"] = "https://doi.org/10.1000/A"
            confirm.write_text(json.dumps(other), encoding="utf-8")
            with patch("sys.argv", ["evaluate.py", "--gold", str(confirm),
                                     "--development-gold", str(dev)]), \
                 patch("eval.evaluate.evaluate") as extract:
                with self.assertRaisesRegex(SystemExit, "重叠"):
                    main()
                extract.assert_not_called()
    def test_formal_requires_original_unit_and_finite_nonnegative_tolerance(self):
        entry = _entry()
        sigma = entry["expected"]["values"]["electrical_conductivity"]
        sigma.update(text="0", abs_tol=-1.0)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gold.jsonl"
            path.write_text(json.dumps(entry), encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "原文数值或单位.*abs_tol"):
                load_gold(path)
            sigma.update(text="0 S cm⁻¹", abs_tol=1e-9)
            path.write_text(json.dumps(entry), encoding="utf-8")
            self.assertEqual(len(load_gold(path)), 1)

    def test_one_extraction_feeds_recall_and_fabrication(self):
        calls = {"n": 0}

        def extract(excerpt):
            calls["n"] += 1
            return {"sigma_si_S_per_m": 0.0, "zT_reported": 1.2}

        result = evaluate([_entry()], extract=extract)
        self.assertEqual(calls["n"], 1)
        self.assertEqual(result["records"][0]["fields"]["electrical_conductivity"], "recalled")
        self.assertEqual(result["records"][0]["fields"]["zT_value"], "fabricated")
        self.assertEqual(result["zero_value_fields"], 1)
        self.assertIsNone(result["median_rel_error"])
        self.assertGreater(result["fabrication_rate"], 0)

    def test_unassessed_field_is_not_mistaken_for_fabrication(self):
        entry = _entry()
        entry["expected"]["unassessed_fields"] = ["zT_value"]
        result = evaluate([entry], extract=lambda excerpt: {
            "sigma_si_S_per_m": 0.0, "zT_reported": 1.2,
            "S_si_V_per_K": 0.001,
        })
        self.assertNotIn("zT_value", result["records"][0]["fields"])
        self.assertEqual(result["records"][0]["fields"]["seebeck_coefficient"], "fabricated")
        self.assertEqual(result["denominators"]["fabrication_slots"], 2)
        self.assertEqual(result["fabrication_rate"], 0.5)

    def test_invalid_unassessed_fields_fail_before_extraction(self):
        for values in (["bad"], ["zT_value", "zT_value"],
                       ["electrical_conductivity"], "zT_value"):
            entry = _entry()
            entry["expected"]["unassessed_fields"] = values
            with self.subTest(values=values), patch("eval.evaluate.run_extraction") as extract:
                with self.assertRaises(ValueError):
                    evaluate([entry])
                extract.assert_not_called()

    def test_condition_bound_gold_is_not_silently_scored(self):
        entry = _entry(target_conditions={"temperature_K": 573, "direction": "in-plane"})
        with patch("eval.evaluate.run_extraction") as extract:
            with self.assertRaisesRegex(ValueError, "不支持.*条件绑定"):
                evaluate([entry])
            extract.assert_not_called()

    def test_zero_truth_does_not_divide_by_zero(self):
        result = evaluate([_entry()], extract=lambda excerpt: {"sigma_si_S_per_m": 0.0})
        self.assertEqual(result["field_recall"], 1.0)
        self.assertEqual(result["median_zero_abs_error"], 0.0)

    def test_recall_requires_value_in_verified_evidence_when_enabled(self):
        quote = "The sample shows sigma = 0 S/cm."
        base = {"sigma_si_S_per_m": 0.0, "evidence_required": True,
                "evidence_check": {"verified": ["electrical_conductivity"]},
                "evidence_sentences": {"electrical_conductivity": quote},
                "extracted_text": {"electrical_conductivity": "0 S/cm"}}
        good = evaluate([_entry()], extract=lambda _: base)
        self.assertEqual(good["field_recall"], 1.0)
        record = good["records"][0]
        self.assertEqual(record["source_doi"], "10.1000/a")
        self.assertEqual(len(record["excerpt_sha256"]), 64)
        self.assertEqual(record["evidence"]["electrical_conductivity"], {
            "quote": quote, "extracted_text": "0 S/cm", "si": 0.0, "verified": True,
        })
        for changes in (
            {"evidence_check": {"verified": []}},
            {"evidence_sentences": {"electrical_conductivity": "Invented 0 S/cm."}},
            {"extracted_text": {"electrical_conductivity": "1 S/cm"}},
            {"evidence_sentences": {}},
        ):
            result = evaluate([_entry()], extract=lambda _: {**base, **changes})
            self.assertEqual(result["field_recall"], 0.0)
            self.assertEqual(result["records"][0]["fields"]["electrical_conductivity"],
                             "unverified_evidence")
            self.assertFalse(result["records"][0]["evidence"]["electrical_conductivity"]
                             ["verified"])
        wrong_sign = {**base, "extracted_text": {"electrical_conductivity": "180 uV/K"},
                      "evidence_sentences": {"electrical_conductivity": "S = -180 uV/K"}}
        excerpt = _entry(excerpt="S = -180 uV/K")
        result = evaluate([excerpt], extract=lambda _: wrong_sign)
        self.assertEqual(result["records"][0]["fields"]["electrical_conductivity"],
                         "unverified_evidence")

    def test_failed_extraction_is_not_a_clean_zero(self):
        def extract(excerpt):
            raise RuntimeError("down")

        result = evaluate([_entry()], extract=extract)
        self.assertEqual(result["extract_failures"], 1)
        self.assertEqual(result["failure_rate"], 1.0)
        self.assertEqual(result["field_recall"], 0.0)
        self.assertIsNone(result["fabrication_rate"])
        self.assertEqual(result["records"][0]["status"], "extract_failed")

    def test_formal_mode_rejects_draft_and_demo_accepts_it(self):
        draft = _entry()
        draft["source"]["needs_human_review"] = True
        pending = _entry(id="g2")
        del pending["source"]["needs_human_review"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gold.jsonl"
            path.write_text(json.dumps(draft) + "\n" + json.dumps(pending) + "\n",
                            encoding="utf-8")
            with self.assertRaises(SystemExit) as caught:
                load_gold(path, mode="formal")
            self.assertIn("不能进入正式评测", str(caught.exception))
            loaded = load_gold(path, mode="demo")
            self.assertEqual(len(loaded), 2)

    def test_formal_mode_rejects_nonfinite_and_synthetic(self):
        nan_entry = _entry()
        nan_entry["expected"]["values"]["electrical_conductivity"]["si"] = float("nan")
        inf_entry = _entry(id="g-inf")
        inf_entry["expected"]["values"]["electrical_conductivity"]["si"] = float("inf")
        synthetic = _entry(id="g-syn")
        synthetic["source"]["synthetic"] = True
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gold.jsonl"
            path.write_text("\n".join(json.dumps(item) for item in (nan_entry, inf_entry, synthetic)),
                            encoding="utf-8")
            with self.assertRaises(SystemExit) as caught:
                load_gold(path, mode="formal")
            self.assertIn("不是有限数值", str(caught.exception))
            path.write_text(json.dumps(synthetic) + "\n", encoding="utf-8")
            with self.assertRaises(SystemExit) as caught:
                load_gold(path, mode="formal")
            self.assertIn("合成条目", str(caught.exception))
            self.assertEqual(len(load_gold(path, mode="demo")), 1)

    def test_nonfinite_extraction_is_reported_and_json_safe(self):
        result = evaluate([_entry()], extract=lambda excerpt: {"sigma_si_S_per_m": float("nan")})
        self.assertEqual(result["records"][0]["fields"]["electrical_conductivity"], "nonfinite")
        self.assertEqual(result["nonfinite_fields"], 1)
        self.assertIsNone(result["median_rel_error"])
        json.dumps(result, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
