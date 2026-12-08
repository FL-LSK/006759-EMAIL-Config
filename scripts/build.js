#!/usr/bin/env node
/**
 * 本地构建：读取环境变量 / .dev.vars / JSON 配置，生成静态配置文件。
 *
 * 部署到 Workers 时不需要运行本脚本——Worker 会在请求时即时生成。
 * 这里的产物适合检查内容、发布 DNS 记录或部署到普通静态服务器。
 */

import { lstat, mkdir, readFile, readdir, rm, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import { dirname, resolve } from "node:path";
import { loadConfig, MailconfError, VERSION } from "../src/config.js";
import { buildFiles } from "../src/render.js";

const USAGE = `用法: node scripts/build.js [选项]

选项:
  -c, --config <file>    从 JSON 文件读取参数（键名与环境变量相同）
      --env-file <file>  从 .dev.vars 读取参数
  -o, --output <dir>     输出目录（默认 dist）
      --force            覆盖非空且不像 mailconf 产物的输出目录
  -h, --help             显示帮助
  -v, --version          显示版本`;

function parseArgs(argv) {
  const options = { config: "", envFile: "", output: "dist", force: false };
  for (let index = 0; index < argv.length; index++) {
    const arg = argv[index];
    if (arg === "-h" || arg === "--help") {
      console.log(USAGE);
      process.exit(0);
    } else if (arg === "-v" || arg === "--version") {
      console.log(`mailconf ${VERSION}`);
      process.exit(0);
    } else if (arg === "-c" || arg === "--config") {
      if (argv[index + 1] === undefined) throw new MailconfError(`${arg} 需要参数值`);
      options.config = argv[++index];
    } else if (arg === "--env-file") {
      if (argv[index + 1] === undefined) throw new MailconfError(`${arg} 需要参数值`);
      options.envFile = argv[++index];
    } else if (arg === "-o" || arg === "--output") {
      if (argv[index + 1] === undefined) throw new MailconfError(`${arg} 需要参数值`);
      options.output = argv[++index];
    } else if (arg === "--force") {
      options.force = true;
    } else {
      throw new MailconfError(`未知参数: ${arg}`);
    }
  }
  return options;
}

function parseEnvFile(text) {
  const env = {};
  for (const rawLine of text.replace(/^\uFEFF/, "").split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#")) continue;
    const match = /^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/.exec(line);
    if (!match) throw new MailconfError(`无法解析 .dev.vars 行: ${line}`);
    let value = match[2].trim();
    const quote = value[0];
    if ((quote === '"' || quote === "'") && value.endsWith(quote)) {
      value = value.slice(1, -1);
      if (quote === '"') {
        value = value
          .replace(/\\n/g, "\n")
          .replace(/\\r/g, "\r")
          .replace(/\\t/g, "\t")
          .replace(/\\"/g, '"')
          .replace(/\\\\/g, "\\");
      }
    }
    env[match[1]] = value;
  }
  return env;
}

async function readJsonConfig(path) {
  const parsed = JSON.parse(await readFile(path, "utf8"));
  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new MailconfError("配置文件必须是 JSON 对象");
  }
  const env = {};
  for (const [key, value] of Object.entries(parsed)) {
    if (value === null || value === undefined) continue;
    if (Array.isArray(value)) {
      env[key] = value.map((item) => String(item)).join(",");
      continue;
    }
    if (typeof value === "object") {
      throw new MailconfError(`${key} 必须是字符串、数字、布尔值或数组`);
    }
    env[key] = String(value);
  }
  return env;
}

async function prepareOutput(output, force) {
  const resolved = resolve(output);
  const dangerous = new Set([resolve("/"), resolve(homedir()), resolve(process.cwd())]);
  if (dangerous.has(resolved)) {
    throw new MailconfError(`拒绝删除危险目录: ${resolved}`);
  }

  let info = null;
  try {
    info = await lstat(resolved);
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
  if (!info) return resolved;
  if (info.isSymbolicLink()) {
    throw new MailconfError(`拒绝写入符号链接: ${resolved}`);
  }
  if (!info.isDirectory()) {
    throw new MailconfError(`输出路径不是目录: ${resolved}`);
  }

  const names = await readdir(resolved);
  if (!names.length) return resolved;

  const looksGenerated =
    names.includes("webroot") || names.includes("dns-txt.txt");
  if (!looksGenerated && !force) {
    throw new MailconfError(
      `输出目录非空且不像 mailconf 产物: ${resolved}（使用 --force 覆盖）`,
    );
  }
  await rm(resolved, { recursive: true, force: true });
  return resolved;
}

async function main(argv) {
  const options = parseArgs(argv);

  const env = {};
  for (const [key, value] of Object.entries(process.env)) {
    if (key.startsWith("MAIL_")) env[key] = value;
  }
  if (options.envFile) {
    Object.assign(env, parseEnvFile(await readFile(options.envFile, "utf8")));
  }
  if (options.config) {
    Object.assign(env, await readJsonConfig(options.config));
  }

  const cfg = loadConfig(env);
  const files = await buildFiles(cfg);
  const output = await prepareOutput(options.output, options.force);
  await mkdir(output, { recursive: true });

  for (const [name, content] of Object.entries(files)) {
    const path = resolve(output, name);
    await mkdir(dirname(path), { recursive: true });
    await writeFile(path, content, "utf8");
  }

  console.log(`已生成: ${output}`);
  for (const name of Object.keys(files)) {
    console.log(`  ${name}`);
  }
  if (files["dns-txt.txt"]) {
    console.log("\nDNS TXT 记录:");
    process.stdout.write(files["dns-txt.txt"]);
  }
  return 0;
}

try {
  process.exitCode = await main(process.argv.slice(2));
} catch (error) {
  if (error instanceof MailconfError) {
    console.error(`mailconf: ${error.message}`);
    console.error(USAGE);
    process.exitCode = 2;
  } else if (error instanceof SyntaxError) {
    console.error(`mailconf: 配置文件不是有效 JSON: ${error.message}`);
    process.exitCode = 2;
  } else {
    console.error(error);
    process.exitCode = 1;
  }
}
