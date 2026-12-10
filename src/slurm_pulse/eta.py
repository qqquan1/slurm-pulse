"""Best-effort ETA from the tail of a training log.

The rule is simple: never invent a number. If the log has a tqdm remaining
time, use it. Otherwise derive a rate from two samples. If neither exists,
fall back to Slurm's time limit and label it as a deadline, not an estimate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .models import Job
from .timeutil import parse_duration

_TQDM_RE = re.compile(
    r"(?P<pct>\d+)%\|[^\n]*?\|\s*(?P<current>\d+)/(?P<total>\d+)\s*"
    r"\[(?P<elapsed>[^<\]]*)<(?P<remaining>[^,\]]+)"
)
_EPOCH_RE = re.compile(r"[Ee]poch\s*[:\s]\s*(?P<current>\d+)\s*/\s*(?P<total>\d+)")
_STEP_RE = re.compile(
    r"(?:step|iter(?:ation)?)\s*[:\s]\s*(?P<current>\d+)\s*/\s*(?P<total>\d+)",
    re.IGNORECASE,
)


@dataclass
class Progress:
    fraction: float
    text: str
    source: str
    remaining_seconds: int | None = None


def _match_progress(line: str) -> Progress | None:
    match = _TQDM_RE.search(line)
    if match:
        total = int(match.group("total"))
        current = int(match.group("current"))
        if total > 0:
            remaining = parse_duration(match.group("remaining"))
            return Progress(
                fraction=max(0.0, min(1.0, current / total)),
                text=f"{match.group('pct')}% · {current}/{total}",
                source="tqdm",
                remaining_seconds=remaining,
            )

    match = _EPOCH_RE.search(line)
    if match:
        total = int(match.group("total"))
        current = int(match.group("current"))
        if total > 0:
            return Progress(
                fraction=max(0.0, min(1.0, current / total)),
                text=f"Epoch {current}/{total}",
                source="epoch",
            )

    match = _STEP_RE.search(line)
    if match:
        total = int(match.group("total"))
        current = int(match.group("current"))
        if total > 0:
            return Progress(
                fraction=max(0.0, min(1.0, current / total)),
                text=f"step {current}/{total}",
                source="step",
            )
    return None


def parse_progress(log_tail: str) -> Progress | None:
    """Return the most recent progress match in the log tail."""
    for line in reversed(log_tail.splitlines()):
        if not line.strip():
            continue
        progress = _match_progress(line)
        if progress is not None:
            return progress
    return None


def estimate_eta(
    job: Job,
    progress: Progress | None,
    *,
    previous_fraction: float | None,
    previous_timestamp: float | None,
    now: float,
) -> tuple[int | None, str]:
    """Return ``(seconds, source)`` or ``(None, "")`` when unknown."""
    if progress is None:
        if job.time_left_seconds is not None:
            return job.time_left_seconds, "slurm"
        return None, ""

    if progress.remaining_seconds is not None and progress.remaining_seconds >= 0:
        return progress.remaining_seconds, "log"

    if (
        previous_fraction is not None
        and previous_timestamp is not None
        and now > previous_timestamp
        and progress.fraction > previous_fraction
    ):
        rate = (progress.fraction - previous_fraction) / (now - previous_timestamp)
        if rate > 0:
            return max(0, int((1.0 - progress.fraction) / rate)), "log"

    # One-sample fallback: assume the job has progressed linearly since it
    # started. This is intentionally conservative and only used when the log
    # already shows meaningful progress.
    if job.elapsed_seconds and job.elapsed_seconds > 60 and progress.fraction >= 0.05:
        total = job.elapsed_seconds / progress.fraction
        return max(0, int(total - job.elapsed_seconds)), "log"

    if job.time_left_seconds is not None:
        return job.time_left_seconds, "slurm"
    return None, ""
