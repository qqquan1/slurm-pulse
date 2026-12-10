"""Parsers for the plain-text output produced by Slurm and nvidia-smi.

Everything here is deliberately offline/testable: the collector only worries
about running commands and splitting their output into ``@@@SECTION@@@`` blocks.
"""

from __future__ import annotations

import csv
import re
import time

from .models import Gpu, GpuProcess, Job, NodeInfo, Snapshot, normalize_state
from .timeutil import parse_duration

_SECTION_RE = re.compile(r"^@@@([A-Z0-9_]+)@@@$")
_JOB_ID_IN_CGROUP_RE = re.compile(r"(?:^|/)job_(\d+)(?:/|$)")
_GPU_COUNT_RE = re.compile(r"gpu:(?:[A-Za-z0-9_.-]+:)?(\d+)")
_GPU_INDEX_RE = re.compile(r"IDX:([0-9,\-]+)")
_GPU_TRES_RE = re.compile(r"gres/gpu(?:[:/][A-Za-z0-9_.:-]+)?=(\d+)")
_UNKNOWN_VALUES = {"", "N/A", "NA", "[N/A]", "[NOT SUPPORTED]", "NOT SUPPORTED", "UNKNOWN", "NONE"}


def split_sections(text: str) -> dict[str, str]:
    """Split the collector's output into sections keyed by their marker name."""
    sections: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []

    for line in text.splitlines():
        match = _SECTION_RE.fullmatch(line.strip())
        if match:
            if current is not None:
                sections[current] = "\n".join(buffer)
            current = match.group(1)
            buffer = []
        elif current is not None:
            buffer.append(line)
    if current is not None:
        sections[current] = "\n".join(buffer)
    return sections


def _int(value: str, default: int = 0) -> int:
    try:
        return int(float(value.strip()))
    except (TypeError, ValueError):
        return default


def _optional_int(value: str) -> int | None:
    """Return ``None`` for nvidia-smi's ``N/A`` instead of silently using 0."""
    text = (value or "").strip()
    if text.upper() in _UNKNOWN_VALUES:
        return None
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return None


def parse_gpus(text: str) -> list[Gpu]:
    gpus: list[Gpu] = []
    for row in csv.reader(line for line in text.splitlines() if line.strip()):
        if len(row) < 7:
            continue
        try:
            utilization = _optional_int(row[3])
            memory_used = _optional_int(row[4])
            memory_total = _optional_int(row[5])
            temperature = _optional_int(row[6])
            gpu = Gpu(
                index=int(row[0].strip()),
                uuid=row[1].strip(),
                name=row[2].strip(),
                utilization=utilization if utilization is not None else 0,
                memory_used_mib=memory_used if memory_used is not None else 0,
                memory_total_mib=memory_total if memory_total is not None else 0,
                temperature_c=temperature if temperature is not None else 0,
                utilization_known=utilization is not None,
                memory_known=memory_used is not None and memory_total is not None,
                temperature_known=temperature is not None,
            )
        except (TypeError, ValueError):
            continue
        gpus.append(gpu)
    gpus.sort(key=lambda item: item.index)
    return gpus


def parse_apps(text: str) -> list[GpuProcess]:
    apps: list[GpuProcess] = []
    for row in csv.reader(line for line in text.splitlines() if line.strip()):
        if len(row) < 3:
            continue
        pid_text = row[1].strip()
        if not pid_text.isdigit():
            continue
        apps.append(
            GpuProcess(
                pid=int(pid_text),
                gpu_uuid=row[0].strip(),
                used_memory_mib=_int(row[2]),
                process_name=row[3].strip() if len(row) > 3 else "",
            )
        )
    return apps


def parse_procs(text: str) -> dict[int, GpuProcess]:
    """Parse ``PROC|pid|user|etime|comm|cgroup`` lines."""
    procs: dict[int, GpuProcess] = {}
    for line in text.splitlines():
        if not line.startswith("PROC|"):
            continue
        parts = line.split("|", 5)
        if len(parts) < 5:
            continue
        pid_text = parts[1].strip()
        if not pid_text.isdigit():
            continue
        cgroup = parts[5] if len(parts) > 5 else ""
        procs[int(pid_text)] = GpuProcess(
            pid=int(pid_text),
            gpu_uuid="",
            user=parts[2].strip(),
            elapsed_seconds=parse_duration(parts[3]),
            command=parts[4].strip(),
            cgroup=cgroup,
        )
    return procs


def job_id_from_cgroup(cgroup: str) -> str | None:
    match = _JOB_ID_IN_CGROUP_RE.search(cgroup)
    return match.group(1) if match else None


