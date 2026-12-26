import tempfile
import unittest
from pathlib import Path

from classroom_simulator.classroom_scenario import FULL_CLASSROOM_TURNS, run_full_classroom
from classroom_simulator.db import Database
from classroom_simulator.llm import MockProvider
from classroom_simulator.service import ClassroomService
from tools.evaluate_continuous_lesson import LESSON, evaluate


class FullClassroomScenarioTests(unittest.TestCase):
    def test_continuous_lesson_keeps_followups_and_limits_peer_turns(self):
        report = evaluate(MockProvider())
        turns = report["turns"]
        self.assertEqual(len(turns), len(LESSON))
        self.assertEqual(report["final_snapshot"]["session"]["status"], "finished")
        for before, after in ((2, 3), (4, 5), (7, 8), (9, 10)):
            self.assertEqual(turns[before - 1]["students"][-1]["role"], turns[after - 1]["students"][0]["role"])
        peer = turns[10]["students"]
        self.assertEqual([s["interaction"] for s in peer], ["ask_peer", "peer_reply"])
        self.assertNotEqual(peer[0]["role"], peer[1]["role"])
        self.assertEqual(sum(len(t["students"]) for t in turns), len(LESSON) + 1)
        for event in report["final_snapshot"]["events"]:
            self.assertEqual(len(event["metadata"]["dialogue"]["candidates"]), 5)
        self.assertEqual(report["final_snapshot"]["events"][-1]["metadata"]["dialogue"]["selected_id"], None)
        self.assertTrue(all(s["human_review"]["delivered"]["status"] == "pending"
                            for t in turns for s in t["students"]))

    def test_mock_full_classroom_meets_all_hard_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            provider = MockProvider()
            service = ClassroomService(Database(Path(directory) / "test.db"), provider)
            report = run_full_classroom(service, provider)

        summary = report["summary"]
        self.assertEqual(summary["total_turns"], len(FULL_CLASSROOM_TURNS))
        self.assertEqual(summary["passed_turns"], len(FULL_CLASSROOM_TURNS))
        self.assertTrue(summary["passed"])
        self.assertTrue(all(summary["final_checks"].values()))
        self.assertEqual(summary["final_misconception_strength"], 1)
        self.assertEqual(summary["participation"]["distracted"], 2)
        self.assertEqual(summary["provider_usage"], {"mock": 10})
        self.assertEqual(summary["source_usage"], {"mock": 10})
        self.assertEqual(summary["human_review_status"], {"pending": 10, "completed": 0})

    def test_complete_record_contains_teacher_and_student_events(self):
        with tempfile.TemporaryDirectory() as directory:
            provider = MockProvider()
            service = ClassroomService(Database(Path(directory) / "test.db"), provider)
            report = run_full_classroom(service, provider)

        events = report["final_snapshot"]["events"]
        self.assertEqual(len(events), len(FULL_CLASSROOM_TURNS) * 2)
        self.assertEqual(events[0]["speaker_type"], "teacher")
        self.assertEqual(events[1]["speaker_type"], "student")
        self.assertEqual(report["turns"][4]["behavior_type"], "distracted")
        self.assertEqual(report["turns"][5]["behavior_type"], "redirected")
        self.assertTrue(all(turn["human_review"]["status"] == "pending" for turn in report["turns"]))


if __name__ == "__main__":
    unittest.main()
