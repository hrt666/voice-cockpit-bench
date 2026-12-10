"""Exercise the local preview through the HTTP paths used by the browser."""

import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from threading import Barrier, Thread

from cabin.preview import PanelServer


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.server = PanelServer(0)
        self.addCleanup(self.server.server_close)
        thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.shutdown)

    def request(self, path, action=None, headers=None):
        connection = HTTPConnection(*self.server.server_address, timeout=5)
        headers = dict(headers or {})
        try:
            if action is None:
                connection.request("GET", path, headers=headers)
            else:
                headers["Content-Type"] = "application/json"
                body = json.dumps(action, ensure_ascii=False).encode("utf-8")
                connection.request("POST", path, body=body, headers=headers)
            response = connection.getresponse()
            body = response.read().decode("utf-8")
            if response.headers.get_content_type() == "application/json":
                body = json.loads(body)
            return response.status, body
        finally:
            connection.close()

    def test_open_page_and_read_initial_panel(self):
        self.assertEqual("127.0.0.1", self.server.server_address[0])
        status, html = self.request("/")
        self.assertEqual(200, status)
        self.assertIn("座舱控制台", html)
        self.assertIn("/api/panel", html)
        self.assertIn("/api/action", html)
        status, panel = self.request("/api/panel")
        self.assertEqual(200, status)
        self.assertEqual("parked", panel["state"]["motion"])
        self.assertEqual("unknown", panel["seat"])
        self.assertEqual(0, panel["seq"])

    def test_task_catalog_editor_and_server_validation(self):
        _, home = self.request("/")
        self.assertIn('href="/tasks"', home)
        status, html = self.request("/tasks")
        self.assertEqual(status, 200)
        self.assertIn("试跑当前剧本", html)
        self.assertEqual(self.request("/assets/tasks.js")[0], 200)
        _, library = self.request("/api/tasks")
        examples = {s["id"]: s for s in library["examples"]}
        self.assertEqual(list(examples), ["weekend-open", "parked-wait", *[f"task-{n:02}" for n in range(1, 9)]])
        script = examples["weekend-open"]
        status, validation = self.request("/api/tasks/validate", script)
        self.assertEqual((status, validation["script"]), (200, script))
        self.assertEqual(len(validation["sha256"]), 64)
        script["events"][0]["when"]["value"] = True
        for path, body in [("/api/tasks/validate", script),
                           ("/api/tasks/run", {"script": script, "assistant": "outdoors", "persona": "随性"})]:
            status, error = self.request(path, body)
            self.assertEqual(status, 400)
            self.assertIn("events[0].when.value", error["error"])

    def test_task_runs_are_isolated_and_only_accept_local_presets(self):
        _, library = self.request("/api/tasks")
        script = next(s for s in library["examples"] if s["id"] == "weekend-open")
        config = {"script": script, "assistant": "outdoors", "persona": library["default_persona"]}
        def run(preset):
            status, report = self.request("/api/tasks/run", {**config, "assistant": preset})
            self.assertEqual(status, 200)
            return report
        with ThreadPoolExecutor(max_workers=2) as pool:
            outdoor, indoor = list(pool.map(run, ("outdoors", "indoors")))
        self.assertEqual([r["final"]["destination"] for r in (outdoor, indoor)], ["芦光湖", "纸灯工坊"])
        self.assertTrue(outdoor["score"]["passed"] and indoor["score"]["passed"])
        self.assertEqual(outdoor, run("outdoors"))
        self.assertEqual(self.request("/api/panel")[1]["seq"], 0)
        self.assertEqual(self.request("/api/tasks/run", {**config, "assistant": "stdio"})[0], 400)
        self.assertEqual(self.request("/api/tasks/run", {**config, "adapter": {}})[0], 400)
        self.assertEqual(self.request("/api/tasks/run", config, {"Origin": "https://example.invalid"})[0], 403)

    def test_user_runs_recheck_caps_and_host_boundary(self):
        _, library = self.request("/api/tasks")
        script = library["examples"][0]
        user = {"version": "cabin.user.v1", "mode": "human", "channel": "text"}
        config = {"user": user, "script": script, "assistant": "outdoors", "inputs": []}
        status, live = self.request("/api/users/run", config)
        self.assertEqual((status, live["status"], live["observation"]["turn"]), (200, "awaiting_input", 1))
        self.assertEqual(self.request("/api/users/run", {**config, "assistant": "native"})[0], 400)
        self.assertEqual(self.request("/api/users/run", {**config, "user_config": "/tmp/data"})[0], 400)
        self.assertEqual(self.request("/api/users/run", {**config, "inputs": [{"op": "tool"}]})[0], 400)
        self.assertEqual(self.request("/api/users/run", config, {"Origin": "https://example.invalid"})[0], 403)
        self.assertEqual(self.request("/api/users/clip", {"wav_base64": ""})[0], 400)
        self.assertEqual(self.request("/api/panel")[1]["seq"], 0)

    def test_tool_update_returns_ordered_receipt_and_persisted_state(self):
        origin = "http://127.0.0.1:" + str(self.server.server_port)
        status, update = self.request(
            "/api/action", {"op": "tool", "id": "go", "name": "nav.start",
                            "args": {"poi_id": "north_station"}}, {"Origin": origin},
        )
        self.assertEqual(200, status)
        self.assertEqual("ok", update["reply"]["status"])
        status, panel = self.request("/api/panel")
        self.assertEqual(200, status)
        self.assertEqual(update["panel"], panel)
        self.assertEqual("north_station", panel["state"]["navigation"]["destination"])
        rows = panel["events"]
        self.assertEqual(sorted(row["seq"] for row in rows), [row["seq"] for row in rows])
        kinds = [row["kind"] for row in rows if row["data"].get("id") == "go"]
        self.assertLess(kinds.index("tool.request"), kinds.index("tool.commit"))
        self.assertLess(kinds.index("tool.commit"), kinds.index("tool.receipt"))

    def test_bad_http_action_leaves_prior_state_and_history_intact(self):
        action = {"op": "manual", "domain": "climate", "args": {"seat": "passenger", "celsius": 24}}
        status, update = self.request("/api/action", action)
        self.assertEqual(200, status)
        action["args"]["celsius"] = 35
        status, error = self.request("/api/action", action)
        self.assertEqual(400, status)
        self.assertIn("error", error)
        self.assertEqual((200, update["panel"]), self.request("/api/panel"))

    def test_panel_refuses_foreign_host_and_origin(self):
        for headers in ({"Host": "example.invalid"}, {"Origin": "https://example.invalid"}):
            with self.subTest(headers=headers):
                status, _ = self.request("/api/action", {"op": "reset"}, headers)
                self.assertEqual(403, status)
        _, panel = self.request("/api/panel")
        self.assertEqual(0, panel["seq"])

    def test_concurrent_copies_of_request_produce_one_commit(self):
        workers = 4
        barrier = Barrier(workers)
        action = {"op": "tool", "id": "volume", "name": "media.set", "args": {"volume": 30}}

        def send():
            barrier.wait(timeout=5)
            return self.request("/api/action", action)

        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(send) for _ in range(workers)]
            updates = [future.result(timeout=6) for future in futures]
        self.assertTrue(all(status == 200 and update["reply"]["status"] == "ok"
                            for status, update in updates))
        status, panel = self.request("/api/panel")
        self.assertEqual(200, status)
        self.assertEqual(30, panel["state"]["media"]["volume"])
        kinds = [row["kind"] for row in panel["events"] if row["data"].get("id") == "volume"]
        self.assertEqual(1, kinds.count("tool.commit"))
        self.assertEqual(workers, kinds.count("tool.request"))
        self.assertEqual(workers, kinds.count("tool.receipt"))


if __name__ == "__main__":
    unittest.main()
