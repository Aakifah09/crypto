import unittest

import pandas as pd

from dashboard import latency_summary, select_run_data


class DashboardDataTests(unittest.TestCase):
    def test_latest_run_selection_keeps_latest_run_for_each_profile(self):
        trials = pd.DataFrame(
            [
                {"run_id": "old-c0", "timestamp_utc": "2026-01-01", "profile": "C0"},
                {"run_id": "new-c0", "timestamp_utc": "2026-01-02", "profile": "C0"},
                {"run_id": "only-c1", "timestamp_utc": "2026-01-01", "profile": "C1"},
            ]
        )
        batches = pd.DataFrame(
            [
                {"run_id": "old-c0", "timestamp_utc": "2026-01-01", "profile": "C0"},
                {"run_id": "new-c0", "timestamp_utc": "2026-01-02", "profile": "C0"},
                {"run_id": "only-c1", "timestamp_utc": "2026-01-01", "profile": "C1"},
            ]
        )

        selected_trials, selected_batches = select_run_data(
            trials, batches, "Latest run per profile"
        )

        self.assertEqual(set(selected_trials["run_id"]), {"new-c0", "only-c1"})
        self.assertEqual(set(selected_batches["run_id"]), {"new-c0", "only-c1"})

    def test_latency_summary_uses_successful_trials_only(self):
        trials = pd.DataFrame(
            [
                {
                    "algorithm": "ML-KEM-512",
                    "operation": "keygen",
                    "profile": "C0",
                    "latency_ms": 1.0,
                    "success": 1,
                },
                {
                    "algorithm": "ML-KEM-512",
                    "operation": "keygen",
                    "profile": "C0",
                    "latency_ms": 3.0,
                    "success": 1,
                },
                {
                    "algorithm": "ML-KEM-512",
                    "operation": "keygen",
                    "profile": "C0",
                    "latency_ms": 100.0,
                    "success": 0,
                },
            ]
        )

        result = latency_summary(trials).iloc[0]

        self.assertEqual(result["n_success"], 2)
        self.assertEqual(result["median_ms"], 2.0)
        self.assertEqual(result["p95_ms"], 2.9)


if __name__ == "__main__":
    unittest.main()
