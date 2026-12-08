"""GeoCAM Phase 2 run queue and per-step subprocess runner.

A single worker thread pulls run IDs off a queue and executes the pipeline
steps for each run as subprocesses.  Each subprocess runs the *existing*
pipeline CLI (never modified) through ``GEOCAM_PIPELINE_PYTHON`` with
``-u``, ``PYTHONUNBUFFERED=1`` and ``PYTHONIOENCODING=utf-8`` so output is
line-buffered and streamed to per-run log files in real time.

Cancellation kills the process tree via psutil (children first, then the
parent).  Startup recovery marks any run left ``running`` or ``pending`` as
``interrupted``.
"""

from __future__ import annotations

import os
import queue
import subprocess
import threading
from pathlib import Path

import psutil

from . import pipeline_config as pcfg
from .models import StepResult, utc_now
from .pipeline_config import PipelineConfig, pipeline_python
from .stage_adapter import StageScan, is_terminal_success, scan_stdout
from .store import RunStore
from .workspace import prepare_workspace, tree_fingerprint

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _default_step_timeout_s() -> float:
    try:
        return float(os.environ.get("GEOCAM_STEP_TIMEOUT_S", "900"))
    except ValueError:
        return 900.0


def _stream_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    # Make ``src`` importable so ``python -m src.audit.<entry>`` works regardless
    # of the caller's working directory.
    env["PYTHONPATH"] = str(_REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return env


class _StreamReader(threading.Thread):
    """Read lines from one subprocess stream and push them onto a queue."""

    def __init__(self, stream, line_queue: "queue.Queue[str | None]") -> None:
        super().__init__(daemon=True)
        self._stream = stream
        self._queue = line_queue

    def run(self) -> None:
        try:
            for line in iter(self._stream.readline, ""):
                self._queue.put(line)
        except (OSError, ValueError):
            pass
        finally:
            try:
                self._stream.close()
            except (OSError, ValueError):
                pass
            self._queue.put(None)


class RunQueue:
    """Single-worker-thread queue that executes one run at a time."""

    def __init__(
        self,
        store: RunStore,
        sites_root: str | Path,
        *,
        step_timeout_s: float | None = None,
        cache_root: str | Path | None = None,
    ) -> None:
        self.store = store
        self.sites_root = Path(sites_root).expanduser().resolve()
        self.step_timeout_s = step_timeout_s or _default_step_timeout_s()
        self.cache_root = Path(cache_root) if cache_root is not None else None
        self._queue: "queue.Queue[str]" = queue.Queue()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._processes: dict[str, subprocess.Popen[str]] = {}
        self._process_lock = threading.Lock()
        self._cancelled: set[str] = set()

    # -- lifecycle ----------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._worker, name="geocam-run-queue", daemon=True)
        self._thread.start()

    def shutdown(self, timeout: float = 5.0) -> None:
        self._stop.set()
        with self._process_lock:
            for proc in list(self._processes.values()):
                try:
                    proc.terminate()
                except OSError:
                    pass
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def enqueue(self, run_id: str) -> None:
        self._queue.put(run_id)

    def cancel(self, run_id: str) -> bool:
        """Cancel a run by killing its current subprocess tree (children first)."""
        self._cancelled.add(run_id)
        with self._process_lock:
            proc = self._processes.get(run_id)
        if proc is None:
            return run_id in self._cancelled
        self._kill_tree(proc)
        return True

    @staticmethod
    def _kill_tree(proc: subprocess.Popen[str]) -> None:
        try:
            parent = psutil.Process(proc.pid)
        except psutil.Error:
            try:
                proc.kill()
            except OSError:
                pass
            return
        killed = False
        try:
            children = parent.children(recursive=True)
        except psutil.Error:
            children = []
        for child in children:  # children first
            try:
                child.kill()
            except psutil.Error:
                pass
            killed = True
        try:
            parent.kill()
        except psutil.Error:
            pass
        if killed:
            try:
                parent.wait(timeout=5)
            except psutil.Error:
                pass

    # -- worker -------------------------------------------------------------

    def _worker(self) -> None:
        while not self._stop.is_set():
            try:
                run_id = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            try:
                self._run_once(run_id)
            except Exception as exc:  # pragma: no cover - defensive
                self._fail_run(run_id, str(exc))
            finally:
                self._queue.task_done()
                with self._process_lock:
                    self._processes.pop(run_id, None)
                self._cancelled.discard(run_id)

    def _run_once(self, run_id: str) -> None:
        run = self.store.get(run_id)
        if run is None:
            return
        job = run.job
        job.status = "running"
        job.started_at = utc_now()
        self.store.update_job(run_id, job)

        site_dir = self.sites_root / run.site_id
        config_path = site_dir / "config.yaml"
        try:
            pipeline_config = pcfg.load_pipeline_config(config_path, site_dir)
        except Exception as exc:
            self._fail_run(run_id, "pipeline configuration error: %s" % exc)
            return

        try:
            source_dir = pipeline_config.resolve_source_dir(site_dir)
        except Exception as exc:
            self._fail_run(run_id, "source resolution error: %s" % exc)
            return

        # Fingerprint the protected source cache before copying so we can prove
        # after the run that nothing under data/audit was written to.
        cache_root = source_dir / "cache"
        job.source_cache_before = tree_fingerprint(cache_root)
        self.store.update_job(run_id, job)

        try:
            self._execute_steps(run_id, job, run, pipeline_config, source_dir)
        finally:
            job.source_cache_after = tree_fingerprint(cache_root)
            job.source_cache_unchanged = (
                job.source_cache_before == job.source_cache_after
            )
            if not job.source_cache_unchanged:
                job.status = "failed"
                job.error = (
                    "source cache changed during the run; refusing to trust outputs"
                )
                job.finished_at = utc_now()
            elif job.status == "running" and job.steps and all(
                step.status == "completed" for step in job.steps
            ):
                # Only report completion after the source-cache check is known.
                job.status = "completed"
                job.finished_at = utc_now()
            # Index whatever the run produced, even on failure, so completed
            # steps remain inspectable.
            try:
                from .artifact_index import build_artifact_index

                index = build_artifact_index(run.workspace, run_id)
                self.store.set_artifact_index(run_id, index)
            except Exception:  # artifact index failure must not fail a run
                pass
            self.store.update_job(run_id, job)

    def _execute_steps(
        self,
        run_id: str,
        job,
        run,
        pipeline_config: PipelineConfig,
        source_dir,
    ) -> None:
        # Prepare the run workspace (real copy; never symlinks).
        try:
            prepare_workspace(source_dir, run.workspace)
        except Exception as exc:
            job.status = "failed"
            job.error = "workspace preparation error: %s" % exc
            job.finished_at = utc_now()
            self.store.update_job(run_id, job)
            return

        steps_data = list(pipeline_config.steps)
        step_results: list[StepResult] = []
        bundle_id: str | None = None

        for index, step_def in enumerate(steps_data):
            if run_id in self._cancelled:
                self._mark_step_cancelled(step_results, step_def, index)
                job.status = "cancelled"
                job.finished_at = utc_now()
                self.store.update_job(run_id, job)
                return

            step = StepResult(
                stage=step_def.stage,
                command=[],
                markers=list(step_def.markers),
                outputs=list(step_def.outputs),
                warning_markers=list(step_def.warning_markers),
                blueprint_stages=list(step_def.blueprint_stages),
                status="running",
                started_at=utc_now(),
            )
            step_results.append(step)
            job.steps = step_results
            job.updated_at = utc_now()
            self.store.update_job(run_id, job)

            # Resolve this step's command just before executing so a bundle_id
            # captured by an earlier step (e.g. run_audit's "Bundle:") is
            # available to a later step (e.g. verify_bundle).
            step.command = pcfg.build_commands(
                pipeline_config,
                workspace=run.workspace,
                source_dir=source_dir,
                bundle_id=bundle_id,
            )[index]

            try:
                exit_code, scan = self._execute_step(
                    run_id,
                    pipeline_config,
                    step.command,
                    step_def,
                )
            except Exception as exc:
                step.status = "failed"
                step.error = str(exc)
                step.finished_at = utc_now()
                job.status = "failed"
                job.finished_at = utc_now()
                self.store.update_job(run_id, job)
                return

            step.exit_code = exit_code
            step.finished_at = utc_now()
            if step.started_at:
                delta = step.finished_at - step.started_at
                step.duration_ms = int(delta.total_seconds() * 1000)

            if run_id in self._cancelled:
                step.status = "cancelled"
                job.status = "cancelled"
                job.finished_at = utc_now()
                self.store.update_job(run_id, job)
                return

            step.bundle_id = scan.bundle_id or bundle_id
            if scan.bundle_id:
                bundle_id = scan.bundle_id

            if is_terminal_success(exit_code, scan):
                step.status = "completed"
            else:
                step.status = "failed"
                step.error = "step exited with code %d" % exit_code
                job.status = "failed"
                job.finished_at = utc_now()
                self.store.update_job(run_id, job)
                return

            job.steps = step_results
            job.updated_at = utc_now()
            self.store.update_job(run_id, job)

        # Steps finished without failure/cancel.  Build map previews as a
        # post-run GeoCAM stage; a preview failure is a warning, never a run
        # failure.  The terminal status is set in _run_once's finally after the
        # source-cache fingerprint is compared.
        self._run_previews_stage(run_id, job, run, pipeline_config, source_dir)

    def _run_previews_stage(
        self,
        run_id: str,
        job,
        run,
        pipeline_config: PipelineConfig,
        source_dir,
    ) -> None:
        step = StepResult(
            stage="build_previews",
            command=[],
            markers=[],
            outputs=["previews"],
            warning_markers=[],
            blueprint_stages=["Build map previews"],
            status="running",
            started_at=utc_now(),
            geocam_stage=True,
        )
        job.steps = list(job.steps) + [step]
        self.store.update_job(run_id, job)
        try:
            from ..previews import build_previews

            cache_root = self.cache_root
            if cache_root is None:
                from .. import settings

                cache_root = settings.cache_dir()
            index = build_previews(
                run_id=run_id,
                site_id=run.site_id,
                workspace=run.workspace,
                source_dir=source_dir,
                cache_root=cache_root,
            )
            if index.warnings:
                step.warning_markers = list(index.warnings)
            step.outputs = ["previews (%d)" % len(index.previews)]
        except Exception as exc:  # previews are a warning, never a failure
            step.warning_markers = ["preview build failed: %s" % exc]
        step.status = "completed"
        step.finished_at = utc_now()
        if step.started_at:
            step.duration_ms = int((step.finished_at - step.started_at).total_seconds() * 1000)
        job.steps = list(job.steps)
        job.updated_at = utc_now()
        self.store.update_job(run_id, job)

    def _execute_step(
        self,
        run_id: str,
        pipeline_config: PipelineConfig,
        argv: list[str],
        step_def: pcfg.PipelineStep,
    ) -> tuple[int, StageScan]:
        cmd = [pipeline_python()] + argv
        scan = StageScan()
        proc = subprocess.Popen(
            cmd,
            cwd=str(_REPO_ROOT),
            env=_stream_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        with self._process_lock:
            self._processes[run_id] = proc

        stdout_q: "queue.Queue[str | None]" = queue.Queue()
        stderr_q: "queue.Queue[str | None]" = queue.Queue()
        out_reader = _StreamReader(proc.stdout, stdout_q)
        err_reader = _StreamReader(proc.stderr, stderr_q)
        out_reader.start()
        err_reader.start()

        stdout_closed = stderr_closed = False
        deadline = utc_now().timestamp() + self.step_timeout_s
        last_write = 0.0

        try:
            while True:
                now = utc_now().timestamp()
                if now > deadline and proc.poll() is None:
                    self._kill_tree(proc)
                    step_index = -1  # not needed here; caller handles timeout
                    raise TimeoutError("step exceeded %s-second timeout" % self.step_timeout_s)

                drained = False
                while not stdout_q.empty():
                    line = stdout_q.get_nowait()
                    if line is None:
                        stdout_closed = True
                    else:
                        self.store.append_log(run_id, "stdout", line)
                        scan = scan_stdout(line, step_def.stage, scan)
                        drained = True
                while not stderr_q.empty():
                    line = stderr_q.get_nowait()
                    if line is None:
                        stderr_closed = True
                    else:
                        self.store.append_log(run_id, "stderr", line)
                        drained = True

                if proc.poll() is not None and stdout_closed and stderr_closed:
                    break

                if drained and now - last_write > 0.5:
                    # Persist a lightweight progress marker without rewriting
                    # the whole job on every line.
                    last_write = now

                self._stop.wait(0.05)

                if run_id in self._cancelled and proc.poll() is None:
                    self._kill_tree(proc)

            exit_code = proc.wait() if proc.returncode is None else proc.returncode
            return exit_code, scan
        finally:
            with self._process_lock:
                self._processes.pop(run_id, None)

    def _fail_run(self, run_id: str, error: str) -> None:
        run = self.store.get(run_id)
        if run is None:
            return
        job = run.job
        job.status = "failed"
        job.finished_at = utc_now()
        job.error = error
        self.store.update_job(run_id, job)

    def _mark_step_cancelled(
        self,
        step_results: list[StepResult],
        step_def: pcfg.PipelineStep,
        index: int,
    ) -> None:
        if index < len(step_results):
            step = step_results[index]
            step.status = "cancelled"
            step.finished_at = utc_now()
            if step.started_at:
                delta = step.finished_at - step.started_at
                step.duration_ms = int(delta.total_seconds() * 1000)
