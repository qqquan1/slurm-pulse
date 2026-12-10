from slurm_pulse.parsers import (
    build_snapshot,
    job_id_from_cgroup,
    parse_gpus,
    parse_nodes,
    parse_procs,
    parse_sacct,
    parse_scontrol_jobs,
    parse_squeue,
    split_sections,
)
from slurm_pulse.timeutil import parse_duration


def test_parse_duration_formats():
    assert parse_duration("1-02:03:04") == 93784
    assert parse_duration("01:02:03") == 3723
    assert parse_duration("05:00") == 300
    assert parse_duration("UNLIMITED") is None
    assert parse_duration("NOT_SET") is None


def test_split_sections():
    text = "@@@META@@@\nHOST=gpu01\n@@@GPU@@@\n0, uuid\n@@@END@@@"
    sections = split_sections(text)
    assert sections["META"] == "HOST=gpu01"
    assert sections["GPU"] == "0, uuid"


def test_gpu_and_cgroup_mapping():
    gpus = parse_gpus("0, GPU-abc, NVIDIA A100, 91, 20480, 81920, 61")
    assert gpus[0].index == 0
    assert gpus[0].utilization == 91
    assert gpus[0].memory_percent == 25.0

    procs = parse_procs("PROC|12001|alice|5-12:00:00|python|0::/slurm/uid_1/job_4101/step_0")
    assert procs[12001].user == "alice"
    assert procs[12001].elapsed_seconds == 5 * 86400 + 12 * 3600
    assert job_id_from_cgroup(procs[12001].cgroup) == "4101"


def test_squeue_and_scontrol_merge():
    squeue = parse_squeue(
        "4101|llama-ft|alice|RUNNING|05:12:00|18:48:00|1-00:00:00|gpu01|gpu:4|None|2026-12-08T09:12:00"
    )
    assert squeue[0].job_id == "4101"
    assert squeue[0].time_left_seconds == 18 * 3600 + 48 * 60

    control = parse_scontrol_jobs(
        "JobId=4101 JobName=llama-ft UserId=alice(1000) JobState=RUNNING "
        "RunTime=05:12:00 TimeLimit=1-00:00:00 NodeList=gpu01 GRES=gpu:4 "
        "StdOut=/home/alice/logs/4101.out ExitCode=0:0 Partition=gpu Reason=None"
    )
    assert control["4101"]["stdout"] == "/home/alice/logs/4101.out"
    assert control["4101"]["exit_code"] == "0:0"


def test_relative_stdout_uses_workdir():
    sections = {
        "META": "HOST=gpu01\nUSER=alice\nHAS_NVSMI=0\nHAS_SLURM=1",
        "SQUEUE": "4101|train|alice|RUNNING|01:00:00|02:00:00|03:00:00|gpu01|gpu:1|None|N/A",
        "SCONTROL": "JobId=4101 JobName=train UserId=alice(1000) JobState=RUNNING StdOut=logs/train.out WorkDir=/home/alice/project",
        "SACCT": "",
    }
    snapshot = build_snapshot(sections)
    assert snapshot.my_jobs[0].stdout_path == "/home/alice/project/logs/train.out"


def test_build_snapshot_maps_gpu_process_to_job():
    sections = {
        "META": "HOST=gpu01\nUSER=alice\nHAS_NVSMI=1\nHAS_SLURM=1",
        "GPU": "0, GPU-abc, NVIDIA A100, 91, 20480, 81920, 61",
        "APPS": "GPU-abc, 12001, 20480, python",
        "PROCS": "PROC|12001|alice|5-12:00:00|python|0::/slurm/uid_1/job_4101/step_0",
        "SQUEUE": (
            "4101|llama-ft|alice|RUNNING|05:12:00|18:48:00|1-00:00:00|gpu01|gpu:4|None|2026-12-08T09:12:00\n"
            "4102|other|bob|PENDING|00:00:00|06:00:00|06:00:00|(Priority)|gpu:2|Resources|N/A"
        ),
        "SCONTROL": (
            "JobId=4101 JobName=llama-ft UserId=alice(1000) JobState=RUNNING "
            "RunTime=05:12:00 TimeLimit=1-00:00:00 NodeList=gpu01 GRES=gpu:4 "
            "StdOut=/home/alice/logs/4101.out ExitCode=0:0 Partition=gpu Reason=None"
        ),
        "SACCT": "",
        "NODES": "NodeName=gpu01 State=MIXED CPUAlloc=32 CPUTot=128 RealMemory=1024000 AllocMem=512000 Gres=gpu:8 GresUsed=gpu:4(IDX:0-3)",
    }
    snapshot = build_snapshot(sections)
    assert snapshot.host == "gpu01"
    assert snapshot.gpus[0].processes[0].job_id == "4101"
    assert snapshot.gpus[0].processes[0].job_name == "llama-ft"
    assert snapshot.my_jobs[0].stdout_path == "/home/alice/logs/4101.out"
    assert snapshot.nodes[0].gpu_total == 8
    assert snapshot.nodes[0].gpu_used == 4


