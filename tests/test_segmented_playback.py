"""Sample-level evidence from the experimental player and the public audio CLI."""

import base64
import hashlib
import json
import struct
import subprocess
import sys
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from cabin.audio.playback import Segment, SegmentedPlayback
from cabin.audio.playback_fixture import FixturePcmSink, fixture_segments

ROOT = Path(__file__).resolve().parents[1]


def pcm(*values):
    return struct.pack(f"<{len(values)}h", *values)


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.segments = (Segment("title-a", pcm(1, 2, 3), "A"), Segment("intro-a", pcm(4, 5, 6, 7)),
                         Segment("title-b", pcm(8, 9), "B"), Segment("intro-b", pcm(10, 11, 12)))
        self.events = []
        self.sink = FixturePcmSink()
        self.player = self.new_player()

    def new_player(self, sink=None, playback_id="list"):
        return SegmentedPlayback(playback_id, self.segments, sink or self.sink,
                                 observe=lambda kind, **data: self.events.append({"kind": kind, **data}))

    def test_mid_segment_stop_freezes_the_sink_and_resumes_at_exact_byte(self):
        p = self.player
        p.start()
        self.assertEqual(p.consume(100), 3)  # A wide budget still stops at a segment boundary.
        p.consume(2)
        cursor = p.interrupt()
        self.assertEqual((cursor.segment_index, cursor.sample_offset, cursor.consumed_samples), (1, 2, 5))
        self.assertFalse(self.sink.active)
        self.assertEqual(p.last_heard_candidate, "A")
        self.assertEqual(p.consume(100), 0)
        self.assertEqual(bytes(self.sink.pcm), pcm(1, 2, 3, 4, 5))
        ack = self.events[-1]
        self.assertEqual(ack["kind"], "playback.interrupt_ack")
        self.assertEqual(ack["remaining_cursor"], asdict(cursor))
        self.assertEqual(ack["remaining_samples"], 7)
        p.resume(cursor)
        self.assertTrue(self.sink.active)
        self.assertEqual(self.events[-1]["remaining_cursor"], ack["remaining_cursor"])
        while p.state == "playing":
            p.consume(100)
        self.assertEqual(bytes(self.sink.pcm), pcm(*range(1, 13)))
        self.assertEqual(self.events[-1]["kind"], "playback.complete")
        self.assertEqual(self.events[-1]["remaining_samples"], 0)
        self.assertEqual([e["segment_id"] for e in self.events if e["kind"] == "playback.segment_heard"],
                         ["title-a", "intro-a", "title-b", "intro-b"])

    def test_partial_title_never_exposes_a_future_candidate(self):
        p = self.player
        p.start()
        self.assertNotIn("candidate_id", self.events[0])
        p.consume(2)
        self.assertIsNone(p.last_heard_candidate)
        p.consume(1)
        p.consume(4)
        p.consume(1)
        p.interrupt()
        self.assertEqual(p.last_heard_candidate, "A")
        self.assertNotIn("B", [e.get("candidate_id") for e in self.events])

    def test_short_and_zero_sink_ack_retry_only_unconsumed_pcm(self):
        offers = []
        amounts = iter((1, 0, 2))

        class ShortSink(FixturePcmSink):
            def consume(self, offered):
                offers.append(offered)
                n = next(amounts)
                self.pcm.extend(offered[:2 * n])
                return n

        s = ShortSink()
        p = self.new_player(s)
        p.start()
        self.assertEqual(p.consume(64), 1)
        self.assertEqual(p.consume(64), 0)
        self.assertEqual(p.cursor.consumed_samples, 1)
        self.assertIsNone(p.last_heard_candidate)
        self.assertEqual(p.consume(64), 2)
        self.assertEqual(offers, [pcm(1, 2, 3), pcm(2, 3), pcm(2, 3)])
        self.assertEqual(bytes(s.pcm), pcm(1, 2, 3))
        self.assertEqual(p.last_heard_candidate, "A")

    def test_wrong_cursor_duplicate_resume_and_post_completion_stop_are_rejected(self):
        p = self.player
        with self.assertRaises(ValueError):
            p.interrupt()
        p.start()
        first = p.interrupt()
        with self.assertRaises(ValueError):
            p.resume(replace(first, playback_id="other"))
        p.resume(first)
        with self.assertRaises(ValueError):
            p.resume(first)
        second = p.interrupt()
        with self.assertRaises(ValueError):
            p.resume(first)
        with self.assertRaises(ValueError):
            p.resume(replace(second, sample_offset=1))
        self.assertEqual(p.state, "paused")
        p.resume(second)
        while p.consume(100):
            pass
        with self.assertRaises(ValueError):
            p.interrupt()
        self.assertEqual(self.events[-1]["kind"], "playback.complete")

    def test_control_events_require_a_positive_sink_ack(self):
        class RefusingSink(FixturePcmSink):
            def interrupt(self):
                return False

        p = self.new_player(RefusingSink())
        p.start()
        p.consume(1)
        with self.assertRaises(ValueError):
            p.interrupt()
        self.assertEqual((p.state, p.cursor.consumed_samples), ("failed", 1))
        self.assertEqual(self.events[-1]["kind"], "playback.sink_error")
        self.assertNotIn("playback.interrupt_ack", [e["kind"] for e in self.events])
        with self.assertRaises(ValueError):
            p.consume(1)

    def test_failed_start_or_resume_has_no_success_event(self):
        for method, forbidden in (("start", "playback.start"), ("resume", "playback.resume")):
            with self.subTest(method=method):
                self.events.clear()
                s = FixturePcmSink()
                setattr(s, method, lambda: None)
                p = self.new_player(s)
                with self.assertRaises(ValueError):
                    if method == "start":
                        p.start()
                    else:
                        p.start()
                        p.resume(p.interrupt())
                self.assertEqual(p.state, "failed")
                self.assertNotIn(forbidden, [e["kind"] for e in self.events])

    def test_invalid_or_missing_count_never_credits_a_segment(self):
        for ack in (True, -1, 4, None):
            with self.subTest(ack=ack):
                s = FixturePcmSink()
                s.consume = lambda offered: ack
                p = self.new_player(s)
                p.start()
                with self.assertRaises(ValueError):
                    p.consume(3)
                self.assertEqual(p.state, "failed")
                self.assertEqual(p.cursor.consumed_samples, 0)
                self.assertIsNone(p.last_heard_candidate)
        with self.assertRaises(ValueError):
            Segment("odd", b"x")
        with self.assertRaises(ValueError):
            SegmentedPlayback("repeat", (self.segments[0], self.segments[0]), self.sink)

    def test_no_ack_before_in_flight_delivery_returns(self):
        s = FixturePcmSink()
        p = self.new_player(s)

        def deliver(offered):
            with self.assertRaises(ValueError):
                p.interrupt()
            self.assertEqual(p.cursor.consumed_samples, 0)
            s.pcm.extend(offered)
            return len(offered) // 2

        s.consume = deliver
        p.start()
        p.consume(2)
        self.assertEqual(p.interrupt().consumed_samples, 2)
        self.assertEqual([e["kind"] for e in self.events],
                         ["playback.start", "playback.pcm_consumed", "playback.interrupt_ack"])


