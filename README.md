# mailconf

Cloudflare Workers 版邮件自动配置生成器。所有参数都保存在 Worker
Secret（或环境变量）中，Worker 在收到请求时即时生成并返回：

| 文件 | 用途 |
| --- | --- |
| `config-v1.1.xml` | Thunderbird / 兼容 autoconfig 的客户端 |
| `autodiscover.xml` | Outlook Autodiscover（POX） |
| `mta-sts.txt` | MTA-STS 策略，CRLF 换行，符合 RFC 8461 |
| `dns-txt.txt` | `_mta-sts`、`_smtp._tls` 的 DNS TXT 记录 |

同一个 Worker 默认通过三个子域提供服务，不需要静态文件、构建产物或独立服务器。
每次请求都会按当前 Secret 重新生成内容，改完参数后无需重新构建。

## 端点

| 请求 | 返回 |
| --- | --- |
| `https://autoconfig.<domain>/mail/config-v1.1.xml` | Thunderbird autoconfig |
| `https://autodiscover.<domain>/autodiscover/autodiscover.xml` | Outlook Autodiscover（GET / POST） |
| `https://mta-sts.<domain>/.well-known/mta-sts.txt` | MTA-STS 策略 |
| `https://autoconfig.<domain>/dns-txt.txt` | 可直接粘贴到 DNS 服务商的 TXT 记录（启用 MTA-STS 或 TLS-RPT 时） |
| `https://autoconfig.<domain>/` | 纯文本端点索引 |

路径大小写不敏感（`/Autodiscover/Autodiscover.xml` 也可以）。响应默认
`Cache-Control: public, max-age=300`。默认只绑定三个子域，不绑定主域路径。

## 快速配置（脚手架）

使用 Python 脚手架交互式生成配置，避免手写 `wrangler.jsonc` 和 `.dev.vars`：

```bash
python3 scripts/scaffold.py
```

它会询问邮箱域名、IMAP/POP3/SMTP、MX、MTA-STS 等参数，并生成：

- `wrangler.jsonc`：Worker 名称和三个子域的自定义域路由，不生成根域路由或 `dns-txt.txt` 路由
- `.dev.vars`：本地开发参数，已被 `.gitignore` 忽略

默认忽略现有 `wrangler.jsonc` 和 `.dev.vars`，始终从内置默认值开始，
邮箱域名默认为 `example.com`；需要沿用现有值时加 `--use-existing`。

在支持方向键的终端中，固定选项使用 ↑/↓ 移动、Enter 确认，当前项会高亮显示；
管道或非 TTY 环境自动回退为数字菜单，直接回车采用默认值。

加密方式菜单会把协议和固定端口放在一起选择：

```text
IMAP 加密方式:
  ❯ SSL（端口 993）
    STARTTLS（端口 143）
    plain（端口 143）
    自定义端口…
```

选中即同时写入协议和端口；需要非标准端口时选择“自定义端口…”。
常用选项：

```bash
python3 scripts/scaffold.py --dry-run       # 只预览，不写入
python3 scripts/scaffold.py --force         # 覆盖已有文件，不再询问
python3 scripts/scaffold.py --no-dev-vars   # 只生成 wrangler.jsonc
python3 scripts/scaffold.py --use-existing  # 读取现有配置作为默认值
```

生成后继续下面的部署步骤。

## 部署

环境要求：Node.js 20+、Python 3.10+（脚手架）、Cloudflare 账号，且域名已托管在 Cloudflare。

```bash
npm install
npx wrangler login
```

### 1. 设置参数（Secret）

最少只需要两个参数：

```bash
npx wrangler secret put MAIL_DOMAIN   # 例如 example.com
npx wrangler secret put MAIL_MX       # 例如 mx1.example.com,mx2.example.com
```

其余参数都有默认值，按需添加（完整列表见下文）。也可以从 `.dev.vars`
批量导入（下面是 bash 语法；fish 用户可逐条执行 `npx wrangler secret put <名称>`）。
如果用脚手架生成了 `.dev.vars`，直接执行循环；否则先复制示例再编辑：

