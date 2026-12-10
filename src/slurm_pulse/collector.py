"""Run the read-only remote probe and turn it into a Snapshot."""

from __future__ import annotations

import re
import shlex

from .models import Job, Snapshot
from .parsers import build_snapshot, split_sections
from .ssh import RemoteError, SSHClientWrapper

_LOG_MARKER_RE = re.compile(r"^@@@LOG:([^@]+)@@@$")


def build_probe_command(lookback_hours: int = 2) -> str:
    """The single read-only shell script executed on every poll."""
    return f"""
export LC_ALL=C
NVSMI=$(command -v nvidia-smi 2>/dev/null || true)
if [ -z "$NVSMI" ] && [ -x /usr/bin/nvidia-smi ]; then NVSMI=/usr/bin/nvidia-smi; fi
SQUEUE=$(command -v squeue 2>/dev/null || true)
SCONTROL=$(command -v scontrol 2>/dev/null || true)
SACCT=$(command -v sacct 2>/dev/null || true)

echo '@@@META@@@'
echo "HOST=$(hostname 2>/dev/null)"
echo "USER=${{USER:-$(id -un 2>/dev/null)}}"
if [ -n "$NVSMI" ]; then echo "HAS_NVSMI=1"; else echo "HAS_NVSMI=0"; fi
if [ -n "$SQUEUE" ]; then echo "HAS_SLURM=1"; else echo "HAS_SLURM=0"; fi

echo '@@@GPU@@@'
if [ -n "$NVSMI" ]; then
  "$NVSMI" --query-gpu=index,uuid,name,utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits 2>/dev/null
fi

echo '@@@APPS@@@'
if [ -n "$NVSMI" ]; then
  "$NVSMI" --query-compute-apps=gpu_uuid,pid,used_gpu_memory,process_name --format=csv,noheader,nounits 2>/dev/null
fi

echo '@@@PROCS@@@'
if [ -n "$NVSMI" ]; then
  for pid in $("$NVSMI" --query-compute-apps=pid --format=csv,noheader,nounits 2>/dev/null); do
    case "$pid" in ''|*[!0-9]*) continue ;; esac
    u=$(ps -o user= -p "$pid" 2>/dev/null | tr -d ' \\n')
    e=$(ps -o etime= -p "$pid" 2>/dev/null | tr -d ' \\n')
    c=$(ps -o comm= -p "$pid" 2>/dev/null | tr -d '\\n')
    cg=$(tr '\\n' ';' < /proc/$pid/cgroup 2>/dev/null)
    echo "PROC|$pid|$u|$e|$c|$cg"
  done
fi

echo '@@@SQUEUE@@@'
if [ -n "$SQUEUE" ]; then
  "$SQUEUE" -o "%i|%j|%u|%T|%M|%L|%l|%N|%b|%r|%S" --noheader 2>/dev/null
fi

echo '@@@SCONTROL@@@'
if [ -n "$SQUEUE" ] && [ -n "$SCONTROL" ]; then
  ids=$("$SQUEUE" -u "$USER" -h -o "%i" 2>/dev/null | tr '\\n' ' ')
  if [ -n "$ids" ]; then
    for jid in $ids; do "$SCONTROL" show job "$jid" -o 2>/dev/null; done
  fi
fi

echo '@@@NODES@@@'
if [ -n "$SCONTROL" ]; then
  "$SCONTROL" show node -o 2>/dev/null
fi

echo '@@@SACCT@@@'
if [ -n "$SACCT" ]; then
  "$SACCT" -u "$USER" -S now-{int(lookback_hours)}hours -o JobID,JobName,State,ExitCode,Elapsed,End,Start,Submit -P --noheader 2>/dev/null
fi

echo '@@@END@@@'
""".strip()


def collect_snapshot(
    ssh: SSHClientWrapper,
    *,
    lookback_hours: int = 2,
    timeout: int = 30,
) -> Snapshot:
    result = ssh.run(build_probe_command(lookback_hours), timeout=timeout)
    sections = split_sections(result.stdout)
    if not sections:
        detail = result.stderr.strip() or f"exit code {result.exit_code}"
        raise RemoteError(f"Could not read the remote host: {detail}")

    snapshot = build_snapshot(
        sections,
        fallback_host=ssh.config.host,
        fallback_user=ssh.config.user,
    )
    if result.exit_code != 0 and result.stderr.strip():
        snapshot.errors.append(result.stderr.strip().splitlines()[-1])
    return snapshot


