#!/usr/bin/env python3
"""Tests for mailconf.py.  Run with: python3 -m unittest -v"""

from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree

import mailconf


def make_args(*extra: str):
    return mailconf.build_parser().parse_args(
        ["--domain", "example.com", "--mx", "mx1.example.com", *extra]
    )


def make_cfg(*extra: str) -> mailconf.Config:
    return mailconf.build_config(make_args(*extra))


class ValidationTests(unittest.TestCase):
    def test_defaults(self):
        cfg = make_cfg()
        self.assertEqual(cfg.domain, "example.com")
        self.assertEqual(cfg.display_name, "example.com")
        self.assertEqual(cfg.imap.port, 993)
        self.assertEqual(cfg.imap.socket, "SSL")
        self.assertEqual(cfg.smtp.port, 587)
        self.assertEqual(cfg.smtp.socket, "STARTTLS")
        self.assertEqual(cfg.mode, "testing")
        self.assertEqual(cfg.max_age, 86400)

    def test_no_mta_sts_needs_no_mx(self):
        args = mailconf.build_parser().parse_args(["--domain", "example.com", "--no-mta-sts"])
        cfg = mailconf.build_config(args)
        self.assertIsNone(cfg.mode)
        self.assertEqual(cfg.mx, ())

    def test_mta_sts_requires_mx(self):
        args = mailconf.build_parser().parse_args(["--domain", "example.com"])
        with self.assertRaises(mailconf.MailconfError):
            mailconf.build_config(args)

    def test_enforce_default_max_age(self):
        cfg = make_cfg("--mta-sts-mode", "enforce")
        self.assertEqual(cfg.max_age, 604800)

    def test_both_incoming(self):
        cfg = make_cfg("--incoming", "both")
        self.assertEqual([s.kind for s in cfg.servers], ["imap", "pop3"])
        self.assertEqual(cfg.pop3.port, 995)

    def test_multiple_mx_can_be_comma_separated(self):
        cfg = make_cfg("--mx", "mx2.example.com,mx3.example.com")
        self.assertEqual(
            cfg.mx,
            ("mx1.example.com", "mx2.example.com", "mx3.example.com"),
        )

    def test_multiple_mx_can_use_repeated_options(self):
        cfg = make_cfg("--mx", "mx2.example.com", "--mx", "mx3.example.com")
        self.assertEqual(
            cfg.mx,
            ("mx1.example.com", "mx2.example.com", "mx3.example.com"),
        )

    def test_custom_ports_and_plain_auth(self):
        cfg = make_cfg(
            "--smtp-socket", "plain",
            "--smtp-port", "2525",
            "--auth", "none",
        )
        self.assertEqual(cfg.smtp.port, 2525)
        self.assertEqual(cfg.smtp.socket, "plain")
        self.assertEqual(cfg.smtp.auth, "none")

    def test_socket_choice_is_case_insensitive(self):
        cfg = make_cfg("--imap-socket", "starttls")
        self.assertEqual(cfg.imap.socket, "STARTTLS")
        self.assertEqual(cfg.imap.port, 143)

    def test_invalid_domain(self):
        with self.assertRaises(mailconf.MailconfError):
            mailconf.build_config(
                mailconf.build_parser().parse_args(["--domain", "bad", "--no-mta-sts"])
            )

    def test_invalid_port(self):
        with self.assertRaises(mailconf.MailconfError):
            make_cfg("--imap-port", "70000")

    def test_email_must_match_domain(self):
        with self.assertRaises(mailconf.MailconfError):
            make_cfg("--email", "user@other.example")

    def test_idn_domain(self):
        args = mailconf.build_parser().parse_args(["--domain", "bücher.example", "--no-mta-sts"])
        cfg = mailconf.build_config(args)
        self.assertEqual(cfg.domain, "xn--bcher-kva.example")

    def test_explicit_policy_id(self):
        cfg = make_cfg("--mta-sts-id", "v123")
        self.assertEqual(cfg.policy_id, "v123")


