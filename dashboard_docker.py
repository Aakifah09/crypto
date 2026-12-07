from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st


PROFILE_ORDER = ("C0", "C1", "C2", "C3")
LIVE_RESULTS_DIR = Path(__file__).resolve().parent / "results" / "dashboard_runs"
LIVE_TRIALS_PATH = LIVE_RESULTS_DIR / "trials.csv"
LIVE_THROUGHPUT_PATH = LIVE_RESULTS_DIR / "throughput.csv"
STATS_FORMAT = "{{.ID}}|{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}|{{.MemPerc}}|{{.NetIO}}|{{.BlockIO}}"


def parse_run_ids(log_text: str) -> set[str]:
    return set(re.findall(r"\brun_id ([A-Za-z0-9_-]+)", log_text))


def parse_docker_stats(output: str, run_ids: set[str] | None = None) -> list[dict[str, str]]:
    containers = []
    for line in output.splitlines():
        fields = line.strip().split("|")
        if len(fields) != 7:
            raise ValueError(f"Unexpected docker stats output: {line!r}")
        container_id, name, cpu, memory, memory_percent, network_io, block_io = fields
        if not name.startswith("pqc-"):
            continue
        if run_ids and not any(name.endswith(f"-{run_id}") for run_id in run_ids):
            continue
        containers.append(
            {
                "Container": name,
                "ID": container_id,
                "CPU": cpu,
                "Memory": memory,
                "Memory %": memory_percent,
                "Network I/O": network_io,
                "Block I/O": block_io,
            }
        )
    return containers


def append_stats_samples(
    history: list[dict], containers: list[dict[str, str]], sampled_at: datetime
) -> list[dict]:
    samples = []
    for container in containers:
        try:
            cpu_percent = float(container["CPU"].rstrip("%"))
            memory_percent = float(container["Memory %"].rstrip("%"))
        except ValueError as exc:
            raise ValueError(f"Invalid CPU or memory percentage for {container['Container']}.") from exc
        samples.append(
            {
                "Sample time": sampled_at,
                "Container": container["Container"],
                "CPU %": cpu_percent,
                "Memory %": memory_percent,
            }
        )
    return (history + samples)[-600:]


def read_log_chunk(path: Path, offset: int) -> tuple[str, int]:
    if not path.exists():
        return "", offset
    with path.open("rb") as log_file:
        log_file.seek(offset)
        content = log_file.read()
        return content.decode("utf-8", errors="replace"), log_file.tell()


