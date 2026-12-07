from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from analysis.summarize import select_runs
from dashboard_docker import (
    LIVE_THROUGHPUT_PATH,
    LIVE_TRIALS_PATH,
    render_live_docker_panel,
)


ROOT = Path(__file__).resolve().parent
DATASETS = {
    "Primary experimental results": (
        ROOT / "results" / "filtered" / "trials.csv",
        ROOT / "results" / "filtered" / "throughput.csv",
    ),
    "All recorded runs": (
        ROOT / "results" / "trials.csv",
        ROOT / "results" / "throughput.csv",
    ),
    "Synthetic example data": (
        ROOT / "examples" / "trials.csv",
        ROOT / "examples" / "throughput.csv",
    ),
    "Dashboard-launched runs": (LIVE_TRIALS_PATH, LIVE_THROUGHPUT_PATH),
}
PROFILE_ORDER = ("C0", "C1", "C2", "C3")
EMPTY_TRIAL_COLUMNS = [
    "run_id",
    "timestamp_utc",
    "profile",
    "algorithm",
    "operation",
    "latency_ms",
    "success",
]
EMPTY_BATCH_COLUMNS = [
    "run_id",
    "timestamp_utc",
    "profile",
    "algorithm",
    "operation",
    "throughput_ops_s",
    "success",
]


@st.cache_data(show_spinner=False)
def load_csv(path: str, modified_ns: int) -> pd.DataFrame:
    return pd.read_csv(path)


