"""Build the portable Windows x64 ZIP and its SHA256 checksum.

Usage (from the repository root, with PyInstaller installed):

    python tools/build_release.py
    python tools/build_release.py --skip-build

The script intentionally refuses to package developer data: it scans the
staged directory and the final ZIP for config.toml, state.db, known_hosts,
logs, caches, private keys and the local Windows profile path.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "slurm-pulse"
DIST = ROOT / "dist"
APP_DIR = DIST / APP_NAME
STAGE_ROOT = DIST / "release"

FORBIDDEN_NAMES = {
    "config.toml",
    "state.db",
    "known_hosts",
    "known_hosts.old",
    "credentials",
    "secrets",
    ".env",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "id_rsa.pub",
}
FORBIDDEN_SUFFIXES = {
    ".log",
    ".pyc",
    ".pyo",
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".tmp",
    ".bak",
    ".sqlite",
    ".sqlite3",
}
FORBIDDEN_PARTS = {".git", ".venv", "__pycache__", "tests"}

REQUIRED_FILES = [
    "slurm-pulse.exe",
    "LICENSE",
    "README.md",
    "QUICKSTART.md",
    "THIRD_PARTY_NOTICES.md",
    "CHANGELOG.md",
    "VERSION.txt",
    "RELEASE_NOTES.md",
]


def read_version(root: Path = ROOT) -> str:
    text = (root / "src" / "slurm_pulse" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', text, re.MULTILINE)
    if not match:
        raise SystemExit("无法从 src/slurm_pulse/__init__.py 读取 __version__")
    return match.group(1)


def read_pyproject_version(root: Path = ROOT) -> str:
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def assert_versions_match(root: Path = ROOT) -> str:
    package_version = read_version(root)
    project_version = read_pyproject_version(root)
    if package_version != project_version:
        raise SystemExit(
            f"版本不一致：__init__.py={package_version} pyproject.toml={project_version}"
        )
    return package_version


def _relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def is_forbidden_member(name: str) -> str:
    """Return a reason when a package member looks like developer data."""
    normalized = name.replace("\\", "/").lstrip("/")
    parts = [part.lower() for part in normalized.split("/") if part]
    basename = parts[-1] if parts else ""
    for part in parts[:-1]:
        if part in FORBIDDEN_PARTS:
            return f"包含禁止的目录 {part}/"
    if basename in FORBIDDEN_NAMES:
        return f"包含禁止的文件 {basename}"
    suffix = Path(basename).suffix.lower()
    if suffix in FORBIDDEN_SUFFIXES:
        return f"包含禁止的扩展名 {suffix}"
    return ""


def check_package_tree(
    root: Path,
    *,
    required: list[str] | None = None,
    markers: list[str] | None = None,
    min_files: int = 0,
) -> list[str]:
    """Return a list of problems; an empty list means the tree is acceptable."""
    problems: list[str] = []
    if not root.is_dir():
        return [f"目录不存在: {root}"]

    files = [path for path in root.rglob("*") if path.is_file()]
    if len(files) < min_files:
        problems.append(f"文件数异常偏少: {len(files)} < {min_files}")

    for path in files:
        rel = _relative(path, root)
        reason = is_forbidden_member(rel)
        if reason:
            problems.append(f"{rel}: {reason}")

    for rel in required or []:
        if not (root / rel).is_file():
            problems.append(f"缺少必需文件: {rel}")

    platform_plugins = [
        path for path in files if path.name.lower() == "qwindows.dll"
    ]
    if not platform_plugins:
        problems.append("缺少 Qt Windows 平台插件 qwindows.dll")
    logo_files = [path for path in files if path.name.lower() == "logo.png"]
    if not logo_files:
        problems.append("缺少应用图标资源 logo.png")

    if markers:
        problems.extend(_scan_markers(root, files, markers))
    return problems


def _scan_markers(root: Path, files: list[Path], markers: list[str]) -> list[str]:
    problems: list[str] = []
    encoded = []
    for marker in markers:
        if not marker:
            continue
        encoded.append((marker, marker.encode("utf-8")))
        encoded.append((marker, marker.encode("utf-16-le")))
    for path in files:
        try:
            if path.stat().st_size > 300 * 1024 * 1024:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        for marker, needle in encoded:
            if needle in data:
                problems.append(
                    f"{_relative(path, root)}: 包含本机个人信息标记 {marker!r}"
                )
                break
    return problems


def build_windows_version_file(version: str, destination: Path) -> Path:
    parts = [int(item) for item in re.findall(r"\d+", version)[:4]]
    parts += [0] * (4 - len(parts))
    tuple_version = tuple(parts)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={tuple_version},
    prodvers={tuple_version},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable('080404b0', [
        StringStruct('CompanyName', 'slurm-pulse contributors'),
        StringStruct('FileDescription', 'slurm-pulse Windows GPU cluster monitor'),
        StringStruct('FileVersion', '{version}'),
        StringStruct('InternalName', 'slurm-pulse'),
        StringStruct('LegalCopyright', 'MIT License'),
        StringStruct('OriginalFilename', 'slurm-pulse.exe'),
        StringStruct('ProductName', 'slurm-pulse'),
        StringStruct('ProductVersion', '{version}')
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
""",
        encoding="utf-8",
    )
    return destination


