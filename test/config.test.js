import test from "node:test";
import assert from "node:assert/strict";

import {
  loadConfig,
  MailconfError,
  normalizeEmail,
  normalizeHost,
} from "../src/config.js";

const BASE = { MAIL_DOMAIN: "example.com", MAIL_MX: "mx1.example.com" };
const make = (extra = {}) => loadConfig({ ...BASE, ...extra });

test("默认配置", () => {
  const cfg = make();
  assert.equal(cfg.domain, "example.com");
  assert.equal(cfg.displayName, "example.com");
  assert.equal(cfg.incoming, "imap");
  assert.equal(cfg.imap.host, "imap.example.com");
  assert.equal(cfg.imap.port, 993);
  assert.equal(cfg.imap.socket, "SSL");
  assert.equal(cfg.smtp.host, "smtp.example.com");
  assert.equal(cfg.smtp.port, 587);
  assert.equal(cfg.smtp.socket, "STARTTLS");
  assert.equal(cfg.smtp.username, "%EMAILADDRESS%");
  assert.equal(cfg.smtp.auth, "password-cleartext");
  assert.equal(cfg.mode, "testing");
  assert.equal(cfg.maxAge, 86400);
  assert.deepEqual(cfg.mx, ["mx1.example.com"]);
  assert.equal(cfg.email, null);
  assert.equal(cfg.tlsrpt, null);
  assert.deepEqual(cfg.servers.map((server) => server.kind), ["imap"]);
});

test("关闭 MTA-STS 时不需要 MX", () => {
  const cfg = loadConfig({
    MAIL_DOMAIN: "example.com",
    MAIL_MTA_STS_ENABLED: "false",
  });
  assert.equal(cfg.mode, null);
  assert.deepEqual(cfg.mx, []);
  assert.equal(cfg.maxAge, 0);
});

test("启用 MTA-STS 时必须提供 MX", () => {
  assert.throws(
    () => loadConfig({ MAIL_DOMAIN: "example.com" }),
    MailconfError,
  );
});

test("enforce 模式默认 max_age 为 604800", () => {
  const cfg = make({ MAIL_MTA_STS_MODE: "enforce" });
  assert.equal(cfg.mode, "enforce");
  assert.equal(cfg.maxAge, 604800);
});

test("both 同时生成 IMAP 和 POP3", () => {
  const cfg = make({ MAIL_INCOMING: "both" });
  assert.deepEqual(
    cfg.servers.map((server) => server.kind),
    ["imap", "pop3"],
  );
  assert.equal(cfg.pop3.port, 995);
  assert.equal(cfg.pop3.socket, "SSL");
});

test("多个 MX 可以用逗号分隔并去重", () => {
  const cfg = make({
    MAIL_MX: " mx1.example.com, mx2.example.com，mx3.example.com , mx1.example.com ",
  });
  assert.deepEqual(cfg.mx, [
    "mx1.example.com",
    "mx2.example.com",
    "mx3.example.com",
  ]);
});

test("自定义端口和 plain 认证", () => {
  const cfg = make({
    MAIL_SMTP_SOCKET: "plain",
    MAIL_SMTP_PORT: "2525",
    MAIL_AUTH: "none",
  });
  assert.equal(cfg.smtp.port, 2525);
  assert.equal(cfg.smtp.socket, "plain");
  assert.equal(cfg.smtp.auth, "none");
});

test("加密方式大小写不敏感且支持别名", () => {
  assert.equal(make({ MAIL_IMAP_SOCKET: "starttls" }).imap.socket, "STARTTLS");
  assert.equal(make({ MAIL_IMAP_SOCKET: "TLS" }).imap.socket, "SSL");
  assert.equal(make({ MAIL_SMTP_SOCKET: "PLAIN" }).smtp.socket, "plain");
  assert.throws(() => make({ MAIL_SMTP_SOCKET: "ssl3" }), MailconfError);
});

