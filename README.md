# slurm-pulse

**A Windows tray companion for Slurm GPU clusters.** See who holds each GPU, how long your job has left, and get a Bark push when it finishes — without installing an agent on the cluster.

> **Windows x64 免安装版（推荐）**：从 [GitHub Releases](../../releases/latest) 下载
> `slurm-pulse-v0.1.0-windows-x64.zip`，解压后双击 `slurm-pulse.exe`。
> 不需要安装 Python，不需要命令行；Release 提供 SHA256 校验文件，ZIP 内附快速开始、许可证和第三方许可声明。
>
> **系统要求**：Windows 10/11 x64 · 能 SSH 登录的 Slurm 集群 · NVIDIA GPU（仅支持 NVIDIA）·
> v0.1 只连接一个 SSH host。登录节点看不到 GPU 时，GPU 页会显示“未知/不可见”，任务与节点分配仍可用。
>
> **监控限制**：只在程序运行时采集；退出程序或电脑休眠期间不会采集，恢复后只能补采
> `sacct` 回看窗口内的任务。

[中文说明](#中文说明) · [English](#english) · [快速开始](QUICKSTART.md) · [第三方许可](THIRD_PARTY_NOTICES.md)

![slurm-pulse 我的任务（默认页）](docs/screenshot-default.png)

<p align="center">
  <img src="docs/screenshot.png" width="49%" alt="概览" />
  <img src="docs/screenshot-gpu.png" width="49%" alt="GPU 按节点分组" />
</p>

<p align="center">
  <img src="docs/screenshot-events.png" width="49%" alt="事件记录" />
  <img src="docs/screenshot-detail.png" width="49%" alt="选中任务后的摘要侧栏" />
</p>

<p align="center">
  <img src="docs/screenshot-stale.png" width="49%" alt="数据过期时的明确提示" />
  <img src="docs/screenshot-paused.png" width="49%" alt="手动暂停自动刷新" />
</p>

<p align="center">
  <img src="docs/screenshot-solid.png" width="49%" alt="关闭玻璃后的实色界面" />
  <img src="docs/screenshot-refreshing.png" width="49%" alt="刷新时保留上一份数据" />
</p>

<p align="center">
  <img src="docs/screenshot-minimum-jobs.png" width="32%" alt="860×580 我的任务" />
  <img src="docs/screenshot-no-gpu.png" width="32%" alt="无 GPU 数据" />
  <img src="docs/screenshot-long-name.png" width="32%" alt="长任务名省略" />
</p>

## 中文说明

### 它解决什么问题

在实验室/公司集群上用 MobaXterm 提交 `sbatch` 任务后，通常会遇到三个问题：

1. 不知道任务什么时候跑完，只能反复 `squeue`；
2. 不知道哪张卡空着、哪张卡被别人占着；
3. `squeue %L` 只给“时限剩余”，不是“真实还要跑多久”。

`slurm-pulse` 把这三件事放进一个 Windows 托盘小工具里：

- **默认进入“我的任务”**：顶部工具栏显示应用、`user@host`、SSH 状态、最近成功采集时间、刷新/暂停/连接/设置；导航为“概览 / 我的任务 / GPU 资源 / 事件”。任务页优先回答“哪些任务在跑、进度和剩余时间是多少”；概览页保留统计块、运行中/排队中列表和 GPU 节点摘要，点击统计或列表项会跳到对应筛选结果。窗口大小、任务筛选、排序和选中任务会从本机设置恢复；
- **GPU 按节点分组**：节点名作为分组标题，每张卡以 GPU 编号和状态开头，利用率 / 显存 / 温度 / 占用者 / JobID 分层呈现；明确区分“Slurm 未分配且空闲”“已分配计算中”“已分配低利用”“数据未知/过期”；
- **Bark 通知**：任务开始、完成、失败、超时、取消，以及“占卡但空转”提醒；短任务可通过 `sacct` 补采，去重键包含任务开始时间；
- **只读 SSH + 主机密钥校验**：首次连接要求核对 SHA256 指纹，主机密钥变化始终拒绝，不会静默信任；
- **零服务端安装**：所有信息通过一条只读 SSH 连接采集，不装 daemon、不占 GPU。

### 为什么不是 nvitop / slurmtop / runmon

| 工具 | 能看卡 | 任务完成通知 | 日志 ETA | Windows 托盘 | 服务端免安装 |
|---|---|---|---|---|---|
| nvitop / nvtop / gpustat | ✅ | ❌ | ❌ | ❌ | ❌（需在服务器运行） |
| slurmtop | ✅ | ❌ | ❌ | ⚠️ 终端/网页 | ✅ |
| runmon | ⚠️ | ✅ | ✅ | ❌ | ❌（需装 agent） |
| hpc_notif | ❌ | ✅ | ❌ | ✅ | ❌（Slurm 专用） |
| **slurm-pulse** | ✅ | ✅ | ✅ | ✅ | ✅ |

`slurm-pulse` 的核心差异：用 `/proc/<pid>/cgroup` 把 GPU 进程映射到 Slurm JobID，所以每张卡能直接显示“谁的任务、什么任务、还要多久”，并把结果推到 iPhone 的 Bark。

### 环境要求

- Windows 10/11 x64（当前发布包只提供 x64；不支持 Windows ARM64）
- **Release ZIP 用户**：无需 Python、无需命令行、无需管理员权限
- **源码运行**：Python 3.11+
- 集群上有 Slurm（`squeue` / `scontrol` / `sacct`）
- SSH 能登录到一台**能执行 `nvidia-smi` 的机器**：
  - 如果登录节点能看到 GPU，直接用登录节点即可；
  - 如果登录节点看不到 GPU，把 SSH 主机设成某台 GPU 节点（需要能从你的 Windows 直连），或等 v0.2 的多节点模式。
- 仅支持 NVIDIA GPU。v0.1 是单 host 模式；登录节点看不到 GPU 时，GPU 面板会显示“未知/不可见”，但“节点分配”和“我的任务”仍然可用。

### 下载与安装

#### 方式一：Release ZIP（普通用户推荐）

1. 从 [GitHub Releases](../../releases/latest) 下载 `slurm-pulse-v0.1.0-windows-x64.zip` 和同名 `.sha256` 文件；
2. 可选校验：`Get-FileHash .\slurm-pulse-v0.1.0-windows-x64.zip -Algorithm SHA256`，与 `.sha256` 文件中的值比较；
3. 解压到有写权限的目录（不要直接在 ZIP 内运行），双击 `slurm-pulse.exe`；
4. 首次启动选择“连接服务器”或“先看演示（无需服务器）”。SSH 信息在窗口里填写，**不需要手动编辑配置文件**；Bark 通知可以跳过。

程序未做代码签名，首次运行可能触发 Windows SmartScreen；确认文件来自本项目 Release 后选择“更多信息 → 仍要运行”。

#### 方式二：源码运行（开发）

```powershell
git clone https://github.com/qqquan1/slurm-pulse.git
cd slurm-pulse
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[gui]"
slurm-pulse gui
```

### 第一次启动

- **连接服务器**：填写 SSH 主机、端口、用户名；密码默认只在本次会话使用，勾选“记住密码”才会保存到 Windows 凭据管理器，推荐改用 SSH key。
- **先看演示**：没有集群时点“先看演示（无需服务器）”，使用模拟数据预览界面；标题栏会持续显示“演示模式 · 模拟数据”。
- **Bark 可跳过**：通知配置是第 3 步的可选项，稍后可在“设置 → 通知”中填写。
- **主机指纹**：首次连接会显示服务器主机密钥的 SHA256 指纹，请通过集群文档或管理员核对；密钥变化时程序一律拒绝连接。
- 点击“连接并开始”会逐项测试 SSH / Slurm / GPU / 日志读取。SSH 未通过时不会保存配置；其他能力缺失会提示，GPU 或短任务补采可能受限。

### 快速开始（命令行 / 开发）

```powershell
# 1. 生成配置（开发时可选；GUI 首次连接也会自动保存）
slurm-pulse init

# 2. 编辑 %APPDATA%\slurm-pulse\config.toml，填 ssh.host / ssh.user / key_path

# 3. 如果使用密码登录（不推荐），把密码存进系统凭据管理器
slurm-pulse set-password
# 删除已保存的密码：
slurm-pulse set-password --forget

# 4. 检查 SSH、nvidia-smi、Slurm 命令
slurm-pulse doctor

# 首次连接会显示未知主机密钥的 SHA256 指纹和学习步骤。
# 核对无误后，交互式确认并写入 known_hosts：
slurm-pulse doctor --accept-host-key

# 5. 启动托盘
slurm-pulse gui
```

没有集群也可以先看界面：

```powershell
slurm-pulse --demo gui
```

### 配置示例

配置文件默认在 `%APPDATA%\slurm-pulse\config.toml`：

```toml
[ssh]
host = "gpu.example.com"
user = "alice"
port = 22
key_path = "~/.ssh/id_ed25519"
# false = 首次连接由你核对 SHA256 指纹后信任（一次性，写入应用自己的 known_hosts）；
# true  = 只接受已经存在于 known_hosts 的主机密钥，不弹首次确认。
# 无论取值如何，主机密钥发生变化都会拒绝连接。
strict_host_key = false

[monitor]
poll_interval = 30       # 秒
idle_util = 5            # 利用率低于 5% 视为空闲
idle_samples = 10        # 连续 10 次才提醒“占卡空转”
lookback_hours = 2       # sacct 回看窗口，用于补采短任务
log_tail_lines = 40
max_running_logs = 5

[notify]
# Bark key 不写在这里：在设置窗口中输入，保存到系统凭据管理器。
bark_server = "https://api.day.app"
bark_group = "slurm-pulse"
on_job_start = true
on_job_end = true
on_gpu_idle = false
include_details = false   # false = 通知只含任务名/ID/状态/耗时
```

### 数据目录与升级

所有用户数据都在 `%APPDATA%\slurm-pulse`，不在程序目录：

| 路径 | 内容 |
|---|---|
| `config.toml` | SSH 主机、端口、用户名、监控与通知开关；**不含密码或 Bark key** |
| `state.db` | 本机任务历史、事件与通知去重记录 |
| `known_hosts` | 本应用信任的 SSH 主机指纹（与应用绑定，不修改 `~/.ssh/known_hosts`） |

- **升级**：退出程序，用新版本文件夹替换旧版本即可；`config.toml`、`state.db` 和 `known_hosts` 会保留。程序不会删除未知字段；新版本缺失的配置项使用默认值。
- **卸载**：删除程序文件夹；如需同时清除本机历史，再删除 `%APPDATA%\slurm-pulse`。
- **凭据**：SSH 密码和 Bark key 保存在 Windows 凭据管理器（服务名 `slurm-pulse`），可在“设置 → 连接/通知”中删除。
- **发布包**：构建脚本会扫描并拒绝 `config.toml`、`state.db`、`known_hosts`、日志、缓存、私钥和本机用户路径，发布包不包含开发者的个人配置或真实凭据。

### 配置 Bark

1. iPhone 安装 [Bark](https://apps.apple.com/app/bark-customed-notifications/id1403753865)；
2. 打开 App，复制首页的 key；
3. 打开 slurm-pulse 的“设置 → 通知”，把 key 填入 Bark key（输入框默认遮蔽）；
4. key 会保存到系统凭据管理器，不会写入 `config.toml`。如果系统凭据库不可用，
   可以选择仅在本次会话使用；
5. 在设置窗口点“测试 Bark”，或运行 `slurm-pulse bark-test`。

如果你自建了 Bark server，把 `bark_server` 改成自己的 `https://` 地址。
程序拒绝 `http://`、带用户名密码的地址以及任何重定向。

### 界面与日常使用

打开窗口后，几秒内应该能回答四个问题：

1. **我的任务现在怎么样？** 应用默认进入“我的任务”。顶部工具栏左侧是应用与当前连接，右侧是 SSH 状态、最近成功采集时间、刷新倒计时和暂停/刷新/连接/设置；页头提供搜索、筛选、排序和“打开详情”按钮。任务区按“运行中 / 排队中 / 最近结束”分组，已结束只显示最近 8 条。任务名在首位，其后依次是 JobID、状态、进度、预计剩余、已运行和节点/GPU；长任务名省略显示，悬停可看全名。筛选、排序、选中任务和窗口布局会从本机设置恢复；任务和事件一样会从本机 SQLite 恢复历史：重启后、甚至首次连接失败时，“最近结束”仍会显示本机保存的已完成/失败任务，并明确标注为历史记录，不代表当前集群状态。概览页保留统计块、运行中/排队中列表和 GPU 节点摘要，点击统计或列表项会跳到对应筛选结果。
2. **进度和 ETA 从哪来？** 有可解析日志进度时显示进度条；没有时显示“暂无可解析进度”，详情中解释原因。预计剩余会标注“日志预测”或“Slurm 时限，非预测”；排队任务只显示 Slurm 预计开始时间（若有），剩余时间明确显示“暂不可估算”，不会把开始时间伪装成完成 ETA。详情面板和完整详情会显示“最近进度变化”时间，并说明进度长时间不变可能是预处理、I/O 等待或异常，单凭本机日志不能断定任务卡住。
3. **哪些 GPU 可用？** GPU 页按节点分组，节点名只出现在分组标题，每张卡以 GPU 编号和状态开头。卡片同时显示 Slurm 分配状态、nvidia-smi 利用率、显存、温度、占用者和关联 JobID。无数据时显示“未知/不可见”，不会当作 0%。注意：**Slurm 已分配不等于 GPU 正在计算；GPU 利用率低也不能单独说明它可以提交任务**。页面底部的“节点分配”表来自 `scontrol`，与实时 GPU 卡片分开呈现。
4. **数据是不是最新？** 顶部显示 SSH 状态、`user@host`、最近一次成功采集时间和下次刷新倒计时。刷新时保留上一份数据，只把状态标为“刷新中…”；只有首次加载才显示完整加载占位。自动刷新按 JobID 原地更新对应行，保持滚动位置、选中行、摘要侧栏和日志阅读位置；进度或 ETA 变化不会让任务换位，只有任务状态变化、任务出现/消失或你主动改筛选/排序时才按“运行中 → 排队中 → 最近结束”重排。采集失败时会出现黄色横幅“数据已过期”，说明最近成功采集时间、错误类型和建议操作；旧数据保留但被明确标记为过期，不会伪装成实时数据。
5. **暂停与后台运行？** 手动暂停后，工具栏“暂停”变为高亮“继续”，顶部显示“已暂停刷新”，底部说明数据不会自动更新；这与连接失败、数据过期是不同状态。首次关闭主窗口会提示程序仍在托盘运行，可勾选不再提示。程序退出或电脑休眠期间不会采集；恢复后会通过 `sacct` 补采最近 `lookback_hours` 小时内结束的任务，更早的终态无法补推。Bark 测试成功只表示通知渠道可用，不代表当前 SSH 或服务器监控正常。

宽窗口选中任务后，右侧会出现摘要侧栏，集中显示进度、最近进度变化、运行时长、预计剩余、时限、节点/GPU 和退出码，同时主表自动收起“已运行”“节点/GPU”两列；窄窗口则直接收起侧栏和次要列，保证任务名可读。页头的“打开详情”按钮始终可见（选中任务后启用），也可双击任务行或按 Enter 打开完整详情，查看任务元信息、日志尾部、本机事件记录、退出码和 ETA 依据。日志不可读、文件不存在、任务已结束或 SSH 断开时，详情面板会给出对应提示。日志只在本机显示，不会进入 Bark 通知；自动刷新不会重建已打开的详情对话框，日志滚动位置不会被重置。

### Liquid Glass、排版与响应式

- **控件层（玻璃）**：顶部工具栏、浮动导航胶囊和工具栏按钮。使用半透明暖白材质、1px 边缘高光和柔和投影；页面切换只播放 150ms 的选中指示滑动。玻璃背后只有简单的暖色背景，不叠加多层透明面板。
- **内容层（不透明）**：概览统计、任务表、任务行、GPU 卡片、节点表、事件、日志、侧栏和对话框。玻璃永远不会压在滚动表格或日志上，因此滚动内容始终按原始对比度阅读。
- **降级**：Qt/Windows 没有 Apple 原生 Liquid Glass 的实时折射、动态镜面和背景模糊接口，本项目不伪造这些效果。`SLURM_PULSE_GLASS=0`（或 `off`）会切换为完整实色工具栏与导航，布局和信息完全保留，见 `docs/screenshot-solid.png`。也可以在设置 → 监控中勾选“减少透明效果（实色界面）”，即时切换并记住选择。
- **字体层级**：`Microsoft YaHei UI` → `Microsoft YaHei` → `Segoe UI` 回退；页面标题 16pt/600、分区标题 11.5pt/600、正文 10pt、表格 9.5pt、辅助说明 8.5–9pt。JobID、时间、百分比和显存使用 Cascadia Mono/Consolas 等宽数字，普通中文不使用等宽字体。
- **响应式**：窗口宽度 <1080px 时收起任务侧栏；<940px 时再隐藏“已运行”和“节点/GPU”两列；概览在 <1060px 时从两列改为单列；GPU 卡片按宽度排成 1–4 列；<940px 时顶部收起刷新倒计时，但保留连接、更新时间和暂停/刷新/连接/设置。
- **状态表达**：任务状态同时有符号、文字和颜色，不只依赖颜色；GPU 卡片区分 Slurm 分配、实时利用率和“未知/不可见”；无进度显示“暂无可解析进度”，无可靠 ETA 显示“暂不可估算”；暂停、采集中、连接失败和数据过期分别有独立文案。

Bark 通知失败不会阻塞轮询；事件会留在本地 SQLite 中，下次轮询继续重试。

### 关于与诊断信息

- **入口**：托盘菜单 →“关于 slurm-pulse”，或“设置”窗口底部 →“关于 / 诊断”。
- **内容**：应用版本（当前 `v0.1.0`）、运行环境、数据目录、配置/数据库/known_hosts 状态、SSH 连接概况、凭据后端状态和最近错误类别。
- **脱敏**：默认隐藏服务器地址和用户名；勾选“包含服务器地址和用户名”后才显示。任何情况下都不包含密码、私钥或 Bark Key。
- **导出**：可直接“复制诊断信息”粘贴到 Issue，或“保存诊断文件…”生成 `.txt`。分享前建议再检查一遍。
- **命令行**：`slurm-pulse diagnostics -o diag.txt`；需要包含服务器地址和用户名时加 `--include-identity`。

### 诊断与故障排查

`slurm-pulse doctor` 和首次配置窗口会逐项检查：

| 检查项 | 失败时常见原因 | 可操作建议 |
|---|---|---|
| SSH 登录 / 主机密钥 | 网络、端口、用户名、私钥、密码错误；未知或变化的主机密钥 | 核对 SHA256 指纹；检查 VPN、端口、key 路径；密码可用 `slurm-pulse set-password` 保存 |
| `squeue` / `scontrol` | 登录 shell 没加载 Slurm 模块 | 在集群上执行 `module load slurm` 或确认命令在 PATH |
| `nvidia-smi` / 可见 GPU | 登录节点没有 GPU 或未安装驱动 | 把 `ssh.host` 指向能执行 `nvidia-smi` 的 GPU 节点；节点分配仍可单独使用 |
| `sacct` | 集群关闭 accounting | 不影响运行中任务；短任务补采不可用 |
| 日志读取 | 家目录/日志文件权限、`hidepid`、共享存储未挂载 | 检查文件权限、StdOut 路径和共享存储挂载 |
| Bark | key、server、网络错误 | 检查 Bark key 和 `bark_server`；日志不会发送到 Bark |

认证失败、连接超时、DNS 解析失败、端口拒绝、主机密钥不可信、远端缺少命令会显示为不同类别，并附带不同的处理建议。

### ETA 是怎么算的

不会瞎猜，按优先级降级：

1. **日志里的 tqdm 剩余时间**：`37%|...| 370/1000 [02:12<03:48]` → `约 3 分 48 秒（日志预测）`；
2. **日志进度速率**：用两次轮询之间的 `Epoch x/y` 或 `step x/y` 变化算速率；
3. **单样本回退**：任务已运行时长 × 剩余比例（仅当日志进度 ≥ 5% 且已跑 > 60s）；
4. **Slurm 时限**：显示 `≤ 2 小时（Slurm 时限，非预测）`，明确标注这是 deadline，不是预测；
5. **没有可靠来源**：显示“暂不可估算”，不会用空进度条或 0% 冒充估算结果。

对于排队任务，预计开始时间和排队原因分两行显示，例如第一行 `12-08 19:30 开始`，第二行 `资源不足`；如果 Slurm 没给开始时间，就只显示排队原因。详情侧栏和完整详情中的“ETA 依据”会解释当前数值来自日志、历史、Slurm 时限还是无法估算。

### 通知规则与去重

- **首次启动基线**：第一次见到的任务只记录，不通知。这样首次启动不会把历史任务全部当作“新完成”推送。
- **短任务补采**：每隔一会儿轮询一次 `squeue`；如果任务在两次轮询之间开始并结束，`sacct` 会补采到终态。只有 **结束时间晚于上一次成功轮询** 的终态任务才产生通知，历史任务不会重复推送。
- **应用重启 / 离线期间结束**：应用把上次成功采集时间保存在 SQLite 中。重启后如果发现之前活跃的任务已经终止，会发一次通知，并在正文中注明“应用在此期间没有成功采集到状态（可能未运行或连接中断）；终态由 sacct/squeue 补采”。如果任务结束时间早于 `lookback_hours` 回看窗口，`sacct` 看不到它，此时**不会猜测性通知**，也不会把它伪装成确定完成。
- **去重**：事件写入本地 SQLite，`dedupe_key` 包含 JobID、任务开始/提交时间和终态。同一任务同一终态只通知一次；Bark 发送失败时保留事件，下次轮询重试。
- **JobID 重用**：Slurm 可能复用数字 JobID。程序用 `Start`/`Submit` 时间区分新的运行；旧终态事件不会抑制新任务的完成通知。
- **通知内容**：只有任务名、ID、状态、耗时、节点、退出码；不包含日志。

### 它是怎么工作的

每次轮询只执行一条只读 shell 脚本，采集：

- `nvidia-smi --query-gpu` / `--query-compute-apps`：GPU 利用率、显存、温度、PID；
- `ps -o user,etime,comm`：PID 对应用户和已运行时长；
- `/proc/<pid>/cgroup`：从 `job_<id>` 提取 Slurm JobID；
- `squeue` / `scontrol show job` / `scontrol show node`：任务、时限、节点、GRES 分配；
- `sacct`：补采两次轮询之间结束的短任务，并读取 `Start` / `Submit` 时间用于去重和识别 JobID 重用。

所有命令都是只读的，不 `scancel`、不写服务器文件、不装 agent。SSH 只执行这条采集脚本和 `tail` 日志，不执行用户输入的命令。

### 安全与隐私

- **只读**：不会修改、删除、取消服务器上的任何任务或文件，也不会提交任务；
- **密码默认不保存**：不勾选“记住密码”时只在本次会话内存中使用；勾选后保存到系统凭据管理器（Windows Credential Manager / SecretService / KWallet / macOS 钥匙串），配置文件里没有密码；
- **拒绝不安全凭据后端**：keyring 只接受上述系统凭据后端；不可用、保存失败或删除失败会在界面明确提示，不会回退到明文文件或自制加密；
- **凭据按主机 + 端口 + 用户名隔离**：不同端口或用户名不会串用密码；旧版无端口标识的记录只在 22 端口安全迁移；
- **SSH key 优先**：推荐使用 key 或 agent，但不会因此跳过主机指纹校验；
- **不上传日志**：日志只在本机内存/界面上显示，不会发到任何第三方；
- **Bark 通知最小化**：默认只发任务名、ID、状态和耗时；节点、分区、退出码等详情需要在设置中开启，通知不包含用户名、服务器地址、目录、命令、日志或认证信息；
- **错误信息脱敏**：SSH 密码和 Bark key 的原始形式、URL 编码形式和短密码会在进入界面/错误信息前替换为 `***`，异常链也不会把原始凭据带出来。

#### 主机密钥：不再静默信任

旧版本在 `strict_host_key = false` 时使用 Paramiko 的 `AutoAddPolicy`，会静默接受任何未知主机密钥。这会让首次连接和中间人攻击无法区分。现在改为：

- **`strict_host_key = false`（默认，首次使用信任）**：未知主机密钥不会自动写入。程序显示密钥类型和 `SHA256:` 指纹，要求你通过独立渠道核对后点击“信任并记住”；确认后写入 `%APPDATA%\slurm-pulse\known_hosts`。这是一次性操作。
- **`strict_host_key = true`**：只接受已经存在于系统或应用 `known_hosts` 的密钥；未知密钥直接拒绝，不弹确认。
- **密钥变化**：无论配置取值如何，已保存的密钥与新密钥不一致时一律拒绝连接，并显示“已保存指纹 / 当前指纹”。程序不会自动替换旧记录。

核对指纹的常用方法：

```powershell
# 在能访问集群的机器上查看服务器公钥指纹（把 host/port 换成你的）
ssh-keyscan -p 2223 gpu.example.com | ssh-keygen -lf -

# 或者直接询问集群管理员 / 查看集群文档中的 host key 指纹
```

确认一致后，既可以在连接窗口点“信任并记住”，也可以手动把 `ssh-keyscan` 的输出追加到：

```
%APPDATA%\slurm-pulse\known_hosts
```

如果服务器更换了密钥，请先向管理员核实，再删除旧记录：

```powershell
ssh-keygen -R "[gpu.example.com]:2223"
```

然后删除 `%APPDATA%\slurm-pulse\known_hosts` 中对应主机的旧行，重新连接。

> **升级说明**：从旧版本升级且配置里仍是 `strict_host_key = false` 的用户，第一次连接会多一次指纹确认；这是有意为之，不是连接故障。如果主机密钥已经在 `~/.ssh/known_hosts` 中，则不会弹窗。`strict_host_key = true` 的用户行为不变：unknown key 仍然拒绝。

### 已知限制

- **只在程序运行时监控**：退出程序后不会采集；关闭主窗口只是隐藏到托盘，托盘“退出”才会停止。
- **电脑休眠/睡眠期间不采集**：恢复后只能通过 `sacct` 补采回看窗口内的任务，更早的终态无法补推。
- **平台**：当前只发布 Windows x64；未在 Windows ARM64 上验证。
- **未签名**：exe 没有代码签名，SmartScreen 可能提示；请只从本项目 Release 下载并核对 SHA256。
- **单 host**：v0.1 只采集一个 SSH host，不做多节点采集；
- **仅 NVIDIA**：不支持 AMD/Intel GPU；
- **登录节点看不到 GPU**：只有 Slurm 分配信息，没有实时利用率；GPU 页会明确显示“未知/不可见”；
- **集群未报告 GresUsed**：部分集群的 `scontrol show node` 不返回 `GresUsed`（或只返回 `(null)`）。此时 GPU 页底部的节点表显示“分配未知”，不会把 GPU 误报为全部空闲；这不是 SSH 权限问题，普通用户也能读取 `scontrol show node`；
- **主机密钥变化需要人工处理**：程序拒绝变化后的密钥，不会自动轮换。确认管理员更换密钥后，需要删除旧 `known_hosts` 记录再重连；
- **首次连接需要人工确认**：无图形界面的服务器上可用 `slurm-pulse doctor --accept-host-key` 交互确认，或手动预置 `known_hosts`；
- **离线期间结束的任务**：只有 `sacct` 回看窗口（`lookback_hours`，默认 2 小时）内的终态记录才能补发通知；超出窗口时不会猜测性通知，也不会报告为确定完成；
- **任务直接消失**：如果任务从 `squeue` 消失且 `sacct` 没有记录（例如 accounting 被清理），界面不会伪造终态，也不会发完成通知；
- **进程映射**：如果 `/proc/<pid>/cgroup` 因 `hidepid` 或权限不可读，GPU 进程可能无法映射到 JobID；
- **`sacct` 关闭**：两次轮询之间结束的短任务可能漏报；
- **ETA 格式**：依赖 tqdm、`Epoch x/y`、`step x/y` 等常见日志格式；自定义进度条需要适配；
- **数据过期提示**：SSH 失败时界面保留最后一次成功数据并标记“数据已过期”，但不会自动清空旧任务/GPU 卡片；请以状态栏和横幅为准。

程序不会自动取消或提交 Slurm 任务，不安装服务器端 agent，也不扩大远端权限。

### Roadmap

- v0.2：多节点采集（SSH 到 compute nodes）、日志 ETA 正则可配置、历史耗时中位数；
- v0.3：抢卡（目标卡空闲提醒/自动提交）、多集群、Linux/macOS 托盘；
- 后续：AMD GPU、Web 面板、Prometheus exporter。

### 开发

```powershell
pip install -e ".[gui,dev]"
pytest
```

项目结构：

```
src/slurm_pulse/
  collector.py   # 远程只读采集
  parsers.py     # nvidia-smi / squeue / scontrol / sacct 解析
  eta.py         # 日志进度与 ETA
  tracker.py     # 状态变化 -> 通知事件
  notifier.py    # Bark
  service.py     # 编排
  ui.py          # PySide6 页面与组件
  ui_theme.py    # 设计令牌、集中 QSS 与玻璃控件
  tray.py        # 托盘控制器
```

界面截图与尺寸回归：

```powershell
python tools/make_screenshot.py           # 1280×800、960×680、860×580、空数据、无 GPU、过期、长任务名
python tools/make_screenshot.py --solid   # SLURM_PULSE_GLASS=0 的实色降级
$env:QT_SCALE_FACTOR="1.5"; python tools/make_screenshot.py --hidpi
```

### 发布（维护者）

> 首次发布使用标签 `v0.1.0`；Release 工作流只创建草稿，公开由维护者手动完成。

- **普通提交 / PR**：`.github/workflows/ci.yml` 只安装依赖并运行测试，不打包、不发布。
- **版本标签**：标签名必须是 `v<version>`（例如 `v0.1.0`），且与 `src/slurm_pulse/__init__.py`、`pyproject.toml` 一致；测试会检查版本一致性。
- **标签工作流**：`.github/workflows/release.yml` 先测试，再在 Windows 上运行 `python tools/build_release.py`，生成 `slurm-pulse-v0.1.0-windows-x64.zip`、同名 `.sha256` 和 `RELEASE_NOTES.md`。
- **Release 草稿**：只有 `release` job 拥有 `contents: write`；它使用 `gh release create --draft` 创建草稿并附加 ZIP、校验文件和更新说明。工作流不会自动公开 Release，也不代替你推送标签。
- **本地构建**：`python tools/build_release.py`；已有 `dist/slurm-pulse` 时可加 `--skip-build` 只重新打包。
- **发布包检查**：构建脚本会拒绝 `config.toml`、`state.db`、`known_hosts`、日志、缓存、私钥和本机用户路径，并检查 Qt 平台插件和图标是否齐全。

### License

MIT · 第三方组件许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)

---

## English

> **Windows x64 portable build**: download `slurm-pulse-v0.1.0-windows-x64.zip` from
> [GitHub Releases](../../releases/latest), verify it with the attached SHA256 file,
> unzip and run `slurm-pulse.exe`. No Python installation or command line is required.

**slurm-pulse** is a Windows tray app for Slurm GPU clusters. It opens on **My Jobs**, showing name, status, progress and ETA first, with filter, sort and a visible "Open details" action; the filter, sort, selected job and window layout are remembered. The overview page shows connection health, last successful poll, running/pending/recent jobs and per-node GPU occupancy; GPU cards are grouped by node and separate Slurm allocation from nvidia-smi utilization. It maps GPU processes to Slurm job IDs via `/proc/<pid>/cgroup`; estimates remaining time from tqdm/epoch/step logs; and sends Bark notifications when your job starts, finishes, fails or times out. It uses a single read-only SSH connection and installs nothing on the cluster.

Auto-refresh updates rows in place by JobID, keeping scroll position, selection, the summary panel and an open log dialog untouched; progress/ETA ticks never reorder rows, and old data stays visible with a "refreshing" marker. Manual pause, connection failure and stale data are shown as distinct states. Closing the window hides it to the tray after a one-time explanation (which can be suppressed), including the fact that monitoring stops while the app is closed or the PC sleeps and only the `sacct` lookback window can be backfilled.

The desktop UI keeps all reading content on opaque, high-contrast surfaces. A restrained translucent "glass" material is used only for the top toolbar, the floating navigation capsule and a few toolbar controls; Qt on Windows has no native backdrop-refraction API, so no fake refraction is used. Set `SLURM_PULSE_GLASS=0`, or enable "reduce transparency" in Settings → Monitoring, for the complete solid fallback.

### Quick start

**Portable ZIP (recommended):** unzip, run `slurm-pulse.exe`, then choose a server or
the demo mode in the first-launch window. SSH settings are entered in the dialog;
you do not need to edit `config.toml`. Bark is optional and can be skipped.

**From source:**

```powershell
pip install -e ".[gui]"
slurm-pulse init
# edit %APPDATA%\slurm-pulse\config.toml
slurm-pulse doctor
# First connection shows an unknown host-key SHA256 fingerprint.
# Verify it out-of-band, then save it:
slurm-pulse doctor --accept-host-key
slurm-pulse gui
```

Try it without a cluster:

```powershell
slurm-pulse --demo gui
```

### Host keys and notifications

- Unknown host keys are never accepted silently. With `strict_host_key = false` the app shows the SHA256 fingerprint and asks for confirmation, then stores it in the app-specific `known_hosts`. With `strict_host_key = true` the key must already be present. A changed key is always rejected.
- The first launch records existing jobs as a baseline and does not replay history.
- Terminal jobs discovered via `sacct` are announced only when their end time is later than the previous successful poll. Short jobs and jobs that end while the app is closed are covered within the lookback window; otherwise the app reports the limitation instead of guessing.
- Event dedupe keys include JobID plus start/submit time, so Slurm JobID reuse cannot suppress a new run's completion event.
- When SSH polling fails, the old data stays visible but is marked stale with the last successful collection time and an actionable error hint.

### Limitations

- Monitoring runs only while the app is running; closing it or sleeping the PC stops collection, and only the `sacct` lookback window can be backfilled.
- The portable executable is unsigned, so Windows SmartScreen may warn on first launch.
- Windows x64 only in this release.
- Single SSH host in v0.1; live GPU telemetry requires `nvidia-smi` on that host.
- NVIDIA only.
- Log-based ETA understands tqdm, `Epoch x/y` and `step x/y`.
- `sacct` is used to catch short jobs that finish between polls; if it is disabled or the lookback window does not cover the offline period, a completion cannot be reported reliably.
- A changed host key requires manual verification and removal of the old `known_hosts` entry.

MIT licensed.
