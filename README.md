# mailconf

Cloudflare Workers 版邮件自动配置生成器。域名、服务器和 MTA-STS 参数保存在
Worker Secret / 环境变量中，Worker 收到请求时即时生成并返回配置文件，不需要
构建静态产物，也不需要单独的 Web 服务器。

## 特性

- 运行时生成 Thunderbird autoconfig、Outlook Autodiscover、MTA-STS 策略和
  DNS TXT 记录
- 默认绑定 `autoconfig`、`autodiscover`，启用 MTA-STS 时增加 `mta-sts` 子域；
  不接管主域请求
- 支持 IDN 域名、多 MX、IMAP / POP3 / SMTP 自定义端口和加密方式
- 支持单个 `MAILCONF_CONFIG` JSON Secret，运行时加载全部参数
- MTA-STS TXT `id` 根据策略内容自动生成，策略变更后自动变化
- 提供纯 Python 交互式脚手架，支持方向键高亮菜单和端口合并选择
- Worker 没有构建步骤，Cloudflare Workers Builds 可直接部署
- Worker 和脚本的运行时逻辑只依赖标准库（部署需要 wrangler）

## 工作原理

```text
Worker Secret / 环境变量
          │
          ▼
   src/config.js  校验、规范化、补默认值
          │
          ▼
   src/render.js  生成 XML / MTA-STS / DNS TXT
          │
          ▼
   src/index.js   按路径和 Host 返回 HTTP 响应
```

配置可以来自单独的 `MAIL_*` 环境变量，也可以全部放进一个
`MAILCONF_CONFIG` JSON Secret；后者优先。每次请求都会重新读取当前配置，
不访问数据库或外部存储。修改 Secret 后不需要重新构建；已下发的响应可能被
缓存最多 5 分钟。

## 生成内容

| 内容 | 用途 |
| --- | --- |
| `config-v1.1.xml` | Thunderbird / 兼容 autoconfig 的客户端 |
| `autodiscover.xml` | Outlook Autodiscover（POX） |
| `mta-sts.txt` | MTA-STS 策略，CRLF 换行，符合 RFC 8461 |
| `dns-txt.txt` | 本地构建生成的 DNS TXT 记录（不是 HTTP 端点） |

## 端点

默认通过三个子域提供服务（MTA-STS 关闭时为两个）：

| 请求 | 方法 | 返回 |
| --- | --- | --- |
| `https://autoconfig.<domain>/mail/config-v1.1.xml` | GET / HEAD | Thunderbird autoconfig |
| `https://autoconfig.<domain>/.well-known/autoconfig/mail/config-v1.1.xml` | GET / HEAD | 同上 |
| `https://autodiscover.<domain>/autodiscover/autodiscover.xml` | GET / HEAD / POST | Outlook Autodiscover |
| `https://mta-sts.<domain>/.well-known/mta-sts.txt` | GET / HEAD | MTA-STS 策略（启用 MTA-STS 时） |

说明：

- 路径大小写不敏感，`/Autodiscover/Autodiscover.xml` 也可以。
- Worker 也实现了主域下的 `/.well-known/autoconfig/...` 和 `/autodiscover/...`
  路径，但默认路由不绑定主域，避免拦截主站请求。
- 配置响应默认 `Cache-Control: public, max-age=300`；错误响应为 `no-store`。
- XML 配置响应使用 `text/xml; charset=utf-8`，MTA-STS 策略使用
  `text/plain; charset=us-ascii`。
- 不支持的方法返回 `405` 和 `Allow`；未知路径或未绑定 Host 返回 `404`；
  配置错误返回 `500`，详细原因记录在 Worker 日志中。
- 所有响应包含 `X-Content-Type-Options: nosniff` 和
  `Referrer-Policy: no-referrer`。
- Host 校验允许 `MAIL_DOMAIN` 本身、三个子域和 `MAIL_EXTRA_HOSTS`，以及
  `localhost`、`127.0.0.1`、`::1`、`*.workers.dev`；`MAIL_ALLOW_ANY_HOST=true`
  可跳过校验。

## 快速开始（脚手架，推荐）

环境要求：Python 3.10+。脚手架只使用标准库，不依赖 `npm install`。

```bash
python3 scripts/scaffold.py
# 或
npm run scaffold
```