class PlaybackFixtureCliTests(unittest.TestCase):
    def run_cli(self, *args):
        with tempfile.TemporaryDirectory() as temp:
            report = Path(temp) / "playback.json"
            proc = subprocess.run([sys.executable, "-B", "-m", "cabin", "audio", "--playback-fixture",
                                   "task-08", "--report", str(report), *args],
                                  cwd=ROOT, capture_output=True, text=True, timeout=10)
            return proc, json.loads(report.read_text()) if report.exists() else None

    def test_real_cli_interruption_precedes_rest_of_pcm_and_continuation(self):
        proc, r = self.run_cli()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("潮汐来信", proc.stdout)
        events = r["timeline"]
        kinds = [e["kind"] for e in events]
        stop = kinds.index("playback.interrupt_ack")
        resume = kinds.index("playback.resume")
        self.assertEqual(kinds[stop:resume + 1], ["playback.interrupt_ack", "fixture.reference",
                                                  "fixture.continue", "playback.resume"])
        self.assertEqual(events[stop]["remaining_cursor"], events[resume]["remaining_cursor"])
        self.assertEqual(events[stop]["remaining_cursor"]["sample_offset"], 160)
        self.assertEqual(events[resume + 1]["start_sample"], 160)
        self.assertEqual(events[resume + 1]["segment_index"], 3)
        self.assertEqual([e["candidate_id"] for e in events[:stop] if e.get("candidate_id")],
                         ["film-orbit", "film-tide"])
        self.assertEqual(events[stop + 1]["candidate_id"], "film-tide")
        self.assertEqual(events[stop + 2]["text"], "你继续说")
        self.assertEqual(kinds[-1], "playback.complete")
        expected = b"".join(s.pcm for s in fixture_segments())
        got = base64.b64decode(r["consumed_pcm"]["pcm_b64"], validate=True)
        self.assertEqual(got, expected)
        self.assertEqual(r["at_interrupt"]["sha256_pcm"], hashlib.sha256(got[:2 * 1440]).hexdigest())
        self.assertEqual(r["after_resume"]["sha256_pcm"], hashlib.sha256(got[2 * 1440:]).hexdigest())
        self.assertEqual(r["source"], "synthetic_marker_pcm")
        self.assertIs(r["physical_playback_measured"], False)

    def test_same_audio_different_cut_binds_only_the_last_complete_title(self):
        for sample, expected in ((319, None), (320, "film-orbit"), (1279, "film-orbit"),
                                 (1280, "film-tide"), (2240, "film-beacon"), (2879, "film-beacon")):
            with self.subTest(sample=sample):
                proc, report = self.run_cli("--interrupt-after-samples", str(sample))
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(report["reference"]["candidate_id"], expected)
                self.assertEqual(report["at_interrupt"]["samples"], sample)
                self.assertEqual(report["after_resume"]["samples"], 2880 - sample)

    def test_invalid_cut_and_mixed_modes_fail_without_a_playback_report(self):
        for args in [("--interrupt-after-samples", "0"), ("--interrupt-after-samples", "2880"),
                     ("--interrupt-after-samples", "2881"), ("--seat", "driver"),
                     ("--input", "other.wav"), ("--config", "assistant.json")]:
            with self.subTest(args=args):
                proc, report = self.run_cli(*args)
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertIsNone(report)
