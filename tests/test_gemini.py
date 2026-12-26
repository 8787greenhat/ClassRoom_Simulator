import json
import tempfile
import unittest
from io import BytesIO
from urllib.error import HTTPError
from pathlib import Path
from unittest.mock import MagicMock, patch

from classroom_simulator.evaluation import SCENARIOS, evaluate_provider
from classroom_simulator.llm import GeminiProvider


class GeminiEvaluationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        rate_file = patch.object(GeminiProvider, "rate_file", Path(temporary.name) / "pace")
        rate_file.start()
        self.addCleanup(rate_file.stop)

    def test_shared_rate_limit_includes_retries_and_provider_instances(self):
        clock = [1000.0]
        def sleep(seconds):
            clock[0] += seconds

        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps({
            "candidates": [{"content": {"parts": [{"text": '{"response":"我不確定。"}'}]}}],
        }).encode()
        error = HTTPError("https://example.invalid", 429, "rate limit", {"Retry-After": "90"}, BytesIO(b"{}"))
        with (
            patch("time.time", side_effect=lambda: clock[0]),
            patch("time.sleep", side_effect=sleep),
            patch("classroom_simulator.llm.urllib.request.urlopen", side_effect=[response, error, response, response]),
        ):
            a = GeminiProvider(api_key="test")
            b = GeminiProvider(api_key="test")
            messages = [{"role": "system", "content": "test"}, {"role": "user", "content": "test"}]
            a._chat(messages)
            with self.assertRaisesRegex(RuntimeError, "429"):
                b._chat(messages)
            self.assertEqual(clock[0], 1020)
            a._chat(messages)
            self.assertEqual(clock[0], 1110)
            b._chat(messages)
            self.assertEqual(clock[0], 1130)

    def test_key_can_be_read_from_project_dotenv(self):
        with (
            patch.dict("os.environ", {"GEMINI_API_KEY": ""}),
            patch.object(Path, "is_file", return_value=True),
            patch.object(Path, "read_text", return_value='GEMINI_API_KEY="unit-test"\n') as read,
        ):
            provider = GeminiProvider()

        self.assertEqual(provider._api_key, "unit-test")
        read.assert_called_once_with(encoding="utf-8-sig")

    def test_gemini_uses_shared_prompt_and_records_model_source(self):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps({
            "candidates": [{"content": {"parts": [{"text": json.dumps({
                "response": "老師，那生活中還有哪些東西可以拿來比較密度？",
                "emotion": "curious",
            })}]}}],
        }).encode()
        with patch("classroom_simulator.llm.urllib.request.urlopen", return_value=response) as send:
            report = evaluate_provider(GeminiProvider(api_key="unit-test"), SCENARIOS[:1])

        request = send.call_args.args[0]
        self.assertIn("/models/gemini-3.5-flash-lite:generateContent", request.full_url)
        self.assertEqual(request.get_header("X-goog-api-key"), "unit-test")
        self.assertIn("密度", json.loads(request.data)["systemInstruction"]["parts"][0]["text"])
        self.assertEqual(report["provider_config"]["model"], "gemini-3.5-flash-lite")
        self.assertEqual(report["source_usage"], {"raw_gemini": 1})
        self.assertIn("delivered", report["results"][0]["human_review"])
