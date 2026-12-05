import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from eval.condition_evaluate import evaluate_conditions, validate_entry


def _entry():
    return {
        "id": "synthetic-only", "target_conditions": {
            "sample": "A", "temperature_K": 300, "direction": "in-plane",
        },
        "excerpt": ("Sample A at 300 K in-plane has S = -180 uV/K. "
                    "Sample B at 300 K in-plane has S = -180 uV/K. "
                    "Sample A at 500 K out-of-plane has S = 180 uV/K."),
        "expected": {"values": {"seebeck_coefficient": {
            "text": "-180 uV/K", "si": -0.00018,
            "evidence": "Sample A at 300 K in-plane has S = -180 uV/K.",
        }}},
    }


def _candidate(entry):
    return {"seebeck_coefficient": {
        "text": "-180 uV/K", "conditions": dict(entry["target_conditions"]),
        "quote": entry["expected"]["values"]["seebeck_coefficient"]["evidence"],
    }}


class ConditionEvaluationTest(unittest.TestCase):
    def test_assessed_absence_uses_only_explicit_fields_and_excludes_failures(self):
        entry = _entry()
        entry["expected"]["assessed_absent_fields"] = ["zT_value", "thermal_conductivity"]
        result = evaluate_conditions([entry], extract=lambda excerpt, target: {
            **_candidate(entry), "zT_value": {"text": "0.9"},
            "electrical_conductivity": {"text": "100 S/cm"},
        })
        assert result["fabrication_slots"] == 2
        assert result["fabricated_fields"] == 1
        assert result["fabrication_rate"] == 0.5
        assert result["records"][0]["fields"]["zT_value"]["status"] == "fabricated"
        assert "electrical_conductivity" not in result["records"][0]["fields"]

        def fail(excerpt, target):
            raise RuntimeError("unavailable")

        failed = evaluate_conditions([entry], extract=fail)
        assert failed["extract_failures"] == 1
        assert failed["fabrication_slots"] == 0
        assert failed["fabrication_rate"] is None
        assert failed["field_recall"] == 0

    def test_invalid_absence_and_unknown_extraction_are_not_silently_scored(self):
        entry = _entry()
        entry["expected"]["assessed_absent_fields"] = ["seebeck_coefficient"]
        with self.assertRaisesRegex(ValueError, "assessed_absent_fields"):
            evaluate_conditions([entry], extract=lambda *args: {})
        entry["expected"]["assessed_absent_fields"] = ["zT_value"]
        result = evaluate_conditions([entry], extract=lambda *args: {"unknown": {}})
        assert result["extract_failures"] == 1
        assert result["fabrication_rate"] is None

    def test_default_extractor_passes_target_and_scores_model_response(self):
        entry = _entry()
        candidate = _candidate(entry)
        prompts = []

        class FakeModel:
            def invoke(self, messages):
                prompts.append(messages[0].content)
                return SimpleNamespace(content=json.dumps({"values": candidate}))

        with patch("thermolit.graph._make_llm", return_value=FakeModel()):
            result = evaluate_conditions([entry])
        assert result["field_recall"] == 1
        assert '"temperature_K": 300' in prompts[0]
        assert entry["excerpt"] in prompts[0]

    def test_development_conditions_bind_sample_temperature_direction_and_anchor(self):
        entry = _entry()
        candidate = _candidate(entry)
        good = evaluate_conditions([entry], extract=lambda excerpt, target: candidate)
        assert good["field_recall"] == 1
        for key, value in (("sample", "B"), ("temperature_K", 500),
                           ("direction", "out-of-plane")):
            wrong = copy.deepcopy(candidate)
            wrong["seebeck_coefficient"]["conditions"][key] = value
            result = evaluate_conditions([entry], extract=lambda excerpt, target: wrong)
            assert result["field_recall"] == 0
            assert result["records"][0]["fields"]["seebeck_coefficient"]["status"] == "unverified"
        wrong = copy.deepcopy(candidate)
        wrong["seebeck_coefficient"]["quote"] = "Sample B at 300 K in-plane has S = -180 uV/K."
        assert evaluate_conditions([entry], extract=lambda excerpt, target: wrong)["field_recall"] == 0
        wrong["seebeck_coefficient"]["quote"] = entry["excerpt"]
        wrong["seebeck_coefficient"]["text"] = "180 uV/K"
        assert evaluate_conditions([entry], extract=lambda excerpt, target: wrong)["field_recall"] == 0


    def test_lattice_thermal_type_and_failure_in_denominator(self):
        entry = {"id": "synthetic-kappa",
                 "excerpt": "Sample A at 300 K has lattice conductivity 1.5 W/mK.",
                 "target_conditions": {"sample": "A", "temperature_K": 300,
                                       "thermal_type": "lattice"},
                 "expected": {"values": {"thermal_conductivity": {
                     "text": "1.5 W/mK", "si": 1.5,
                     "evidence": "Sample A at 300 K has lattice conductivity 1.5 W/mK.",
                 }}}}
        wrong = {"thermal_conductivity": {"text": "1.5 W/mK", "quote": entry["excerpt"],
                 "conditions": {**entry["target_conditions"], "thermal_type": "total"}}}
        result = evaluate_conditions([entry], extract=lambda excerpt, target: wrong)
        assert result["field_recall"] == 0
        def fail(excerpt, target):
            raise RuntimeError("down")
        result = evaluate_conditions([entry], extract=fail)
        assert result["field_recall"] == 0
        assert result["fields_total"] == result["extract_failures"] == 1


    def test_duplicate_or_unanchored_evidence_rejected_before_extraction(self):
        entry = _entry()
        entry["excerpt"] += " " + entry["expected"]["values"]["seebeck_coefficient"]["evidence"]
        called = []
        with self.assertRaisesRegex(ValueError, "unique evidence"):
            evaluate_conditions([entry], extract=lambda *args: called.append(1))
        assert not called
        entry = _entry()
        entry["expected"]["values"]["seebeck_coefficient"]["text"] = "180 uV/K"
        with self.assertRaisesRegex(ValueError, "absent"):
            validate_entry(entry)
