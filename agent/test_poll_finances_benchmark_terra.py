import contextlib
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import poll_finances_benchmark_terra as poller


class FinancePollerTests(unittest.TestCase):
    def run_poller(self, directory, snapshots, use_cost_file=True):
        output = Path(directory) / "finances.csv"
        cost_file = Path(directory) / "costs.json"

        class Client:
            date = None
            companies = {1: {"name": "Test", "money": 1000, "loan": 100}}

            def __init__(self, **_kwargs):
                self.calls = 0

            def connect(self):
                pass

            def _poll(self, _timeout):
                self.date = {"raw": 0 if self.calls == 0 else 31}
                snapshot = snapshots[self.calls]
                if snapshot is not None:
                    cost_file.write_text(json.dumps(snapshot))
                self.calls += 1

            def close(self):
                pass

        stderr = io.StringIO()
        with patch.object(poller, "C", Client), patch.object(poller.time, "sleep"), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
            poller.poll_finances_and_costs(
                output_file=output,
                model_cost_file=cost_file if use_cost_file else None,
                end_condition_callback=lambda _year, month: month == len(snapshots),
            )
        with output.open(newline="") as f:
            csv_rows = list(csv.DictReader(f))
        json_rows = json.loads(output.with_suffix(".json").read_text())
        return csv_rows, json_rows, stderr.getvalue()

    def test_exact_and_estimated_cumulative_values_are_preserved(self):
        exact = {
            "prompt_tokens": 2000, "completion_tokens": 100, "cached_tokens": 1000,
            "cache_write_tokens": 500, "known_cache_write_tokens": 500,
            "usd": 0.001675, "usd_lower": 0.001675, "usd_upper": 0.001675,
            "cost_is_estimate": False, "estimated_requests": 0,
        }
        estimated = {
            "prompt_tokens": 5289, "completion_tokens": 174, "cached_tokens": 4200,
            "cache_write_tokens": None, "known_cache_write_tokens": 500,
            "usd": 0.00231625, "usd_lower": 0.002294, "usd_upper": 0.00231625,
            "cost_is_estimate": True, "estimated_requests": 1,
        }
        with tempfile.TemporaryDirectory() as directory:
            csv_rows, rows, stderr = self.run_poller(directory, [exact, estimated])

        self.assertEqual(stderr, "")
        for row, source in zip(rows, [exact, estimated]):
            for output, key in {
                "model_prompt_tokens": "prompt_tokens",
                "model_completion_tokens": "completion_tokens",
                "model_cached_tokens": "cached_tokens",
                "model_cache_write_tokens": "cache_write_tokens",
                "model_known_cache_write_tokens": "known_cache_write_tokens",
                "model_cost_usd": "usd",
                "model_cost_lower_usd": "usd_lower",
                "model_cost_upper_usd": "usd_upper",
                "model_cost_is_estimate": "cost_is_estimate",
                "model_estimated_requests": "estimated_requests",
            }.items():
                self.assertEqual(row[output], source[key])
            self.assertEqual(row["value"], 900)
        self.assertEqual(csv_rows[0]["model_cache_write_tokens"], "500")
        self.assertEqual(csv_rows[1]["model_cache_write_tokens"], "")
        self.assertEqual(float(csv_rows[1]["model_cost_lower_usd"]), 0.002294)
        self.assertEqual(float(csv_rows[1]["model_cost_upper_usd"]), 0.00231625)
        self.assertEqual(csv_rows[1]["model_cost_is_estimate"], "True")
        self.assertEqual(csv_rows[1]["model_estimated_requests"], "1")

    def test_missing_cost_file_is_unknown_not_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            csv_rows, rows, stderr = self.run_poller(directory, [None])
        self.assertIn("cannot read model costs", stderr)
        for key in ("model_prompt_tokens", "model_cache_write_tokens", "model_cost_usd",
                    "model_cost_is_estimate", "model_estimated_requests"):
            self.assertIsNone(rows[0][key])
            self.assertEqual(csv_rows[0][key], "")

    def test_invalid_and_unconfigured_cost_files_are_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            invalid = Path(directory) / "invalid.json"
            for content in ("{", "[]"):
                invalid.write_text(content)
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr):
                    self.assertEqual(poller.read_model_costs(invalid), {})
                self.assertIn("cannot read model costs", stderr.getvalue())
            _, rows, stderr = self.run_poller(directory, [None], use_cost_file=False)
        self.assertIsNone(rows[0]["model_cost_usd"])
        self.assertIn("no model cost file specified", stderr)


if __name__ == "__main__":
    unittest.main()
