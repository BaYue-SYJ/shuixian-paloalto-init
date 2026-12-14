# PA-Init v0.5.0 真机测试报告

测试日期：2026-12-14
测试设备：Palo Alto PA-440，serial `021201117468`，PAN-OS `10.2.14-h1`
连接方式：USB 转串口 Console（COM3, 9600-8-N-1）；管理口直连本机 USB 网卡
本机：Windows，USB 网卡 `192.168.140.160/24`（静态、无网关）

---

## 一、本次新增功能：加电前预配置

### 设计目标

新设备（或刚恢复出厂、准备重启的设备）在**加电之前**，先把管理口信息填好；设备上电后程序自动完成剩下的全部动作，人不用守在串口前敲命令。

### 流程（6 个阶段，全自动）

| 阶段 | 动作 |
|---|---|
| 1/6 | 监听 Console，等待设备上电输出（最长 30 分钟） |
| 2/6 | 检测到开机 → 若弹 ZTP 提问：`yes` → `(y/n)` → `y` → 设备清配置重启到标准模式 |
| 3/6 | 等 `login:` → 出厂 `admin/admin` 登录 → 首次强制改密为设定值 |
| 4/6 | `configure` → 写入 hostname / 管理口 IP / 掩码 / 网关 / DNS / NTP（自动先 `type static`） |
| 5/6 | `commit` → 轮询作业（`run show jobs id N`），auto-commit 未完成时自动等待重试 |
| 6/6 | `show system info` 回读 hostname / ip-address / netmask / ip-assignment / 版本 |

### 真机结果

| 项 | 结果 |
|---|---|
| 总耗时 | **8.4 分钟**（从触发重启到配置生效） |
| 结果 | `ok: True` — `已下发 8 条命令并提交成功` |
| 设备最终状态 | `hostname=PA-440`，`192.168.140.50/255.255.255.0（static）`，PAN-OS 10.2.14-h1 |
| ZTP 处理 | 开机提问自动 `yes` → 二次确认 `y`，**未使用** `set system ztp disable` |
| 登录重试 | `Login incorrect` 出现 4 次（固件自动提交窗口期），自动重试后成功 |
| commit | 首次被 auto-commit 拒绝 1 次，等 30 秒重试后作业 4 `FIN OK` |
| 配置连通性 | 完成后 PC ping `192.168.140.50` 正常，TCP 443 可通 |

---

## 二、当前 init 功能清单

### 1) 连接与登录

| 能力 | 状态 |
|---|---|
| Console 串口连接（COM 枚举、波特率可选） | ✅ 真机验证 |
| SSH 连接（Paramiko，未知主机密钥可接受） | ⚠️ 代码就绪；本次网络环境下未做端到端验证 |
| Console 登录状态机（含首次改密 `Enter old password` / `Enter new password` / `Confirm`） | ✅ 真机验证 |
| 开机 ZTP 提问自动回答（`yes` → `y`） | ✅ 真机验证 |
| 实时终端（命令输入、隐藏输入、回显、手动按键 ↑↓Enter） | ✅ |

### 2) 管理面初始化（deviceconfig）

| 能力 | 状态 |
|---|---|
| Hostname / 管理口 IP / 掩码 / 网关 / 主备 DNS / 主备 NTP | ✅ 真机验证 |
| 参数校验（hostname 字符集、IP/连续掩码、网关同网段、DNS 必须 IPv4、主备不能重复） | ✅ |
| 自动插入 `set deviceconfig system type static`（出厂 DHCP 兜底） | ✅ |
| 生成命令预览 / 复制命令 / 一键下发+commit（手输 `COMMIT` 二次确认） | ✅ |
| commit 判定（异步作业 + 作业轮询 + auto-commit 重试 + pager 保护） | ✅ |

### 3) 恢复出厂

| 能力 | 状态 |
|---|---|
| 已知密码：`request system private-data-reset`（自动 `y`） | ✅ 真机验证 |
| 一键「恢复出厂 + 下发初始化参数 + commit + 核对」 | ✅ 真机验证（14 分钟 → 8.7 分钟） |
| 单独「只退出 ZTP」`set system ztp disable` | ✅ 真机验证（兜底用） |
| 忘记密码：开机进维护模式 → Factory Reset | ⛔ 代码在（`BootWatcher`），界面按钮置灰，未启用 |

### 4) 配置备份与恢复