test("未指定端口时按加密方式选择默认端口", () => {
  assert.equal(make({ MAIL_IMAP_SOCKET: "STARTTLS" }).imap.port, 143);
  assert.equal(make({ MAIL_IMAP_SOCKET: "plain" }).imap.port, 143);
  assert.equal(make({ MAIL_SMTP_SOCKET: "SSL" }).smtp.port, 465);
  assert.equal(make({ MAIL_SMTP_SOCKET: "plain" }).smtp.port, 25);
  const pop3 = make({ MAIL_INCOMING: "pop3", MAIL_POP3_SOCKET: "plain" });
  assert.equal(pop3.pop3.port, 110);
});

test("认证方式大小写不敏感", () => {
  assert.equal(make({ MAIL_AUTH: "OAUTH2" }).smtp.auth, "OAuth2");
  assert.throws(() => make({ MAIL_AUTH: "magic" }), MailconfError);
});

test("域名和主机名校验", () => {
  assert.equal(normalizeHost("Example.COM."), "example.com");
  assert.equal(normalizeHost("例子.测试"), "xn--fsqu00a.xn--0zwm56d");
  assert.throws(() => normalizeHost("bad"), MailconfError);
  assert.throws(() => normalizeHost("-bad.com"), MailconfError);
  assert.throws(() => normalizeHost("bad..com"), MailconfError);
  assert.throws(() => normalizeHost("bad_domain.com"), MailconfError);
  assert.throws(() => normalizeHost("foo:25"), MailconfError);
  assert.throws(() => normalizeHost("foo/bar"), MailconfError);
  assert.throws(() => normalizeHost("foo@bar.com"), MailconfError);
  assert.throws(() => normalizeHost(""), MailconfError);
});

test("IDN 域名会转换为 punycode", () => {
  const cfg = loadConfig({
    MAIL_DOMAIN: "bücher.example",
    MAIL_MTA_STS_ENABLED: "false",
  });
  assert.equal(cfg.domain, "xn--bcher-kva.example");
  assert.equal(cfg.imap.host, "imap.xn--bcher-kva.example");
});

test("端口必须在 1..65535", () => {
  assert.throws(() => make({ MAIL_IMAP_PORT: "0" }), MailconfError);
  assert.throws(() => make({ MAIL_IMAP_PORT: "70000" }), MailconfError);
  assert.throws(() => make({ MAIL_IMAP_PORT: "abc" }), MailconfError);
  assert.equal(make({ MAIL_IMAP_PORT: "143" }).imap.port, 143);
});

test("max_age 必须在 1..31557600", () => {
  assert.throws(() => make({ MAIL_MTA_STS_MAX_AGE: "0" }), MailconfError);
  assert.throws(
    () => make({ MAIL_MTA_STS_MAX_AGE: "31557601" }),
    MailconfError,
  );
  assert.equal(make({ MAIL_MTA_STS_MAX_AGE: "120" }).maxAge, 120);
});

test("MTA-STS 模式校验", () => {
  assert.throws(() => make({ MAIL_MTA_STS_MODE: "on" }), MailconfError);
  assert.equal(make({ MAIL_MTA_STS_MODE: "none" }).mode, "none");
});

test("MTA-STS 开关只接受布尔值", () => {
  assert.throws(
    () => make({ MAIL_MTA_STS_ENABLED: "maybe" }),
    MailconfError,
  );
  assert.equal(
    make({ MAIL_MTA_STS_ENABLED: "no" }).mode,
    null,
  );
});

test("Autodiscover 固定登录名必须属于邮箱域名", () => {
  assert.equal(
    make({ MAIL_AUTODISCOVER_EMAIL: "user@example.com" }).email,
    "user@example.com",
  );
  assert.throws(
    () => make({ MAIL_AUTODISCOVER_EMAIL: "user@other.example" }),
    MailconfError,
  );
  assert.throws(
    () => make({ MAIL_AUTODISCOVER_EMAIL: "not-an-email" }),
    MailconfError,
  );
});

test("邮箱地址的域名支持 IDN", () => {
  assert.equal(
    normalizeEmail("user@bücher.example"),
    "user@xn--bcher-kva.example",
  );
});

test("TLS-RPT 地址校验", () => {
  assert.equal(
    make({ MAIL_TLSRPT: "tlsrpt@example.com" }).tlsrpt,
    "tlsrpt@example.com",
  );
  assert.throws(() => make({ MAIL_TLSRPT: "tlsrpt" }), MailconfError);
});