def select_run_data(
    trials: pd.DataFrame,
    batches: pd.DataFrame,
    selection: str,
    run_id: str | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    if selection == "Pool all runs":
        return trials.copy(), batches.copy()
    if selection == "Choose one run":
        if not run_id:
            return trials.iloc[0:0].copy(), batches.iloc[0:0].copy()
        return (
            trials.loc[trials["run_id"].eq(run_id)].copy(),
            batches.loc[batches["run_id"].eq(run_id)].copy(),
        )

    return (
        pd.DataFrame(select_runs(trials.to_dict("records")), columns=trials.columns),
        pd.DataFrame(select_runs(batches.to_dict("records")), columns=batches.columns),
    )


def latency_summary(trials: pd.DataFrame) -> pd.DataFrame:
    columns = ["algorithm", "operation", "profile", "n_success", "median_ms", "q1_ms", "q3_ms", "p95_ms"]
    successful = trials.loc[
        trials["success"].eq(1) & trials["latency_ms"].notna(),
        ["algorithm", "operation", "profile", "latency_ms"],
    ]
    if successful.empty:
        return pd.DataFrame(columns=columns)

    summary = (
        successful.groupby(["algorithm", "operation", "profile"], as_index=False)["latency_ms"]
        .agg(
            n_success="count",
            median_ms="median",
            q1_ms=lambda values: values.quantile(0.25),
            q3_ms=lambda values: values.quantile(0.75),
            p95_ms=lambda values: values.quantile(0.95),
        )
    )
    return summary[columns]


def throughput_summary(batches: pd.DataFrame) -> pd.DataFrame:
    columns = ["algorithm", "operation", "profile", "n_success", "median_ops_s"]
    successful = batches.loc[
        batches["success"].eq(1) & batches["throughput_ops_s"].notna(),
        ["algorithm", "operation", "profile", "throughput_ops_s"],
    ]
    if successful.empty:
        return pd.DataFrame(columns=columns)

    summary = (
        successful.groupby(["algorithm", "operation", "profile"], as_index=False)["throughput_ops_s"]
        .agg(n_success="count", median_ops_s="median")
    )
    return summary[columns]


def failure_summary(records: pd.DataFrame) -> pd.DataFrame:
    columns = ["algorithm", "operation", "profile", "attempted", "succeeded", "failure_rate_pct"]
    if records.empty:
        return pd.DataFrame(columns=columns)

    summary = (
        records.groupby(["algorithm", "operation", "profile"], as_index=False)["success"]
        .agg(attempted="size", succeeded="sum")
    )
    summary["failure_rate_pct"] = (
        (1 - summary["succeeded"] / summary["attempted"]) * 100
    )
    return summary[columns]


def chart_matrix(summary: pd.DataFrame, value: str) -> pd.DataFrame:
    if summary.empty:
        return pd.DataFrame()
    pivot = summary.pivot(index="profile", columns="algorithm", values=value)
    ordered = [profile for profile in PROFILE_ORDER if profile in pivot.index]
    ordered.extend(profile for profile in pivot.index if profile not in PROFILE_ORDER)
    return pivot.reindex(ordered)


def filter_rows(
    records: pd.DataFrame,
    profiles: list[str],
    algorithms: list[str],
    operation: str,
) -> pd.DataFrame:
    selected = records.loc[
        records["profile"].isin(profiles) & records["algorithm"].isin(algorithms)
    ]
    if operation != "All operations":
        selected = selected.loc[selected["operation"].eq(operation)]
    return selected.copy()


def _read_dataset(path: Path) -> pd.DataFrame:
    return load_csv(str(path), path.stat().st_mtime_ns)


def _require_columns(frame: pd.DataFrame, path: Path, columns: set[str]) -> None:
    missing = sorted(columns - set(frame.columns))
    if missing:
        st.error(f"{path.name} is missing required columns: {', '.join(missing)}")
        st.stop()


def main() -> None:
    st.set_page_config(page_title="PQC Benchmark Dashboard", page_icon="🔐", layout="wide")
    st.title("Post-Quantum Cryptography Benchmark")
    st.caption(
        "Explore latency, throughput, and reliability across Docker resource profiles "
        "for post-quantum and classical algorithms."
    )
    render_live_docker_panel(ROOT)

    with st.sidebar:
        st.header("Dataset")
        dataset_name = st.selectbox("Results source", list(DATASETS))
        trials_path, batches_path = DATASETS[dataset_name]
        if dataset_name == "Dashboard-launched runs":
            try:
                all_trials = (
                    _read_dataset(trials_path)
                    if trials_path.is_file()
                    else pd.DataFrame(columns=EMPTY_TRIAL_COLUMNS)
                )
                all_batches = (
                    _read_dataset(batches_path)
                    if batches_path.is_file()
                    else pd.DataFrame(columns=EMPTY_BATCH_COLUMNS)
                )
            except (OSError, pd.errors.EmptyDataError, pd.errors.ParserError) as exc:
                st.error(f"Could not load live result data: {exc}")
                st.stop()
            if not trials_path.is_file() and not batches_path.is_file():
                st.info("No dashboard-launched result rows yet.")
        elif not trials_path.is_file() or not batches_path.is_file():
            st.error(f"Could not find both CSV files for {dataset_name}.")
            st.stop()
        else:
            try:
                all_trials = _read_dataset(trials_path)
                all_batches = _read_dataset(batches_path)
            except (OSError, pd.errors.EmptyDataError, pd.errors.ParserError) as exc:
                st.error(f"Could not load the selected CSV data: {exc}")
                st.stop()

        _require_columns(
            all_trials,
            trials_path,
            {"run_id", "timestamp_utc", "profile", "algorithm", "operation", "latency_ms", "success"},
        )
        _require_columns(
            all_batches,
            batches_path,
            {
                "run_id",
                "timestamp_utc",
                "profile",
                "algorithm",
                "operation",
                "throughput_ops_s",
                "success",
            },
        )

        run_selection = st.selectbox(
            "Run selection",
            ["Latest run per profile", "Pool all runs", "Choose one run"],
            help="The default matches the analysis module: use only the latest run for each profile.",
        )
        run_ids = sorted(
            set(all_trials["run_id"].dropna().astype(str))
            | set(all_batches["run_id"].dropna().astype(str))
        )
        chosen_run = None
        if run_selection == "Choose one run":
            if not run_ids:
                st.warning("No run IDs are available in this dataset.")
            else:
                chosen_run = st.selectbox("Run ID", run_ids)

    trials, batches = select_run_data(all_trials, all_batches, run_selection, chosen_run)
    with st.sidebar:
        profile_options = sorted(
            set(trials["profile"].dropna().astype(str))
            | set(batches["profile"].dropna().astype(str)),
            key=lambda profile: (
                PROFILE_ORDER.index(profile) if profile in PROFILE_ORDER else len(PROFILE_ORDER),
                profile,
            ),
        )
        selected_profiles = st.multiselect("Resource profiles", profile_options, default=profile_options)
        algorithm_options = sorted(
            set(trials["algorithm"].dropna().astype(str))
            | set(batches["algorithm"].dropna().astype(str))
        )
        selected_algorithms = st.multiselect(
            "Algorithms", algorithm_options, default=algorithm_options
        )
        operation_options = sorted(
            set(trials["operation"].dropna().astype(str))
            | set(batches["operation"].dropna().astype(str))
        )
        selected_operation = st.selectbox(
            "Operation", ["All operations", *operation_options]
        )

    trials = filter_rows(trials, selected_profiles, selected_algorithms, selected_operation)
    batches = filter_rows(batches, selected_profiles, selected_algorithms, selected_operation)
    successful_trials = trials.loc[trials["success"].eq(1)]
    successful_batches = batches.loc[batches["success"].eq(1)]
    median_latency = successful_trials["latency_ms"].median()
    median_throughput = successful_batches["throughput_ops_s"].median()
    failure_rate = (
        100 * (1 - trials["success"].mean()) if not trials.empty else None
    )

    if dataset_name == "Synthetic example data":
        st.info("This dataset is synthetic and is intended only to demonstrate the dashboard.")
    st.caption(f"Source: `{trials_path.relative_to(ROOT)}` and `{batches_path.relative_to(ROOT)}`")

    overview, latency_tab, throughput_tab, reliability_tab, data_tab = st.tabs(
        ["Overview", "Latency", "Throughput", "Reliability", "Data"]
    )

    with overview:
        metric_columns = st.columns(4)
        metric_columns[0].metric("Algorithms", trials["algorithm"].nunique())
        metric_columns[1].metric("Latency trials", f"{len(trials):,}")
        metric_columns[2].metric(
            "Median latency",
            f"{median_latency:.4g} ms" if pd.notna(median_latency) else "N/A",
        )
        metric_columns[3].metric(
            "Trial failure rate",
            f"{failure_rate:.2f}%" if failure_rate is not None else "N/A",
        )
        st.subheader("Latency across resource profiles")
        latency_by_algorithm = latency_summary(trials)
        latency_chart = successful_trials.groupby(
            ["algorithm", "profile"], as_index=False
        )["latency_ms"].median()
        matrix = chart_matrix(latency_chart, "latency_ms")
        if matrix.empty:
            st.info("No successful latency measurements match the selected filters.")
        else:
            st.line_chart(
                matrix,
                x_label="Resource profile",
                y_label="Median latency (ms)",
                width="stretch",
            )
        st.caption("The overview chart pools successful rows across the selected operations.")
        st.caption(
            f"Median throughput for the same selection: "
            f"{median_throughput:.4g} operations/s."
            if pd.notna(median_throughput)
            else "No successful throughput batches match the selected filters."
        )

    with latency_tab:
        st.subheader("Latency summary")
        st.caption("Successful trials only; quartiles and p95 are calculated from the selected raw rows.")
        st.caption("The chart pools successful rows across the selected operations.")
        latency_by_operation = latency_summary(trials)
        latency_chart = successful_trials.groupby(
            ["algorithm", "profile"], as_index=False
        )["latency_ms"].median()
        matrix = chart_matrix(latency_chart, "latency_ms")
        if matrix.empty:
            st.info("No successful latency measurements match the selected filters.")
        else:
            st.line_chart(
                matrix,
                x_label="Resource profile",
                y_label="Median latency (ms)",
                width="stretch",
            )
            st.dataframe(
                latency_by_operation.sort_values(["operation", "algorithm", "profile"]),
                width="stretch",
                hide_index=True,
            )

    with throughput_tab:
        st.subheader("Throughput summary")
        st.caption("Successful batches only; throughput is shown in operations per second.")
        st.caption("The chart pools successful batches across the selected operations.")
        throughput_by_operation = throughput_summary(batches)
        throughput_chart = successful_batches.groupby(
            ["algorithm", "profile"], as_index=False
        )["throughput_ops_s"].median()
        matrix = chart_matrix(throughput_chart, "throughput_ops_s")
        if matrix.empty:
            st.info("No successful throughput batches match the selected filters.")
        else:
            st.bar_chart(
                matrix,
                x_label="Resource profile",
                y_label="Median operations/s",
                width="stretch",
            )
            st.dataframe(
                throughput_by_operation.sort_values(["operation", "algorithm", "profile"]),
                width="stretch",
                hide_index=True,
            )

    with reliability_tab:
        st.subheader("Failed trials")
        trial_failures = failure_summary(trials)
        trial_chart = trials.groupby(
            ["algorithm", "profile"], as_index=False
        )["success"].mean()
        trial_chart["failure_rate_pct"] = (1 - trial_chart["success"]) * 100
        matrix = chart_matrix(trial_chart, "failure_rate_pct")
        if matrix.empty:
            st.info("No latency trial records match the selected filters.")
        else:
            st.bar_chart(matrix, x_label="Resource profile", y_label="Failed trials (%)", width="stretch")
            st.dataframe(
                trial_failures.sort_values(["operation", "algorithm", "profile"]),
                width="stretch",
                hide_index=True,
            )
        st.subheader("Failed throughput batches")
        batch_failures = failure_summary(batches)
        st.dataframe(
            batch_failures.sort_values(["operation", "algorithm", "profile"])
            if not batch_failures.empty
            else batch_failures,
            width="stretch",
            hide_index=True,
        )

    with data_tab:
        st.subheader("Filtered benchmark records")
        download_columns = st.columns(2)
        download_columns[0].download_button(
            "Download latency trials",
            trials.to_csv(index=False).encode("utf-8"),
            file_name="filtered_trials.csv",
            mime="text/csv",
        )
        download_columns[1].download_button(
            "Download throughput batches",
            batches.to_csv(index=False).encode("utf-8"),
            file_name="filtered_throughput.csv",
            mime="text/csv",
        )
        st.markdown("**Latency trials**")
        st.dataframe(trials, width="stretch", hide_index=True, height=360)
        st.markdown("**Throughput batches**")
        st.dataframe(batches, width="stretch", hide_index=True, height=360)

    st.caption(
        "Resource profiles are Docker-simulated constraints; results are not direct measurements "
        "on physical IoT hardware."
    )


if __name__ == "__main__":
    main()
