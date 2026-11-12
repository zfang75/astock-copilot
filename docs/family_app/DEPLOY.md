# 家投研 AI · 云服务器部署指南

> 状态：容器与 HTTPS 配置已在本机 Docker 验证；**尚未部署到任何公网服务器**。
> 公网上线前必须完成文末的「上线前安全检查」。

## 1. 先做两个决定：服务器放在哪里、用哪个模型

这两件事互相牵制：

- OpenAI 的 API **不对中国大陆和香港开放**，大陆服务器也难以稳定访问。
- 大陆云服务器用域名对外提供网站，需要先做 **ICP 备案**（通常数周）。
- 原项目的数据源（通达信、东方财富、新浪、财联社）在海外网络下**部分不可用**：
  在芝加哥实测通达信全部连不上、财联社失败，每次研究缺 3 项数据。

| 方案 | 服务器 | 模型 | 备案 | 数据完整度 | 家人在国内访问 |
|---|---|---|---|---|---|
| A | 中国大陆 | 国产模型（DeepSeek / 通义千问） | **需要** | 最好 | 最快 |
| B | 香港 | 国产模型（DeepSeek / 通义千问） | 不需要 | 预计较好，需实测 | 较快 |
| C | 新加坡 / 日本 | OpenAI | 不需要 | 预计部分缺失，需实测 | 一般，可能不稳定 |

切换模型只需改 `.env`，代码不用动，例如：

```
FAMILY_LLM_PROVIDER=deepseek
FAMILY_DEEP_MODEL=deepseek-chat
FAMILY_QUICK_MODEL=deepseek-chat
DEEPSEEK_API_KEY=...
```

换模型后要重新跑一次真实研究，确认工具调用和中文输出正常（原项目 README 提到部分轻量模型工具调用不稳定）。

**服务器配置建议**：2 核 CPU、4 GB 内存、40 GB 硬盘起步。研究串行执行，主要开销在调用模型，本机算力要求不高。

## 2. 服务器准备（以 Ubuntu 22.04/24.04 为例）

1. 只用 SSH 密钥登录，关闭密码登录与 root 远程登录。
2. 防火墙只开 22、80、443：

   ```bash
   sudo ufw allow 22/tcp && sudo ufw allow 80/tcp && sudo ufw allow 443 && sudo ufw enable
   ```

   云厂商控制台的「安全组」也要做同样的限制。**不要开放 8502。**
3. 安装 Docker（官方文档的 `get.docker.com` 脚本或发行版的 docker 包）。
4. 域名的 A 记录解析到服务器 IP。

## 3. 部署

```bash
git clone <你的私有仓库地址> family-copilot && cd family-copilot
cp .env.example .env        # 填模型 API Key、FAMILY_DOMAIN、FAMILY_ACME_EMAIL
chmod 600 .env
docker compose -f docker-compose.family.yml --profile https up -d --build
docker compose -f docker-compose.family.yml exec family python -m family_app.auth.cli init-admin
```

然后用手机浏览器打开 `https://你的域名`。Caddy 会自动申请并续期证书。

⚠️ 仓库必须是**私有**的。`.env`、`family_data/` 已被 `.gitignore` 和 `.dockerignore` 排除，不会进仓库或镜像。

## 4. 备份

数据都在名为 `family_data` 的 Docker 数据卷里（数据库、每人的研究文件、备份）。

每天自动备份（服务器上 `crontab -e`）：

```
30 3 * * * cd /path/to/family-copilot && docker compose -f docker-compose.family.yml exec -T family python -m family_app.ops.backup create >> backup.log 2>&1
```

备份保存在数据卷的 `backups/` 下，默认保留 14 份（`FAMILY_BACKUP_KEEP`）。**同一台机器上的备份防不了服务器丢失**，还要定期把它复制到别处：

```bash
docker compose -f docker-compose.family.yml cp family:/data/backups ./offsite-backups
```

然后把 `offsite-backups/` 传到另一台机器或对象存储。

恢复（会先把当前数据库另存一份）：

```bash
docker compose -f docker-compose.family.yml exec family python -m family_app.ops.backup list
docker compose -f docker-compose.family.yml stop family
docker compose -f docker-compose.family.yml run --rm --entrypoint python family -m family_app.ops.backup restore family-20261112-033000.db
docker compose -f docker-compose.family.yml start family
```

## 5. 更新

```bash
git pull
docker compose -f docker-compose.family.yml --profile https up -d --build
```

更新前先手动做一次备份。

## 6. 上线前安全检查

逐项确认后才能对家人开放：

- [x] 独立安全审查的问题已修复（见 `SECURITY_REVIEW.md`，2026-11-12）
- [ ] 全量测试 0 failed
- [ ] 8502 端口从公网不可达（只有 80/443）
- [ ] `https://` 证书有效，`http://` 自动跳转到 HTTPS
- [ ] 响应头里有 `Strict-Transport-Security`、`X-Frame-Options: DENY`
- [ ] 管理员密码足够长，且只有管理员知道
- [ ] 用两个账户实测：互相看不到持仓、报告
- [ ] 连续输错 5 次密码会锁定
- [ ] 刻意制造一次错误（例如临时填错 API Key），页面只显示中文提示、没有堆栈
- [ ] 备份能生成，并在另一台机器上成功恢复过一次
- [ ] 模型 API 设置了**用量上限 / 预算提醒**（在模型供应商的控制台里设置）
