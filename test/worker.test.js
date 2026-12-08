import test from "node:test";
import assert from "node:assert/strict";

import worker from "../src/index.js";

const BASE = { MAIL_DOMAIN: "example.com", MAIL_MX: "mx1.example.com" };

function call(url, init = {}, env = BASE) {
  return worker.fetch(new Request(url, init), env);
}

function request(url, method = "GET") {
  return call(url, { method });
}

test("autoconfig 子域返回 Thunderbird 配置", async () => {
  const res = await request(
    "https://autoconfig.example.com/mail/config-v1.1.xml",
  );
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("content-type"), "text/xml; charset=utf-8");
  assert.equal(res.headers.get("cache-control"), "public, max-age=300");
  assert.equal(res.headers.get("x-content-type-options"), "nosniff");
  const body = await res.text();
  assert.ok(body.includes('<clientConfig version="1.1">'));
  assert.ok(body.includes("<hostname>imap.example.com</hostname>"));
});

test("主域的 .well-known 路径也返回 autoconfig", async () => {
  const res = await request(
    "https://example.com/.well-known/autoconfig/mail/config-v1.1.xml",
  );
  assert.equal(res.status, 200);
  assert.ok((await res.text()).includes("<emailProvider"));
});

test("autodiscover 支持 GET、POST 和大小写变体", async () => {
  const urls = [
    "https://autodiscover.example.com/autodiscover/autodiscover.xml",
    "https://autodiscover.example.com/Autodiscover/Autodiscover.xml",
    "https://example.com/autodiscover/autodiscover.xml",
  ];
  for (const url of urls) {
    const res = await request(url);
    assert.equal(res.status, 200, url);
    assert.ok((await res.text()).includes("<Autodiscover"));
  }

  const posted = await call(
    "https://autodiscover.example.com/autodiscover/autodiscover.xml",
    {
      method: "POST",
      headers: { "Content-Type": "text/xml" },
      body: "<Autodiscover><Request /></Autodiscover>",
    },
  );
  assert.equal(posted.status, 200);
  assert.ok((await posted.text()).includes("<Action>settings</Action>"));
});

test("mta-sts 子域返回使用 CRLF 的策略", async () => {
  const res = await request(
    "https://mta-sts.example.com/.well-known/mta-sts.txt",
  );
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("content-type"), "text/plain; charset=us-ascii");
  const body = await res.text();
  assert.ok(body.endsWith("\r\n"));
  assert.ok(body.includes("mode: testing\r\n"));
});

test("dns-txt 和根路径已移除", async () => {
  const withTlsRpt = { ...BASE, MAIL_TLSRPT: "tlsrpt@example.com" };
  assert.equal((await request("https://example.com/")).status, 404);
  assert.equal(
    (await call("https://example.com/dns-txt.txt", {}, withTlsRpt)).status,
    404,
  );
  assert.equal(
    (await request("https://autoconfig.example.com/dns-txt.txt")).status,
    404,
  );
});

test("未知路径返回 404", async () => {
  assert.equal(
    (await request("https://example.com/unknown")).status,
    404,
  );
  assert.equal(
    (await request("https://example.com/.well-known/other.txt")).status,
    404,
  );
});

test("未绑定的 Host 被拒绝", async () => {
  const res = await request("https://evil.example.net/mail/config-v1.1.xml");
  assert.equal(res.status, 404);
  assert.equal(await res.text(), "not found\n");
});

test("localhost 和 workers.dev 预览地址可用", async () => {
  assert.equal(
    (await request("http://localhost:8787/mail/config-v1.1.xml")).status,
    200,
  );
  assert.equal(
    (
      await request(
        "https://mailconf.someone.workers.dev/mail/config-v1.1.xml",
      )
    ).status,
    200,
  );
});

test("MAIL_EXTRA_HOSTS 和 MAIL_ALLOW_ANY_HOST", async () => {
  const extra = { ...BASE, MAIL_EXTRA_HOSTS: "mail.example.com" };
  assert.equal(
    (
      await call("https://mail.example.com/mail/config-v1.1.xml", {}, extra)
    ).status,
    200,
  );
  const any = { ...BASE, MAIL_ALLOW_ANY_HOST: "true" };
  assert.equal(
    (
      await call("https://anything.example.net/mail/config-v1.1.xml", {}, any)
    ).status,
    200,
  );
});

test("关闭 MTA-STS 后策略返回 404", async () => {
  const off = { MAIL_DOMAIN: "example.com", MAIL_MTA_STS_ENABLED: "false" };
  assert.equal(
    (await call("https://mta-sts.example.com/.well-known/mta-sts.txt", {}, off))
      .status,
    404,
  );
});

test("不支持的方法返回 405 和 Allow", async () => {
  const put = await request(
    "https://example.com/mail/config-v1.1.xml",
    "PUT",
  );
  assert.equal(put.status, 405);
  assert.equal(put.headers.get("allow"), "GET, HEAD");

  const autodiscoverPut = await request(
    "https://autodiscover.example.com/autodiscover/autodiscover.xml",
    "PUT",
  );
  assert.equal(autodiscoverPut.status, 405);
  assert.equal(autodiscoverPut.headers.get("allow"), "GET, HEAD, POST");
});

test("HEAD 返回相同头部但没有正文", async () => {
  const res = await request("https://example.com/mail/config-v1.1.xml", "HEAD");
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("content-type"), "text/xml; charset=utf-8");
  assert.equal(await res.text(), "");
});

test("MAILCONF_CONFIG JSON Secret 提供 Worker 配置", async () => {
  const env = {
    MAILCONF_CONFIG: JSON.stringify({
      MAIL_DOMAIN: "example.com",
      MAIL_MX: "mx1.example.com",
      MAIL_IMAP_HOST: "imap.mail.example",
      MAIL_SMTP_HOST: "smtp.mail.example",
    }),
  };
  const res = await call(
    "https://autoconfig.example.com/mail/config-v1.1.xml",
    {},
    env,
  );
  assert.equal(res.status, 200);
  const body = await res.text();
  assert.ok(body.includes("<hostname>imap.mail.example</hostname>"));
});

test("配置缺失时返回 500 并记录日志", async () => {
  const original = console.error;
  const logs = [];
  console.error = (...args) => logs.push(args.join(" "));
  try {
    const res = await call("https://example.com/mail/config-v1.1.xml", {}, {});
    assert.equal(res.status, 500);
    assert.equal(await res.text(), "mailconf: 配置错误\n");
    assert.ok(logs.some((line) => line.includes("配置错误")));
  } finally {
    console.error = original;
  }
});
