from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import scaffold


def answers(mapping: dict[str, str]):
    def respond(prompt: str) -> str:
        for needle, value in mapping.items():
            if needle in prompt:
                return value
        return ""

    return respond


def collect(
    mapping: dict[str, str],
    *,
    existing: dict[str, str] | None = None,
    wrangler: dict | None = None,
    today: str = "2026-12-08",
) -> scaffold.ScaffoldConfig:
    return scaffold.collect_config(
        input_fn=answers(mapping),
        print_fn=lambda _: None,
        existing=existing or {},
        wrangler=wrangler or {},
        today=today,
    )


class ValidationTests(unittest.TestCase):
    def test_host_normalization(self):
        self.assertEqual(scaffold.normalize_host("Example.COM."), "example.com")
        self.assertEqual(
            scaffold.normalize_host("bücher.example"), "xn--bcher-kva.example"
        )
        for value in ("bad", "-bad.com", "bad..com", "bad_domain.com", "foo:25"):
            with self.assertRaises(scaffold.ScaffoldError):
                scaffold.normalize_host(value)

    def test_email_normalization(self):
        self.assertEqual(
            scaffold.normalize_email("User@Bücher.Example"),
            "User@xn--bcher-kva.example",
        )
        with self.assertRaises(scaffold.ScaffoldError):
            scaffold.normalize_email("user@other.example", domain="example.com")

    def test_mx_deduplicates(self):
        self.assertEqual(
            scaffold.parse_mx("MX1.Example.com, mx2.example.com，mx1.example.com"),
            ["mx1.example.com", "mx2.example.com"],
        )

    def test_worker_name(self):
        self.assertEqual(scaffold.default_worker_name("Mail.Example.com"), "mailconf-mail-example-com")
        self.assertEqual(scaffold.normalize_worker_name("MailConf-Test"), "mailconf-test")
        with self.assertRaises(scaffold.ScaffoldError):
            scaffold.normalize_worker_name("-bad")

    def test_ports_and_max_age(self):
        self.assertEqual(scaffold.parse_port("993"), 993)
        self.assertEqual(scaffold.parse_max_age("604800"), 604800)
        for value in ("0", "70000", "abc"):
            with self.assertRaises(scaffold.ScaffoldError):
                scaffold.parse_port(value)


