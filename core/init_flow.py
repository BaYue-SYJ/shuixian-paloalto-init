"""一键流程：已知密码 → 恢复出厂 →（必要时）退 ZTP → 登录改密 → 下发初始化参数 → commit。

在 PA-440 上验证过的真实顺序：
  1. request system private-data-reset  → (y or n) → y → 设备重启
  2. 重启后可能出现 `Login incorrect` 一段时间（自动提交未完成），需重试
  3. 若设备在 ZTP 模式，所有 set 被拒 → set system ztp disable → y → 再重启
  4. 出厂 admin/admin，首次登录会强制改密
  5. 下发 deviceconfig 并 commit（异步作业，需轮询 run show jobs id N）
"""
import re
import time

from core.config_runner import ConfigRunner, ZtpError
from core.login_flow import ConsoleLoginSession
from core import factory_reset as fr


class KnownPasswordFlow:
    LOGIN_ATTEMPTS = 5
    LOGIN_GAP = 75          # 每次重试间隔（秒），等自动提交跑完
    BOOT_TIMEOUT = 600

    def __init__(self, driver, emit, progress, params, new_password="Password123",
                 old_password="admin", do_push=True):
        self.driver = driver
        self.emit = emit
        self.progress = progress
        self.params = params or {}
        self.new_password = new_password
        self.old_password = old_password
        self.do_push = do_push
        self.runner = ConfigRunner(driver, emit)

    # ---------- 工具 ----------
    def _drain(self, wait=1.5):
        time.sleep(wait)
        buf = ""
        while True:
            c = self.driver.read_available()
            if not c:
                break
            buf += c
        return buf

    def _wait_login_prompt(self, timeout=None):
        """等设备起到登录提示；期间若弹出 ZTP 提问，自动回答 yes 并按提示回 y。

        注意：等加电阶段读到的开机缓冲（可能已含 ZTP 提问）通过 _pending_boot 移交进来，
        否则那一段会被丢掉，流程会一直等不到提问而超时。
        """
        timeout = timeout or self.BOOT_TIMEOUT
        start = time.monotonic()
        buf = getattr(self, "_pending_boot", "") or ""
        self._pending_boot = ""
        if buf.strip():
            self.emit("DEVICE", buf)

        ztp_answered = 0
        confirm_answered = 0
        while time.monotonic() - start < timeout:
            chunk = self.driver.read_available()
            if chunk:
                buf += chunk
                txt = chunk.replace("\r", "")
                if txt.strip():
                    self.emit("DEVICE", txt)

            if confirm_answered < 2 and fr.RE_ZTP_CONFIRM.search(buf[-800:]):
                self.emit("WARNING", "ZTP 退出需二次确认（Do you want to continue），回答 y。")
                fr.send_boot_answer(self.driver, fr.ZTP_CONFIRM_ANSWER)
                confirm_answered += 1
                start = time.monotonic()
                buf = ""
                continue

            if ztp_answered < 2 and fr.ztp_prompt_present(buf[-1500:]):
                self.emit("WARNING",
                          "检测到开机 ZTP 提问，自动回答 yes 退出 ZTP"
                          "（会清空配置并重启到标准模式，属预期）。")
                fr.send_boot_answer(self.driver, fr.ZTP_ANSWER)
                ztp_answered += 1
                start = time.monotonic()
                buf = ""
                continue

            # 一旦看到重启迹象，丢弃之前的输出（里面可能有旧提示符，误判成"已启动完成"）
            if re.search(r"stopping pan software|rebooting|restarting system|private data reset begin",
                         chunk or "", re.I):
                buf = chunk
                continue

            # 只有确认没有 ZTP 提问时，才把 login / CLI 提示当作"已启动完成"
            if not fr.ztp_prompt_present(buf[-400:]):
                if re.search(r"login\s*:", buf, re.I):
                    return True
                if re.search(r"(^|\n)[^\n]*[>#]\s*$", buf):
                    return True
            time.sleep(0.25)
        return False

    def _login(self, user, pw, new_pw=None, change=False):
        session = ConsoleLoginSession(self.driver, self.emit)
        # ZTP 提问已在 boot 阶段处理；这里保留兜底（auto_ztp=True 会在必要时再答一次）
        ok, msg = session.login(user, pw, new_pw, change, auto_ztp=True)
        self.emit("SUCCESS" if ok else "WARNING", msg)
        return ok

    def _login_with_retry(self, user, pw, new_pw=None, change=False):
        for i in range(1, self.LOGIN_ATTEMPTS + 1):
            self.progress(f"登录设备（第 {i}/{self.LOGIN_ATTEMPTS} 次尝试，间隔 {self.LOGIN_GAP}s）")
            if i > 1:
                time.sleep(self.LOGIN_GAP)
                self._drain(1.0)
                try:
                    self.driver.send_ctrl_c()
                except Exception:
                    pass
                self.driver.send_line("")
                self._drain(1.2)
            if self._login(user, pw, new_pw, change):
                return True
        return False

    # ---------- 阶段 ----------
    def stage_reset(self):
        self.progress("1/5 执行恢复出厂（request system private-data-reset）")
        self.emit("INFO", "发送 private-data-reset。")
        self.driver.send_line(fr.PRIVATE_DATA_RESET_CMD)
        out = self.runner.collect(25, stop_markers=("(y/n)", "(y or n)", "please type"),
                                  return_on_quiet=False)
        if not re.search(r"\(y/n\)|\(y or n\)|please type", out, re.I):
            raise TimeoutError("没有等到恢复出厂的确认提示 (y/n)。命令可能未执行，请看终端回显。")
        self.emit("WARNING", "设备要求确认，发送 y。")
        self.driver.send_line(fr.CONFIRM_YES)
        out2 = self.runner.collect(240, stop_markers=("rebooting", "restarting", "stopping pan software",
                                                     "shutting down", "private data reset begin"),
                                   return_on_quiet=False)
        if not re.search(r"rebooting|restarting|stopping pan software|private data reset", out2, re.I):
            self.emit("WARNING", "没有抓到重启回显，继续等待设备重新起来。")
        return True

    def stage_wait_boot(self):
        self.progress("2/5 等待设备重启完成（出现 login 提示）")
        if not self._wait_login_prompt():
            raise TimeoutError("等待 %d 秒仍未出现 login 提示，请检查设备电源与串口。" % self.BOOT_TIMEOUT)
        self.emit("SUCCESS", "设备已重启到登录提示。")
        return True

    def stage_login(self):
        self.progress("3/5 用出厂账号登录并设置新密码")
        # 出厂是 admin/admin，首次登录强制改密
        if self._login_with_retry("admin", "admin", self.new_password, True):
            return True
        # 兜底：设备可能已经是新密码（例如刚改过没重启）
        self.emit("WARNING", "admin/admin 登录失败，尝试用设定的新密码登录。")
        return self._login_with_retry("admin", self.new_password, self.new_password, False)

    def stage_push(self):
        self.progress("4/5 下发初始化参数并 commit")
        from core.panos_config import build_commands
        cmds = build_commands(self.params)
        if not cmds:
            self.emit("INFO", "没有填写初始化参数，跳过下发。")
            return "已恢复出厂，未下发配置（参数为空）。", False

        for attempt in (1, 2):
            self.runner.enter_config()
            try:
                msg, committed = self.runner.push(cmds, do_commit=True)
                return msg, committed
            except ZtpError:
                self.runner.exit_config()
                if attempt == 2:
                    raise RuntimeError("退出 ZTP 后仍无法下发，请手动检查设备状态。")
                self.progress("4/5 检测到 ZTP 模式，退出 ZTP 后重试")
                self.runner.disable_ztp()
                self.progress("4/5 等待设备以标准模式重启")
                if not self._wait_login_prompt():
                    raise TimeoutError("退出 ZTP 后等待 login 提示超时。")
                if not self._login_with_retry("admin", "admin", self.new_password, True):
                    if not self._login_with_retry("admin", self.new_password, self.new_password, False):
                        raise RuntimeError("退出 ZTP 重启后无法登录。")
            finally:
                self.runner.exit_config()
        raise RuntimeError("下发未完成。")

    def stage_verify(self):
        self.progress("5/5 核对设备状态")
        self.driver.send_line("set cli pager off")
        self._drain(1.2)
        self.driver.send_line("show system info")
        info = self.runner.collect(15)
        fields = {}
        for line in info.replace("\r", "").splitlines():
            m = re.match(r"\s*(hostname|ip-address|netmask|ip-assignment|sw-version|serial)\s*:\s*(.*)", line)
            if m:
                fields[m.group(1)] = m.group(2).strip()
        return fields

    # ---------- 总入口 ----------
    def run(self):
        result = {"ok": False, "message": "", "info": {}}
        try:
            self.stage_reset()
            self.stage_wait_boot()
            self.stage_login()
            if self.do_push:
                msg, committed = self.stage_push()
                result["message"] = msg
            else:
                result["message"] = "已恢复出厂（未下发配置）。"
            info = self.stage_verify()
            result["info"] = info
            result["ok"] = True
            result["message"] += (
                "\n设备当前：hostname=%s，管理口=%s/%s（%s），PAN-OS %s" % (
                    info.get("hostname", "?"), info.get("ip-address", "?"),
                    info.get("netmask", "?"), info.get("ip-assignment", "?"),
                    info.get("sw-version", "?")))
        except Exception as exc:
            result["message"] = str(exc)
        finally:
            try:
                self.runner.exit_config()
            except Exception:
                pass
        return result


