import time
import serial
import serial.tools.list_ports

def list_serial_ports():
    return [
        {"device": p.device, "description": p.description or "", "hwid": p.hwid or ""}
        for p in serial.tools.list_ports.comports()
    ]

class ConsoleDriver:
    def __init__(self, port, baudrate=9600):
        self.port = port
        self.baudrate = int(baudrate)
        self.serial = None

    def connect(self):
        self.serial = serial.Serial(
            port=self.port, baudrate=self.baudrate,
            bytesize=serial.EIGHTBITS, parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE, timeout=0.15,
            write_timeout=2
        )
        time.sleep(0.3)
        return self.read_available()

    def read_available(self):
        if not self.serial or not self.serial.is_open:
            return ""
        chunks = []
        while self.serial.in_waiting:
            chunks.append(self.serial.read(self.serial.in_waiting))
        return b"".join(chunks).decode("utf-8", errors="replace")

    def send_line(self, command):
        if not self.serial or not self.serial.is_open:
            raise RuntimeError("Console port is not connected")
        self.serial.write((command + "\r\n").encode("utf-8"))

    def send_raw(self, data):
        """发送原始字节/字符串，用于方向键等控制序列。"""
        if not self.serial or not self.serial.is_open:
            raise RuntimeError("Console port is not connected")
        self.serial.write(data.encode("utf-8") if isinstance(data, str) else data)

    def send_ctrl_c(self):
        """发 Ctrl+C：把提交进度提示打断，拿回 CLI 提示符。"""
        if not self.serial or not self.serial.is_open:
            raise RuntimeError("Console port is not connected")
        self.serial.write(b"\x03")

    def close(self):
        if self.serial and self.serial.is_open:
            self.serial.close()
        self.serial = None
