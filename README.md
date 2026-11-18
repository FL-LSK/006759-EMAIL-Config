# mailconf.py

根据域名和邮件服务器信息，生成 4 个关键配置文件：

- `config-v1.1.xml`：Thunderbird autoconfig
- `autodiscover.xml`：Outlook Autodiscover
- `mta-sts.txt`：MTA-STS 策略
- `dns-txt.txt`：MTA-STS / TLS-RPT 的 DNS TXT 记录

脚本只写文件，不启动服务，不监听端口。仅依赖 Python 标准库（3.10+）。

## 用法

```bash
python3 mailconf.py \
  --domain example.com \
  --imap-host imap.example.com \
  --smtp-host smtp.example.com \
  --mx mx1.example.com \
  --tlsrpt tlsrpt@example.com \
  -o example.com-mailconf
```

输出：

```text
example.com-mailconf/
├── webroot/
│   ├── mail/config-v1.1.xml
│   ├── .well-known/autoconfig/mail/config-v1.1.xml
│   ├── autodiscover/autodiscover.xml
│   └── .well-known/mta-sts.txt
└── dns-txt.txt
```

## 常用参数

| 参数 | 说明 | 默认 |
| --- | --- | --- |
| `--domain` | 邮箱域名，必填 | — |
| `--display-name` | 客户端显示名 | 域名 |
| `--incoming` | `imap`、`pop3`、`both` | `imap` |
| `--imap-host` / `--imap-port` / `--imap-socket` | IMAP 配置 | `imap.<domain>` / 993 / `SSL` |
| `--pop3-host` / `--pop3-port` / `--pop3-socket` | POP3 配置 | `pop3.<domain>` / 995 / `SSL` |
| `--smtp-host` / `--smtp-port` / `--smtp-socket` | SMTP 配置 | `smtp.<domain>` / 587 / `STARTTLS` |
| `--username` | 登录名模板 | `%EMAILADDRESS%` |
| `--auth` | 认证方式 | `password-cleartext` |
| `--email` | 静态 Autodiscover 的固定登录名 | 不写入 |
| `--mx` | MX 主机，可重复或用逗号分隔 | 必填（除非 `--no-mta-sts`） |
| `--mta-sts-mode` | `testing`、`enforce`、`none` | `testing` |
| `--max-age` | 策略缓存秒数 | testing 86400，enforce 604800 |
| `--tlsrpt` | TLS 报告邮箱 | 不生成记录 |
| `-o` / `--output` | 输出目录 | `<domain>-mailconf` |
| `--force` | 覆盖已有 mailconf 输出目录 | 否 |

`--imap-socket`、`--pop3-socket`、`--smtp-socket` 可选
`SSL`、`STARTTLS`、`plain`（大小写均可）；不填时 IMAP/POP3 默认 `SSL`，
SMTP 默认 `STARTTLS`。

多个 MX 两种写法都可以：

```bash
--mx hzmx01.mxmail.netease.com --mx hzmx02.mxmail.netease.com
--mx hzmx01.mxmail.netease.com,hzmx02.mxmail.netease.com
```

不需要 MTA-STS 时：

```bash
python3 mailconf.py --domain example.com --no-mta-sts
```

## 文件放哪里

| 文件 | 发布地址 |
| --- | --- |
| `webroot/mail/config-v1.1.xml` | `https://autoconfig.<domain>/mail/config-v1.1.xml` |
| `webroot/.well-known/autoconfig/mail/config-v1.1.xml` | `https://<domain>/.well-known/autoconfig/mail/config-v1.1.xml` |
| `webroot/autodiscover/autodiscover.xml` | `https://autodiscover.<domain>/autodiscover/autodiscover.xml` 或 `https://<domain>/autodiscover/autodiscover.xml` |
| `webroot/.well-known/mta-sts.txt` | `https://mta-sts.<domain>/.well-known/mta-sts.txt` |

`dns-txt.txt` 中的记录添加到 DNS。

## 说明

- MTA-STS 默认 `testing`，确认所有 MX 支持 TLS 1.2+ 且证书正确后，再用
  `--mta-sts-mode enforce`。
- 静态 `autodiscover.xml` 默认不写 `<LoginName>`；单邮箱可加
  `--email user@example.com`。整域用户如果必须用完整邮箱登录，静态 XML 无法按用户
  动态返回，需要自行处理。
- `_mta-sts` TXT 的 `id` 默认取策略内容哈希，策略变化后会自动变化。

## 测试

```bash
python3 -m unittest -v
```
