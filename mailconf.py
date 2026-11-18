#!/usr/bin/env python3
"""Generate the key mail auto-configuration files.

Outputs, depending on options:

* ``config-v1.1.xml``  - Thunderbird autoconfig
* ``autodiscover.xml`` - Microsoft Outlook Autodiscover (POX)
* ``mta-sts.txt``      - MTA-STS policy
* ``dns-txt.txt``      - MTA-STS / TLS-RPT DNS TXT records

The script only writes files.  It does not start a server or listen on a port.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

VERSION = "2.0.0"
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
SOCKETS = ("SSL", "STARTTLS", "plain")
AUTHS = ("password-cleartext", "password-encrypted", "OAuth2", "NTLM", "GSSAPI", "none")
MODES = ("enforce", "testing", "none")
_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_EMAIL = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+"
    r"@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)
_POLICY_ID = re.compile(r"^[A-Za-z0-9]{1,32}$")


class MailconfError(Exception):
    pass


@dataclass(frozen=True)
class Server:
    kind: str
    host: str
    port: int
    socket: str
    username: str
    auth: str


@dataclass(frozen=True)
class Config:
    domain: str
    display_name: str
    incoming: str
    imap: Server | None
    pop3: Server | None
    smtp: Server
    email: str | None
    mx: tuple[str, ...]
    mode: str | None
    max_age: int
    policy_id: str | None
    tlsrpt: str | None
    output: Path

    @property
    def servers(self) -> tuple[Server, ...]:
        return tuple(s for s in (self.imap, self.pop3) if s is not None)


def _host(value: str, label: str) -> str:
    value = value.strip().rstrip(".")
    if not value:
        raise MailconfError(f"{label}不能为空")
    try:
        value = value.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise MailconfError(f"{label}不是有效主机名: {exc}") from exc
    labels = value.split(".")
    if len(labels) < 2 or len(value) > 253:
        raise MailconfError(f"{label}必须是完整域名")
    for part in labels:
        if not _LABEL.match(part):
            raise MailconfError(f"{label}包含无效标签: {part!r}")
    return value


def _email(value: str, label: str = "邮箱") -> str:
    value = value.strip()
    if not _EMAIL.match(value) or value.count("@") != 1:
        raise MailconfError(f"{label}不是有效邮箱地址: {value!r}")
    local, domain = value.rsplit("@", 1)
    return f"{local}@{_host(domain, label + '域名')}"


def _socket(value: str) -> str:
    key = value.strip().lower()
    aliases = {"ssl": "SSL", "tls": "SSL", "starttls": "STARTTLS", "plain": "plain"}
    if key not in aliases:
        raise MailconfError(f"加密方式必须是: {', '.join(SOCKETS)}")
    return aliases[key]


def _auth(value: str) -> str:
    for item in AUTHS:
        if value.strip().lower() == item.lower():
            return item
    raise MailconfError(f"认证方式必须是: {', '.join(AUTHS)}")


def _socket_arg(value: str) -> str:
    try:
        return _socket(value)
    except MailconfError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _auth_arg(value: str) -> str:
    try:
        return _auth(value)
    except MailconfError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _port(value: int, label: str) -> int:
    if not 1 <= value <= 65535:
        raise MailconfError(f"{label}必须在 1..65535 之间")
    return value


def _max_age(value: int) -> int:
    if not 1 <= value <= 31557600:
        raise MailconfError("max-age 必须在 1..31557600 秒之间")
    return value


def build_config(args: argparse.Namespace) -> Config:
    domain = _host(args.domain, "域名")
    username = args.username.strip() or "%EMAILADDRESS%"
    auth = _auth(args.auth)

    def server(prefix: str, kind: str) -> Server:
        default_socket = "SSL" if kind != "smtp" else "STARTTLS"
        socket = _socket(getattr(args, f"{prefix}_socket") or default_socket)
        port = getattr(args, f"{prefix}_port") or DEFAULT_PORTS[(kind, socket)]
        return Server(
            kind=kind,
            host=_host(getattr(args, f"{prefix}_host") or f"{prefix}.{domain}", f"{kind} 主机"),
            port=_port(port, f"{kind} 端口"),
            socket=socket,
            username=username,
            auth=auth,
        )

    incoming = args.incoming
    imap = server("imap", "imap") if incoming in {"imap", "both"} else None
    pop3 = server("pop3", "pop3") if incoming in {"pop3", "both"} else None
    smtp = server("smtp", "smtp")

    email = _email(args.email) if args.email else None
    if email and not email.endswith("@" + domain):
        raise MailconfError("--email 必须属于 --domain 指定的域名")

    tlsrpt = _email(args.tlsrpt, "TLS-RPT 地址") if args.tlsrpt else None

    mode: str | None = None
    mx: tuple[str, ...] = ()
    max_age = 0
    policy_id: str | None = None
    if not args.no_mta_sts:
        mx_values = [
            part.strip()
            for item in args.mx
            for part in re.split(r"[,，]", item)
            if part.strip()
        ]
        if not mx_values:
            raise MailconfError(
                "MTA-STS 需要 --mx（可重复，或用逗号分隔），"
                "或使用 --no-mta-sts 关闭"
            )
        mode = args.mta_sts_mode
        mx = tuple(dict.fromkeys(_host(item, "MX 主机") for item in mx_values))
        max_age = _max_age(args.max_age or (604800 if mode == "enforce" else 86400))
        if args.mta_sts_id:
            if not _POLICY_ID.match(args.mta_sts_id):
                raise MailconfError("MTA-STS id 必须是 1..32 位字母或数字")
            policy_id = args.mta_sts_id

    output = Path(args.output or f"{domain}-mailconf").expanduser()

    return Config(
        domain=domain,
        display_name=args.display_name.strip() or domain,
        incoming=incoming,
        imap=imap,
        pop3=pop3,
        smtp=smtp,
        email=email,
        mx=mx,
        mode=mode,
        max_age=max_age,
        policy_id=policy_id,
        tlsrpt=tlsrpt,
        output=output,
    )


def _x(value: object) -> str:
    return escape(str(value))


def _a(value: object) -> str:
    return quoteattr(str(value))


def render_autoconfig(cfg: Config) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<clientConfig version="1.1">',
        f"  <emailProvider id={_a(cfg.domain)}>",
        f"    <domain>{_x(cfg.domain)}</domain>",
        f"    <displayName>{_x(cfg.display_name)}</displayName>",
    ]
    for server in cfg.servers:
        lines.extend(
            [
                f'    <incomingServer type="{_x(server.kind)}">',
                f"      <hostname>{_x(server.host)}</hostname>",
                f"      <port>{server.port}</port>",
                f"      <socketType>{_x(server.socket)}</socketType>",
                f"      <username>{_x(server.username)}</username>",
                f"      <authentication>{_x(server.auth)}</authentication>",
                "    </incomingServer>",
            ]
        )
    lines.extend(
        [
            '    <outgoingServer type="smtp">',
            f"      <hostname>{_x(cfg.smtp.host)}</hostname>",
            f"      <port>{cfg.smtp.port}</port>",
            f"      <socketType>{_x(cfg.smtp.socket)}</socketType>",
            f"      <username>{_x(cfg.smtp.username)}</username>",
            f"      <authentication>{_x(cfg.smtp.auth)}</authentication>",
            "    </outgoingServer>",
            "  </emailProvider>",
            "</clientConfig>",
            "",
        ]
    )
    return "\n".join(lines)


def _encryption(socket: str) -> tuple[str, str]:
    if socket == "SSL":
        return "on", "SSL"
    if socket == "STARTTLS":
        return "off", "TLS"
    return "off", "None"


def _protocol(server: Server, email: str | None) -> list[str]:
    ssl_value, encryption = _encryption(server.socket)
    lines = [
        "      <Protocol>",
        f"        <Type>{_x(server.kind.upper())}</Type>",
        f"        <Server>{_x(server.host)}</Server>",
        f"        <Port>{server.port}</Port>",
        "        <DomainRequired>off</DomainRequired>",
    ]
    if email:
        lines.append(f"        <LoginName>{_x(email)}</LoginName>")
    lines.extend(
        [
            "        <SPA>off</SPA>",
            f"        <SSL>{ssl_value}</SSL>",
            f"        <Encryption>{encryption}</Encryption>",
            f"        <AuthRequired>{'off' if server.auth == 'none' else 'on'}</AuthRequired>",
        ]
    )
    if server.kind == "smtp":
        lines.extend(
            [
                "        <UsePOPAuth>off</UsePOPAuth>",
                "        <SMTPLast>off</SMTPLast>",
            ]
        )
    lines.append("      </Protocol>")
    return lines


def render_autodiscover(cfg: Config) -> str:
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<Autodiscover xmlns="http://schemas.microsoft.com/exchange/autodiscover/responseschema/2006">',
        '  <Response xmlns="http://schemas.microsoft.com/exchange/autodiscover/outlook/responseschema/2006a">',
        "    <Account>",
        "      <AccountType>email</AccountType>",
        "      <Action>settings</Action>",
    ]
    for server in (*cfg.servers, cfg.smtp):
        lines.extend(_protocol(server, cfg.email))
    lines.extend(
        [
            "    </Account>",
            "  </Response>",
            "</Autodiscover>",
            "",
        ]
    )
    return "\n".join(lines)


def policy_id(cfg: Config) -> str:
    if cfg.policy_id:
        return cfg.policy_id
    body = "\n".join(
        [
            "version: STSv1",
            f"mode: {cfg.mode}",
            *(f"mx: {host}" for host in cfg.mx),
            f"max_age: {cfg.max_age}",
        ]
    )
    return hashlib.sha256(body.encode("ascii")).hexdigest()[:16]


def render_mta_sts(cfg: Config) -> str:
    if not cfg.mode:
        raise MailconfError("MTA-STS 未启用")
    lines = ["version: STSv1", f"mode: {cfg.mode}"]
    lines.extend(f"mx: {host}" for host in cfg.mx)
    lines.append(f"max_age: {cfg.max_age}")
    return "\r\n".join(lines) + "\r\n"


def render_dns_txt(cfg: Config) -> str:
    lines = [f"; {cfg.domain} 的 MTA-STS / TLS-RPT TXT 记录"]
    if cfg.mode:
        lines.append(
            f'_mta-sts.{cfg.domain}. 300 IN TXT "v=STSv1; id={policy_id(cfg)}"'
        )
    if cfg.tlsrpt:
        lines.append(
            f'_smtp._tls.{cfg.domain}. 300 IN TXT "v=TLSRPTv1; rua=mailto:{cfg.tlsrpt}"'
        )
    return "\n".join(lines) + "\n"


def build_files(cfg: Config) -> dict[str, str | bytes]:
    autoconfig = render_autoconfig(cfg)
    files: dict[str, str | bytes] = {
        # autoconfig.<domain>/mail/config-v1.1.xml
        "webroot/mail/config-v1.1.xml": autoconfig,
        # <domain>/.well-known/autoconfig/mail/config-v1.1.xml
        "webroot/.well-known/autoconfig/mail/config-v1.1.xml": autoconfig,
        # autodiscover.<domain>/autodiscover/autodiscover.xml and
        # <domain>/autodiscover/autodiscover.xml
        "webroot/autodiscover/autodiscover.xml": render_autodiscover(cfg),
    }
    if cfg.mode:
        # mta-sts.<domain>/.well-known/mta-sts.txt
        files["webroot/.well-known/mta-sts.txt"] = render_mta_sts(cfg).encode("ascii")
    if cfg.mode or cfg.tlsrpt:
        files["dns-txt.txt"] = render_dns_txt(cfg)
    return files


def prepare_output(output: Path, force: bool) -> Path:
    output = output.expanduser()
    if output.is_symlink():
        raise MailconfError(f"拒绝写入符号链接: {output}")
    if output.exists():
        if not output.is_dir():
            raise MailconfError(f"输出路径不是目录: {output}")
        if any(output.iterdir()):
            if not force:
                raise MailconfError(f"输出目录非空: {output}（使用 --force 覆盖）")
            resolved = output.resolve()
            if resolved in {Path("/"), Path.home().resolve(), Path.cwd().resolve()}:
                raise MailconfError(f"拒绝删除危险目录: {resolved}")
            if not (output / "webroot").is_dir() and not any(
                (output / name).is_file()
                for name in ("config-v1.1.xml", "autodiscover.xml", "mta-sts.txt")
            ):
                raise MailconfError(f"拒绝覆盖非 mailconf 输出目录: {output}")
            shutil.rmtree(output)
    output.mkdir(parents=True, exist_ok=True)
    return output


def write_files(output: Path, files: dict[str, str | bytes]) -> None:
    for name, content in files.items():
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8", newline="\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mailconf.py",
        description="生成 Thunderbird autoconfig、Outlook Autodiscover、MTA-STS 文件。",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    parser.add_argument("--domain", required=True, help="邮箱域名，例如 example.com")
    parser.add_argument("--display-name", default="", help="客户端显示名称")
    parser.add_argument("--incoming", choices=("imap", "pop3", "both"), default="imap")
    parser.add_argument("--username", default="%EMAILADDRESS%", help="登录名模板")
    parser.add_argument(
        "--auth",
        type=_auth_arg,
        choices=AUTHS,
        default="password-cleartext",
        help="认证方式",
    )
    parser.add_argument("--imap-host", default="")
    parser.add_argument("--imap-port", type=int)
    parser.add_argument(
        "--imap-socket",
        type=_socket_arg,
        choices=SOCKETS,
        default=None,
        help="加密方式（默认 SSL）",
    )
    parser.add_argument("--pop3-host", default="")
    parser.add_argument("--pop3-port", type=int)
    parser.add_argument(
        "--pop3-socket",
        type=_socket_arg,
        choices=SOCKETS,
        default=None,
        help="加密方式（默认 SSL）",
    )
    parser.add_argument("--smtp-host", default="")
    parser.add_argument("--smtp-port", type=int)
    parser.add_argument(
        "--smtp-socket",
        type=_socket_arg,
        choices=SOCKETS,
        default=None,
        help="加密方式（默认 STARTTLS）",
    )
    parser.add_argument("--email", default="", help="Autodiscover 固定 LoginName（单邮箱用）")
    parser.add_argument(
        "--mx",
        action="append",
        default=[],
        help="MX 主机，可重复或逗号分隔",
    )
    parser.add_argument("--no-mta-sts", action="store_true", help="不生成 MTA-STS")
    parser.add_argument("--mta-sts-mode", choices=MODES, default="testing")
    parser.add_argument("--max-age", type=int, help="MTA-STS max_age 秒数")
    parser.add_argument("--mta-sts-id", default="", help="显式 MTA-STS TXT id")
    parser.add_argument("--tlsrpt", default="", help="TLS-RPT 报告邮箱")
    parser.add_argument("-o", "--output", default="", help="输出目录")
    parser.add_argument("--force", action="store_true", help="覆盖已有输出目录")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        cfg = build_config(args)
        files = build_files(cfg)
        output = prepare_output(cfg.output, args.force)
        write_files(output, files)
    except MailconfError as exc:
        print(f"mailconf: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"mailconf: {exc}", file=sys.stderr)
        return 2
    print(f"已生成: {output}")
    for name in files:
        print(f"  {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