### 它会问什么

依次询问邮箱域名、显示名、接收协议、IMAP/POP3/SMTP 主机、加密方式、认证方式、
MX、MTA-STS、TLS-RPT、Autodiscover 固定登录名和 Worker 名称。

固定选项使用交互菜单：

```text
接收协议:
  ❯ imap
    pop3
    both
↑/↓ 选择，Enter 确认
```

- 支持方向键 `↑` / `↓` 移动，当前项反色高亮，`Enter` 确认
- 也可以输入序号定位
- 管道、非 TTY 或 `TERM=dumb` 环境自动回退为数字菜单
- 直接回车采用括号或高亮项中的默认值

IMAP / POP3 / SMTP 的加密方式和固定端口合并选择：

```text
IMAP 加密方式:
  ❯ SSL（端口 993）
    STARTTLS（端口 143）
    plain（端口 143）
    自定义端口…
```

选择标准项会同时写入协议和端口；需要非标准端口时选择“自定义端口…”，
再选择协议并输入端口。

### 生成的默认值

脚手架默认**忽略现有** `wrangler.jsonc` 和 `.dev.vars`，从内置默认值开始：

- 邮箱域名：`example.com`
- Worker 名称：`mailconf-<domain>`，例如 `mailconf-example-com`
- `compatibility_date`：当天日期
- IMAP / POP3：`SSL` + `993` / `995`
- SMTP：`STARTTLS` + `587`
- MTA-STS：启用，`testing`，`max_age` 为 `86400`

需要沿用现有配置作为默认值时：

```bash
python3 scripts/scaffold.py --use-existing
```

### 生成的文件

`wrangler.jsonc`：

- `name`、`main`、`compatibility_date`、`workers_dev`、可观测性
- 三个子域自定义域路由；启用 MTA-STS 时才生成 `mta-sts.<domain>`
- **不生成根域路由**；TXT 记录由本地构建生成，Worker 不提供 dns-txt 端点

`.dev.vars`：

- `MAIL_DOMAIN`、`MAIL_DISPLAY_NAME`、`MAIL_INCOMING`
- 与接收协议对应的 IMAP/POP3 主机、端口、加密方式
- SMTP 主机、端口、加密方式
- 登录名模板、认证方式
- MTA-STS 参数；禁用时写入 `MAIL_MTA_STS_ENABLED=false`
- 可选的 `MAIL_AUTODISCOVER_EMAIL`、`MAIL_TLSRPT`

`mailconf.config.json`：

- 单个 `MAILCONF_CONFIG` Secret 的 JSON 内容，包含上述全部参数
- 生产环境只需要维护这一个 Secret
- 已被 `.gitignore` 忽略

`MAIL_EXTRA_HOSTS` 和 `MAIL_ALLOW_ANY_HOST` 不在脚手架提示范围内，需要时
手动追加到 `.dev.vars` 或 JSON Secret。

### 覆盖与预览

- 目标文件已存在时，脚手架会显示 diff，并询问是否覆盖
- `--force`：直接覆盖，不再询问
- `--dry-run`：只打印结果，不写入文件
- `--no-dev-vars`：不生成 `.dev.vars`
- `--no-secret-json`：不生成 `mailconf.config.json`
- 拒绝写入符号链接

### 常用选项

| 选项 | 说明 |
| --- | --- |
| `--wrangler <path>` | wrangler 配置路径，默认 `wrangler.jsonc` |
| `--dev-vars <path>` | 本地变量路径，默认 `.dev.vars` |
| `--secret-json <path>` | JSON Secret 路径，默认 `mailconf.config.json` |
| `--use-existing` | 读取现有 `.dev.vars` / `wrangler.jsonc` 作为默认值 |
| `--no-dev-vars` | 不生成 `.dev.vars` |
| `--no-secret-json` | 不生成 JSON Secret |
| `--force` | 覆盖已有文件，不再询问 |
| `--dry-run` | 只预览，不写入 |
| `--version` | 显示版本 |

生成后继续下面的部署步骤。

## 部署

环境要求：Node.js 20+、Cloudflare 账号，且邮箱域名已托管在 Cloudflare。

```bash
npm install
npx wrangler login
```

### 1. 设置参数（Secret）

