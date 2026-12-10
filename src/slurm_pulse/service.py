"""Application service: collect, track, estimate and notify."""

from __future__ import annotations

import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from .collector import check_remote_environment, collect_snapshot, fetch_log, fetch_logs
from .config import AppConfig
from .demo import demo_snapshot
from .eta import estimate_eta, parse_progress
from .models import Event, Job, Snapshot
from .notifier import BarkNotifier
from .security import (
    Secret,
    load_bark_key_secret,
    load_password_secret,
    redact_secrets,
)
from .ssh import (
    HostKeyCallback,
    RemoteError,
    SSHClientWrapper,
    error_hint,
)
from .store import Store
from .tracker import Tracker


@dataclass
class PollResult:
    snapshot: Snapshot
    events: list[Event] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


@dataclass
class ServiceStatus:
    last_attempt_ts: float | None = None
    last_success_ts: float | None = None
    last_error: str = ""
    error_kind: str = ""
    consecutive_failures: int = 0

    @property
    def has_error(self) -> bool:
        return bool(self.last_error)


class MonitorService:
    def __init__(self, config: AppConfig, *, demo: bool = False) -> None:
        self.config = config
        self.demo = demo
        self._demo_poll = 0
        self._demo_logs: dict[str, str] = {}
        self._demo_dir: tempfile.TemporaryDirectory | None = None
        self._ssh: SSHClientWrapper | None = None
        self.credential_warning = ""

        if demo:
            self._demo_dir = tempfile.TemporaryDirectory(prefix="slurm-pulse-demo-")
            db_path = Path(self._demo_dir.name) / "state.db"
        else:
            db_path = config.db_path
        self.store = Store(db_path)
        self.store.prune(days=14)
        self.tracker = Tracker(self.store, config)
        if not config.notify.bark_key:
            bark_value, bark_result = load_bark_key_secret(config)
            if bark_value:
                config.notify.bark_key = Secret(bark_value)
            elif not bark_result.ok and bark_result.code != "not_found":
                self.credential_warning = bark_result.message
        self.notifier = BarkNotifier(config.notify)

        self._last_success_ts = self.store.get_meta_float("last_success_ts")
        self.status = ServiceStatus(last_success_ts=self._last_success_ts)

    @property
    def stale_after_seconds(self) -> float:
        return max(90.0, self.config.monitor.poll_interval * 2.0)

    @property
    def data_is_stale(self) -> bool:
        if self.status.last_success_ts is None:
            return False
        return time.time() - self.status.last_success_ts > self.stale_after_seconds

    def _ensure_ssh(self) -> SSHClientWrapper:
        if self._ssh is None:
            if not self.config.ssh.password:
                value, result = load_password_secret(self.config)
                if value:
                    self.config.ssh.password = Secret(value)
                if not result.ok:
                    self.credential_warning = result.message
            self._ssh = SSHClientWrapper(
                self.config.ssh,
                known_hosts_path=self.config.known_hosts_path,
            )
        return self._ssh

    def poll(self, *, notify: bool = True) -> PollResult:
        self.status.last_attempt_ts = time.time()
        previous_poll_ts = self._last_success_ts
        try:
            if self.demo:
                snapshot, logs = demo_snapshot(self._demo_poll)
                self._demo_poll += 1
                self._demo_logs = logs
            else:
                ssh = self._ensure_ssh()
                snapshot = collect_snapshot(
                    ssh,
                    lookback_hours=self.config.monitor.lookback_hours,
                )
                try:
                    logs = fetch_logs(
                        ssh,
                        snapshot.running_jobs,
                        lines=self.config.monitor.log_tail_lines,
                        max_jobs=self.config.monitor.max_running_logs,
                    )
                except RemoteError as exc:
                    # Core data is still valid at snapshot.timestamp; a log
                    # read failure must not throw away the whole poll.
                    logs = {}
                    snapshot.errors.append(
                        redact_secrets(
                            f"日志读取失败: {exc}",
                            self.config.ssh.password,
                            self.config.notify.bark_key,
                        )
                    )

            for job in snapshot.my_jobs:
                log = logs.get(job.job_id)
                if log:
                    job.log_tail = redact_secrets(
                        log,
                        self.config.ssh.password,
                        self.config.notify.bark_key,
                    )
            snapshot.errors = [
                redact_secrets(
                    error,
                    self.config.ssh.password,
                    self.config.notify.bark_key,
                )
                for error in snapshot.errors
            ]

            # Tracker first: it creates/updates the job rows used by progress storage.
            events = self.tracker.process(snapshot, previous_poll_ts=previous_poll_ts)

            for job in snapshot.my_jobs:
                if job.is_running and job.log_tail:
                    self._apply_progress(job, snapshot.timestamp)

            if notify:
                self._flush_notifications()
        except RemoteError as exc:
            safe = RemoteError(
                redact_secrets(
                    str(exc),
                    self.config.ssh.password,
                    self.config.notify.bark_key,
                ),
                kind=exc.kind,
            )
            self._record_failure(safe)
            raise safe from None
        except Exception as exc:  # noqa: BLE001 - keep the poll loop alive
            safe = RemoteError(
                redact_secrets(
                    str(exc),
                    self.config.ssh.password,
                    self.config.notify.bark_key,
                ),
                kind="remote",
            )
            self._record_failure(safe)
            raise safe from None

        self._record_success(snapshot)
        return PollResult(snapshot=snapshot, events=events, errors=list(snapshot.errors))

    def _record_success(self, snapshot: Snapshot) -> None:
        timestamp = snapshot.timestamp or time.time()
        self._last_success_ts = timestamp
        self.status.last_success_ts = timestamp
        self.status.last_error = ""
        self.status.error_kind = ""
        self.status.consecutive_failures = 0
        self.store.set_meta("last_success_ts", str(timestamp))

    def _record_failure(self, exc: RemoteError) -> None:
        self.status.last_error = redact_secrets(
            str(exc),
            self.config.ssh.password,
            self.config.notify.bark_key,
        )
        self.status.error_kind = exc.kind
        self.status.consecutive_failures += 1

    def _apply_progress(self, job: Job, now: float) -> None:
        progress = parse_progress(job.log_tail)
        if progress is None:
            return
        previous_fraction, previous_ts, _previous_text = self.store.get_progress(
            job.job_id
        )
        eta, source = estimate_eta(
            job,
            progress,
            previous_fraction=previous_fraction,
            previous_timestamp=previous_ts,
            now=now,
        )
        job.progress_fraction = progress.fraction
        progress_text = redact_secrets(
            progress.text,
            self.config.ssh.password,
            self.config.notify.bark_key,
        )
        job.progress_text = progress_text
        job.eta_seconds = eta
        job.eta_source = source
        # Only advance the stored sample when the parsed fraction actually
        # moves.  This keeps "last progress change" honest: a tqdm line whose
        # elapsed time changes but percentage does not is not real progress.
        changed = (
            previous_fraction is None
            or abs(progress.fraction - previous_fraction) > 1e-9
        )
        if changed:
            job.progress_updated_ts = now
            self.store.update_progress(job.job_id, progress.fraction, progress_text, now)
        else:
            job.progress_updated_ts = previous_ts

    def _flush_notifications(self) -> None:
        pending = self.store.pending_events(limit=50)
        for event in pending:
            if self.notifier.enabled:
                ok = self.notifier.send(event["title"], event["body"])
                if not ok:
                    # Keep this and later events pending so ordering is stable
                    # and a flaky network does not delay monitoring for 50 x timeout.
                    break
            self.store.mark_event_notified(int(event["id"]))

    def test_connection(
        self,
        host_key_callback: HostKeyCallback | None = None,
    ) -> list[tuple[str, bool, str]]:
        """Return one row per checked capability, with actionable failures."""
        if self.demo:
            return [
                ("SSH 登录", True, "演示模式，不连接服务器"),
                ("Slurm 命令", True, "演示队列"),
                ("GPU 命令", True, "8 x NVIDIA A100-SXM4-80GB"),
                ("日志读取", True, "演示日志"),
            ]

        if not self.config.ssh.password:
            value, result = load_password_secret(self.config)
            if value:
                self.config.ssh.password = Secret(value)
            if not result.ok:
                self.credential_warning = result.message
        ssh = SSHClientWrapper(
            self.config.ssh,
            known_hosts_path=self.config.known_hosts_path,
            host_key_callback=host_key_callback,
        )
        try:
            checks = check_remote_environment(ssh)
        except RemoteError as exc:
            message = redact_secrets(
                str(exc),
                self.config.ssh.password,
                self.config.notify.bark_key,
            )
            hint = error_hint(exc.kind)
            if exc.kind.startswith("host_key"):
                first = ("SSH 主机密钥", False, message)
            else:
                first = ("SSH 登录", False, f"{message}\n建议：{hint}")
            return [
                first,
                ("Slurm 命令", False, "未检查：SSH 连接未建立"),
                ("GPU 命令", False, "未检查：SSH 连接未建立"),
                ("日志读取", False, "未检查：SSH 连接未建立"),
            ]
        finally:
            ssh.close()

        return [
            ("SSH 登录", True, f"{self.config.ssh.user}@{self.config.ssh.host}"),
            *checks,
        ]

    def test_bark(self) -> tuple[bool, str]:
        return self.notifier.test()

    def fetch_log_text(self, job: Job, lines: int = 80) -> str:
        if self.demo:
            return self._demo_logs.get(job.job_id) or job.log_tail or "(demo job has no log yet)"
        if not job.stdout_path:
            return "(scontrol 未提供 StdOut 路径，无法读取日志)"
        if not self.config.ssh.host:
            raise RemoteError("尚未配置 SSH 主机，无法读取日志。", kind="config")
        ssh = self._ensure_ssh()
        try:
            return redact_secrets(
                fetch_log(ssh, job.stdout_path, lines=lines),
                self.config.ssh.password,
                self.config.notify.bark_key,
            )
        except RemoteError as exc:
            raise RemoteError(
                redact_secrets(
                    str(exc),
                    self.config.ssh.password,
                    self.config.notify.bark_key,
                ),
                kind=exc.kind,
            ) from None

    def recent_jobs(self, limit: int = 40) -> list[Job]:
        return self.store.recent_jobs(limit)

    def recent_events(self, limit: int = 100) -> list[dict]:
        return self.store.recent_events(limit)

    def events_for_job(self, job_id: str, limit: int = 50) -> list[dict]:
        return self.store.events_for_job(job_id, limit)

    def gpu_idle_count(self, node: str, gpu_index: int) -> int:
        return self.store.get_gpu_idle_count(node, gpu_index)

    def close(self) -> None:
        if self._ssh is not None:
            self._ssh.close()
            self._ssh = None
        # Drop session-only secrets; saved credentials remain in the system
        # credential store and are only reloaded on demand.
        self.config.ssh.password = Secret("")
        self.config.notify.bark_key = Secret("")
        if self._demo_dir is not None:
            self._demo_dir.cleanup()
            self._demo_dir = None
