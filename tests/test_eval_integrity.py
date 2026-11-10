"""金标评测：一次抽取、零值、草稿隔离、失败不伪装成零编造。"""
import json
import tempfile
import unittest
from pathlib import Path

from eval.evaluate import evaluate, load_gold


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

    def test_zero_truth_does_not_divide_by_zero(self):
        result = evaluate([_entry()], extract=lambda excerpt: {"sigma_si_S_per_m": 0.0})
        self.assertEqual(result["field_recall"], 1.0)
        self.assertEqual(result["median_zero_abs_error"], 0.0)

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