| 能力 | 状态 |
|---|---|
| 一键导出原生 `running-config.xml`（CLI + 本机 TFTP） | ✅ 真机验证（11894 bytes，2.5 秒） |
| 选择 XML 导入 Candidate Configuration（TFTP WRQ + `load config from`） | ✅ 真机验证（`Config loaded from pa-init-import.xml`） |
| 候选与现网差异（`run show config diff`，落盘 `config-diff_*.txt`） | ✅ 真机验证（改 hostname 后 diff 正确） |
| CLI XML 格式配置提取（展示留档，不可直接 load） | ✅ 真机验证（含回显清洗） |
| 导入后不自动 commit（安全边界） | ✅ 设计如此 |

### 5) 可观测与合规

| 能力 | 状态 |
|---|---|
| 每次运行自动创建 `logs/PA-Init_<时间戳>.log` + `.jsonl` | ✅ |
| 密码 / `phash` / `api_key` 脱敏为 `[REDACTED]` | ✅ 单元验证 |
| XML 配置载荷不写入审计日志（替换为占位符） | ✅ 单元验证 |
| 备份文件与日志目录权限加固 | ⛔ 未做 |

---

## 三、还需要改造的部分（按优先级）

### P0 — 影响现场可用性

1. **忘记密码路径未启用**
   代码有 `BootWatcher` + 维护模式按键，但按钮置灰、未在真机验证过。
   要做：真机走一遍维护模式（Continue → Factory Reset ×2 → Reboot），把菜单导航做成可自动识别的状态机。

2. **只做恢复出厂会让设备失去网络可达性**
   `private-data-reset` 后管理口回 `192.168.1.1/24`（或 DHCP），如果用户只点「只恢复出厂」，设备立刻失联。
   要做：出厂后自动提示"是否立即写入管理口参数"，或直接把"重置 + 回写"做成一个不可分割的动作。

3. **改管理口 IP 会断 SSH**
   现在只有文字告警。要做：SSH 场景下检测到 IP/掩码/网关变更时，自动在 commit 后重连新地址；或强制要求 Console 模式。

### P1 — 明显缺失的能力

4. **导入后没有闭环**：目前只到"加载到 candidate + 保存 diff"，缺「查看差异 → 确认 → 一键 commit」。
   要做：界面内展示 diff（不只是文件）、加 commit 按钮与二次确认、失败可回滚到 running。

5. **没有回滚**：任何流程失败后，候选配置可能残留。需要「恢复候选到 running」的一键操作（`load config from running-config.xml`）。

6. **TFTP 缺少网络自检**：要人工填本机 IP，填错就静默失败。
   要做：自动列出"设备可达的本机 IPv4"（按同网段筛选）、启动前 ping 设备、UDP/69 自检、失败时给明确原因。

7. **没有"导出→改参数→回导"的向导**：迁移场景实际最常用，目前要手工三步。

### P2 — 工程健壮性

8. **无自动化回归测试**：现在依赖临时脚本 + 真机。要把 `ConfigRunner` / 登录状态机 / ZTP 回答 / 流程编排做成 pytest + 假设备的回归套件（本次已积累了不少假设备用例，可固化）。

9. **版本/机型适配层缺失**：提示文本按 10.2 实测硬编码，9.x/11.x 的措辞差异没有分支。

10. **日志与备份没有生命周期管理**：`logs/`、`backups/` 会无限增长，需要保留天数与容量上限。

11. **没有许可证 / 内容更新 / HA / 安全策略的初始化**：当前只覆盖管理面 `deviceconfig`，开业界面的"完整初始化"还差一大截。

---

## 四、本次真机暴露并修复的问题

| 问题 | 现象 | 修复 |
|---|---|---|
| 开机缓冲丢失 | 等加电阶段读到的开机输出（含 ZTP 提问）被丢弃，后续阶段等不到提问而超时 | `stage_wait_power` 把缓冲通过 `_pending_boot` 移交开机阶段 |
| 重启前提示符误判 | 缓冲里的旧 `admin@...>` 被当成"已启动完成" | 见到 `stopping pan software / restarting system` 等就丢弃旧缓冲 |
| ZTP 回答字节错误（上一版遗留） | `\r\n` 多送一个空回车，`(y/n)` 被顶掉、ZTP 提问重画 | 统一 `send_boot_answer()`：`answer + "\r"` |

---

## 五、复现步骤

```
1. 启动：双击 启动PA-Init.bat（或 .venv\Scripts\python.exe main.py）
2. 「初始化参数」页填：hostname / 管理口 IP / 掩码 / 网关 / DNS / NTP
3. 设备断电（或准备重启），Console 线保持连接
4. 「预配置（加电前）」页 → 填重置后新密码 → 点「开始：等待设备加电并自动写入」
5. 给设备加电，等 8~10 分钟，界面会显示阶段进度
6. 完成后「配置备份与恢复」页可导出 running-config.xml 留底
```
