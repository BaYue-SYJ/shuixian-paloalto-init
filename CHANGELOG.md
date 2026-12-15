# PA-Init v0.1.4

Palo Alto Firewall Initialization & Automation Toolkit — Windows desktop prototype.

## v0.1 功能
- Windows 网卡枚举（psutil）
- COM 串口枚举（pyserial）
- SSH 交互式 Shell 连接（Paramiko）
- Console 串口交互连接
- 读取 PAN-OS 设备信息：`show system info`
- 读取接口信息：`show interface all`
- 实时显示命令、设备回显、连接状态
- 终端手动输入命令（Console 登录可在终端输入用户名/密码）
- 登录确认后才允许读取设备信息，避免未登录就发送 show 命令
- 初始化参数表单：Hostname、管理口 IP/掩码/网关、DNS、NTP
- 初始化参数预览（只预览，不下发）
- Console 登录与首次改密助手：支持 admin/admin 登录，并在识别到改密提示时自动设置新密码（默认预填 Password123）
- 本版本**只读**，不会修改配置、不会 Commit、不会清除设备配置

## Windows 安装与运行
建议 Python 3.11/3.12 64-bit。

```powershell
cd PA-Init-v0.1
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
python main.py
```

如果 PowerShell 阻止激活脚本，可直接运行：
```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

## SSH 连接
1. 在“设备连接”页选择 SSH。
2. 填写管理口 IP、端口、用户名、密码。
3. 点击“连接 SSH”。
4. 登录成功后点击“读取设备信息”。

首次连接默认使用系统 SSH known_hosts 校验；为方便首次实验，界面提供“接受未知主机密钥”选项。生产环境建议关闭该选项并预先维护 known_hosts。

## Console 连接
1. 使用 USB 转串口线连接 PA Console。
2. 选择检测到的 COM 端口。
3. 默认 9600 / 8-N-1，可按现场实际调整。
4. 点击“连接 Console”。
5. 根据提示输入用户名、密码；登录后点击“读取设备信息”。

## Console 登录说明
连接 Console 只代表串口打开成功，不代表已登录 PAN-OS。请在实时 CLI 终端中按设备提示输入用户名和密码；输入密码前勾选“隐藏输入”。登录后点击“我已登录 PAN-OS CLI”，再点击“读取设备信息”。

## 重要说明
- v0.1 不执行任何配置命令。
- SSH 交互终端使用 Paramiko `invoke_shell()`；串口使用 pyserial。
- 串口登录提示和终端提示符因设备版本/现场环境而异，必要时可在终端区手动输入命令。
- `show interface all` 的输出可能较长；当前版本原样显示回显，不做复杂解析。
- 真实设备测试前，请先在实验环境验证串口参数、账号权限及 SSH 主机密钥策略。

## 项目结构
```text
PA-Init/
├── main.py
├── requirements.txt
├── gui/
│   ├── main_window.py
│   └── terminal_widget.py
├── core/
│   └── workers.py
└── connections/
    ├── ssh_driver.py
    └── console_driver.py
