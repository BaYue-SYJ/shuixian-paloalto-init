"""忘记密码路径：开机进维护模式 → Factory Reset → 重启 → 自动退 ZTP → 登录改密 →（可选）下发参数。

真机（PA-440 / PAN-OS 10.2.14-h1）实测的维护工具界面：

  欢迎页   "Welcome to the Maintenance Recovery Tool"，只有一个 `< Continue >`
           底栏：Q=Quit, Up/Down=Navigate, ENTER=Select, ESC=Back
  主菜单   13 个横向项，高亮用反显 `ESC[0;1;7m` 标记，第 3 项是 `< Factory Reset >`
  确认屏   "WARNING: Performing a factory reset..." + `[ ] Scrub` + `< Factory Reset>< Advanced>`
           默认焦点在镜像单选框，**Down x3** 才高亮 `< Factory Reset >` 按钮，再 Enter 才执行
  执行     "Factory Reset Status / Percent Complete"，完成后出现 Reboot 或自动重启

所有导航都靠"反显标记"确认当前高亮项，绝不盲按 Enter。
"""
import re
import time

from core import factory_reset as fr
from core.init_flow import KnownPasswordFlow
from core.panos_config import DEFAULT_NEW_PASSWORD

REVERSE = re.compile(r"\x1b\[0;1;7m")
# GRUB 引导菜单：高亮项用黑字白底（30m + 47m）画出
BOOT_INVERSE = re.compile(r"\x1b\[0m\x1b\[30m\x1b\[47m\s*(PANOS\s*\([^)]*\))", re.I)
BOOT_ITEM = re.compile(r"PANOS\s*\(([^)]*)\)", re.I)
# 只认"确实回到 PAN-OS 正常 CLI"的证据。
# 注意：维护模式启动过程里同样会出现 "Entering non-interactive startup"、
# "Welcome to PanOS / CentOS"、"Starting PAN Software"，用它们判正常启动会误报。
NORMAL_BOOT_MARKERS = re.compile(
    r"PA-[A-Za-z0-9_-]+\s+login\s*:|Zero touch provisioning|Do you want to exit ZTP mode",
    re.I)
MAINT_WELCOME = re.compile(r"welcome to the maintenance recovery tool", re.I)
FACTORY_ITEM = re.compile(r"<\s*Factory Reset", re.I)
FACTORY_CONFIRM = re.compile(r"WARNING: Performing a factory reset will remove all logs", re.I)
RESET_STATUS = re.compile(r"Factory Reset Status|Percent Complete", re.I)


