# v0.7.2 — SET 命令导出/导入 + XML 导入提速

Palo Alto 防火墙初始化与自动化工具（Windows / PySide6）。Console / SSH 双通道，开机 ZTP 自动退出、加电前预配置、恢复出厂、管理口参数下发、配置备份恢复，现在配置备份新增「SET 命令导出 / 一键导回」。

> 实测环境：PA-440 / PAN-OS 10.2.14-h1，Windows + USB 转串口（9600-8-N-1），管理口直连 PC 网卡。

## 本版新增

- **SET 命令导出（running）**：把当前生效配置导出成 `set ...` 命令清单（txt）。数据源是操作模式 `show config running`（花括号嵌套格式），由转换器逐条转成 set 命令；真机对照与 configure 模式 `show` 的 set 输出 109 条完全一致
- **SET 命令一键导回**：选 set 文件批量下发到 Candidate Configuration。小批量预发（每批 8 条 + 标记命令确认），109 条实测 128 秒（成功 101 / 跳过 8 空占位 / 失败 0）；不自动 commit
- **设备不收的空占位自动跳过**：如 `set shared application`、`set network vlan` 等（设备回 `Invalid syntax`），归为「跳过」不算失败；`type static`、`virtual-wire` 等有效项不受影响
- **XML 导入提速**：`load config from` 改为按提示符判定完成（不再被"静默 1.5 秒"提前打断），TFTP 传输等待放宽到 300 秒；导入后**默认不再自动跑**很慢的 `run show config diff`，界面加复选框「导入后生成 config diff」按需开启
- **设备已开机时一键登录并自动改密**（场景 F）：ZTP 退没退都行，左侧填出厂 `admin` / `admin` 点「Console 自动登录」，自动完成强制改密（新密码默认 `Password123`，回填到「当前密码」框）

## 界面

7 张带红框编号的界面截图见 [docs/screenshots](https://github.com/BaYue-SYJ/shuixian-paloalto-init/tree/main/docs/screenshots)。

![界面总览](https://raw.githubusercontent.com/BaYue-SYJ/shuixian-paloalto-init/main/docs/screenshots/01-overview.png)

![配置备份与恢复页](https://raw.githubusercontent.com/BaYue-SYJ/shuixian-paloalto-init/main/docs/screenshots/05-backup.png)

## 快速开始

```
1. 装好 Python 3.12 x64（安装时勾选 Add python.exe to PATH）
2. 双击 检查Python环境.bat   → 只做 where python + python --version 检查
3. 双击 启动PA-Init.bat      → 自动建 .venv、安装 requirements.txt、启动界面
4. Console 线接设备，选 COM 口与 9600 波特率，点「连接 Console」→「Console 自动登录」
```

**仓库不含运行环境**：`.venv/`、`__pycache__/`、`logs/`、`backups/` 均被 `.gitignore` 排除，由启动脚本本地自动创建。依赖：PySide6 / paramiko / pyserial / psutil。

## 已知限制

- **方式二（忘记密码 / 维护模式 Factory Reset）暂未启用**：界面有橙色「⛔ 暂未启用」横幅，按钮全部灰化；代码保留在 `core/maint_flow.py`
- 危险操作需二次确认：下发配置手输 `COMMIT`，恢复出厂手输 `RESET`；不做自动回滚
- SET 导入只做「新增 / 覆盖」，**不会删除**快照里没有的现有配置项；需要整份还原请用原生 XML 导入
- 导入都不会自动 commit，需人工确认后提交
- PuTTY 等终端软件不能与 PA-Init 同时占用同一个 COM 口

## 验证记录（PA-440 / 10.2.14-h1）

| 流程 | 结果 |
|---|---|
| SET 导出 running → set 命令 | 109 条，与设备 set 格式输出逐条一致 |
| SET 批量导入（109 条） | 128 秒，成功 101 / 跳过 8 / 失败 0；导入后 `run show config diff` 为空 |
| 一键恢复出厂 + 初始化 | 约 8.7 分钟，`ok: True` |
| 加电前预配置 | 8.4 分钟，`ok: True`，8 条命令 commit 成功 |
| 只恢复出厂 | 5.5 分钟，`ok: True` |
| 维护模式流程（已搁置） | 18.3 分钟，`ok: True` |

## 文档

- [README](https://github.com/BaYue-SYJ/shuixian-paloalto-init#readme) — 完整使用说明、工作流、参数默认值、常见问题
- [CHANGELOG.md](https://github.com/BaYue-SYJ/shuixian-paloalto-init/blob/main/CHANGELOG.md) — 各版本改动与验证明细
- [REPORT_v0.5.0.md](https://github.com/BaYue-SYJ/shuixian-paloalto-init/blob/main/REPORT_v0.5.0.md) — 早期功能清单与测试报告