推荐使用单个 JSON Secret。脚手架会生成 `mailconf.config.json`：

```bash
npx wrangler secret put MAILCONF_CONFIG < mailconf.config.json
```

JSON 内容是一个对象，键名与环境变量相同，例如：

```json
{
  "MAIL_DOMAIN": "example.com",
  "MAIL_DISPLAY_NAME": "Example Mail",
  "MAIL_IMAP_HOST": "imap.example.com",
  "MAIL_IMAP_PORT": 993,
  "MAIL_IMAP_SOCKET": "SSL",
  "MAIL_SMTP_HOST": "smtp.example.com",
  "MAIL_SMTP_PORT": 587,
  "MAIL_SMTP_SOCKET": "STARTTLS",
  "MAIL_MX": "mx1.example.com,mx2.example.com"
}
```

- 值可以是字符串、数字、布尔值；`MAIL_MX` 和 `MAIL_EXTRA_HOSTS` 也可以是数组。
- `MAILCONF_CONFIG` 优先于单独设置的 `MAIL_*` 变量。
- 文件中只有域名、服务器地址等配置，不含邮箱密码；仍建议不要提交到仓库
  （脚手架已把 `mailconf.config.json` 加入 `.gitignore`）。

如果不想使用 JSON Secret，也可以单独设置。默认配置下最少两个参数：

```bash
npx wrangler secret put MAIL_DOMAIN   # 例如 example.com
npx wrangler secret put MAIL_MX       # 例如 mx1.example.com,mx2.example.com
```

其余参数都有默认值，按需添加（完整列表见下文）。

也可以从 `.dev.vars` 批量导入；否则先从示例复制再编辑：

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

上面是 bash 语法；fish 用户可以逐条执行 `npx wrangler secret put <名称>`。

> 参数也可以写在 `wrangler.jsonc` 的 `vars` 中，但推荐统一使用 Secret。
> 同一个名称不要同时出现在 `vars` 和 Secret 中。

### 2. 绑定子域

使用脚手架时路由已经生成。手动配置时，`wrangler.jsonc` 的 `routes` 应类似：

```jsonc
"routes": [
  { "pattern": "autoconfig.example.com", "custom_domain": true },
  { "pattern": "autodiscover.example.com", "custom_domain": true },
  { "pattern": "mta-sts.example.com", "custom_domain": true }
]
```

注意：

- 只绑定上述子域，**不要绑定根域路由**，例如 `example.com/*` 或
  `example.com/.well-known/*`，否则会拦截主站请求。
- `custom_domain` 会由 Cloudflare 自动创建 DNS 记录和证书。如果这些子域
  已有指向旧服务器的记录，需要先删除旧记录。
- 不绑定自定义域也可以先部署到 `*.workers.dev` 调试，Host 校验默认放行
  `*.workers.dev`。
- 不希望继续公开 `workers.dev` 地址时，把 `wrangler.jsonc` 中的
  `workers_dev` 设为 `false`。

### 3. 部署

```bash
npm run deploy
```

> Cloudflare Workers Builds 会执行 `npm run build`。本项目的 `build` 是空操作
> （只打印提示并成功退出），不需要构建期环境变量；本地生成静态文件请用
> `npm run build:static`。

部署失败时优先检查：

- 子域是否已有冲突的 DNS 记录
- `wrangler.jsonc` 是否误绑定了根域
- 当前 Cloudflare 账号是否有该域名所在 zone

需要查看运行时错误：

```bash
npx wrangler tail
```

### 4. 添加 DNS TXT 记录

MTA-STS 需要 `_mta-sts` TXT 记录，TLS-RPT 需要 `_smtp._tls` TXT 记录。
Worker 不提供 `dns-txt.txt` 端点，使用本地构建脚本生成。推荐直接读取 JSON Secret：

```bash
node scripts/build.js --config mailconf.config.json -o dist
cat dist/dns-txt.txt
```

如果使用 `.dev.vars`，把 `--config mailconf.config.json` 换成
`--env-file .dev.vars`。

输出示例：

```text
; example.com 的 MTA-STS / TLS-RPT TXT 记录
_mta-sts.example.com. 300 IN TXT "v=STSv1; id=..."
_smtp._tls.example.com. 300 IN TXT "v=TLSRPTv1; rua=mailto:tlsrpt@example.com"
```