class MaintenanceResetFlow:
    def __init__(self, driver, emit, progress, params=None, do_push=False,
                 new_password=DEFAULT_NEW_PASSWORD, timeout=900):
        self.driver = driver
        self.emit = emit
        self.progress = progress
        self.do_push = do_push
        self.timeout = timeout
        self.params = params or {}
        # 复用已有的 ZTP 处理 / 登录 / 下发 / 核对，避免两套逻辑分叉
        self.helper = KnownPasswordFlow(driver, emit, progress, self.params,
                                        new_password=new_password, do_push=do_push)

    # ---------- 基础 ----------
    def _send(self, data, pause=0.6):
        self.driver.send_raw(data)
        time.sleep(pause)

    def _read(self, seconds):
        buf = ""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            c = self.driver.read_available()
            if c:
                buf += c
                self.emit("DEVICE", c)
            time.sleep(0.08)
        return buf

    def _wait_for(self, pattern, timeout, label):
        """等到某段界面文字出现；超时抛错并把最后看到的文字带出来。"""
        self.emit("INFO", "等待：" + label)
        buf = ""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            c = self.driver.read_available()
            if c:
                buf += c
                self.emit("DEVICE", c)
                if pattern.search(buf):
                    return buf
            time.sleep(0.15)
        raise TimeoutError("等待超时（%s）。最后回显：%s" % (label, repr(buf[-300:])))

    def _highlighted(self, text):
        """从重绘片段里取出反显（高亮）项的文字。"""
        m = REVERSE.search(text)
        if not m:
            return ""
        seg = text[m.end():m.end() + 90]
        seg = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]|\x0f", "", seg)
        # 只取 < ... > 里的名字，丢掉尾部残留的转义/光标字符
        item = re.search(r"<\s*([^>]*)", seg)
        name = " ".join(item.group(1).split()) if item else " ".join(seg.split())
        return "< %s >" % name[:60]

    def _boot_highlight(self, text):
        """从引导菜单重绘片段里读出当前高亮的 PANOS 项名。"""
        found = BOOT_INVERSE.findall(text)
        # 一次重绘里可能有多个反显片段（旧项取消 + 新项高亮），以最后一个为准
        return found[-1].strip() if found else ""

    def _wait_maintenance(self, timeout=600):
        """等维护工具欢迎页；一旦看到正常启动迹象立刻失败，不白等 10 分钟。"""
        buf = ""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            c = self.driver.read_available()
            if c:
                buf += c
                self.emit("DEVICE", c)
                if MAINT_WELCOME.search(buf):
                    return buf
                if NORMAL_BOOT_MARKERS.search(buf):
                    raise RuntimeError(
                        "维护模式未进入：设备走了正常启动（看到 PAN-OS 启动日志）。"
                        "引导菜单里应选 PANOS (maint-sysroot0/1)。请给设备断电重来后点开始；"
                        "或在引导菜单出现时用界面「↑ 上移 / Enter 确认」手动选中 maint 项。")
            time.sleep(0.15)
        raise TimeoutError("等待超时（维护工具欢迎页）。最后回显：" + repr(buf[-300:]))

    def _down_until(self, target, max_steps, label):
        """按 Down 直到反显项命中 target；绝不盲按 Enter。"""
        for i in range(max_steps):
            self._send(fr.KEY_DOWN, 0.6)
            out = self._read(0.7)
            cur = self._highlighted(out)
            if cur:
                self.emit("INFO", f"维护菜单导航 {i+1}/{max_steps}：当前高亮 {cur}")
            norm = cur.strip().strip("<> ").lower()
            if target.lower() == "reboot":
                # 菜单里有 < Debug Reboot >，子串匹配会先命中它
                if norm == "reboot":
                    return True
            elif target.lower() in norm:
                return True
        return False

    # ---------- 阶段 ----------
    def stage_boot_to_maint(self):
        self.progress("1/7 等设备上电 → 引导菜单 → 进维护模式")
        # 用户可能在设备已经进维护模式之后才点开始。屏幕静止时不会主动输出文字，
        # 所以必须主动让它重画：Ctrl+L(ncurses) → 空回车(提示重画，不会选中菜单项)。
        probe = self._read(1.0)
        for key in ("\x0c", "\r"):
            if MAINT_WELCOME.search(probe) or FACTORY_ITEM.search(probe):
                break
            self._send(key, 0.4)
            probe += self._read(1.2)
        if MAINT_WELCOME.search(probe) or FACTORY_ITEM.search(probe):
            self.emit("INFO", "设备已在维护工具界面，跳过引导菜单等待。")
            return
        if NORMAL_BOOT_MARKERS.search(probe):
            raise RuntimeError(
                "设备已经正常启动到 PAN-OS（看到登录/ZTP 提示），没进维护模式。"
                "请断电重来后点开始，或在引导菜单手动选 PANOS (maint-sysroot0/1)。")
        menu = self._wait_for(fr.RE_BOOT_MENU, self.timeout, "引导菜单（PANOS maint-sysroot）")
        cur = self._boot_highlight(menu)
        self.emit("INFO", "引导菜单当前高亮：%s" % (cur or "（未能从反显读出）"))

        # 确定性兜底：菜单共 4 项（maint-sysroot0/1、sysroot0/1），连按 ↑ 到顶部。
        # 无论 GRUB 是"到顶停住"还是"循环"，从默认的 sysroot0/1 出发都会落在 maint 项上。
        for _ in range(6):
            self._send(fr.KEY_UP, 0.3)
        recent = self._read(0.8)
        cur = self._boot_highlight(menu + recent)
        self.emit("INFO", "连按 ↑ 之后高亮：%s" % (cur or "（未能从反显读出）"))

        # 再用反显逐次校正，最多 4 次
        for i in range(4):
            if "maint-sysroot" in cur.lower():
                break
            self._send(fr.KEY_UP, 0.5)
            recent = self._read(0.6)
            cur = self._boot_highlight(recent) or cur
            if cur:
                self.emit("INFO", "引导菜单校正 %d/4：高亮 %s" % (i + 1, cur))

        if "maint-sysroot" in cur.lower():
            self.emit("SUCCESS", "已定位维护模式项：%s" % cur)
        else:
            self.emit("WARNING", "未能从反显确认高亮项；已连按 ↑ 到菜单顶部后尝试 Enter。")
        self._send("\r", 1.0)
        self._wait_maintenance(600)

    def stage_select_factory_item(self):
        self.progress("2/7 进入主菜单，定位 Factory Reset 项")
        screen = self._read(1.5)
        if not FACTORY_ITEM.search(screen):
            # 还在欢迎页（只有 < Continue >），按 Enter 进主菜单
            self._send("\r", 1.5)
        self._wait_for(FACTORY_ITEM, 60, "维护工具主菜单")
        # 主菜单默认高亮第 1 项，Factory Reset 是第 3 项；用反显校验
        if not self._down_until("Factory Reset", 8, "主菜单 Factory Reset"):
            raise RuntimeError("没能在主菜单中定位到高亮的 Factory Reset 项，已停止（未执行任何重置）。")
        self._send("\r", 1.5)
        self._wait_for(FACTORY_CONFIRM, 60, "Factory Reset 确认屏")

    def stage_confirm_factory(self):
        self.progress("3/7 确认屏：定位并选中 Factory Reset 按钮")
        # 确认屏默认焦点在镜像单选框，Down x3 才到 < Factory Reset > 按钮
        if not self._down_until("Factory Reset", 6, "确认屏按钮"):
            raise RuntimeError("没能在确认屏定位到高亮的 Factory Reset 按钮，已停止。")
        scr = self._read(0.6)
        if "[X] Scrub" in scr:
            raise RuntimeError("检测到 Scrub 被勾选（会耗时数小时/数天），已停止，请人工确认。")
        self._send("\r", 1.5)
        self._wait_for(RESET_STATUS, 120, "Factory Reset 进度页")
        self.emit("SUCCESS", "已触发维护模式 Factory Reset。")

    def stage_wait_reset(self):
        self.progress("4/7 等待 Factory Reset 完成")
        buf = ""
        end = time.monotonic() + 1800
        while time.monotonic() < end:
            c = self.driver.read_available()
            if c:
                buf += c
                self.emit("DEVICE", c)
                if re.search(r"100\s*%|Factory Reset (Complete|Successful)|Reboot", buf, re.I):
                    return buf
            time.sleep(0.3)
        raise TimeoutError("Factory Reset 30 分钟内未出现完成标志，请用终端确认设备状态。")

    def stage_reboot(self, screen=""):
        self.progress("5/7 选择 Reboot")
        if re.search(r"restarting system|Booting from SPI0|stopping pan software", screen, re.I):
            self.emit("INFO", "设备已自动重启，跳过 Reboot 菜单。")
            return
        if re.search(r"Factory Reset Status://s*Success|Reboot", screen, re.I):
            # 成功屏上是 < Back >< Reboot >，默认高亮 Back，要下移到 Reboot 再 Enter
            if self._down_until("Reboot", 8, "Reboot 项"):
                self._send("\r", 1.0)
                self.emit("SUCCESS", "已选择 Reboot，设备开始重启。")
                return
            raise RuntimeError("Factory Reset 已成功，但没能定位到高亮的 Reboot 项；请用界面按键手动重启。")
        self.emit("WARNING", "未看到 Reboot 菜单，继续等待设备自行重启。")

    # ---------- 总入口 ----------
    def run(self):
        result = {"ok": False, "message": "", "info": {}}
        try:
            self.stage_boot_to_maint()
            self.stage_select_factory_item()
            self.stage_confirm_factory()
            screen = self.stage_wait_reset()
            self.stage_reboot(screen)

            # 之后与"已知密码"路径共用：开机 ZTP 自动 yes/y → 登录改密 → 可选下发 → 核对
            self.progress("6/7 等待重启，自动退出 ZTP 并登录")
            self.helper._pending_boot = ""
            if not self.helper._wait_login_prompt(self.helper.BOOT_TIMEOUT):
                raise TimeoutError("维护模式重启后未等到 login 提示。")
            self.helper.stage_login()
            if self.do_push:
                self.progress("7/7 下发初始化参数并 commit")
                msg, committed = self.helper.stage_push()
                result["message"] = msg
            else:
                self.progress("7/7 核对设备状态")
                result["message"] = "维护模式恢复出厂完成（未下发配置）。"
            info = self.helper.stage_verify()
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
                self.helper.runner.exit_config()
            except Exception:
                pass
        return result