def parse_squeue(text: str) -> list[Job]:
    jobs: list[Job] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.upper().startswith("JOBID|"):
            continue
        parts = line.split("|", 10)
        if len(parts) < 11:
            continue
        job = Job(
            job_id=parts[0].strip(),
            name=parts[1].strip(),
            user=parts[2].strip(),
            state=parts[3].strip(),
            elapsed_seconds=parse_duration(parts[4]),
            time_left_seconds=parse_duration(parts[5]),
            time_limit_seconds=parse_duration(parts[6]),
            node_list=parts[7].strip(),
            gres=parts[8].strip(),
            reason=parts[9].strip(),
            start_time=parts[10].strip(),
            source="squeue",
        )
        jobs.append(job)
    return jobs


def _scontrol_field(line: str, key: str) -> str:
    match = re.search(rf"(?:^|\s){re.escape(key)}=(.+?)(?=\s+[A-Za-z_]+=|$)", line)
    return match.group(1).strip() if match else ""


def parse_scontrol_jobs(text: str) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        job_id = _scontrol_field(line, "JobId")
        if not job_id:
            continue
        result[job_id] = {
            "name": _scontrol_field(line, "JobName"),
            "user": _scontrol_field(line, "UserId").split("(")[0],
            "state": _scontrol_field(line, "JobState"),
            "partition": _scontrol_field(line, "Partition"),
            "runtime": _scontrol_field(line, "RunTime"),
            "time_limit": _scontrol_field(line, "TimeLimit"),
            "start_time": _scontrol_field(line, "StartTime"),
            "submit_time": _scontrol_field(line, "SubmitTime"),
            "node_list": _scontrol_field(line, "NodeList"),
            "gres": _scontrol_field(line, "GRES") or _scontrol_field(line, "Gres"),
            "stdout": _scontrol_field(line, "StdOut"),
            "work_dir": _scontrol_field(line, "WorkDir"),
            "exit_code": _scontrol_field(line, "ExitCode"),
            "reason": _scontrol_field(line, "Reason"),
        }
    return result


def parse_sacct(text: str) -> list[Job]:
    jobs: list[Job] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or "|" not in line:
            continue
        parts = line.split("|", 7)
        if len(parts) < 6:
            continue
        job_id = parts[0].strip()
        # Ignore steps such as 123.batch / 123.extern; keep the base job only.
        if not job_id.isdigit():
            continue
        jobs.append(
            Job(
                job_id=job_id,
                name=parts[1].strip(),
                state=normalize_state(parts[2]),
                exit_code=parts[3].strip(),
                elapsed_seconds=parse_duration(parts[4]),
                end_time=parts[5].strip(),
                start_time=parts[6].strip() if len(parts) > 6 else "",
                submit_time=parts[7].strip() if len(parts) > 7 else "",
                source="sacct",
            )
        )
    return jobs


def parse_nodes(text: str) -> list[NodeInfo]:
    nodes: list[NodeInfo] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        name = _scontrol_field(line, "NodeName")
        if not name:
            continue
        state = _scontrol_field(line, "State")
        gres = _scontrol_field(line, "Gres")
        gres_used = _scontrol_field(line, "GresUsed")
        alloc_tres = _scontrol_field(line, "AllocTRES")
        total_match = _GPU_COUNT_RE.search(gres)
        used_match = _GPU_COUNT_RE.search(gres_used)
        tres_match = _GPU_TRES_RE.search(alloc_tres)
        gpu_total = int(total_match.group(1)) if total_match else 0
        if used_match:
            gpu_used = int(used_match.group(1))
        elif tres_match:
            gpu_used = int(tres_match.group(1))
        else:
            gpu_used = 0
        indices = _parse_gpu_indices(gres_used)
        # Some clusters omit GresUsed (or print "(null)") even when GPUs are
        # allocated.  Only trust a zero count when the node is idle; otherwise
        # keep the allocation unknown instead of guessing "all free".
        count_known = bool(used_match) or bool(tres_match)
        if not count_known and gpu_total > 0 and state.upper().startswith("IDLE"):
            count_known = True
        # Indices are required to map allocation onto individual GPUs.  A known
        # zero count also proves every card is free.
        allocation_known = bool(indices) or (count_known and gpu_total > 0 and gpu_used == 0)
        nodes.append(
            NodeInfo(
                name=name,
                state=state,
                gpu_total=gpu_total,
                gpu_used=gpu_used,
                gpu_count_known=count_known,
                cpu_alloc=_int(_scontrol_field(line, "CPUAlloc")),
                cpu_total=_int(_scontrol_field(line, "CPUTot")),
                mem_alloc_mib=_int(_scontrol_field(line, "AllocMem")),
                mem_total_mib=_int(_scontrol_field(line, "RealMemory")),
                gres_used_raw=gres_used,
                allocated_gpu_indices=indices,
                allocation_known=allocation_known,
            )
        )
    nodes.sort(key=lambda item: item.name)
    return nodes


