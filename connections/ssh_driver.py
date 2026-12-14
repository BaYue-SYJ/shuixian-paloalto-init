import socket
import time
import paramiko

class SSHDriver:
    def __init__(self, host, port, username, password, accept_unknown_host=False, timeout=10):
        self.host, self.port = host, int(port)
        self.username, self.password = username, password
        self.accept_unknown_host = accept_unknown_host
        self.timeout = timeout
        self.client = None
        self.channel = None

    def connect(self):
        client = paramiko.SSHClient()
        client.load_system_host_keys()
        if self.accept_unknown_host:
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(
            hostname=self.host, port=self.port, username=self.username,
            password=self.password, timeout=self.timeout,
            banner_timeout=self.timeout, auth_timeout=self.timeout,
            look_for_keys=False, allow_agent=False
        )
        self.client = client
        self.channel = client.invoke_shell(width=160, height=48)
        self.channel.settimeout(0.2)
        time.sleep(0.4)
        return self.read_available()

    def read_available(self, wait=0.0):
        """非阻塞读取。wait 仅用于确实需要等待的场合，轮询路径不要传值，
        否则会在 GUI 线程里每 180ms 睡 150ms，界面明显发滞。"""
        if not self.channel:
            return ""
        if wait:
            time.sleep(wait)
        chunks = []
        while self.channel.recv_ready():
            chunks.append(self.channel.recv(65535).decode("utf-8", errors="replace"))
        return "".join(chunks)

    def send_line(self, command):
        if not self.channel or self.channel.closed:
            raise RuntimeError("SSH channel is not connected")
        self.channel.send(command + "\n")

    def send_raw(self, data):
        """发送原始字符串，用于方向键等控制序列。"""
        if not self.channel or self.channel.closed:
            raise RuntimeError("SSH channel is not connected")
        self.channel.send(data.decode("utf-8", "replace") if isinstance(data, bytes) else data)

    def send_ctrl_c(self):
        """发 Ctrl+C：把提交进度提示打断，拿回 CLI 提示符。"""
        if not self.channel or self.channel.closed:
            raise RuntimeError("SSH channel is not connected")
        self.channel.send("\x03")

    def close(self):
        try:
            if self.channel:
                self.channel.close()
        finally:
            if self.client:
                self.client.close()
        self.channel = self.client = None