```bash
cp .dev.vars.example .dev.vars   # 已用脚手架生成时跳过
# 编辑 .dev.vars 后执行；值不要加引号，空值会被跳过
while IFS= read -r line; do
  [[ -z "$line" || "$line" == \#* ]] && continue
  key=${line%%=*}
  value=${line#*=}
  [[ -z "$value" ]] && continue
  printf '%s' "$value" | npx wrangler secret put "$key"
done < .dev.vars
```

### 2. 绑定域名

编辑 `wrangler.jsonc`，取消 `routes` 中示例的注释，并把 `example.com`
换成你的域名：

```jsonc
"routes": [
  { "pattern": "autoconfig.example.com", "custom_domain": true },
  { "pattern": "autodiscover.example.com", "custom_domain": true },
  { "pattern": "mta-sts.example.com", "custom_domain": true }
]
```

注意：

- 只绑定三个子域，不要绑定根域路由；**不要**写成 `example.com/*`、
  `example.com/.well-known/*` 等，以免影响主站的其他请求。
- 三个 `custom_domain` 会由 Cloudflare 自动创建 DNS 记录和证书。
- 不绑定自定义域也可以先部署到 `*.workers.dev` 调试（Host 校验默认放行）。
  若不希望继续公开 `workers.dev` 地址，可把 `workers_dev` 设为 `false`。

### 3. 部署

```bash
npm run deploy
```

### 4. 添加 DNS TXT 记录

部署后访问 `https://autoconfig.<domain>/dns-txt.txt`（或任意已绑定的子域），
把输出中的记录添加到 DNS：

```text
; example.com 的 MTA-STS / TLS-RPT TXT 记录
_mta-sts.example.com. 300 IN TXT "v=STSv1; id=..."
_smtp._tls.example.com. 300 IN TXT "v=TLSRPTv1; rua=mailto:tlsrpt@example.com"
```

`_mta-sts` 的 `id` 默认是策略内容的 SHA-256 前 16 位，策略内容变化后会自动变化，
因此每次修改 MTA-STS 参数后都应重新核对 TXT 记录。

## 参数

全部参数通过环境变量 / Secret 传入，名称区分大小写。除 `MAIL_DOMAIN`
和（启用 MTA-STS 时的）`MAIL_MX` 外，其余均可省略。

| 变量 | 说明 | 默认值 |
| --- | --- | --- |
| `MAIL_DOMAIN` | 邮箱域名，必填 | — |
| `MAIL_DISPLAY_NAME` | 客户端显示名 | 域名 |
| `MAIL_INCOMING` | `imap`、`pop3`、`both` | `imap` |
| `MAIL_USERNAME` | 登录名模板 | `%EMAILADDRESS%` |
| `MAIL_AUTH` | `password-cleartext`、`password-encrypted`、`OAuth2`、`NTLM`、`GSSAPI`、`none` | `password-cleartext` |
| `MAIL_IMAP_HOST` | IMAP 主机 | `imap.<domain>` |
| `MAIL_IMAP_PORT` | IMAP 端口 | 按加密方式：993 / 143 / 143 |
| `MAIL_IMAP_SOCKET` | `SSL`、`STARTTLS`、`plain` | `SSL` |
| `MAIL_POP3_HOST` | POP3 主机 | `pop3.<domain>` |
| `MAIL_POP3_PORT` | POP3 端口 | 995 / 110 / 110 |
| `MAIL_POP3_SOCKET` | 同上 | `SSL` |
| `MAIL_SMTP_HOST` | SMTP 主机 | `smtp.<domain>` |
| `MAIL_SMTP_PORT` | SMTP 端口 | 465 / 587 / 25 |
| `MAIL_SMTP_SOCKET` | 同上 | `STARTTLS` |
| `MAIL_AUTODISCOVER_EMAIL` | Autodiscover 固定登录名，仅单邮箱时使用 | 不写入 |
| `MAIL_MX` | MX 主机，逗号分隔；启用 MTA-STS 时必填 | — |
| `MAIL_MTA_STS_ENABLED` | `false` 时完全不生成 MTA-STS 策略和 TXT | `true` |
| `MAIL_MTA_STS_MODE` | `testing`、`enforce`、`none` | `testing` |
| `MAIL_MTA_STS_MAX_AGE` | 策略缓存秒数，1..31557600 | testing/none 为 86400，enforce 为 604800 |
| `MAIL_MTA_STS_ID` | 显式指定 TXT 中的 `id`，1..32 位字母或数字 | 策略内容哈希 |
| `MAIL_TLSRPT` | TLS-RPT 报告邮箱 | 不生成记录 |
| `MAIL_EXTRA_HOSTS` | 额外允许的 Host，逗号分隔 | 空 |
| `MAIL_ALLOW_ANY_HOST` | `true` 时跳过 Host 校验 | `false` |

