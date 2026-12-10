"""Command-line entry point."""

from __future__ import annotations

import argparse
import dataclasses
import getpass
import json
import sys
import time
from pathlib import Path

from . import __version__
from .config import init_config, load_config
from .diagnostics import build_diagnostics
from .notifier import BarkNotifier
from .security import (
    delete_password_secret,
    load_bark_key_secret,
    save_password_secret,
)
from .service import MonitorService
from .ssh import RemoteError
from .timeutil import format_duration, humanize_bytes_mib


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="slurm-pulse",
        description="A Windows tray companion for Slurm GPU clusters.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--config", help="Path to config.toml")
    parser.add_argument("--demo", action="store_true", help="Use synthetic data (no SSH)")
    sub = parser.add_subparsers(dest="command")

    init = sub.add_parser("init", help="Create a config file")
    init.add_argument("--force", action="store_true", help="Overwrite an existing config")

    set_password = sub.add_parser(
        "set-password", help="Store the SSH password in the system credential store"
    )
    set_password.add_argument(
        "--forget",
        action="store_true",
        help="Delete the saved SSH password for the configured host/port/user",
    )

    doctor = sub.add_parser("doctor", help="Check SSH and Slurm commands")
    doctor.add_argument("--bark", action="store_true", help="Also send a Bark test notification")
    doctor.add_argument(
        "--accept-host-key",
        action="store_true",
        help="Interactively verify and save an unknown SSH host key",
    )

    scan = sub.add_parser("scan", help="Collect one snapshot and print it")
    scan.add_argument("--json", action="store_true", help="Print JSON instead of tables")

    sub.add_parser("watch", help="Poll in the terminal and print events")
    sub.add_parser("gui", help="Open the Windows tray application")
    sub.add_parser("bark-test", help="Send a Bark test notification")

    diagnostics = sub.add_parser(
        "diagnostics", help="Write a redacted diagnostic report for bug reports"
    )
    diagnostics.add_argument("--output", "-o", help="Write the report to this file")
    diagnostics.add_argument(
        "--include-identity",
        action="store_true",
        help="Include the SSH host and user name (never passwords or keys)",
    )
    return parser


def _load_service(args: argparse.Namespace) -> MonitorService:
    config = load_config(args.config)
    return MonitorService(config, demo=args.demo)


def _print_table(headers: list[str], rows: list[list[str]]) -> None:
    widths = [len(header) for header in headers]
    for row in rows:
        for index, value in enumerate(row):
            widths[index] = max(widths[index], len(value))
    line = "  ".join(header.ljust(widths[index]) for index, header in enumerate(headers))
    print(line)
    print("  ".join("-" * width for width in widths))
    for row in rows:
        print("  ".join(value.ljust(widths[index]) for index, value in enumerate(row)))


def cmd_init(args: argparse.Namespace) -> int:
    path = init_config(args.config, force=args.force)
    print(f"Config: {path}")
    print("Next: edit the [ssh] section, then run `slurm-pulse doctor`.")
    return 0


