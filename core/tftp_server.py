"""Small single-transfer TFTP server for PAN-OS CLI configuration import/export.

The firewall initiates the TFTP transfer. The server only serves/writes files in
one selected working directory and rejects path traversal.
"""
from __future__ import annotations
import os, socket, struct, threading, time
from pathlib import Path

RRQ, WRQ, DATA, ACK, ERROR = 1, 2, 3, 4, 5
BLOCK = 512

class TFTPServer:
    def __init__(self, directory, host="0.0.0.0", port=69, timeout=5, retries=5):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.host, self.port = host, int(port)
        self.timeout, self.retries = timeout, retries
        self.sock = None
        self.thread = None
        self.stop_event = threading.Event()
        self.error = None
        self.transferred = None

    def start(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((self.host, self.port))
        self.sock.settimeout(0.5)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()
        return self

    def stop(self):
        self.stop_event.set()
        if self.sock:
            self.sock.close()
            self.sock = None
        if self.thread:
            self.thread.join(timeout=1.5)

    def _safe_path(self, name):
        name = name.replace("\\", "/").split("/")[-1]
        if not name or name in (".", "..") or "\x00" in name:
            raise ValueError("Invalid TFTP filename")
        path = (self.directory / name).resolve()
        if path.parent != self.directory:
            raise ValueError("TFTP path traversal rejected")
        return path

    def _serve(self):
        try:
            while not self.stop_event.is_set():
                try:
                    packet, peer = self.sock.recvfrom(2048)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if len(packet) < 4:
                    continue
                opcode = struct.unpack("!H", packet[:2])[0]
                if opcode not in (RRQ, WRQ):
                    continue
                threading.Thread(target=self._transfer, args=(packet, peer, opcode), daemon=True).start()
        except Exception as exc:
            self.error = str(exc)

    def _transfer(self, request, peer, opcode):
        ts = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        ts.settimeout(self.timeout)
        try:
            parts = request[2:].split(b"\0")
            filename = parts[0].decode("utf-8")
            mode = parts[1].decode("ascii", "ignore").lower() if len(parts)>1 else "octet"
            if mode != "octet":
                self._error(ts, peer, 4, "Only octet mode supported"); return
            path = self._safe_path(filename)
            if opcode == RRQ:
                if not path.is_file():
                    self._error(ts, peer, 1, "File not found"); return
                with path.open("rb") as f:
                    block = 1
                    while True:
                        data = f.read(BLOCK)
                        packet = struct.pack("!HH", DATA, block) + data
                        if not self._send_wait_ack(ts, peer, packet, block):
                            return
                        if len(data) < BLOCK:
                            break
                        block = (block + 1) & 0xffff
            else:
                tmp = path.with_suffix(path.suffix + ".part")
                with tmp.open("wb") as f:
                    self._send(ts, peer, struct.pack("!HH", ACK, 0))
                    expected = 1
                    while True:
                        pkt, addr = ts.recvfrom(4 + BLOCK + 4)
                        if addr[0] != peer[0] or len(pkt) < 4:
                            continue
                        op, block = struct.unpack("!HH", pkt[:4])
                        if op == DATA and block == expected:
                            payload = pkt[4:]
                            f.write(payload)
                            self._send(ts, peer, struct.pack("!HH", ACK, block))
                            if len(payload) < BLOCK:
                                break
                            expected = (expected + 1) & 0xffff
                        elif op == DATA and block == ((expected - 1) & 0xffff):
                            self._send(ts, peer, struct.pack("!HH", ACK, block))
                os.replace(tmp, path)
            self.transferred = str(path)
        except Exception as exc:
            self.error = str(exc)
            try: self._error(ts, peer, 0, str(exc))
            except Exception: pass
        finally:
            ts.close()

    def _send(self, sock, peer, packet):
        sock.sendto(packet, peer)

    def _send_wait_ack(self, sock, peer, packet, block):
        for _ in range(self.retries):
            sock.sendto(packet, peer)
            try:
                response, addr = sock.recvfrom(2048)
                if addr[0] != peer[0] or len(response) < 4:
                    continue
                op, ack_block = struct.unpack("!HH", response[:4])
                if op == ACK and ack_block == block:
                    return True
                if op == ERROR:
                    return False
            except socket.timeout:
                continue
        raise TimeoutError(f"TFTP ACK timeout at block {block}")

    def _error(self, sock, peer, code, message):
        sock.sendto(struct.pack("!HH", ERROR, code) + message.encode("utf-8", "replace") + b"\0", peer)
