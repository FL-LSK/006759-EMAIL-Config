import test from "node:test";
import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { mkdtemp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { promisify } from "node:util";
import { fileURLToPath } from "node:url";

import { loadConfig } from "../src/config.js";
import { buildFiles } from "../src/render.js";

const run = promisify(execFile);
const SCRIPT = fileURLToPath(new URL("../scripts/build.js", import.meta.url));
const CLEAN_ENV = Object.fromEntries(
  Object.entries(process.env).filter(([key]) => !key.startsWith("MAIL_")),
);

async function runBuild(args, options = {}) {
  return run(process.execPath, [SCRIPT, ...args], {
    cwd: options.cwd,
    env: { ...CLEAN_ENV, ...options.env },
  });
}

test("从 .dev.vars 构建全部文件", async () => {
  const tmp = await mkdtemp(join(tmpdir(), "mailconf-build-"));
  try {
    const envFile = join(tmp, ".dev.vars");
    await writeFile(
      envFile,
      [
        "# 示例配置",
        "MAIL_DOMAIN=example.com",
        'MAIL_MX="mx1.example.com,mx2.example.com"',
        "MAIL_TLSRPT=tlsrpt@example.com",
        "",
      ].join("\n"),
    );
    const output = join(tmp, "dist");

    const { stdout } = await runBuild(["--env-file", envFile, "-o", output]);
    assert.ok(stdout.includes("已生成"));
    assert.ok(stdout.includes("DNS TXT 记录"));

    const env = {
      MAIL_DOMAIN: "example.com",
      MAIL_MX: "mx1.example.com,mx2.example.com",
      MAIL_TLSRPT: "tlsrpt@example.com",
    };
    const expected = await buildFiles(loadConfig(env));
    for (const [name, content] of Object.entries(expected)) {
      assert.equal(
        await readFile(join(output, name), "utf8"),
        content,
        name,
      );
    }
  } finally {
    await rm(tmp, { recursive: true, force: true });
  }
});

test("从 JSON 配置构建", async () => {
  const tmp = await mkdtemp(join(tmpdir(), "mailconf-build-"));
  try {
    const configFile = join(tmp, "config.json");
    await writeFile(
      configFile,
      JSON.stringify({
        MAIL_DOMAIN: "example.org",
        MAIL_MX: "mx.example.org",
        MAIL_MTA_STS_MODE: "enforce",
      }),
    );
    const output = join(tmp, "out");
    await runBuild(["--config", configFile, "-o", output]);

    const xml = await readFile(
      join(output, "webroot/mail/config-v1.1.xml"),
      "utf8",
    );
    assert.ok(xml.includes("<domain>example.org</domain>"));
    const policy = await readFile(
      join(output, "webroot/.well-known/mta-sts.txt"),
      "utf8",
    );
    assert.ok(policy.includes("mode: enforce\r\n"));
    assert.ok(policy.includes("max_age: 604800\r\n"));
  } finally {
    await rm(tmp, { recursive: true, force: true });
  }
});

test("非空且不像构建产物的目录需要 --force", async () => {
  const tmp = await mkdtemp(join(tmpdir(), "mailconf-build-"));
  try {
    const output = join(tmp, "out");
    await mkdir(output);
    await writeFile(join(output, "important.txt"), "keep");

    await assert.rejects(
      runBuild(["-o", output], {
        env: { MAIL_DOMAIN: "example.com", MAIL_MX: "mx1.example.com" },
      }),
      (error) => error.code === 2 && /--force/.test(error.stderr),
    );
    assert.equal(await readFile(join(output, "important.txt"), "utf8"), "keep");

    await runBuild(["-o", output, "--force"], {
      env: { MAIL_DOMAIN: "example.com", MAIL_MX: "mx1.example.com" },
    });
    await assert.rejects(readFile(join(output, "important.txt")));
    assert.ok(
      (await readFile(join(output, "webroot/mail/config-v1.1.xml"), "utf8"))
        .includes("<clientConfig"),
    );
  } finally {
    await rm(tmp, { recursive: true, force: true });
  }
});

test("配置错误返回退出码 2", async () => {
  const tmp = await mkdtemp(join(tmpdir(), "mailconf-build-"));
  try {
    await assert.rejects(
      runBuild(["-o", join(tmp, "out")]),
      (error) => error.code === 2 && /域名不能为空/.test(error.stderr),
    );
  } finally {
    await rm(tmp, { recursive: true, force: true });
  }
});

test("未知参数返回退出码 2", async () => {
  await assert.rejects(
    runBuild(["--nope"]),
    (error) => error.code === 2 && /未知参数/.test(error.stderr),
  );
});