def cmd_set_password(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    if not config.ssh.host or not config.ssh.user:
        print("Set ssh.host and ssh.user in the config first.")
        return 1
    if args.forget:
        result = delete_password_secret(config)
        print(result.message)
        return 0 if result.ok else 1
    password = getpass.getpass(
        f"SSH password for {config.ssh.user}@{config.ssh.host}:{config.ssh.port}: "
    )
    if not password:
        print("空密码未保存；如需删除已保存凭据，请使用 set-password --forget。")
        return 1
    result = save_password_secret(config, password, remember=True)
    print(result.message)
    return 0 if result.ok else 1


def _cli_host_key_callback(host: str, fingerprint: str, key_type: str, path: str) -> bool:
    print(f"首次连接到 {host}，主机密钥尚未信任。")
    print(f"密钥类型: {key_type}")
    print(f"SHA256 指纹: {fingerprint}")
    print(f"信任后会写入: {path}")
    print("请通过独立渠道核对指纹；不要仅凭网络连接直接信任。")
    if not sys.stdin.isatty():
        print("当前不是交互终端，已拒绝信任。请在图形界面连接窗口中确认，或手动写入 known_hosts。")
        return False
    answer = input("确认指纹一致并信任？输入 yes 继续: ").strip().lower()
    return answer == "yes"


def _doctor_hint(name: str) -> str:
    text = name.lower()
    if "主机密钥" in name or "host key" in text:
        return "通过集群文档/管理员核对 SHA256 指纹，再用 doctor --accept-host-key 或连接窗口信任。"
    if "ssh" in text:
        return "检查 VPN、端口、用户名、私钥或已保存的密码。"
    if "nvidia" in text or "gpu" in text:
        return "登录节点可能没有 GPU；把 ssh.host 指向 GPU 节点，或确认驱动已安装。"
    if "squeue" in text or "scontrol" in text or "slurm version" in text:
        return "在登录 shell 中加载 Slurm（例如 module load slurm），并确认命令在 PATH。"
    if "sacct" in text:
        return "sacct 缺失只影响短任务补采；运行中任务仍可监控。"
    if "log" in text:
        return "检查家目录和日志文件权限；hidepid/ACL 可能阻止读取。"
    return ""


def cmd_doctor(args: argparse.Namespace) -> int:
    service = _load_service(args)
    callback = _cli_host_key_callback if args.accept_host_key else None
    checks = service.test_connection(host_key_callback=callback)
    failed = False
    print(f"slurm-pulse {__version__}")
    for warning in service.config.startup_warnings:
        print(f"[WARN] {warning}")
        failed = True
    if service.credential_warning:
        print(f"[WARN] 凭据库: {service.credential_warning}")
    for name, ok, detail in checks:
        status = "OK  " if ok else "FAIL"
        print(f"[{status}] {name}: {detail}")
        if not ok:
            hint = _doctor_hint(name)
            if hint:
                print(f"       建议: {hint}")
        failed = failed or not ok

    config = service.config
    if config.notify.bark_key:
        ok, detail = service.test_bark()
        print(f"[{'OK  ' if ok else 'FAIL'}] Bark: {detail}")
        failed = failed or not ok
    else:
        print("[SKIP] Bark: 未配置 Bark Key（请在设置窗口中输入，会保存到系统凭据管理器）")
    service.close()
    return 1 if failed else 0


def cmd_scan(args: argparse.Namespace) -> int:
    service = _load_service(args)
    try:
        result = service.poll(notify=False)
    except RemoteError as exc:
        print(f"error: {exc}", file=sys.stderr)
        service.close()
        return 1

    snapshot = result.snapshot
    if args.json:
        print(json.dumps(dataclasses.asdict(snapshot), ensure_ascii=False, indent=2, default=str))
        service.close()
        return 0

    print(f"host={snapshot.host}  user={snapshot.user}  at={time.strftime('%H:%M:%S')}")
    if snapshot.errors:
        for error in snapshot.errors:
            print(f"note: {error}")

    if snapshot.gpus:
        rows = []
        for gpu in snapshot.gpus:
            rows.append(
                [
                    gpu.node or snapshot.host,
                    f"GPU{gpu.index}",
                    f"{gpu.utilization}%" if gpu.utilization_known else "unknown",
                    (
                        f"{humanize_bytes_mib(gpu.memory_used_mib)}/{humanize_bytes_mib(gpu.memory_total_mib)}"
                        if gpu.memory_known
                        else "unknown"
                    ),
                    f"{gpu.temperature_c}C" if gpu.temperature_known else "unknown",
                    gpu.users or "—",
                    gpu.job_ids or "—",
                    gpu.job_names or (gpu.processes[0].display_name if gpu.processes else "free"),
                    format_duration(gpu.processes[0].elapsed_seconds) if gpu.processes else "—",
                    "idle" if gpu.is_idle and gpu.processes else "",
                ]
            )
        print("\nGPUs")
        _print_table(
            ["Node", "GPU", "Util", "Mem", "Temp", "User", "Job", "Task", "Elapsed", "State"],
            rows,
        )
    else:
        print("\nNo GPUs visible from this SSH host.")

    if snapshot.my_jobs:
        print("\nMy jobs")
        rows = [
            [
                job.job_id,
                job.name,
                job.state_normalized,
                format_duration(job.elapsed_seconds),
                format_duration(job.time_left_seconds),
                job.eta_label(),
                job.node_list or "—",
                job.exit_code or "—",
            ]
            for job in snapshot.my_jobs
        ]
        _print_table(["ID", "Name", "State", "Elapsed", "Time left", "ETA", "Node", "Exit"], rows)

    if snapshot.nodes:
        print("\nNodes")
        rows = [
            [
                node.name,
                node.state,
                f"{node.gpu_used}/{node.gpu_total}",
                f"{node.cpu_alloc}/{node.cpu_total}",
                f"{humanize_bytes_mib(node.mem_alloc_mib)}/{humanize_bytes_mib(node.mem_total_mib)}",
                node.gres_used_raw,
            ]
            for node in snapshot.nodes
        ]
        _print_table(["Node", "State", "GPU used", "CPU", "RAM", "GRES used"], rows)

    service.close()
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    service = _load_service(args)
    print("Polling every {}s. Press Ctrl-C to stop.".format(service.config.monitor.poll_interval))
    try:
        while True:
            try:
                result = service.poll(notify=True)
            except RemoteError as exc:
                print(f"[{time.strftime('%H:%M:%S')}] error: {exc}")
                time.sleep(service.config.monitor.poll_interval)
                continue

            snapshot = result.snapshot
            free = len(snapshot.free_gpus)
            running = len(snapshot.running_jobs)
            pending = len(snapshot.pending_jobs)
            print(
                f"[{time.strftime('%H:%M:%S')}] GPU free {free}/{len(snapshot.gpus)} · "
                f"my jobs running {running} · pending {pending}"
            )
            for event in result.events:
                print(f"  -> {event.title}: {event.body.splitlines()[0]}")
            time.sleep(service.config.monitor.poll_interval)
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        service.close()
    return 0


def cmd_bark_test(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    if not config.notify.bark_key:
        value, _result = load_bark_key_secret(config)
        if value:
            config.notify.bark_key = value
    notifier = BarkNotifier(config.notify)
    if not notifier.enabled:
        print("未配置 Bark Key；请在设置窗口中输入（会保存到系统凭据管理器）。")
        return 1
    ok, detail = notifier.test()
    print(f"{'OK' if ok else 'FAIL'}: {detail}")
    return 0 if ok else 1


def cmd_diagnostics(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    text = build_diagnostics(config, include_identity=args.include_identity)
    if args.output:
        path = Path(args.output).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"诊断信息已写入: {path}")
    else:
        print(text, end="")
    return 0


def cmd_gui(args: argparse.Namespace) -> int:
    try:
        from .tray import run_gui
    except ImportError as exc:
        print(f"PySide6 is required for the tray UI: {exc}", file=sys.stderr)
        print("Install it with: pip install \"slurm-pulse[gui]\"", file=sys.stderr)
        return 1
    return run_gui(args.config, demo=args.demo)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        args.command = "gui"

    commands = {
        "init": cmd_init,
        "set-password": cmd_set_password,
        "doctor": cmd_doctor,
        "scan": cmd_scan,
        "watch": cmd_watch,
        "bark-test": cmd_bark_test,
        "diagnostics": cmd_diagnostics,
        "gui": cmd_gui,
    }
    try:
        return commands[args.command](args)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # Keep the CLI friendly instead of dumping a traceback.
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
