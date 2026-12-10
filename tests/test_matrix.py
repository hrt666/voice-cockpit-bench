"""Verify that the published catalogue can be traced to both research and tools."""

import json
import unittest
from urllib.parse import urlsplit

from cabin.domain import TOOLS
from cabin.matrix import MATRIX, SNAPSHOT, build_catalog, table_rows
from cabin.registry import OPERATIONS, export_tools


class MatrixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = build_catalog()
        cls.by_id = {row["id"]: row for row in cls.catalog["capabilities"]}

    def test_stored_snapshot_and_source_rows_match(self):
        self.assertEqual(json.loads(SNAPSHOT.read_text(encoding="utf-8")), self.catalog)
        markdown = MATRIX.read_text(encoding="utf-8")
        rows = list(table_rows(markdown))
        self.assertEqual([r[0] for r in rows], list(self.by_id))
        for op, section, fields in rows:
            with self.subTest(op=op):
                self.assertEqual(self.by_id[op]["section"], section)
                self.assertEqual(self.by_id[op]["fields"], fields)

    def test_phase_counts_and_legacy_names_are_complete(self):
        self.assertEqual(self.catalog["counts"], {
            "total": 64, "implemented": 32, "reserved": 32, "mvp": 6,
            "phase2_new": 24, "phase3_new": 2,
        })
        baseline = [row["mvp_tool"] for row in self.by_id.values() if row["phase"] == "mvp"]
        self.assertCountEqual(baseline, TOOLS.keys())
        for phase, expected in [("mvp", 6), ("phase2", 24), ("phase3", 2), ("reserved", 32)]:
            self.assertEqual(expected, sum(r["phase"] == phase for r in self.by_id.values()))

    def test_every_exposed_tool_maps_to_an_implemented_id_in_both_views(self):
        implemented = {op for op, row in self.by_id.items() if row["status"] == "implemented"}
        flat = {tool["name"]: tool for tool in export_tools("flat")}
        self.assertEqual(implemented, set(OPERATIONS))
        self.assertEqual(implemented, set(flat))
        advertised = []
        for tool in export_tools("grouped"):
            for op in tool["_meta"]["cabin-sim.local/operations"]:
                advertised.append(op)
                entry = self.by_id[op]
                model = entry["mcp"]
                self.assertEqual(tool["name"], model["grouped_tool"])
                self.assertEqual(OPERATIONS[op]["action"], model["action"])
                self.assertEqual(OPERATIONS[op]["mode"], entry["mode"])
                self.assertEqual(flat[op]["name"], model["flat_tool"])
                self.assertEqual(flat[op]["inputSchema"], model["flat_input_schema"])
                self.assertFalse(model["flat_input_schema"]["additionalProperties"])
        self.assertCountEqual(implemented, advertised)
        for op in self.by_id.keys() - implemented:
            self.assertIsNone(self.by_id[op]["mcp"])

    def test_navigation_phase_and_output_effects(self):
        self.assertEqual(self.catalog["schema_version"], 2)
        self.assertEqual(len(export_tools("grouped")), 9)
        additions = {op for op, row in self.by_id.items() if row["phase"] == "phase3"}
        self.assertEqual(additions, {"location.current", "trip.select_alternative"})
        current = self.by_id["location.current"]
        selection = self.by_id["trip.select_alternative"]
        self.assertEqual((current["effect"], current["mcp"]["grouped_tool"],
                          current["mcp"]["action"]), ("read_only", "poi_search", "current_location"))
        self.assertEqual((selection["effect"], selection["mcp"]["grouped_tool"],
                          selection["mcp"]["action"]), ("state_change", "navigation_control", "select_alternative"))
        outputs = {op for op, row in self.by_id.items() if row["effect"] == "guidance_output"}
        self.assertEqual(outputs, {"guidance.set_muted", "guidance.repeat"})
        for op in outputs:
            self.assertEqual(self.by_id[op]["mode"], "write")
        for op in ("guidance.next_maneuver", "trip.in_guidance_alternatives"):
            self.assertEqual(self.by_id[op]["effect"], "read_only")
            self.assertIsNone(self.by_id[op]["mcp"])

    def test_each_atomic_row_cites_resolvable_official_sources(self):
        domains = {
            "android.googlesource.com", "bbs.xiaopeng.com", "developer.android.com",
            "developers.google.com", "docs.mapbox.com", "res.gwm.com.cn", "source.android.com",
            "support.google.com", "lbs.amap.com", "www.nio.com", "www.tesla.cn", "www.tesla.com",
            "www.volvocars.com", "www.xiaopeng.com", "www.xpeng.com",
        }
        markdown = MATRIX.read_text(encoding="utf-8")
        for op, row in self.by_id.items():
            with self.subTest(op=op):
                self.assertTrue(row["sources"])
                for source in row["sources"]:
                    url = urlsplit(source["url"])
                    self.assertEqual(url.scheme, "https")
                    self.assertIn(url.hostname, domains)
                    self.assertNotIn(url.path, ("", "/"))
                    self.assertIn(f'[{source["reference"]}]: {source["url"]}', markdown)
                    self.assertIn(f'[{source["label"]}][{source["reference"]}]',
                                  " ".join(row["fields"].values()))


if __name__ == "__main__":
    unittest.main()
