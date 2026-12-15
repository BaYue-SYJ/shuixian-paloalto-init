import re
import time
import psutil
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QLineEdit, QComboBox, QPushButton, QCheckBox, QTabWidget, QGroupBox,
    QMessageBox, QSplitter, QSpinBox, QFormLayout, QPlainTextEdit,
    QScrollArea, QFrame, QSizePolicy, QInputDialog, QApplication, QFileDialog
)
from connections.ssh_driver import SSHDriver
from connections.console_driver import ConsoleDriver, list_serial_ports
from core.workers import (DeviceReader, ConsoleLoginWorker, ConfigPusher,
                          PrivateDataResetWorker, BootWatcher, ZtpDisableWorker,
                          KnownPasswordInitWorker, PreStageWorker, MaintenanceResetWorker)
from core import factory_reset as fr
from core.audit_log import AuditLogger
from core.config_transfer import ConfigTransferWorker, SetConfigWorker, parse_set_file
from pathlib import Path
from core.panos_config import (
    DEFAULT_INIT_PARAMS,
    effective_params,
    SKIP_WORDS,
    DEFAULT_NEW_PASSWORD,
    validate as validate_config,
    build_commands,
    build_script,
    changes_mgmt_address,
)
from gui.terminal_widget import TerminalWidget
from gui.password_edit import PasswordEdit

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("PA-Init | Palo Alto Firewall Initialization Toolkit")
        self.resize(1320, 820)
        # 允许窗口缩放/最大化到小屏逻辑尺寸（如 1080x677），不再被内容撑到 945px 高
        self.setMinimumSize(880, 520)
        self.setStyleSheet("""
            QMainWindow, QWidget { background:#18212c; color:#e6edf3; }
            QGroupBox { border:1px solid #39485a; border-radius:7px; margin-top:10px; padding:9px; font-weight:600; }
            QGroupBox::title { subcontrol-origin:margin; left:10px; padding:0 5px; }
            QLineEdit, QComboBox, QSpinBox { background:#101720; border:1px solid #425268; padding:5px 7px; border-radius:4px; color:#f1f5f9; min-height:18px; }
            QPushButton { background:#2563a6; border:0; padding:7px 12px; border-radius:5px; color:white; font-weight:600; }
            QPushButton:hover { background:#317bc7; }
            QPushButton:disabled { background:#465363; color:#aab4c0; }
            QTabWidget::pane { border:1px solid #39485a; }
            QTabBar::tab { background:#202c3a; padding:8px 16px; }
            QTabBar::tab:selected { background:#2563a6; }
            QPlainTextEdit { background:#101720; border:1px solid #39485a; border-radius:4px; padding:6px; color:#e6edf3; }
            QScrollArea { border:0; background:#18212c; }
            QSplitter::handle { background:#0d141b; }
            QSplitter::handle:hover { background:#2563a6; }
            QScrollBar:vertical { background:#131b24; width:9px; margin:0; }
            QScrollBar::handle:vertical { background:#3d4d61; min-height:28px; border-radius:4px; }
            QScrollBar::handle:vertical:hover { background:#4d6178; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background:transparent; }
        """)
        self.driver = None
        self.reader = None
        self.login_worker = None
        self.pusher = None
        self.reset_worker = None
        self.boot_watcher = None
        self.ztp_worker = None
        self.onekey_worker = None
        self.transfer_worker = None
        self.set_worker = None
        self.prestage_worker = None
        self.audit = AuditLogger()
        self.connected = False
        self.cli_logged_in = False
        self._poll_err_logged = False
        self._build_ui()
        self.refresh_adapters()
        self.refresh_ports()
        self.switch_mode(self.mode.currentText())
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll_terminal)
        self.timer.start(180)

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(8)
        header = QHBoxLayout()
        title = QLabel("PA-Init")
        title.setStyleSheet("font-size:25px;font-weight:700;color:#ffffff;")
        self.subtitle = QLabel("Palo Alto Firewall Initialization & Automation Toolkit  |  v0.7.2")
        self.subtitle.setStyleSheet("color:#9aa9ba;")
        # 窗口变窄时让副标题被裁而不是把整行撑宽
        self.subtitle.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.subtitle.setMinimumWidth(0)
        header.addWidget(title)
        header.addSpacing(16)
        header.addWidget(self.subtitle, 1)
        self.status_label = QLabel("● 未连接")
        self.status_label.setStyleSheet("color:#f6c85f;font-weight:700;")
        header.addWidget(self.status_label)
        outer.addLayout(header)

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(6)

        # 左栏放进滚动区：窗口高度不足时滚动，而不是把控件压扁导致文字被裁
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left_scroll.setMinimumWidth(340)
        left = QWidget()
        left.setMinimumWidth(330)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 6, 0)
        left_layout.setSpacing(6)
        conn = QGroupBox("设备连接")
        grid = QGridLayout(conn)
        self.mode = QComboBox()
        self.mode.addItems(["Console", "SSH"])
        self.mode.currentTextChanged.connect(self.switch_mode)
        self.host = QLineEdit()
        self.host.setPlaceholderText("例如 192.168.1.1")
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(22)
        self.port.setButtonSymbols(QSpinBox.NoButtons)
        self.port.setMinimumWidth(110)
        self.username = QLineEdit()
        self.username.setPlaceholderText("管理员用户名")
        self.password = PasswordEdit()
        self.password.setPlaceholderText("当前/出厂密码（默认 admin）")

        self.unknown_host = QCheckBox("接受未知 SSH 主机密钥（仅建议实验环境）")
        self.com_port = QComboBox()
        self.baud = QComboBox()
        self.baud.addItems(["9600", "19200", "38400", "57600", "115200"])
        self.baud.setCurrentText("9600")
        self.refresh_net_btn = QPushButton("刷新网卡")
        self.refresh_net_btn.clicked.connect(self.refresh_adapters)
        self.refresh_com_btn = QPushButton("刷新 COM")
        self.refresh_com_btn.clicked.connect(self.refresh_ports)
        self.connect_btn = QPushButton("连接 SSH")
        self.connect_btn.clicked.connect(self.connect_device)
        self.disconnect_btn = QPushButton("断开连接")
        self.disconnect_btn.clicked.connect(self.disconnect_device)
        self.disconnect_btn.setEnabled(False)
        self.read_btn = QPushButton("读取设备信息")
        self.read_btn.clicked.connect(self.read_device)
        self.read_btn.setEnabled(False)
        self.console_login_btn = QPushButton("Console 自动登录（使用左侧账号密码）")
        self.console_login_btn.clicked.connect(self.console_login)
        self.console_login_btn.setEnabled(False)
        # (标签, 控件, 适用模式)：ssh / console / both
        rows = [
            ("连接方式", self.mode, "both"),
            ("管理 IP / 地址", self.host, "ssh"),
            ("端口", self.port, "ssh"),
            ("用户名", self.username, "both"),
            ("当前密码", self.password, "both"),
            ("Console COM", self.com_port, "console"),
            ("串口波特率", self.baud, "console"),
        ]
        self._mode_rows = []
        row = 0
        for label, widget, scope in rows:
            lab = QLabel(label)
            lab.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            lab.setMinimumWidth(96)
            grid.addWidget(lab, row, 0)
            grid.addWidget(widget, row, 1)
            self._mode_rows.append((scope, lab, widget))
            row += 1
        # 逐行递增分配行号，避免控件落在同一网格单元格互相压盖
        grid.addWidget(self.unknown_host, row, 0, 1, 2)
        row += 1
        grid.addWidget(self.refresh_net_btn, row, 0)
        grid.addWidget(self.refresh_com_btn, row, 1)
        row += 1
        grid.addWidget(self.connect_btn, row, 0)
        grid.addWidget(self.disconnect_btn, row, 1)
        row += 1
        grid.addWidget(self.read_btn, row, 0, 1, 2)
        row += 1
        grid.addWidget(self.console_login_btn, row, 0, 1, 2)
        # 让输入控件占满剩余宽度，窗口变宽时跟着拉伸
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(5)
        self.port.setMinimumWidth(90)
        left_layout.addWidget(conn, 0)

        info = QGroupBox("本机网络适配器")
        self.adapter_info = QLabel("尚未扫描")
        self.adapter_info.setWordWrap(True)
        self.adapter_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.adapter_info.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        # 紧凑等宽字体：IP 列表对齐好看，也少占垂直空间（小屏不至于溢出）
        f = self.adapter_info.font()
        f.setFamily("Consolas")
        f.setPointSize(9)
        self.adapter_info.setFont(f)
        il = QVBoxLayout(info)
        il.setContentsMargins(8, 8, 8, 8)
        il.addWidget(self.adapter_info)
        left_layout.addWidget(info, 1)
        left_layout.addStretch()

        right = QWidget()
        right_layout = QVBoxLayout(right)
        self.tabs = QTabWidget()
        terminal_page = QWidget()
        terminal_layout = QVBoxLayout(terminal_page)
        self.terminal = TerminalWidget()
        terminal_layout.addWidget(self.terminal)

        command_row = QHBoxLayout()
        self.command_input = QLineEdit()
        self.command_input.setPlaceholderText("登录到 PAN-OS CLI 后，在这里输入命令，例如 show system info")
        self.command_input.returnPressed.connect(self.send_manual_command)
        self.hide_command = QCheckBox("隐藏输入（输入密码时勾选）")
        self.hide_command.toggled.connect(self.toggle_command_echo)
        self.send_command_btn = QPushButton("发送命令")
        self.send_command_btn.clicked.connect(self.send_manual_command)
        self.login_confirm_btn = QPushButton("我已登录 PAN-OS CLI")
        self.login_confirm_btn.clicked.connect(self.confirm_cli_login)
        self.login_confirm_btn.setEnabled(False)
        command_row.addWidget(self.command_input, 1)
        command_row.addWidget(self.hide_command)
        command_row.addWidget(self.send_command_btn)
        terminal_layout.addLayout(command_row)
        terminal_layout.addWidget(self.login_confirm_btn)
        self.tabs.addTab(terminal_page, "实时 CLI 终端")

        self.init_page = QWidget()
        init_layout = QVBoxLayout(self.init_page)
        init_layout.setSpacing(6)
        # 用网格而非 QFormLayout：DNS/NTP 两两并排，省下两行高度给命令预览
        init_form = QGridLayout()
        init_form.setHorizontalSpacing(10)
        init_form.setVerticalSpacing(5)
        self.hostname_input = QLineEdit()
        self.hostname_input.setPlaceholderText(DEFAULT_INIT_PARAMS["hostname"] + "（默认）")
        self.mgmt_ip_input = QLineEdit()
        self.mgmt_ip_input.setPlaceholderText(DEFAULT_INIT_PARAMS["mgmt_ip"] + "（默认）")
        self.mgmt_mask_input = QLineEdit()
        self.mgmt_mask_input.setPlaceholderText(DEFAULT_INIT_PARAMS["netmask"] + "（默认）")
        self.mgmt_gw_input = QLineEdit()
        self.mgmt_gw_input.setPlaceholderText(DEFAULT_INIT_PARAMS["gateway"] + "（默认）")
        self.dns1_input = QLineEdit()
        self.dns1_input.setPlaceholderText(DEFAULT_INIT_PARAMS["dns1"] + "（默认）")
        self.dns2_input = QLineEdit()
        self.dns2_input.setPlaceholderText(DEFAULT_INIT_PARAMS["dns2"] + "（默认）")
        self.ntp1_input = QLineEdit()
        self.ntp1_input.setPlaceholderText(DEFAULT_INIT_PARAMS["ntp1"] + "（默认）")
        self.ntp2_input = QLineEdit()
        self.ntp2_input.setPlaceholderText(DEFAULT_INIT_PARAMS["ntp2"] + "（默认）")
        def _lb(text):
            lab = QLabel(text)
            lab.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            lab.setMinimumWidth(108)
            return lab

        row = 0
        for label, widget in [
            ("设备名称 / Hostname", self.hostname_input),
            ("管理口 IP", self.mgmt_ip_input),
            ("管理口掩码", self.mgmt_mask_input),
            ("管理口网关", self.mgmt_gw_input),
        ]:
            init_form.addWidget(_lb(label), row, 0)
            init_form.addWidget(widget, row, 1, 1, 3)
            row += 1
        for (l1, w1), (l2, w2) in [
            (("首选 DNS", self.dns1_input), ("备用 DNS", self.dns2_input)),
            (("首选 NTP", self.ntp1_input), ("备用 NTP", self.ntp2_input)),
        ]:
            init_form.addWidget(_lb(l1), row, 0)
            init_form.addWidget(w1, row, 1)
            init_form.addWidget(_lb(l2), row, 2)
            init_form.addWidget(w2, row, 3)
            row += 1
        init_form.setColumnStretch(1, 1)
        init_form.setColumnStretch(3, 1)
        init_layout.addLayout(init_form)
        btn_row = QHBoxLayout()
        self.plan_button = QPushButton("生成命令预览")
        self.plan_button.clicked.connect(self.preview_init_parameters)
        self.copy_cmd_btn = QPushButton("复制命令")
        self.copy_cmd_btn.clicked.connect(self.copy_init_commands)
        self.push_btn = QPushButton("下发到防火墙（含 Commit）")
        self.push_btn.setStyleSheet(
            "QPushButton{background:#8a3b2a;color:#ffe9e2;} QPushButton:hover{background:#a84a34;}"
            " QPushButton:disabled{background:#4a3a35;color:#9c8a86;}")
        self.push_btn.clicked.connect(self.push_config)
        btn_row.addWidget(self.plan_button)
        btn_row.addWidget(self.copy_cmd_btn)
        btn_row.addWidget(self.push_btn)
        init_layout.addLayout(btn_row)
        self.plan_preview = QPlainTextEdit()
        self.plan_preview.setReadOnly(True)
        self.plan_preview.setPlaceholderText("填写参数后点击“生成命令预览”，这里会列出将下发的 PAN-OS CLI 命令。")
        init_layout.addWidget(self.plan_preview, 1)
        self.push_hint = QLabel("注意：下发会进入 configuration 模式执行 set 并 commit；"
                                "管理口 IP/掩码/网关变更会中断当前管理连接（Console 不受影响，SSH 会断）。")
        self.push_hint.setWordWrap(True)
        self.push_hint.setStyleSheet("color:#f0b27a;font-size:12px;")
        # 换行标签在 QVBoxLayout 里只会拿到一行的高度，显式给两行空间，避免提示被裁
        self.push_hint.setMinimumHeight(58)
        init_layout.addWidget(self.push_hint)
        self.tabs.addTab(self.init_page, "初始化参数")

        # ---------- 预配置（加电前）----------
        self.prestage_page = QWidget()
        pl = QVBoxLayout(self.prestage_page)
        pl.setSpacing(8)
        p_intro = QLabel(
            "适用场景：新设备还没加电，或刚恢复出厂准备重启。先把「初始化参数」页的 "
            "IP / 掩码 / 网关 / DNS / NTP 填好，点下面的按钮，再给设备加电。"
            "程序会守住 Console：检测到开机 → 自动退出 ZTP（yes → y）→ 出厂账号登录并改密 → "
            "把参数写入并 commit → 回读核对。")
        p_intro.setWordWrap(True)
        pl.addWidget(p_intro)

        p_box = QGroupBox("待写入的管理口参数")
        pb = QVBoxLayout(p_box)
        self.prestage_summary = QLabel("（点“刷新参数摘要”或直接开始，会从“初始化参数”页读取）")
        self.prestage_summary.setWordWrap(True)
        self.prestage_summary.setStyleSheet("font-family:Consolas;font-size:12px;")
        pb.addWidget(self.prestage_summary)
        refresh_row = QHBoxLayout()
        self.prestage_refresh_btn = QPushButton("刷新参数摘要")
        self.prestage_refresh_btn.clicked.connect(self.refresh_prestage_summary)
        refresh_row.addWidget(self.prestage_refresh_btn)
        refresh_row.addStretch()
        pb.addLayout(refresh_row)

        pw2 = QHBoxLayout()
        pw2.addWidget(QLabel("重置后新密码："))
        self.prestage_new_pw = PasswordEdit("Password123")
        self.prestage_new_pw.setMinimumWidth(150)
        pw2.addWidget(self.prestage_new_pw)
        pw2.addStretch()
        pb.addLayout(pw2)
        pl.addWidget(p_box)

        row2 = QHBoxLayout()
        self.prestage_btn = QPushButton("开始：等待设备加电并自动写入")
        self.prestage_btn.setStyleSheet(
            "QPushButton{background:#1f6f43;color:#e8fff2;font-weight:700;padding:10px;}"
            " QPushButton:hover{background:#268553;}"
            " QPushButton:disabled{background:#3a4a41;color:#93a79b;}")
        self.prestage_btn.clicked.connect(self.start_prestage)
        self.prestage_stop_btn = QPushButton("停止监听")
        self.prestage_stop_btn.setEnabled(False)
        self.prestage_stop_btn.clicked.connect(self.stop_prestage)
        row2.addWidget(self.prestage_btn, 1)
        row2.addWidget(self.prestage_stop_btn)
        pl.addLayout(row2)

        self.prestage_status = QLabel("空闲：等待开始")
        self.prestage_status.setWordWrap(True)
        self.prestage_status.setStyleSheet("color:#9aa9ba;")
        pl.addWidget(self.prestage_status)
        pl.addWidget(QLabel("提示：整个过程中请勿插拔 Console 线；设备会重启 1~2 次，属正常。"))
        pl.addStretch()
        self.tabs.addTab(self.prestage_page, "预配置（加电前）")

    # ---------- 配置备份与恢复 ----------
        self.config_page = QWidget()
        cfg = QVBoxLayout(self.config_page)
        cfg.setSpacing(8)
        intro = QLabel(
            "通过 PAN-OS CLI + 本机 TFTP 服务做原生 XML 配置导入/导出，不依赖防火墙 Web 页面。"
            "设备管理平面必须能访问下面填写的本机 IPv4（UDP/69）。")
        intro.setWordWrap(True)
        cfg.addWidget(intro)

        net_box = QGroupBox("传输参数")
        net_form = QGridLayout(net_box)
        net_form.setHorizontalSpacing(10)
        net_form.setVerticalSpacing(5)
        self.tftp_ip_input = QLineEdit()
        self.tftp_ip_input.setPlaceholderText("填写防火墙能访问的本机 IPv4，例如 192.168.1.20")
        self.backup_dir_input = QLineEdit(str(Path("backups").resolve()))
        self.backup_dir_btn = QPushButton("选择目录")
        self.backup_dir_btn.clicked.connect(self.choose_backup_dir)
        net_form.addWidget(QLabel("本机 TFTP IPv4"), 0, 0)
        net_form.addWidget(self.tftp_ip_input, 0, 1, 1, 2)
        net_form.addWidget(QLabel("备份目录"), 1, 0)
        net_form.addWidget(self.backup_dir_input, 1, 1)
        net_form.addWidget(self.backup_dir_btn, 1, 2)
        net_form.setColumnStretch(1, 1)
        cfg.addWidget(net_box)

        transfer_box = QGroupBox("原生 XML 配置文件")
        tl = QVBoxLayout(transfer_box)
        row = QHBoxLayout()
        self.xml_export_btn = QPushButton("一键导出 running-config.xml")
        self.xml_export_btn.clicked.connect(self.export_native_xml)
        self.xml_import_btn = QPushButton("选择 XML 并导入候选配置")
        self.xml_import_btn.clicked.connect(self.import_native_xml)
        row.addWidget(self.xml_export_btn)
        row.addWidget(self.xml_import_btn)
        tl.addLayout(row)
        note = QLabel("导入会替换设备 Candidate Configuration，但不会自动 Commit；确认无误再手动 commit。"
                      "配置大时导入完成后默认不生成 diff（9600 串口输出 diff 很慢）。")
        note.setWordWrap(True)
        note.setStyleSheet("color:#f0b27a;font-size:12px;")
        tl.addWidget(note)
        self.xml_diff_cb = QCheckBox("导入后生成 config diff（配置大时很慢，可选）")
        self.xml_diff_cb.setChecked(False)
        tl.addWidget(self.xml_diff_cb)
        cfg.addWidget(transfer_box)

        set_box = QGroupBox("SET 命令导出 / 导入（CLI，不依赖 TFTP）")
        sl = QVBoxLayout(set_box)
        srow = QHBoxLayout()
        self.set_export_btn = QPushButton("一键导出为 set 命令")
        self.set_export_btn.clicked.connect(self.export_set_commands)
        self.set_import_btn = QPushButton("选择 set 文件并导入回设备")
        self.set_import_btn.clicked.connect(self.import_set_commands)
        srow.addWidget(self.set_export_btn)
        srow.addWidget(self.set_import_btn)
        sl.addLayout(srow)
        snote = QLabel("导出的是整份配置的 set 命令清单（txt），可再一键逐条导回设备。"
                       "导入只做 set（新增/覆盖），不删除快照里没有的现有项，且不会自动 commit；"
                       "需要整份还原请用上面的原生 XML 导出/导入。")
        snote.setWordWrap(True)
        snote.setStyleSheet("color:#f0b27a;font-size:12px;")
        sl.addWidget(snote)
        cfg.addWidget(set_box)

        self.config_status = QLabel("空闲")
        self.config_status.setWordWrap(True)
        self.config_status.setStyleSheet("color:#9aa9ba;")
        cfg.addWidget(self.config_status)
        cfg.addStretch()
        self.tabs.addTab(self.config_page, "配置备份与恢复")

        # ---------- 恢复出厂 ----------
        self.reset_page = QWidget()
        rl = QVBoxLayout(self.reset_page)
        rl.setSpacing(8)
        warn = QLabel("⚠ 以下操作会清除设备的全部配置与日志，设备账号恢复为 admin/admin。"
                      "管理口：方式一回到 192.168.1.1/24，方式二（维护模式）回到 DHCP 无地址。"
                      "本工具不做自动回滚。")
        warn.setWordWrap(True)
        warn.setStyleSheet("color:#fc8181;font-weight:600;")
        rl.addWidget(warn)

        def _hint(text):
            lab = QLabel(text)
            lab.setWordWrap(True)
            lab.setStyleSheet("color:#9aa9ba;font-size:12px;")
            return lab

        # A. 已知密码
        box_a = QGroupBox("方式一：已知密码 —— 一键恢复出厂并初始化")
        la = QVBoxLayout(box_a)
        la.addWidget(_hint("一条流程跑完（恢复出厂与退 ZTP 已合并，不会为此多重启一次）："
                           "恢复出厂（private-data-reset）→ 开机若弹 ZTP 提问自动回 yes → "
                           "用出厂账号登录并改密 → 下发「初始化参数」页的 IP/DNS/NTP → commit → 核对结果。"
                           "全程约 8~15 分钟，中途设备会重启 1~2 次。"
                           "提示：恢复出厂后设备强制要求改密，即使没勾选“首次登录后自动修改密码”，"
                           "登录时也会用「新密码」完成改密。"
                           "下面第二个按钮只做「恢复出厂 + 开机退 ZTP」，不写任何配置。"))

        pw_row = QHBoxLayout()
        pw_row.addWidget(QLabel("重置后新密码："))
        self.reset_new_pw = PasswordEdit("Password123")
        self.reset_new_pw.setMinimumWidth(150)
        pw_row.addWidget(self.reset_new_pw)
        pw_row.addWidget(QLabel("（出厂 admin/admin，首次登录会强制改密）"))
        pw_row.addStretch()
        la.addLayout(pw_row)

        self.onekey_btn = QPushButton("一键：恢复出厂 + 下发初始化参数")
        self.onekey_btn.setStyleSheet(
            "QPushButton{background:#8a3b2a;color:#ffe9e2;font-weight:700;padding:10px;}"
            " QPushButton:hover{background:#a84a34;}"
            " QPushButton:disabled{background:#4a3a35;color:#9c8a86;}")
        self.onekey_btn.clicked.connect(self.start_known_password_init)
        la.addWidget(self.onekey_btn)

        self.reset_only_btn = QPushButton("只恢复出厂 + 跳过 ZTP（不下发初始化参数）")
        self.reset_only_btn.setStyleSheet(
            "QPushButton{background:#3a4757;color:#e6edf3;font-weight:600;padding:9px;}"
            " QPushButton:hover{background:#4a5a6d;}"
            " QPushButton:disabled{background:#2c3541;color:#7e8896;}")
        self.reset_only_btn.setToolTip("恢复出厂并在开机时自动退出 ZTP，但不写任何配置；"
                                       "完成后设备管理口回到 192.168.1.1/24。")
        self.reset_only_btn.clicked.connect(self.start_reset_without_push)
        la.addWidget(self.reset_only_btn)

        rl.addWidget(box_a)

        # B. 忘记密码
        box_b = QGroupBox("方式二：忘记密码 —— 维护模式 Factory Reset 〔暂未启用〕")
        box_b.setStyleSheet(
            "QGroupBox{color:#7e8896;border:1px solid #39434f;margin-top:14px;}"
            "QGroupBox::title{subcontrol-origin:margin;left:8px;padding:0 4px;}")
        lb = QVBoxLayout(box_b)

        # 醒目的"不可用"横幅：即使其他控件都灰化，这一条仍然高对比
        disabled_banner = QLabel("⛔  暂未启用  ·  维护模式 Factory Reset 流程当前版本不开放")
        disabled_banner.setWordWrap(True)
        disabled_banner.setStyleSheet(
            "background:#4a3326;color:#f0b27a;font-weight:700;font-size:13px;"
            "padding:8px;border:1px solid #7a5236;border-radius:3px;")
        lb.addWidget(disabled_banner)

        note = QLabel("该路径需要驱动设备开机引导菜单与维护工具界面，当前版本先搁置。"
                      "忘记密码请走设备面板的维护模式，或先用方式一（已知密码）恢复出厂。")
        note.setWordWrap(True)
        note.setStyleSheet("color:#79838f;font-size:12px;")
        lb.addWidget(note)

        self.maint_push_cb = QCheckBox("重置完成后下发「初始化参数」页的配置并 commit")
        self.maint_push_cb.setChecked(False)
        self.maint_push_cb.setVisible(False)
        lb.addWidget(self.maint_push_cb)

        self.boot_btn = QPushButton("开始监听开机（自动进维护模式）— 暂未启用")
        self.boot_btn.setEnabled(False)
        self.boot_btn.setStyleSheet(
            "QPushButton{background:#2c3541;color:#6b7583;border:1px solid #39434f;padding:8px;}"
            "QPushButton:disabled{background:#2c3541;color:#6b7583;}")
        self.boot_btn.clicked.connect(self.start_boot_watch)
        lb.addWidget(self.boot_btn)

        key_row = QHBoxLayout()
        key_row.addWidget(QLabel("维护菜单按键："))
        for text, key in (("↑ 上移", fr.KEY_UP), ("↓ 下移", fr.KEY_DOWN), ("Enter 确认", fr.KEY_ENTER)):
            b = QPushButton(text)
            b.setEnabled(False)
            b.setStyleSheet(
                "QPushButton{background:#2c3541;color:#6b7583;border:1px solid #39434f;padding:5px;}"
                "QPushButton:disabled{background:#2c3541;color:#6b7583;}")
            b.clicked.connect(lambda _=False, k=key: self.send_console_key(k))
            key_row.addWidget(b)
        lb.addLayout(key_row)
        rl.addWidget(box_b)

        self.reset_status = QLabel("空闲")
        self.reset_status.setStyleSheet("color:#9aa9ba;")
        rl.addWidget(self.reset_status)
        rl.addStretch()
        self.tabs.addTab(self.reset_page, "恢复出厂")

        self.about = QWidget()
        about_layout = QVBoxLayout(self.about)
        about_text = QLabel(
            "当前版本：v0.7.2（SET 命令导出/导入；XML 导入提速）\n\n"
            "已实现：网卡/串口枚举、SSH/Console 连接、终端手动输入、登录确认、设备信息读取、初始化参数收集与预览。\n\n"
            "Console 登录：填写左侧用户名和密码，点击“Console 自动登录”；程序按设备实际提示分步发送用户名与密码，密码不会写入日志。\n\n"
            "下发能力：初始化参数页可生成 PAN-OS CLI 命令、复制命令，或直接下发并 commit（需二次输入 COMMIT 确认）。\n\n"
            "恢复出厂：方式一（已知密码）走 private-data-reset，自动退 ZTP、登录改密、下发参数；"
            "方式二（忘记密码 / 维护模式）当前版本暂未启用。\n\n"
            "安全边界：不做自动回滚；配置下发与恢复出厂都必须人工二次确认（需手输 COMMIT / RESET）。"
        )
        about_text.setWordWrap(True)
        about_text.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        about_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        about_layout.addWidget(about_text)
        self.tabs.addTab(self.about, "版本说明")
        right_layout.addWidget(self.tabs)

        left_scroll.setWidget(left)
        split.addWidget(left_scroll)
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([380, 940])
        self.left_scroll = left_scroll
        outer.addWidget(split, 1)


        # ---------- 预配置（加电前）----------
    def refresh_prestage_summary(self):
        params = self.collect_init_params()
        errors = validate_config(params)
        cmds = [] if errors else build_commands(params)
        shown = self._params_display()
        lines = ["%-14s: %s" % ("hostname", shown[0][1]),
                 "%-14s: %s" % ("mgmt ip", shown[1][1]),
                 "%-14s: %s" % ("netmask", shown[2][1]),
                 "%-14s: %s" % ("gateway", shown[3][1]),
                 "%-14s: %s" % ("dns primary", shown[4][1]),
                 "%-14s: %s" % ("dns secondary", shown[5][1]),
                 "%-14s: %s" % ("ntp primary", shown[6][1]),
                 "%-14s: %s" % ("ntp secondary", shown[7][1]),
                 "",
                 "将执行 %d 条 set + commit" % len(cmds)]
        if errors:
            lines += ["", "【校验未通过】"] + ["  ✗ " + e for e in errors]
        self.prestage_summary.setText("\n".join(lines))
        return params, errors, cmds

    def start_prestage(self):
        if not (self.connected and self.driver):
            QMessageBox.information(self, "未连接", "请先连接 Console（加电前预配置只能用 Console）。")
            return
        if self._reset_busy():
            return

        params, errors, cmds = self.refresh_prestage_summary()
        if errors:
            QMessageBox.warning(self, "参数校验未通过", "\n".join("• " + e for e in errors))
            return
        if not cmds:
            QMessageBox.information(self, "没有参数", "请先在「初始化参数」页填写管理口信息。")
            return
        new_pw = self.prestage_new_pw.text() or "Password123"
        if len(new_pw) < 8:
            QMessageBox.warning(self, "新密码过短", "PAN-OS 要求密码至少 8 位。")
            return

        plan = ("现在开始监听，直到设备加电。检测到开机后会依次：\n"
                "1) 自动退出 ZTP（回答 yes → y）\n"
                "2) 用出厂 admin/admin 登录并把密码改为：" + new_pw + "\n"
                "3) 写入下列参数并 commit（立即生效）：\n\n"
                + "\n".join(cmds) + "\n\n"
                "4) 回读 hostname / 管理口 / 版本核对\n\n"
                "确认参数无误后点“是”，然后给设备加电。")
        if QMessageBox.question(self, "确认预配置", plan,
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return

        self.timer.stop()
        for b in (self.prestage_btn, self.onekey_btn, self.reset_only_btn,
                  self.push_btn, self.plan_button, self.read_btn,
                  self.xml_export_btn, self.xml_import_btn, self.set_export_btn, self.set_import_btn):
            b.setEnabled(False)
        self.prestage_stop_btn.setEnabled(True)
        self.send_command_btn.setEnabled(False)
        self.command_input.setEnabled(False)
        self.disconnect_btn.setEnabled(False)
        self.prestage_status.setText("正在等待设备加电…（现在可以给设备上电）")
        self.prestage_status.setStyleSheet("color:#63b3ed;")
        self.log("INFO", "开始加电前预配置：等待 Console 出现开机输出。")
        self.prestage_worker = PreStageWorker(self.driver, params, new_pw, parent=self)
        self.prestage_worker.log.connect(self.log)
        self.prestage_worker.progress.connect(lambda s: self.prestage_status.setText(s))
        self.prestage_worker.done.connect(self.prestage_finished)
        self.prestage_worker.start()

    def stop_prestage(self):
        if self.prestage_worker and self.prestage_worker.isRunning():
            self.prestage_worker.requestInterruption()
            self.log("WARNING", "已请求停止预配置监听（当前动作结束后生效）。")
            self.prestage_status.setText("正在停止…")
            self.prestage_stop_btn.setEnabled(False)

    def prestage_finished(self, ok, message, info):
        self.timer.start(180)
        for b in (self.prestage_btn, self.onekey_btn, self.reset_only_btn,
                  self.push_btn, self.plan_button, self.xml_export_btn,
                  self.xml_import_btn, self.set_export_btn, self.set_import_btn):
            b.setEnabled(True)
        self.prestage_stop_btn.setEnabled(False)
        self.send_command_btn.setEnabled(True)
        self.command_input.setEnabled(True)
        self.disconnect_btn.setEnabled(self.connected)
        self.read_btn.setEnabled(self.connected)
        if ok:
            self.cli_logged_in = True
            self.password.setText(self.prestage_new_pw.text())
            self.status_label.setText("● 已连接")
            self.status_label.setStyleSheet("color:#68d391;font-weight:700;")
            self.prestage_status.setText("预配置完成")
            self.prestage_status.setStyleSheet("color:#68d391;")
            self.log("SUCCESS", message)
            QMessageBox.information(self, "预配置完成", message)
        else:
            self.prestage_status.setText("预配置失败")
            self.prestage_status.setStyleSheet("color:#fc8181;")
            self.log("ERROR", message)
            QMessageBox.critical(self, "预配置失败", message)

    def switch_mode(self, mode):
        is_ssh = mode == "SSH"
        self.port.setValue(22 if is_ssh else 9600)

        # 只显示当前模式需要的参数，避免 SSH 模式里看到 COM、Console 模式里看到 IP
        for scope, lab, widget in self._mode_rows:
            visible = (scope == "both") or (scope == "ssh" and is_ssh) or (scope == "console" and not is_ssh)
            lab.setVisible(visible)
            widget.setVisible(visible)
            widget.setEnabled(True)

        self.unknown_host.setVisible(is_ssh)      # SSH 专属
        self.unknown_host.setEnabled(is_ssh)
        self.username.setEnabled(True)
        self.password.setEnabled(True)
        self.console_login_btn.setVisible(not is_ssh)   # 只有 Console 才有"自动登录"
        self.refresh_com_btn.setVisible(not is_ssh)     # 串口枚举只对 Console 有意义
        self.connect_btn.setText("连接 SSH" if is_ssh else "连接 Console")

    def refresh_adapters(self):
        descriptions = []
        for name, addrs in psutil.net_if_addrs().items():
            ipv4 = [a.address for a in addrs if getattr(a.family, "name", "") == "AF_INET"]
            descriptions.append(f"{name}: {', '.join(ipv4) if ipv4 else '无 IPv4'}")
        self.adapter_info.setText("\n".join(descriptions) if descriptions else "未发现网络适配器")

    def refresh_ports(self):
        self.com_port.clear()
        try:
            ports = list_serial_ports()
            for p in ports:
                self.com_port.addItem(f"{p['device']} — {p['description']}", p["device"])
            if not ports:
                self.com_port.addItem("未发现 COM 端口", "")
        except Exception as exc:
            self.com_port.addItem(f"枚举失败：{exc}", "")

    def log(self, kind, message):
        self.terminal.write_line(kind, message)
        try:
            self.audit.write("CLI_OR_APP", kind, message)
        except Exception:
            pass

    def connect_device(self):
        if self.connected:
            return
        try:
            if self.mode.currentText() == "SSH":
                host = self.host.text().strip()
                user = self.username.text().strip()
                if not host or not user or not self.password.text():
                    QMessageBox.warning(self, "参数不完整", "请填写管理 IP、用户名和密码。")
                    return
                self.driver = SSHDriver(host, self.port.value(), user, self.password.text(),
                                        self.unknown_host.isChecked())
                self.log("INFO", f"正在连接 SSH {host}:{self.port.value()} ...")
            else:
                port = self.com_port.currentData()
                if not port:
                    QMessageBox.warning(self, "未选择串口", "请刷新并选择有效 COM 端口。")
                    return
                self.driver = ConsoleDriver(port, int(self.baud.currentText()))
                self.log("INFO", f"正在打开 Console {port} @ {self.baud.currentText()}...")
            initial = self.driver.connect()
            self.connected = True
            self.cli_logged_in = False
            self.login_confirm_btn.setEnabled(False)
            self.console_login_btn.setEnabled(self.mode.currentText() == "Console")
            if self.mode.currentText() == "SSH":
                # SSH 登录成功后即进入 CLI，可直接读设备信息
                self.cli_logged_in = True
                self.log("SUCCESS", "SSH 通道已建立，可直接读取设备信息。")
            else:
                # 串口打开 ≠ 已登录 PAN-OS，需先完成 Console 登录或手动确认
                self.login_confirm_btn.setEnabled(True)
                self.log("WARNING", "串口已打开不代表已登录 PAN-OS。Console 请填写左侧用户名/密码后点击“Console 自动登录”。")
            self.read_btn.setEnabled(self.cli_logged_in)
            self.status_label.setText("● 已连接")
            self.status_label.setStyleSheet("color:#68d391;font-weight:700;")
            self.connect_btn.setEnabled(False)
            self.disconnect_btn.setEnabled(True)
            self.log("SUCCESS", "连接通道已建立。")
            if initial.strip():
                self.log("DEVICE", initial)
        except Exception as exc:
            msg = self.humanize_connect_error(exc)
            self.log("ERROR", f"连接失败：{type(exc).__name__}: {exc}")
            try:
                if self.driver:
                    self.driver.close()
            except Exception:
                pass
            self.driver = None
            self.connected = False
            self.cli_logged_in = False
            self.login_confirm_btn.setEnabled(False)
            self.read_btn.setEnabled(False)
            QMessageBox.critical(self, "连接失败", msg)

    def humanize_connect_error(self, exc):
        """把底层异常翻译成现场可操作的提示，避免只看到英文堆栈。"""
        text = f"{type(exc).__name__}: {exc}"
        low = text.lower()
        if "not found in known_hosts" in low or "unknown server" in low:
            return ("主机密钥未在本机 known_hosts 中。首次连接请勾选“接受未知 SSH 主机密钥（仅建议实验环境）”，"
                    "或先把设备公钥写入 known_hosts。")
        if "authentication" in low or "auth failed" in low or "bad password" in low:
            return "认证失败：用户名或密码不正确。请确认账号权限，或设备是否处于首次改密状态。"
        if "timed out" in low or "timeout" in low:
            return "连接超时：请确认管理 IP、端口、网线与管理口所属安全区策略（需允许 SSH/HTTPS 管理访问）。"
        if "refused" in low:
            return "目标拒绝连接：管理口可能未启用 SSH，或端口填错。"
        if "cannot open port" in low or "access is denied" in low or "permissionerror" in low:
            return "串口被占用或无权限：请关闭其它串口工具（SecureCRT / PuTTY / 串口助手）后重试。"
        if "no such file" in low or "could not open port" in low:
            return "串口不存在：请重新插拔 USB 转串口线，并点击“刷新 COM”。"
        return text

    def disconnect_device(self):
        if self.reader and self.reader.isRunning():
            QMessageBox.information(self, "任务运行中", "请等待当前读取任务结束后再断开。")
            return
        if self.login_worker and self.login_worker.isRunning():
            QMessageBox.information(self, "登录进行中", "请等待 Console 登录流程结束后再断开。")
            return
        if self.pusher and self.pusher.isRunning():
            QMessageBox.information(self, "正在下发", "配置下发/commit 进行中，请等待结束后再断开。")
            return
        for w, label in ((self.reset_worker, "恢复出厂"), (self.boot_watcher, "开机监听"),
                         (self.ztp_worker, "退出 ZTP"),
                         (self.onekey_worker, "一键初始化"),
                         (self.transfer_worker, "配置传输"),
                         (self.set_worker, "SET 命令导入导出"),
                         (self.prestage_worker, "预配置监听")):
            if w and w.isRunning():
                QMessageBox.information(self, "任务进行中", f"{label}正在进行，请等待结束后再断开。")
                return
        if self.driver:
            try:
                self.driver.close()
            except Exception as exc:
                self.log("WARNING", f"断开时出现提示：{exc}")
        self.driver = None
        self.connected = False
        self.cli_logged_in = False
        self.login_confirm_btn.setEnabled(False)
        self.console_login_btn.setEnabled(False)
        self.status_label.setText("● 未连接")
        self.status_label.setStyleSheet("color:#f6c85f;font-weight:700;")
        self.connect_btn.setEnabled(True)
        self.disconnect_btn.setEnabled(False)
        self.read_btn.setEnabled(False)
        self.log("INFO", "连接已断开。")



    def console_login(self):
        if not self.connected or self.mode.currentText() != "Console":
            return

        username = self.username.text().strip()
        current_password = self.password.text()
        # 新密码不再单独填：新设备/恢复出厂后设备都强制改密，统一用默认值
        new_password = DEFAULT_NEW_PASSWORD
        if new_password == current_password:
            for suffix in ("1", "2", "3"):
                if new_password + suffix != current_password:
                    new_password = new_password + suffix
                    break
        self._pending_new_pw = new_password      # 登录成功后回填到「当前密码」

        if not username or not current_password:
            QMessageBox.warning(self, "登录信息不完整", "请填写用户名和当前密码。")
            return
        if len(new_password) < 8:
            QMessageBox.warning(self, "新密码不符合要求", "新密码至少需要 8 个字符。")
            return

        if self.cli_logged_in:
            QMessageBox.information(self, "已登录", "当前已进入 PAN-OS CLI。")
            return
        if self.login_worker and self.login_worker.isRunning():
            QMessageBox.information(self, "登录进行中", "上一次登录流程尚未结束，请稍候。")
            return

        # 登录过程放在后台线程：主线程只负责界面，窗口不会假死。
        # 期间暂停终端轮询并禁用人工输入，避免和后台线程抢同一个串口。
        self.timer.stop()
        self.console_login_btn.setEnabled(False)
        self.send_command_btn.setEnabled(False)
        self.command_input.setEnabled(False)
        self.disconnect_btn.setEnabled(False)
        self.login_confirm_btn.setEnabled(False)
        self.status_label.setText("● 登录中…")
        self.status_label.setStyleSheet("color:#63b3ed;font-weight:700;")
        self.log("INFO", "Console 登录流程已启动（后台执行，界面可继续操作）。")

        self.login_worker = ConsoleLoginWorker(
            self.driver, username, current_password, new_password,
            True, parent=self
        )
        self.login_worker.log.connect(self.log)
        self.login_worker.done.connect(self.console_login_finished)
        self.login_worker.start()

    def console_login_finished(self, ok, message, changed):
        self.timer.start(180)
        self.send_command_btn.setEnabled(True)
        self.command_input.setEnabled(True)
        self.disconnect_btn.setEnabled(self.connected)
        if ok:
            self.cli_logged_in = True
            self.read_btn.setEnabled(True)
            self.login_confirm_btn.setEnabled(False)
            if changed:
                self.password.setText(getattr(self, "_pending_new_pw", DEFAULT_NEW_PASSWORD))
                self.log("INFO", "设备已改密，新密码已回填到「当前密码」框（可点眼睛查看）。")
            self.status_label.setText("● 已连接")
            self.status_label.setStyleSheet("color:#68d391;font-weight:700;")
            self.log("SUCCESS", message)
        else:
            self.cli_logged_in = False
            self.read_btn.setEnabled(False)
            self.login_confirm_btn.setEnabled(self.connected)
            self.status_label.setText("● 已连接（未登录 CLI）")
            self.status_label.setStyleSheet("color:#f6c85f;font-weight:700;")
            self.log("ERROR", f"Console 登录/首次改密失败：{message}")
            QMessageBox.warning(self, "Console 登录/改密失败", message)
        self.console_login_btn.setEnabled(self.connected and not self.cli_logged_in)

    def toggle_command_echo(self, hidden):
        self.command_input.setEchoMode(QLineEdit.Password if hidden else QLineEdit.Normal)

    def confirm_cli_login(self):
        if not self.connected:
            return
        # 手动登录场景：用户在终端里自己敲完用户名密码后，由用户确认已进入 CLI
        self.cli_logged_in = True
        self.read_btn.setEnabled(True)
        self.login_confirm_btn.setEnabled(False)
        self.log("SUCCESS", "已由人工确认进入 PAN-OS CLI，允许执行只读命令。")

    def send_manual_command(self):
        if not self.connected or not self.driver:
            QMessageBox.information(self, "未连接", "请先连接 SSH 或 Console。")
            return
        command = self.command_input.text()
        if not command:
            return
        try:
            self.driver.send_line(command)
            if self.hide_command.isChecked():
                self.log("EXEC", "[输入内容已隐藏]")
            else:
                self.log("EXEC", "$ " + command)
            self.command_input.clear()
        except Exception as exc:
            self.log("ERROR", f"命令发送失败：{exc}")

    def _params_display(self):
        """返回 [(标签, 展示值)]，留空的标「默认」，写跳过词的标「不设置」。"""
        pairs = [("Hostname", "hostname", self.hostname_input),
                 ("Management IP", "mgmt_ip", self.mgmt_ip_input),
                 ("Netmask", "netmask", self.mgmt_mask_input),
                 ("Gateway", "gateway", self.mgmt_gw_input),
                 ("Primary DNS", "dns1", self.dns1_input),
                 ("Secondary DNS", "dns2", self.dns2_input),
                 ("Primary NTP", "ntp1", self.ntp1_input),
                 ("Secondary NTP", "ntp2", self.ntp2_input)]
        raw = {k: w.text().strip() for _, k, w in pairs}
        eff = effective_params(raw)
        out = []
        for label, key, _ in pairs:
            if raw[key].lower() in SKIP_WORDS:
                out.append((label, "（不设置）"))
            elif not raw[key]:
                out.append((label, eff[key] + "（默认）"))
            else:
                out.append((label, raw[key]))
        return out

    def collect_init_params(self):
        """留空的项按 DEFAULT_INIT_PARAMS 补齐；填了 "-" / "无" 表示这一项不设置。"""
        raw = {
            "hostname": self.hostname_input.text(),
            "mgmt_ip": self.mgmt_ip_input.text(),
            "netmask": self.mgmt_mask_input.text(),
            "gateway": self.mgmt_gw_input.text(),
            "dns1": self.dns1_input.text(),
            "dns2": self.dns2_input.text(),
            "ntp1": self.ntp1_input.text(),
            "ntp2": self.ntp2_input.text(),
        }
        return effective_params(raw)

    def preview_init_parameters(self):
        params = self.collect_init_params()
        values = self._params_display()
        errors = validate_config(params)
        cmds = build_commands(params)

        lines = ["PA-Init 下发预览", "=" * 40]
        if errors:
            lines += ["【校验未通过，下发按钮会被拦住】"] + [f"  ✗ {e}" for e in errors] + [""]
        if cmds:
            lines += ["将执行的 PAN-OS CLI 命令："] + ["configure"] + cmds + ["commit", "exit"]
            lines += ["", "命令路径已在真机（PA-440 / PAN-OS 10.2.14-h1）逐级确认。"]
        else:
            lines += ["尚无有效参数，未生成命令。"]

        lines += ["", "当前填写的参数：", "-" * 40]
        for key, value in values:
            lines.append(f"{key:<16}: {value or '(未填写)'}")
        self.plan_preview.setPlainText("\n".join(lines))

    def copy_init_commands(self):
        script = build_script(self.collect_init_params())
        if not script:
            QMessageBox.information(self, "没有命令", "请先填写至少一项参数。")
            return
        QApplication.clipboard().setText(script)
        self.log("INFO", f"已复制 {len(script.splitlines())} 行配置命令到剪贴板。")

    def push_config(self):
        if not self.connected or not self.driver:
            QMessageBox.information(self, "未连接", "请先连接 Console 或 SSH，并完成 PAN-OS CLI 登录。")
            return
        if not self.cli_logged_in:
            QMessageBox.information(self, "尚未登录 CLI", "请先完成 Console 登录，或点击“我已登录 PAN-OS CLI”。")
            return
        if self.pusher and self.pusher.isRunning():
            return

        params = self.collect_init_params()
        errors = validate_config(params)
        if errors:
            QMessageBox.warning(self, "参数校验未通过，已阻止下发", "\n".join("• " + e for e in errors))
            return
        cmds = build_commands(params)
        if not cmds:
            QMessageBox.information(self, "没有可下发的内容", "请至少填写一项参数。")
            return

        risk = (f"即将向设备下发 {len(cmds)} 条配置命令，并执行 commit（立即生效）。\n\n"
                + "\n".join(cmds) + "\n\ncommit\n\n"
                "风险须知：\n"
                "• commit 后配置立即生效，本工具不做自动回滚\n"
                "• 修改管理口 IP / 掩码 / 网关会中断当前管理连接（Console 不受影响，SSH 会断开）\n"
                "• 任一条命令被设备拒绝，会立即停止且不会 commit（候选配置可能残留部分改动）")
        if self.mode.currentText() == "SSH" and changes_mgmt_address(params):
            risk += ("\n\n⚠ 当前为 SSH 连接且包含管理口地址变更：commit 瞬间连接会断开，"
                     "结果可能无法回读。建议改用 Console 下发。")

        if QMessageBox.question(self, "确认下发配置", risk,
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return

        text, ok = QInputDialog.getText(self, "二次确认", "确认写入设备，请输入 COMMIT：")
        if not ok or text.strip() != "COMMIT":
            self.log("WARNING", "未输入 COMMIT，已取消下发。")
            return

        self.timer.stop()
        self.push_btn.setEnabled(False)
        self.plan_button.setEnabled(False)
        self.read_btn.setEnabled(False)
        self.send_command_btn.setEnabled(False)
        self.command_input.setEnabled(False)
        self.disconnect_btn.setEnabled(False)
        self.status_label.setText("● 下发中…")
        self.status_label.setStyleSheet("color:#f0b27a;font-weight:700;")
        self.log("INFO", f"开始下发 {len(cmds)} 条命令并 commit。")

        self.pusher = ConfigPusher(self.driver, cmds, True, parent=self)
        self.pusher.log.connect(self.log)
        self.pusher.done.connect(self.push_finished)
        self.pusher.start()

    def push_finished(self, ok, message, committed):
        self.timer.start(180)
        self.push_btn.setEnabled(True)
        self.plan_button.setEnabled(True)
        self.send_command_btn.setEnabled(True)
        self.command_input.setEnabled(True)
        self.disconnect_btn.setEnabled(self.connected)
        self.read_btn.setEnabled(self.connected and self.cli_logged_in)
        if ok:
            self.status_label.setText("● 已提交" if committed else "● 已连接")
            self.status_label.setStyleSheet("color:#68d391;font-weight:700;")
            self.log("SUCCESS", message)
            QMessageBox.information(self, "下发结果", message)
        else:
            self.status_label.setText("● 已连接（下发失败）")
            self.status_label.setStyleSheet("color:#fc8181;font-weight:700;")
            self.log("ERROR", f"下发失败：{message}")
            QMessageBox.critical(self, "下发失败", message)

    # ---------- 恢复出厂处理 ----------
    def _reset_busy(self):
        for w in (self.pusher, self.login_worker, self.reader,
                  self.reset_worker, self.boot_watcher, self.ztp_worker,
                  self.onekey_worker, self.transfer_worker, self.set_worker,
                  self.prestage_worker):
            if w and w.isRunning():
                QMessageBox.information(self, "有任务在跑", "请等待当前任务结束后再操作。")
                return True
        return False

    # ---------- 配置备份与恢复 ----------
    def _require_cli(self):
        if not self.connected or not self.driver or not self.cli_logged_in:
            QMessageBox.information(self, "设备未就绪", "请先连接设备并确认已进入 PAN-OS CLI。")
            return False
        for w in (self.transfer_worker, self.set_worker):
            if w and w.isRunning():
                QMessageBox.information(self, "任务进行中", "请等待当前配置传输任务结束。")
                return False
        return True

    def choose_backup_dir(self):
        folder = QFileDialog.getExistingDirectory(self, "选择配置备份目录", self.backup_dir_input.text())
        if folder:
            self.backup_dir_input.setText(folder)

    def _start_transfer(self, action, filename="running-config.xml", local_dir=None):
        if not self._require_cli():
            return
        ip = self.tftp_ip_input.text().strip()
        folder = str(local_dir or self.backup_dir_input.text().strip())
        if not ip or not folder:
            QMessageBox.warning(self, "缺少参数", "请填写本机 TFTP IPv4 地址和备份目录。")
            return
        import ipaddress
        try:
            ipaddress.IPv4Address(ip)
        except ValueError:
            QMessageBox.warning(self, "IP 格式错误", "本机 TFTP IPv4 地址格式不正确。")
            return
        if action == "export":
            msg = (f"将通过 CLI 把设备当前 running-config.xml 导出到：\n{folder}\\running-config.xml\n\n"
                   f"设备需要能访问本机 {ip} 的 UDP/69。是否继续？")
        else:
            msg = (f"将把 {filename} 传入防火墙并执行 load config from。\n"
                   "这会替换 Candidate Configuration，但不会自动 Commit。\n"
                   "请确认已备份当前配置。是否继续？")
        if QMessageBox.question(self, "确认配置传输", msg,
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return

        self.timer.stop()
        for b in (self.xml_export_btn, self.xml_import_btn, self.set_export_btn, self.set_import_btn,
                  self.disconnect_btn, self.send_command_btn, self.read_btn,
                  self.push_btn, self.onekey_btn, self.reset_only_btn):
            b.setEnabled(False)
        self.command_input.setEnabled(False)
        self.config_status.setText("配置传输进行中…")
        self.log("INFO", f"开始原生 XML {'导出' if action == 'export' else '导入'}；TFTP host={ip}")
        want_diff = bool(getattr(self, "xml_diff_cb", None) and self.xml_diff_cb.isChecked())
        self.transfer_worker = ConfigTransferWorker(self.driver, action, folder, ip, filename,
                                                    want_diff=want_diff, parent=self)
        self.transfer_worker.log.connect(self.log)
        self.transfer_worker.done.connect(self.config_transfer_finished)
        self.transfer_worker.start()

    def export_native_xml(self):
        self._start_transfer("export")

    def import_native_xml(self):
        if not self._require_cli():
            return
        file_path, _ = QFileDialog.getOpenFileName(self, "选择 PAN-OS 原生 XML 配置", "", "XML files (*.xml)")
        if not file_path:
            return
        import xml.etree.ElementTree as ET
        try:
            root = ET.parse(file_path).getroot()
            if root.tag.split("}")[-1] != "config":
                raise ValueError("根节点不是 <config>，这可能不是 PAN-OS 原生配置快照。")
        except Exception as exc:
            QMessageBox.warning(self, "XML 校验失败", f"无法作为 PAN-OS 原生配置导入：{exc}")
            return
        self._start_transfer("import", Path(file_path).name, Path(file_path).resolve().parent)

    def config_transfer_finished(self, ok, message, path):
        self.timer.start(180)
        for b in (self.xml_export_btn, self.xml_import_btn, self.set_export_btn, self.set_import_btn,
                  self.push_btn, self.onekey_btn, self.reset_only_btn):
            b.setEnabled(True)
        self.disconnect_btn.setEnabled(self.connected)
        self.send_command_btn.setEnabled(self.connected)
        self.command_input.setEnabled(self.connected)
        self.read_btn.setEnabled(self.connected and self.cli_logged_in)
        self.config_status.setText(message)
        self.log("SUCCESS" if ok else "ERROR", message)
        (QMessageBox.information if ok else QMessageBox.critical)(self, "配置传输", message)

    def export_set_commands(self):
        if not self._require_cli():
            return
        default = str(Path(self.backup_dir_input.text() or "backups").resolve() / "set-config.txt")
        path, _ = QFileDialog.getSaveFileName(self, "保存 set 命令配置", default, "Text files (*.txt)")
        if not path:
            return
        self._start_set_worker("export", path)

    def import_set_commands(self):
        if not self._require_cli():
            return
        start_dir = self.backup_dir_input.text() or "backups"
        file_path, _ = QFileDialog.getOpenFileName(self, "选择 set 命令文件", start_dir,
                                                   "Text files (*.txt);;All files (*.*)")
        if not file_path:
            return
        try:
            text = Path(file_path).read_text(encoding="utf-8", errors="replace")
            cmds, skipped = parse_set_file(text)
        except Exception as exc:
            QMessageBox.warning(self, "读取失败", str(exc))
            return
        if not cmds:
            QMessageBox.warning(self, "没有 set 命令", "文件里找不到以 set 开头的命令行。")
            return
        if QMessageBox.question(
            self, "确认导入 set 命令",
            "将把 %d 条 set 命令逐条下发到设备（忽略 %d 行非 set 内容）。\n"
            "导入只写入 Candidate Configuration，不会自动 commit；也不会删除快照里没有的现有项。\n\n"
            "确定开始？" % (len(cmds), skipped),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self._start_set_worker("import", file_path)

    def _start_set_worker(self, action, path):
        self.timer.stop()
        for b in (self.set_export_btn, self.set_import_btn, self.xml_export_btn, self.xml_import_btn,
                  self.disconnect_btn, self.send_command_btn, self.read_btn,
                  self.push_btn, self.onekey_btn, self.reset_only_btn):
            b.setEnabled(False)
        self.command_input.setEnabled(False)
        self.config_status.setText("正在导出 set 命令…" if action == "export" else "正在导入 set 命令…")
        self.log("INFO", "开始 SET 命令%s。" % ("导出" if action == "export" else "导入"))
        self.set_worker = SetConfigWorker(self.driver, action, path, parent=self)
        self.set_worker.log.connect(self.log)
        self.set_worker.done.connect(self.set_commands_finished)
        self.set_worker.start()

    def set_commands_finished(self, ok, message, path):
        self.timer.start(180)
        for b in (self.set_export_btn, self.set_import_btn, self.xml_export_btn, self.xml_import_btn,
                  self.push_btn, self.onekey_btn, self.reset_only_btn):
            b.setEnabled(True)
        self.disconnect_btn.setEnabled(self.connected)
        self.send_command_btn.setEnabled(self.connected)
        self.command_input.setEnabled(self.connected)
        self.read_btn.setEnabled(self.connected and self.cli_logged_in)
        self.config_status.setText(message)
        self.log("SUCCESS" if ok else "ERROR", message)
        (QMessageBox.information if ok else QMessageBox.critical)(self, "SET 命令", message)

    def start_reset_without_push(self):
        """只恢复出厂 + 开机退 ZTP，不下发任何配置。"""
        if not (self.connected and self.driver):
            QMessageBox.information(self, "未连接", "请先连接 Console 并完成登录。")
            return
        if self._reset_busy():
            return
        new_pw = self.reset_new_pw.text() or "Password123"
        if len(new_pw) < 8:
            QMessageBox.warning(self, "新密码过短", "PAN-OS 要求密码至少 8 位。")
            return
        if QMessageBox.question(
            self, "确认只恢复出厂",
            "将执行：\n"
            "1) 恢复出厂（private-data-reset，清空全部配置与日志）\n"
            "2) 开机弹 ZTP 提问时自动回答 yes → y，设备重启到标准模式\n"
            "3) 出厂 admin/admin 登录，并把密码改为：" + new_pw + "\n\n"
            "⚠ 不会下发任何配置。完成后管理口是 192.168.1.1/24，"
            "与你当前 PC 不在同一网段，网络会不可达，需要走 Console 再配。\n"
            "全程约 6~10 分钟。确定开始？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        text, ok = QInputDialog.getText(self, "二次确认", "请输入 RESET 以确认清空设备配置：")
        if not ok or text.strip().upper() != "RESET":
            self.log("WARNING", "未输入 RESET，已取消。")
            return

        self.timer.stop()
        for btn in (self.onekey_btn, self.reset_only_btn, self.boot_btn,
                    self.push_btn, self.plan_button, self.read_btn,
                    self.xml_export_btn, self.xml_import_btn, self.set_export_btn, self.set_import_btn):
            btn.setEnabled(False)
        self.send_command_btn.setEnabled(False)
        self.command_input.setEnabled(False)
        self.disconnect_btn.setEnabled(False)
        self.reset_status.setText("正在恢复出厂（不下发配置）…")
        self.reset_status.setStyleSheet("color:#f0b27a;")
        self.log("INFO", "开始执行：恢复出厂 + 开机退 ZTP（不下发初始化参数）。")
        self.onekey_worker = KnownPasswordInitWorker(self.driver, {}, new_pw, do_push=False, parent=self)
        self.onekey_worker.log.connect(self.log)
        self.onekey_worker.progress.connect(lambda s: self.reset_status.setText(s))
        self.onekey_worker.done.connect(self.onekey_finished)
        self.onekey_worker.start()

    def start_known_password_init(self):
        if not (self.connected and self.driver):
            QMessageBox.information(self, "未连接", "请先连接 Console 并完成登录（一键流程从已登录状态开始）。")
            return
        if not self.cli_logged_in:
            QMessageBox.information(self, "未登录 CLI", "请先完成 Console 登录，再走一键流程。")
            return
        if self._reset_busy():
            return

        params = self.collect_init_params()
        errors = validate_config(params)
        from core.panos_config import build_commands
        cmds = [] if errors else build_commands(params)
        new_pw = self.reset_new_pw.text() or "Password123"
        if len(new_pw) < 8:
            QMessageBox.warning(self, "新密码过短", "PAN-OS 要求密码至少 8 位。")
            return

        plan = ("将执行：\n"
                "1) 恢复出厂：清空全部日志与配置，管理口回到 192.168.1.1/24\n"
                "2) 若设备处于 ZTP，自动退出 ZTP（会再次清配置并重启）\n"
                "3) 用 admin/admin 登录并把密码改为：" + new_pw + "\n"
                "4) 下发 " + str(len(cmds)) + " 条初始化命令并 commit\n"
                "5) 核对 hostname / 管理口 / 版本\n\n")
        if errors:
            plan += "⚠ 初始化参数校验未通过，本次只做恢复出厂、不下发配置：\n" + "\n".join(
                "• " + e for e in errors) + "\n\n"
        plan += "全程约 8~15 分钟，中途设备会重启，请保持串口连接。确定开始？"

        if QMessageBox.question(self, "确认一键初始化", plan,
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        text, ok = QInputDialog.getText(self, "二次确认", "请输入 RESET 以确认清空设备配置：")
        if not ok or text.strip().upper() != "RESET":
            self.log("WARNING", "未输入 RESET，已取消一键初始化。")
            return

        self.timer.stop()
        for btn in (self.onekey_btn, self.reset_only_btn, self.boot_btn,
                    self.push_btn, self.plan_button, self.read_btn):
            btn.setEnabled(False)
        self.send_command_btn.setEnabled(False)
        self.command_input.setEnabled(False)
        self.disconnect_btn.setEnabled(False)
        self.reset_status.setText("一键初始化开始…")
        self.reset_status.setStyleSheet("color:#f0b27a;")
        self.onekey_worker = KnownPasswordInitWorker(
            self.driver, params, new_pw, do_push=not errors, parent=self)
        self.onekey_worker.log.connect(self.log)
        self.onekey_worker.progress.connect(lambda s: self.reset_status.setText(s))
        self.onekey_worker.done.connect(self.onekey_finished)
        self.onekey_worker.start()

    def onekey_finished(self, ok, message, info):
        self.timer.start(180)
        for btn in (self.onekey_btn, self.reset_only_btn, self.push_btn, self.plan_button):
            btn.setEnabled(True)
        self.send_command_btn.setEnabled(True)
        self.command_input.setEnabled(True)
        self.disconnect_btn.setEnabled(self.connected)
        self.read_btn.setEnabled(self.connected)
        if ok:
            self.cli_logged_in = True
            self.password.setText(self.reset_new_pw.text())
            self.status_label.setText("● 已连接")
            self.status_label.setStyleSheet("color:#68d391;font-weight:700;")
            self.reset_status.setText("一键初始化完成")
            self.reset_status.setStyleSheet("color:#68d391;")
            self.log("SUCCESS", message)
            QMessageBox.information(self, "一键初始化完成", message)
        else:
            self.reset_status.setText("一键初始化失败")
            self.reset_status.setStyleSheet("color:#fc8181;")
            self.log("ERROR", message)
            QMessageBox.critical(self, "一键初始化失败", message)

    def start_boot_watch(self):
        """忘记密码：全自动维护模式恢复出厂。"""
        if not (self.connected and self.driver):
            QMessageBox.information(self, "未连接", "请先连接 Console（维护模式只能用 Console）。")
            return
        if self.mode.currentText() != "Console":
            QMessageBox.information(self, "需要 Console", "维护模式引导菜单只能通过 Console 串口操作，请切到 Console。")
            return
        if self._reset_busy():
            return

        do_push = self.maint_push_cb.isChecked()
        params = self.collect_init_params() if do_push else {}
        if do_push:
            errs = validate_config(params)
            if errs:
                QMessageBox.warning(self, "参数校验未通过", "\n".join("• " + e for e in errs))
                return

        msg = ("将执行（会清空设备全部配置与日志）：\n"
               "1) 等设备上电 → 引导菜单自动选 PANOS (maint-sysroot1) 进维护模式\n"
               "2) 主菜单定位 Factory Reset → 确认屏定位按钮 → 执行（Scrub 保持关闭）\n"
               "3) 等待完成并 Reboot\n"
               "4) 开机 ZTP 提问自动 yes → y → 出厂账号登录并改密\n"
               + ("5) 下发「初始化参数」页的配置并 commit\n" if do_push else "5) 不下发配置（设备停在出厂状态，管理口 DHCP 无地址）\n")
               + "\n全程约 10~20 分钟，中途设备会重启 1~2 次。请确认已插好 Console 线。")
        if QMessageBox.question(self, "确认忘记密码恢复出厂", msg,
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        text, ok = QInputDialog.getText(self, "二次确认", "请输入 RESET 以确认清空设备配置：")
        if not ok or text.strip().upper() != "RESET":
            self.log("WARNING", "未输入 RESET，已取消。")
            return

        self.timer.stop()
        for b in (self.boot_btn, self.onekey_btn, self.reset_only_btn,
                  self.push_btn, self.plan_button, self.read_btn,
                  self.xml_export_btn, self.xml_import_btn, self.set_export_btn, self.set_import_btn):
            b.setEnabled(False)
        self.send_command_btn.setEnabled(False)
        self.command_input.setEnabled(False)
        self.disconnect_btn.setEnabled(False)
        self.maint_push_cb.setEnabled(False)
        self.reset_status.setText("正在等待设备上电…")
        self.reset_status.setStyleSheet("color:#63b3ed;")
        self.log("INFO", "开始忘记密码恢复出厂流程：等待设备上电/引导菜单。")

        self.boot_watcher = MaintenanceResetWorker(
            self.driver, params, do_push, DEFAULT_NEW_PASSWORD, parent=self)
        self.boot_watcher.log.connect(self.log)
        self.boot_watcher.progress.connect(lambda s: self.reset_status.setText(s))
        self.boot_watcher.done.connect(self.boot_watch_finished)
        self.boot_watcher.start()

    def boot_watch_finished(self, ok, message, info=None):
        self.timer.start(180)
        for b in (self.boot_btn, self.onekey_btn, self.reset_only_btn,
                  self.push_btn, self.plan_button, self.xml_export_btn,
                  self.xml_import_btn, self.set_export_btn, self.set_import_btn):
            b.setEnabled(True)
        self.maint_push_cb.setEnabled(True)
        self.send_command_btn.setEnabled(True)
        self.command_input.setEnabled(True)
        self.disconnect_btn.setEnabled(self.connected)
        self.read_btn.setEnabled(self.connected)
        if ok:
            self.cli_logged_in = True
            self.status_label.setText("● 已连接")
            self.status_label.setStyleSheet("color:#68d391;font-weight:700;")
            self.reset_status.setText("恢复出厂完成")
            self.reset_status.setStyleSheet("color:#68d391;")
            self.log("SUCCESS", message)
            QMessageBox.information(self, "恢复出厂完成", message)
        else:
            self.reset_status.setText("流程中止")
            self.reset_status.setStyleSheet("color:#fc8181;")
            self.log("ERROR", message)
            QMessageBox.critical(self, "恢复出厂未完成", message)

    def send_console_key(self, key):
        if not (self.connected and self.driver):
            QMessageBox.information(self, "未连接", "请先连接 Console。")
            return
        try:
            self.driver.send_raw(key)
            self.log("EXEC", "[按键] " + ("↑" if key == fr.KEY_UP else "↓" if key == fr.KEY_DOWN else "Enter"))
        except Exception as exc:
            self.log("ERROR", f"按键发送失败：{exc}")

    def read_device(self):
        if not self.connected or not self.driver:
            return
        if not self.cli_logged_in:
            QMessageBox.information(self, "尚未确认登录", "请先在右侧终端完成 PAN-OS CLI 登录，再点击“我已登录 PAN-OS CLI”。")
            return
        if self.reader and self.reader.isRunning():
            return
        if self.pusher and self.pusher.isRunning():
            QMessageBox.information(self, "正在下发", "配置下发进行中，请结束后再读取。")
            return
        self.log("INFO", "开始只读设备识别。")
        self.reader = DeviceReader(self.driver, ["show system info", "show interface all"])
        self.reader.output.connect(lambda s: self.log("EXEC" if s.startswith("$ ") else "DEVICE", s))
        self.reader.finished_read.connect(self.read_finished)
        self.read_btn.setEnabled(False)
        self.reader.start()

    def read_finished(self, ok):
        self.read_btn.setEnabled(self.connected)
        self.log("SUCCESS" if ok else "ERROR", "只读信息采集结束。" if ok else "信息采集未完整完成。")

    def poll_terminal(self):
        if not self.connected or not self.driver:
            return
        if self.reader and self.reader.isRunning():
            return
        try:
            data = self.driver.read_available()
            if data.strip():
                self.log("DEVICE", data)
        except Exception as exc:
            if not self._poll_err_logged:
                self._poll_err_logged = True
                self.log("WARNING", f"终端轮询异常（后续同类异常不再重复提示）：{type(exc).__name__}: {exc}")

    def closeEvent(self, event):
        if self.reader and self.reader.isRunning():
            QMessageBox.warning(self, "正在读取", "请等待设备读取任务结束后再关闭程序。")
            event.ignore()
            return
        if self.login_worker and self.login_worker.isRunning():
            QMessageBox.warning(self, "登录进行中", "请等待 Console 登录流程结束后再关闭程序。")
            event.ignore()
            return
        if self.pusher and self.pusher.isRunning():
            QMessageBox.warning(self, "正在下发", "配置下发/commit 进行中，请等待结束后再关闭程序。")
            event.ignore()
            return
        for w, label in ((self.reset_worker, "恢复出厂"), (self.boot_watcher, "开机监听"),
                         (self.ztp_worker, "退出 ZTP"),
                         (self.onekey_worker, "一键初始化"),
                         (self.transfer_worker, "配置传输"),
                         (self.set_worker, "SET 命令导入导出"),
                         (self.prestage_worker, "预配置监听")):
            if w and w.isRunning():
                QMessageBox.warning(self, "任务进行中", f"{label}正在进行，请等待结束后再关闭程序。")
                event.ignore()
                return
        try:
            if self.driver:
                self.driver.close()
        except Exception:
            pass
        event.accept()