class RenderTests(unittest.TestCase):
    def test_autoconfig(self):
        cfg = make_cfg("--display-name", '<Example & "Mail">')
        root = ElementTree.fromstring(mailconf.render_autoconfig(cfg))
        self.assertEqual(root.tag, "clientConfig")
        self.assertEqual(root.findtext(".//displayName"), '<Example & "Mail">')
        incoming = root.find(".//incomingServer")
        self.assertEqual(incoming.findtext("hostname"), "imap.example.com")
        self.assertEqual(incoming.findtext("port"), "993")
        self.assertEqual(incoming.findtext("socketType"), "SSL")
        self.assertEqual(root.find(".//outgoingServer/socketType").text, "STARTTLS")

    def test_autodiscover_encryption(self):
        cfg = make_cfg()
        root = ElementTree.fromstring(mailconf.render_autodiscover(cfg))
        ns = {"a": "http://schemas.microsoft.com/exchange/autodiscover/outlook/responseschema/2006a"}
        protocols = root.findall(".//a:Protocol", ns)
        imap, smtp = protocols
        self.assertEqual(imap.findtext("a:Encryption", namespaces=ns), "SSL")
        self.assertEqual(imap.findtext("a:SSL", namespaces=ns), "on")
        self.assertEqual(smtp.findtext("a:Encryption", namespaces=ns), "TLS")
        self.assertEqual(smtp.findtext("a:SSL", namespaces=ns), "off")

    def test_autodiscover_plain(self):
        cfg = make_cfg("--smtp-socket", "plain", "--auth", "none")
        root = ElementTree.fromstring(mailconf.render_autodiscover(cfg))
        ns = {"a": "http://schemas.microsoft.com/exchange/autodiscover/outlook/responseschema/2006a"}
        smtp = root.findall(".//a:Protocol", ns)[1]
        self.assertEqual(smtp.findtext("a:Encryption", namespaces=ns), "None")
        self.assertEqual(smtp.findtext("a:AuthRequired", namespaces=ns), "off")

    def test_autodiscover_login_name(self):
        cfg = make_cfg("--email", "user@example.com")
        root = ElementTree.fromstring(mailconf.render_autodiscover(cfg))
        ns = {"a": "http://schemas.microsoft.com/exchange/autodiscover/outlook/responseschema/2006a"}
        self.assertEqual(
            root.findtext(".//a:Protocol/a:LoginName", namespaces=ns),
            "user@example.com",
        )

    def test_autodiscover_without_login_name(self):
        xml = mailconf.render_autodiscover(make_cfg())
        self.assertNotIn("<LoginName>", xml)
        ElementTree.fromstring(xml)

    def test_mta_sts_policy(self):
        policy = mailconf.render_mta_sts(make_cfg())
        self.assertTrue(policy.endswith("\r\n"))
        self.assertIn("version: STSv1\r\n", policy)
        self.assertIn("mode: testing\r\n", policy)
        self.assertIn("mx: mx1.example.com\r\n", policy)

    def test_policy_id_changes_with_content(self):
        first = mailconf.policy_id(make_cfg())
        second = mailconf.policy_id(make_cfg("--mta-sts-mode", "enforce"))
        self.assertEqual(len(first), 16)
        self.assertNotEqual(first, second)

    def test_dns_txt(self):
        cfg = make_cfg("--tlsrpt", "tlsrpt@example.com")
        dns = mailconf.render_dns_txt(cfg)
        self.assertIn('_mta-sts.example.com. 300 IN TXT "v=STSv1; id=', dns)
        self.assertIn(
            '_smtp._tls.example.com. 300 IN TXT "v=TLSRPTv1; rua=mailto:tlsrpt@example.com"',
            dns,
        )


class OutputTests(unittest.TestCase):
    def test_generate_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            cfg = mailconf.build_config(make_args("-o", str(output)))
            files = mailconf.build_files(cfg)
            mailconf.prepare_output(output, force=False)
            mailconf.write_files(output, files)
            actual = sorted(
                str(p.relative_to(output)) for p in output.rglob("*") if p.is_file()
            )
            self.assertEqual(
                actual,
                [
                    "dns-txt.txt",
                    "webroot/.well-known/autoconfig/mail/config-v1.1.xml",
                    "webroot/.well-known/mta-sts.txt",
                    "webroot/autodiscover/autodiscover.xml",
                    "webroot/mail/config-v1.1.xml",
                ],
            )
            ElementTree.parse(output / "webroot/mail/config-v1.1.xml")
            ElementTree.parse(output / "webroot/autodiscover/autodiscover.xml")
            self.assertIn(
                b"\r\n", (output / "webroot/.well-known/mta-sts.txt").read_bytes()
            )

    def test_no_mta_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            cfg = mailconf.build_config(
                mailconf.build_parser().parse_args(
                    ["--domain", "example.com", "--no-mta-sts", "-o", str(output)]
                )
            )
            files = mailconf.build_files(cfg)
            self.assertNotIn("webroot/.well-known/mta-sts.txt", files)
            self.assertNotIn("dns-txt.txt", files)

    def test_force_replaces_mailconf_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            (output / "webroot").mkdir(parents=True)
            mailconf.prepare_output(output, force=True)
            self.assertEqual(list(output.iterdir()), [])

    def test_force_refuses_unrelated_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            output.mkdir()
            (output / "important.txt").write_text("keep", encoding="utf-8")
            with self.assertRaises(mailconf.MailconfError):
                mailconf.prepare_output(output, force=True)
            self.assertTrue((output / "important.txt").is_file())

    def test_non_empty_output_requires_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            output.mkdir()
            (output / "old.txt").write_text("x", encoding="utf-8")
            with self.assertRaises(mailconf.MailconfError):
                mailconf.prepare_output(output, force=False)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = mailconf.main(
                    ["--domain", "example.com", "--mx", "mx1.example.com", "-o", str(output)]
                )
            self.assertEqual(code, 0)
            self.assertTrue((output / "webroot/mail/config-v1.1.xml").is_file())
            self.assertTrue((output / "webroot/autodiscover/autodiscover.xml").is_file())
            self.assertIn("已生成", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