def _git_commit(root: Path) -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        return result.stdout.strip() or "unknown"
    except OSError:
        return "unknown"


def _pyinstaller_version() -> str:
    try:
        from PyInstaller import __version__

        return __version__
    except Exception:  # noqa: BLE001 - only used for build metadata
        return "unknown"


def _changelog_section(version: str, root: Path = ROOT) -> str:
    path = root / "CHANGELOG.md"
    if not path.is_file():
        return "首次公开发布。"
    text = path.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"^##\s*\[?{re.escape(version)}\]?.*?$(.*?)(?=^##\s|\Z)",
        re.MULTILINE | re.DOTALL,
    )
    match = pattern.search(text)
    if not match:
        return "首次公开发布。"
    return match.group(1).strip()


def build_release_notes(version: str, root: Path = ROOT) -> str:
    zip_name = f"{APP_NAME}-v{version}-windows-x64.zip"
    return f"""# {APP_NAME} v{version} — Windows x64 免安装版

## 下载
- `{zip_name}`
- `{zip_name}.sha256`（校验文件）

## 快速开始
1. 解压 ZIP 到任意可写目录（不需要安装 Python，也不需要命令行）。
2. 双击 `slurm-pulse.exe`。
3. 首次启动可选择“连接服务器”或“先看演示（无需服务器）”。
4. Bark 通知是可选项，可以直接跳过，稍后在“设置 → 通知”中配置。

## 校验下载（可选但建议）
```powershell
Get-FileHash .\\{zip_name} -Algorithm SHA256
Get-Content .\\{zip_name}.sha256
```

## 本版本变更
{_changelog_section(version, root)}

## 已知限制
- 仅支持 Windows 10/11 x64 与 NVIDIA GPU；v0.1 只连接一个 SSH host。
- 登录节点不一定能看到 GPU；可在程序内查看节点分配或改用 GPU 节点地址。
- 监控只在程序运行时进行；退出程序或电脑休眠期间不会采集，恢复后只能补采
  `sacct` 回看窗口内的任务。
- 程序未做代码签名，首次运行可能触发 Windows SmartScreen 提示。

## 安全说明
- 发布包不包含开发者配置、凭据、历史数据库或 SSH known_hosts。
- SSH 密码和 Bark Key 只进入 Windows 凭据管理器；不勾选“记住”时仅在本次会话使用。
- 诊断信息默认隐藏服务器地址和用户名，且永远不包含密码、私钥或 Bark Key。
"""


def write_version_file(version: str, destination: Path, commit: str) -> None:
    destination.write_text(
        f"""{APP_NAME} {version}
Build: Windows x64 portable ZIP
Built at: {time.strftime('%Y-%m-%d %H:%M:%S %z')}
Python: {sys.version.split()[0]}
PyInstaller: {_pyinstaller_version()}
Git commit: {commit}
License: MIT

数据目录（升级时保留）: %APPDATA%\\{APP_NAME}
程序本身不写入安装目录；删除程序文件夹不会删除用户配置和任务历史。
""",
        encoding="utf-8-sig",
    )


def stage_package(version: str) -> Path:
    name = f"{APP_NAME}-v{version}-windows-x64"
    stage = STAGE_ROOT / name
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    shutil.copytree(APP_DIR, stage, dirs_exist_ok=True)

    for filename in (
        "README.md",
        "QUICKSTART.md",
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
        "CHANGELOG.md",
    ):
        source = ROOT / filename
        if not source.is_file():
            raise SystemExit(f"缺少发布文档: {source}")
        shutil.copy2(source, stage / filename)

    docs_source = ROOT / "docs"
    if docs_source.is_dir():
        docs_target = stage / "docs"
        docs_target.mkdir(exist_ok=True)
        for image in docs_source.glob("*.png"):
            shutil.copy2(image, docs_target / image.name)

    (stage / "RELEASE_NOTES.md").write_text(
        build_release_notes(version), encoding="utf-8"
    )
    write_version_file(version, stage / "VERSION.txt", _git_commit(ROOT))
    return stage


def zip_stage(stage: Path) -> Path:
    zip_path = DIST / f"{stage.name}.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(stage.parent).as_posix())
    return zip_path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_sha256(zip_path: Path) -> Path:
    checksum_path = zip_path.with_name(zip_path.name + ".sha256")
    checksum = sha256_file(zip_path)
    checksum_path.write_text(
        f"{checksum}  {zip_path.name}\n", encoding="ascii", newline="\n"
    )
    return checksum_path