def test_sacct_ignores_steps_and_normalizes_state():
    jobs = parse_sacct(
        "4101|llama-ft|CANCELLED by 1000|0:15|00:10:00|2026-12-08T10:00:00|"
        "2026-12-08T09:50:00|2026-12-08T09:40:00\n"
        "4101.batch|batch|COMPLETED|0:0|00:09:00|2026-12-08T10:00:00"
    )
    assert len(jobs) == 1
    assert jobs[0].state == "CANCELLED"
    assert jobs[0].exit_code == "0:15"
    assert jobs[0].start_time == "2026-12-08T09:50:00"
    assert jobs[0].submit_time == "2026-12-08T09:40:00"
    assert jobs[0].source == "sacct"


def test_unknown_gpu_values_are_not_treated_as_zero():
    gpus = parse_gpus("0, GPU-abc, NVIDIA A100, N/A, [N/A], [N/A], N/A")
    assert gpus[0].utilization_known is False
    assert gpus[0].memory_known is False
    assert gpus[0].temperature_known is False
    assert gpus[0].is_idle is False


def test_node_gpu_indices_are_parsed():
    nodes = parse_nodes(
        "NodeName=gpu01 State=MIXED CPUAlloc=1 CPUTot=2 RealMemory=100 AllocMem=1 "
        "Gres=gpu:4 GresUsed=gpu:2(IDX:0,2)"
    )
    assert nodes[0].allocation_known is True
    assert nodes[0].allocated_gpu_indices == {0, 2}


def test_node_without_gres_keeps_allocation_unknown():
    nodes = parse_nodes(
        "NodeName=gpu01 State=IDLE CPUAlloc=0 CPUTot=2 RealMemory=100 AllocMem=0 "
        "Gres=gpu:0 GresUsed=gpu:0"
    )
    assert nodes[0].allocation_known is False


def test_snapshot_marks_slurm_allocation_per_gpu():
    sections = {
        "META": "HOST=gpu01\nUSER=alice\nHAS_NVSMI=1\nHAS_SLURM=1",
        "GPU": "0, GPU-a, A100, 90, 100, 1000, 60\n1, GPU-b, A100, 0, 0, 1000, 30",
        "APPS": "",
        "PROCS": "",
        "SQUEUE": "",
        "SCONTROL": "",
        "SACCT": "",
        "NODES": "NodeName=gpu01 State=MIXED CPUAlloc=0 CPUTot=1 RealMemory=1 AllocMem=0 "
        "Gres=gpu:2 GresUsed=gpu:1(IDX:0)",
    }
    snapshot = build_snapshot(sections)
    assert snapshot.gpus[0].allocated is True
    assert snapshot.gpus[1].allocated is False


def test_parse_nodes():
    nodes = parse_nodes(
        "NodeName=gpu02 State=IDLE CPUAlloc=0 CPUTot=64 RealMemory=512000 AllocMem=0 Gres=gpu:4 GresUsed=(null)"
    )
    assert nodes[0].name == "gpu02"
    assert nodes[0].gpu_total == 4
    assert nodes[0].gpu_used == 0
    # An idle node cannot have GPU allocations, so "all free" is provable.
    assert nodes[0].gpu_count_known is True
    assert nodes[0].allocation_known is True


def test_allocated_node_without_gres_used_is_unknown():
    nodes = parse_nodes(
        "NodeName=gpu02 State=ALLOCATED CPUAlloc=48 CPUTot=48 RealMemory=498000 AllocMem=495000 "
        "Gres=gpu:4"
    )
    assert nodes[0].gpu_count_known is False
    assert nodes[0].allocation_known is False


def test_alloctres_fills_gpu_count_when_gres_used_missing():
    nodes = parse_nodes(
        "NodeName=gpu01 State=MIXED CPUAlloc=12 CPUTot=48 RealMemory=498000 AllocMem=100000 "
        "AllocTRES=cpu=12,mem=100000M,node=1,billing=12,gres/gpu=2 Gres=gpu:2"
    )
    assert nodes[0].gpu_used == 2
    assert nodes[0].gpu_count_known is True
    # Count is known, but without IDX we cannot map it to specific cards.
    assert nodes[0].allocation_known is False


def test_snapshot_leaves_gpu_allocation_unknown_without_gres_used():
    sections = {
        "META": "HOST=gpu01\nUSER=alice\nHAS_NVSMI=1\nHAS_SLURM=1",
        "GPU": "0, GPU-a, A100, 90, 100, 1000, 60\n1, GPU-b, A100, 0, 0, 1000, 30",
        "APPS": "",
        "PROCS": "",
        "SQUEUE": "",
        "SCONTROL": "",
        "SACCT": "",
        "NODES": "NodeName=gpu01 State=ALLOCATED CPUAlloc=2 CPUTot=2 RealMemory=100 AllocMem=100 "
        "Gres=gpu:2",
    }
    snapshot = build_snapshot(sections)
    assert snapshot.gpus[0].allocated is None
    assert snapshot.gpus[1].allocated is None
