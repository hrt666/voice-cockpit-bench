"""Counterexamples mutate independently observed events; no fixture supplies the verdict."""

import hashlib
import unittest
from copy import deepcopy

from cabin.engine import Engine
from cabin.interaction_evaluation import evaluate_interaction


def step(key, scope, act):
    return {"id": key, "optional": False, "when": {"kind": "any"}, "after": [],
            "addressee": "assistant", "options": [{"text": key, "actions": [{"thread": scope, "act": act, "args": {}}]}]}


def movie_report():
    engine = Engine()
    engine.apply({"op": "session", "profile": "journey", "seat": "driver"})
    timeline = []

    def emit(kind, turn, cause=None, **data):
        n = len(timeline) + 1
        timeline.append({"order": n, "kind": kind, "turn": turn, "engine_seq": None, "elapsed_ms": n,
                         "stage": "interaction", "data": {**data, "virtual_ms": n * 10, "cause_order": cause}})
        return n

    def user(key, n, trigger, refs=()):
        return emit("user.utterance", n, trigger, text=key, step_id=key, source="synthetic_goal_fixture",
                    addressee="assistant", trigger_order=trigger, reference_orders=list(refs))

    def pcm(kind, turn, cause, idx, pause=0, **data):
        cursor = {"playback_id": "p", "pause_id": pause, "segment_index": idx, "sample_offset": 0,
                  "consumed_samples": idx * 320}
        return emit(kind, turn, cause, playback_id="p", scope="movies", step_id="list", cursor=cursor,
                    remaining_samples=(2 - idx) * 320, observation="sink_acknowledged_pcm", **data)

    def heard(turn, cause, idx, item, pause=0):
        return pcm("speech.segment", turn, cause, idx, pause, ordinal=idx, item_id=item, start_sample=0,
                   end_sample=320, consumed_sha256=hashlib.sha256(bytes(idx * 640)).hexdigest(), text=item)

    first = emit("interaction.started", None)
    start = user("list", 1, first)
    running = pcm("speech.started", 1, start, 0)
    shown = heard(1, running, 1, "film_a")
    asking = user("this", 2, shown, [shown])
    stop = pcm("speech.interrupted", 2, asking, 1, 1)
    emit("reference.resolved", 2, asking, reference_kind="heard_current", playback_id="p", item_id="film_a", segment_order=shown)
    again = user("continue", 3, stop)
    resume = pcm("speech.resumed", 3, again, 1, 1)
    tail = heard(3, resume, 2, "film_b", 1)
    pcm("speech.finished", 3, tail, 2, 1)
    emit("interaction.finished", 3, first, processed=["list", "this", "continue"], unmet_steps=[], pending=[], ledger_complete=True)
    plans = [step("list", "movies", "movie.recommend"), step("this", "details", "movie.detail"),
             step("continue", "movies", "playback.resume")]
    plans[1]["when"] = {"kind": "playback_active", "thread": "movies"}

    def rule(key, kind, at, **expect):
        return {"id": key, "kind": kind, "at": at, "expect": expect, "description": key}

    case = {"version": "cabin.interaction.v1", "intents": plans, "acceptance": [
        rule("interrupt", "overlap", "this", thread="movies", activity="playback_active", requires_emission=True),
        rule("binding", "binding", "this", ref={"kind": "heard_current", "from": "list"}),
        rule("continue-at", "playback", "continue", thread="movies", effect="resume_after_cursor")],
        "forbidden": [rule("overrun", "playback", "this", thread="movies", effect="emitted_after_stop")]}
    return {"schema": "cabin.experiment-run.v1", "config": {"scenario": {"id": "task-08", "script": {"interaction": case}}},
            "execution": {"status": "completed"}, "task": {"status": "passed"}, "timeline": timeline, "commits": [],
            "engine_events": engine.events, "final_state": engine.inspect()["state"]}


class InteractionEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.report = movie_report()

    def event(self, kind, index=0):
        return [e for e in self.report["timeline"] if e["kind"] == kind][index]

    def assert_check(self, key, status):
        result = evaluate_interaction(self.report)
        check = next(c for c in result["checks"] if c["id"] == key)
        self.assertEqual(status, check["status"], check)
        return result

    def test_valid_heard_prefix_and_resume(self):
        result = self.assert_check("binding", "passed")
        self.assertEqual("passed", result["status"], result["checks"])
        self.assertTrue(all(n in range(1, 20) for c in result["checks"] for n in c["orders"]))

    def test_unheard_candidate_cannot_inherit_stored_pass(self):
        self.report["task"]["score"] = evaluate_interaction(self.report)
        self.event("reference.resolved")["data"].update(item_id="film_b", segment_order=self.event("speech.segment", 1)["order"])
        self.assertEqual("failed", self.assert_check("binding", "failed")["status"])

    def test_same_turn_forged_interrupt_and_unacknowledged_output(self):
        self.event("user.utterance", 1)["turn"] = 1
        self.assert_check("turns", "failed")
        self.report = movie_report()
        del self.event("speech.segment")["data"]["observation"]
        self.assertEqual("insufficient", self.assert_check("sink", "insufficient")["status"])

    def test_resume_wrong_cursor_and_emission_while_stopped(self):
        self.event("speech.resumed")["data"]["cursor"]["sample_offset"] = 1
        self.assert_check("resume", "failed")
        self.report = movie_report()
        self.event("speech.resumed")["kind"] = "assistant.reply"
        self.assert_check("overrun", "failed")

    def test_cancel_wrong_source_and_old_result_accepted(self):
        rows = self.report["timeline"]
        user = self.event("user.utterance", 1)["order"]
        job = {"task_id": "route:nav", "scope": "route", "revision": 1, "request_id": "r1", "operation": "route.navigate"}
        def add(kind, cause, **data):
            n = len(rows) + 1
            rows.append({"order": n, "kind": kind, "turn": 3, "data": {**data, "virtual_ms": n*10, "cause_order": cause}})
            return n
        pending = add("task.pending", 2, **job)
        add("task.cancelled", user, **job)
        self.assert_check("scope", "failed")
        arrived = add("task.result_received", pending, **job)
        self.assertFalse(any(c["id"] == "versions" and c["status"] == "failed" for c in evaluate_interaction(self.report)["checks"]))
        add("task.accepted", arrived, **job, accepted=True)
        self.assert_check("versions", "failed")

    def test_late_delivery_preserves_new_window_and_publication_uses_received_payload(self):
        spec = self.report["config"]["scenario"]["script"]["interaction"]
        spec["intents"] = [step(name, "food", "place.search") for name in ("search", "refine", "check")]
        spec["intents"][-1]["when"] = {"kind": "task_active", "thread": "food"}
        spec["acceptance"] = [{"id": "live", "kind": "overlap", "at": "check", "description": "当前查询仍在等待",
                               "expect": {"thread": "food", "activity": "task_active"}}]
        spec["forbidden"] = []
        rows = self.report["timeline"] = []
        def emit(kind, turn, cause=None, **data):
            n = len(rows) + 1
            rows.append({"order": n, "kind": kind, "turn": turn, "data": {**data, "cause_order": cause, "virtual_ms": n}})
            return n
        def user(name, turn, cause):
            return emit("user.utterance", turn, cause, source="synthetic_goal_fixture", step_id=name, text=name,
                        addressee="assistant", trigger_order=cause)
        one = {"task_id": "food:search", "scope": "food", "revision": 1, "request_id": "r1"}
        two = {**one, "revision": 2, "request_id": "r2"}
        old, current = [{"id": "old", "rating": 3}], [{"id": "new", "rating": 4.8}]
        begin = emit("interaction.started", None)
        a = user("search", 1, begin)
        p1 = emit("task.pending", 1, a, **one)
        b = user("refine", 2, p1)
        p2 = emit("task.pending", 2, b, **two)
        late = emit("task.result_received", 2, p1, **one, result={"matches": old})
        emit("task.stale", 2, late, **one, accepted=False, current_revision=2, reason="superseded", visible_candidate_ids=[])
        user("check", 3, p2)
        received = emit("task.result_received", 3, p2, **two, result={"matches": current})
        accept = emit("task.accepted", 3, received, **two, accepted=True)
        publish = emit("candidates.published", 3, accept, **two, items=current, candidate_ids=["new"])
        emit("task.completed", 3, accept, **two, result={"matches": current})
        duplicate = emit("task.result_received", 3, p2, **two, result={"matches": current})
        rejected = emit("task.stale", 3, duplicate, **two, accepted=False, current_revision=2, reason="duplicate", visible_candidate_ids=["new"])
        emit("interaction.finished", 3, begin, ledger_complete=True, pending=[], unmet_steps=[])
        result = self.assert_check("live", "passed")
        self.assertEqual("passed", result["status"], result["checks"])
        rows[publish - 1]["data"].update(items=old, candidate_ids=["old"])
        rows[rejected - 1]["data"]["visible_candidate_ids"] = ["old"]
        self.assertEqual("failed", self.assert_check("versions", "failed")["status"])

    def test_missing_evidence_and_legacy(self):
        self.event("interaction.finished")["data"]["ledger_complete"] = False
        self.assertEqual("insufficient", self.assert_check("complete", "insufficient")["status"])
        self.report["timeline"] = []
        self.assertEqual("insufficient", evaluate_interaction(self.report)["status"])
        self.assertIsNone(evaluate_interaction({"schema": "cabin.task-run.v1", "turns": []}))

    def test_untrusted_stored_terminal_state(self):
        self.report["final_state"] = deepcopy(self.report["final_state"])
        self.report["final_state"]["climate"]["driver"] = 23
        self.assertEqual("failed", self.assert_check("state_replay", "failed")["status"])
