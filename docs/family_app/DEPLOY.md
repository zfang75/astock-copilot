# 家投研 AI · 云服务器部署指南（香港方案）

> 状态：容器、HTTPS、备份恢复已在本机 Docker 验证；**尚未部署到任何公网服务器**。
> 上线前逐项完成 `GO_LIVE_CHECKLIST.md`。

## 0. 已定方案

| 项目 | 选择 |
|---|---|
| 服务器 | 香港云服务器，Ubuntu 24.04，2 核 4 GB 起步，40 GB 硬盘 |
| 模型 | DeepSeek 为主，通义千问（Qwen）备用；不在服务器上使用 OpenAI |
| 域名 | 独立 .com 域名（香港服务器不需要 ICP 备案） |
| 代码 | GitHub 私有仓库，保留现有 git 历史 |

## 1. 模型配置

写在服务器的 `.env` 里（`.env.example` 末尾有模板）。

### DeepSeek（主用）

```
FAMILY_LLM_PROVIDER=deepseek
FAMILY_QUICK_MODEL=deepseek-flash
FAMILY_DEEP_MODEL=deepseek-v4-pro
DEEPSEEK_API_KEY=你的key
FAMILY_DEEPSEEK_QUICK_THINKING=disabled
```

- **提速**：`FAMILY_DEEPSEEK_QUICK_THINKING=disabled` 让分析师这一档关闭 DeepSeek 思考模式，最终决策仍用 V4 Pro 的默认思考。
  本机实测一次研究从约 21 分钟降到约 7 分钟、费用从 2.12 元降到 0.56 元（`MODEL_TEST.md` 第 6 节）。去掉这一行即恢复默认。

- ⚠️ `deepseek-chat`、`deepseek-reasoner` 已于 **2026-07-24 停用**，不要再用（原项目的部分示例仍写着它们）。
- DeepSeek 当前的 Flash 模型 ID 是 `deepseek-flash`（V4.1 Flash）；`/models` 已不再列出 `deepseek-v4-flash`
  （只是临时转发）。2026-11-12 实测发现 `deepseek-flash` 原先不在原项目的模型能力表里，结构化输出会被 API 以 400
  拒绝、全部退回自由文本；已按实测结果登记（`tradingagents/llm_clients/capabilities.py`），登记后通过。
  详见 `MODEL_TEST.md`。
- 价格分高峰 / 非高峰（高峰：周一至周五 UTC 01:00–04:00、06:00–10:00，即北京时间 09:00–12:00、14:00–18:00）。

### 通义千问（备用）

```
FAMILY_LLM_PROVIDER=qwen
FAMILY_QUICK_MODEL=qwen-flash
FAMILY_DEEP_MODEL=qwen-plus
DASHSCOPE_API_KEY=你的key
```

- **API Key 按区域绑定**：在哪个区域创建的 key，只能调用那个区域的接口，用错返回 401 `invalid_api_key`
  （阿里云百炼官方文档，2026-11-12 查询）。
- 原项目默认连**北京**旧地址 `https://dashscope.aliyuncs.com/compatible-mode/v1`。官方说明它「仍然可用」，
  但建议改用工作空间专属域名，未给停用日期。用北京区域的 key 时可以不设 `BACKEND_URL`。
- 用**香港**或**新加坡**区域的 key 时，必须设 `BACKEND_URL` 为控制台里显示的工作空间地址，格式：
  - 香港：`https://{WorkspaceId}.cn-hongkong.maas.aliyuncs.com/compatible-mode/v1`
  - 新加坡：`https://{WorkspaceId}.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1`
  以控制台显示为准；新加坡（国际）价格明显高于北京（见 `MODEL_TEST.md`）。
- 注意 `BACKEND_URL` 对当前选用的供应商生效；从 Qwen 切回 DeepSeek 时要把它清空。
- Qwen 不在原项目的模型能力表里，同样要先实测。

### 切换到备用模型

改 `.env` 里上面几行，然后：

```bash
docker compose -f docker-compose.family.yml --profile https up -d
```

服务器 `.env` 里**不要**留 `OPENAI_API_KEY`。

## 2. 服务器准备（Ubuntu 24.04）