把记录添加到 DNS 服务商。`_mta-sts` 的 `id` 默认取策略内容 SHA-256 的
前 16 位十六进制；策略内容变化后 `id` 会变化，需要同步更新 TXT 记录。

如果只启用了 TLS-RPT，`dist/dns-txt.txt` 只包含 `_smtp._tls` 记录；
MTA-STS 和 TLS-RPT 都未启用时不会生成该文件。

### 5. 验证

```bash
curl -s https://autoconfig.<domain>/mail/config-v1.1.xml
curl -s https://autodiscover.<domain>/autodiscover/autodiscover.xml
curl -s https://mta-sts.<domain>/.well-known/mta-sts.txt
dig +short TXT _mta-sts.<domain>
dig +short TXT _smtp._tls.<domain>
```

## 配置参考

全部参数通过环境变量 / Secret 传入，名称区分大小写。除 `MAIL_DOMAIN`
和（启用 MTA-STS 时的）`MAIL_MX` 外，其余均可省略。

所有键也可以放进单个 `MAILCONF_CONFIG` JSON Secret；键名与下表相同，
`MAIL_MX` / `MAIL_EXTRA_HOSTS` 可以使用数组。设置 JSON 后，它的值优先于
单独设置的 `MAIL_*` 变量。

| 变量 | 说明 | 默认值 |
| --- | --- | --- |
| `MAILCONF_CONFIG` | 包含全部参数的 JSON Secret；优先于单独 `MAIL_*` 变量 | 不设置 |
| `MAIL_DOMAIN` | 邮箱域名，必填；IDN 会转换为 punycode | — |
| `MAIL_DISPLAY_NAME` | 客户端显示名 | 域名 |
| `MAIL_INCOMING` | `imap`、`pop3`、`both` | `imap` |
| `MAIL_USERNAME` | 登录名模板 | `%EMAILADDRESS%` |
| `MAIL_AUTH` | `password-cleartext`、`password-encrypted`、`OAuth2`、`NTLM`、`GSSAPI`、`none` | `password-cleartext` |
| `MAIL_IMAP_HOST` | IMAP 主机 | `imap.<domain>` |
| `MAIL_IMAP_PORT` | IMAP 端口，1..65535 | 按加密方式：993 / 143 / 143 |
| `MAIL_IMAP_SOCKET` | `SSL`、`STARTTLS`、`plain` | `SSL` |
| `MAIL_POP3_HOST` | POP3 主机 | `pop3.<domain>` |
| `MAIL_POP3_PORT` | POP3 端口，1..65535 | 995 / 110 / 110 |
| `MAIL_POP3_SOCKET` | 同上 | `SSL` |
| `MAIL_SMTP_HOST` | SMTP 主机 | `smtp.<domain>` |
| `MAIL_SMTP_PORT` | SMTP 端口，1..65535 | 465 / 587 / 25 |
| `MAIL_SMTP_SOCKET` | 同上 | `STARTTLS` |
| `MAIL_AUTODISCOVER_EMAIL` | Autodiscover 固定登录名，仅单邮箱时使用；必须属于 `MAIL_DOMAIN` | 不写入 |
| `MAIL_MX` | MX 主机，逗号分隔；启用 MTA-STS 时必填 | — |
| `MAIL_MTA_STS_ENABLED` | `false` 时不生成 MTA-STS 策略和 `_mta-sts` 记录（TLS-RPT 不受影响） | `true` |
| `MAIL_MTA_STS_MODE` | `testing`、`enforce`、`none` | `testing` |
| `MAIL_MTA_STS_MAX_AGE` | 策略缓存秒数，1..31557600 | testing/none 为 86400，enforce 为 604800 |
| `MAIL_MTA_STS_ID` | 显式指定 TXT 中的 `id`，1..32 位字母或数字 | 策略内容 SHA-256 前 16 位 |
| `MAIL_TLSRPT` | TLS-RPT 报告邮箱；与 MTA-STS 是否启用无关 | 不生成记录 |
| `MAIL_EXTRA_HOSTS` | 额外允许的 Host，逗号分隔 | 空 |
| `MAIL_ALLOW_ANY_HOST` | `true` 时跳过 Host 校验 | `false` |

