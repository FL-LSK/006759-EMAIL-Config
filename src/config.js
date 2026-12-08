/**
 * 从 Worker 环境变量 / Secret 读取并校验 mailconf 参数。
 *
 * 所有配置项都是字符串（Secret 天然是字符串），可选值在代码里给默认值。
 */

export const VERSION = "3.0.0";

export const SOCKETS = ["SSL", "STARTTLS", "plain"];
export const AUTHS = [
  "password-cleartext",
  "password-encrypted",
  "OAuth2",
  "NTLM",
  "GSSAPI",
  "none",
];
export const MODES = ["enforce", "testing", "none"];

const DEFAULT_PORTS = {
  "imap:SSL": 993,
  "imap:STARTTLS": 143,
  "imap:plain": 143,
  "pop3:SSL": 995,
  "pop3:STARTTLS": 110,
  "pop3:plain": 110,
  "smtp:SSL": 465,
  "smtp:STARTTLS": 587,
  "smtp:plain": 25,
};

const LABEL = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;
const LOCAL_PART = /^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+$/;
const POLICY_ID = /^[A-Za-z0-9]{1,32}$/;

export class MailconfError extends Error {
  constructor(message) {
    super(message);
    this.name = "MailconfError";
  }
}

function envString(env, name) {
  const value = env?.[name];
  if (value === undefined || value === null) return "";
  if (Array.isArray(value)) {
    return value.map((item) => String(item)).join(",");
  }
  return String(value).trim();
}

/**
 * 把 MAILCONF_CONFIG 中的 JSON 展开为普通环境变量。
 * JSON 优先于单独设置的 MAIL_* 变量，便于生产环境只维护一个 Secret。
 * @param {Record<string, unknown>} [env]
 * @returns {Record<string, unknown>}
 */
export function resolveEnv(env = {}) {
  const source = env && typeof env === "object" ? env : {};
  const raw = source.MAILCONF_CONFIG;
  if (raw === undefined || raw === null || String(raw).trim() === "") {
    return source;
  }

  let data;
  try {
    data = typeof raw === "string" ? JSON.parse(raw) : raw;
  } catch {
    throw new MailconfError("MAILCONF_CONFIG 不是有效 JSON");
  }
  if (data === null || typeof data !== "object" || Array.isArray(data)) {
    throw new MailconfError("MAILCONF_CONFIG 必须是 JSON 对象");
  }

  const resolved = {};
  for (const [key, value] of Object.entries(source)) {
    if (key !== "MAILCONF_CONFIG") resolved[key] = value;
  }
  for (const [key, value] of Object.entries(data)) {
    if (value !== null && typeof value === "object" && !Array.isArray(value)) {
      throw new MailconfError(
        `MAILCONF_CONFIG.${key} 必须是字符串、数字、布尔值或数组`,
      );
    }
    resolved[key] = value;
  }
  return resolved;
}

function envBool(env, name, fallback) {
  const value = envString(env, name).toLowerCase();
  if (!value) return fallback;
  if (["1", "true", "yes", "on"].includes(value)) return true;
  if (["0", "false", "no", "off"].includes(value)) return false;
  throw new MailconfError(`${name} 必须是 true 或 false`);
}

/**
 * 校验并规范化主机名（支持 IDN，统一转成 punycode 小写形式）。
 * @param {unknown} value
 * @param {string} label
 * @returns {string}
 */