test("显示名和登录名模板", () => {
  const cfg = make({
    MAIL_DISPLAY_NAME: " Example Mail ",
    MAIL_USERNAME: "%EMAILLOCALPART%",
  });
  assert.equal(cfg.displayName, "Example Mail");
  assert.equal(cfg.imap.username, "%EMAILLOCALPART%");
  assert.equal(cfg.smtp.username, "%EMAILLOCALPART%");
});

test("显式 MTA-STS id", () => {
  assert.equal(make({ MAIL_MTA_STS_ID: "v123" }).policyId, "v123");
  assert.throws(() => make({ MAIL_MTA_STS_ID: "bad-id" }), MailconfError);
  assert.throws(
    () => make({ MAIL_MTA_STS_ID: "a".repeat(33) }),
    MailconfError,
  );
});

test("incoming 选项校验", () => {
  assert.throws(() => make({ MAIL_INCOMING: "exchange" }), MailconfError);
});

test("额外允许的主机名", () => {
  const cfg = make({
    MAIL_EXTRA_HOSTS: " mail.example.com, autoconfig.example.com ",
  });
  assert.deepEqual(cfg.extraHosts, ["mail.example.com", "autoconfig.example.com"]);
  assert.throws(() => make({ MAIL_EXTRA_HOSTS: "bad" }), MailconfError);
});

test("MAIL_ALLOW_ANY_HOST 校验", () => {
  assert.equal(make({ MAIL_ALLOW_ANY_HOST: "true" }).allowAnyHost, true);
  assert.equal(make().allowAnyHost, false);
  assert.throws(
    () => make({ MAIL_ALLOW_ANY_HOST: "sometimes" }),
    MailconfError,
  );
});

test("缺少 MAIL_DOMAIN 时报错", () => {
  assert.throws(() => loadConfig({}), MailconfError);
});

test("MAILCONF_CONFIG JSON Secret 提供完整配置", () => {
  const cfg = loadConfig({
    MAILCONF_CONFIG: JSON.stringify({
      MAIL_DOMAIN: "example.com",
      MAIL_DISPLAY_NAME: "Example Mail",
      MAIL_IMAP_HOST: "imap.mail.example",
      MAIL_SMTP_HOST: "smtp.mail.example",
      MAIL_MX: ["mx1.example.com", "mx2.example.com"],
      MAIL_MTA_STS_MODE: "enforce",
      MAIL_TLSRPT: "tls@example.com",
    }),
  });
  assert.equal(cfg.domain, "example.com");
  assert.equal(cfg.displayName, "Example Mail");
  assert.equal(cfg.imap.host, "imap.mail.example");
  assert.equal(cfg.smtp.host, "smtp.mail.example");
  assert.deepEqual(cfg.mx, ["mx1.example.com", "mx2.example.com"]);
  assert.equal(cfg.mode, "enforce");
  assert.equal(cfg.maxAge, 604800);
  assert.equal(cfg.tlsrpt, "tls@example.com");
});

test("MAILCONF_CONFIG 优先于单独 MAIL_* 变量", () => {
  const cfg = loadConfig({
    MAIL_DOMAIN: "old.example",
    MAIL_MX: "mx.old.example",
    MAILCONF_CONFIG: JSON.stringify({
      MAIL_DOMAIN: "new.example",
      MAIL_MX: "mx.new.example",
    }),
  });
  assert.equal(cfg.domain, "new.example");
  assert.deepEqual(cfg.mx, ["mx.new.example"]);
});

test("MAILCONF_CONFIG 非法内容会报错", () => {
  assert.throws(() => loadConfig({ MAILCONF_CONFIG: "{" }), MailconfError);
  assert.throws(() => loadConfig({ MAILCONF_CONFIG: "[]" }), MailconfError);
  assert.throws(
    () =>
      loadConfig({
        MAILCONF_CONFIG: JSON.stringify({
          MAIL_DOMAIN: "example.com",
          NESTED: { a: 1 },
        }),
      }),
    MailconfError,
  );
});