class CollectTests(unittest.TestCase):
    def test_defaults(self):
        cfg = collect({"邮箱域名": "example.com", "MX 主机": "mx1.example.com"})
        self.assertEqual(cfg.domain, "example.com")
        self.assertEqual(cfg.display_name, "example.com")
        self.assertEqual(cfg.incoming, "imap")
        self.assertEqual(cfg.imap_host, "imap.example.com")
        self.assertEqual(cfg.imap_port, 993)
        self.assertEqual(cfg.imap_socket, "SSL")
        self.assertEqual(cfg.smtp_host, "smtp.example.com")
        self.assertEqual(cfg.smtp_port, 587)
        self.assertEqual(cfg.smtp_socket, "STARTTLS")
        self.assertEqual(cfg.username, "%EMAILADDRESS%")
        self.assertEqual(cfg.auth, "password-cleartext")
        self.assertEqual(cfg.mx, ["mx1.example.com"])
        self.assertTrue(cfg.mta_sts_enabled)
        self.assertEqual(cfg.mta_sts_mode, "testing")
        self.assertEqual(cfg.mta_sts_max_age, 86400)
        self.assertEqual(cfg.worker_name, "mailconf-example-com")
        self.assertEqual(cfg.compatibility_date, "2026-12-08")

    def test_default_demo_domain_is_example_com(self):
        cfg = collect({"MX 主机": "mx1.example.com"})
        self.assertEqual(cfg.domain, "example.com")
        self.assertEqual(cfg.display_name, "example.com")
        self.assertEqual(cfg.imap_host, "imap.example.com")

    def test_numeric_selection(self):
        cfg = collect(
            {
                "邮箱域名": "example.com",
                "接收协议": "3",
                "IMAP 加密方式": "2",
                "POP3 加密方式": "3",
                "SMTP 加密方式": "1",
                "认证方式": "4",
                "启用 MTA-STS": "2",
            }
        )
        self.assertEqual(cfg.incoming, "both")
        self.assertEqual(cfg.imap_socket, "STARTTLS")
        self.assertEqual(cfg.imap_port, 143)
        self.assertEqual(cfg.pop3_socket, "plain")
        self.assertEqual(cfg.pop3_port, 110)
        self.assertEqual(cfg.smtp_socket, "SSL")
        self.assertEqual(cfg.smtp_port, 465)
        self.assertEqual(cfg.auth, "NTLM")
        self.assertFalse(cfg.mta_sts_enabled)
        self.assertEqual(cfg.mx, [])

    def test_custom_values(self):
        cfg = collect(
            {
                "邮箱域名": "bücher.example",
                "显示名称": "Bücher Mail",
                "接收协议": "both",
                "IMAP 主机": "imap.mail.example",
                "IMAP 加密方式": "自定义",
                "IMAP 自定义加密方式": "starttls",
                "IMAP 自定义端口": "1430",
                "POP3 主机": "pop3.mail.example",
                "POP3 加密方式": "自定义",
                "POP3 自定义加密方式": "ssl",
                "POP3 自定义端口": "9950",
                "SMTP 主机": "smtp.mail.example",
                "SMTP 加密方式": "自定义",
                "SMTP 自定义加密方式": "plain",
                "SMTP 自定义端口": "2525",
                "登录名模板": "%EMAILLOCALPART%",
                "认证方式": "oauth2",
                "启用 MTA-STS": "n",
                "TLS-RPT": "tls@example.com",
                "Autodiscover": "user@bücher.example",
                "Worker 名称": "MailConf-Test",
            }
        )
        self.assertEqual(cfg.domain, "xn--bcher-kva.example")
        self.assertEqual(cfg.display_name, "Bücher Mail")
        self.assertEqual(cfg.incoming, "both")
        self.assertEqual(cfg.imap_port, 1430)
        self.assertEqual(cfg.imap_socket, "STARTTLS")
        self.assertEqual(cfg.pop3_port, 9950)
        self.assertEqual(cfg.pop3_socket, "SSL")
        self.assertEqual(cfg.smtp_port, 2525)
        self.assertEqual(cfg.smtp_socket, "plain")
        self.assertEqual(cfg.auth, "OAuth2")
        self.assertFalse(cfg.mta_sts_enabled)
        self.assertEqual(cfg.mx, [])
        self.assertEqual(cfg.tlsrpt, "tls@example.com")
        self.assertEqual(cfg.autodiscover_email, "user@xn--bcher-kva.example")
        self.assertEqual(cfg.worker_name, "mailconf-test")

    def test_enforce_max_age_default(self):
        cfg = collect(
            {
                "邮箱域名": "example.com",
                "MX 主机": "mx1.example.com",
                "MTA-STS 模式": "enforce",
            }
        )
        self.assertEqual(cfg.mta_sts_mode, "enforce")
        self.assertEqual(cfg.mta_sts_max_age, 604800)

    def test_existing_values_are_defaults(self):
        existing = {
            "MAIL_DOMAIN": "example.com",
            "MAIL_DISPLAY_NAME": "Example Mail",
            "MAIL_IMAP_HOST": "imap.example.com",
            "MAIL_IMAP_SOCKET": "STARTTLS",
            "MAIL_IMAP_PORT": "143",
            "MAIL_SMTP_HOST": "smtp.example.com",
            "MAIL_SMTP_SOCKET": "plain",
            "MAIL_SMTP_PORT": "25",
            "MAIL_MX": "mx1.example.com,mx2.example.com",
            "MAIL_MTA_STS_MODE": "enforce",
            "MAIL_MTA_STS_MAX_AGE": "1209600",
            "MAIL_TLSRPT": "tls@example.com",
            "MAIL_AUTODISCOVER_EMAIL": "user@example.com",
            "MAIL_USERNAME": "%EMAILLOCALPART%",
            "MAIL_AUTH": "OAuth2",
        }
        cfg = collect({}, existing=existing)
        self.assertEqual(cfg.domain, "example.com")
        self.assertEqual(cfg.display_name, "Example Mail")
        self.assertEqual(cfg.imap_socket, "STARTTLS")
        self.assertEqual(cfg.imap_port, 143)
        self.assertEqual(cfg.smtp_socket, "plain")
        self.assertEqual(cfg.smtp_port, 25)
        self.assertEqual(cfg.mx, ["mx1.example.com", "mx2.example.com"])
        self.assertEqual(cfg.mta_sts_mode, "enforce")
        self.assertEqual(cfg.mta_sts_max_age, 1209600)
        self.assertEqual(cfg.tlsrpt, "tls@example.com")
        self.assertEqual(cfg.autodiscover_email, "user@example.com")
        self.assertEqual(cfg.auth, "OAuth2")

    def test_changing_domain_drops_old_host_defaults(self):
        existing = {
            "MAIL_DOMAIN": "old.example",
            "MAIL_IMAP_HOST": "imap.old.example",
            "MAIL_MX": "mx.old.example",
        }
        cfg = collect(
            {"邮箱域名": "new.example", "MX 主机": "mx.new.example"},
            existing=existing,
        )
        self.assertEqual(cfg.domain, "new.example")
        self.assertEqual(cfg.display_name, "new.example")
        self.assertEqual(cfg.imap_host, "imap.new.example")
        self.assertEqual(cfg.mx, ["mx.new.example"])

    def test_socket_menu_shows_fixed_ports(self):
        prompts: list[str] = []

        def respond(prompt: str) -> str:
            prompts.append(prompt)
            if "邮箱域名" in prompt:
                return "example.com"
            if "MX 主机" in prompt:
                return "mx1.example.com"
            return ""

        scaffold.collect_config(
            input_fn=respond,
            print_fn=lambda _: None,
            today="2026-12-08",
        )
        self.assertTrue(any("SSL（端口 993）" in prompt for prompt in prompts))
        self.assertTrue(any("STARTTLS（端口 587）" in prompt for prompt in prompts))
        self.assertTrue(any("自定义端口…" in prompt for prompt in prompts))

    def test_wrangler_name_and_date_are_reused(self):
        wrangler = {
            "name": "mailconf",
            "compatibility_date": "2025-01-01",
        }
        cfg = collect(
            {"邮箱域名": "example.com", "MX 主机": "mx1.example.com"},
            wrangler=wrangler,
        )
        self.assertEqual(cfg.worker_name, "mailconf")
        self.assertEqual(cfg.compatibility_date, "2025-01-01")


