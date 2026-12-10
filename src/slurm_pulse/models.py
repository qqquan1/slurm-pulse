"""Data structures shared by the collector, tracker and UI."""

from __future__ import annotations

from dataclasses import dataclass, field

TERMINAL_STATES = {
    "COMPLETED",
    "FAILED",
    "CANCELLED",
    "TIMEOUT",
    "OUT_OF_MEMORY",
    "NODE_FAIL",
    "PREEMPTED",
    "BOOT_FAIL",
    "DEADLINE",
    "REVOKED",
    "SPECIAL_EXIT",
}

STATE_LABELS = {
    "RUNNING": "运行中",
    "PENDING": "排队中",
    "COMPLETING": "收尾中",
    "CONFIGURING": "配置中",
    "COMPLETED": "已完成",
    "FAILED": "失败",
    "CANCELLED": "已取消",
    "TIMEOUT": "超时",
    "OUT_OF_MEMORY": "显存不足",
    "NODE_FAIL": "节点故障",
    "PREEMPTED": "被抢占",
    "BOOT_FAIL": "启动失败",
    "DEADLINE": "超过时限",
    "REVOKED": "已撤销",
    "SPECIAL_EXIT": "特殊退出",
    "UNKNOWN": "未知",
}

STATE_SYMBOLS = {
    "RUNNING": "●",
    "PENDING": "○",
    "COMPLETED": "√",
    "FAILED": "×",
    "CANCELLED": "×",
    "TIMEOUT": "!",
    "OUT_OF_MEMORY": "!",
    "NODE_FAIL": "!",
    "PREEMPTED": "!",
    "UNKNOWN": "?",
}


def normalize_state(state: str | None) -> str:
    """Normalize Slurm state strings (``CANCELLED by 1000`` -> ``CANCELLED``)."""
    if not state:
        return "UNKNOWN"
    text = state.strip().upper()
    for terminal in TERMINAL_STATES:
        if text.startswith(terminal):
            return terminal
    if text.startswith("RUN"):
        return "RUNNING"
    if text.startswith("PEND"):
        return "PENDING"
    if text.startswith("COMPLETING"):
        return "COMPLETING"
    if text.startswith("CONFIGURING"):
        return "CONFIGURING"
    return text


@dataclass
class GpuProcess:
    pid: int
    gpu_uuid: str
    used_memory_mib: int = 0
    process_name: str = ""
    user: str = ""
    elapsed_seconds: int | None = None
    command: str = ""
    job_id: str | None = None
    job_name: str = ""
    cgroup: str = ""

    @property
    def display_name(self) -> str:
        return self.command or self.process_name or f"pid {self.pid}"


@dataclass
class Gpu:
    index: int
    uuid: str
    name: str
    utilization: int
    memory_used_mib: int
    memory_total_mib: int
    temperature_c: int
    processes: list[GpuProcess] = field(default_factory=list)
    node: str = ""
    utilization_known: bool = True
    memory_known: bool = True
    temperature_known: bool = True
    # Slurm allocation is a different concept from nvidia-smi utilization.
    # None means "the allocation could not be determined for this GPU".
    allocated: bool | None = None

    @property
    def memory_percent(self) -> float:
        if self.memory_total_mib <= 0:
            return 0.0
        return 100.0 * self.memory_used_mib / self.memory_total_mib

    @property
    def is_idle(self) -> bool:
        return self.utilization_known and self.utilization < 5

    @property
    def users(self) -> str:
        names = sorted({process.user for process in self.processes if process.user})
        return ", ".join(names)

    @property
    def job_ids(self) -> str:
        ids = sorted({process.job_id for process in self.processes if process.job_id})
        return ", ".join(ids)

    @property
    def job_names(self) -> str:
        names = sorted({process.job_name for process in self.processes if process.job_name})
        return ", ".join(names)


