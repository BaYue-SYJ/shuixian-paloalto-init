import re
import time
import traceback

from PySide6.QtCore import QThread, Signal

from core import factory_reset as fr
from core.config_runner import ConfigRunner, ZtpError
from core.login_flow import ConsoleLoginSession


class DeviceReader(QThread):
    output = Signal(str)
    status = Signal(str, str)
    finished_read = Signal(bool)

    # 会话级只读设置：关闭分页，避免长输出停在 --More-- 导致采集超时截断。
    PREAMBLE = "set cli pager off"

    def __init__(self, driver, commands):
        super().__init__()
        self.driver = driver
        self.commands = commands

    def _exec_and_collect(self, command, hard_timeout):
        self.output.emit(f"\n$ {command}")
        self.driver.send_line(command)
        collected = ""
        start = time.monotonic()
        last_data = start
        while time.monotonic() - start < hard_timeout:
            chunk = self.driver.read_available()
            if chunk:
                collected += chunk
                last_data = time.monotonic()
                self.output.emit(chunk)
            elif collected and time.monotonic() - last_data > 2.5:
                break
            elif not collected and time.monotonic() - start > 6:
                break
            time.sleep(0.12)
        if not collected:
            self.output.emit("[等待超时/未收到回显；可检查登录状态或手动执行命令]")
        return collected

    def run(self):
        try:
            self._exec_and_collect(self.PREAMBLE, hard_timeout=10.0)
            for command in self.commands:
                self._exec_and_collect(command, hard_timeout=60.0)
            self.finished_read.emit(True)
        except Exception as exc:
            self.output.emit(f"{type(exc).__name__}: {exc}")
            self.output.emit(traceback.format_exc())
            self.finished_read.emit(False)


class ConsoleLoginWorker(QThread):
    """Console 登录 / 首次改密（逻辑在 core.login_flow，供一键流程复用）。"""

    log = Signal(str, str)
    done = Signal(bool, str, bool)

    def __init__(self, driver, username, current_password, new_password,
                 change_password, parent=None):
        super().__init__(parent)
        self.driver = driver
        self.username = username
        self.current_password = current_password
        self.new_password = new_password
        self.change_password = change_password

    def run(self):
        session = ConsoleLoginSession(self.driver, self.log.emit)
        ok, msg = session.login(self.username, self.current_password,
                                self.new_password, self.change_password)
        self.done.emit(ok, msg, session.changed)


class ConfigPusher(QThread):
    """把配置命令下发到 PAN-OS 并提交（逻辑在 core.config_runner）。"""

    log = Signal(str, str)
    done = Signal(bool, str, bool)

    def __init__(self, driver, commands, do_commit=True, parent=None):
        super().__init__(parent)
        self.driver = driver
        self.commands = list(commands)
        self.do_commit = do_commit

    def run(self):
        runner = ConfigRunner(self.driver, self.log.emit)
        try:
            runner.enter_config()
            msg, committed = runner.push(self.commands, do_commit=self.do_commit)
            self.done.emit(True, msg, committed)
        except ZtpError:
            self.done.emit(False,
                           "设备处于 ZTP（零接触配置）模式，配置命令被禁用。\n"
                           "请先到「恢复出厂」页点『退出 ZTP 模式』"
                           "（设备会清空配置并重启到标准模式），然后再回来下发。", False)
        except Exception as exc:
            self.done.emit(False, str(exc), False)
        finally:
            runner.exit_config()


class KnownPasswordInitWorker(QThread):
    """一键：恢复出厂 →（必要时退 ZTP）→ 登录改密 → 下发初始化参数 → commit。"""

    log = Signal(str, str)
    progress = Signal(str)
    done = Signal(bool, str, object)

    def __init__(self, driver, params, new_password="Password123", do_push=True, parent=None):
        super().__init__(parent)
        self.driver = driver
        self.params = params
        self.new_password = new_password
        self.do_push = do_push

    def run(self):
        from core.init_flow import KnownPasswordFlow
        flow = KnownPasswordFlow(
            self.driver, self.log.emit, self.progress.emit,
            self.params, new_password=self.new_password, do_push=self.do_push,
        )
        res = flow.run()
        self.done.emit(bool(res.get("ok")), res.get("message", ""), res.get("info", {}))


class MaintenanceResetWorker(QThread):
    """忘记密码路径：开机进维护模式 → Factory Reset → 退 ZTP → 登录 → 可选下发。"""

    log = Signal(str, str)
    progress = Signal(str)
    done = Signal(bool, str, object)

    def __init__(self, driver, params=None, do_push=False,
                 new_password="Password123", parent=None):
        super().__init__(parent)
        self.driver = driver
        self.params = params or {}
        self.do_push = do_push
        self.new_password = new_password

    def run(self):
        from core.maint_flow import MaintenanceResetFlow
        flow = MaintenanceResetFlow(
            self.driver, self.log.emit, self.progress.emit,
            self.params, do_push=self.do_push, new_password=self.new_password,
        )
        res = flow.run()
        self.done.emit(bool(res.get("ok")), res.get("message", ""), res.get("info", {}))