class MenuTests(unittest.TestCase):
    def test_menu_lines_highlight_selected(self):
        lines = scaffold._menu_lines("选择", ["A", "B", "C"], 1)
        self.assertEqual(lines[0], "选择:")
        self.assertIn("\x1b[7m❯ B\x1b[0m", lines[2])
        self.assertNotIn("\x1b[7m", lines[1])
        self.assertIn("↑/↓", lines[-1])

    def test_move_selection(self):
        self.assertEqual(scaffold._move_selection(0, "up", 3), 2)
        self.assertEqual(scaffold._move_selection(2, "down", 3), 0)
        self.assertEqual(scaffold._move_selection(1, "home", 3), 0)
        self.assertEqual(scaffold._move_selection(1, "end", 3), 2)
        self.assertEqual(scaffold._move_selection(1, "enter", 3), 1)


class RenderTests(unittest.TestCase):
    def make_config(self) -> scaffold.ScaffoldConfig:
        return collect({"邮箱域名": "example.com", "MX 主机": "mx1.example.com"})

    def test_build_routes(self):
        cfg = self.make_config()
        routes = scaffold.build_routes(cfg)
        self.assertEqual(
            routes,
            [
                {
                    "pattern": "autoconfig.example.com",
                    "custom_domain": True,
                },
                {
                    "pattern": "autodiscover.example.com",
                    "custom_domain": True,
                },
                {
                    "pattern": "mta-sts.example.com",
                    "custom_domain": True,
                },
            ],
        )
        patterns = " ".join(str(route["pattern"]) for route in routes)
        self.assertNotIn("dns-txt.txt", patterns)
        self.assertNotIn("example.com/.well-known", patterns)

    def test_disabled_mta_has_no_sts_route(self):
        cfg = collect(
            {
                "邮箱域名": "example.com",
                "启用 MTA-STS": "n",
            }
        )
        patterns = [route["pattern"] for route in scaffold.build_routes(cfg)]
        self.assertNotIn("mta-sts.example.com", patterns)

    def test_render_wrangler(self):
        cfg = self.make_config()
        text = scaffold.render_wrangler(
            cfg, {"workers_dev": False, "vars": {"FOO": "bar"}}
        )
        data = json.loads(text)
        self.assertEqual(data["name"], "mailconf-example-com")
        self.assertEqual(data["main"], "src/index.js")
        self.assertEqual(data["compatibility_date"], "2026-12-08")
        self.assertFalse(data["workers_dev"])
        self.assertEqual(data["vars"], {"FOO": "bar"})
        self.assertEqual(data["routes"], scaffold.build_routes(cfg))

    def test_render_dev_vars_imap(self):
        cfg = self.make_config()
        text = scaffold.render_dev_vars(cfg)
        self.assertIn("MAIL_DOMAIN=example.com", text)
        self.assertIn("MAIL_IMAP_HOST=imap.example.com", text)
        self.assertIn("MAIL_SMTP_HOST=smtp.example.com", text)
        self.assertIn("MAIL_MTA_STS_ENABLED=true", text)
        self.assertIn("MAIL_MX=mx1.example.com", text)
        self.assertNotIn("MAIL_POP3_HOST", text)

    def test_render_dev_vars_both(self):
        cfg = collect(
            {
                "邮箱域名": "example.com",
                "接收协议": "both",
                "MX 主机": "mx1.example.com",
            }
        )
        text = scaffold.render_dev_vars(cfg)
        self.assertIn("MAIL_IMAP_HOST=imap.example.com", text)
        self.assertIn("MAIL_POP3_HOST=pop3.example.com", text)

    def test_render_dev_vars_disabled_mta(self):
        cfg = collect({"邮箱域名": "example.com", "启用 MTA-STS": "n"})
        text = scaffold.render_dev_vars(cfg)
        self.assertIn("MAIL_MTA_STS_ENABLED=false", text)
        self.assertNotIn("MAIL_MX=", text)
        self.assertNotIn("MAIL_MTA_STS_MODE=", text)

    def test_render_secret_json(self):
        cfg = self.make_config()
        data = json.loads(scaffold.render_secret_json(cfg))
        self.assertEqual(data["MAIL_DOMAIN"], "example.com")
        self.assertEqual(data["MAIL_IMAP_PORT"], 993)
        self.assertIs(data["MAIL_MTA_STS_ENABLED"], True)
        self.assertEqual(data["MAIL_MX"], "mx1.example.com")
        self.assertIs(data["MAIL_ALLOW_ANY_HOST"], False)
        self.assertNotIn("MAIL_POP3_HOST", data)

    def test_render_secret_json_disabled_mta(self):
        cfg = collect({"邮箱域名": "example.com", "启用 MTA-STS": "n"})
        data = json.loads(scaffold.render_secret_json(cfg))
        self.assertIs(data["MAIL_MTA_STS_ENABLED"], False)
        self.assertNotIn("MAIL_MX", data)

    def test_render_secret_json_optional_fields(self):
        cfg = collect(
            {
                "邮箱域名": "example.com",
                "接收协议": "both",
                "MX 主机": "mx1.example.com",
                "TLS-RPT": "tls@example.com",
                "Autodiscover": "user@example.com",
            }
        )
        data = json.loads(scaffold.render_secret_json(cfg))
        self.assertEqual(data["MAIL_POP3_HOST"], "pop3.example.com")
        self.assertEqual(data["MAIL_TLSRPT"], "tls@example.com")
        self.assertEqual(data["MAIL_AUTODISCOVER_EMAIL"], "user@example.com")


