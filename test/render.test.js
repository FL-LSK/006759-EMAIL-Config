import test from "node:test";
import assert from "node:assert/strict";

import { loadConfig } from "../src/config.js";
import {
  buildFiles,
  policyId,
  renderAutoconfig,
  renderAutodiscover,
  renderDnsTxt,
  renderMtaSts,
} from "../src/render.js";

const BASE = { MAIL_DOMAIN: "example.com", MAIL_MX: "mx1.example.com" };
const make = (extra = {}) => loadConfig({ ...BASE, ...extra });

test("autoconfig 基本内容并转义 XML", () => {
  const xml = renderAutoconfig(
    make({ MAIL_DISPLAY_NAME: '<Example & "Mail">' }),
  );
  assert.ok(xml.startsWith('<?xml version="1.0" encoding="UTF-8"?>\n'));
  assert.ok(xml.includes("<clientConfig version=\"1.1\">"));
  assert.ok(
    xml.includes(
      '<displayName>&lt;Example &amp; "Mail"&gt;</displayName>',
    ),
  );
  assert.ok(xml.includes("<hostname>imap.example.com</hostname>"));
  assert.ok(xml.includes("<port>993</port>"));
  assert.ok(xml.includes("<socketType>SSL</socketType>"));
  assert.ok(xml.includes("<socketType>STARTTLS</socketType>"));
  assert.ok(xml.endsWith("</clientConfig>\n"));
});

test("autoconfig 支持 both 生成两个 incomingServer", () => {
  const xml = renderAutoconfig(make({ MAIL_INCOMING: "both" }));
  assert.equal((xml.match(/<incomingServer /g) || []).length, 2);
  assert.ok(xml.includes('<incomingServer type="imap">'));
  assert.ok(xml.includes('<incomingServer type="pop3">'));
});

test("autodiscover 的加密方式映射", () => {
  const xml = renderAutodiscover(make());
  assert.ok(xml.includes("<Type>IMAP</Type>"));
  assert.ok(xml.includes("<Type>SMTP</Type>"));
  assert.ok(xml.includes("<Encryption>SSL</Encryption>"));
  assert.ok(xml.includes("<SSL>on</SSL>"));
  assert.ok(xml.includes("<Encryption>TLS</Encryption>"));
  assert.ok(xml.includes("<SSL>off</SSL>"));
  assert.ok(xml.includes("<AuthRequired>on</AuthRequired>"));
});

test("autodiscover 的 plain 和 none 映射", () => {
  const xml = renderAutodiscover(
    make({ MAIL_SMTP_SOCKET: "plain", MAIL_AUTH: "none" }),
  );
  assert.ok(xml.includes("<Encryption>None</Encryption>"));
  assert.equal((xml.match(/<AuthRequired>off<\/AuthRequired>/g) || []).length, 2);
});

test("autodiscover 只在配置了固定邮箱时写 LoginName", () => {
  assert.ok(
    renderAutodiscover(make({ MAIL_AUTODISCOVER_EMAIL: "user@example.com" })).includes(
      "<LoginName>user@example.com</LoginName>",
    ),
  );
  assert.ok(!renderAutodiscover(make()).includes("<LoginName>"));
});

test("autodiscover 只为 SMTP 写 UsePOPAuth / SMTPLast", () => {
  const xml = renderAutodiscover(make());
  assert.equal((xml.match(/<UsePOPAuth>off<\/UsePOPAuth>/g) || []).length, 1);
  assert.equal((xml.match(/<SMTPLast>off<\/SMTPLast>/g) || []).length, 1);
});

test("MTA-STS 策略使用 CRLF 换行", () => {
  const policy = renderMtaSts(make());
  assert.equal(
    policy,
    "version: STSv1\r\nmode: testing\r\nmx: mx1.example.com\r\nmax_age: 86400\r\n",
  );
});

test("未启用 MTA-STS 时拒绝渲染策略", () => {
  const cfg = make({ MAIL_MTA_STS_ENABLED: "false" });
  assert.throws(() => renderMtaSts(cfg));
});

test("policy id 与旧版 Python 实现一致", async () => {
  const id = await policyId(make());
  assert.equal(id, "3805182a3ca0360c");
  assert.equal(await policyId(make()), id);
});

test("policy id 随策略内容变化", async () => {
  const testing = await policyId(make());
  const enforce = await policyId(make({ MAIL_MTA_STS_MODE: "enforce" }));
  const longer = await policyId(make({ MAIL_MTA_STS_MAX_AGE: "999" }));
  assert.notEqual(testing, enforce);
  assert.notEqual(testing, longer);
});

test("显式 policy id 优先", async () => {
  assert.equal(await policyId(make({ MAIL_MTA_STS_ID: "v123" })), "v123");
});

test("DNS TXT 记录内容", async () => {
  const cfg = make({ MAIL_TLSRPT: "tlsrpt@example.com" });
  const id = await policyId(cfg);
  assert.equal(
    await renderDnsTxt(cfg),
    [
      "; example.com 的 MTA-STS / TLS-RPT TXT 记录",
      `_mta-sts.example.com. 300 IN TXT "v=STSv1; id=${id}"`,
      '_smtp._tls.example.com. 300 IN TXT "v=TLSRPTv1; rua=mailto:tlsrpt@example.com"',
      "",
    ].join("\n"),
  );
});

test("只有 TLS-RPT 时也生成 TXT 文件", async () => {
  const cfg = make({
    MAIL_MTA_STS_ENABLED: "false",
    MAIL_TLSRPT: "tlsrpt@example.com",
  });
  const dns = await renderDnsTxt(cfg);
  assert.ok(!dns.includes("_mta-sts."));
  assert.ok(dns.includes("_smtp._tls.example.com."));
});

test("buildFiles 生成全部标准路径", async () => {
  const files = await buildFiles(make());
  assert.deepEqual(Object.keys(files).sort(), [
    "dns-txt.txt",
    "webroot/.well-known/autoconfig/mail/config-v1.1.xml",
    "webroot/.well-known/mta-sts.txt",
    "webroot/autodiscover/autodiscover.xml",
    "webroot/mail/config-v1.1.xml",
  ]);
  assert.ok(files["webroot/.well-known/mta-sts.txt"].includes("\r\n"));
});

test("关闭 MTA-STS 且未配置 TLS-RPT 时不生成 MTA 相关文件", async () => {
  const files = await buildFiles(make({ MAIL_MTA_STS_ENABLED: "false" }));
  assert.deepEqual(Object.keys(files).sort(), [
    "webroot/.well-known/autoconfig/mail/config-v1.1.xml",
    "webroot/autodiscover/autodiscover.xml",
    "webroot/mail/config-v1.1.xml",
  ]);
});