export function normalizeHost(value, label = "主机") {
  const raw = String(value ?? "").trim().replace(/\.+$/, "");
  if (!raw) throw new MailconfError(`${label}不能为空`);
  if (/[\s/:@?#\[\]]/.test(raw)) {
    throw new MailconfError(`${label}不是有效主机名: ${raw}`);
  }

  let host;
  try {
    const url = new URL(`https://${raw}`);
    if (url.port || url.username || url.password) throw new Error("unexpected parts");
    host = url.hostname.toLowerCase();
  } catch {
    throw new MailconfError(`${label}不是有效主机名: ${raw}`);
  }

  const labels = host.split(".");
  if (labels.length < 2 || host.length > 253) {
    throw new MailconfError(`${label}必须是完整域名`);
  }
  for (const part of labels) {
    if (!LABEL.test(part)) {
      throw new MailconfError(`${label}包含无效标签: ${part}`);
    }
  }
  return host;
}

/**
 * 校验并规范化邮箱地址。域名部分支持 IDN。
 * @param {unknown} value
 * @param {string} label
 * @returns {string}
 */
export function normalizeEmail(value, label = "邮箱") {
  const raw = String(value ?? "").trim();
  const at = raw.lastIndexOf("@");
  if (at <= 0 || raw.indexOf("@") !== at) {
    throw new MailconfError(`${label}不是有效邮箱地址: ${raw}`);
  }
  const local = raw.slice(0, at);
  if (!LOCAL_PART.test(local)) {
    throw new MailconfError(`${label}不是有效邮箱地址: ${raw}`);
  }
  const domain = normalizeHost(raw.slice(at + 1), `${label}域名`);
  return `${local}@${domain}`;
}

function normalizeSocket(value) {
  const key = String(value ?? "").trim().toLowerCase();
  const aliases = {
    ssl: "SSL",
    tls: "SSL",
    starttls: "STARTTLS",
    plain: "plain",
  };
  if (!Object.hasOwn(aliases, key)) {
    throw new MailconfError(`加密方式必须是: ${SOCKETS.join(", ")}`);
  }
  return aliases[key];
}

function normalizeAuth(value) {
  const key = String(value ?? "").trim().toLowerCase();
  for (const item of AUTHS) {
    if (item.toLowerCase() === key) return item;
  }
  throw new MailconfError(`认证方式必须是: ${AUTHS.join(", ")}`);
}

function parseInteger(value, label, min, max) {
  const text = String(value ?? "").trim();
  const number = Number(text);
  if (!/^\d+$/.test(text) || !Number.isSafeInteger(number) || number < min || number > max) {
    throw new MailconfError(`${label}必须在 ${min}..${max} 之间`);
  }
  return number;
}

function splitList(value) {
  return String(value ?? "")
    .split(/[,，]/)
    .map((item) => item.trim())
    .filter(Boolean);
}

function unique(values) {
  return [...new Set(values)];
}

/**
 * @typedef {object} Server
 * @property {"imap"|"pop3"|"smtp"} kind
 * @property {string} host
 * @property {number} port
 * @property {"SSL"|"STARTTLS"|"plain"} socket
 * @property {string} username
 * @property {string} auth
 */

/**
 * @typedef {object} MailConfig
 * @property {string} domain
 * @property {string} displayName
 * @property {"imap"|"pop3"|"both"} incoming
 * @property {Server|null} imap
 * @property {Server|null} pop3
 * @property {Server} smtp
 * @property {Server[]} servers
 * @property {string|null} email
 * @property {string[]} mx
 * @property {"enforce"|"testing"|"none"|null} mode
 * @property {number} maxAge
 * @property {string|null} policyId
 * @property {string|null} tlsrpt
 * @property {string[]} extraHosts
 * @property {boolean} allowAnyHost
 */

/**
 * 从 env 读取全部配置。缺失或非法时抛出 MailconfError。
 * @param {Record<string, unknown>} [env]
 * @returns {MailConfig}
 */
export function loadConfig(env = {}) {
  env = resolveEnv(env);

  const domain = normalizeHost(envString(env, "MAIL_DOMAIN"), "域名");
  const displayName = envString(env, "MAIL_DISPLAY_NAME") || domain;

  const incoming = envString(env, "MAIL_INCOMING").toLowerCase() || "imap";
  if (!["imap", "pop3", "both"].includes(incoming)) {
    throw new MailconfError("MAIL_INCOMING 必须是: imap, pop3, both");
  }

  const username = envString(env, "MAIL_USERNAME") || "%EMAILADDRESS%";
  const auth = normalizeAuth(envString(env, "MAIL_AUTH") || "password-cleartext");

  /** @param {string} prefix @param {"imap"|"pop3"|"smtp"} kind @returns {Server} */
  const server = (prefix, kind) => {
    const name = prefix.toUpperCase();
    const defaultSocket = kind === "smtp" ? "STARTTLS" : "SSL";
    const socket = normalizeSocket(envString(env, `MAIL_${name}_SOCKET`) || defaultSocket);
    const portRaw = envString(env, `MAIL_${name}_PORT`);
    const port = portRaw
      ? parseInteger(portRaw, `${kind} 端口`, 1, 65535)
      : DEFAULT_PORTS[`${kind}:${socket}`];
    const host = normalizeHost(
      envString(env, `MAIL_${name}_HOST`) || `${prefix}.${domain}`,
      `${kind} 主机`,
    );
    return { kind, host, port, socket, username, auth };
  };

  const imap = incoming === "imap" || incoming === "both" ? server("imap", "imap") : null;
  const pop3 = incoming === "pop3" || incoming === "both" ? server("pop3", "pop3") : null;
  const smtp = server("smtp", "smtp");

  const emailRaw = envString(env, "MAIL_AUTODISCOVER_EMAIL");
  const email = emailRaw ? normalizeEmail(emailRaw) : null;
  if (email && !email.endsWith(`@${domain}`)) {
    throw new MailconfError("MAIL_AUTODISCOVER_EMAIL 必须属于 MAIL_DOMAIN 指定的域名");
  }

  const tlsrptRaw = envString(env, "MAIL_TLSRPT");
  const tlsrpt = tlsrptRaw ? normalizeEmail(tlsrptRaw, "TLS-RPT 地址") : null;

  const mtaStsEnabled = envBool(env, "MAIL_MTA_STS_ENABLED", true);
  /** @type {MailConfig["mode"]} */
  let mode = null;
  /** @type {string[]} */
  let mx = [];
  let maxAge = 0;
  /** @type {string|null} */
  let policyId = null;

  if (mtaStsEnabled) {
    const modeRaw = envString(env, "MAIL_MTA_STS_MODE").toLowerCase() || "testing";
    if (!MODES.includes(modeRaw)) {
      throw new MailconfError(`MAIL_MTA_STS_MODE 必须是: ${MODES.join(", ")}`);
    }
    mode = modeRaw;

    const mxValues = splitList(envString(env, "MAIL_MX"));
    if (!mxValues.length) {
      throw new MailconfError(
        "MTA-STS 需要 MAIL_MX（逗号分隔），或设置 MAIL_MTA_STS_ENABLED=false 关闭",
      );
    }
    mx = unique(mxValues.map((item) => normalizeHost(item, "MX 主机")));

    const maxAgeRaw = envString(env, "MAIL_MTA_STS_MAX_AGE");
    maxAge = maxAgeRaw
      ? parseInteger(maxAgeRaw, "MTA-STS max_age", 1, 31557600)
      : mode === "enforce"
        ? 604800
        : 86400;

    const idRaw = envString(env, "MAIL_MTA_STS_ID");
    if (idRaw) {
      if (!POLICY_ID.test(idRaw)) {
        throw new MailconfError("MAIL_MTA_STS_ID 必须是 1..32 位字母或数字");
      }
      policyId = idRaw;
    }
  }

  const extraHosts = unique(
    splitList(envString(env, "MAIL_EXTRA_HOSTS")).map((item) =>
      normalizeHost(item, "额外主机"),
    ),
  );

  return {
    domain,
    displayName,
    incoming,
    imap,
    pop3,
    smtp,
    servers: [imap, pop3].filter(Boolean),
    email,
    mx,
    mode,
    maxAge,
    policyId,
    tlsrpt,
    extraHosts,
    allowAnyHost: envBool(env, "MAIL_ALLOW_ANY_HOST", false),
  };
}