### 固定端口

| 服务 | SSL | STARTTLS | plain |
| --- | --- | --- | --- |
| IMAP | 993 | 143 | 143 |
| POP3 | 995 | 110 | 110 |
| SMTP | 465 | 587 | 25 |

只修改加密方式而不指定端口时，会自动选择对应默认端口。

### 取值规则

- 加密方式不区分大小写，`ssl` / `tls` 都表示 `SSL`。
- 认证方式不区分大小写。
- 布尔值接受 `1` / `true` / `yes` / `on` 和 `0` / `false` / `no` / `off`。
- 主机名必须是完整域名，支持 IDN，统一转成 punycode。
- 邮箱地址的域名部分支持 IDN；`MAIL_AUTODISCOVER_EMAIL` 必须属于
  `MAIL_DOMAIN`。
- MX 支持英文逗号或中文逗号，重复项会去重。
- 端口范围 1..65535；`max_age` 范围 1..31557600。

### MTA-STS 行为

- `MAIL_MTA_STS_MODE=none` 仍会发布策略，表示不要求 TLS。
- 要彻底关闭 MTA-STS，使用 `MAIL_MTA_STS_ENABLED=false`。
- 关闭 MTA-STS 时不需要 `MAIL_MX`；脚手架也不会生成 `mta-sts` 子域路由，
  Worker 不会返回 MTA-STS 策略。
- 设置 `MAIL_MTA_STS_ID` 后使用固定 `id`，不再随策略内容变化。
- `MAIL_TLSRPT` 独立于 MTA-STS；只配置 TLS-RPT 时仍会生成
  `_smtp._tls` TXT 记录。

## 本地开发

```bash
npm install                       # 首次运行
cp .dev.vars.example .dev.vars    # 如尚未用脚手架生成
npm run dev
```

也可先用脚手架生成 `.dev.vars`。默认地址：

```text
http://localhost:8787/mail/config-v1.1.xml
http://localhost:8787/.well-known/autoconfig/mail/config-v1.1.xml
http://localhost:8787/autodiscover/autodiscover.xml
http://localhost:8787/.well-known/mta-sts.txt
```

Host 校验默认放行 `localhost`、`127.0.0.1`、`::1` 和 `*.workers.dev`。
如需通过其他 Host 访问，配置 `MAIL_EXTRA_HOSTS`，或临时设置
`MAIL_ALLOW_ANY_HOST=true`。

## 本地静态构建（可选）

Worker 本身不需要构建产物；`npm run build` 只是 Cloudflare Workers Builds
使用的空操作。需要本地生成静态文件时使用 `npm run build:static` 或直接运行脚本：

```bash
npm run build:static -- --env-file .dev.vars -o dist
# 或
npm run build:static -- --config mailconf.config.json -o dist
# 或直接运行
node scripts/build.js --config mailconf.config.json -o dist
```

`--config` 接受 JSON（键名与环境变量相同，`MAIL_MX` / `MAIL_EXTRA_HOSTS`
可以使用数组）。参数优先级：

```text
--config  >  --env-file  >  进程环境变量中的 MAIL_*
```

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

构建脚本会拒绝写入 `/`、家目录、当前目录和符号链接；覆盖非 mailconf
产物的非空目录需要加 `--force`。支持 `--help` 和 `--version`。

## 测试

```bash
npm test          # Worker JS 测试，68 个
npm run test:py   # 脚手架 Python 测试，30 个
npm run test:all  # 全部
```

JS 测试只依赖 Node.js 内置模块（`node:test`、`node:crypto`），覆盖：

- 参数校验、IDN、端口和默认值
- `MAILCONF_CONFIG` JSON Secret 解析与优先级
- autoconfig / autodiscover XML 渲染
- MTA-STS 策略、TXT id 和 DNS TXT
- Worker 路由、Host 校验、HEAD / 405、配置错误
- 本地构建脚本

Python 测试只依赖标准库，覆盖：

- 脚手架输入校验、默认值和现有配置读取
- 固定选项菜单、高亮与方向键移动逻辑
- 加密方式与固定端口组合
- `wrangler.jsonc` / `.dev.vars` / `mailconf.config.json` 渲染和覆盖行为
- JSON Secret 中的完整参数

