"""Workers for native PAN-OS XML configuration transfer through CLI + TFTP."""
import re, shutil, time
from pathlib import Path
from PySide6.QtCore import QThread, Signal
from core.tftp_server import TFTPServer

PROMPT_RE = re.compile(r"admin@[A-Za-z0-9._-]*[>#]\s*")


def clean_cli_output(text):
    """去掉串口逐字符回显插入的提示符碎片、[edit] 行，并压缩空行。"""
    text = PROMPT_RE.sub("", str(text))
    lines = [ln for ln in text.replace("\r", "").splitlines()]
    lines = [ln for ln in lines if ln.strip() not in ("[edit]", "")]
    # 去掉命令行回显（"run run show config diff" 之类），真实内容不会以这些词开头
    lines = [ln for ln in lines if not re.match(r"^(run\s+)+(show|set|configure|exit|load|commit)\b", ln)
             and not re.match(r"^(show|set|configure|exit|load config|commit|tftp)\b", ln)]
    out = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", out).strip()


class ConfigTransferWorker(QThread):
    log = Signal(str, str)
    done = Signal(bool, str, str)

    def __init__(self, driver, action, local_dir, firewall_ip, filename="running-config.xml", parent=None):
        super().__init__(parent)
        self.driver = driver
        self.action = action  # export | import
        self.local_dir = Path(local_dir).resolve()
        self.firewall_ip = firewall_ip.strip()
        self.filename = filename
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
                # Use the device's native running-config snapshot; this is an importable PAN-OS XML file.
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
                self._cmd(f"tftp import configuration from {self.firewall_ip} file {self.filename}", timeout=180)
                transfer_deadline = time.monotonic() + 30
                expected_path = str((self.local_dir / self.filename).resolve())
                while time.monotonic() < transfer_deadline and not self.server.transferred:
                    if self.server.error:
                        raise RuntimeError("TFTP 服务错误：" + self.server.error)
                    time.sleep(.2)
                if not self.server.transferred:
                    raise TimeoutError("防火墙没有完成 XML 文件下载（TFTP RRQ 未完成）。")
                self._cmd("configure")
                try:
                    self._cmd(f"load config from {self.filename}", timeout=120)
                    # 配置模式下平台命令要加 run 前缀，直接写 show config diff 是 Invalid syntax
                    diff = self._cmd("run show config diff", timeout=90, fatal=False)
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

class CliXmlViewWorker(QThread):
    """Collect XML-formatted CLI display for troubleshooting; explicitly not an importable snapshot."""
    log = Signal(str, str)
    done = Signal(bool, str, str)

    def __init__(self, driver, output_path, parent=None):
        super().__init__(parent)
        self.driver = driver
        self.output_path = Path(output_path)

    def run(self):
        try:
            chunks = []
            def collect(timeout=90):
                buf, start, last = "", time.monotonic(), time.monotonic()
                last_log = 0.0
                while time.monotonic()-start < timeout:
                    c = self.driver.read_available()
                    if c:
                        buf += c; last = time.monotonic()
                        # 每 3 秒最多提示一次，避免刷屏
                        if time.monotonic() - last_log > 3:
                            last_log = time.monotonic()
                            self.log.emit("INFO", f"CLI XML 展示数据接收中：累计 {len(buf)} 字符（内容不写入审计日志）。")
                    elif buf and time.monotonic()-last > 2:
                        return buf
                    time.sleep(.12)
                return buf
            for cmd in ("set cli pager off", "set cli config-output-format xml", "configure", "show", "exit", "set cli config-output-format default"):
                self.log.emit("EXEC", "$ " + cmd)
                self.driver.send_line(cmd)
                out = collect(120 if cmd == "show" else 15)
                chunks.append(f"<!-- CLI command: {cmd} -->\n{clean_cli_output(out)}\n")
            self.output_path.parent.mkdir(parents=True, exist_ok=True)
            self.output_path.write_text("\n".join(chunks), encoding="utf-8")
            self.done.emit(True, "已保存 CLI XML 格式展示结果。注意：这是 CLI 展示格式，不是可直接 load/import 的原生配置快照。", str(self.output_path))
        except Exception as exc:
            self.done.emit(False, f"{type(exc).__name__}: {exc}", "")
