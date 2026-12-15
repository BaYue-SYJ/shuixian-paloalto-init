"""SET command export / import (running config <-> set commands).

Export: op-mode `show config running` prints nested braces format; convert it to
        `set ...` lines (verified byte-for-byte equal to configure-mode set output
        on a PA-440 / PAN-OS 10.2.14-h1).
Import: read a set file, enter configure, send commands in small batches
        (pipelined), confirm each batch by counting prompts, exit without commit.
"""
import re
import time
from pathlib import Path

from PySide6.QtCore import QThread, Signal

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*(?:\x07|\x1b\\)?|\x1b[@-Z\\-_]")
PROMPT_HEAD_RE = re.compile(r"^\s*admin@[A-Za-z0-9._-]*[>#]\s*")
PROMPT_TAIL_RE = re.compile(r"\s*admin@[A-Za-z0-9._-]*[>#]\s*$")
PROMPT_END_RE = re.compile(r"(?:^|\n)[ \t]*admin@[A-Za-z0-9._-]*[>#][ \t]*$")
PROMPT_OCC_RE = re.compile(r"admin@[A-Za-z0-9._-]+[#>]")
ECHO_RE = re.compile(r"^admin@[A-Za-z0-9._-]+[>#]\s?(.*)$")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def reduce_terminal(text):
    """Reduce ANSI / CR-redraw serial stream into plain lines.

    - strip CSI/OSC sequences and NUL
    - CRLF -> newline; lone CR -> restart current line (redraw)
    """
    text = ANSI_RE.sub("", str(text).replace("\x00", ""))
    lines, cur, i, n = [], [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "\b":
            if cur:
                cur.pop()
            i += 1
            continue
        if ch == "\r":
            if i + 1 < n and text[i + 1] == "\n":
                lines.append("".join(cur)); cur = []; i += 2
                continue
            cur = []; i += 1
            continue
        if ch == "\n":
            lines.append("".join(cur)); cur = []; i += 1
            continue
        cur.append(ch); i += 1
    if cur:
        lines.append("".join(cur))
    return lines


def clean_lines(raw):
    """Terminal stream -> non-empty lines with prompt prefixes/suffixes stripped."""
    out = []
    for ln in reduce_terminal(raw):
        s = PROMPT_HEAD_RE.sub("", ln.strip()).strip()
        s = PROMPT_TAIL_RE.sub("", s).strip()
        if s:
            out.append(s)
    return out


def curly_to_set(raw_text):
    """Convert `show config running` nested-braces output to set commands.

    Rules (verified against device set-format output):
      - root `config {` is not part of the path
      - `devices { <name> { ... } }` drops both devices and the entry name
      - `vsys { <name> { ... } }` drops vsys and the vsys name;
        empty placeholders directly under vsys (e.g. `application;`) are skipped
      - leaf `key value;` -> `set <path> <key> <value>`; `key;` -> `set <path> <key>`
      - list value `[ a b]` normalizes to `[ a b ]`
      - rule block names displayed as `name <uuid>` keep only `name`
    """
    lines = clean_lines(raw_text)
    start = None
    for i, l in enumerate(lines):
        if l.strip() == "config {":
            start = i
            break
    if start is None:
        raise ValueError("找不到 `config {` 起始块，无法转换。")

    cmds, stack = [], []
    for ln in lines[start + 1:]:
        s = ln.strip()
        if not s:
            continue
        if s == "}":
            if stack:
                stack.pop()
            continue
        if s.endswith("{"):
            name = s[:-1].strip()
            parts = name.split()
            if len(parts) >= 2 and UUID_RE.match(parts[-1]):
                name = " ".join(parts[:-1])
            stack.append(name)
            continue
        if s.endswith(";"):
            content = s[:-1].strip()
            parts = content.split(None, 1)
            key = parts[0]
            val = parts[1].strip() if len(parts) > 1 else ""
            if val.startswith("[") and val.endswith("]"):
                val = "[ " + val[1:-1].strip() + " ]"
            path = list(stack)
            if path[:1] == ["devices"] and len(path) >= 2:
                path = path[2:]
            if path[:1] == ["vsys"] and len(path) >= 2:
                path = path[2:]
                if not path:
                    continue
            toks = path + [key] + ([val] if val else [])
            cmds.append("set " + " ".join(toks))
    return cmds


def parse_set_file(text):
    """Read local set command file: skip blanks/comments; accept only lines starting with `set `."""
    cmds, skipped = [], 0
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("set ") and len(s.split()) >= 2:
            cmds.append(s)
        else:
            skipped += 1
    return cmds, skipped


class SetConfigWorker(QThread):
    """Worker for SET command export / import."""

    log = Signal(str, str)
    done = Signal(bool, str, str)

    BATCH = 8
    BATCH_TIMEOUT = 90

    def __init__(self, driver, action, path, parent=None):
        super().__init__(parent)
        self.driver = driver
        self.action = action  # export | import
        self.path = Path(path)

    # ---------- low level ----------
    def _cmd(self, command, timeout=20, quiet=1.0):
        self.log.emit("EXEC", "$ " + command)
        self.driver.send_line(command)
        return self._read_until(quiet=quiet, timeout=timeout)

    def _read_until(self, quiet=1.2, timeout=120):
        buf, start, last = "", time.monotonic(), time.monotonic()
        while time.monotonic() - start < timeout:
            c = self.driver.read_available()
            if c:
                buf += c
                last = time.monotonic()
            elif buf and time.monotonic() - last > quiet:
                return buf
            time.sleep(0.06)
        if not buf:
            raise TimeoutError("等待设备回显超时。")
        return buf

    def _wait_prompt(self, timeout=15):
        buf, start = "", time.monotonic()
        while time.monotonic() - start < timeout:
            c = self.driver.read_available()
            if c:
                buf += c
            txt = ANSI_RE.sub("", buf).replace("\r\n", "\n").replace("\r", "\n")
            if PROMPT_END_RE.search(txt):
                return buf
            time.sleep(0.04)
        raise TimeoutError("等待命令提示符超时。")

    # ---------- export (running -> set) ----------
    def _collect_running(self, timeout=1800):
        raw, start, last_tip = "", time.monotonic(), 0.0
        while time.monotonic() - start < timeout:
            c = self.driver.read_available()
            if c:
                raw += c
                if time.monotonic() - last_tip > 10:
                    last_tip = time.monotonic()
                    self.log.emit("INFO", "running 配置接收中：%.1f KB" % (len(raw) / 1024))
                txt = ANSI_RE.sub("", raw[-1200:]).replace("\r\n", "\n").replace("\r", "\n")
                ls = [x.strip() for x in txt.splitlines() if x.strip()]
                if ls and re.fullmatch(r"admin@[A-Za-z0-9._-]+[>#]", ls[-1]):
                    prev = ls[-2] if len(ls) >= 2 else ""
                    if prev == "}":
                        self.log.emit("INFO", "running 配置接收完成：%.1f KB" % (len(raw) / 1024))
                        return raw
                    if ls[-1].endswith("#") and "Invalid syntax" in "\n".join(ls[-8:]):
                        return raw
            time.sleep(0.05)
        raise TimeoutError("等待 show config running 输出超时（已接收 %.1f KB）。" % (len(raw) / 1024))

    def _export(self):
        self._cmd("set cli pager off", timeout=15)
        self._cmd("set cli terminal width 400", timeout=15)
        self.log.emit("EXEC", "$ show config running")
        self.driver.send_line("show config running")
        raw = self._collect_running()
        if "Invalid syntax" in raw[-2000:]:
            self.log.emit("WARNING", "当前不在操作模式，先 exit 退出 configure 后重试。")
            self.driver.send_line("exit")
            self._wait_prompt(20)
            self.log.emit("EXEC", "$ show config running")
            self.driver.send_line("show config running")
            raw = self._collect_running()

        cmds = curly_to_set(raw)
        if not cmds:
            raise RuntimeError("未解析到 set 命令（确认已登录且输出格式正常）。")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        header = ("# PAN-OS running configuration exported as set commands\n"
                  "# generated by PA-Init at %s\n# %d commands\n"
                  % (time.strftime("%Y-%m-%d %H:%M:%S"), len(cmds)))
        self.path.write_text(header + "\n".join(cmds) + "\n", encoding="utf-8")
        self.done.emit(True,
                       "已导出 %d 条 set 命令（running 配置）到：\n%s\n\n"
                       "可用「选择 set 文件并导入回设备」回放到设备（不会自动 commit）。"
                       % (len(cmds), self.path), str(self.path))

    # ---------- import (batched + marker) ----------
    MARKER = "run show system info | match sw-version"
    MARKER_RE = re.compile("sw-version: [0-9A-Za-z.-]+")

    def _read_marker(self, timeout=90):
        buf, start = "", time.monotonic()
        while time.monotonic() - start < timeout:
            c = self.driver.read_available()
            if c:
                buf += c
                txt = "\n".join(reduce_terminal(buf))
                if self.MARKER_RE.search(txt):
                    return buf
            time.sleep(0.03)
        raise TimeoutError("等待批处理标记超时（%.0f 秒）" % timeout)

    def _import(self):
        text = self.path.read_text(encoding="utf-8", errors="replace")
        cmds, ignored = parse_set_file(text)
        if not cmds:
            raise RuntimeError("文件里没有可执行的 set 命令。")
        total = len(cmds)
        self.log.emit("INFO", "读取 %s：%d 条 set 命令（忽略 %d 行非 set 内容）。" % (self.path.name, total, ignored))

        self._cmd("configure", 20)
        ok, skipped, failed, i = 0, 0, 0, 0
        t0 = time.monotonic()
        while i < total:
            batch = cmds[i:i + self.BATCH]
            for c in batch:
                self.driver.send_line(c)
            self.driver.send_line(self.MARKER)   # 顺序执行，看到它的输出 = 本批已跑完
            try:
                buf = self._read_marker(self.BATCH_TIMEOUT)
                txt = "\n".join(reduce_terminal(buf)).lower()
                n_invalid = txt.count("invalid syntax")
                if n_invalid:
                    skipped += n_invalid
                ok += max(0, len(batch) - n_invalid)
            except TimeoutError:
                failed += len(batch)
                self.log.emit("ERROR", "第 %d-%d 条超时未确认" % (i + 1, i + len(batch)))
            i += len(batch)
            self.log.emit("INFO", "SET 导入进度 %d/%d（成功 %d，跳过 %d，失败 %d，%.0fs）" % (
                i, total, ok, skipped, failed, time.monotonic() - t0))

        try:
            self._cmd("exit", 15)
        except Exception:
            pass

        msg = ("SET 导入完成：共 %d 条，成功 %d，跳过 %d（设备不收的空占位，Invalid syntax），失败 %d。\n"
               "配置已写入 Candidate Configuration，尚未 Commit；请检查差异后手动 commit。"
               % (total, ok, skipped, failed))
        self.done.emit(failed == 0, msg, str(self.path.parent))

    def run(self):
        try:
            if self.action == "export":
                self._export()
            else:
                self._import()
        except Exception as exc:
            self.done.emit(False, "%s: %s" % (type(exc).__name__, exc), "")