@dataclass
class Job:
    job_id: str
    name: str = ""
    user: str = ""
    state: str = "UNKNOWN"
    partition: str = ""
    elapsed_seconds: int | None = None
    time_limit_seconds: int | None = None
    time_left_seconds: int | None = None
    start_time: str = ""
    submit_time: str = ""
    end_time: str = ""
    node_list: str = ""
    gres: str = ""
    reason: str = ""
    stdout_path: str = ""
    exit_code: str = ""
    progress_fraction: float | None = None
    progress_text: str = ""
    # When the parsed progress value last changed (not every poll).
    progress_updated_ts: float | None = None
    eta_seconds: int | None = None
    eta_source: str = ""
    log_tail: str = ""
    # "squeue" for queue jobs, "sacct" for terminal jobs discovered from accounting.
    source: str = "squeue"

    @property
    def state_normalized(self) -> str:
        return normalize_state(self.state)

    @property
    def is_terminal(self) -> bool:
        return self.state_normalized in TERMINAL_STATES

    @property
    def is_running(self) -> bool:
        return self.state_normalized in {"RUNNING", "COMPLETING", "CONFIGURING"}

    @property
    def is_pending(self) -> bool:
        return self.state_normalized == "PENDING"

    @property
    def display_name(self) -> str:
        return self.name or self.job_id

    @property
    def state_label(self) -> str:
        state = self.state_normalized
        return STATE_LABELS.get(state, state)

    @property
    def state_symbol(self) -> str:
        return STATE_SYMBOLS.get(self.state_normalized, "?")

    @property
    def start_epoch(self) -> float | None:
        from .timeutil import parse_datetime

        parsed = parse_datetime(self.start_time)
        return parsed.timestamp() if parsed else None

    @property
    def submit_epoch(self) -> float | None:
        from .timeutil import parse_datetime

        parsed = parse_datetime(self.submit_time)
        return parsed.timestamp() if parsed else None

    @property
    def end_epoch(self) -> float | None:
        from .timeutil import parse_datetime

        parsed = parse_datetime(self.end_time)
        return parsed.timestamp() if parsed else None

    @property
    def run_identity(self) -> str:
        """Stable identity for one execution of a JobID.

        Slurm can reuse a numerical JobID after the old job leaves accounting.
        Include the actual start/submit time in event keys so an old terminal
        event cannot suppress a notification for the new run.
        """
        epoch = self.start_epoch or self.submit_epoch
        return str(int(epoch)) if epoch is not None else ""

    @property
    def has_progress(self) -> bool:
        return self.progress_fraction is not None

    def progress_label(self) -> str:
        if self.is_terminal:
            return "已结束"
        if self.is_pending:
            return "等待开始"
        if self.progress_fraction is not None:
            return self.progress_text or f"{self.progress_fraction * 100:.0f}%"
        return "暂无可解析进度"

    def eta_label(self) -> str:
        import re

        from .timeutil import format_duration

        if self.is_terminal:
            return "—"

        if self.is_pending:
            label = ""
            match = re.search(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})", self.start_time or "")
            if match:
                _, month, day, hour, minute = match.groups()
                label = f"{month}-{day} {hour}:{minute} 开始"
            else:
                match = re.search(r"(\d{2}:\d{2})", self.start_time or "")
                if match:
                    label = f"{match.group(1)} 开始"
            reason = {"Priority": "优先级不足", "Resources": "资源不足"}.get(self.reason, self.reason)
            if reason and reason != "None":
                label = f"{label} · {reason}" if label else reason
            return label or "排队中"

        if self.eta_seconds is not None:
            if self.eta_source == "slurm":
                return f"≤ {format_duration(self.eta_seconds)}（Slurm 时限，非预测）"
            suffix = {
                "log": "日志预测",
                "history": "历史预测",
            }.get(self.eta_source, self.eta_source or "估算")
            return f"{format_duration(self.eta_seconds)}（{suffix}）"
        if self.time_left_seconds is not None:
            return f"≤ {format_duration(self.time_left_seconds)}（Slurm 时限，非预测）"
        return "暂不可估算"

    def eta_explanation(self) -> str:
        """Explain where the ETA number came from (shown in the detail panel)."""
        from .timeutil import format_duration

        if self.is_terminal:
            return "任务已结束，无需估算。"
        if self.is_pending:
            return (
                "任务尚未开始；这里显示的是 Slurm 预计开始时间或排队原因，"
                "不是运行时长预测。"
            )
        if self.eta_seconds is not None and self.eta_source == "log":
            if self.progress_text:
                detail = self.progress_text
            elif self.progress_fraction is not None:
                detail = f"日志进度 {self.progress_fraction * 100:.0f}%"
            else:
                detail = "日志中的 tqdm 剩余时间"
            return (
                f"根据日志进度估算：{detail}，预计还需 {format_duration(self.eta_seconds)}。"
                "该数值会随日志更新而变化，仅作参考。"
            )
        if self.eta_seconds is not None and self.eta_source == "history":
            return (
                f"根据历史任务耗时估算：约 {format_duration(self.eta_seconds)}。"
                "历史样本不足时可能偏差较大。"
            )
        if self.eta_seconds is not None and self.eta_source == "slurm":
            return (
                f"Slurm 时限还剩 {format_duration(self.eta_seconds)}。"
                "这是最晚截止时间，不是预计完成时间；任务可能提前结束。"
            )
        if self.time_left_seconds is not None:
            return (
                f"Slurm 时限还剩 {format_duration(self.time_left_seconds)}。"
                "这是最晚截止时间，不是预计完成时间；"
                "日志中没有可解析的进度，因此无法预测真实剩余时长。"
            )
        if self.progress_fraction is None:
            return (
                "日志中暂未发现可解析的进度标记（tqdm、Epoch x/y 或 step x/y），"
                "也没有可用的 Slurm 时限，因此暂不可估算。"
            )
        return "暂不可估算：日志进度还不足以计算速率，且没有 Slurm 时限。"


