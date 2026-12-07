/**
 * Cloudflare Worker 入口。
 *
 * 每次请求根据 Secret / 环境变量即时生成配置文件，不访问外部存储。
 */

import { loadConfig, MailconfError } from "./config.js";
import {
  renderAutoconfig,
  renderAutodiscover,
  renderMtaSts,
  renderDnsTxt,
} from "./render.js";

const XML_TYPE = "text/xml; charset=utf-8";
const TEXT_TYPE = "text/plain; charset=utf-8";
const STS_TYPE = "text/plain; charset=us-ascii";
const CACHE = "public, max-age=300";

const METHODS = {
  index: ["GET", "HEAD"],
  autoconfig: ["GET", "HEAD"],
  autodiscover: ["GET", "HEAD", "POST"],
  "mta-sts": ["GET", "HEAD"],
  "dns-txt": ["GET", "HEAD"],
};

function matchRoute(pathname) {
  const path = pathname.toLowerCase();
  if (path === "/") return "index";
  if (
    path === "/mail/config-v1.1.xml" ||
    path === "/.well-known/autoconfig/mail/config-v1.1.xml"
  ) {
    return "autoconfig";
  }
  if (path === "/autodiscover/autodiscover.xml") return "autodiscover";
  if (path === "/.well-known/mta-sts.txt") return "mta-sts";
  if (path === "/dns-txt.txt") return "dns-txt";
  return null;
}

function allowedHosts(cfg) {
  return new Set([
    cfg.domain,
    `autoconfig.${cfg.domain}`,
    `autodiscover.${cfg.domain}`,
    `mta-sts.${cfg.domain}`,
    ...cfg.extraHosts,
  ]);
}

function isHostAllowed(hostname, cfg) {
  if (cfg.allowAnyHost) return true;
  const host = hostname.toLowerCase().replace(/\.+$/, "").replace(/^\[|\]$/g, "");
  // 本地预览和 workers.dev 预览地址直接放行，方便调试。
  if (host === "localhost" || host === "127.0.0.1" || host === "::1") return true;
  if (host === "workers.dev" || host.endsWith(".workers.dev")) return true;
  return allowedHosts(cfg).has(host);
}

function response(request, body, contentType, options = {}) {
  const { status = 200, cache = CACHE, allow = "" } = options;
  const headers = new Headers({
    "Content-Type": contentType,
    "Cache-Control": cache,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
  });
  if (allow) headers.set("Allow", allow);
  const isHead = request.method === "HEAD";
  return new Response(isHead ? null : body, { status, headers });
}

function plain(request, body, status, allow = "") {
  return response(request, body, TEXT_TYPE, {
    status,
    cache: "no-store",
    allow,
  });
}

function renderIndex(cfg) {
  const lines = [
    `mailconf · ${cfg.domain}`,
    "",
    "GET       /mail/config-v1.1.xml",
    "GET       /.well-known/autoconfig/mail/config-v1.1.xml",
    "GET|POST  /autodiscover/autodiscover.xml",
  ];
  if (cfg.mode) {
    lines.push("GET       /.well-known/mta-sts.txt");
  }
  if (cfg.mode || cfg.tlsrpt) {
    lines.push("GET       /dns-txt.txt");
  }
  if (cfg.mode) {
    lines.push("", `MTA-STS mode: ${cfg.mode}`);
  }
  return lines.join("\n") + "\n";
}

export default {
  /**
   * @param {Request} request
   * @param {Record<string, unknown>} env
   */
  async fetch(request, env) {
    const url = new URL(request.url);
    const route = matchRoute(url.pathname);
    if (!route) {
      return plain(request, "not found\n", 404);
    }

    const methods = METHODS[route];
    if (!methods.includes(request.method)) {
      return plain(request, "method not allowed\n", 405, methods.join(", "));
    }

    let cfg;
    try {
      cfg = loadConfig(env);
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      console.error("mailconf 配置错误:", detail);
      return plain(request, "mailconf: 配置错误\n", 500);
    }

    if (!isHostAllowed(url.hostname, cfg)) {
      return plain(request, "not found\n", 404);
    }

    try {
      switch (route) {
        case "autoconfig":
          return response(request, renderAutoconfig(cfg), XML_TYPE);
        case "autodiscover":
          return response(request, renderAutodiscover(cfg), XML_TYPE);
        case "mta-sts":
          if (!cfg.mode) return plain(request, "not found\n", 404);
          return response(request, renderMtaSts(cfg), STS_TYPE);
        case "dns-txt":
          if (!cfg.mode && !cfg.tlsrpt) return plain(request, "not found\n", 404);
          return response(request, await renderDnsTxt(cfg), TEXT_TYPE);
        default:
          return response(request, renderIndex(cfg), TEXT_TYPE, {
            cache: "no-store",
          });
      }
    } catch (error) {
      if (error instanceof MailconfError) {
        console.error("mailconf 渲染错误:", error.message);
      } else {
        console.error("mailconf 内部错误:", error);
      }
      return plain(request, "mailconf: 配置错误\n", 500);
    }
  },
};