1. **SSH**：只用密钥登录，`/etc/ssh/sshd_config` 里 `PasswordAuthentication no`、`PermitRootLogin no`。
2. **防火墙**：

   ```bash
   sudo ufw allow 22/tcp && sudo ufw allow 80/tcp && sudo ufw allow 443 && sudo ufw enable
   ```

   云厂商控制台的「安全组」也只放行 TCP 22、80、443。HTTP/3（UDP 443）已在 Caddyfile 关闭，compose 也不发布 UDP 端口。
   ⚠️ **Docker 发布的端口会绕过 UFW 规则**。本项目的网站容器只绑定 `127.0.0.1:8502`，所以 8502 不会暴露；
   **不要**把 `docker-compose.family.yml` 里的 `"127.0.0.1:8502:8502"` 改成 `"8502:8502"`（有测试把关）。
3. **Docker**：按 Docker 官方文档安装 Docker Engine 和 compose 插件（apt 仓库方式），并 `sudo systemctl enable docker`，
   保证重启后自动拉起（容器设置了 `restart: unless-stopped`）。
4. **交换分区**：4 GB 内存在构建镜像时比较紧，建议加 2 GB swap：

   ```bash
   sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
   echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
   ```

5. **时区**：网站内部一律按北京时间判断交易时段，与服务器时区无关；但 cron 备份按服务器时区触发：

   ```bash
   sudo timedatectl set-timezone Asia/Hong_Kong
   ```

6. **自动安全更新**：`sudo apt install unattended-upgrades`。
7. **域名**：A 记录解析到服务器 IP。Caddy 申请证书需要公网能访问到服务器的 80 端口。

## 3. 代码：GitHub 私有仓库

本地（只需一次）：

```bash
git remote add origin git@github.com:<你的用户名>/<仓库名>.git
git push -u origin main
```

推送前已核对（`GO_LIVE_CHECKLIST.md` 第 1 节）：跟踪的文件和完整 git 历史里没有密钥、数据库、用户数据、备份。
服务器拉代码建议用**只读 Deploy Key**，不要把个人 GitHub 账号的密钥放到服务器上。

## 4. 部署

```bash
git clone git@github.com:<你的用户名>/<仓库名>.git family-copilot && cd family-copilot
cp .env.example .env    # 按第 1 节填模型；再填 FAMILY_DOMAIN（FAMILY_ACME_EMAIL 可选）
chmod 600 .env
docker compose -f docker-compose.family.yml --profile https up -d --build
docker compose -f docker-compose.family.yml exec family python -m family_app.auth.cli init-admin
```

然后用手机浏览器打开 `https://你的域名`。

## 5. 上线后在服务器上实测（家人使用前）

香港网络到各数据源、到模型接口的情况只能在服务器上测。脚本在仓库的 `scripts/` 下，不在镜像里，运行时挂载进去：

```bash
B="docker compose -f docker-compose.family.yml run --rm -v $PWD/scripts:/scripts:ro --entrypoint python family /scripts/family_benchmark.py"
$B sources                                                   # 数据源连通性（不调用模型）
$B probe --provider deepseek --models deepseek-flash,deepseek-v4-pro
$B research --provider deepseek --quick deepseek-flash --deep deepseek-v4-pro --quick-thinking disabled --label 提速 --out /data/bench
```

结果会打印出来，并保存在数据卷的 `/data/bench/`。判读方法见 `MODEL_TEST.md`。
⚠️ 如果 `sources` 显示通达信不可用：每次研究会多出约 2～3 分钟的探测时间（本机海外网络实测 144～176 秒），
数据会自动改用新浪。这种情况在 `.env` 里加 `FAMILY_SKIP_MOOTDX=1` 跳过探测。通达信能连上时**不要**设：
它还提供股东 / 内部人数据等新浪没有的内容。

## 6. 备份与恢复（已在本机做过完整演练）

数据都在名为 `family_data` 的 Docker 数据卷里（数据库、每人的研究文件、备份）。

**每天自动备份**（`crontab -e`，服务器时区为 Asia/Hong_Kong 时是凌晨 3:30）：

```
30 3 * * * cd /path/to/family-copilot && docker compose -f docker-compose.family.yml exec -T family python -m family_app.ops.backup create >> backup.log 2>&1
```

备份保存在数据卷的 `backups/` 下，默认保留 14 份（`FAMILY_BACKUP_KEEP`）。**同一台机器上的备份防不了服务器丢失**，
要定期复制到别处（另一台电脑或对象存储）：

```bash
docker compose -f docker-compose.family.yml cp family:/data/backups ./offsite-backups
```

**在同一台服务器上恢复**（会先把当前数据库另存一份）：

```bash
docker compose -f docker-compose.family.yml exec family python -m family_app.ops.backup list
docker compose -f docker-compose.family.yml stop family
docker compose -f docker-compose.family.yml run --rm --entrypoint python family -m family_app.ops.backup restore family-20261112-033000.db
docker compose -f docker-compose.family.yml start family
```

