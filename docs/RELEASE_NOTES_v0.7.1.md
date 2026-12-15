# v0.7.1 — PA-Init 首个公开版本

Palo Alto 防火墙初始化与自动化工具（Windows / PySide6）。把新设备开箱、恢复出厂、管理口参数下发、配置备份恢复这些原本要在串口终端里一条条敲的步骤，做成界面操作。

> 实测环境：PA-440 / PAN-OS 10.2.14-h1，Windows + USB 转串口（9600-8-N-1），管理口直连 PC 网卡。

## 主要功能

- **Console / SSH 双通道**，参数按模式自动隔离；实时终端已清洗 ANSI 控制序列，逐字符回显不再堆成乱码
- **Console 自动登录 + 自动改密**：设备已开机（ZTP 退没退都行），左侧填出厂 `admin` / `admin` 点一下，自动完成强制改密（新密码默认 `Password123`，自动回填到「当前密码」框）
- **开机 ZTP 自动退出**：检测提问 → `yes` → 二次确认 `y`，无需再敲 `set system ztp disable`
- **加电前预配置**：先填参数，等设备上电后自动退 ZTP、登录改密、写入参数、commit、回读核对
- **恢复出厂（已知密码）**：与"开机退 ZTP"绑定为一个动作；提供「一键恢复出厂 + 下发初始化参数」和「只恢复出厂 + 跳过 ZTP（不写配置）」两个入口
- **初始化参数下发**：hostname / IP / 掩码 / 网关 / 主备 DNS / 主备 NTP，自动生成 CLI 命令、预览、复制、下发 + commit
- **配置备份与恢复**：CLI + 本机 TFTP 导出/导入原生 XML、CLI 配置提取
- **审计日志与脱敏**：`.log` + `.jsonl`，密码 / phash / API key 脱敏，XML 载荷不入日志
- 所有密码框都带「眼睛」可显示明文

## 快速开始

```
1. 装好 Python 3.12 x64（勾选 Add python.exe to PATH）
2. 双击 检查Python环境.bat   → 确认 python 在 PATH 里、版本正确
3. 双击 启动PA-Init.bat      → 自动建 .venv、装依赖、启动界面
4. Console 线接设备，选 COM 口与 9600 波特率，点「连接 Console」
```

**本仓库不含运行环境**：`.venv/`、`__pycache__/`、`logs/`、`backups/` 都在 `.gitignore` 里。依赖不用手动装——`检查Python环境.bat` 只做 `where python` 和 `python --version` 检查，`启动PA-Init.bat` 负责建虚拟环境并按 `requirements.txt` 安装 PySide6 / paramiko / pyserial / psutil。

## 界面预览

红框与编号标出每一步是干什么的，完整 8 张见 [docs/screenshots](https://github.com/BaYue-SYJ/shuixian-paloalto-init/tree/main/docs/screenshots)。

![界面总览](https://raw.githubusercontent.com/BaYue-SYJ/shuixian-paloalto-init/main/docs/screenshots/01-overview.png)

![恢复出厂页](https://raw.githubusercontent.com/BaYue-SYJ/shuixian-paloalto-init/main/docs/screenshots/04-reset.png)

## 已知限制

- **方式二（忘记密码 / 维护模式 Factory Reset）暂未启用**：界面有醒目的橙色「⛔ 暂未启用」横幅，按钮全部灰化；代码保留在 `core/maint_flow.py`
- 危险操作需二次确认：下发配置手输 `COMMIT`，恢复出厂手输 `RESET`；**不做自动回滚**
- PuTTY / 其他终端软件不能与 PA-Init 同时占用同一个 COM 口
- 导入 XML 只加载到 Candidate Configuration，不会自动 commit

## 验证记录摘要

| 流程 | 真机耗时 | 结果 |
|---|---|---|
| 一键恢复出厂 + 初始化 | 约 8.7 分钟 | `ok: True`，配置 commit 成功 |
| 加电前预配置 | 8.4 分钟 | `ok: True`，8 条命令 commit 成功 |
| 只恢复出厂（不写配置） | 5.5 分钟 | `ok: True`，ZTP 已退出 |
| 维护模式流程（已搁置） | 18.3 分钟 | `ok: True` |

## 文档

- [README](https://github.com/BaYue-SYJ/shuixian-paloalto-init#readme) — 完整使用说明、参数默认值、工作流、常见问题
- [CHANGELOG.md](https://github.com/BaYue-SYJ/shuixian-paloalto-init/blob/main/CHANGELOG.md) — 各版本改动与真机验证细节
- [REPORT_v0.5.0.md](https://github.com/BaYue-SYJ/shuixian-paloalto-init/blob/main/REPORT_v0.5.0.md) — 早期功能清单与测试报告
