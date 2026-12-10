"""Fixture regressions for the module 3 goal / module 5 public journal boundary."""

import unittest
from copy import deepcopy

from cabin.users.interaction import choose_utterance


def goal(key, text, kind="any", thread=None, after=(), audience="assistant", ref=None):
    when = {"kind": kind}
    if thread:
        when["thread"] = thread
    args = {"ref": ref} if ref else {}
    actions = [{"thread": thread or "chat", "act": "test.ask", "args": args}] if audience == "assistant" else []
    return {"id": key, "after": list(after), "when": when, "addressee": audience,
            "options": [{"text": text, "actions": actions}]}


class Journal:
    def __init__(self):
        self.rows = []

    def emit(self, kind, *, cause=None, **data):
        order = len(self.rows) + 1
        self.rows.append({"order": order, "kind": kind,
                          "data": {**data, "virtual_ms": order * 10, "cause_order": cause}})
        return order

    def said(self, key, text="", **data):
        return self.emit("user.utterance", step_id=key, text=text, **data)

    def play(self, source, scope, key):
        return self.emit("speech.started", step_id=source, scope=scope, playback_id=key)

    def heard(self, source, scope, key, n, item, text="", remaining=320):
        return self.emit("speech.segment", step_id=source, scope=scope, playback_id=key, ordinal=n,
                         item_id=item, text=text, remaining_samples=remaining, observation="sink_acknowledged_pcm",
                         start_sample=320 * (n - 1), end_sample=320 * n)

    def choose(self, goals, seed=7):
        return choose_utterance(goals, self.rows, now_ms=len(self.rows) * 10, seed=seed)