## 项目结构

```text
src/
├── config.js    # 环境变量 / MAILCONF_CONFIG 解析、校验和默认值
├── xml.js       # XML 节点构造与序列化
├── render.js    # autoconfig / autodiscover / MTA-STS / DNS TXT
└── index.js     # Worker 入口、路由和 Host 校验
scripts/
├── build.js     # 本地静态构建
└── scaffold.py  # 交互式生成 wrangler.jsonc / .dev.vars / JSON Secret
test/
├── *.test.js    # Worker 和构建脚本测试
└── test_scaffold.py
.gitea/workflows/sync-upstream.yml
.onedev-buildspec.yml
wrangler.jsonc
.dev.vars.example
.dev.vars                  # 本地开发配置（gitignored）
mailconf.config.json       # 脚手架生成的 JSON Secret（gitignored）
```

## CI/CD（上游同步）

仓库包含 Gitea Action 和 OneDev buildspec，用于把当前仓库的某个分支合并到
目标分支并推送到上游仓库。它们不负责 Cloudflare 部署；部署仍使用
`npm run deploy`。

### Gitea

Actions → Variables：

| 变量 | 说明 |
| --- | --- |
| `TARGET_BRANCH` | 目标分支，通常为 `main` |
| `GIT_IDENTITY` | 提交作者邮箱，例如 `lsk@example.com` |
| `UPSTREAM_REPO` | 上游仓库 HTTPS 地址 |
| `FORCE_PUSH` | 是否强制推送，默认 `false` |

Actions → Secrets：

| Secret | 说明 |
| --- | --- |
| `UPSTREAM_PASSWORD` | 上游仓库密码或访问令牌 |
| `GITEA_TOKEN` | 如平台未自动提供，需要配置的仓库访问令牌 |

运行：Actions → `Sync rc to main and push upstream` → 选择源分支 → Run。

### OneDev

Settings → Build → Job Properties：

| Property | 说明 |
| --- | --- |
| `SOURCE_BRANCH` | 源分支，通常为 `dev` |
| `TARGET_BRANCH` | 目标分支，通常为 `rc` |
| `GIT_IDENTITY` | 提交作者邮箱 |
| `UPSTREAM_REPO` | 上游仓库 HTTPS 地址 |
| `FORCE_PUSH` | 是否强制推送，必须显式设为 `false` |

Job Secrets：

| Secret | 说明 |
| --- | --- |
| `UPSTREAM_PASSWORD` | 上游仓库密码或访问令牌 |

运行：Builds → `Sync` → Run。

`UPSTREAM_REPO` 和密码需要按实际上游填写，不要提交到仓库。

## 说明与限制

- **一个 Worker 对应一个邮箱域名。** 多个域名请分别部署多个 Worker。
- 推荐只维护 `MAILCONF_CONFIG` JSON Secret；如果同时存在单独的 `MAIL_*`
  Secret，JSON 中的值优先。
- 默认只绑定子域，不绑定根域路径；如果主域是网站，不会拦截主站请求。
- MTA-STS 默认 `testing`。确认所有 MX 都支持 TLS 1.2+ 且证书正确后，再把
  `MAIL_MTA_STS_MODE` 改为 `enforce`。
- 未显式设置 `MAIL_MTA_STS_ID` 时，MTA-STS 策略或 MX 变化后 `_mta-sts` TXT
  的 `id` 会变化，需要同步更新 DNS。
- 静态 `autodiscover.xml` 无法按用户动态返回登录名；整域多用户场景下，
  如果客户端必须使用完整邮箱登录，需要额外的服务端逻辑。
- Worker 不保存任何邮箱密码。Secret 中只有域名、服务器地址等配置，这些
  信息本来也会通过 DNS 和 Autodiscover 公开。
- Host 校验用于避免误把配置返回给无关域名，不是安全边界；`*.workers.dev`
  和本地回环地址默认放行。
- 配置响应缓存 5 分钟；修改 Secret 后最多几分钟生效。
- 配置缺失或非法时 Worker 返回 `500`，具体原因通过 `npx wrangler tail` 查看。
- 旧版 Python CLI 已被 Worker 实现取代，历史版本可在 git 中查看。