class PreStageWorker(QThread):
    """设备加电前预配置：等上电 → 退 ZTP → 登录改密 → 写入参数 → commit → 核对。"""

    log = Signal(str, str)
    progress = Signal(str)
    done = Signal(bool, str, object)

    def __init__(self, driver, params, new_password="Password123", parent=None):
        super().__init__(parent)
        self.driver = driver
        self.params = params
        self.new_password = new_password

    def run(self):
        from core.init_flow import PreStageFlow
        flow = PreStageFlow(
            self.driver, self.log.emit, self.progress.emit,
            self.params, new_password=self.new_password, do_push=True,
        )
        res = flow.run()
        self.done.emit(bool(res.get("ok")), res.get("message", ""), res.get("info", {}))


class PrivateDataResetWorker(QThread):
    """只做恢复出厂（不跟初始化）。"""

    log = Signal(str, str)
    done = Signal(bool, str, bool)

    def __init__(self, driver, parent=None):
        super().__init__(parent)
        self.driver = driver

    def _collect(self, timeout, stop_fn=None, quiet=8.0):
        buf, start, last = "", time.monotonic(), time.monotonic()
        while time.monotonic() - start < timeout:
            chunk = self.driver.read_available()
            if chunk:
                buf += chunk
                last = time.monotonic()
                self.log.emit("DEVICE", chunk)
                if stop_fn and stop_fn(buf):
                    return buf
            elif buf and time.monotonic() - last > quiet:
                return buf
            time.sleep(0.12)
        return buf

    def run(self):
        try:
            self.log.emit("INFO", "发送 private-data-reset 命令。")
            self.driver.send_line(fr.PRIVATE_DATA_RESET_CMD)
            out = self._collect(25, stop_fn=lambda t: fr.RE_RESET_CONFIRM.search(t))
            if not fr.RE_RESET_CONFIRM.search(out):
                raise TimeoutError("没有等到设备的确认提示 (y/n)。命令可能未被执行，请检查终端回显。")

            self.log.emit("WARNING", "设备已提示确认，发送 y。")
            self.driver.send_line(fr.CONFIRM_YES)

            out2 = self._collect(180, stop_fn=lambda t: bool(
                fr.RE_BOOT_MENU.search(t) or
                re.search(r"rebooting|restarting|stopping pan software|shutting down|private data reset begin",
                          t, re.I)))
            if re.search(r"rebooting|restarting|stopping pan software|private data reset", out2, re.I):
                self.done.emit(True, "重置已执行，设备正在重启。"
                                     "重启完成后为出厂状态：admin/admin，管理口 192.168.1.1/24。", True)
            else:
                self.done.emit(True, "已发送确认，但没有抓到明确的重启回显。"
                                     "请在终端观察设备是否正在重启。", True)
        except Exception as exc:
            self.done.emit(False, str(exc), False)


class ZtpDisableWorker(QThread):
    """单独退出 ZTP（set system ztp disable → 确认 y → 清配置重启）。"""

    log = Signal(str, str)
    done = Signal(bool, str, bool)

    def __init__(self, driver, parent=None):
        super().__init__(parent)
        self.driver = driver

    def run(self):
        runner = ConfigRunner(self.driver, self.log.emit)
        try:
            runner.disable_ztp()
            self.done.emit(True, "已提交退出 ZTP，设备会清空配置并重启到标准模式；"
                                 "重启后等 1~2 分钟再用 admin/admin 登录（首登可能要求改密）。", True)
        except Exception as exc:
            self.done.emit(False, str(exc), False)


class BootWatcher(QThread):
    """忘记密码：盯着 console，看到引导菜单就自动选维护模式，进入后停下等人工按键。"""

    log = Signal(str, str)
    state = Signal(str)
    done = Signal(bool, str)

    def __init__(self, driver, auto_maint=True, timeout=900, parent=None):
        super().__init__(parent)
        self.driver = driver
        self.auto_maint = auto_maint
        self.timeout = timeout
        self._sent = False

    def run(self):
        buf = ""
        deadline = time.monotonic() + self.timeout
        try:
            while time.monotonic() < deadline:
                chunk = self.driver.read_available()
                if chunk:
                    buf += chunk
                    self.log.emit("DEVICE", chunk)
                    hint = fr.steps_done_hint(buf[-4000:])
                    if hint:
                        self.state.emit(hint)

                    if not self._sent and fr.RE_BOOT_MENU.search(buf[-4000:]):
                        self.log.emit("WARNING", "检测到引导菜单，准备进入维护模式。")
                        if self.auto_maint:
                            plan = fr.factory_reset_plan(fr.boot_menu_hint(buf[-4000:]))
                            for step in plan:
                                self.driver.send_raw(step)
                                time.sleep(0.6)
                            self._sent = True
                            self.log.emit("EXEC", "已发送维护模式选择按键。")
                        buf = buf[-2000:]

                    if fr.RE_FACTORY_RESET_ITEM.search(buf[-4000:]) and fr.RE_MAINT_WELCOME.search(buf[-4000:]):
                        self.done.emit(True, "已进入维护模式菜单。请在下面用 ↑ / ↓ / Enter 选择 Factory Reset。")
                        return
                    if fr.RE_MAINT_WELCOME.search(buf[-4000:]) and not fr.RE_FACTORY_RESET_ITEM.search(buf[-4000:]):
                        self.state.emit("已进入维护工具欢迎页：按 Enter 继续")
                time.sleep(0.12)
            self.done.emit(False, "等待超时，没有检测到引导菜单或维护模式。请确认设备已断电重启、串口选择正确。")
        except Exception as exc:
            self.done.emit(False, str(exc))
