import re
from datetime import datetime

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QFont, QTextCharFormat
from PySide6.QtWidgets import QPlainTextEdit


class TerminalWidget(QPlainTextEdit):
    """设备终端：把串口原始字节流还原成"像终端一样"的显示。

    串口回显有三个坑，不处理就是乱码：
      1. ANSI 控制序列（`ESC[0K` 擦行、`ESC[H` 定位）—— 原样显示会变成 `[K`
      2. 逐字符回显：每敲一个字符就用 `\\r` 回行首重画整行 —— 拼接会重复堆叠
      3. 一行被拆成很多小 chunk —— 每 chunk 打时间戳会把内容切碎

    做法：
      - 先剔除 ANSI / NUL
      - 维护"当前行"缓冲 + CR 状态：`\\r\\n` = 换行提交，单独 `\\r` = 该行重画（清空重来）
      - 连续输出只在首行打时间戳，静默 900ms 后另起一段
    """

    COLORS = {
        "INFO": "#9aa4b2", "EXEC": "#63b3ed", "DEVICE": "#e6edf3",
        "SUCCESS": "#68d391", "WARNING": "#f6c85f", "ERROR": "#fc8181",
    }
    INDENT = " " * 21

    # CSI / OSC / 单字符 ESC / NUL
    ANSI_RE = re.compile(
        r"\x1b\[[0-9;?]*[ -/]*[@-~]"
        r"|\x1b\][^\x07]*(?:\x07|\x1b\\)?"
        r"|\x1b[@-Z\\-_]"
        r"|\x00"
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setMaximumBlockCount(20000)
        self.setStyleSheet(
            "QPlainTextEdit{background:#10151d;color:#e6edf3;border:1px solid #2d3748;}")
        font = QFont("Consolas")
        font.setStyleHint(QFont.Monospace)
        font.setPointSize(10)
        self.setFont(font)

        self._line = ""             # 当前未提交的一行
        self._cr = False            # 上一字符是 CR（等下一字符判断 CRLF / 重画）
        self._block_open = False    # 本段设备输出是否已打时间戳
        self._last_blank = False

        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.timeout.connect(self._flush_line)

        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.timeout.connect(self._end_block)

    # ---------- 低层 ----------
    def _fmt(self, kind):
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(self.COLORS.get(kind, "#e6edf3")))
        return fmt

    def _insert(self, text, kind="DEVICE"):
        self.moveCursor(self.textCursor().MoveOperation.End)
        self.setCurrentCharFormat(self._fmt(kind))
        self.insertPlainText(text)

    def _at_line_start(self):
        text = self.toPlainText()
        return (not text) or text.endswith("\n")

    def _ensure_newline(self):
        if not self._at_line_start():
            self._insert("\n")

    # ---------- 行提交 ----------
    def _commit_line(self, line):
        # 在"整行"层面再清一次：转义序列可能被 chunk 边界切开，逐块匹配会漏
        line = self.ANSI_RE.sub("", line)
        line = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", line).strip()
        if not line:
            if not self._block_open or self._last_blank:
                return
        self._last_blank = not line

        if not self._block_open:
            self._ensure_newline()
            self._insert(f"[{datetime.now().strftime('%H:%M:%S')}] [DEVICE ] ")
            self._block_open = True

        self._insert(line + "\n")
        self._idle_timer.start(900)
        self.ensureCursorVisible()

    def _flush_line(self):
        if self._line:
            self._commit_line(self._line)
            self._line = ""

    def _end_block(self):
        self._flush_line()
        self._block_open = False

    # ---------- 对外 ----------
    def write_line(self, kind, message):
        if kind == "DEVICE":
            self._feed_device(message)
            return

        self._flush_line()
        self._block_open = False
        text = "" if message is None else str(message)
        if not text.strip():
            return

        stamp = datetime.now().strftime("%H:%M:%S")
        lines = self.ANSI_RE.sub("", text.replace("\r", "")).split("\n")
        for i, line in enumerate(lines):
            if i:
                self._insert("\n")
                self._insert(self.INDENT + line, kind)
            else:
                self._ensure_newline()
                self._insert(f"[{stamp}] [{kind:<7}] " + line, kind)
        self._insert("\n")
        self._last_blank = False
        self.ensureCursorVisible()

    def _feed_device(self, raw):
        text = self.ANSI_RE.sub("", str(raw))
        for ch in text:
            if self._cr:
                self._cr = False
                if ch == "\n":                 # CRLF → 正常换行
                    self._commit_line(self._line)
                    self._line = ""
                    continue
                self._line = ""                # 单独 CR → 回行首重画

            if ch == "\r":
                self._cr = True
            elif ch == "\n":
                self._commit_line(self._line)
                self._line = ""
            else:
                self._line += ch

        if self._line:
            self._flush_timer.start(260)
