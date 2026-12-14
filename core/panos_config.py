"""PAN-OS 初始化参数 → CLI 命令生成与校验。

纯逻辑层，不依赖 GUI 与串口，便于单测。
所有校验错误在生成命令前就应该拦住：宁可不让点，也不要往真机上灌错命令。
"""
import ipaddress
import re

# 界面上的"占位默认值"：输入框留空时按这套下发，填了就以填的为准
DEFAULT_INIT_PARAMS = {
    "hostname": "PA-T_KAS",
    "mgmt_ip": "192.168.1.111",
    "netmask": "255.255.255.0",
    "gateway": "192.168.1.1",
    "dns1": "223.5.5.5",
    "dns2": "114.114.114.114",
    "ntp1": "ntp.aliyun.com",
    "ntp2": "time.windows.com",
}

# 设备强制要求改密时（新设备首次登录 / 恢复出厂后）使用的默认新密码
DEFAULT_NEW_PASSWORD = "Password123"

# 这几个词表示"这一项不要设置"（用于可选字段：网关 / 备用 DNS / 备用 NTP）
SKIP_WORDS = {"-", "none", "null", "无", "不设置"}

HOSTNAME_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9_\-]{0,61}[A-Za-z0-9])?$")
FQDN_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9\-.]{0,253}[A-Za-z0-9])?$")


def effective_params(params):
    """把"留空"解析成默认值；写了跳过词则视为不设置这一项。"""
    out = {}
    for key, default in DEFAULT_INIT_PARAMS.items():
        raw = (params or {}).get(key) or ""
        raw = str(raw).strip()
        if raw.lower() in SKIP_WORDS:
            out[key] = ""
        else:
            out[key] = raw or default
    return out


def _parse_ip(value):
    return ipaddress.IPv4Address(value.strip())


def _netmask_prefix(mask):
    """把点分掩码校验成前缀长度；非连续掩码会抛 ValueError。"""
    net = ipaddress.IPv4Network("0.0.0.0/" + mask.strip(), strict=False)
    return net.prefixlen


def validate(params):
    """返回错误信息列表；空列表表示可以下发。"""
    errors = []
    hostname = (params.get("hostname") or "").strip()
    ip = (params.get("mgmt_ip") or "").strip()
    mask = (params.get("netmask") or "").strip()
    gw = (params.get("gateway") or "").strip()
    dns1 = (params.get("dns1") or "").strip()
    dns2 = (params.get("dns2") or "").strip()
    ntp1 = (params.get("ntp1") or "").strip()
    ntp2 = (params.get("ntp2") or "").strip()

    if not hostname and not (ip or mask or gw or dns1 or ntp1):
        errors.append("没有任何要下发的参数。")
        return errors

    if hostname and not HOSTNAME_RE.match(hostname):
        errors.append("Hostname 只能包含字母、数字、下划线和连字符，且不能以符号开头或结尾（≤63 字符）。")

    mgmt_net = None
    if ip:
        try:
            addr = _parse_ip(ip)
            if addr.is_loopback or addr.is_multicast or str(addr) == "0.0.0.0":
                errors.append(f"管理口 IP {ip} 不是可用的主机地址。")
        except ValueError:
            errors.append(f"管理口 IP 格式不正确：{ip}")
    if mask:
        try:
            prefix = _netmask_prefix(mask)
            if prefix > 30:
                errors.append(f"掩码 {mask} 前缀长度为 /{prefix}，管理口至少需要 /30 或更大网段。")
        except ValueError:
            errors.append(f"掩码 {mask} 不是合法的连续掩码（例如 255.255.255.0）。")
    if ip and mask and not errors:
        try:
            mgmt_net = ipaddress.IPv4Network(f"{ip}/{mask}", strict=False)
        except ValueError:
            pass

    if gw:
        try:
            gw_addr = _parse_ip(gw)
            if mgmt_net is not None and gw_addr not in mgmt_net:
                errors.append(f"网关 {gw} 不在管理口网段 {mgmt_net} 内，设备将无法路由，请确认。")
        except ValueError:
            errors.append(f"网关格式不正确：{gw}")

    for label, value in (("首选 DNS", dns1), ("备用 DNS", dns2)):
        if value:
            try:
                _parse_ip(value)
            except ValueError:
                errors.append(f"{label} 必须是 IPv4 地址（PAN-OS 不接受域名）：{value}")

    for label, value in (("首选 NTP", ntp1), ("备用 NTP", ntp2)):
        if value:
            try:
                _parse_ip(value)
            except ValueError:
                if not FQDN_RE.match(value):
                    errors.append(f"{label} 既不是 IP 也不是合法域名：{value}")

    if dns1 and dns2 and dns1 == dns2:
        errors.append("首选 DNS 与备用 DNS 相同，请只填一个或改成不同地址。")

    return errors


def build_commands(params):
    """生成 set 命令列表（不含 configure / commit / exit）。空值自动跳过。"""
    cmds = []
    hostname = (params.get("hostname") or "").strip()
    ip = (params.get("mgmt_ip") or "").strip()
    mask = (params.get("netmask") or "").strip()
    gw = (params.get("gateway") or "").strip()
    dns1 = (params.get("dns1") or "").strip()
    dns2 = (params.get("dns2") or "").strip()
    ntp1 = (params.get("ntp1") or "").strip()
    ntp2 = (params.get("ntp2") or "").strip()

    if hostname:
        cmds.append(f"set deviceconfig system hostname {hostname}")
    if ip:
        # 出厂/重置后管理口默认是 DHCP（ip-assignment: dhcp），不先切 static 就设 IP 会被 DHCP 覆盖
        cmds.append("set deviceconfig system type static")
        cmds.append(f"set deviceconfig system ip-address {ip}")
    if mask:
        cmds.append(f"set deviceconfig system netmask {mask}")
    if gw:
        cmds.append(f"set deviceconfig system default-gateway {gw}")
    if dns1:
        cmds.append(f"set deviceconfig system dns-setting servers primary {dns1}")
    if dns2:
        cmds.append(f"set deviceconfig system dns-setting servers secondary {dns2}")
    if ntp1:
        cmds.append(f"set deviceconfig system ntp-servers primary-ntp-server ntp-server-address {ntp1}")
    if ntp2:
        cmds.append(f"set deviceconfig system ntp-servers secondary-ntp-server ntp-server-address {ntp2}")
    return cmds


def build_script(params):
    """完整可复制的 CLI 脚本（含 configure / commit / exit）。"""
    body = build_commands(params)
    if not body:
        return ""
    return "\n".join(["configure"] + body + ["commit", "exit"])


def changes_mgmt_address(params):
    """是否包含会改变管理口连通性的字段（IP / 掩码 / 网关）。"""
    return any((params.get(k) or "").strip() for k in ("mgmt_ip", "netmask", "gateway"))
