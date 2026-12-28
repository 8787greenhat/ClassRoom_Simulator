import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from classroom_simulator import main
from classroom_simulator.db import Database
from classroom_simulator.llm import MockProvider
from classroom_simulator.service import ClassroomService


class ModelSelectionApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_service = main.service
        main.service = ClassroomService(
            Database(Path(self.temp_dir.name) / "api-test.db"),
            MockProvider(),
        )

    def tearDown(self):
        main.service = self.original_service
        self.temp_dir.cleanup()

    def test_hint_is_recorded_only_on_the_submitted_teacher_turn(self):
        sid = main.create_session(main.CreateSessionRequest())["session"]["id"]
        reply = main.send_message(sid, main.TeacherMessageRequest(
            message="小哲，你怎麼判斷的？", provider="mock", hint_id="evidence",
        ))
        self.assertEqual(reply["events"][0]["metadata"]["hint_id"], "evidence")
        self.assertNotIn("hint_id", reply["events"][1]["metadata"])
        plain = main.send_message(sid, main.TeacherMessageRequest(message="再想想看。", provider="mock"))
        self.assertNotIn("hint_id", plain["events"][2]["metadata"])
        with self.assertRaises(ValueError):
            main.TeacherMessageRequest(message="你好", hint_id="unknown")

    def test_interactive_mode_allows_both_question_targets(self):
        sid = main.create_session(main.CreateSessionRequest())["session"]["id"]
        result = main.send_message(sid, main.TeacherMessageRequest(message="小安，密度是質量除以體積。", interaction="ask_teacher"))
        self.assertEqual(result["events"][-1]["metadata"]["interaction"], "ask_teacher")
        result = main.send_message(sid, main.TeacherMessageRequest(message="要看兩個量。", interaction="auto"))
        self.assertEqual(result["events"][-1]["speaker_id"], "active")
        result = main.send_message(sid, main.TeacherMessageRequest(message="小哲，想想重量。", interaction="ask_peer"))
        self.assertEqual(result["events"][-1]["metadata"]["interaction"], "peer_reply")
        self.assertEqual(len(result["events"]), 7)

    def test_explicit_ollama_error_preserves_classroom_and_does_not_use_mock(self):
        sid = main.create_session(main.CreateSessionRequest())["session"]["id"]
        request = main.TeacherMessageRequest(message="今天上哪個單元？", provider="ollama")
        with patch.object(main.ollama, "reply", side_effect=RuntimeError("connection failed")):
            with self.assertRaises(HTTPException) as failure:
                main.send_message(sid, request)
        self.assertEqual(failure.exception.status_code, 503)
        self.assertEqual(main.get_session(sid)["events"], [])

    def test_gemini_is_available_without_ollama_and_can_switch_mid_lesson(self):
        sid = main.create_session(main.CreateSessionRequest())["session"]["id"]
        main.send_message(sid, main.TeacherMessageRequest(message="大家好！", provider="mock"))
        with patch.object(main.ollama, "installed_models", side_effect=RuntimeError), \
                patch.object(main.GeminiProvider, "__init__", return_value=None), \
                patch.object(main.GeminiProvider, "model", main.GeminiProvider.default_model, create=True), \
                patch.object(main.GeminiProvider, "_chat", return_value=("我覺得鐵塊比較重。", "neutral")):
            gemini = main.models()["gemini"]
            self.assertTrue(gemini["configured"])
            result = main.send_message(sid, main.TeacherMessageRequest(
                message="小安，鐵塊跟木塊哪個比較重？", provider="gemini", model=gemini["model"],
            ))
        meta = result["events"][-1]["metadata"]
        self.assertEqual(meta["provider"], "gemini")
        self.assertEqual(meta["model"], gemini["model"])
        self.assertFalse(meta["fallback_used"])

    def test_gemini_errors_keep_the_turn_uncommitted(self):
        sid = main.create_session(main.CreateSessionRequest())["session"]["id"]
        request = main.TeacherMessageRequest(message="小安，你聽過密度嗎？", provider="gemini")
        with patch.object(main.GeminiProvider, "__init__", side_effect=ValueError):
            self.assertFalse(main.models()["gemini"]["configured"])
            with self.assertRaises(HTTPException) as missing:
                main.send_message(sid, request)
        self.assertEqual(missing.exception.status_code, 503)
        with patch.object(main.GeminiProvider, "__init__", return_value=None), \
                patch.object(main.GeminiProvider, "_chat", side_effect=RuntimeError("HTTP 429")):
            with self.assertRaises(HTTPException) as limited:
                main.send_message(sid, request)
        self.assertEqual(limited.exception.status_code, 503)
        self.assertIn("65", limited.exception.detail)
        with self.assertRaises(HTTPException) as invalid:
            main.send_message(sid, main.TeacherMessageRequest(
                message=request.message, provider="gemini", model="unsupported",
            ))
        self.assertEqual(invalid.exception.status_code, 422)
        self.assertEqual(main.get_session(sid)["events"], [])

    def test_explicit_mock_is_identified_without_ollama_model_or_fallback(self):
        sid = main.create_session(main.CreateSessionRequest())["session"]["id"]
        reply = main.send_message(sid, main.TeacherMessageRequest(message="今天上哪個單元？", provider="mock"))
        meta = reply["events"][-1]["metadata"]
        self.assertEqual(meta["provider"], "mock")
        self.assertIsNone(meta["model"])
        self.assertFalse(meta["fallback_used"])

    def test_models_endpoint_lists_installed_models(self):
        installed = [
            {
                "name": "qwen2.5:7b",
                "size": 4683087332,
                "parameter_size": "7.6B",
                "quantization_level": "Q4_K_M",
            }
        ]
        with patch.object(main.ollama, "installed_models", return_value=installed):
            payload = main.models()

        self.assertTrue(payload["ollama_available"])
        self.assertEqual(payload["models"], installed)

    def test_message_rejects_a_model_that_is_not_installed(self):
        session = main.create_session(main.CreateSessionRequest())
        request = main.TeacherMessageRequest(message="小明，你哪裡不確定？", model="missing:7b")

        with patch.object(main.ollama, "installed_models", return_value=[]):
            with self.assertRaises(HTTPException) as raised:
                main.send_message(session["session"]["id"], request)

        self.assertEqual(raised.exception.status_code, 422)

    def test_message_accepts_an_installed_model_without_breaking_old_api(self):
        session = main.create_session(main.CreateSessionRequest())
        selected = main.TeacherMessageRequest(
            message="小明，你哪裡不確定？",
            model="qwen2.5:7b",
        )
        legacy = main.TeacherMessageRequest(message="小安，你想到什麼問題？")

        with patch.object(
            main.ollama,
            "installed_models",
            return_value=[{"name": "qwen2.5:7b"}],
        ), patch.object(main, "ResilientProvider", return_value=MockProvider()):
            selected_snapshot = main.send_message(session["session"]["id"], selected)
        legacy_snapshot = main.send_message(session["session"]["id"], legacy)

        self.assertEqual(len(selected_snapshot["events"]), 2)
        self.assertEqual(len(legacy_snapshot["events"]), 4)


if __name__ == "__main__":
    unittest.main()
