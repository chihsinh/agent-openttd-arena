import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch


RUNNER = Path(__file__).with_name("benchmark_runner_terra.py")
STATE = {"date": "1950.07", "companies": [{"id": 0, "money": 100, "loan": 0, "value": 100}]}
RATES = {
    "AZURE_OPENAI_61_TERRA_PROMPT_USD_PER_M": "1",
    "AZURE_OPENAI_61_TERRA_CACHED_USD_PER_M": "0.05",
    "AZURE_OPENAI_61_TERRA_CACHE_WRITE_USD_PER_M": "1.25",
    "AZURE_OPENAI_61_TERRA_COMPLETION_USD_PER_M": "5",
    "AZURE_OPENAI_61_TERRA_LONG_PROMPT_USD_PER_M": "2",
    "AZURE_OPENAI_61_TERRA_LONG_CACHED_USD_PER_M": "0.1",
    "AZURE_OPENAI_61_TERRA_LONG_CACHE_WRITE_USD_PER_M": "2.5",
    "AZURE_OPENAI_61_TERRA_LONG_COMPLETION_USD_PER_M": "7.5",
    "AZURE_OPENAI_API_KEY": "test-key",
    "AZURE_OPENAI_ENDPOINT": "https://example.invalid",
    "AZURE_OPENAI_DEPLOYMENT": "terra-test",
}


def response(prompt_tokens, cached_tokens, cache_write_tokens, completion_tokens=100):
    details = SimpleNamespace(cached_tokens=cached_tokens, cache_write_tokens=cache_write_tokens)
    usage = SimpleNamespace(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        prompt_tokens_details=details,
        model_dump_json=lambda **_kwargs: "{}",
    )
    return SimpleNamespace(
        usage=usage, choices=[SimpleNamespace(message=SimpleNamespace(tool_calls=[], content=""))]
    )


class TerraRunnerTests(unittest.TestCase):
    def run_runner(self, responses, expect_error=False, rate_overrides=None):
        requests = []
        responses = iter(responses)

        def create(**kwargs):
            requests.append(kwargs)
            return next(responses)

        def open_url(*_args, **_kwargs):
            body = json.dumps({"result": {"content": [{"text": json.dumps(STATE)}]}})
            return io.BytesIO(body.encode())

        openai = ModuleType("openai")
        openai.OpenAI = lambda **_kwargs: SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create))
        )
        dotenv = ModuleType("dotenv")
        dotenv.load_dotenv = lambda: None
        old_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as directory:
            try:
                os.chdir(directory)
                rates = {**RATES, **(rate_overrides or {})}
                with patch.dict(os.environ, rates, clear=True), \
                     patch.dict("sys.modules", {"openai": openai, "dotenv": dotenv}), \
                     patch("urllib.request.urlopen", side_effect=open_url), \
                     patch("time.sleep", side_effect=[None, KeyboardInterrupt]), \
                     contextlib.redirect_stdout(io.StringIO()):
                    if expect_error:
                        with self.assertRaisesRegex(ValueError, "cache-write count"):
                            runpy.run_path(str(RUNNER))
                    else:
                        runpy.run_path(str(RUNNER))
                result_dir = next((Path(directory) / "benchmark/results").iterdir())
                report_path = result_dir / "benchmark.json"
                report = json.loads(report_path.read_text()) if report_path.exists() else None
                cost_path = result_dir / "model_costs.json"
                cost = json.loads(cost_path.read_text()) if cost_path.exists() else None
            finally:
                os.chdir(old_cwd)
        return requests, report, cost

    def test_short_and_long_requests_use_separate_rates(self):
        requests, report, cost = self.run_runner([
            response(272000, 100000, 100000),
            response(272001, 100000, 100000),
        ])
        self.assertNotIn("temperature", requests[0])
        self.assertEqual(requests[0]["reasoning_effort"], "none")
        self.assertEqual(requests[0]["model"], "terra-test")
        self.assertEqual(report["total_cache_write_tokens"], 200000)
        self.assertAlmostEqual(report["azure_cost_usd"], 0.2025 + 0.404752)
        self.assertAlmostEqual(report["cache_write_cost_usd"], 0.375)
        self.assertAlmostEqual(report["azure_cost_lower_usd"], report["azure_cost_usd"])
        self.assertEqual(report["estimated_requests"], 0)
        self.assertFalse(report["cost_is_estimate"])
        self.assertAlmostEqual(cost["usd"], report["azure_cost_usd"])

    def test_null_write_usage_uses_upper_estimate_and_records_range(self):
        requests, report, cost = self.run_runner([
            response(3289, 3200, None, completion_tokens=74),
            response(2000, 1000, 500),
        ])
        self.assertNotIn("prompt_cache_options", requests[0])
        self.assertIsNone(report["total_cache_write_tokens"])
        self.assertEqual(report["known_cache_write_tokens"], 500)
        self.assertEqual(report["estimated_requests"], 1)
        self.assertTrue(report["cost_is_estimate"])
        self.assertAlmostEqual(report["azure_cost_lower_usd"], 0.000619 + 0.001675)
        self.assertAlmostEqual(report["azure_cost_upper_usd"], 0.00064125 + 0.001675)
        self.assertAlmostEqual(report["azure_cost_usd"], report["azure_cost_upper_usd"])
        self.assertIsNone(cost["cache_write_tokens"])
        self.assertAlmostEqual(cost["usd"], report["azure_cost_upper_usd"])
        self.assertAlmostEqual(cost["usd_lower"], report["azure_cost_lower_usd"])
        self.assertTrue(cost["cost_is_estimate"])

    def test_upper_bound_handles_cache_write_rate_lower_than_input(self):
        _, report, _ = self.run_runner(
            [response(2000, 1000, None), response(2000, 1000, None)],
            rate_overrides={"AZURE_OPENAI_61_TERRA_CACHE_WRITE_USD_PER_M": "0.5"},
        )
        self.assertAlmostEqual(report["azure_cost_lower_usd"], 2 * 0.00105)
        self.assertAlmostEqual(report["azure_cost_upper_usd"], 2 * 0.00155)

    def test_missing_write_field_is_also_estimated(self):
        first = response(2000, 1000, None)
        del first.usage.prompt_tokens_details.cache_write_tokens
        _, report, _ = self.run_runner([first, response(2000, 1000, 0)])
        self.assertEqual(report["estimated_requests"], 1)
        self.assertIsNone(report["total_cache_write_tokens"])

    def test_invalid_write_usage_fails_without_final_report(self):
        _, report, cost = self.run_runner([response(2000, 1000, -1)], expect_error=True)
        self.assertIsNone(report)
        self.assertIsNone(cost)

    def test_tool_result_is_preserved_in_next_request(self):
        first = response(2000, 1000, 500)
        call = SimpleNamespace(
            id="call-1", function=SimpleNamespace(name="company_finances", arguments="{}")
        )
        first.choices[0].message = SimpleNamespace(
            tool_calls=[call],
            model_dump=lambda **_kwargs: {
                "role": "assistant",
                "tool_calls": [{"id": "call-1", "type": "function", "function": {
                    "name": "company_finances", "arguments": "{}",
                }}],
            },
        )
        requests, report, _ = self.run_runner([
            first, response(2000, 1000, 500), response(2000, 1000, 500),
        ])
        tool_messages = [message for message in requests[1]["messages"] if message["role"] == "tool"]
        self.assertEqual(tool_messages[0]["tool_call_id"], "call-1")
        self.assertEqual(json.loads(tool_messages[0]["content"]), STATE)
        self.assertEqual(report["total_cache_write_tokens"], 1500)


if __name__ == "__main__":
    unittest.main()
