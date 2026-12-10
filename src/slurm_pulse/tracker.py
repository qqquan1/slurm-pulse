"""Turn snapshot-to-snapshot changes into user-facing events.

Notification rules (also documented in the README):

* the first time a job is ever seen, it is recorded as a baseline and never
  announced -- this prevents a flood of history on the very first launch;
* a job seen as active and later as terminal produces one end event;
* a terminal job discovered through ``sacct`` is announced only when its
  recorded end time is later than the previous successful poll.  This catches
  short jobs that started and finished between two polls without replaying
  history;
* event keys include the job start/submit time so a reused numerical JobID
  cannot suppress a new run's notification;
* if the app was not running for a while, the end event says so explicitly
  instead of pretending the completion was observed live.
"""

from __future__ import annotations

import time

from .config import AppConfig
from .models import TERMINAL_STATES, Event, Job, Snapshot, normalize_state
from .security import redact_secrets
from .store import Store
from .timeutil import format_duration

_ACTIVE_STATES = {"PENDING", "RUNNING", "COMPLETING", "CONFIGURING"}


class Tracker:
    def __init__(self, store: Store, config: AppConfig) -> None:
        self.store = store
        self.config = config

    def process(
        self,
        snapshot: Snapshot,
        *,
        previous_poll_ts: float | None = None,
    ) -> list[Event]:
        events: list[Event] = []
        now = snapshot.timestamp or time.time()
        offline_gap = self._is_offline_gap(previous_poll_ts, now)
        self._redact_job_fields(snapshot)

        for job in snapshot.my_jobs:
            row = self.store.get_job(job.job_id)
            reused = row is not None and self._is_reused_job(row, job)
            if reused:
                # Slurm reused a numerical JobID for a new run.  Start from a
                # clean row so old terminal state/progress cannot block it.
                self.store.reset_job_for_new_run(job, now)
                row = self.store.get_job(job.job_id)

            previous_state = normalize_state(row["state"]) if row else None
            first_seen = row is None or reused

            if first_seen:
                self.store.upsert_job(job, now)
                if (
                    self.config.notify.on_job_end
                    and job.is_terminal
                    and self._ended_after_last_poll(job, previous_poll_ts)
                ):
                    events.append(
                        self._end_event(
                            job,
                            now,
                            discovery="short" if not offline_gap else "offline",
                        )
                    )
                continue

            new_state = job.state_normalized
            if (
                self.config.notify.on_job_start
                and previous_state == "PENDING"
                and new_state == "RUNNING"
            ):
                events.append(self._start_event(job, now, row))
            if (
                self.config.notify.on_job_end
                and previous_state in _ACTIVE_STATES
                and job.is_terminal
            ):
                events.append(
                    self._end_event(
                        job,
                        now,
                        discovery="offline" if offline_gap else "transition",
                    )
                )

            self.store.upsert_job(job, now)

        if self.config.notify.on_gpu_idle:
            events.extend(self._gpu_idle_events(snapshot, now))

        for event in events:
            # Defence in depth: never persist a credential even if remote data
            # happens to echo one back.
            event.title = redact_secrets(
                event.title,
                self.config.ssh.password,
                self.config.notify.bark_key,
            )
            event.body = redact_secrets(
                event.body,
                self.config.ssh.password,
                self.config.notify.bark_key,
            )
            self.store.record_event(event)
        return events

    def _is_offline_gap(self, previous_poll_ts: float | None, now: float) -> bool:
        if previous_poll_ts is None:
            return False
        threshold = max(120, self.config.monitor.poll_interval * 3)
        return now - previous_poll_ts > threshold

    @staticmethod
    def _is_reused_job(row, job: Job) -> bool:
        """Detect a new run that reuses an old terminal numerical JobID.

        The new run may be seen while active, or only as a terminal ``sacct``
        record if it was shorter than the polling interval.
        """
        if normalize_state(row["state"]) not in TERMINAL_STATES:
            return False
        stored = row["start_epoch"] or row["submit_epoch"]
        incoming = job.start_epoch or job.submit_epoch
        if stored is None or incoming is None:
            return False
        return float(incoming) > float(stored) + 60

    @staticmethod
    def _ended_after_last_poll(job: Job, previous_poll_ts: float | None) -> bool:
        if job.source != "sacct" or previous_poll_ts is None:
            return False
        ended = job.end_epoch
        return ended is not None and ended > previous_poll_ts

    def _identity_suffix(self, job: Job, row=None) -> str:
        identity = job.run_identity
        if not identity and row is not None:
            epoch = row["start_epoch"] or row["first_seen"]
            if epoch:
                identity = str(int(epoch))
        return f":{identity}" if identity else ""

    def _redact_job_fields(self, snapshot: Snapshot) -> None:
        """Keep configured credentials out of SQLite and event text."""
        secrets = (self.config.ssh.password, self.config.notify.bark_key)
        seen: set[int] = set()
        for job in list(snapshot.all_jobs) + list(snapshot.my_jobs):
            if id(job) in seen:
                continue
            seen.add(id(job))
            job.name = redact_secrets(job.name, *secrets)
            job.user = redact_secrets(job.user, *secrets)
            job.partition = redact_secrets(job.partition, *secrets)
            job.node_list = redact_secrets(job.node_list, *secrets)
            job.stdout_path = redact_secrets(job.stdout_path, *secrets)
            job.gres = redact_secrets(job.gres, *secrets)

    def _start_event(self, job: Job, now: float, row=None) -> Event:
        name = job.display_name
        lines = [
            f"{name} ({job.job_id})",
            "状态: 开始运行",
        ]
        if self.config.notify.include_details:
            lines.extend(
                [
                    f"节点: {job.node_list or '—'} · 分区: {job.partition or '—'}",
                    f"时限: {format_duration(job.time_limit_seconds)}",
                ]
            )
        return Event(
            kind="job_start",
            title="任务开始运行",
            body="\n".join(lines),
            job_id=job.job_id,
            dedupe_key=f"start:{job.job_id}{self._identity_suffix(job, row)}:RUNNING",
            timestamp=now,
        )

    def _end_event(
        self,
        job: Job,
        now: float,
        *,
        discovery: str = "transition",
    ) -> Event:
        state = job.state_normalized
        titles = {
            "COMPLETED": "任务完成",
            "FAILED": "任务失败",
            "TIMEOUT": "任务超时",
            "CANCELLED": "任务取消",
            "OUT_OF_MEMORY": "任务 OOM",
            "NODE_FAIL": "节点故障，任务结束",
            "PREEMPTED": "任务被抢占",
        }
        title = titles.get(state, "任务结束")
        lines = [
            f"{job.display_name} ({job.job_id})",
            f"状态: {state} · 耗时: {format_duration(job.elapsed_seconds)}",
        ]
        if self.config.notify.include_details:
            lines.append(
                f"节点: {job.node_list or '—'} · 分区: {job.partition or '—'} · "
                f"退出码: {job.exit_code or '—'}"
            )
            if job.end_time:
                lines.append(f"结束时间: {job.end_time}")
        if discovery == "short":
            lines.append("说明: 该任务在两次轮询之间结束，终态由 sacct 补采。")
        elif discovery == "offline":
            lines.append(
                "说明: 应用在此期间没有成功采集到状态（可能未运行或连接中断）；"
                "终态由 sacct/squeue 补采，结束时间以上方记录为准。"
            )
        return Event(
            kind="job_end",
            title=title,
            body="\n".join(lines),
            job_id=job.job_id,
            dedupe_key=f"end:{job.job_id}{self._identity_suffix(job)}:{state}",
            timestamp=now,
        )

    def _gpu_idle_events(self, snapshot: Snapshot, now: float) -> list[Event]:
        events: list[Event] = []
        for gpu in snapshot.gpus:
            if not gpu.utilization_known:
                continue
            if not gpu.processes:
                self.store.reset_gpu_idle(gpu.node, gpu.index)
                continue
            count, crossed = self.store.update_gpu_idle(
                gpu.node,
                gpu.index,
                gpu.utilization,
                self.config.monitor.idle_util,
                self.config.monitor.idle_samples,
                now,
            )
            if count == 0:
                self.store.reset_gpu_idle(gpu.node, gpu.index)
                continue
            if not crossed:
                continue
            if self.config.notify.include_details:
                body = (
                    f"{gpu.node} GPU{gpu.index} 利用率仅 {gpu.utilization}%，"
                    f"已连续 {count} 次低于 {self.config.monitor.idle_util}%\n"
                    f"占用者: {gpu.users or '—'}\n"
                    f"任务: {gpu.job_ids or '—'}"
                )
            else:
                body = (
                    f"GPU 利用率仅 {gpu.utilization}%，"
                    f"已连续 {count} 次低于 {self.config.monitor.idle_util}%。\n"
                    "节点、占用者和任务信息默认不随通知发送；可在设置中开启详情。"
                )
            events.append(
                Event(
                    kind="gpu_idle",
                    title="显卡占用但未在计算",
                    body=body,
                    dedupe_key=f"idle:{gpu.node}:{gpu.index}:{int(now)}",
                    timestamp=now,
                )
            )
        return events