加密方式不区分大小写，`ssl` / `tls` 都表示 `SSL`。若只改加密方式而不指定端口，
会自动选择该方式的默认端口。

`MAIL_MTA_STS_MODE=none` 仍然会发布策略（表示不要求 TLS）；要彻底关闭 MTA-STS，
请用 `MAIL_MTA_STS_ENABLED=false`。

## 本地开发

```bash
cp .dev.vars.example .dev.vars
npm run dev
```

然后访问 `http://localhost:8787/mail/config-v1.1.xml` 等端点。Host 校验默认放行
`localhost`、`127.0.0.1`、`::1` 和 `*.workers.dev`。

## 本地静态构建（可选）

Worker 本身不需要构建产物。如果需要检查文件内容、生成 DNS 记录，或把文件发布到
普通静态服务器，可以运行：

```bash
node scripts/build.js --env-file .dev.vars -o dist
# 或
node scripts/build.js --config config.json -o dist
```

`config.json` 的键名与环境变量相同。参数优先级：
`--config` > `--env-file` > 进程环境变量中的 `MAIL_*`。

输出：

```text
dist/
├── webroot/
│   ├── mail/config-v1.1.xml
│   ├── .well-known/autoconfig/mail/config-v1.1.xml
│   ├── autodiscover/autodiscover.xml
│   └── .well-known/mta-sts.txt
└── dns-txt.txt
```

## 说明

- **一个 Worker 对应一个邮箱域名。** 多个域名请分别部署多个 Worker
  （可用 `wrangler deploy --name` 或不同的 `wrangler.jsonc`）。
- MTA-STS 默认 `testing`。确认所有 MX 都支持 TLS 1.2+ 且证书正确后，再把
  `MAIL_MTA_STS_MODE` 改为 `enforce`。
- 静态 `autodiscover.xml` 无法按用户动态返回登录名；整域多用户场景下，
  如果客户端必须用完整邮箱登录，需要额外服务端逻辑。
- Worker 不保存任何邮箱密码。Secret 中只有域名、服务器地址等配置，
  这些信息本来也会通过 DNS 和 Autodiscover 公开。
- Host 校验用于避免误把配置返回给无关域名；`*.workers.dev` 和本地回环地址
  默认放行，方便预览。
- 旧版 Python CLI 已被 Worker 实现取代，历史版本可在 git 中查看。

## 测试

```bash
npm test          # Worker JS 测试
npm run test:py   # 脚手架 Python 测试
npm run test:all  # 全部
```

JS 测试只依赖 Node.js 内置模块（`node:test`、`node:crypto`），覆盖参数校验、
四种文件渲染、Worker 路由、Host 校验、HEAD/405 处理和构建脚本。
Python 脚手架测试只依赖标准库，覆盖输入校验、默认值、路由与文件生成。
生成的策略内容与旧版 Python 实现逐字节一致。

## 目录结构

```text
src/
├── config.js    # 环境变量解析与校验
├── xml.js       # 极简 XML 构造器（转义、缩进、序列化）
├── render.js    # 用节点树构造 autoconfig / autodiscover，并渲染 MTA-STS / DNS
└── index.js     # Worker 入口与路由
scripts/
├── build.js     # 可选：本地静态构建
└── scaffold.py  # 交互式生成 wrangler.jsonc / .dev.vars
test/
├── *.test.js
└── test_scaffold.py
wrangler.jsonc
.dev.vars.example
```

## CI/CD

本仓库包含 Gitea Action 与 OneDev buildspec，用于上游同步：

- `.gitea/workflows/sync-upstream.yml`
- `.onedev-buildspec.yml`

Gitea 侧需要配置 Actions Variables/Secrets，OneDev 侧需要配置 Job Properties/Job Secrets。具体配置见仓库初始化技能说明。