@dataclass
class NodeInfo:
    name: str
    state: str = ""
    gpu_total: int = 0
    gpu_used: int = 0
    gpu_count_known: bool = True
    cpu_alloc: int = 0
    cpu_total: int = 0
    mem_alloc_mib: int = 0
    mem_total_mib: int = 0
    gres_used_raw: str = ""
    allocated_gpu_indices: set[int] = field(default_factory=set)
    allocation_known: bool = False

    @property
    def gpu_free(self) -> int:
        return max(0, self.gpu_total - self.gpu_used)


@dataclass
class Snapshot:
    timestamp: float
    host: str = ""
    user: str = ""
    gpus: list[Gpu] = field(default_factory=list)
    nodes: list[NodeInfo] = field(default_factory=list)
    my_jobs: list[Job] = field(default_factory=list)
    all_jobs: list[Job] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    has_nvidia_smi: bool = False
    has_slurm: bool = False
    demo: bool = False

    @property
    def running_jobs(self) -> list[Job]:
        return [job for job in self.my_jobs if job.is_running]

    @property
    def pending_jobs(self) -> list[Job]:
        return [job for job in self.my_jobs if job.is_pending]

    @property
    def completed_jobs(self) -> list[Job]:
        return [job for job in self.my_jobs if job.state_normalized == "COMPLETED"]

    @property
    def failed_jobs(self) -> list[Job]:
        return [
            job
            for job in self.my_jobs
            if job.is_terminal and job.state_normalized != "COMPLETED"
        ]

    @property
    def free_gpus(self) -> list[Gpu]:
        return [gpu for gpu in self.gpus if not gpu.processes]

    @property
    def busy_gpus(self) -> list[Gpu]:
        return [gpu for gpu in self.gpus if gpu.processes]


@dataclass
class Event:
    kind: str
    title: str
    body: str
    job_id: str = ""
    dedupe_key: str = ""
    timestamp: float = 0.0