class InteractionPassengerTests(unittest.TestCase):
    def test_no_window_from_request_prediction_or_completed_superseded_revision(self):
        j = Journal()
        j.said("search", "附近找家餐厅")
        goals = [goal("budget", "人均200以上不超过400", "task_active", "food", ["search"])]
        self.assertIsNone(j.choose(goals))
        task = {"task_id": "food-task", "scope": "food"}
        j.emit("task.pending", **task, revision=1, request_id="r1")
        current = j.emit("task.pending", **task, revision=2, request_id="r2")
        j.emit("task.stale", **task, revision=1, request_id="r1")
        self.assertEqual(j.choose(goals)["trigger_order"], current)
        j.emit("task.cancelled", **task, revision=2, request_id="r2")
        self.assertIsNone(j.choose(goals))
        j.emit("task.completed", **task, revision=1, request_id="r1")
        self.assertIsNone(j.choose(goals))

    def test_media_queue_requires_an_observed_setup_or_public_player_update(self):
        next_song = goal("next", "下一首")
        next_song["options"][0]["requires"] = "media_queue"
        j = Journal()
        j.emit("interaction.started", setup={"media_item": "requested-song"})
        j.said("song", "放陶喆的歌")
        j.emit("tool.request", name="media.play", args={"item_id": "song"})
        j.emit("tool.receipt", name="content.search", response={"items": [{"id": "song"}]})
        j.emit("tool.commit", name="media.set", changes={"media": {"volume": 45, "playing": True}})
        self.assertIsNone(j.choose([next_song]))
        optional = deepcopy(next_song)
        optional["options"].append({"text": "放大地图", "actions": [{"thread": "map", "act": "map.view", "args": {}}]})
        self.assertEqual(j.choose([optional])["text"], "放大地图")

        commit = j.emit("tool.commit", name="media.play", changes={"player": {"item_id": "song"}})
        self.assertIsNone(j.choose([next_song]))
        playing = j.emit("world.media_queue", cause=commit, available=True, item_id="song")
        self.assertEqual(j.choose([next_song])["trigger_order"], playing)
        j.emit("tool.commit", name="media.set", changes={"media": {"playing": False}})
        self.assertEqual(j.choose([next_song])["trigger_order"], playing)
        j.emit("world.media_queue", available=False, item_id=None)
        self.assertIsNone(j.choose([next_song]))

        ready = Journal()
        setup = ready.emit("interaction.started", media_queue="paused-song")
        self.assertEqual(ready.choose([next_song])["trigger_order"], setup)
        next_song["options"][0]["requires"] = "unknown"
        self.assertIsNone(ready.choose([next_song]))

    def test_movie_requires_acknowledged_current_segment_and_remaining_playback(self):
        j = Journal()
        j.said("movies", "推荐科幻电影")
        j.emit("task.completed", task_id="q", scope="movies", revision=1,
               result={"candidates": ["unheard-a", "unheard-b"]})
        j.play("movies", "movies", "p")
        query = [goal("plot", "这个片子讲了什么？", "playback_active", "movies", ["movies"],
                      ref={"kind": "heard_current", "from": "movies"})]
        self.assertIsNone(j.choose(query))
        j.emit("speech.segment", step_id="movies", scope="movies", playback_id="p", ordinal=1,
               item_id="queued", observation="scheduled", start_sample=0, end_sample=320, remaining_samples=320)
        self.assertIsNone(j.choose(query))
        j.heard("movies", "movies", "p", 1, None, "接下来介绍两部。")
        self.assertIsNone(j.choose(query))
        first = j.heard("movies", "movies", "p", 2, "film-a", "第一部是回声。")
        decision = j.choose(query)
        self.assertEqual((decision["trigger_order"], decision["reference_orders"]), (first, [first]))
        self.assertNotIn("film-a", str(decision["actions"]))  # assistant still has to resolve “这个”
        last = j.heard("movies", "movies", "p", 3, "film-b", "第二部是潮汐。", remaining=0)
        self.assertIsNone(j.choose(query))
        self.assertEqual(choose_utterance(query, j.rows, now_ms=first * 10), decision)
        j.emit("speech.finished", scope="movies", playback_id="p", cause=last)
        self.assertIsNone(j.choose(query))

    def test_stop_resume_requires_real_stop_and_continues_at_the_observed_item(self):
        j = Journal()
        j.said("movies")
        j.play("movies", "movies", "p")
        j.heard("movies", "movies", "p", 1, "film-a")
        j.said("plot")
        resume = [goal("resume", "继续听。", after=["plot"],
                       ref={"kind": "interrupted_cursor", "from": "movies"})]
        self.assertIsNone(j.choose(resume))
        pause = {"scope": "movies", "playback_id": "p", "remaining_samples": 320,
                 "cursor": {"playback_id": "p", "pause_id": 1, "consumed_samples": 320}}
        j.emit("speech.interrupted", **pause, observation="requested")
        self.assertIsNone(j.choose(resume))
        stop = j.emit("speech.interrupted", **pause, observation="sink_acknowledged_pcm")
        decision = j.choose(resume)
        self.assertEqual((decision["trigger_order"], decision["reference_orders"]), (stop, [stop]))
        j.said("resume")
        j.emit("speech.resumed", step_id="movies", scope="movies", playback_id="p")
        duplicate = goal("again", "再继续。", after=["plot"],
                         ref={"kind": "interrupted_cursor", "from": "movies"})
        self.assertIsNone(j.choose([duplicate]))
        current = [goal("next", "那这部呢？", "playback_active", "movies", ["resume"],
                        ref={"kind": "heard_current", "from": "movies"})]
        self.assertIsNone(j.choose(current))
        b = j.heard("movies", "movies", "p", 2, "film-b")
        self.assertEqual(j.choose(current)["reference_orders"], [b])

    def test_price_and_same_restaurant_survive_unrelated_navigation_reply(self):
        j = Journal()
        j.said("budget")
        j.play("budget", "food", "p")
        j.heard("budget", "food", "p", 1, "not-rated", "人均 4.7 元。")
        price = goal("price", "刚才评分4.7的那家，人均多少？", "feedback", "food", ["budget"],
                     ref={"kind": "by_rating", "from": "budget", "rating": 4.7})
        same = goal("seafood", "刚才那家能吃海鲜吗？", after=["destination"],
                    ref={"kind": "last_asked", "from": "price"})
        self.assertIsNone(j.choose([price, same]))
        heard = j.heard("budget", "food", "p", 2, "kitchen", "巷口小馆，评分4.7分。")
        self.assertEqual(j.choose([price, same])["reference_orders"], [heard])
        j.said("price", price["options"][0]["text"])
        j.said("destination", "当前导航终点呢？")
        j.play("destination", "route", "d")
        j.heard("destination", "route", "d", 1, "zoo", "当前终点为动物园。")
        self.assertEqual(j.choose([price, same])["reference_orders"], [heard])
        j.heard("budget", "food", "p", 3, "ambiguous", "另一家评分4.7分。")
        self.assertEqual(j.choose([price, same])["reference_orders"], [heard])
        another = deepcopy(price)
        another["id"] = "again"
        self.assertIsNone(j.choose([another]))

    def test_duplicate_spoken_options_preserve_the_actual_passenger_reference(self):
        j = Journal()
        j.said("list")
        j.play("list", "food", "p")
        j.heard("list", "food", "p", 1, "first", "评分4.7分。")
        second = j.heard("list", "food", "p", 2, "second", "评分4.8分。", remaining=0)
        ask = goal("price", "那家呢？", after=["list"], ref={"kind": "by_rating", "from": "list", "rating": 4.7})
        other = deepcopy(ask["options"][0])
        other["actions"][0]["args"]["ref"]["rating"] = 4.8
        ask["options"].append(other)
        again = goal("again", "就去那家。", after=["price"], ref={"kind": "last_asked", "from": "price"})
        for recorded, expected in [({"reference_orders": [second]}, [second]), ({"option_index": 1}, [second]),
                                   ({"reference_orders": []}, None), ({}, None)]:
            with self.subTest(recorded=recorded):
                history = deepcopy(j)
                history.said("price", "那家呢？", **recorded)
                history.emit("reference.resolved", step_id="price", item_id="first")
                decision = history.choose([ask, again])
                self.assertEqual(decision["reference_orders"] if decision else None, expected)

    def test_passenger_and_backchannel_need_their_own_window_and_carry_no_actions(self):
        j = Journal()
        j.said("company")
        side = goal("belt", "系好安全带", "task_active", "route", ["company"], "passenger")
        comment = goal("ack", "奥这个呀", "playback_active", "news", ["company"], "backchannel")
        self.assertIsNone(j.choose([side, comment]))
        pending = j.emit("task.pending", task_id="trip", scope="route", revision=1, request_id="r")
        side_decision = j.choose([side, comment])
        self.assertEqual((side_decision["addressee"], side_decision["actions"],
                          side_decision["trigger_order"]), ("passenger", [], pending))
        j.said("belt", "系好安全带")
        j.play("company", "news", "n")
        heard = j.heard("company", "news", "n", 1, None, "今天的科技新闻……")
        self.assertEqual((j.choose([side, comment])["trigger_order"], j.choose([side, comment])["actions"]),
                         (heard, []))
        bad = deepcopy(comment)
        bad["options"][0]["actions"] = [{"act": "task.cancel", "thread": "route", "args": {}}]
        self.assertIsNone(j.choose([bad]))

    def test_seed_can_interleave_independent_goals_in_two_legal_orders(self):
        goals = [goal("policy", "杭州限号吗？"),
                 goal("map", "地图放大点", after=["policy"]),
                 goal("lights", "打开车内灯", after=["policy"]),
                 goal("weather", "杭州天气呢？", after=["map", "lights"])]

        def sequence(seed, frontier):
            j = Journal()
            result = []
            while (choice := j.choose(frontier, seed)):
                result.append(choice["step_id"])
                j.said(choice["step_id"], choice["text"])
            return tuple(result)

        orders = {sequence(seed, goals) for seed in range(16)}
        self.assertEqual(orders, {("policy", "map", "lights", "weather"), ("policy", "lights", "map", "weather")})
        self.assertEqual(sequence(7, goals), sequence(7, list(reversed(goals))))


if __name__ == "__main__":
    unittest.main()