**换一台新服务器恢复**（演练过的流程：原环境连同数据卷整个删除后，在全新环境里恢复，账户、密码、持仓、
报告、追问、风险设置全部还原）：

```bash
docker compose -f docker-compose.family.yml --profile https up -d --build      # 新服务器先正常部署
docker compose -f docker-compose.family.yml exec family mkdir -p /data/backups
docker compose -f docker-compose.family.yml cp ./offsite-backups/backups/family-20261112-033000.db family:/data/backups/
docker compose -f docker-compose.family.yml stop family
docker compose -f docker-compose.family.yml run --rm --entrypoint python family -m family_app.ops.backup restore family-20261112-033000.db
docker compose -f docker-compose.family.yml start family
```

## 7. 更新

```bash
docker compose -f docker-compose.family.yml exec -T family python -m family_app.ops.backup create
git pull
docker compose -f docker-compose.family.yml --profile https up -d --build
```

Caddy 挂载的是整个 `deploy/` 目录，改了 `deploy/Caddyfile` 或 `deploy/sites/` 之后用下面这条平滑重载（不中断）：

```bash
docker compose -f docker-compose.family.yml exec caddy caddy reload --config /etc/caddy/Caddyfile
```

⚠️ 旧版本把 `deploy/Caddyfile` 作为单个文件挂载。单文件挂载绑的是文件 inode，解压 / `git pull` 换掉文件后，
Caddy 会一直读旧配置，改了也不生效（2026-11-13 实测）。从单文件挂载升级到目录挂载时要重建一次 Caddy 容器
（`up -d` 会自动重建，约 1 秒中断）。

## 7a. 备用 IP 入口（某些地区按域名拦截时）

**背景（2026-11-13 实测）**：福建电信 / 联通对带 `jiatouyan.com` 的连接（TLS SNI 或 HTTP Host）注入伪造 RST，
浏览器显示 `CONNECTION_RESET`；其他省份正常。只用 IP 访问时浏览器不发 SNI，能打开。
这类拦截与服务器防火墙、Caddy 无关，诊断方法见下面「判断是不是被拦截」。

**开启**：在 `.env` 里加一行，然后 `docker compose -f docker-compose.family.yml --profile https up -d`：

```
FAMILY_PUBLIC_IP=服务器公网IP
```

- 家人改用 `https://服务器公网IP` 访问。证书是 Let's Encrypt 的 IP 证书（只有 shortlived，约 6 天），Caddy 自动续期。
- 站点配置在 `deploy/sites/ip-entry.caddy`；不设 `FAMILY_PUBLIC_IP` 时不会导入它，域名站点完全不受影响。
- 证书链根是 ISRG Root X2。很老的安卓手机或用系统证书库的国内浏览器可能不信任；出现「连接不是私密连接」时不要点继续，
  可以在 `ip-entry.caddy` 的 `tls` 里加 `key_type rsa2048` 改用 RSA 证书（根是兼容性更广的 ISRG Root X1）。
- 申请次数限制：同一个 IP 每周最多 5 张。调试时先在 `issuer acme` 里加
  `dir https://acme-staging-v02.api.letsencrypt.org/directory` 用测试环境。
- **换签发方或改 profile 不会自动重签**：Caddy 会一直用已有证书到续期。要立即生效，删掉
  `/data/caddy/certificates/<签发方>/<IP>/` 再 `restart caddy`（只影响 IP 入口）。

**检查证书**（建议每天跑一次，不合格时退出码为 1）：

```bash
docker compose -f docker-compose.family.yml exec -T family python -m family_app.ops.certcheck
```

**关闭**：删掉 `.env` 里的 `FAMILY_PUBLIC_IP`，再 `up -d`。

**判断是不是被拦截**：在服务器上抓包（`sudo tcpdump -n -v "tcp port 443 and (tcp[13] & 4 != 0 or tcp[13] == 2)"`），
看来自家人 IP 的 RST：真实客户端的包 TTL 基本固定；**TTL 乱跳、出现在 TLS ClientHello 之后的 RST 是线路注入的**。

## 8. 常用排查

```bash
docker compose -f docker-compose.family.yml --profile https ps        # 状态与健康检查
docker compose -f docker-compose.family.yml logs --tail 100 family    # 网站日志（不含持仓与密码）
docker stats --no-stream                                              # 内存占用（网站容器上限 2 GB）
```
