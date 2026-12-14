"""恢出厂设置的两条路径：提示识别与按键序列。

依据：
  - 已知密码：CLI `request system private-data-reset` → 回显确认 `(y/n)` → 发 y
    （官方 KB：清除全部日志与配置、恢复出厂默认，管理口回到 192.168.1.1/24，
      PAN-OS 版本与内容包保留；不做数据零化，不等同维护模式出厂的彻底擦除）
  - 忘记密码：开机进维护模式
      PAN-OS 10.0+ 引导菜单 5 秒内选 PANOS (maint-sysroot0/1)  → 箭头键 + Enter
      PAN-OS 9.1-   在引导提示处输入 maint
    维护工具：Welcome 页回车 → 菜单选 Factory Reset → 再次确认 → 完成后 Reboot

本模块只做识别与"下一步该按什么"，不碰串口。
"""
import re

# ---- 已知密码路径 ----
PRIVATE_DATA_RESET_CMD = "request system private-data-reset"
CONFIRM_YES = "y"

# ---- 维护模式按键 ----
KEY_UP = "\x1b[A"
KEY_DOWN = "\x1b[B"
KEY_ENTER = "\r"
KEY_ANY = " "          # 引导器"Press any key"用

# ---- 提示识别 ----
RE_RESET_CONFIRM = re.compile(r"are you sure you want to continue|\(y/n\)", re.I)
RE_RESET_STARTED = re.compile(r"reboot|restart|resetting|private.?data.?reset", re.I)
RE_BOOT_MENU = re.compile(
    r"maint-sysroot|PANOS\s*\(\s*maint|type\s+['\"]?maint|"
    r"automatic boot in|press any key to boot|GNU GRUB",
    re.I,
)
RE_MAINT_WELCOME = re.compile(
    r"maintenance\s+recovery|welcome to the maintenance|"
    r"select running config|factory reset",
    re.I,
)
RE_FACTORY_RESET_ITEM = re.compile(r"factory\s+reset", re.I)
RE_REBOOT_ITEM = re.compile(r"\breboot\b", re.I)
RE_LOGIN = re.compile(r"login\s*:\s*$", re.I | re.M)
# 开机时 ZTP（零接触配置）提问：回 yes 即退出 ZTP、清空配置并重启到标准模式
RE_ZTP_PROMPT = re.compile(
    r"exit\s+ztp\s+mode|zero\s+touch\s+provisioning.*in\s+progress|"
    r"configure\s+your\s+firewall\s+in\s+standard\s+mode",
    re.I,
)
ZTP_ANSWER = "yes"
# 回答 yes 之后设备会再问一次：Warning: You have selected to provision ... Do you want to continue (y/n)?
RE_ZTP_CONFIRM = re.compile(r"want\s+to\s+continue\s*\(y/n\)", re.I)
ZTP_CONFIRM_ANSWER = "y"
RE_PASSWORD_PROMPT = re.compile(r"password\s*:\s*$", re.I | re.M)


def send_boot_answer(driver, answer):
    """回答开机提问（ZTP yes/no、(y/n)）。

    只发 "答案 + \\r"：用 send_line 的 \\r\\n 会在控制台多送一个空回车，
    设备会把空输入当成无效答案并重新提问，导致后面的回答错位。
    """
    try:
        if hasattr(driver, "send_raw"):
            driver.send_raw(answer + "\r")
            return
    except Exception:
        pass
    driver.send_line(answer)


def ztp_prompt_present(text):
    """ZTP 提问是否出现（只认问句，不认前面的提示行）。"""
    return bool(re.search(r"exit\s+ztp\s+mode.*standard\s+mode|standard\s+mode\s*\(yes/no\)",
                          text, re.I))


def classify_console(text):
    """从一段 console 文本判断设备当前停在哪，返回状态名或 None。

    顺序：先具体（确认框/维护菜单），再通用（登录提示）。
    """
    low = text.lower()
    if RE_RESET_CONFIRM.search(text):
        return "reset_confirm"
    if RE_BOOT_MENU.search(text):
        return "boot_menu"
    if RE_FACTORY_RESET_ITEM.search(text) and RE_MAINT_WELCOME.search(text):
        return "maint_menu"
    if RE_MAINT_WELCOME.search(text):
        return "maint_welcome"
    if RE_LOGIN.search(text):
        return "login_prompt"
    if RE_PASSWORD_PROMPT.search(text):
        return "password_prompt"
    if low.strip():
        return None
    return None


def boot_menu_hint(text):
    """判断是 10.x 的 grub 列表（要选 maint-sysroot）还是 9.x 的 maint 输入提示。"""
    if re.search(r"maint-sysroot|PANOS\s*\(\s*maint", text, re.I):
        return "grub_list"
    if re.search(r"type\s+['\"]?maint", text, re.I):
        return "type_maint"
    return "unknown"


def steps_done_hint(text):
    """把维护模式文本映射成"已经走到第几步"，用于界面提示。"""
    if RE_FACTORY_RESET_ITEM.search(text) and RE_MAINT_WELCOME.search(text):
        return "在维护工具菜单：请选择 Factory Reset"
    if RE_MAINT_WELCOME.search(text):
        return "已进入维护工具欢迎页：按 Enter 继续"
    if RE_BOOT_MENU.search(text):
        return "引导菜单出现：选择 PANOS (maint-sysroot0/1) 进入维护模式"
    return ""


def factory_reset_plan(version_hint="grub_list"):
    """进维护模式后自动执行的按键序列（供"一键进维护模式"用）。

    10.x: 引导菜单默认高亮通常是第一项 maint-sysroot0 —— 直接 Enter；
          若未进入，再按一次 Down 后 Enter 试 maint-sysroot1。
    9.x : 输入 maint + Enter。
    """
    if version_hint == "type_maint":
        return ["maint", KEY_ENTER]
    return [KEY_ENTER, KEY_DOWN, KEY_ENTER]
