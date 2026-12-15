"""Workers for native PAN-OS XML configuration transfer through CLI + TFTP.

SET command export/import lives in core/set_ops.py and is re-exported at the bottom
(so existing ``from core.config_transfer import SetConfigWorker, parse_set_file`` keeps working).
"""
import re
import shutil
import time
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from core.tftp_server import TFTPServer

PROMPT_RE = re.compile(r"admin@[A-Za-z0-9._-]*[>#]\s*")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
PROMPT_END_RE = re.compile(r"(?:^|\n)[ \t]*admin@[A-Za-z0-9._-]*[>#][ \t]*$")


def clean_cli_output(text):
    """去掉串口逐字符回显插入的提示符碎片、[edit] 行，并压缩空行。"""
    text = PROMPT_RE.sub("", str(text))
    lines = [ln for ln in text.replace("\r", "").splitlines()]
    lines = [ln for ln in lines if ln.strip() not in ("[edit]", "")]
    lines = [ln for ln in lines if not re.match(r"^(run\s+)+(show|set|configure|exit|load|commit)\b", ln)
             and not re.match(r"^(show|set|configure|exit|load config|commit|tftp)\b", ln)]
    out = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", out).strip()


class ConfigTransferWorker(QThread):
    log = Signal(str, str)
    done = Signal(bool, str, str)

    def __init__(self, driver, action, local_dir, firewall_ip, filename="running-config.xml",
                 want_diff=False, parent=None):
        super().__init__(parent)
        self.driver = driver
        self.action = action  # export | import
        self.local_dir = Path(local_dir).resolve()
        self.firewall_ip = firewall_ip.strip()
        self.filename = filename
        self.want_diff = want_diff
        self.server = None

    def _collect(self, timeout=25, quiet=1.5, fatal=True):
        buf, start, last = "", time.monotonic(), time.monotonic()
        while time.monotonic() - start < timeout:
            chunk = self.driver.read_available()
            if chunk:
                buf += chunk
                last = time.monotonic()
                self.log.emit("DEVICE", chunk)
                low = buf.lower()
                if fatal and any(x in low for x in ("invalid syntax", "unknown command", "error:", "failed")):
                    raise RuntimeError(buf[-1200:])
            elif buf and time.monotonic() - last > quiet:
                return buf
            time.sleep(.12)
        if not buf:
            raise TimeoutError("等待 PAN-OS CLI 回显超时。")
        return buf

    def _cmd(self, command, timeout=25, fatal=True):
        self.log.emit("EXEC", "$ " + command)
        self.driver.send_line(command)
        return self._collect(timeout, fatal=fatal)

    def _wait_prompt(self, timeout=900, label=""):
        """按提示符回到行尾判断命令完成；长命令期间每 10 秒报一次进度。"""
        buf, start, last_tip = "", time.monotonic(), 0.0
        while time.monotonic() - start < timeout:
            c = self.driver.read_available()
            if c:
                buf += c
                if time.monotonic() - last_tip > 10:
                    last_tip = time.monotonic()
                    self.log.emit("INFO", "%s 仍在执行…（已接收 %.1f KB，%.0f 秒）"
                                  % (label or "命令", len(buf) / 1024.0, time.monotonic() - start))
                txt = ANSI_RE.sub("", buf.replace("\r\n", "\n").replace("\r", "\n"))
                if PROMPT_END_RE.search(txt):
                    return buf
            time.sleep(0.05)
        raise TimeoutError("%s 超时（%.0f 秒，已接收 %.1f KB）。" % (label or "命令", timeout, len(buf) / 1024.0))

    def run(self):
        try:
            if not self.firewall_ip:
                raise ValueError("请填写防火墙能够访问的本机 TFTP IPv4 地址。")
            self.local_dir.mkdir(parents=True, exist_ok=True)
            if self.action == "export":
                self.filename = "running-config.xml"
                dest = self.local_dir / self.filename
                if dest.exists():
                    stamp = time.strftime("%Y%m%d_%H%M%S")
                    dest.rename(self.local_dir / f"running-config_{stamp}.xml")
                self.log.emit("INFO", f"启动本机 TFTP 服务，等待防火墙导出到 {dest}")
            else:
                source = self.local_dir / self.filename
                if not source.is_file():
                    raise FileNotFoundError(f"找不到待导入 XML：{source}")
                self.filename = "pa-init-import.xml"
                shutil.copy2(source, self.local_dir / self.filename)
                self.log.emit("INFO", f"已准备导入文件：{source.name}（{source.stat().st_size} bytes）")

            self.server = TFTPServer(self.local_dir).start()
            self.log.emit("INFO", "TFTP 服务已监听 UDP/69；请确认 Windows 防火墙允许入站 UDP 69 和后续 TFTP 数据端口。")

            if self.action == "export":
                self._cmd(f"tftp export configuration from running-config.xml to {self.firewall_ip}", timeout=180)
                deadline = time.monotonic() + 180
                dest = self.local_dir / "running-config.xml"
                while time.monotonic() < deadline and not dest.exists():
                    if self.server.error:
                        raise RuntimeError("TFTP 服务错误：" + self.server.error)
                    time.sleep(.25)
                if not dest.exists() or dest.stat().st_size == 0:
                    raise TimeoutError("未收到 running-config.xml。检查本机 IP、路由和 Windows 防火墙。")
                self.done.emit(True, f"配置导出成功：{dest}\n文件大小：{dest.stat().st_size} bytes", str(dest))

            else:
                t_start = time.monotonic()
                self._cmd(f"tftp import configuration from {self.firewall_ip} file {self.filename}", timeout=180)
                transfer_deadline = time.monotonic() + 300
                while time.monotonic() < transfer_deadline and not self.server.transferred:
                    if self.server.error:
                        raise RuntimeError("TFTP 服务错误：" + self.server.error)
                    time.sleep(.2)
                if not self.server.transferred:
                    raise TimeoutError("防火墙没有完成 XML 文件下载（TFTP RRQ 未完成）。")
                self.log.emit("INFO", "TFTP 传输完成（%.1f 秒），进入 configure 并加载配置…" % (time.monotonic() - t_start))

                self._cmd("configure")
                try:
                    # 用提示符判断 load 结束：大配置加载可能要几十秒，静默检测会提前往下走
                    self.log.emit("EXEC", "$ load config from %s" % self.filename)
                    self.driver.send_line(f"load config from {self.filename}")
                    out = self._wait_prompt(900, "load config from")
                    low = out.lower()
                    if "invalid syntax" in low or "failed" in low or "error:" in low:
                        raise RuntimeError("load config 被拒绝：" + out[-600:])
                    self.log.emit("INFO", "load config 完成（%.1f 秒）。" % (time.monotonic() - t_start))

                    if self.want_diff:
                        # 可选：生成 config diff。大配置下 diff 文本巨大，9600 串口输出非常慢，默认关闭
                        self.log.emit("EXEC", "$ run show config diff")
                        self.driver.send_line("run show config diff")
                        diff = self._wait_prompt(1800, "run show config diff")
                        body = clean_cli_output(diff)
                        stamp = time.strftime("%Y%m%d_%H%M%S")
                        diff_path = self.local_dir / f"config-diff_{stamp}.txt"
                        diff_path.write_text(body or "(no difference)", encoding="utf-8")
                        if body:
                            self.log.emit("INFO", f"配置差异已保存：{diff_path}")
                            summary = "候选配置与现网存在差异，已保存到：\n%s" % diff_path
                        else:
                            self.log.emit("INFO", "run show config diff 无输出：候选配置与现网一致。")
                            summary = "候选配置与现网一致（无差异）。"
                    else:
                        summary = ("未生成 config diff（大配置下 diff 输出很慢，默认跳过）。\n"
                                   "需要查看差异：在终端进入 configure 后执行 run show config diff。")
                        diff_path = self.local_dir

                    self.done.emit(True,
                                   "XML 已传入设备并加载到 candidate configuration。\n"
                                   "尚未 Commit。\n\n%s\n\n"
                                   "确认无误后再手动 Commit。" % summary,
                                   str(diff_path))
                finally:
                    self._cmd("exit", fatal=False)
        except Exception as exc:
            self.done.emit(False, f"{type(exc).__name__}: {exc}", "")
        finally:
            if self.server:
                self.server.stop()


from core.set_ops import SetConfigWorker, parse_set_file, curly_to_set  # noqa: E402,F401
