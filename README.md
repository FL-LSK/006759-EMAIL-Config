# EMAIL-CONF

邮件服务自动配置相关文件与工具。

## 目录结构

```text
.
├── .gitea/workflows/sync-upstream.yml
├── .onedev-buildspec.yml
├── .gitignore
└── ...
```

## 使用

按仓库内文档安装和运行。

## CI/CD

本仓库包含 Gitea Action 与 OneDev buildspec，用于上游同步：

- `.gitea/workflows/sync-upstream.yml`
- `.onedev-buildspec.yml`

Gitea 侧需要配置 Actions Variables/Secrets，OneDev 侧需要配置 Job Properties/Job Secrets。具体配置见仓库初始化技能说明。