```

## 后续版本
v0.2：参数表单、设备能力探测、只读配置快照与差异预览。
v0.3：配置计划生成、Dry Run、人工确认。
v0.4：分阶段执行、Commit、回读验证与报告。


## v0.7.2 SET 命令导出/导入 + XML 导入提速（真机验证）

### SET 命令导出（替换原「CLI 配置提取 XML 展示」）
- 原来导出的是 CLI 展示格式（多段 `<response>` + 命令回显），根本无法 `load config`，已废弃
- 新做法：操作模式 `show config running` 取到的是花括号嵌套格式 → `curly_to_set` 转成 `set ...` 命令清单（txt）
- 转换要点：剥离 `devices/<name>`、`vsys/<name>` 前缀；vsys 下空占位跳过；`[ a b]` 规范成 `[ a b ]`；规则块 `name <uuid>` 只留 name；无值叶子保留（`type static`、`virtual-wire` 等有效项）
- 真机对照（PA-440 / 10.2.14-h1，同一份配置）：转换输出 109 条 vs 设备 configure 模式 `show` set 格式输出 109 条 —— 集合完全一致
- 若人还停在 configure 模式，先自动 `exit` 回操作模式再导出

### SET 批量导入（小批量预发）
- 每批 8 条连发，再发一条标记命令（`run show system info | match sw-version`），以它的输出出现判定整批执行完 —— 不受回显折行/屏幕重绘影响，也不依赖提示符计数
- 真机：109 条用 128 秒（旧逐条模式约 1.5 秒/条以上）；成功 101、跳过 8（空占位）、失败 0；导入后 `run show config diff` 为空（候选与 running 一致）
- 空占位（`set shared application` 等无值叶子）设备回 `Invalid syntax`，归为「跳过」不算失败
- 不自动 commit；set 只新增/覆盖，不删除快照里没有的项

### 原生 XML 导入提速
- `load config from` 改成按提示符判定完成（原先靠"静默 1.5 秒"，大配置会提前往下走）；超时 900 秒，每 10 秒打一次进度
- 导入完成后默认不再自动执行 `run show config diff`（大配置 diff 几十 KB 起，9600 串口输出很慢，原 90 秒超时还会截断文件）；界面新增复选框「导入后生成 config diff」，勾选后超时放宽到 1800 秒
- TFTP 传输等待 30s → 300s

真机验证（PA-440，candidate 先 `revert config` 清空后）：导出 109 条 → 批量导入 128s（101 成功 / 8 跳过 / 0 失败）→ `run show config diff` 空。

## v0.7.1 方式二（忘记密码）搁置

按老板决定，先把 v0.7.0 的维护模式全自动流程**搁置、不开放**：

- 界面「方式二」区块加醒目的橙色横幅「⛔ 暂未启用 · 维护模式 Factory Reset 流程当前版本不开放」
- GroupBox 标题灰化带〔暂未启用〕；开始按钮、三个维护菜单按键全部灰化并禁用
- 说明文字改为灰色，指引用户改走设备面板维护模式或方式一
- `core/maint_flow.py` 与 `MaintenanceResetWorker` 代码**保留不删**，方便以后重新启用

搁置原因：真机验收中引导菜单/维护工具导航受 boot-once 标志与设备中间态干扰，
需要更严格的场景化验证；在验证闭环前不把该入口暴露给使用者。

## v0.7.0 忘记密码：维护模式 Factory Reset 全自动（真机跑通）

界面「恢复出厂 → 方式二」启用，新增 `core/maint_flow.py` + `MaintenanceResetWorker`。
一条流程 7 个阶段：

| 阶段 | 动作 |
|---|---|
| 1/7 | 等设备上电 → 引导菜单 `PANOS (maint-sysroot0/1)` → `Down + Enter` 进 initramfs 维护模式 |
| 2/7 | 欢迎页 Enter(Continue) → 主菜单按**反显标记**定位第 3 项 `< Factory Reset >` → Enter |
| 3/7 | 确认屏 `Down x3` 高亮 `< Factory Reset >` 按钮 → Enter 执行（校验 Scrub 未勾） |
| 4/7 | 等 `Factory Reset Status: Success` |
| 5/7 | 成功屏定位 `< Reboot >` → Enter |
| 6/7 | 开机 ZTP 提问自动 `yes` → `y` → 出厂 admin/admin 登录并强制改密 |
| 7/7 | 可选下发「初始化参数」+ commit；回读核对 |

### 真机摸出来的维护工具细节（PA-440 / 10.2.14-h1）

- 引导菜单 5 秒内出现；**Enter 单独按不进维护模式**，要 `Down + Enter` 选 maint-sysroot1
- 欢迎页只有一个 `< Continue >`；底栏 `Q=Quit, Up/Down=Navigate, ENTER=Select, ESC=Back`
- 主菜单 13 项横向排列，高亮用反显 `ESC[0;1;7m` 标记；`< Factory Reset >` 是第 3 项
- **确认屏默认焦点在镜像单选框**，不是按钮；`Down x3` 才高亮 `< Factory Reset >`，
  第 4 次是 `< Advanced >`。之前按 2 次就回车 → 完全没反应，就是这个原因
- 所有导航都靠"反显标记"确认当前高亮项，**绝不盲按 Enter**
- 成功屏 `< Back >< Reboot >` 不会自动重启，必须选中 Reboot

### 真机端到端结果

用 `debug system maintenance-mode` 制造维护模式重启（等价于断电上电看到引导菜单），
之后完全交给 `MaintenanceResetFlow`：

```
ok: True
message: 维护模式恢复出厂完成（未下发配置）。
设备当前：hostname=PA-440，管理口=unknown/unknown（dhcp），PAN-OS 10.2.14-h1
耗时: 18.3 分钟
```

日志里可核对：`维护菜单导航 2/8：当前高亮 < Factory Reset >`、
`[SUCCESS] 已触发维护模式 Factory Reset`、`Factory Reset Status: Success`、
`维护菜单导航 1/8：当前高亮 < Reboot >`。

### 一个重要差别

`private-data-reset`（方式一）之后管理口是 **static 192.168.1.1/24**；
维护模式 Factory Reset（方式二）之后管理口是 **DHCP、无地址**。
所以方式二不勾选下发时，设备不会有管理 IP，SSH/TFTP/Web 都不可达，只能用 Console，
或勾选「重置完成后下发初始化参数」让程序切静态 IP。

## v0.6.4 Console / SSH 参数按模式隔离

以前两种模式共用一张表单，Console 模式下也能看到「管理 IP」「端口」「接受未知 SSH 主机密钥」，
容易让人以为 Console 也要填这些。现在按模式只显示相关项：

| 模式 | 显示 | 隐藏 |
|---|---|---|
| Console | 连接方式、用户名、当前密码、Console COM、串口波特率、刷新 COM、Console 自动登录 | 管理 IP、端口、接受未知主机密钥 |
| SSH | 连接方式、管理 IP、端口、用户名、当前密码、接受未知主机密钥 | Console COM、串口波特率、刷新 COM、Console 自动登录 |

## v0.6.3 去掉「改密用新密码」

理由：新设备首次上线、恢复出厂后，设备**都强制要求改密**，不存在"设备不要求改密"的场景，
所以没必要在连接表单里再放一个输入框。

规则：手动「Console 自动登录」遇到强制改密时，统一使用 `DEFAULT_NEW_PASSWORD`（`Password123`，
定义在 `core/panos_config.py`）。若当前密码恰好也是它（设备会拒绝同密码），自动改用 `Password1231`。
改密成功后会把新密码回填到「当前密码」框，可点眼睛查看。

需要为某次重置指定不同密码时，仍可用「恢复出厂」/「预配置」页里的「重置后新密码」。

连接表单从 9 行减到 7 行：

```
连接方式 / 管理 IP / 端口 / 用户名 / 当前密码 / Console COM / 串口波特率 (+ 接受未知主机密钥)
```

## v0.6.2 精简连接表单

| 去掉 | 理由 |
|---|---|
| 「首次登录后自动修改密码」勾选框 | 恢复出厂后设备**强制**改密，勾不勾选都会改；设备不强制时勾着反而会动现网密码。留着只制造歧义（v0.5.4 的登录报错就是它引起的） |
| 「网卡（只读枚举）」下拉框 | 左下角「本机网络适配器」已列出全部网卡与 IPv4，纯重复；真正需要填 IP 的是「配置备份」页的 TFTP 地址 |

保留但改名：

- 「新密码」→ **「改密用新密码」**，加 tooltip：只在设备要求设置/修改密码时使用（如恢复出厂首次登录），设备不强制时不会下发

`Console 自动登录` 不再读勾选框，一律按"允许改密"处理（设备不要求就什么都不会发生）。

## v0.6.1 恢复出厂页两个入口

| 按钮 | 做什么 | 是否写配置 |
|---|---|---|
| 一键：恢复出厂 + 下发初始化参数 | 重置 → 开机退 ZTP → 登录改密 → 写 IP/DNS/NTP → commit → 核对 | ✅ |
| 只恢复出厂 + 跳过 ZTP | 重置 → 开机退 ZTP → 登录改密 → 核对设备状态 | ❌ |

两个入口都内置「开机 ZTP 提问自动 yes → y」，所以都不需要单独再退 ZTP、也不会为此多重启。

真机验证（PA-440，只恢复出厂那条）：

```
ok: True
message: 已恢复出厂（未下发配置）。
设备当前：hostname=PA-440，管理口=192.168.1.1/255.255.255.0（static），PAN-OS 10.2.14-h1
耗时: 5.5 分钟
后续验证：`set deviceconfig system hostname PA-440` 未被 ZTP 拦截
`show system info` 里 zero-touch-provisioning: Disabled
```

注意：只恢复出厂完成后设备在 `192.168.1.1/24`，如果 PC 不在同一网段，SSH/TFTP/Web 都会不可达，需要走 Console 或再下发一次参数。

## v0.6.0 恢复出厂与退出 ZTP 合并为一步

去掉了「只恢复出厂」「只退出 ZTP」两个单独按钮。理由：恢复出厂后设备重启时必然弹 ZTP 提问，
程序在开机阶段就回答 `yes` → `(y/n)` → `y`，**等于顺手把 ZTP 退掉了**；再单独点一次
`set system ztp disable` 只会让设备多重启一轮。

现在「恢复出厂」页只有一个动作：

```
一键：恢复出厂 + 下发初始化参数
  ① private-data-reset（确认 y）
  ② 开机 → 弹 ZTP 提问 → 自动 yes → 二次确认 y → 设备清配置重启到标准模式
  ③ 出厂 admin/admin 登录 → 强制改密用「新密码」完成
  ④ 下发初始化参数 → commit → 回读核对
```

内部仍保留 `set system ztp disable` 作为兜底（万一开机没抓到提问），但界面上不再暴露。

顺带解决一个隐患：以前「只恢复出厂」执行完设备会回到 192.168.1.1 而失去网络可达性；
现在这个半截动作不存在了，重置必然伴随参数回写。

## v0.5.4 恢复出厂后"强制改密"导致登录报错

现象：点「只恢复出厂」后去登录，日志出现
`设备要求首次设置新密码，但未启用自动改密`，再点一次又变成 `Password does not match`。

两个原因：

1. **恢复出厂后设备强制要求改密**，而「首次登录后自动修改密码」默认不勾选 → 登录流程直接判失败
2. 失败后设备停在 `Enter new password:` / `Confirm password` 中间态（这些提示**不回显**，屏幕看着是空的），
   再点登录就把用户名当密码发过去，越试越乱

修法：

| 改动 | 说明 |
|---|---|
| 强制改密不再失败 | 设备要求设新密码时，即使未勾选也会用「新密码」完成，并记一条 WARNING 说明原因（否则根本登不进去） |
| 登录前先"会话归一" | 无条件 `Ctrl+C` + 回车打断任何中间态，确认回到 `login:` 再发用户名 |
| 勾选框加说明 | tooltip 写明：恢复出厂后被强制改密时不受此勾选影响 |

真机验证（PA-440，恢复出厂状态）：

- 未勾选自动改密 + 当前密码 `admin` + 新密码 `Password123` → 登录成功，日志明确写出"设备强制要求改密，已用「新密码」完成"
- 人为把设备停在 `Password:` 提示后再点登录 → 自动打断中间态并登录成功

## v0.5.3 终端乱码修复（ANSI 清洗 + 行重画还原）

一键下发时终端满屏 `[K`、命令被切成碎片。原因不是设备，而是串口流的三个特性没处理：

| 现象 | 原因 | 修法 |
|---|---|---|
| 出现 `[K` 字样 | 设备发 `ESC[0K`（擦除到行尾）等 ANSI 序列，被当作普通文字显示 | 剔除 CSI/OSC/单字符 ESC/NUL |
| `run ` `run set ` `run set cli ` 越堆越长 | 逐字符回显，每敲一个字符就用 `\r` 回行首重画整行，被当成"追加" | 维护当前行缓冲：`\r\n` 换行提交，单独 `\r` 视为重画（清空重来） |
| 一行被拆成好几段、每段一个时间戳 | 每读到一个 chunk 就打一行日志 | 一段连续输出只在首行打时间戳，静默 900ms 另起一段 |

额外的两个细节：

- 转义序列可能被 chunk 边界切开，所以**整行提交时再清一遍**（逐块匹配会漏）
- `\r\n` 也可能被切开，用"CR 状态位"等下一个字符再判断，避免把整行误清空（这曾导致 `show jobs` 数据行整行消失）

验证方式：抓真机原始回显字节（含 `ESC[0K` 与逐字符重画），原样回放到控件里比对——输出无 `[K`、无重复碎片、命令行与输出分行清晰。

## v0.5.2 参数默认值改为"占位提示"

- 初始化参数不再预填实值，改成**灰色占位文字**（如 `PA-T_KAS（默认）`），点进输入框自动消失，不挡输入
- 留空 = 用默认值；想跳过某一项（网关 / 备用 DNS / 备用 NTP）就在框里填 `-` 或 `无`
- 生成预览 / 预配置摘要里会标出每项是 `（默认）` 还是 `（不设置）`，避免填过之后分不清
- 默认值集中在 `core/panos_config.DEFAULT_INIT_PARAMS`，改一处即可

## v0.5.1 交互改进

| 改动 | 说明 |
|---|---|
| 终端排版 | 以前串口回显每个碎片都打一行 `[时间] [DEVICE]`，输出被切碎读不懂；现在一段连续设备输出只打一个时间戳、后续自然续写，800ms 无数据才另起一段 |
| 初始化参数默认值 | Hostname `PA-T_KAS`、IP `192.168.1.111`、掩码 `255.255.255.0`、网关 `192.168.1.1`、DNS `223.5.5.5` / `114.114.114.114`、NTP `ntp.aliyun.com` / `time.windows.com` |
| 连接方式默认 | Console（原来是 SSH） |
| 首次登录改密 | 默认不勾选 |
| 密码明文切换 | 所有密码框（当前密码、新密码、恢复出厂新密码、预配置新密码）都加"眼睛"按钮，点一下切换明文/密文 |
| Hostname 校验 | 放宽允许下划线（设备实测接受 `PA-T_KAS`） |

## v0.5.0 加电前预配置（新设备上电即自动写入）

新增「预配置（加电前）」页签：参数先填好 → 点开始 → 给设备加电 → 程序自动跑完 6 个阶段。

| 阶段 | 动作 |
|---|---|
| 1/6 | 监听 Console，等设备上电输出（最长 30 分钟） |
| 2/6 | 开机 ZTP 提问 → `yes` → `(y/n)` → `y`（设备清配置重启到标准模式） |
| 3/6 | 等 `login:` → 出厂 admin/admin 登录 → 首登改密 |
| 4/6 | `configure` → 写 hostname/IP/掩码/网关/DNS/NTP（自动 `type static`） |
| 5/6 | `commit` → 轮询作业（auto-commit 未完成会等 30 秒重试） |
| 6/6 | 回读 hostname / ip-address / netmask / ip-assignment / 版本 |

真机结果（PA-440）：**8.4 分钟**，`ok: True`，8 条命令 commit 成功，
设备 `PA-440 / 192.168.140.50/24 static`，全程未用 `set system ztp disable`。

真机又逼出两个 bug（已修）：

1. **等加电阶段读到的开机输出被丢弃** —— 里面往往已经带着 ZTP 提问，丢掉之后开机阶段永远等不到提问。
   修：`stage_wait_power` 用 `_pending_boot` 把缓冲移交给 `_wait_login_prompt`。
2. **重启前的旧提示符被误判成"已启动完成"** —— 缓冲里残留 `admin@PA-440>`，会让流程在设备还没起来时就去登录。
   修：见到 `stopping pan software / restarting system / private data reset begin` 就丢弃旧缓冲，只看重启后的输出。

完整测试报告见 `REPORT_v0.5.0.md`（含功能清单与待改造项）。

## v0.4.2 开机 ZTP 提问自动回答（yes → y）

新设备出厂开机、以及恢复出厂重新开机时，控制台都会停在：

```
Zero touch provisioning (ZTP) of the firewall is in progress.
Do you want to exit ZTP mode and configure your firewall in standard mode (yes/no)[no]?:
```

以前要等设备起到登录提示、再敲 `set system ztp disable`（会再重启一次）。现在改成**开机阶段直接回答**：

```
(yes/no)[no]?:  → yes
Warning: You have selected to provision the firewall in standard mode.
Do you want to continue (y/n)?:  → y
→ 设备清空配置并重启到标准模式
```

### 真机踩到的关键点：必须发单字符 + `\r`

第一次接入时用了 `send_line("yes")`（内部发 `\r\n`），设备把多出来的空回车当成无效答案，**把 `(y/n)` 那题顶掉并重画 ZTP 提问**，结果是看起来"回答过了"，实际仍在 ZTP，后面还是要 `set system ztp disable`。

真机定点验证（PA-440）：

| 发送方式 | 设备反应 | ZTP 是否退出 |
|---|---|---|
| `yes\r\n` + `y\r\n` | `(y/n)?:` 后立刻重画 ZTP 提问 | ❌ 仍在 ZTP（配置命令被拦） |
| `yes\r` + `y\r` | 正常出现 `(y/n)?:`，回答 y 后重启 | ✅ 标准模式，`set deviceconfig system hostname` 正常接受 |

修正：新增 `factory_reset.send_boot_answer(driver, answer)`，统一发 `answer + "\r"`（串口）；SSH 场景回退到 `send_line`。

### 覆盖范围

- 一键「恢复出厂 + 初始化」的启动等待阶段（`init_flow._wait_login_prompt`）
- 单独点「Console 自动登录」时，若设备正停在 ZTP 提问（`login_flow` 预检）

两级回答都最多重试 2 次，避免异常设备把流程卡死；`set system ztp disable` 的兜底仍然保留，作为万一没答上时的后手。

### 真机结果对比（同一台 PA-440）

| 版本 | 开机 ZTP 处理 | 是否用到 `set system ztp disable` | 总耗时 |
|---|---|---|---|
| 修正前（`\r\n`） | 回答被吞，实际仍在 ZTP | ✅ 用到了（多一次清配置重启） | 14.0 分钟 |
| 修正后（`\r`） | `yes` → `y`，正常退出 | ❌ 未触发 | **8.7 分钟** |

两次都是 `ok: True`，最终设备 `PA-440 / 192.168.140.50/24 static`、8 条命令 commit 成功。
省下的 5 分钟就是"不用等登录后再敲命令、再重启一次"的时间。

## v0.4.1 合并「配置备份与恢复 + 审计日志」（PA-440 真机验证）

把 v0.4.0 的新功能并进本工程（保留原有的一键恢复出厂/初始化流程），新增「配置备份与恢复」页签。

### 真机实测结果

设备：PA-440 / PAN-OS 10.2.14-h1 / serial 021201117468。
链路：PC USB 网卡 `192.168.140.160` ↔ 设备管理口 `192.168.140.50/24`（后改，见下）。

| 功能 | 结果 |
|---|---|
| 一键导出 running-config.xml | ✅ 设备回 `Sent 11894 bytes`，落盘 378 行，根节点 `<config version="10.2.0" …>`，2.5 秒 |
| 选择 XML 导入候选配置 | ✅ `tftp import … Received 11894 bytes` → `load config from` → 设备回 `Config loaded from pa-init-import.xml` |
| 差异检查 | ✅ 把 XML 里 hostname 改成 `PA-440-DIFFTEST` 再导入，diff 正确显示 `- hostname PA-440;` / `+ hostname PA-440-DIFFTEST;`；running 未被改动 |
| CLI XML 提取 | ✅ 16254 字节 / 1122 行（展示格式，含多个 `<response>` 块，不可直接 load） |
| 审计日志 | ✅ `logs/PA-Init_<时间戳>.log` + `.jsonl` 双写；`phash`/`password`/`api_key` → `[REDACTED]`，XML 载荷整段替换为占位符 |
| 导入后未 commit | ✅ 全程未提交；最后用 `load config from running-config.xml` 把候选恢复成与现网一致 |

### 真机暴露并修掉的两个问题

1. **`show config diff` 在配置模式下是 `Invalid syntax`**，必须写 `run show config diff`
   （设备上确认该命令存在：`show config ?` → `> diff  Diff running and candidate configuration`）。
   原代码直接写 `show config diff`，导致导入明明成功（`Config loaded`）却被判为失败。
2. **CLI XML 提取把串口逐字符回显一起存进文件**：`admin@PA-440> set ` 之类的碎片混进 XML。
   已加清洗（去提示符碎片、去 `[edit]`、压空行、去命令行回显），并把"每 100 字节一条日志"改成 3 秒节流。

顺带修的界面文案：提示里漏出的 `**不会自动 Commit**` markdown 星号。

### 网络前提（这次踩过的坑）

- 设备管理口原本是 `192.168.1.1/24`，而 PC 的 USB 网卡是 `192.168.140.160/24`（静态、无网关）。
  两边跨网段，**PC ping 到的 192.168.1.1 其实是 WLAN 侧的另一台设备**；设备自己 ping PC 也是 `Destination Host Unreachable`。
- 因为同一台 PC 的 WLAN 也在 `192.168.1.0/24`，把网卡也配成 192.168.1.x 会造成同网段双接口，所以改为**把设备管理口改到 192.168.140.50/24**（`set deviceconfig system type static` + `ip-address` + `netmask` + commit）。
- Windows 防火墙三个 profile 都是关闭状态，UDP/69 未被拦；TFTP 服务绑定 `0.0.0.0:69` 正常。
- **TFTP 的"本机 IPv4"必须填设备能访问到的那个地址**（本例 `192.168.140.160`），不是随便一个网卡地址。

### 仍然存在的限制

- CLI XML 提取产物是"展示留档"，不能用于恢复；恢复请用 TFTP 原生 XML。
- 导入只替换 Candidate，不自动 commit（设计如此）。
- `load config from` 的源文件是设备自己保存的配置名；TFTP 导入会先落到 `/tmp/cli.tmp.*` 再以指定文件名保存。

## v0.3.1 一键流程真机跑通（PA-440，4 次迭代）

最终结果：`ok: True`，8 条命令 commit 成功，**耗时 14.5 分钟**，设备回到
`PA-440 / static 192.168.1.1/255.255.255.0 / DNS 223.5.5.5+8.8.8.8 / NTP aliyun+windows`。

真机把三处只在实机上才出现的坑逼了出来，都已修：

| 第几次 | 现象 | 真实原因 | 修法 |
|---|---|---|---|
| 1 | commit 报"没有返回可识别的作业号" | 恢复出厂/退 ZTP 后设备在跑 **auto-commit**，期间手动 commit 被拒：`Commit job was not queued since auto-commit not yet finished successfully` | commit 失败检测到 auto-commit 就等 30 秒重试，最多 8 次 |
| 2 | 同上，重试没触发 | 我把 `auto-commit` 加进了 collect 的停止标记，读到该词就返回，后半句 `not queued …` 还没到 | 去掉该停止标记，改成"出现 auto-commit 且没有作业号"即判定重试 |
| 3 | 轮询 `run show jobs id N` 超时 300 秒，但设备上 job 4 其实是 **FIN OK** | 命令输出超过终端高度，进了 **less 分页器**，卡在 `HELP -- Press RETURN for more`，轮询读不到作业结果 | 下发前先 `set cli pager off`；轮询时若命中 `press return for more / q when done`，发 `q` 退出后重试 |
| 4 | — | — | ✅ ok: True |

### 真机观察到的时序（供以后判断是否"卡住"）

| 事件 | 经验耗时 |
|---|---|
| `private-data-reset` → 重启到 `login:` | 约 3~4 分钟 |
| 重启后 `admin/admin` 能登录 | 约 **2~5 分钟**后才稳定（自动提交窗口，期间 `Login incorrect`） |
| ZTP 模式下 `set` 被拒 | 一推就报，立刻可判定 |
| `set system ztp disable` → 重启到标准模式 | 约 4~5 分钟 |
| commit 作业 | 30~70 秒（auto-commit 未完成时会被拒，需等 1~2 分钟） |

所以 15 分钟左右是正常值；登录阶段反复 `Login incorrect` 属预期，别急着手动干预。

## v0.3.0 一键「恢复出厂 + 初始化」（已知密码路径）

把之前分散的两步合成一条流程，界面上就是「恢复出厂」页那个红色大按钮。

### 一次点击跑完 5 个阶段

| 阶段 | 动作 | 失败处理 |
|---|---|---|
| 1/5 | `request system private-data-reset` → 自动回 `y` → 等重启 | 等不到 `(y/n)` 提示就停下报错，不盲发 |
| 2/5 | 等设备启动到 `login:`（最长 10 分钟） | 超时提示检查电源/串口 |
| 3/5 | 出厂 `admin/admin` 登录，首次强制改密为「重置后新密码」（默认 Password123） | 最多 5 次尝试、每次间隔 75 秒——覆盖"自动提交没跑完登不进"的窗口期 |
| 4/5 | 下发「初始化参数」页的 IP/掩码/DNS/NTP 并 commit | 命中 **ZTP 错误** → 自动 `set system ztp disable` → 确认 `y` → 等重启 → 重新登录 → **自动重试下发一次** |
| 5/5 | `show system info` 核对 hostname / 管理口 / ip-assignment / 版本，结果带进完成弹窗 | — |

参数校验不过时不会硬下发：弹窗会列出问题，本轮只做恢复出厂。

### 保留的两个手动兜底

「只恢复出厂」和「只退出 ZTP」还在，正常走一键流程不需要点。

### 忘记密码路径

按你的要求先不做：界面里「方式二」按钮已置灰并标注"暂未启用"，代码保留（`BootWatcher` + 维护模式按键），等这条稳定后再启用。

### 代码结构（为复用做的拆分）

```
core/login_flow.py      Console 登录/首次改密状态机（可同步调用）
core/config_runner.py   进配置模式 → 逐条 set → commit → 轮询作业；ZTP 识别与退出
core/init_flow.py       一键流程编排：5 个阶段 + ZTP 重试
core/workers.py         薄封装成 QThread（DeviceReader / ConfigPusher / KnownPasswordInitWorker / …）
```

`ConfigPusher` 和 `ConsoleLoginWorker` 现在都是薄壳，逻辑集中在上面前三个文件，避免"下发能跑但一键流程走另一套代码"的分叉。

### 自测

用脚本化假控制台跑通整链路（含 ZTP 分支），发送序列与真机一致：

```
private-data-reset → y → admin/admin → 改密 → configure → set... → （ZTP 被拒）
→ exit → set system ztp disable → y → 重启 → 再登录 → configure → 8 条 set → commit
→ run show jobs id 7 → exit → show system info
```

## v0.2.3 真机跑通"已知密码"恢复出厂（PA-440 实测）

在 PA-440（serial 021201117468 / 10.2.14-h1）上实跑了一遍，全链路结果：

| 阶段 | 实际结果 |
|---|---|
| `request system private-data-reset` | 设备提示 `Are you sure you want to continue? (y or n)`，程序自动回 `y` |
| 重置执行 | `Stopping PAN Software` → 重启 → `Private Data Reset Begin … End` |
| 重置后状态 | hostname 回 `PA-440`，PAN-OS 与内容包保留，admin/admin 需首登改密 |
| 登录 | 重启后一段时间内 `admin/admin` 会 `Login incorrect`（自动提交未跑完），等约 2 分钟即可 |
| 下发配置 | `已下发 8 条命令并提交成功`，管理口恢复 `192.168.1.1/24 static` |

### 这次真机暴露的两个新坑（已修）

1. **重置后设备会停在 ZTP（零接触配置）模式**，所有配置命令被拒：
   ```
   Server error : Zero Touch Provisioning (ZTP) is in progress. Configuration operations are disabled…
   To switch to standard mode, please use the operational command "set system ztp disable".
   ```
   - 处理：新增「退出 ZTP 模式」按钮（`set system ztp disable` → 确认 `y` → 设备清空配置并重启到标准模式，约 3~5 分钟）
   - 下发时若命中 ZTP 错误，会**明确拦住**并提示先去退 ZTP，不会偷偷替用户做这个会重启的重操作
2. **出厂/重置后 `ip-assignment` 可能是 dhcp**（ZTP 模式下），先设 IP 会被 DHCP 覆盖
   - 处理：生成命令时，只要填了管理口 IP，自动在 `set ip-address` 前插入 `set deviceconfig system type static`
   - 注：PA-440 标准模式出厂本身就是 static 192.168.1.1，这一行是兜底；VM 系列必须要有

### 完整恢复流程（现在的推荐顺序）

```
① 恢复出厂（已知密码：private-data-reset / 忘记密码：维护模式 Factory Reset）
② 若提示或下发报 ZTP → 点「退出 ZTP 模式」，等重启
③ 等自动提交完成（约 1~2 分钟），admin/admin 登录并改密
④ 到「初始化参数」页填 IP/DNS/NTP → 下发 → commit
```

## v0.2.2 恢复出厂两条路径

参考《Paloalto防火墙初始化.docx》与 Palo Alto 官方 KB 实现，界面新增「恢复出厂」页签。

### 方式一：已知密码（CLI 私密数据重置）

```
> request system private-data-reset
Executing this command will remove all logs and configuration will revert back to factory defaults.
The system will restart and then reset the data.
Are you sure you want to continue? (y/n)      ← 程序自动回 y
```

- 本机（PAN-OS 10.2.14-h1）已用 `request system ?` 确认该命令存在：
  `private-data-reset  Delete private data, keep software, content installations`
- 效果：清全部日志与配置，管理口回到 **192.168.1.1/24**，账号回到 **admin/admin**；PAN-OS 版本与内容包保留
- 边界：**不做数据零化、不擦系统盘**，设备退役转手不能用它（官方明确说明）
- 二次确认：先看风险弹窗，再手输 `RESET`

### 方式二：忘记密码（开机进维护模式）

自动化只做"识别 + 选维护模式"，Factory Reset 的选择保留人工按键，避免误触发：

1. 点「开始监听开机（自动进维护模式）」，然后给设备断电重启
2. 程序盯着 Console，识别到引导菜单（`PANOS (maint-sysroot0/1)` 或 9.x 的 `type maint`）后自动发对应按键
3. 进入维护工具后用界面的 **↑ / ↓ / Enter** 按钮：Continue → Factory Reset → 再确认一次 → Reboot
4. 起来后是 admin/admin + 192.168.1.1，再用「初始化参数」页下发 IP/DNS/NTP

关键提示都是按官方 KB 与实机校验过的：

| 场景 | 识别依据 |
|---|---|
| PAN-OS 10.0+ 引导菜单 | `PANOS (maint-sysroot0/1)`、`Automatic boot in` → Enter（默认项已是 maint-sysroot0），必要时 ↓ + Enter |
| PAN-OS 9.1- | `type 'maint'` → 输入 `maint` + Enter |
| 维护工具 | `Welcome to the Maintenance Recovery Tool`、`Factory Reset` |
| 重置后 | `login:` → admin/admin |

**未自动做的部分**：Factory Reset 需要两次确认，任何一次选错都会重置设备，所以只提供按键不自动连点。要全自动可以后续加，但风险更高。

## v0.2.1 commit 判定修正（真机 PA-440 验证）

v0.2.0 的"下发后报超时"是**误报**，commit 判定有 4 个错：

| 问题 | 事实 | 修正 |
|---|---|---|
| 只认 `Configuration committed successfully` | PAN-OS 10.x 的 commit 只回 `Commit job 10 is in progress. Use Ctrl+C to return to command prompt`，那句老提示**不再打印** | 改为解析作业号，然后轮询作业结果 |
| 读回显时"设备安静"就返回 | commit 是异步作业，安静期恰好被当成"结束"，4 秒就误判超时 | 有 stop_markers 时不再因安静提前返回 |
| 配置模式里查作业用 `show jobs id N` | 配置模式下必须写 `run show jobs id N`，否则 `Invalid syntax`，被误读成"作业还在跑" | 统一加 `run` 前缀，并从输出里解析 `Status/Result`（FIN/OK、FIN/FAIL） |
| 失败时无脑发 `exit` | 若当时在运行模式，`exit` 会**注销会话**退回 `login:` | 用 `in_config` 标记，只在配置模式才 `exit`；另外 `configure` 返回 `Unknown command` 时不当作错误（说明已在该模式） |

现在 commit 失败会把设备给的原因原样带到界面，例如：

```
commit 作业 13 失败（Result=FAIL）。
设备给出的原因：Details: virtual wire default-vwire is missing one or more interfaces
```

### 顺带发现的设备侧坑（与工具无关）

这台 PA-440 出厂配置自身不自洽，候选配置里堆了导致**所有 commit 必失败**的校验错误。逐个排掉后才通过：

| 校验错误 | 原因 | 处理 |
|---|---|---|
| `deviceconfig -> system -> ntp-servers -> primary-ntp-server is missing 'ntp-server-address'` | 用 `?` 查看补全时，那个半截 `set` 被设备执行，造出没有地址的 ntp 节点 | `delete deviceconfig system ntp-servers primary-ntp-server` |
| `virtual wire default-vwire is missing one or more interfaces` | 接口类型已是 `virtual-wire`，但 vwire 对象被掏空 | 先 `set network interface ethernet ethernet1/1 virtual-wire` 刷新引用，再 `set network virtual-wire default-vwire interface1 ethernet1/1` / `interface2 ethernet1/2` |
| `virtual-router -> default -> interface 'ethernet1/1' is not a valid reference` | 候选里 ethernet1/1 同时被虚拟路由和 vwire 引用（互斥） | `delete network virtual-router default interface ethernet1/1` |
| `zone -> waiting -> network -> layer3 'ethernet1/1' is not a valid reference` | 删 vwire 后 PAN-OS 把接口临时丢进 `waiting` zone | `delete zone waiting` |

> 教训：**不要在生产设备上用 `?` 补全去探命令**。带叶子节点的半截 `set` 会被执行，留下非法节点，之后每次 commit 都失败。要探就在实验机上探，或者只探容器节点（`... <node> ?`）不探叶子。

## v0.2.0 初始化参数下发（一键写入防火墙）

初始化参数页从"只能预览"升级为"可以下发"：

- **生成命令预览**：按下发顺序列出 `configure` → 各 `set` → `commit` → `exit`
- **复制命令**：整段脚本进剪贴板，可人工粘贴到任意会话
- **下发到防火墙（含 Commit）**：连上并登录 CLI 后，二次确认即可执行

### 下发的命令（逐条在真机 PA-440 / PAN-OS 10.2.14-h1 上确认过）

| 表单字段 | 生成的 CLI 命令 |
|---|---|
| Hostname | `set deviceconfig system hostname <值>` |
| 管理口 IP | `set deviceconfig system ip-address <值>` |
| 管理口掩码 | `set deviceconfig system netmask <值>` |
| 管理口网关 | `set deviceconfig system default-gateway <值>` |
| 首选 DNS | `set deviceconfig system dns-setting servers primary <IP>` |
| 备用 DNS | `set deviceconfig system dns-setting servers secondary <IP>` |
| 首选 NTP | `set deviceconfig system ntp-servers primary-ntp-server ntp-server-address <IP或域名>` |
| 备用 NTP | `set deviceconfig system ntp-servers secondary-ntp-server ntp-server-address <IP或域名>` |
| （自动） | `commit` / `exit` |

关键字是在设备上用补全列表逐个核对过的（`set deviceconfig system ?`、`... dns-setting servers ?`、`... ntp-servers primary-ntp-server ?`），不是凭记忆写的。

### 安全设计

1. **参数校验前置**：Hostname 字符集、IP/掩码合法性（非连续掩码会拦）、网关必须与管理口同网段、DNS 必须是 IPv4（PAN-OS 不接受域名）、主备 DNS 不能重复。校验不过直接拦住，按钮点了也不发。
2. **两次人工确认**：先弹配置清单与风险说明（默认按钮是"否"），再要求手动输入 `COMMIT` 才会真正写入。
3. **失败即停**：任一条 `set` 被设备拒绝（`Invalid syntax` / `unknown keyword` / `Server error` 等），立即停止并**不执行 commit**，同时退出 configuration 模式。
4. **commit 结果必须确认**：只有读到 `Configuration committed successfully` 才判定成功；300 秒无明确结果就报超时，让你用 `show jobs processed` 自查，不会假装成功。
5. **SSH + 管理口地址变更会额外告警**：commit 瞬间连接会断，建议改用 Console 下发。
6. 仍不做自动回滚，不提供清空配置 / 恢复出厂功能。

## v0.1.5 修复清单（PA-440 出厂机实测通过）

实测机型：PA-440，PAN-OS 10.2.14-h1，出厂配置。

**修复的 Bug**

| 级别 | 问题 | 现象 | 修复 |
|---|---|---|---|
| 致命 | `gui/main_window.py` 用了 `re` 但未 `import re` | 点“Console 自动登录”直接抛 `NameError: name 're' is not defined` | 补 import |
| 致命 | 设备连接表单网格行号冲突 | “Console COM”“串口波特率”两个下拉框被复选框和按钮压在同一格，**界面上完全消失**，Console 无法选端口 | 改为逐行递增分配行号 |
| 致命 | 首次登录漏识别 `Enter old password :` | PA-440 出厂首次登录顺序为 `Password:` → `Enter old password :` → `Enter new password :` → `Confirm password`；旧代码把 old password 当成普通密码，判定失败后直接超时退出 | 登录判定重写为状态机，按“具体优先”识别，支持 old password 步骤 |
| 中 | `"\\n".join(lines)` 写成了字面反斜杠 n | “初始化参数预览”里所有行挤成一坨，显示 `\n` 字符 | 改为 `"\n"` |
| 中 | `login_confirm_btn` 永远 `setEnabled(False)` | README 让你点“我已登录 PAN-OS CLI”，但这个按钮从来点不动 | Console 连接后启用，点击后真正标记已登录并放行只读命令 |
| 中 | Console 未登录也点亮“读取设备信息” | 可能在登录提示符处误发 `show` 命令 | 按钮状态跟随真实登录状态 |
| 中 | `console_login` 在 GUI 主线程里 `time.sleep` 轮询 | 登录期间窗口假死（最长约 60 秒） | 移入 `ConsoleLoginWorker` 后台线程，日志用信号回传 |
| 中 | SSH `read_available()` 每次轮询固定 `sleep(0.15)` | 界面每 180ms 卡 150ms，操作发滞 | 轮询路径改为非阻塞读取 |
| 中 | `show interface all` 未关分页 | 长输出停在 `--More--` 导致采集超时截断 | 采集前发送会话级 `set cli pager off`（不改配置、不需要 commit） |
| 低 | 连接失败只弹英文异常 | 现场不知道下一步查什么 | 按 known_hosts / 认证 / 超时 / 串口占用等情况给出中文提示，并在失败时关闭句柄 |
| 低 | 终端轮询异常被 `except: pass` 吞掉 | 出问题没有任何痕迹 | 首次异常记一条 WARNING |
| 中 | 全屏/最大化后布局被压扁 | 在 1080×677 逻辑分辨率（1080p + 200% 缩放）全屏时，窗口最小高度被内容顶到 945px，布局强行压缩，**表单文字和按钮文字上下被裁断** | 左栏改为可滚动区、降低控件内边距、窗口最小尺寸 880×520；实测最小尺寸降到 670×497，任意尺寸下控件都不小于自身建议高度 |
| 低 | 布局不响应窗口尺寸 | 输入框不随窗口拉宽；初始化参数页标签在窄窗口挤压输入框 | 表单列设 stretch、QFormLayout 改为长标签换行 + 字段扩展、副标题不再撑宽整行 |

**未做（保持版本边界）**：仍然不修改设备配置、不 Commit、不清空配置。

## Console 首次登录的真实流程（PA-440 实测）

```text
PA-440 login:  admin
Password:              -> 发送出厂密码（默认 admin）
Enter old password :   -> 再发一次旧密码
Enter new password :   -> 发送新密码（默认 Password123）
Confirm password   :   -> 再发一次新密码
Password changed
admin@PA-440>
```

注意提示里冒号前可能有空格（`Enter new password : `、`Confirm password   : `），匹配规则已兼容。

## v0.1.4 Console 首次改密修正

修正首次登录提示识别顺序：当设备在用户名后直接显示 `Enter new password:` 时，程序直接发送新密码并在 `Confirm password:` 再次发送同一新密码，不会把出厂密码误发到新密码输入框。只有设备明确显示普通 `Password:` 时，才发送当前/出厂密码。检测到 `Password does not match` 时立即停止，不会标记登录成功。
