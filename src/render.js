/**
 * 把已校验的配置渲染成各类邮件自动配置文件。
 *
 * 纯函数（policyId / renderDnsTxt / buildFiles 为异步，因为使用 Web Crypto）。
 */

import { MailconfError } from "./config.js";

function xmlText(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function xmlAttr(value) {
  return xmlText(value)
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;")
    .replace(/\t/g, "&#9;")
    .replace(/\n/g, "&#10;")
    .replace(/\r/g, "&#13;");
}

/**
 * Thunderbird autoconfig (config-v1.1.xml)
 * @param {import("./config.js").MailConfig} cfg
 */
export function renderAutoconfig(cfg) {
  const lines = [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<clientConfig version="1.1">',
    `  <emailProvider id="${xmlAttr(cfg.domain)}">`,
    `    <domain>${xmlText(cfg.domain)}</domain>`,
    `    <displayName>${xmlText(cfg.displayName)}</displayName>`,
  ];
  for (const server of cfg.servers) {
    lines.push(
      `    <incomingServer type="${xmlAttr(server.kind)}">`,
      `      <hostname>${xmlText(server.host)}</hostname>`,
      `      <port>${server.port}</port>`,
      `      <socketType>${xmlText(server.socket)}</socketType>`,
      `      <username>${xmlText(server.username)}</username>`,
      `      <authentication>${xmlText(server.auth)}</authentication>`,
      "    </incomingServer>",
    );
  }
  lines.push(
    '    <outgoingServer type="smtp">',
    `      <hostname>${xmlText(cfg.smtp.host)}</hostname>`,
    `      <port>${cfg.smtp.port}</port>`,
    `      <socketType>${xmlText(cfg.smtp.socket)}</socketType>`,
    `      <username>${xmlText(cfg.smtp.username)}</username>`,
    `      <authentication>${xmlText(cfg.smtp.auth)}</authentication>`,
    "    </outgoingServer>",
    "  </emailProvider>",
    "</clientConfig>",
  );
  return lines.join("\n") + "\n";
}

function encryption(socket) {
  if (socket === "SSL") return ["on", "SSL"];
  if (socket === "STARTTLS") return ["off", "TLS"];
  return ["off", "None"];
}

function protocol(server, email) {
  const [ssl, encryptionName] = encryption(server.socket);
  const lines = [
    "      <Protocol>",
    `        <Type>${xmlText(server.kind.toUpperCase())}</Type>`,
    `        <Server>${xmlText(server.host)}</Server>`,
    `        <Port>${server.port}</Port>`,
    "        <DomainRequired>off</DomainRequired>",
  ];
  if (email) {
    lines.push(`        <LoginName>${xmlText(email)}</LoginName>`);
  }
  lines.push(
    "        <SPA>off</SPA>",
    `        <SSL>${ssl}</SSL>`,
    `        <Encryption>${encryptionName}</Encryption>`,
    `        <AuthRequired>${server.auth === "none" ? "off" : "on"}</AuthRequired>`,
  );
  if (server.kind === "smtp") {
    lines.push("        <UsePOPAuth>off</UsePOPAuth>", "        <SMTPLast>off</SMTPLast>");
  }
  lines.push("      </Protocol>");
  return lines;
}

/**
 * Outlook Autodiscover (POX)
 * @param {import("./config.js").MailConfig} cfg
 */
export function renderAutodiscover(cfg) {
  const lines = [
    '<?xml version="1.0" encoding="utf-8"?>',
    '<Autodiscover xmlns="http://schemas.microsoft.com/exchange/autodiscover/responseschema/2006">',
    '  <Response xmlns="http://schemas.microsoft.com/exchange/autodiscover/outlook/responseschema/2006a">',
    "    <Account>",
    "      <AccountType>email</AccountType>",
    "      <Action>settings</Action>",
  ];
  for (const server of [...cfg.servers, cfg.smtp]) {
    lines.push(...protocol(server, cfg.email));
  }
  lines.push("    </Account>", "  </Response>", "</Autodiscover>");
  return lines.join("\n") + "\n";
}

/**
 * MTA-STS 策略正文（CRLF 换行，符合 RFC 8461）。
 * @param {import("./config.js").MailConfig} cfg
 */
export function renderMtaSts(cfg) {
  if (!cfg.mode) throw new MailconfError("MTA-STS 未启用");
  const lines = ["version: STSv1", `mode: ${cfg.mode}`];
  lines.push(...cfg.mx.map((host) => `mx: ${host}`));
  lines.push(`max_age: ${cfg.maxAge}`);
  return lines.join("\r\n") + "\r\n";
}

function toHex(bytes) {
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

/**
 * MTA-STS TXT 记录的 id：默认取策略内容 SHA-256 的前 16 位十六进制。
 * @param {import("./config.js").MailConfig} cfg
 */
export async function policyId(cfg) {
  if (cfg.policyId) return cfg.policyId;
  const body = [
    "version: STSv1",
    `mode: ${cfg.mode}`,
    ...cfg.mx.map((host) => `mx: ${host}`),
    `max_age: ${cfg.maxAge}`,
  ].join("\n");
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(body));
  return toHex(new Uint8Array(digest)).slice(0, 16);
}

/**
 * 可直接粘贴到 DNS 服务商的 TXT 记录。
 * @param {import("./config.js").MailConfig} cfg
 */
export async function renderDnsTxt(cfg) {
  const lines = [`; ${cfg.domain} 的 MTA-STS / TLS-RPT TXT 记录`];
  if (cfg.mode) {
    lines.push(
      `_mta-sts.${cfg.domain}. 300 IN TXT "v=STSv1; id=${await policyId(cfg)}"`,
    );
  }
  if (cfg.tlsrpt) {
    lines.push(
      `_smtp._tls.${cfg.domain}. 300 IN TXT "v=TLSRPTv1; rua=mailto:${cfg.tlsrpt}"`,
    );
  }
  return lines.join("\n") + "\n";
}

/**
 * 一次性生成全部文件，供本地构建脚本使用。
 * @param {import("./config.js").MailConfig} cfg
 * @returns {Promise<Record<string, string>>}
 */
export async function buildFiles(cfg) {
  const autoconfig = renderAutoconfig(cfg);
  /** @type {Record<string, string>} */
  const files = {
    "webroot/mail/config-v1.1.xml": autoconfig,
    "webroot/.well-known/autoconfig/mail/config-v1.1.xml": autoconfig,
    "webroot/autodiscover/autodiscover.xml": renderAutodiscover(cfg),
  };
  if (cfg.mode) {
    files["webroot/.well-known/mta-sts.txt"] = renderMtaSts(cfg);
  }
  if (cfg.mode || cfg.tlsrpt) {
    files["dns-txt.txt"] = await renderDnsTxt(cfg);
  }
  return files;
}