def check_zip(zip_path: Path, stage: Path) -> list[str]:
    problems: list[str] = []
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
    for name in names:
        reason = is_forbidden_member(name)
        if reason:
            problems.append(f"{name}: {reason}")
    prefix = stage.name + "/"
    for required in REQUIRED_FILES:
        if prefix + required not in names:
            problems.append(f"ZIP 中缺少: {required}")
    if not any(name.endswith("/platforms/qwindows.dll") for name in names):
        problems.append("ZIP 中缺少 Qt qwindows.dll")
    if not any(name.endswith("/slurm_pulse/assets/logo.png") for name in names):
        problems.append("ZIP 中缺少 slurm_pulse/assets/logo.png")
    return problems


def _available_drive() -> str:
    for letter in "RSTUVWXYZ":
        candidate = f"{letter}:"
        if not Path(candidate + "\\").exists():
            return candidate
    raise SystemExit("找不到可用于路径脱敏的临时盘符")


def run_pyinstaller(version_file: Path, *, sanitize_paths: bool) -> int:
    env = os.environ.copy()
    env["SLURM_PULSE_VERSION_FILE"] = str(version_file)
    drive = ""
    cwd = ROOT
    if sanitize_paths and sys.platform == "win32":
        drive = _available_drive()
        subprocess.run(["subst", drive, str(ROOT)], check=True)
        cwd = Path(drive + "\\")
        if version_file.is_relative_to(ROOT):
            version_file = cwd / version_file.relative_to(ROOT)
        env["SLURM_PULSE_VERSION_FILE"] = str(version_file)
    try:
        command = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "slurm_pulse.spec",
        ]
        print("运行:", " ".join(command), "(cwd=%s)" % cwd)
        return subprocess.run(command, cwd=cwd, env=env, check=False).returncode
    finally:
        if drive:
            subprocess.run(["subst", drive, "/D"], check=False)


def _configure_stdout() -> None:
    """Keep Chinese build messages from crashing on cp1252 Windows consoles."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    _configure_stdout()
    parser = argparse.ArgumentParser(description="Build the Windows x64 portable ZIP")
    parser.add_argument(
        "--skip-build",
        action="store_true",
        help="Reuse the existing dist/slurm-pulse directory",
    )
    parser.add_argument(
        "--no-sanitize-paths",
        action="store_true",
        help="Do not remap the build directory to a temporary drive",
    )
    args = parser.parse_args(argv)

    version = assert_versions_match()
    print(f"slurm-pulse {version}")

    if not args.skip_build:
        version_file = build_windows_version_file(
            version, ROOT / "build" / "windows_version_info.txt"
        )
        sanitize_paths = (
            not args.no_sanitize_paths
            and sys.platform == "win32"
            and str(ROOT).lower().startswith(str(Path.home()).lower())
        )
        code = run_pyinstaller(version_file, sanitize_paths=sanitize_paths)
        if code != 0:
            print(f"PyInstaller 失败，退出码 {code}", file=sys.stderr)
            return code
    if not (APP_DIR / "slurm-pulse.exe").is_file():
        print(f"找不到打包结果: {APP_DIR / 'slurm-pulse.exe'}", file=sys.stderr)
        return 1

    stage = stage_package(version)
    # Local builds must not embed the developer's profile path.  On GitHub
    # Actions the runner's generic path can appear inside prebuilt Rust
    # extension modules (bcrypt/cryptography); it is not the developer's data.
    markers: list[str] = []
    if not os.environ.get("GITHUB_ACTIONS"):
        markers = [str(Path.home()), os.environ.get("APPDATA", "")]
    problems = check_package_tree(
        stage,
        required=REQUIRED_FILES,
        markers=markers,
        min_files=50,
    )
    if problems:
        print("发布包检查失败:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1

    zip_path = zip_stage(stage)
    problems = check_zip(zip_path, stage)
    if problems:
        print("ZIP 检查失败:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1

    checksum_path = write_sha256(zip_path)
    # Copy release notes next to the ZIP for the GitHub Release workflow.
    shutil.copy2(stage / "RELEASE_NOTES.md", DIST / "RELEASE_NOTES.md")

    size_mb = zip_path.stat().st_size / (1024 * 1024)
    print("")
    print("发布包已生成并通过内容检查:")
    print(f"  ZIP:    {zip_path}  ({size_mb:.1f} MiB)")
    print(f"  SHA256: {checksum_path}")
    print(f"  校验值: {checksum_path.read_text(encoding='ascii').split()[0]}")
    print(f"  暂存目录: {stage}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