class PreStageFlow(KnownPasswordFlow):
    """设备加电前预配置：参数先填好，等设备上电 → 自动退 ZTP → 登录改密 → 写入 → commit → 核对。

    与 KnownPasswordFlow 的区别：不做恢复出厂，起点是"设备还没上电（Console 无输出）"。
    """

    POWER_TIMEOUT = 1800          # 等加电最长 30 分钟

    def stage_wait_power(self):
        self.progress("1/6 等待设备加电（监听 Console 输出）")
        deadline = time.monotonic() + self.POWER_TIMEOUT
        buf = ""
        while time.monotonic() < deadline:
            chunk = self.driver.read_available()
            if chunk:
                buf += chunk
                txt = chunk.replace("\r", "")
                if txt.strip():
                    self.emit("DEVICE", txt)
                if re.search(r"login\s*:", buf, re.I) or re.search(r"(^|\n)[^\n]*[>#]\s*$", buf):
                    self.emit("SUCCESS", "设备已在运行（检测到登录/CLI 提示），直接进入配置阶段。")
                    self._pending_boot = buf
                    return True
                if buf.strip():
                    self.emit("SUCCESS", "检测到设备上电输出，开始处理开机流程。")
                    self._pending_boot = buf      # 交给开机阶段，别丢掉（可能已含 ZTP 提问）
                    return True
            time.sleep(0.2)
        raise TimeoutError(
            "等待 %.0f 分钟仍未检测到设备输出。请确认串口接的是设备 Console 口、波特率 9600、设备已加电。"
            % (self.POWER_TIMEOUT / 60))

    def run(self):
        result = {"ok": False, "message": "", "info": {}}
        try:
            self.stage_wait_power()
            self.stage_wait_boot()        # 内含开机 ZTP 提问自动回答 yes / y
            self.stage_login()            # 出厂 admin/admin，首登改密
            msg, committed = self.stage_push()
            info = self.stage_verify()
            result["info"] = info
            result["ok"] = True
            result["message"] = msg + (
                "\n设备当前：hostname=%s，管理口=%s/%s（%s），PAN-OS %s" % (
                    info.get("hostname", "?"), info.get("ip-address", "?"),
                    info.get("netmask", "?"), info.get("ip-assignment", "?"),
                    info.get("sw-version", "?")))
        except Exception as exc:
            result["message"] = str(exc)
        finally:
            try:
                self.runner.exit_config()
            except Exception:
                pass
        return result
