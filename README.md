# PA-Init

**Palo Alto 防火墙初始化与自动化工具**（Windows 桌面工具，PySide6 + Console/SSH）

新设备开箱、恢复出厂、管理口参数下发、配置备份与恢复，这些步骤本来要在串口终端里一条条敲。PA-Init 把这些流程做成界面操作：填好参数、点一下，程序自己盯串口、认设备提示、退出 ZTP、登录改密、下发配置并提交。

> 实测环境：PA-440 / PAN-OS 10.2.14-h1，Windows + USB 转串口（9600-8-N-1），管理口直连 PC 网卡。
> 项目当前版本：**v0.7.1**。方式二（忘记密码 / 维护模式）已按决定**搁置、暂未启用**。

---

## 目录

1. [功能一览](#1-功能一览)
2. [环境与依赖](#2-环境与依赖)
3. [快速开始](#3-快速开始)
4. [界面导览（红框截图）](#4-界面导览红框截图)
5. [怎么用：典型工作流](#5-怎么用典型工作流)
6. [参数默认值与规则](#6-参数默认值与规则)
7. [内置流程细节](#7-内置流程细节)
8. [配置备份、恢复与审计日志](#8-配置备份恢复与审计日志)
9. [目录结构](#9-目录结构)
10. [安全边界与注意事项](#10-安全边界与注意事项)
11. [常见问题](#11-常见问题)
12. [版本与验证记录](#12-版本与验证记录)

---

## 1. 功能一览

| 能力 | 说明 |
|---|---|
| Console 串口连接 | COM 枚举、波特率选择、实时终端（已清洗 ANSI 控制序列） |
| SSH 连接 | Paramiko，可选接受未知主机密钥；Console/SSH 参数按模式隔离显示 |
| Console 自动登录 + 自动改密 | 设备已开机（ZTP 退出或未退出都行），左侧填出厂 `admin` / `admin`，点「Console 自动登录」，程序按设备提示自动完成 `Enter old → Enter new → Confirm password` 改密，新密码默认 `Password123` 并回填到「当前密码」框 |
| 开机 ZTP 自动退出 | 检测 ZTP 提问 → `yes` → 二次确认 `y`，设备重启到标准模式，**无需再敲 `set system ztp disable`** |
| 加电前预配置 | 参数先填好 → 等设备加电 → 自动退 ZTP、登录改密、写入参数、commit、回读核对 |
| 恢复出厂（已知密码） | `request system private-data-reset`，与"开机退 ZTP"绑定为一个动作，不多重启一次 |
| 一键恢复出厂 + 初始化 | 重置 → 退 ZTP → 登录改密 → 下发初始化参数 → commit → 核对 |
| 只恢复出厂 | 重置 → 退 ZTP → 登录改密，**不写任何配置** |
| 管理口参数下发 | hostname / IP / 掩码 / 网关 / 主备 DNS / 主备 NTP，自动生成 CLI 命令、预览、复制、下发 + commit |
| 配置备份与恢复 | 通过本机 TFTP 导出 `running-config.xml`、导入 Candidate、保存 config diff、CLI 配置提取 |
| 审计日志与脱敏 | 自动记录 `.log` + `.jsonl`，密码 / `phash` / API key 脱敏，XML 载荷不入日志 |
| 忘记密码（维护模式） | ⛔ **暂未启用**，代码保留在 `core/maint_flow.py`，界面有醒目的不可用横幅 |

---

## 2. 环境与依赖

### 仓库里不含什么

**本项目不上传任何运行环境与依赖文件**：

- 不含 `.venv/`（约 700 MB 的虚拟环境）
- 不含 `__pycache__/`、`.pyc`
- 不含运行产物 `logs/`（审计日志）、`backups/`（配置备份）
- 不含临时测试脚本、临时截图（`_` 开头的文件）

这些由 `.gitignore` 排除，**由本地脚本自动创建**，详见下节。

### 两个 bat 脚本分别做什么

| 脚本 | 作用 | 什么时候用 |
|---|---|---|
| `检查Python环境.bat` | 只做两件事：`where python`（看 PATH 里有没有 Python）、`python --version`（看版本），然后 `pause` 停住让你看结果。**不安装任何东西、不创建环境** | 第一次运行前、或启动失败时排查"Python 装没装" |
| `启动PA-Init.bat` | 完整的启动器：找 PATH 里的 `python` → 若无 `.venv` 则 `python -m venv .venv` → 升级 pip → `pip install -r requirements.txt` → `.venv\Scripts\python.exe main.py` | 每次启动程序 |

也就是说：**依赖不用手动装**。第一次双击 `启动PA-Init.bat` 会自动建虚拟环境并装好依赖，之后每次启动会复用 `.venv`（只是再跑一次 pip，很快）。装不上或 Python 不在 PATH 时，先双击 `检查Python环境.bat` 看它输出什么。

> 启动器提示要求 **Python 3.12 x64**，安装时勾选 *Add python.exe to PATH*。实际上 3.10+ 一般也能跑，但按 3.12 走最省事。

### 依赖清单（`requirements.txt`）

| 包 | 版本约束 | 用途 |
|---|---|---|
| `PySide6` | `>=6.7,<7` | 界面（Qt for Python） |
| `paramiko` | `>=3.4,<5` | SSH 连接与命令通道 |
| `pyserial` | `>=3.5,<4` | Console 串口读写 |
| `psutil` | `>=5.9,<8` | 枚举本机网卡 / IPv4，给 TFTP 地址作参考 |

---

## 3. 快速开始

```
1. 装好 Python 3.12 x64（勾选 Add python.exe to PATH）
2. 双击 检查Python环境.bat   → 确认能看到 python 路径和版本号
3. 双击 启动PA-Init.bat      → 自动建 .venv、装依赖、启动界面
4. 用 USB 转串口线接设备 Console 口，在左侧选 COM 口和波特率 9600，点「连接 Console」
```

**注意**：PuTTY / SecureCRT / 其他终端软件会和本程序**抢同一个 COM 口**。用 PA-Init 时把它们关掉，否则会报 `PermissionError: 拒绝访问` 或读不到设备回显。

---

## 4. 界面导览（红框截图）

下面所有截图的**红框 + 编号**都标出了"这一步是干什么的"，编号与文字说明一一对应。

![界面总览](docs/screenshots/01-overview.png)

**图 1 · 整体界面（默认 Console 模式，实时 CLI 终端页）**

| 编号 | 区域 | 干什么 |
|---|---|---|
| ① | 连接参数 | 选连接方式、用户名、当前密码、Console COM、波特率；点「连接 Console」/「断开连接」，或「Console 自动登录」。Console 与 SSH 的参数**按模式自动隔离** |
| ② | 功能页签 | 六个页签：实时 CLI 终端 / 初始化参数 / 预配置（加电前）/ 配置备份与恢复 / 恢复出厂 / 版本说明 |
| ③ | 实时终端 | 设备原始回显（已剔除 ANSI 控制序列、合并碎片化回显）；命令用蓝色 `$` 标出，成功/告警/错误分色 |
| ④ | 手动命令输入 | 登录后可直接敲 PAN-OS 命令（如 `show system info`）；「隐藏输入」用于输密码，「发送命令」发送 |
| ⑤ | 本机网卡列表 | 列出本机所有网卡的 IPv4，用来判断该把「本机 TFTP IPv4」填成哪个地址 |

![SSH 模式](docs/screenshots/06-ssh-mode.png)

**图 2 · 切到 SSH 模式**：① 连接区只显示 SSH 需要的参数（管理 IP、端口、用户名、当前密码、接受未知主机密钥）；Console COM、波特率、刷新 COM、Console 自动登录全部隐藏，避免误导。

![终端输出](docs/screenshots/07-terminal.png)

**图 3 · 终端排版**：① 设备回显（一段连续输出只打一个时间戳，ANSI 控制序列不会显示成 `[K` 乱码）；② 手动命令输入行。

---

## 5. 怎么用：典型工作流

### 场景 A —— 新设备加电前预配置（最推荐）

**适用**：设备还没上电，希望加电后自动把管理口参数全部写进去。

![预配置页](docs/screenshots/03-prestage.png)

| 编号 | 步骤 |
|---|---|
| ① | 先在「初始化参数」页把 IP / 掩码 / 网关 / DNS / NTP 填好（留空则用默认值），回到本页看「参数摘要」确认，并填「重置后新密码」 |
| ② | 点「开始：等待设备加电并自动写入」，确认参数清单与 commit 提示 |
| ③ | **现在给设备上电**。状态行会显示当前阶段 |

程序自动跑完 6 个阶段：

```
1/6 监听 Console，等设备上电输出（最长 30 分钟）
2/6 开机 → 若弹 ZTP 提问：自动 yes → 二次确认 y → 设备清配置重启到标准模式
3/6 等 login: → 出厂 admin/admin 登录 → 强制改密
4/6 configure → 写入 hostname / IP / 掩码 / 网关 / DNS / NTP（自动先 type static）
5/6 commit → 轮询作业（auto-commit 未完成时等 30 秒重试）
6/6 回读 hostname / ip-address / netmask / ip-assignment / 版本核对
```

真机结果：约 **8.4 分钟**，`ok: True`，8 条命令 commit 成功。

---

### 场景 B —— 已知密码，一键恢复出厂 + 初始化

**适用**：设备在用，想清空重配，一步到位。

![恢复出厂页](docs/screenshots/04-reset.png)

| 编号 | 步骤 |
|---|---|
| ① | 方式一：确认「重置后新密码」，点红色按钮「一键：恢复出厂 + 下发初始化参数」，手输 `RESET` 二次确认 |
| ② | 方式二（忘记密码）：⛔ **暂未启用**，橙色横幅标明不可用，按钮全部灰化 |

流程：恢复出厂 → 开机 ZTP 自动 `yes`/`y` → 出厂账号登录改密 → 下发「初始化参数」页的配置 → commit → 核对。约 **8~15 分钟**。

### 场景 C —— 只恢复出厂，不写配置

同一个区域 ① 里的第二个按钮「只恢复出厂 + 跳过 ZTP（不下发初始化参数）」。同样要手输 `RESET` 确认。

完成后设备是**出厂状态**：方式一之后管理口为 `192.168.1.1/24` 静态，PC 不在该网段时 SSH / TFTP / Web 会不可达，只能走 Console，或再下发一次参数。

### 场景 D —— 单独下发初始化参数

![初始化参数页](docs/screenshots/02-init-params.png)

| 编号 | 步骤 |
|---|---|
| ① | 填管理口参数；灰色占位文字就是默认值，**光标点进去就消失**，不填即按默认下发 |
| ② | 「生成命令预览」查看将要执行的 PAN-OS CLI 命令（每项会标注「（默认）」或「（不设置）」），也可「复制命令」 |
| ③ | 「下发到防火墙并 commit」：需手输 `COMMIT` 二次确认，程序执行 set 命令 + commit + 轮询作业状态 |

> 改管理口 IP 会让 SSH 会话断开，此操作建议走 Console。

### 场景 E —— 配置备份与恢复

![配置备份与恢复页](docs/screenshots/05-backup.png)

| 编号 | 步骤 |
|---|---|
| ① | 填「本机 TFTP IPv4」（参考左下角 ⑤ 网卡列表，要与设备管理口同网段）和备份目录 |
| ② | 「一键导出 running-config.xml」把设备当前配置经 CLI + 本机 TFTP 拉到本地；「选择 XML 导入」把文件加载成 Candidate Configuration，并保存 `config diff` |
| ③ | 「CLI 配置提取（Web 页面不可用时）」：直接提取 CLI 格式配置留档（展示用，不能直接 load） |

**导入不会自动 commit** —— 加载到 candidate 后，请自行在终端看差异、确认后再提交。

### 场景 F —— 设备已开机（不管 ZTP 退没退）：出厂账号一键登录并自动改密

**适用**：设备已经通电放着（新机刚上电，或恢复出厂后），ZTP 提示已经退出或还没退出都行。不想自己盯着屏幕敲 `admin`、`Password:`、`Enter old password`、`Enter new password`、`Confirm password`。

![自动登录并自动改密](docs/screenshots/08-auto-change-password.png)

| 编号 | 做什么 |
|---|---|
| ① | 左侧「用户名」填 `admin`、「当前密码」填 `admin`（出厂默认）；连接方式选 Console |
| ② | 点「Console 自动登录」 |
| ③ | 程序按设备实际提示自动应答：`Password:` → `Enter old password :` → `Enter new password :` → `Confirm password :`，全程不用人工输入 |
| ④ | 终端底部给出 `[INFO] 设备已改密，新密码已回填到「当前密码」框` 与 `[SUCCESS] 检测到 PAN-OS CLI 提示符；首次密码设置/修改流程已完成` |

要点：

- **不管设备当前有没有退出 ZTP 都能用**：若还停在 ZTP 提问，流程会自动回答 `yes` → `y`，等设备重启到标准模式后再继续登录；若 ZTP 已经退出，直接走登录
- **自动改密规则**：设备要求改密时一律使用默认新密码 `Password123`（`core/panos_config.DEFAULT_NEW_PASSWORD`）；改密成功后回填到左侧「当前密码」框（可点眼睛查看）。若当前密码恰好也是 `Password123`，会自动改用 `Password1231`
- 密码不写日志：终端只显示 `[当前密码已发送，内容隐藏]` / `[新密码已发送，内容隐藏]` 等占位
- 登录成功后可直接点「读取设备信息」，或去「初始化参数」页下发参数
- 若日志出现 `[ERROR] ... Login incorrect`：说明「当前密码」框里不是设备现在的密码；改成 `admin` 再点一次即可（截图里第一次就是密码填错，第二次输入 admin 后成功）

---

## 6. 参数默认值与规则

不填就按这些值下发（灰色占位文字，值定义在 `core/panos_config.DEFAULT_INIT_PARAMS`）：

| 项 | 默认值 |
|---|---|
| Hostname | `PA-T_KAS` |
| 管理口 IP | `192.168.1.111` |
| 子网掩码 | `255.255.255.0` |
| 默认网关 | `192.168.1.1` |
| 首选 DNS | `223.5.5.5` |
| 备用 DNS | `114.114.114.114` |
| 首选 NTP | `ntp.aliyun.com` |
| 备用 NTP | `time.windows.com` |

其他规则：

- 可选字段（网关 / 备用 DNS / 备用 NTP）**确实不想设置**时，在框里填 `-` 或 `无`（否则留空会被补成默认值）
- 下发时自动插入 `set deviceconfig system type static`，兼容出厂 DHCP 的管理口
- 参数会先校验：hostname 字符集（允许字母数字、下划线、连字符）、IPv4 合法性、连续掩码、网关同网段、DNS 必须 IPv4、主备不能重复
- 设备强制改密时统一使用 `DEFAULT_NEW_PASSWORD`（`Password123`，定义在 `core/panos_config.py`）；若当前密码恰好也是它，会自动改用 `Password1231`。所有密码框都有「眼睛」按钮可显示明文

---

## 7. 内置流程细节

| 机制 | 说明 |
|---|---|
| ZTP 自动退出 | 开机提问 `Do you want to exit ZTP mode ... (yes/no)[no]?` → `yes`；随后 `Do you want to continue (y/n)?` → `y`。**只发"答案 + `\r`"**，多发一个空回车会让设备重画提问、导致回答错位。兜底保留 `set system ztp disable`，但界面不暴露 |
| 强制首次改密 | 新设备首次登录、恢复出厂后登录，设备都要求改密；手动「Console 自动登录」或一键流程都会自动完成（`Enter old → Enter new → Confirm password`），成功后回填到「当前密码」框 |
| commit | PAN-OS 10.x 是异步作业：提交后 `Ctrl+C` 返回命令行，再 `run show jobs id N` 轮询；若设备 auto-commit 未完成导致拒绝，等 30 秒重试 |
| 终端清洗 | 剔除 CSI/OSC 转义与 NUL，维护"当前行"缓冲 + CR 状态机，还原逐字符回显的行重画；一段连续输出只打一个时间戳 |
| 登录中间态自愈 | 登录前先 `Ctrl+C` + 回车打断 `Password:` / `Enter new password:` / `Confirm password` 等中间态，避免把用户名当密码发出去 |

---

## 8. 配置备份、恢复与审计日志

- 导出/导入走 **PAN-OS CLI + 本机 TFTP（UDP/69）**，不依赖防火墙 Web 页面
- 设备必须能访问你填的「本机 TFTP IPv4」；建议先用左下角网卡列表确认同网段地址
- 每次运行自动在 `logs/` 生成 `PA-Init_<时间戳>.log` 与 `.jsonl`
- 密码、`phash`、`api_key` 会脱敏为 `[REDACTED]`，XML 配置载荷用占位符代替，不写入审计日志
- `logs/`、`backups/` 都是运行产物，不入库

---

## 9. 目录结构

```
PA-Init/
├── main.py                     # 入口
├── 启动PA-Init.bat             # 启动器：建 .venv、装依赖、启动
├── 检查Python环境.bat          # 只检查 python 是否在 PATH 与版本
├── requirements.txt            # 4 个依赖
├── .gitignore                  # 排除依赖、缓存、运行产物
├── connections/                # Console / SSH 驱动
├── core/                       # 流程、登录状态机、配置命令、TFTP、审计、worker
├── gui/                        # 界面（主窗口、终端控件、密码框）
├── docs/screenshots/           # 带红框标注的界面截图
├── README.md                   # 本文件
├── CHANGELOG.md                # 版本变更记录（含各次真机验证细节）
└── REPORT_v0.5.0.md            # 早期功能清单与测试报告
```

`core/maint_flow.py` 是已搁置的维护模式流程代码，保留但不启用。

---

## 10. 安全边界与注意事项

- **危险操作要二次确认**：下发配置需手输 `COMMIT`；恢复出厂需手输 `RESET`
- **不做自动回滚**：commit / 重置前请自行确认参数
- 方式二（忘记密码 / 维护模式 Factory Reset）**当前版本不可用**，界面有橙色横幅明确提示
- PuTTY 等终端软件不能与 PA-Init 同时占用同一个 COM 口
- Console 模式下不会显示 SSH 参数，SSH 模式下不会显示串口参数
- 恢复出厂后设备会回到出厂账号 `admin/admin`（首次登录强制改密），管理口地址会变，见场景 C 说明
- 改管理口 IP 可能让 SSH 会话中断，此类操作建议走 Console

---

## 11. 常见问题

| 现象 | 原因 / 处理 |
|---|---|
| 启动时报 `Python was not found in PATH` | 双击 `检查Python环境.bat` 看 `where python` 输出；装 Python 3.12 x64 并勾选 *Add python.exe to PATH* |
| 连串口报 `PermissionError: 拒绝访问` | 关掉 PuTTY / 其他终端软件，或确认 COM 口号没选错 |
| 终端显示 `[K` 之类乱码 | 当前版本已清洗 ANSI；若仍出现，请提 issue 附上日志片段 |
| 登录反复 `Login incorrect` | 恢复出厂后设备 auto-commit 未完成、账号还没就绪，程序会自动重试（5 次，间隔 75 秒），等一会儿即可 |
| commit 提示 auto-commit 未完成 | 正常，程序等 30 秒后重试并轮询作业状态 |
| TFTP 导出/导入没反应 | 检查「本机 TFTP IPv4」是否与设备管理口同网段、UDP/69 没被防火墙拦、备份目录可写 |
| 导入后配置没生效 | 导入只加载到 Candidate，不会自动 commit；需自行确认并提交 |
| 恢复出厂后设备 ping 不通 | 方式一之后是 `192.168.1.1/24`，方式二（维护模式）之后是 DHCP 无地址；用 Console 或下发参数切静态 IP |

---

## 12. 版本与验证记录

- 当前版本 **v0.7.1**（方式二搁置）
- 各版本的改动、真机验证数据与踩坑细节见 [`CHANGELOG.md`](CHANGELOG.md)
- 早期功能清单、功能验证结果、待改造项见 [`REPORT_v0.5.0.md`](REPORT_v0.5.0.md)
- 关键真机结果摘录：一键恢复出厂+初始化约 8.7 分钟、加电前预配置 8.4 分钟、只恢复出厂 5.5 分钟、维护模式流程 18.3 分钟，均为 `ok: True` 且配置 commit 成功