def fetch_log(ssh: SSHClientWrapper, stdout_path: str, lines: int = 40, timeout: int = 15) -> str:
    if not stdout_path:
        return ""
    command = f"tail -n {int(lines)} -- {shlex.quote(stdout_path)} 2>/dev/null"
    result = ssh.run(command, timeout=timeout)
    return result.stdout


def fetch_logs(
    ssh: SSHClientWrapper,
    jobs: list[Job],
    *,
    lines: int = 40,
    max_jobs: int = 5,
    timeout: int = 20,
) -> dict[str, str]:
    """Fetch several job logs in one SSH round trip."""
    targets = [job for job in jobs if job.is_running and job.stdout_path][:max_jobs]
    if not targets:
        return {}

    parts: list[str] = []
    for job in targets:
        parts.append(f"echo '@@@LOG:{job.job_id}@@@'")
        parts.append(f"tail -n {int(lines)} -- {shlex.quote(job.stdout_path)} 2>/dev/null")
    result = ssh.run("\n".join(parts), timeout=timeout)

    logs: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []
    for line in result.stdout.splitlines():
        match = _LOG_MARKER_RE.match(line.strip())
        if match:
            if current is not None:
                logs[current] = "\n".join(buffer)
            current = match.group(1)
            buffer = []
        elif current is not None:
            buffer.append(line)
    if current is not None:
        logs[current] = "\n".join(buffer)
    return logs


def check_remote_environment(ssh: SSHClientWrapper, timeout: int = 20) -> list[tuple[str, bool, str]]:
    """Commands used by `slurm-pulse doctor`."""
    script = """
export LC_ALL=C
NVSMI=$(command -v nvidia-smi 2>/dev/null || true)
if [ -z "$NVSMI" ] && [ -x /usr/bin/nvidia-smi ]; then NVSMI=/usr/bin/nvidia-smi; fi
echo '@@@NVSMI@@@'
echo "$NVSMI"
echo '@@@SQUEUE@@@'
command -v squeue 2>/dev/null || true
echo '@@@SCONTROL@@@'
command -v scontrol 2>/dev/null || true
echo '@@@SACCT@@@'
command -v sacct 2>/dev/null || true
echo '@@@VERSION@@@'
squeue -V 2>/dev/null || true
sacct -V 2>/dev/null || true
echo '@@@GPUNAMES@@@'
if [ -n "$NVSMI" ]; then "$NVSMI" --query-gpu=index,name --format=csv,noheader 2>/dev/null || true; fi
echo '@@@LOGACCESS@@@'
if command -v tail >/dev/null 2>&1 && [ -r "${HOME:-/nonexistent}" ]; then
  echo "tail=yes home=yes"
else
  echo "tail or home directory is not readable"
fi
echo '@@@END@@@'
""".strip()
    result = ssh.run(script, timeout=timeout)
    sections = split_sections(result.stdout)

    checks: list[tuple[str, bool, str]] = []
    for name, section in (
        ("nvidia-smi", "NVSMI"),
        ("squeue", "SQUEUE"),
        ("scontrol", "SCONTROL"),
        ("sacct", "SACCT"),
    ):
        value = sections.get(section, "").strip()
        checks.append((name, bool(value), value or "not found in PATH"))

    versions = " / ".join(line.strip() for line in sections.get("VERSION", "").splitlines() if line.strip())
    checks.append(("Slurm version", bool(versions), versions or "not available"))

    gpu_names = sections.get("GPUNAMES", "").strip()
    checks.append(("visible GPUs", bool(gpu_names), gpu_names.replace("\n", "; ") or "no GPUs visible from this host"))

    log_access = sections.get("LOGACCESS", "").strip()
    checks.append(("log access", log_access.startswith("tail=yes"), log_access or "tail/home not readable"))
    return checks