class FileTests(unittest.TestCase):
    def test_load_defaults_ignores_existing_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            dev_vars = Path(tmp) / ".dev.vars"
            dev_vars.write_text("MAIL_DOMAIN=lskinst.com\n", encoding="utf-8")
            wrangler = Path(tmp) / "wrangler.jsonc"
            wrangler.write_text('{"name": "old"}', encoding="utf-8")

            existing, base = scaffold.load_defaults(False, dev_vars, wrangler)
            self.assertEqual(existing, {})
            self.assertEqual(base, {})

            existing, base = scaffold.load_defaults(True, dev_vars, wrangler)
            self.assertEqual(existing["MAIL_DOMAIN"], "lskinst.com")
            self.assertEqual(base["name"], "old")

    def test_load_env_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".dev.vars"
            path.write_text(
                "\n".join(
                    [
                        "# comment",
                        "MAIL_DOMAIN=example.com",
                        'MAIL_DISPLAY_NAME="Example Mail"',
                        "export MAIL_MTA_STS_ENABLED=false",
                        "IGNORED_LINE",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            env = scaffold.load_env_file(path)
            self.assertEqual(env["MAIL_DOMAIN"], "example.com")
            self.assertEqual(env["MAIL_DISPLAY_NAME"], "Example Mail")
            self.assertEqual(env["MAIL_MTA_STS_ENABLED"], "false")

    def test_load_wrangler_jsonc(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wrangler.jsonc"
            path.write_text(
                '{\n  // comment\n  "name": "mailconf",\n'
                '  "compatibility_date": "2025-01-01",\n'
                '  "routes": [],\n}\n',
                encoding="utf-8",
            )
            data = scaffold.load_wrangler(path)
            self.assertEqual(data["name"], "mailconf")
            self.assertEqual(data["compatibility_date"], "2025-01-01")

    def test_write_generated(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "out.json"
            output: list[str] = []
            written = scaffold.write_generated(
                path,
                "first\n",
                force=False,
                dry_run=False,
                input_fn=lambda _: "n",
                print_fn=output.append,
            )
            self.assertTrue(written)
            self.assertEqual(path.read_text(encoding="utf-8"), "first\n")

            written = scaffold.write_generated(
                path,
                "second\n",
                force=False,
                dry_run=False,
                input_fn=lambda _: "n",
                print_fn=output.append,
            )
            self.assertFalse(written)
            self.assertEqual(path.read_text(encoding="utf-8"), "first\n")

            written = scaffold.write_generated(
                path,
                "third\n",
                force=True,
                dry_run=False,
                input_fn=lambda _: "n",
                print_fn=output.append,
            )
            self.assertTrue(written)
            self.assertEqual(path.read_text(encoding="utf-8"), "third\n")

    def test_dry_run_does_not_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "out.json"
            written = scaffold.write_generated(
                path,
                "content\n",
                force=True,
                dry_run=True,
                input_fn=lambda _: "",
                print_fn=lambda _: None,
            )
            self.assertFalse(written)
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