def _parse_gpu_indices(text: str) -> set[int]:
    """Parse Slurm's ``gpu:4(IDX:0-3)`` / ``gpu:2(IDX:0,2)`` notation."""
    match = _GPU_INDEX_RE.search(text or "")
    if not match:
        return set()
    result: set[int] = set()
    for part in match.group(1).split(","):
        if "-" in part:
            start, end = part.split("-", 1)
            if start.isdigit() and end.isdigit() and int(start) <= int(end):
                result.update(range(int(start), int(end) + 1))
        elif part.isdigit():
            result.add(int(part))
    return result


def _find_job(jobs: list[Job], job_id: str) -> Job | None:
    for job in jobs:
        if job.job_id == job_id:
            return job
    base = job_id.split("_", 1)[0]
    for job in jobs:
        if job.job_id.split("_", 1)[0] == base:
            return job
    return None


def build_snapshot(
    sections: dict[str, str],
    *,
    fallback_host: str = "",
    fallback_user: str = "",
) -> Snapshot:
    meta = {}
    for line in sections.get("META", "").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            meta[key.strip()] = value.strip()

    host = meta.get("HOST", "") or fallback_host
    user = meta.get("USER", "") or fallback_user
    has_nvidia_smi = meta.get("HAS_NVSMI", "0") == "1"
    has_slurm = meta.get("HAS_SLURM", "0") == "1"

    gpus = parse_gpus(sections.get("GPU", ""))
    apps = parse_apps(sections.get("APPS", ""))
    procs = parse_procs(sections.get("PROCS", ""))
    all_jobs = parse_squeue(sections.get("SQUEUE", ""))
    control = parse_scontrol_jobs(sections.get("SCONTROL", ""))
    sacct_jobs = parse_sacct(sections.get("SACCT", ""))
    nodes = parse_nodes(sections.get("NODES", ""))

    by_id = {job.job_id: job for job in all_jobs}
    for job in all_jobs:
        extra = control.get(job.job_id)
        if not extra:
            continue
        stdout = extra.get("stdout", "")
        work_dir = extra.get("work_dir", "")
        if stdout and not stdout.startswith("/") and work_dir:
            stdout = f"{work_dir.rstrip('/')}/{stdout}"
        job.stdout_path = stdout or job.stdout_path
        job.exit_code = extra.get("exit_code", "") or job.exit_code
        job.partition = extra.get("partition", "") or job.partition
        job.reason = extra.get("reason", "") or job.reason
        job.submit_time = extra.get("submit_time", "") or job.submit_time
        if extra.get("start_time") and job.start_time.upper() in _UNKNOWN_VALUES:
            job.start_time = extra["start_time"]
        if extra.get("state"):
            job.state = extra["state"]

    my_jobs = [job for job in all_jobs if job.user == user]
    for terminal in sacct_jobs:
        if terminal.job_id in by_id:
            continue
        terminal.user = user
        previous = control.get(terminal.job_id)
        if previous:
            terminal.name = terminal.name or previous.get("name", "")
            terminal.stdout_path = previous.get("stdout", "")
            terminal.node_list = previous.get("node_list", "")
            terminal.partition = previous.get("partition", "")
            terminal.submit_time = terminal.submit_time or previous.get("submit_time", "")
        my_jobs.append(terminal)

    # Attach ps/cgroup data to nvidia-smi compute apps.
    for app in apps:
        proc = procs.get(app.pid)
        if proc:
            app.user = proc.user
            app.elapsed_seconds = proc.elapsed_seconds
            app.command = proc.command
            app.cgroup = proc.cgroup
        job_id = job_id_from_cgroup(app.cgroup)
        if job_id:
            app.job_id = job_id
            job = _find_job(all_jobs, job_id) or _find_job(my_jobs, job_id)
            if job:
                app.job_name = job.name

    nodes_by_name = {node.name: node for node in nodes}
    host_node = nodes_by_name.get(host)
    if host_node is None:
        short_host = host.split(".", 1)[0]
        for name, node in nodes_by_name.items():
            if name.split(".", 1)[0] == short_host:
                host_node = node
                break

    for gpu in gpus:
        gpu.node = host
        gpu.processes = [app for app in apps if app.gpu_uuid == gpu.uuid]
        if host_node is not None and host_node.allocation_known and host_node.gpu_total > 0:
            gpu.allocated = gpu.index in host_node.allocated_gpu_indices

    errors: list[str] = []
    if not has_nvidia_smi:
        errors.append("nvidia-smi not found on the SSH host; live GPU telemetry is unavailable.")
    if not has_slurm:
        errors.append("Slurm commands not found on the SSH host.")

    return Snapshot(
        timestamp=time.time(),
        host=host,
        user=user,
        gpus=gpus,
        nodes=nodes,
        my_jobs=my_jobs,
        all_jobs=all_jobs,
        errors=errors,
        has_nvidia_smi=has_nvidia_smi,
        has_slurm=has_slurm,
    )
