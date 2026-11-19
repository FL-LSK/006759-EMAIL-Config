/**
 * 把已校验的配置渲染成各类邮件自动配置文件。
 *
 * XML 由 ./xml.js 的构造器生成，这里只描述节点结构。
 * 纯函数（policyId / renderDnsTxt / buildFiles 为异步，因为使用 Web Crypto）。
 */

import { MailconfError } from "./config.js";
import { element as el, serialize } from "./xml.js";

const AUTOCONFIG_DECLARATION = '<?xml version="1.0" encoding="UTF-8"?>';
const AUTODISCOVER_DECLARATION = '<?xml version="1.0" encoding="utf-8"?>';
const AUTODISCOVER_NS =
  "http://schemas.microsoft.com/exchange/autodiscover/responseschema/2006";
const AUTODISCOVER_RESPONSE_NS =
  "http://schemas.microsoft.com/exchange/autodiscover/outlook/responseschema/2006a";

function serverElement(tag, server) {
  return el(tag, { type: server.kind }, [
    el("hostname", {}, server.host),
    el("port", {}, server.port),
    el("socketType", {}, server.socket),
    el("username", {}, server.username),
    el("authentication", {}, server.auth),
  ]);
}

/**
 * 构造 Thunderbird autoconfig 的节点树。
 * @param {import("./config.js").MailConfig} cfg
 */
function autoconfigDocument(cfg) {
  return el("clientConfig", { version: "1.1" }, [
    el("emailProvider", { id: cfg.domain }, [
      el("domain", {}, cfg.domain),
      el("displayName", {}, cfg.displayName),
      ...cfg.servers.map((server) => serverElement("incomingServer", server)),
      serverElement("outgoingServer", cfg.smtp),
    ]),
  ]);
}

/**
 * Thunderbird autoconfig (config-v1.1.xml)
 * @param {import("./config.js").MailConfig} cfg
 */
export function renderAutoconfig(cfg) {
  return serialize(autoconfigDocument(cfg), AUTOCONFIG_DECLARATION);
}

function encryption(socket) {
  if (socket === "SSL") return ["on", "SSL"];
  if (socket === "STARTTLS") return ["off", "TLS"];
  return ["off", "None"];
}

function protocolElement(server, email) {
  const [ssl, encryptionName] = encryption(server.socket);
  const children = [
    el("Type", {}, server.kind.toUpperCase()),
    el("Server", {}, server.host),
    el("Port", {}, server.port),
    el("DomainRequired", {}, "off"),
  ];
  if (email) {
    children.push(el("LoginName", {}, email));
  }
  children.push(
    el("SPA", {}, "off"),
    el("SSL", {}, ssl),
    el("Encryption", {}, encryptionName),
    el("AuthRequired", {}, server.auth === "none" ? "off" : "on"),
  );
  if (server.kind === "smtp") {
    children.push(el("UsePOPAuth", {}, "off"), el("SMTPLast", {}, "off"));
  }
  return el("Protocol", {}, children);
}

/**
 * 构造 Outlook Autodiscover 的节点树。
 * @param {import("./config.js").MailConfig} cfg
 */
function autodiscoverDocument(cfg) {
  return el("Autodiscover", { xmlns: AUTODISCOVER_NS }, [
    el("Response", { xmlns: AUTODISCOVER_RESPONSE_NS }, [
      el("Account", {}, [
        el("AccountType", {}, "email"),
        el("Action", {}, "settings"),
        ...[...cfg.servers, cfg.smtp].map((server) =>
          protocolElement(server, cfg.email),
        ),
      ]),
    ]),
  ]);
}

/**
 * Outlook Autodiscover (POX)
 * @param {import("./config.js").MailConfig} cfg
 */
export function renderAutodiscover(cfg) {
  return serialize(autodiscoverDocument(cfg), AUTODISCOVER_DECLARATION);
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
