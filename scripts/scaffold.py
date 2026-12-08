#!/usr/bin/env python3
"""Interactive scaffolder for the mailconf Cloudflare Worker.

Asks for mail domain, server settings, MX and MTA-STS options, then writes
``wrangler.jsonc`` and (unless disabled) ``.dev.vars``.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import select
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Sequence

try:
    import termios
    import tty
except ImportError:  # pragma: no cover - 非 POSIX 环境回退到数字菜单
    termios = None
    tty = None

TERM_ERRORS: tuple[type[BaseException], ...] = (OSError,)
if termios is not None:
    TERM_ERRORS = (OSError, termios.error)

VERSION = "1.0.0"

SOCKETS = ("SSL", "STARTTLS", "plain")
AUTHS = (
    "password-cleartext",
    "password-encrypted",
    "OAuth2",
    "NTLM",
    "GSSAPI",
    "none",
)
INCOMING = ("imap", "pop3", "both")
MODES = ("testing", "enforce", "none")

DEFAULT_PORTS = {
    ("imap", "SSL"): 993,
    ("imap", "STARTTLS"): 143,
    ("imap", "plain"): 143,
    ("pop3", "SSL"): 995,
    ("pop3", "STARTTLS"): 110,
    ("pop3", "plain"): 110,
    ("smtp", "SSL"): 465,
    ("smtp", "STARTTLS"): 587,
    ("smtp", "plain"): 25,
}

HOST_FORBIDDEN = re.compile(r"[\s/:@?#\[\]\\]")
LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
LOCAL_PART_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+$")
POLICY_ID_RE = re.compile(r"^[A-Za-z0-9]{1,32}$")
WORKER_NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ScaffoldError(Exception):
    pass


def normalize_host(value: str, label: str = "主机") -> str:
    raw = str(value).strip().rstrip(".")
    if not raw:
        raise ScaffoldError(f"{label}不能为空")
    if HOST_FORBIDDEN.search(raw):
        raise ScaffoldError(f"{label}不是有效主机名: {raw}")
    try:
        host = raw.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise ScaffoldError(f"{label}不是有效主机名: {raw}") from exc
    labels = host.split(".")
    if len(labels) < 2 or len(host) > 253:
        raise ScaffoldError(f"{label}必须是完整域名")
    for part in labels:
        if not LABEL_RE.match(part):
            raise ScaffoldError(f"{label}包含无效标签: {part}")
    return host


def normalize_email(
    value: str, label: str = "邮箱", domain: str | None = None
) -> str:
    raw = str(value).strip()
    if raw.count("@") != 1:
        raise ScaffoldError(f"{label}不是有效邮箱地址: {raw}")
    local, host = raw.rsplit("@", 1)
    if not local or not LOCAL_PART_RE.match(local):
        raise ScaffoldError(f"{label}不是有效邮箱地址: {raw}")
    host = normalize_host(host, f"{label}域名")
    if domain is not None and host != domain:
        raise ScaffoldError(f"{label}必须属于域名 {domain}")
    return f"{local}@{host}"


def normalize_socket(value: str) -> str:
    key = str(value).strip().lower()
    aliases = {"ssl": "SSL", "tls": "SSL", "starttls": "STARTTLS", "plain": "plain"}
    if key not in aliases:
        raise ScaffoldError(f"加密方式必须是: {', '.join(SOCKETS)}")
    return aliases[key]


def normalize_auth(value: str) -> str:
    key = str(value).strip().lower()
    for item in AUTHS:
        if item.lower() == key:
            return item
    raise ScaffoldError(f"认证方式必须是: {', '.join(AUTHS)}")


def normalize_incoming(value: str) -> str:
    key = str(value).strip().lower()
    if key not in INCOMING:
        raise ScaffoldError(f"接收协议必须是: {', '.join(INCOMING)}")
    return key


def normalize_mode(value: str) -> str:
    key = str(value).strip().lower()
    if key not in MODES:
        raise ScaffoldError(f"MTA-STS 模式必须是: {', '.join(MODES)}")
    return key


def parse_port(value: str, label: str = "端口") -> int:
    text = str(value).strip()
    if not text.isdigit():
        raise ScaffoldError(f"{label}必须是整数")
    number = int(text)
    if not 1 <= number <= 65535:
        raise ScaffoldError(f"{label}必须在 1..65535 之间")
    return number


def parse_max_age(value: str) -> int:
    text = str(value).strip()
    if not text.isdigit():
        raise ScaffoldError("max_age 必须是整数")
    number = int(text)
    if not 1 <= number <= 31557600:
        raise ScaffoldError("max_age 必须在 1..31557600 秒之间")
    return number


def parse_policy_id(value: str) -> str:
    text = str(value).strip()
    if not text:
        return ""
    if not POLICY_ID_RE.match(text):
        raise ScaffoldError("MTA-STS id 必须是 1..32 位字母或数字")
    return text


def parse_mx(value: str) -> list[str]:
    items = [part.strip() for part in re.split(r"[,，]", str(value)) if part.strip()]
    if not items:
        raise ScaffoldError("MX 主机不能为空")
    result: list[str] = []
    for item in items:
        host = normalize_host(item, "MX 主机")
        if host not in result:
            result.append(host)
    return result


def normalize_worker_name(value: str) -> str:
    name = str(value).strip().lower()
    if not WORKER_NAME_RE.match(name):
        raise ScaffoldError(
            "Worker 名称只能包含小写字母、数字和短横线，且不能以短横线开头"
        )
    return name


def parse_bool(value: str, label: str, default: bool) -> bool:
    text = str(value).strip().lower()
    if not text:
        return default
    if text in ("1", "true", "yes", "y", "on", "是"):
        return True
    if text in ("0", "false", "no", "n", "off", "否"):
        return False
    raise ScaffoldError(f"{label} 必须是 true 或 false")


def default_worker_name(domain: str) -> str:
    name = "mailconf-" + domain.replace(".", "-")
    name = re.sub(r"[^a-z0-9-]+", "-", name.lower())
    name = re.sub(r"-+", "-", name).strip("-")[:63].rstrip("-")
    return name or "mailconf"


def default_port(kind: str, socket: str) -> int:
    return DEFAULT_PORTS[(kind, socket)]


@dataclass
class ScaffoldConfig:
    domain: str
    display_name: str
    incoming: str
    imap_host: str
    imap_port: int
    imap_socket: str
    pop3_host: str
    pop3_port: int
    pop3_socket: str
    smtp_host: str
    smtp_port: int
    smtp_socket: str
    username: str
    auth: str
    autodiscover_email: str
    mx: list[str]
    mta_sts_enabled: bool
    mta_sts_mode: str
    mta_sts_max_age: int
    mta_sts_id: str
    tlsrpt: str
    worker_name: str
    compatibility_date: str


def load_env_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    env: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            quote = value[0]
            value = value[1:-1]
            if quote == '"':
                value = (
                    value.replace("\\n", "\n")
                    .replace("\\r", "\r")
                    .replace("\\t", "\t")
                    .replace('\\"', '"')
                    .replace("\\\\", "\\")
                )
        env[key] = value
    return env


def _strip_jsonc(text: str) -> str:
    result: list[str] = []
    index = 0
    length = len(text)
    in_string = False
    escaped = False
    while index < length:
        char = text[index]
        if in_string:
            result.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            result.append(char)
            index += 1
            continue
        if char == "/" and index + 1 < length and text[index + 1] == "/":
            while index < length and text[index] != "\n":
                index += 1
            continue
        if char == "/" and index + 1 < length and text[index + 1] == "*":
            index += 2
            while index + 1 < length and not (
                text[index] == "*" and text[index + 1] == "/"
            ):
                index += 1
            index += 2
            continue
        result.append(char)
        index += 1
    return "".join(result)


def load_wrangler(path: Path) -> dict:
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8")
    stripped = _strip_jsonc(text)
    candidates = (text, stripped, re.sub(r",(\s*[}\]])", r"\1", stripped))
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return {}


def _existing_host(env: dict[str, str], key: str) -> str:
    try:
        return normalize_host(env.get(key, ""))
    except ScaffoldError:
        return ""


def _existing_socket(env: dict[str, str], key: str, fallback: str) -> str:
    try:
        return normalize_socket(env.get(key, "")) if env.get(key) else fallback
    except ScaffoldError:
        return fallback


def _existing_auth(env: dict[str, str], key: str, fallback: str) -> str:
    try:
        return normalize_auth(env.get(key, "")) if env.get(key) else fallback
    except ScaffoldError:
        return fallback


def _existing_port(env: dict[str, str], key: str, fallback: int) -> int:
    try:
        return parse_port(env.get(key, "")) if env.get(key) else fallback
    except ScaffoldError:
        return fallback


def _existing_email(
    env: dict[str, str], key: str, domain: str | None = None
) -> str:
    raw = env.get(key, "").strip()
    if not raw:
        return ""
    try:
        return normalize_email(raw, key, domain)
    except ScaffoldError:
        return ""


def _existing_mode(env: dict[str, str]) -> str:
    try:
        return normalize_mode(env.get("MAIL_MTA_STS_MODE", ""))
    except ScaffoldError:
        return "testing"


def _existing_mx(env: dict[str, str]) -> list[str]:
    try:
        return parse_mx(env.get("MAIL_MX", ""))
    except ScaffoldError:
        return []


def _existing_policy_id(env: dict[str, str]) -> str:
    try:
        return parse_policy_id(env.get("MAIL_MTA_STS_ID", ""))
    except ScaffoldError:
        return ""


def _ask_text(
    input_fn: Callable[[str], str],
    print_fn: Callable[[str], None],
    label: str,
    default: str = "",
    required: bool = False,
    validator: Callable[[str], object] | None = None,
):
    hint = f" [{default}]" if default else ""
    while True:
        raw = input_fn(f"{label}{hint}: ").strip()
        value = raw if raw else default
        if required and not value:
            print_fn("该值不能为空。")
            continue
        if validator is not None:
            try:
                return validator(value)
            except ScaffoldError as exc:
                print_fn(str(exc))
                continue
        return value


def _can_interactive(input_fn: Callable[[str], str]) -> bool:
    return (
        input_fn is input
        and termios is not None
        and tty is not None
        and os.name == "posix"
        and sys.stdin.isatty()
        and sys.stdout.isatty()
        and os.environ.get("TERM", "") != "dumb"
    )


def _menu_lines(label: str, choices: Sequence[str], selected: int) -> list[str]:
    lines = [f"{label}:"]
    for index, choice in enumerate(choices):
        if index == selected:
            lines.append(f"\x1b[7m❯ {choice}\x1b[0m")
        else:
            lines.append(f"  {choice}")
    lines.append("\x1b[2m↑/↓ 选择，Enter 确认\x1b[0m")
    return lines


def _move_selection(selected: int, key: str, count: int) -> int:
    if key == "up":
        return (selected - 1) % count
    if key == "down":
        return (selected + 1) % count
    if key == "home":
        return 0
    if key == "end":
        return count - 1
    return selected


def _read_key(fd: int) -> str:
    data = os.read(fd, 1)
    if not data:
        return ""
    if data == b"\x03":
        raise KeyboardInterrupt
    if data == b"\x1b":
        sequence = data
        while True:
            ready, _, _ = select.select([fd], [], [], 0.02)
            if not ready:
                break
            sequence += os.read(fd, 1)
            if len(sequence) >= 3:
                break
        if sequence in (b"\x1b[A", b"\x1bOA"):
            return "up"
        if sequence in (b"\x1b[B", b"\x1bOB"):
            return "down"
        if sequence in (b"\x1b[H", b"\x1bOH"):
            return "home"
        if sequence in (b"\x1b[F", b"\x1bOF"):
            return "end"
        return "escape"
    if data in (b"\r", b"\n"):
        return "enter"
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return ""


def _draw_menu(lines: Sequence[str], first: bool) -> None:
    if not first:
        sys.stdout.write(f"\x1b[{len(lines)}A")
    for line in lines:
        sys.stdout.write("\x1b[2K" + line + "\n")
    sys.stdout.flush()


def _interactive_select(
    label: str, choices: Sequence[str], default_index: int
) -> int:
    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    selected = default_index - 1
    lines = _menu_lines(label, choices, selected)
    try:
        tty.setcbreak(fd)
        sys.stdout.write("\x1b[?25l")
        _draw_menu(lines, first=True)
        while True:
            key = _read_key(fd)
            if key in ("up", "down", "home", "end"):
                selected = _move_selection(selected, key, len(choices))
                lines = _menu_lines(label, choices, selected)
                _draw_menu(lines, first=False)
            elif key == "enter":
                return selected
            elif key.isdigit():
                index = int(key) - 1
                if 0 <= index < len(choices):
                    selected = index
                    lines = _menu_lines(label, choices, selected)
                    _draw_menu(lines, first=False)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
        sys.stdout.write("\x1b[?25h")
        sys.stdout.flush()


def _choose(
    input_fn: Callable[[str], str],
    print_fn: Callable[[str], None],
    label: str,
    choices: Sequence[str],
    default: str,
    normalizer: Callable[[str], str],
) -> int:
    if default not in choices:
        default = choices[0]
    default_index = choices.index(default) + 1

    if _can_interactive(input_fn):
        try:
            return _interactive_select(label, choices, default_index)
        except TERM_ERRORS:
            pass

    menu = [f"{label}:"]
    for index, choice in enumerate(choices, 1):
        suffix = " (默认)" if choice == default else ""
        menu.append(f"  {index}) {choice}{suffix}")
    prompt = "\n".join(menu) + (
        f"\n请选择 [1-{len(choices)}] [{default_index}]: "
    )
    while True:
        raw = input_fn(prompt).strip()
        if not raw:
            return default_index - 1
        if raw.isdigit():
            index = int(raw)
            if 1 <= index <= len(choices):
                return index - 1
            print_fn(f"请输入 1..{len(choices)} 之间的序号。")
            continue
        try:
            result = normalizer(raw)
        except ScaffoldError as exc:
            print_fn(str(exc))
            continue
        if result in choices:
            return choices.index(result)
        print_fn(f"请输入序号或选项值: {', '.join(choices)}")


def _ask_choice(
    input_fn: Callable[[str], str],
    print_fn: Callable[[str], None],
    label: str,
    choices: Sequence[str],
    default: str,
    normalizer: Callable[[str], str],
) -> str:
    return choices[_choose(input_fn, print_fn, label, choices, default, normalizer)]


def _ask_int(
    input_fn: Callable[[str], str],
    print_fn: Callable[[str], None],
    label: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    while True:
        raw = input_fn(f"{label} [{default}]: ").strip()
        value = raw if raw else str(default)
        try:
            number = int(value)
        except ValueError:
            print_fn("请输入整数。")
            continue
        if not minimum <= number <= maximum:
            print_fn(f"请输入 {minimum}..{maximum} 之间的整数。")
            continue
        return number


def _bool_normalizer(value: str) -> str:
    key = value.strip().lower()
    if key in ("1", "y", "yes", "是", "true", "on"):
        return "是"
    if key in ("2", "n", "no", "否", "false", "off"):
        return "否"
    raise ScaffoldError("请选择 1 或 2")


def _ask_bool(
    input_fn: Callable[[str], str],
    print_fn: Callable[[str], None],
    label: str,
    default: bool,
) -> bool:
    index = _choose(
        input_fn,
        print_fn,
        label,
        ("是", "否"),
        "是" if default else "否",
        _bool_normalizer,
    )
    return index == 0


def collect_config(
    *,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], None] = print,
    existing: dict[str, str] | None = None,
    wrangler: dict | None = None,
    today: str | None = None,
) -> ScaffoldConfig:
    existing = existing or {}
    wrangler = wrangler or {}

    existing_domain = _existing_host(existing, "MAIL_DOMAIN")
    domain = _ask_text(
        input_fn,
        print_fn,
        "邮箱域名",
        existing_domain or "example.com",
        required=True,
        validator=normalize_host,
    )
    same_domain = bool(existing_domain) and existing_domain == domain

    def ex(key: str) -> str:
        return existing.get(key, "").strip() if same_domain else ""

    display_name = _ask_text(
        input_fn,
        print_fn,
        "显示名称",
        ex("MAIL_DISPLAY_NAME") or domain,
    )

    incoming_default = ex("MAIL_INCOMING").lower()
    if incoming_default not in INCOMING:
        incoming_default = "imap"
    incoming = _ask_choice(
        input_fn,
        print_fn,
        "接收协议",
        INCOMING,
        incoming_default,
        normalize_incoming,
    )

    def ask_server(prefix: str, kind: str, default_socket: str) -> tuple[str, int, str]:
        name = prefix.upper()
        host_key = f"MAIL_{name}_HOST"
        socket_key = f"MAIL_{name}_SOCKET"
        port_key = f"MAIL_{name}_PORT"
        host = _ask_text(
            input_fn,
            print_fn,
            f"{name} 主机",
            ex(host_key) or f"{prefix}.{domain}",
            required=True,
            validator=normalize_host,
        )

        env = existing if same_domain else {}
        existing_socket = _existing_socket(env, socket_key, default_socket)
        existing_port = _existing_port(
            env, port_key, default_port(kind, existing_socket)
        )

        custom_label = "自定义端口…"
        option_labels = [
            f"{socket}（端口 {default_port(kind, socket)}）" for socket in SOCKETS
        ]
        label_for_socket = dict(zip(SOCKETS, option_labels))
        choices = [*option_labels, custom_label]

        def normalize_connection(value: str) -> str:
            key = value.strip().lower()
            if key in ("自定义", "自定义端口", "custom", "custom port"):
                return custom_label
            if key in ("ssl", "tls"):
                return label_for_socket["SSL"]
            if key == "starttls":
                return label_for_socket["STARTTLS"]
            if key == "plain":
                return label_for_socket["plain"]
            stripped = value.strip()
            if stripped in choices:
                return stripped
            raise ScaffoldError(
                "请选择序号，或输入 SSL / STARTTLS / plain / 自定义端口"
            )

        default_label = custom_label
        for socket in SOCKETS:
            if (
                socket == existing_socket
                and default_port(kind, socket) == existing_port
            ):
                default_label = label_for_socket[socket]
                break

        choice = _ask_choice(
            input_fn,
            print_fn,
            f"{name} 加密方式",
            choices,
            default_label,
            normalize_connection,
        )
        if choice == custom_label:
            socket = _ask_choice(
                input_fn,
                print_fn,
                f"{name} 自定义加密方式",
                SOCKETS,
                existing_socket,
                normalize_socket,
            )
            port_default = (
                existing_port
                if existing_socket == socket and existing_port
                else default_port(kind, socket)
            )
            port = _ask_int(
                input_fn,
                print_fn,
                f"{name} 自定义端口",
                port_default,
                1,
                65535,
            )
        else:
            index = option_labels.index(choice)
            socket = SOCKETS[index]
            port = default_port(kind, socket)
        return host, port, socket

    if incoming in ("imap", "both"):
        imap_host, imap_port, imap_socket = ask_server("imap", "imap", "SSL")
    else:
        imap_host = normalize_host(f"imap.{domain}")
        imap_port = default_port("imap", "SSL")
        imap_socket = "SSL"

    if incoming in ("pop3", "both"):
        pop3_host, pop3_port, pop3_socket = ask_server("pop3", "pop3", "SSL")
    else:
        pop3_host = normalize_host(f"pop3.{domain}")
        pop3_port = default_port("pop3", "SSL")
        pop3_socket = "SSL"

    smtp_host, smtp_port, smtp_socket = ask_server("smtp", "smtp", "STARTTLS")

    username = _ask_text(
        input_fn,
        print_fn,
        "登录名模板",
        ex("MAIL_USERNAME") or "%EMAILADDRESS%",
    )
    auth = _ask_choice(
        input_fn,
        print_fn,
        "认证方式",
        AUTHS,
        _existing_auth(existing if same_domain else {}, "MAIL_AUTH", "password-cleartext"),
        normalize_auth,
    )

    mta_default = True
    if same_domain and ex("MAIL_MTA_STS_ENABLED"):
        try:
            mta_default = parse_bool(ex("MAIL_MTA_STS_ENABLED"), "MAIL_MTA_STS_ENABLED", True)
        except ScaffoldError:
            mta_default = True
    mta_sts_enabled = _ask_bool(input_fn, print_fn, "启用 MTA-STS", mta_default)

    mx: list[str] = []
    mta_sts_mode = ""
    mta_sts_max_age = 0
    mta_sts_id = ""
    if mta_sts_enabled:
        mx = _ask_text(
            input_fn,
            print_fn,
            "MX 主机（逗号分隔）",
            ", ".join(_existing_mx(existing if same_domain else {})),
            required=True,
            validator=parse_mx,
        )
        mta_sts_mode = _ask_choice(
            input_fn,
            print_fn,
            "MTA-STS 模式",
            MODES,
            _existing_mode(existing if same_domain else {}),
            normalize_mode,
        )
        max_age_default = 604800 if mta_sts_mode == "enforce" else 86400
        raw_max_age = ex("MAIL_MTA_STS_MAX_AGE")
        if raw_max_age:
            try:
                max_age_default = parse_max_age(raw_max_age)
            except ScaffoldError:
                pass
        mta_sts_max_age = _ask_int(
            input_fn,
            print_fn,
            "MTA-STS max_age（秒）",
            max_age_default,
            1,
            31557600,
        )
        mta_sts_id = _ask_text(
            input_fn,
            print_fn,
            "MTA-STS TXT id（留空自动生成）",
            _existing_policy_id(existing if same_domain else {}),
            validator=parse_policy_id,
        )

    tlsrpt = _ask_text(
        input_fn,
        print_fn,
        "TLS-RPT 报告邮箱（留空跳过）",
        _existing_email(existing if same_domain else {}, "MAIL_TLSRPT"),
        validator=lambda value: normalize_email(value, "TLS-RPT 地址") if value else "",
    )
    autodiscover_email = _ask_text(
        input_fn,
        print_fn,
        "Autodiscover 固定登录名（留空跳过）",
        _existing_email(existing if same_domain else {}, "MAIL_AUTODISCOVER_EMAIL", domain),
        validator=lambda value: normalize_email(value, "Autodiscover 邮箱", domain)
        if value
        else "",
    )

    existing_worker_name = str(wrangler.get("name") or "").strip()
    worker_default = default_worker_name(domain)
    if existing_worker_name:
        try:
            worker_default = normalize_worker_name(existing_worker_name)
        except ScaffoldError:
            pass
    worker_name = _ask_text(
        input_fn,
        print_fn,
        "Worker 名称",
        worker_default,
        required=True,
        validator=normalize_worker_name,
    )

    compatibility_date = str(wrangler.get("compatibility_date") or "").strip()
    if not DATE_RE.match(compatibility_date):
        compatibility_date = today or date.today().isoformat()

    return ScaffoldConfig(
        domain=domain,
        display_name=display_name,
        incoming=incoming,
        imap_host=imap_host,
        imap_port=imap_port,
        imap_socket=imap_socket,
        pop3_host=pop3_host,
        pop3_port=pop3_port,
        pop3_socket=pop3_socket,
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        smtp_socket=smtp_socket,
        username=username,
        auth=auth,
        autodiscover_email=autodiscover_email,
        mx=mx,
        mta_sts_enabled=mta_sts_enabled,
        mta_sts_mode=mta_sts_mode,
        mta_sts_max_age=mta_sts_max_age,
        mta_sts_id=mta_sts_id,
        tlsrpt=tlsrpt,
        worker_name=worker_name,
        compatibility_date=compatibility_date,
    )


def build_routes(config: ScaffoldConfig) -> list[dict[str, object]]:
    routes: list[dict[str, object]] = [
        {"pattern": f"autoconfig.{config.domain}", "custom_domain": True},
        {"pattern": f"autodiscover.{config.domain}", "custom_domain": True},
    ]
    if config.mta_sts_enabled:
        routes.append({"pattern": f"mta-sts.{config.domain}", "custom_domain": True})
    return routes


def render_wrangler(config: ScaffoldConfig, base: dict | None = None) -> str:
    data = dict(base or {})
    data["$schema"] = "node_modules/wrangler/config-schema.json"
    data["name"] = config.worker_name
    data["main"] = "src/index.js"
    data["compatibility_date"] = config.compatibility_date
    data.setdefault("workers_dev", True)
    data.setdefault("observability", {"enabled": True})
    data["routes"] = build_routes(config)
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def render_dev_vars(config: ScaffoldConfig) -> str:
    lines = [
        "# 由 scripts/scaffold.py 生成",
        "# 本地开发用，已被 .gitignore 忽略",
        "",
        f"MAIL_DOMAIN={config.domain}",
        f"MAIL_DISPLAY_NAME={config.display_name}",
        f"MAIL_INCOMING={config.incoming}",
        f"MAIL_USERNAME={config.username}",
        f"MAIL_AUTH={config.auth}",
    ]
    if config.incoming in ("imap", "both"):
        lines.extend(
            [
                f"MAIL_IMAP_HOST={config.imap_host}",
                f"MAIL_IMAP_PORT={config.imap_port}",
                f"MAIL_IMAP_SOCKET={config.imap_socket}",
            ]
        )
    if config.incoming in ("pop3", "both"):
        lines.extend(
            [
                f"MAIL_POP3_HOST={config.pop3_host}",
                f"MAIL_POP3_PORT={config.pop3_port}",
                f"MAIL_POP3_SOCKET={config.pop3_socket}",
            ]
        )
    lines.extend(
        [
            f"MAIL_SMTP_HOST={config.smtp_host}",
            f"MAIL_SMTP_PORT={config.smtp_port}",
            f"MAIL_SMTP_SOCKET={config.smtp_socket}",
        ]
    )
    if config.autodiscover_email:
        lines.append(f"MAIL_AUTODISCOVER_EMAIL={config.autodiscover_email}")
    if config.mta_sts_enabled:
        lines.extend(
            [
                "MAIL_MTA_STS_ENABLED=true",
                f"MAIL_MX={','.join(config.mx)}",
                f"MAIL_MTA_STS_MODE={config.mta_sts_mode}",
                f"MAIL_MTA_STS_MAX_AGE={config.mta_sts_max_age}",
            ]
        )
        if config.mta_sts_id:
            lines.append(f"MAIL_MTA_STS_ID={config.mta_sts_id}")
    else:
        lines.append("MAIL_MTA_STS_ENABLED=false")
    if config.tlsrpt:
        lines.append(f"MAIL_TLSRPT={config.tlsrpt}")
    return "\n".join(lines) + "\n"


def secret_mapping(config: ScaffoldConfig) -> dict[str, object]:
    data: dict[str, object] = {
        "MAIL_DOMAIN": config.domain,
        "MAIL_DISPLAY_NAME": config.display_name,
        "MAIL_INCOMING": config.incoming,
        "MAIL_USERNAME": config.username,
        "MAIL_AUTH": config.auth,
    }
    if config.incoming in ("imap", "both"):
        data.update(
            MAIL_IMAP_HOST=config.imap_host,
            MAIL_IMAP_PORT=config.imap_port,
            MAIL_IMAP_SOCKET=config.imap_socket,
        )
    if config.incoming in ("pop3", "both"):
        data.update(
            MAIL_POP3_HOST=config.pop3_host,
            MAIL_POP3_PORT=config.pop3_port,
            MAIL_POP3_SOCKET=config.pop3_socket,
        )
    data.update(
        MAIL_SMTP_HOST=config.smtp_host,
        MAIL_SMTP_PORT=config.smtp_port,
        MAIL_SMTP_SOCKET=config.smtp_socket,
    )
    if config.autodiscover_email:
        data["MAIL_AUTODISCOVER_EMAIL"] = config.autodiscover_email
    if config.mta_sts_enabled:
        data.update(
            MAIL_MTA_STS_ENABLED=True,
            MAIL_MX=",".join(config.mx),
            MAIL_MTA_STS_MODE=config.mta_sts_mode,
            MAIL_MTA_STS_MAX_AGE=config.mta_sts_max_age,
        )
        if config.mta_sts_id:
            data["MAIL_MTA_STS_ID"] = config.mta_sts_id
    else:
        data["MAIL_MTA_STS_ENABLED"] = False
    if config.tlsrpt:
        data["MAIL_TLSRPT"] = config.tlsrpt
    data["MAIL_EXTRA_HOSTS"] = ""
    data["MAIL_ALLOW_ANY_HOST"] = False
    return data


def render_secret_json(config: ScaffoldConfig) -> str:
    return json.dumps(secret_mapping(config), indent=2, ensure_ascii=False) + "\n"


def write_generated(
    path: Path,
    content: str,
    *,
    force: bool,
    dry_run: bool,
    input_fn: Callable[[str], str],
    print_fn: Callable[[str], None],
) -> bool:
    if path.is_symlink():
        raise ScaffoldError(f"拒绝写入符号链接: {path}")
    if path.exists() and not path.is_file():
        raise ScaffoldError(f"目标不是文件: {path}")

    if dry_run:
        print_fn(f"--- {path} (dry-run)")
        print_fn(content.rstrip())
        return False

    if path.exists():
        old = path.read_text(encoding="utf-8")
        if old == content:
            print_fn(f"未变化: {path}")
            return False
        diff = difflib.unified_diff(
            old.splitlines(),
            content.splitlines(),
            fromfile=str(path),
            tofile=str(path),
            lineterm="",
        )
        print_fn("\n".join(diff))
        if not force:
            answer = input_fn(f"覆盖 {path}? [y/N]: ").strip().lower()
            if answer not in ("y", "yes", "是"):
                print_fn(f"跳过: {path}")
                return False

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    print_fn(f"已写入: {path}")
    return True


def load_defaults(
    use_existing: bool, dev_vars: Path, wrangler: Path
) -> tuple[dict[str, str], dict]:
    if not use_existing:
        return {}, {}
    return load_env_file(dev_vars), load_wrangler(wrangler)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="交互式生成 mailconf Worker 的 wrangler 配置与本地变量"
    )
    parser.add_argument(
        "--wrangler",
        type=Path,
        default=Path("wrangler.jsonc"),
        help="wrangler 配置路径（默认 wrangler.jsonc）",
    )
    parser.add_argument(
        "--dev-vars",
        type=Path,
        default=Path(".dev.vars"),
        help="本地变量文件路径（默认 .dev.vars）",
    )
    parser.add_argument(
        "--secret-json",
        type=Path,
        default=Path("mailconf.config.json"),
        help="运行时 JSON Secret 输出路径（默认 mailconf.config.json）",
    )
    parser.add_argument(
        "--no-secret-json",
        action="store_true",
        help="不生成运行时 JSON Secret",
    )
    parser.add_argument(
        "--use-existing",
        action="store_true",
        help="把现有 .dev.vars / wrangler.jsonc 作为默认值（默认忽略）",
    )
    parser.add_argument("--no-dev-vars", action="store_true", help="不生成 .dev.vars")
    parser.add_argument("--force", action="store_true", help="覆盖已有文件，不再询问")
    parser.add_argument("--dry-run", action="store_true", help="只打印结果，不写入")
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        existing, wrangler_base = load_defaults(
            args.use_existing, args.dev_vars, args.wrangler
        )
        config = collect_config(existing=existing, wrangler=wrangler_base)

        existing_vars = wrangler_base.get("vars")
        if isinstance(existing_vars, dict):
            conflicts = sorted(
                key for key in existing_vars if str(key).startswith("MAIL_")
            )
            if conflicts:
                print(
                    "警告: wrangler vars 中存在 "
                    + ", ".join(conflicts)
                    + "，可能与 Secret 冲突。",
                    file=sys.stderr,
                )

        wrangler_text = render_wrangler(config, wrangler_base)
        write_generated(
            args.wrangler,
            wrangler_text,
            force=args.force,
            dry_run=args.dry_run,
            input_fn=input,
            print_fn=print,
        )
        if not args.no_dev_vars:
            write_generated(
                args.dev_vars,
                render_dev_vars(config),
                force=args.force,
                dry_run=args.dry_run,
                input_fn=input,
                print_fn=print,
            )
        if not args.no_secret_json:
            write_generated(
                args.secret_json,
                render_secret_json(config),
                force=args.force,
                dry_run=args.dry_run,
                input_fn=input,
                print_fn=print,
            )

        print()
        print(f"Worker: {config.worker_name}")
        print(f"域名:   {config.domain}")
        for route in build_routes(config):
            print(f"路由:   {route['pattern']}")
        print()
        print("下一步:")
        print("  1. npm install")
        print("  2. npx wrangler login")
        if args.no_secret_json:
            print("  3. 设置 Worker Secret（参考 README）")
        else:
            print(
                "  3. npx wrangler secret put MAILCONF_CONFIG < "
                + str(args.secret_json)
            )
        print("  4. npm run deploy")
        return 0
    except ScaffoldError as exc:
        print(f"mailconf scaffold: {exc}", file=sys.stderr)
        return 2
    except (EOFError, KeyboardInterrupt):
        print("\n已取消", file=sys.stderr)
        return 130
    except OSError as exc:
        print(f"mailconf scaffold: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
