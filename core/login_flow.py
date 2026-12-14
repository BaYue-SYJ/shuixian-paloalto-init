"""Console 登录 / 首次改密状态机（可同步调用，供线程与一键流程共用）。

PAN-OS 出厂首次登录的真实提示顺序（PA-440 实测）：
    PA-440 login:  ->  admin  ->  Password:  ->  Enter old password :
    ->  Enter new password :  ->  Confirm password   :
"""
import re
import time

from core import factory_reset as fr


class ConsoleLoginSession:
    STAGE_TIMEOUT = 15.0
    TOTAL_TIMEOUT = 120.0
    MAX_STEPS = 12

    def __init__(self, driver, emit):
        self.driver = driver
        self.emit = emit           # emit(kind, message)
        self.changed = False
        self._sent_old = 0
        self._prefetch = ""      # ZTP 预检读到的数据要留给登录流程，不能丢
        self.forced_change = False

    def _read_until(self, timeout_seconds, classifier):
        collected = self._prefetch
        self._prefetch = ""
        if collected:
            self.emit("DEVICE", collected)
            state = classifier(collected)
            if state:
                return state, collected
        deadline = time.monotonic() + max(0.0, timeout_seconds)
        while time.monotonic() < deadline:
            chunk = self.driver.read_available()
            if chunk:
                collected += chunk
                self.emit("DEVICE", chunk)
                state = classifier(collected)
                if state:
                    return state, collected
            time.sleep(0.12)
        return None, collected

    @staticmethod
    def classify(data):
        low = data.lower()
        if fr.ztp_prompt_present(data):
            return "ztp_prompt"
        if "password does not match" in low:
            return "mismatch"
        if "login incorrect" in low or "authentication failed" in low:
            return "auth_error"
        if re.search(r"enter\s+old\s+password\s*:", low) or re.search(r"old\s+password\s*:", low):
            return "old_password"
        if re.search(r"enter\s+new\s+password\s*:", low) or re.search(r"new\s+password\s*:", low):
            return "new_password"
        if (re.search(r"confirm\s+password\s*:", low)
                or re.search(r"re-?\s*enter\s+(new\s+)?password\s*:", low)
                or "reenter password" in low):
            return "confirm_password"
        if re.search(r"(^|\n)[^\n]*[>#]\s*$", data):
            return "cli"
        if re.search(r"password\s*:", low):
            return "current_password"
        return None

    def _normalize_prompt(self, rounds=3):
        """把设备退回 login: 提示。

        上一次登录失败/中断时，设备可能停在 `Enter new password:`、`Confirm password`
        或 `Password:` 中间态（这些提示不回显，屏幕看起来是空的）。这时直接发用户名
        会被当成密码/新密码，越试越乱。所以先无条件 Ctrl+C + 回车打断，再确认提示符。
        """
        def _read(seconds):
            buf = ""
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                c = self.driver.read_available()
                if c:
                    buf += c
                time.sleep(0.08)
            return buf

        for _ in range(rounds):
            buf = _read(0.4)
            if "login:" in buf.lower()[-400:]:
                return True
            try:
                self.driver.send_ctrl_c()
            except Exception:
                pass
            time.sleep(0.25)
            self.driver.send_line("")
            if "login:" in _read(0.9).lower()[-400:]:
                return True
        return True

    def _answer_ztp_if_prompt(self, timeout=2.5):
        """开机阶段若正停在 ZTP 提问，回 yes 退出 ZTP。返回 True 表示处理过。"""
        buf, start = "", time.monotonic()
        while time.monotonic() - start < timeout:
            chunk = self.driver.read_available()
            if chunk:
                buf += chunk
                self.emit("DEVICE", chunk)
                if fr.ztp_prompt_present(buf):
                    self.emit("WARNING",
                              "检测到开机 ZTP 提问：回答 yes 退出 ZTP"
                              "（设备会清空配置并重启到标准模式）。")
                    fr.send_boot_answer(self.driver, fr.ZTP_ANSWER)
                    # 设备随后会问 Do you want to continue (y/n)?，要回 y
                    t2, s2 = "", time.monotonic()
                    while time.monotonic() - s2 < 6:
                        c2 = self.driver.read_available()
                        if c2:
                            t2 += c2
                            self.emit("DEVICE", c2.rstrip())
                            if fr.RE_ZTP_CONFIRM.search(t2):
                                fr.send_boot_answer(self.driver, fr.ZTP_CONFIRM_ANSWER)
                                self.emit("EXEC", "$ y（确认切换标准模式）")
                                break
                        time.sleep(0.15)
                    return True
            time.sleep(0.15)
        # 没有 ZTP 提问：把读到的内容留给登录流程，避免吃掉 Password: 之类的提示
        self._prefetch = buf
        return False

    def _wait_login_prompt(self, timeout=600):
        buf, start = "", time.monotonic()
        while time.monotonic() - start < timeout:
            chunk = self.driver.read_available()
            if chunk:
                buf += chunk
                if re.search(r"login\s*:", chunk, re.I):
                    return True
            time.sleep(0.2)
        return False

    def login(self, username, current_password, new_password=None, change_password=False,
              auto_ztp=True):
        """返回 (ok, message)。异常在此吞掉并以 ok=False 返回，便于上层重试。"""
        self.changed = False
        self._sent_old = 0
        self._prefetch = ""      # ZTP 预检读到的数据要留给登录流程，不能丢
        self.forced_change = False
        deadline = time.monotonic() + self.TOTAL_TIMEOUT
        try:
            if auto_ztp and self._answer_ztp_if_prompt():
                self.emit("INFO", "已退出 ZTP，等待设备重启到标准模式后再登录。")
                if not self._wait_login_prompt(600):
                    return False, "退出 ZTP 后等待 login 提示超时。"
                deadline = time.monotonic() + self.TOTAL_TIMEOUT

            if auto_ztp:
                self._normalize_prompt()
            self.emit("INFO", "Console 登录：发送用户名，并识别设备实际返回的下一步提示。")
            self.driver.send_line(username)
            self.emit("EXEC", "$ " + username)

            steps = 0
            while steps < self.MAX_STEPS:
                steps += 1
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False, "登录流程总超时。请查看终端当前提示后重试。"
                state, _ = self._read_until(min(self.STAGE_TIMEOUT, remaining), self.classify)

                if state == "ztp_prompt":
                    self.emit("WARNING", "登录过程中出现 ZTP 提问，回答 yes 并等待重启后重试登录。")
                    fr.send_boot_answer(self.driver, fr.ZTP_ANSWER)
                    if not self._wait_login_prompt(600):
                        return False, "退出 ZTP 后等待 login 提示超时。"
                    self.driver.send_line(username)
                    self.emit("EXEC", "$ " + username)
                    deadline = time.monotonic() + self.TOTAL_TIMEOUT
                    continue

                if state == "auth_error":
                    return False, "设备返回 Login incorrect / 认证失败：请确认用户名与密码。"
                if state == "mismatch":
                    return False, "设备返回 Password does not match。两次输入不一致，请查看设备当前提示。"
                if state == "current_password":
                    if self._sent_old >= 1:
                        return False, "设备再次要求输入密码，但已无更多可尝试的凭据。"
                    self._sent_old += 1
                    self.driver.send_line(current_password)
                    self.emit("EXEC", "$ [当前密码已发送，内容隐藏]")
                    continue
                if state == "old_password":
                    if self._sent_old >= 2:
                        return False, "设备反复要求输入旧密码，已停止以避免盲目重试。"
                    self._sent_old += 1
                    self.driver.send_line(current_password)
                    self.emit("EXEC", "$ [旧密码（设备要求再次确认）已发送，内容隐藏]")
                    continue
                if state == "new_password":
                    if not new_password:
                        return False, ("设备要求设置新密码，但「新密码」为空。"
                                       "恢复出厂后设备强制改密，请在左侧填写新密码。")
                    if not change_password:
                        self.emit("WARNING",
                                  "设备强制要求首次改密（恢复出厂后必现）。"
                                  "虽然未勾选“首次登录后自动修改密码”，仍使用「新密码」完成，"
                                  "否则无法登录。")
                        self.forced_change = True
                    self.driver.send_line(new_password)
                    self.emit("EXEC", "$ [新密码已发送，内容隐藏]")
                    continue
                if state == "confirm_password":
                    if not new_password:
                        return False, "设备要求确认新密码，但「新密码」为空。"
                    self.driver.send_line(new_password)
                    self.emit("EXEC", "$ [确认新密码已发送，内容隐藏]")
                    self.changed = True
                    continue
                if state == "cli":
                    if self.changed and getattr(self, "forced_change", False):
                        return True, ("检测到 PAN-OS CLI 提示符；设备强制要求改密，"
                                      "已用「新密码」完成（未勾选自动改密也照做）。")
                    msg = ("检测到 PAN-OS CLI 提示符；首次密码设置/修改流程已完成。" if self.changed
                           else "检测到 PAN-OS CLI 提示符；Console 登录成功。")
                    return True, msg

                return False, "未识别设备登录提示（已按 %d 步处理）。请检查终端回显。" % steps
            return False, "登录状态机超过最大步数，已停止以免误操作。"
        except Exception as exc:
            return False, str(exc)
