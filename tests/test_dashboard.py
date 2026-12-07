import unittest
from datetime import datetime, timezone

import pandas as pd

from dashboard import latency_summary, select_run_data
from dashboard_docker import append_stats_samples, parse_docker_stats, parse_run_ids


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

    def test_docker_stats_only_includes_matching_pqc_run_containers(self):
        output = (
            "abc123|pqc-C1-run-1|12.50%|100MiB / 512MiB|19.53%|1kB / 2kB|0B / 0B\n"
            "def456|unrelated-container|0.00%|5MiB / 1GiB|0.49%|0B / 0B|0B / 0B\n"
            "ghi789|pqc-C0-other-run|1.00%|10MiB / 1GiB|1.00%|0B / 0B|0B / 0B\n"
        )

        result = parse_docker_stats(output, {"run-1"})

        self.assertEqual([container["Container"] for container in result], ["pqc-C1-run-1"])
        self.assertEqual(result[0]["CPU"], "12.50%")

    def test_run_ids_are_extracted_from_profile_driver_log_lines(self):
        log = "== sweep 1/2, run_id 20261207T200000Z-r1, profile order: C2 C0\n"

        self.assertEqual(parse_run_ids(log), {"20261207T200000Z-r1"})

    def test_stats_samples_convert_percentages_for_live_charts(self):
        samples = append_stats_samples(
            [],
            [{"Container": "pqc-C1-run", "CPU": "12.50%", "Memory %": "19.53%"}],
            datetime(2026, 12, 7, tzinfo=timezone.utc),
        )

        self.assertEqual(samples[0]["CPU %"], 12.5)
        self.assertEqual(samples[0]["Memory %"], 19.53)


if __name__ == "__main__":
    unittest.main()
