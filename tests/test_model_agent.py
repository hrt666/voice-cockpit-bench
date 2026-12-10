"""The live and recorded model run through the same host and independent evaluator."""

import json
import unittest
from copy import deepcopy
from unittest.mock import patch

from cabin.experiments.config import prepare
from cabin.interaction import verify_replay
from cabin.interaction.model_tools import TOOLS, decode
from cabin.interaction.openai_agent import OpenAIPolicy, ProviderError
from cabin.interaction_evaluation import evaluate_interaction
from scripts.run_model import resume, run
from tests.test_interaction_authorization import script


class ModelAgentTests(unittest.TestCase):
    def episode(self, case=8, *, extra=False, missing=False):
        requests = []
        def transport(payload, key):
            self.assertEqual(key, "unit-test")
            self.assertFalse(payload["store"])
            requests.append(deepcopy(payload))
            context = json.loads(payload["input"][0]["content"])
            utterance = payload["input"][-1]["content"]
            heard = [e["item_id"] for e in context["dialogue"] if e.get("item_id")]
            if "最近几年" in utterance:
                calls = [("movie_recommend", {"genre": "科幻", "period": "最近几年", "rating": "高分"})]
            elif "讲了啥" in utterance:
                calls = [("movie_detail", {"field": "synopsis", "item_id": heard[-1]})]
            elif "继续说" in utterance:
                calls = [("playback_resume", {})]
                if extra:
                    calls.append(("movie_more", {}))
            elif "别的" in utterance:
                calls = [("movie_more", {})]
            elif missing:
                raise ProviderError("OpenAI HTTP 429")
            else:
                calls = [("movie_favorite", {"item_id": heard[-1]})]
            return {"status": "completed", "model": "unit-model", "usage": {"input_tokens": 20, "output_tokens": 8},
                    "output": [{"type": "function_call", "name": n, "arguments": json.dumps(a)} for n, a in calls]}
        with patch.dict("os.environ", {"OPENAI_API_KEY": "unit-test"}):
            report = run(case, 7, "unit-model", OpenAIPolicy("unit-model", transport=transport))
        return report, requests

    def test_only_public_observations_and_replay_without_a_provider(self):
        report, calls = self.episode()
        self.assertEqual(len(calls), 5)
        self.assertEqual(evaluate_interaction(report)["status"], "passed")
        self.assertTrue(all(x["tools"] == TOOLS for x in calls))
        first = json.loads(calls[0]["input"][0]["content"])
        self.assertEqual(first["dialogue"], [])
        self.assertNotIn("film_lantern", str(first))
        private = ("step_id", "option_index", "acceptance", "forbidden", "reference_orders", "synthetic_goal_fixture")
        for request in calls:
            self.assertFalse(any(key in str(request["input"]) for key in private))
        with patch("cabin.interaction.openai_agent.post", side_effect=AssertionError):
            self.assertTrue(verify_replay(report)["matches"])
        changed = deepcopy(report)
        decision = next(e["data"]["decision"] for e in changed["timeline"] if e["kind"] == "assistant.decision")
        decision["input_sha256"] = "different-observation"
        self.assertFalse(verify_replay(changed)["matches"])
        changed["timeline"] = [r for r in changed["timeline"] if r["kind"] != "assistant.decision"]
        self.assertFalse(verify_replay(changed)["matches"])

    def test_extra_read_only_action_is_detected_with_zero_vehicle_writes(self):
        report, _ = self.episode(extra=True)
        self.assertEqual(report["commits"], [])
        result = next(c for c in evaluate_interaction(report)["checks"] if c["id"] == "model_calls")
        self.assertEqual(result["status"], "failed")
        self.assertIn("movie_more", result["reason"])

    def test_partial_provider_failure_keeps_prior_evidence(self):
        report, _ = self.episode(missing=True)
        self.assertEqual(report["execution"]["status"], "failed")
        self.assertEqual(report["errors"][0]["code"], "provider_error")
        self.assertEqual(sum(r["kind"] == "assistant.decision" for r in report["timeline"]), 4)
        self.assertIsNotNone(report["final_state"])
        self.assertFalse(verify_replay(report)["matches"])

    def test_resume_only_calls_provider_for_missing_turn_and_preserves_provenance(self):
        partial, _ = self.episode(missing=True)
        calls = []
        def last(payload, key):
            calls.append(payload)
            history = json.loads(payload["input"][0]["content"])["dialogue"]
            heard = [e["item_id"] for e in history if e.get("item_id")]
            return {"status": "completed", "model": "unit-model", "output": [
                {"type": "function_call", "name": "movie_favorite", "arguments": json.dumps({"item_id": heard[-1]})}]}
        policy = OpenAIPolicy("unit-model", transport=last, api_key="unit-test")
        result = resume(partial, policy)
        decisions = [e["data"]["decision"] for e in result["timeline"] if e["kind"] == "assistant.decision"]
        self.assertEqual(len(calls), 1)
        self.assertEqual([d.get("source_run") for d in decisions], [partial["run_id"]] * 4 + [None])
        self.assertEqual(result["task"]["status"], "passed")
        self.assertTrue(verify_replay(result)["matches"])

    def test_published_model_reports_preserve_the_recorded_verdict(self):
        from scripts.run_model import ROOT
        for case, failed in ((7, "model_calls"), (8, "best-among-shown")):
            report = json.loads((ROOT / f"examples/reports/task-{case:02}-openai.json").read_text())
            self.assertTrue(verify_replay(report)["matches"])
            self.assertEqual(report["task"]["score"], evaluate_interaction(report))
            self.assertIn(failed, [c["id"] for c in report["task"]["score"]["checks"] if c["status"] == "failed"])

    def test_untrusted_calls_checked_before_execution(self):
        for name, args in (("seat_massage", {"level": "ultra"}), ("route_navigate", {}),
                           ("hvac_temperature", {"celsius": True}), ("weather_query", {"city": ["宁波"]}),
                           ("place_detail", {"item_id": "a", "field": "future"}), ("unknown", {})):
            with self.subTest(name=name), self.assertRaises(ValueError):
                decode({"name": name, "arguments": args}, {})

    def test_network_adapter_requires_explicit_local_invocation(self):
        raw = {"scenario": {"kind": "task", "script": script(7)}, "inputs": [{"mode": "dynamic", "seed": 7}],
               "assistants": [{"mode": "text", "id": "openai:unit-model"}]}
        with self.assertRaises(ValueError):
            prepare(raw, None, {})
