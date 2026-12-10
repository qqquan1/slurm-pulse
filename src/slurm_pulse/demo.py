"""Synthetic data so the UI and README screenshots work without a cluster."""

from __future__ import annotations

import time

from .models import Gpu, GpuProcess, Job, NodeInfo, Snapshot


def demo_snapshot(poll_index: int = 0) -> tuple[Snapshot, dict[str, str]]:
    now = time.time()
    host = "demo-gpu01"
    user = "you"

    gpus: list[Gpu] = []
    for index in range(8):
        if index < 4:
            used = 20480
            utilization = 87
            temperature = 61
        elif index < 6:
            used = 39000
            utilization = 82
            temperature = 58
        else:
            used = 0
            utilization = 0
            temperature = 33
        gpus.append(
            Gpu(
                index=index,
                uuid=f"GPU-demo-{index}",
                name="NVIDIA A100-SXM4-80GB",
                utilization=utilization,
                memory_used_mib=used,
                memory_total_mib=81920,
                temperature_c=temperature,
                node=host,
                allocated=index < 6,
            )
        )

    # GPU 3 is held by a job but currently idle: exactly the situation the tool
    # wants to surface as "占卡不干活".
    gpus[3].utilization = 1

    processes = [
        GpuProcess(
            pid=12001,
            gpu_uuid="GPU-demo-0",
            used_memory_mib=20480,
            process_name="python",
            user=user,
            elapsed_seconds=5 * 3600 + 12 * 60,
            command="python train_llama.py",
            job_id="4101",
            job_name="llama-ft",
            cgroup="0::/slurm/uid_1000/job_4101/step_0",
        ),
        GpuProcess(
            pid=12002,
            gpu_uuid="GPU-demo-1",
            used_memory_mib=20480,
            process_name="python",
            user=user,
            elapsed_seconds=5 * 3600 + 12 * 60,
            command="python train_llama.py",
            job_id="4101",
            job_name="llama-ft",
            cgroup="0::/slurm/uid_1000/job_4101/step_0",
        ),
        GpuProcess(
            pid=12003,
            gpu_uuid="GPU-demo-2",
            used_memory_mib=20480,
            process_name="python",
            user=user,
            elapsed_seconds=5 * 3600 + 12 * 60,
            command="python train_llama.py",
            job_id="4101",
            job_name="llama-ft",
            cgroup="0::/slurm/uid_1000/job_4101/step_0",
        ),
        GpuProcess(
            pid=12004,
            gpu_uuid="GPU-demo-3",
            used_memory_mib=20480,
            process_name="python",
            user=user,
            elapsed_seconds=5 * 3600 + 12 * 60,
            command="python train_llama.py",
            job_id="4101",
            job_name="llama-ft",
            cgroup="0::/slurm/uid_1000/job_4101/step_0",
        ),
        GpuProcess(
            pid=12101,
            gpu_uuid="GPU-demo-4",
            used_memory_mib=39000,
            process_name="python",
            user="chen",
            elapsed_seconds=1 * 3600 + 40 * 60,
            command="python train_diffusion.py",
            job_id="4102",
            job_name="diffusion",
            cgroup="0::/slurm/uid_1001/job_4102/step_0",
        ),
        GpuProcess(
            pid=12102,
            gpu_uuid="GPU-demo-5",
            used_memory_mib=39000,
            process_name="python",
            user="chen",
            elapsed_seconds=1 * 3600 + 40 * 60,
            command="python train_diffusion.py",
            job_id="4102",
            job_name="diffusion",
            cgroup="0::/slurm/uid_1001/job_4102/step_0",
        ),
    ]
    demo_uuid_to_index = {gpu.uuid: gpu.index for gpu in gpus}
    for process in processes:
        if process.gpu_uuid in demo_uuid_to_index:
            gpus[demo_uuid_to_index[process.gpu_uuid]].processes.append(process)

    jobs = [
        Job(
            job_id="4101",
            name="llama-ft",
            user=user,
            state="RUNNING",
            partition="gpu",
            elapsed_seconds=5 * 3600 + 12 * 60,
            time_limit_seconds=24 * 3600,
            time_left_seconds=18 * 3600 + 48 * 60,
            start_time="2026-12-08T09:12:00",
            node_list="demo-gpu01",
            gres="gpu:4",
            stdout_path="/home/you/logs/llama-ft-4101.out",
        ),
        Job(
            job_id="4102",
            name="diffusion",
            user="chen",
            state="RUNNING",
            partition="gpu",
            elapsed_seconds=1 * 3600 + 40 * 60,
            time_limit_seconds=4 * 3600,
            time_left_seconds=2 * 3600 + 20 * 60,
            start_time="2026-12-08T12:44:00",
            node_list="demo-gpu01",
            gres="gpu:2",
            stdout_path="/home/chen/logs/diffusion-4102.out",
        ),
        Job(
            job_id="4103",
            name="eval-sweep",
            user=user,
            state="PENDING",
            partition="gpu",
            time_limit_seconds=6 * 3600,
            time_left_seconds=6 * 3600,
            start_time="2026-12-08T19:30:00",
            reason="Resources",
            gres="gpu:4",
        ),
        Job(
            job_id="4104",
            name="notebook",
            user=user,
            state="RUNNING" if poll_index < 2 else "COMPLETED",
            partition="interactive",
            elapsed_seconds=3 * 3600 + 5 * 60,
            time_limit_seconds=8 * 3600,
            time_left_seconds=(4 * 3600 + 55 * 60) if poll_index < 2 else None,
            start_time="2026-12-08T11:20:00",
            node_list="demo-gpu02",
            gres="gpu:2",
            stdout_path="/home/you/logs/notebook-4104.out",
            exit_code="0:0" if poll_index >= 2 else "",
            end_time=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now)) if poll_index >= 2 else "",
        ),
        Job(
            job_id="4105",
            name="cfd-mesh",
            user="lin",
            state="PENDING",
            partition="gpu",
            time_limit_seconds=12 * 3600,
            reason="Priority",
        ),
        Job(
            job_id="4106",
            name="debug-run",
            user=user,
            state="FAILED",
            partition="gpu",
            elapsed_seconds=12 * 60,
            exit_code="1:0",
            node_list="demo-gpu02",
            gres="gpu:1",
            end_time=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now - 1800)),
        ),
    ]

    nodes = [
        NodeInfo(
            name="demo-gpu01",
            state="MIXED",
            gpu_total=8,
            gpu_used=6,
            cpu_alloc=96,
            cpu_total=128,
            mem_alloc_mib=512000,
            mem_total_mib=1024000,
            gres_used_raw="gpu:6(IDX:0-5)",
            allocated_gpu_indices={0, 1, 2, 3, 4, 5},
            allocation_known=True,
        ),
        NodeInfo(
            name="demo-gpu02",
            state="IDLE" if poll_index < 2 else "MIXED",
            gpu_total=8,
            gpu_used=0 if poll_index < 2 else 2,
            cpu_alloc=0 if poll_index < 2 else 32,
            cpu_total=128,
            mem_alloc_mib=0 if poll_index < 2 else 256000,
            mem_total_mib=1024000,
            gres_used_raw="" if poll_index < 2 else "gpu:2(IDX:0-1)",
            allocated_gpu_indices=set() if poll_index < 2 else {0, 1},
            allocation_known=True,
        ),
    ]

    logs = {
        "4101": "Epoch 3/8 loss=1.842 lr=2.1e-5\n 37%|███▋      | 370/1000 [02:12<03:48,  2.76it/s]",
        "4102": "step 1200/5000 loss=0.421\nstep 1210/5000 loss=0.418",
        "4104": "Epoch 9/10 loss=0.031\nTraining complete." if poll_index < 2 else "Training complete. exit=0",
    }

    my_jobs = [job for job in jobs if job.user == user]
    snapshot = Snapshot(
        timestamp=now,
        host=host,
        user=user,
        gpus=gpus,
        nodes=nodes,
        my_jobs=my_jobs,
        all_jobs=jobs,
        has_nvidia_smi=True,
        has_slurm=True,
        demo=True,
    )
    return snapshot, logs
