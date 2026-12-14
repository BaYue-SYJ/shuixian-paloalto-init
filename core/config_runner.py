"""配置下发 / commit / ZTP 处理的同步实现，供下发器与一键流程共用。"""
import re
import time


class ZtpError(RuntimeError):
    """设备处于 ZTP 模式，配置命令被禁用。"""


class ConfigRunner:
    ERROR_MARKERS = (
        "invalid syntax", "syntax error", "unknown keyword", "incomplete command",
        "invalid value", "not a valid", "server error", "error: ", "unknown command",
    )
    COMMIT_START_MARKERS = (
        "in progress", "has been submitted", "committed successfully",
        "commit failed", "failed to commit", "validation error", "error:",
    )
    ZTP_MARKERS = ("zero touch provisioning", "ztp is in progress", "ztp process")

    def __init__(self, driver, emit):
        self.driver = driver
        self.emit = emit
        self.in_config = False

    # ---------- 基础读写 ----------
    def collect(self, timeout, stop_markers=None, quiet=1.5, return_on_quiet=True):
        collected = ""
        start = time.monotonic()
        last = start
        while time.monotonic() - start < timeout:
            chunk = self.driver.read_available()
            if chunk:
                collected += chunk
                last = time.monotonic()
                self.emit("DEVICE", chunk)
                if stop_markers:
                    low = collected.lower()
                    if any(m in low for m in stop_markers):
                        return collected
            elif collected and return_on_quiet and time.monotonic() - last > quiet:
                return collected
            elif not collected and time.monotonic() - start > 6:
                return collected
            time.sleep(0.12)
        return collected

    def is_ztp(self, text):
        low = text.lower()
        return any(m in low for m in self.ZTP_MARKERS)

    def fail_if_error(self, text, what):
        low = text.lower()
        for marker in self.ERROR_MARKERS:
            if marker in low:
                snippet = text.strip().replace("\r", "")
                raise RuntimeError(f"{what} 被设备拒绝（命中 `{marker.strip()}`）：\n{snippet[-600:]}")
        return text

    # ---------- 分页器 ----------
    PAGER_MARKERS = ("press return for more", "q when done", "help --", "command not available")

    def ensure_pager_off(self):
        """关掉 CLI 分页器。否则长输出会进 less，轮询读不到结果。"""
        cmd = "run set cli pager off" if self.in_config else "set cli pager off"
        try:
            self.driver.send_line(cmd)
            self.collect(4)
            self.emit("INFO", "已关闭 CLI 分页器（pager off）。")
        except Exception:
            pass

    def escape_pager(self):
        """若输出落进 less 的 HELP，发 q 退出，避免后续命令全被吞。"""
        try:
            self.driver.send_line("q")
            self.collect(2)
            self.emit("WARNING", "检测到 CLI 分页器（less），已发送 q 退出。")
        except Exception:
            pass

    # ---------- 配置模式 ----------
    def enter_config(self):
        self.emit("INFO", "进入 configuration 模式。")
        self.driver.send_line("configure")
        out = self.collect(12)
        low = out.lower()
        if "unknown command" in low and "configure" in low:
            self.emit("WARNING", "设备已处于 configuration 模式，跳过 configure。")
        else:
            self.fail_if_error(out, "configure")
        self.in_config = True

    def exit_config(self):
        # 运行模式下发 exit 会注销会话，只有配置模式才发
        if not self.in_config:
            return
        try:
            self.driver.send_line("exit")
            self.collect(8)
        except Exception:
            pass
        self.in_config = False

    # ---------- commit ----------
    @staticmethod
    def job_state(text):
        low = text.lower()
        m = re.search(r"\b(fin|act)\b[^\n]{0,16}\b(ok|fail|pend)\b", low)
        if m:
            return m.group(1), m.group(2)
        return None, None

    @staticmethod
    def job_details(text):
        low = text.lower()
        i = low.find("details:")
        if i < 0:
            return ""
        seg = text[i:]
        j = seg.lower().find("description:")
        if j > 0:
            seg = seg[:j]
        return " ".join(seg.split())

    def wait_commit(self, job_id, timeout=300):
        try:
            if hasattr(self.driver, "send_ctrl_c"):
                self.driver.send_ctrl_c()
                self.emit("INFO", "已发送 Ctrl+C 返回命令行，开始查询 commit 作业状态。")
                self.collect(6)
        except Exception:
            pass

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.driver.send_line(f"run show jobs id {job_id}")
            text = self.collect(20, quiet=1.5)
            low = text.lower()
            if any(m in low for m in self.PAGER_MARKERS):
                self.escape_pager()
                self.ensure_pager_off()
                continue
            status, result = self.job_state(text)
            if status == "fin":
                if result == "ok":
                    return True
                detail = self.job_details(text)
                raise RuntimeError(
                    f"commit 作业 {job_id} 失败（Result={result.upper()}）。"
                    + (f"\n设备给出的原因：{detail}" if detail else "")
                    + f"\n提示：候选配置校验未通过，改动未生效。可用 `show jobs id {job_id}` 复看。")
            time.sleep(1.5)
        raise TimeoutError(f"commit 作业 {job_id} 在 {timeout} 秒内没有结束，"
                           f"请用 `run show jobs id {job_id}` 查看进度。")

    def push(self, commands, do_commit=True):
        """在已进入配置模式的前提下逐条下发并 commit。

        返回 (message, committed)；命中 ZTP 时抛 ZtpError，由上层决定是否退 ZTP。
        """
        total = len(commands)
        self.ensure_pager_off()
        for idx, command in enumerate(commands, 1):
            self.emit("EXEC", f"[$ {idx}/{total}] $ {command}")
            self.driver.send_line(command)
            out = self.collect(15)
            if self.is_ztp(out):
                raise ZtpError("设备处于 ZTP（零接触配置）模式，配置命令被禁用。")
            self.fail_if_error(out, f"命令 {idx}/{total}（{command}）")

        if not do_commit:
            return f"已下发 {total} 条命令，但按选择未执行 commit（候选配置未生效）。", False

        committed = False
        # 恢复出厂 / 退出 ZTP 后设备会先跑一次 auto-commit，期间手动 commit 会被拒绝：
        #   Server error : Commit job was not queued since auto-commit not yet finished successfully.
        # 必须等它跑完再重发 commit。
        for attempt in range(1, 9):
            self.emit("INFO", "开始 commit（PAN-OS 10.x 异步作业，随后自动查询作业状态）。")
            self.driver.send_line("commit")
            out = self.collect(45, stop_markers=self.COMMIT_START_MARKERS, return_on_quiet=False)
            low = out.lower()

            if self.is_ztp(out):
                raise ZtpError("设备处于 ZTP 模式，commit 被拒绝。")

            m_job = re.search(r"commit job\s+(\d+)", low)
            if "auto-commit" in low and not m_job:
                self.emit("WARNING",
                          "设备 auto-commit 尚未完成，本次 commit 被拒绝（第 %d 次）。"
                          "等 30 秒后重试。原始回显：%s"
                          % (attempt, " ".join(out.split())[-160:]))
                time.sleep(30)
                continue

            if "committed successfully" in low:
                committed = True
                self.emit("SUCCESS", "commit 完成。")
                break

            m = re.search(r"commit job\s+(\d+)", low)
            if not m:
                raise RuntimeError("commit 没有返回可识别的作业号，原始回显：\n" + out.strip()[-400:])
            job_id = m.group(1)
            self.emit("INFO", f"commit 作业号 {job_id}，轮询作业状态（最长 300 秒）。")
            committed = self.wait_commit(job_id)
            self.emit("SUCCESS", f"commit 作业 {job_id} 结果为 OK。")
            break
        else:
            raise RuntimeError("auto-commit 迟迟没有结束，手动 commit 多次被拒。"
                               "请在设备上执行 `show jobs all` 确认 auto-commit 状态后重试。")
        return f"已下发 {total} 条命令并提交成功。", committed

    # ---------- ZTP ----------
    def disable_ztp(self, timeout=300):
        """退出 ZTP：set system ztp disable → 确认 y → 设备清空配置并重启到标准模式。"""
        self.emit("WARNING", "设备处于 ZTP 模式，执行 set system ztp disable（会清空配置并重启）。")
        cmd = "run set system ztp disable" if self.in_config else "set system ztp disable"
        self.driver.send_line(cmd)
        out = self.collect(15, stop_markers=("(y/n)", "please type"))
        if not re.search(r"\(y/n\)|please type", out, re.I):
            alt = "set system ztp disable" if self.in_config else "run set system ztp disable"
            self.driver.send_line(alt)
            out = self.collect(15, stop_markers=("(y/n)", "please type"))
        if not re.search(r"\(y/n\)|please type", out, re.I):
            raise TimeoutError("没有等到 ZTP 退出确认提示，原始回显：\n" + out.strip()[-400:])

        self.emit("WARNING", "已确认，发送 y。设备将清空配置并重启到标准模式。")
        self.driver.send_line("y")
        self.collect(300, stop_markers=("rebooting", "restarting", "stopping pan software",
                                        "shutting down", "login:"), return_on_quiet=False)
        self.in_config = False
        return True