def start_logged_process(
    command: list[str], working_directory: Path, log_prefix: str
) -> tuple[subprocess.Popen[bytes], Path]:
    log_path = Path(tempfile.gettempdir()) / f"{log_prefix}-{uuid.uuid4().hex}.log"
    with log_path.open("wb") as log_file:
        process = subprocess.Popen(
            command,
            cwd=working_directory,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
    return process, log_path


def stop_dashboard_run(
    process: subprocess.Popen[bytes] | None, run_ids: set[str]
) -> tuple[list[str], list[str]]:
    errors = []
    stopped = []
    if process is not None and process.poll() is None:
        try:
            process.terminate()
        except OSError as exc:
            errors.append(f"Could not stop the benchmark launcher: {exc}")
        else:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    errors.append("Benchmark launcher did not exit after being killed.")

    if not run_ids:
        return stopped, ["No run ID was captured yet; Docker containers were not stopped."]

    try:
        running = subprocess.run(
            ["docker", "ps", "--format", "{{.Names}}"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return stopped, [f"Could not list Docker containers: {exc}"]
    if running.returncode:
        return stopped, [running.stderr.strip() or "docker ps failed."]

    expected_names = {
        f"pqc-{profile}-{run_id}" for profile in PROFILE_ORDER for run_id in run_ids
    }
    for name in set(running.stdout.splitlines()) & expected_names:
        try:
            result = subprocess.run(
                ["docker", "stop", "--time", "5", name],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            errors.append(f"Could not stop {name}: {exc}")
            continue
        if result.returncode:
            errors.append(f"Could not stop {name}: {result.stderr.strip()}")
        else:
            stopped.append(name)
    return stopped, errors


def _read_live_csv(path: Path) -> pd.DataFrame:
    if not path.is_file():
        return pd.DataFrame()
    try:
        return pd.read_csv(path)
    except pd.errors.EmptyDataError:
        return pd.DataFrame()


def _read_log_tail(path: Path, line_count: int = 20) -> list[str]:
    if not path.is_file():
        return []
    with path.open("rb") as log_file:
        log_file.seek(0, 2)
        file_size = log_file.tell()
        log_file.seek(max(0, file_size - 32768))
        return log_file.read().decode("utf-8", errors="replace").splitlines()[-line_count:]


def _docker_command(args: list[str], timeout: int = 5) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


@st.fragment(run_every="2s")
def render_live_docker_panel(root: Path) -> None:
    st.header("Live Docker benchmark")
    st.caption("Refreshes Docker status, container resource use, logs, and recorded rows every 2 seconds.")

    try:
        docker_status = _docker_command(["info", "--format", "{{.ServerVersion}}"])
    except FileNotFoundError:
        docker_status = None
        docker_error = "Docker CLI not found. Install Docker Desktop and make sure `docker` is on PATH."
    except subprocess.TimeoutExpired:
        docker_status = None
        docker_error = "Docker did not respond. Check that Docker Desktop is running."
    else:
        docker_error = (
            docker_status.stderr.strip()
            if docker_status.returncode
            else ""
        )

    docker_ready = docker_status is not None and docker_status.returncode == 0
    if docker_ready:
        st.success(f"Docker Engine is ready (server {docker_status.stdout.strip()}).")
    else:
        st.warning(docker_error or "Docker Engine is unavailable.")
        st.info(
            "Live Docker controls are unavailable, but the saved CSV dashboards below still work. "
            "The primary pre-recorded results are selected by default."
        )

    run_process = st.session_state.get("dashboard_run_process")
    build_process = st.session_state.get("dashboard_build_process")
    run_active = run_process is not None and run_process.poll() is None
    build_active = build_process is not None and build_process.poll() is None
    run_log_value = st.session_state.get("dashboard_run_log")
    run_ids = st.session_state.get("dashboard_run_ids", set())
    if run_log_value:
        run_log_path = Path(run_log_value)
        try:
            new_log_text, offset = read_log_chunk(
                run_log_path, st.session_state.get("dashboard_run_log_offset", 0)
            )
        except OSError as exc:
            st.error(f"Could not read benchmark log: {exc}")
        else:
            st.session_state["dashboard_run_log_offset"] = offset
            run_ids.update(parse_run_ids(new_log_text))
            st.session_state["dashboard_run_ids"] = run_ids
            log_tail = st.session_state.get("dashboard_run_log_tail", [])
            log_tail.extend(new_log_text.splitlines())
            st.session_state["dashboard_run_log_tail"] = log_tail[-20:]

    image_available = False
    if docker_ready:
        try:
            image_result = _docker_command(
                ["image", "inspect", "--format", "{{.Id}}", "pqc-benchmark"]
            )
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            st.warning(f"Could not check the benchmark image: {exc}")
        else:
            image_available = image_result.returncode == 0

    with st.expander("Launch controls", expanded=True):
        selected_profiles = st.multiselect(
            "Profiles to run",
            PROFILE_ORDER,
            default=list(PROFILE_ORDER),
            key="dashboard_profiles_to_run",
        )
        repeat = st.number_input(
            "Full sweep repeats",
            min_value=1,
            max_value=10,
            value=1,
            step=1,
            key="dashboard_sweep_repeats",
        )
        build_column, run_column, stop_column = st.columns(3)
        with build_column:
            if st.button(
                "Build / rebuild image",
                disabled=not docker_ready or run_active or build_active,
                key="dashboard_build_image",
            ):
                try:
                    build_process, build_log = start_logged_process(
                        ["docker", "build", "-t", "pqc-benchmark", "."],
                        root,
                        "pqc-dashboard-build",
                    )
                except OSError as exc:
                    st.error(f"Could not start Docker image build: {exc}")
                else:
                    st.session_state["dashboard_build_process"] = build_process
                    st.session_state["dashboard_build_log"] = str(build_log)
                    build_active = True
        with run_column:
            if st.button(
                "Start benchmark",
                disabled=(
                    not docker_ready
                    or not image_available
                    or run_active
                    or build_active
                    or not selected_profiles
                ),
                key="dashboard_start_run",
            ):
                try:
                    LIVE_RESULTS_DIR.mkdir(parents=True, exist_ok=True)
                    command = [
                        sys.executable,
                        "-u",
                        str(root / "scripts" / "run_profiles.py"),
                        "--image",
                        "pqc-benchmark",
                        "--profiles",
                        ",".join(selected_profiles),
                        "--results",
                        str(root / "results"),
                        "--output-dir",
                        "results/dashboard_runs",
                        "--repeat",
                        str(repeat),
                    ]
                    run_process, run_log = start_logged_process(
                        command, root, "pqc-dashboard-run"
                    )
                except OSError as exc:
                    st.error(f"Could not start benchmark runner: {exc}")
                else:
                    st.session_state["dashboard_run_process"] = run_process
                    st.session_state["dashboard_run_log"] = str(run_log)
                    st.session_state["dashboard_run_log_offset"] = 0
                    st.session_state["dashboard_run_log_tail"] = []
                    st.session_state["dashboard_run_ids"] = set()
                    st.session_state["dashboard_run_stopping"] = False
                    st.session_state["dashboard_docker_stats_history"] = []
                    run_ids = set()
                    run_active = True
        with stop_column:
            if st.button(
                "Stop dashboard run",
                disabled=not run_active or not run_ids,
                key="dashboard_stop_run",
            ):
                st.session_state["dashboard_run_stopping"] = True
                stopped, errors = stop_dashboard_run(
                    run_process,
                    st.session_state.get("dashboard_run_ids", set()),
                )
                if stopped:
                    st.info(f"Stopped container(s): {', '.join(stopped)}")
                for error in errors:
                    st.error(error)

        if not image_available and docker_ready:
            st.info("Build the `pqc-benchmark` image before starting a run.")

    if build_process is not None:
        build_code = build_process.poll()
        build_log = Path(st.session_state["dashboard_build_log"])
        if build_code is None:
            st.info("Docker image build is running.")
        elif build_code == 0:
            st.success("Docker image build completed.")
        else:
            st.error(f"Docker image build failed with exit code {build_code}.")
        build_lines = _read_log_tail(build_log)
        if build_lines:
            st.code("\n".join(build_lines), language="text")

    if docker_ready:
        containers = []
        try:
            stats_result = _docker_command(
                ["stats", "--no-stream", "--format", STATS_FORMAT], timeout=8
            )
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            st.error(f"Could not read Docker container stats: {exc}")
        else:
            if stats_result.returncode:
                st.error(stats_result.stderr.strip() or "docker stats failed.")
            else:
                try:
                    containers = parse_docker_stats(stats_result.stdout, run_ids)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.subheader("Running benchmark containers")
                    if containers:
                        st.dataframe(
                            pd.DataFrame(containers),
                            width="stretch",
                            hide_index=True,
                        )
                    else:
                        st.info("No matching PQC benchmark containers are currently running.")
                    try:
                        history = append_stats_samples(
                            st.session_state.get("dashboard_docker_stats_history", []),
                            containers,
                            datetime.now().astimezone(),
                        )
                    except ValueError as exc:
                        st.warning(str(exc))
                    else:
                        st.session_state["dashboard_docker_stats_history"] = history

        history = st.session_state.get("dashboard_docker_stats_history", [])
        if history:
            history_frame = pd.DataFrame(history)
            cpu_history = history_frame.pivot(
                index="Sample time", columns="Container", values="CPU %"
            )
            memory_history = history_frame.pivot(
                index="Sample time", columns="Container", values="Memory %"
            )
            cpu_column, memory_column = st.columns(2)
            with cpu_column:
                st.subheader("Live CPU")
                st.line_chart(
                    cpu_history,
                    x_label="Sample time",
                    y_label="CPU (%)",
                    width="stretch",
                )
            with memory_column:
                st.subheader("Live memory")
                st.line_chart(
                    memory_history,
                    x_label="Sample time",
                    y_label="Memory (%)",
                    width="stretch",
                )

    try:
        live_trials = _read_live_csv(LIVE_TRIALS_PATH)
        live_batches = _read_live_csv(LIVE_THROUGHPUT_PATH)
    except (OSError, pd.errors.ParserError) as exc:
        st.warning(f"Live result files are being updated; retrying shortly ({exc}).")
    else:
        current_trials = (
            live_trials.loc[live_trials["run_id"].isin(run_ids)]
            if run_ids and "run_id" in live_trials
            else live_trials.iloc[0:0]
        )
        current_batches = (
            live_batches.loc[live_batches["run_id"].isin(run_ids)]
            if run_ids and "run_id" in live_batches
            else live_batches.iloc[0:0]
        )
        trial_count = len(current_trials)
        batch_count = len(current_batches)
        success_rate = (
            100 * current_trials["success"].mean()
            if trial_count and "success" in current_trials
            else None
        )
        metric_columns = st.columns(3)
        metric_columns[0].metric("Current-run trials", f"{trial_count:,}")
        metric_columns[1].metric("Current-run batches", f"{batch_count:,}")
        metric_columns[2].metric(
            "Trial success rate",
            f"{success_rate:.1f}%" if success_rate is not None else "N/A",
        )
        if trial_count:
            visible_columns = [
                column
                for column in ("timestamp_utc", "profile", "algorithm", "operation", "latency_ms", "success")
                if column in current_trials
            ]
            st.dataframe(
                current_trials[visible_columns].tail(8),
                width="stretch",
                hide_index=True,
            )

    run_process = st.session_state.get("dashboard_run_process")
    run_code = run_process.poll() if run_process is not None else None
    if run_process is None:
        run_status = "Idle"
    elif run_code is None and st.session_state.get("dashboard_run_stopping"):
        run_status = "Stopping"
    elif run_code is None:
        run_status = "Running"
    elif st.session_state.get("dashboard_run_stopping"):
        run_status = "Stopped"
    elif run_code == 0:
        run_status = "Completed"
    else:
        run_status = f"Failed (exit {run_code})"
    st.metric("Dashboard run status", run_status)

    log_tail = st.session_state.get("dashboard_run_log_tail", [])
    if log_tail:
        st.subheader("Live benchmark log")
        st.code("\n".join(log_tail), language="text")
