# Linux 单机部署骨架

这里提供供审阅和预发布环境验证的 Docker Compose 配置。当前开发主机没有 Docker 或 Caddy；本轮完成 YAML 解析、网络与持久卷配置静态检查、初始化脚本 shell 语法检查，以及本机 Uvicorn 中间件的代理地址信任验证。没有构建容器、启动服务、申请证书或迁移数据。它不代表已经具备生产上线条件。原 `compose.yaml` 仍用于本地 PostgreSQL 开发，保持不变。

## 服务与数据

| 服务 | 配置 | 持久数据 |
| --- | --- | --- |
| `caddy` | 公网仅发布 80、443 TCP 与 443 UDP；域名自动 HTTPS | `caddy_data` 证书及密钥，`caddy_config` |
| `api` | UID/GID 10001、只读根文件系统、单进程、没有宿主机端口映射 | `robot_private` 保留删除账本及其 WAL 文件，`ROBOT_SECRETS_DIR` 单独保存模型主密钥 |
| `postgres` | pgvector/PostgreSQL 17；仅在内部数据库网络可达 | `robot_postgres` |

`ROBOT_DEMO_MODE=false` 禁止演示账号登录，服务使用各用户单独保存的 Key，不配置共享模型 Key。每个用户先取得独立连接口令，再通过手机的 HTTPS 设置入口验证并保存自己的 Key。API 默认使用关键词检索；镜像没有安装或下载本地 embedding 模型，不能把开发机的混合检索评测结果套用于这套配置。

应用数据库角色 `robot` 不是超级用户。`init-postgres.sh` 在空数据库卷首次初始化时创建角色和 `vector` 扩展；API 仍需要创建/修改自身表的权限，以运行现有 Alembic 迁移。以后修改环境文件中的密码不会自动修改已有数据库角色，已有卷的账号轮换必须单独执行并验证。[PostgreSQL 官方镜像说明](https://hub.docker.com/_/postgres)

API 只信任 Caddy 的固定地址 `172.30.246.2` 提供的代理头。Caddy 直接面对客户端，并覆盖 `X-Forwarded-Proto`、`X-Forwarded-For`，不信任客户端传入的代理链。部署网段若冲突，应一并调整 `edge` 子网、两个服务的固定地址和 API `--forwarded-allow-ips`。不要改成 `*` 或整个私网。如果前面新增 CDN/负载均衡器，需要重新设计并验证代理信任范围。[Caddy 代理头规则](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)

Caddy 对 `text/event-stream` 自动及时刷新。本配置不设置 `flush_interval -1`，因为该模式可能在客户端断开后继续上游请求；真实代理后的停止回复和切后台仍需验收。[Caddy 流式传输说明](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)

## 在目标 Linux 主机准备配置

需要 Docker Engine、Compose v2、可用域名、域名 A/AAAA 记录指向这台主机，以及可从公网访问的 80/443 端口。检查已有服务及 `172.30.246.0/24` 是否冲突。Caddy 需要出站访问证书机构，API 需要出站访问 DeepSeek；数据库网络标记为 `internal`。[Docker 网络隔离](https://docs.docker.com/reference/compose-file/networks/)、[Caddy 自动 HTTPS 条件](https://caddyserver.com/docs/automatic-https)

在仓库根目录创建 `.env.production`，权限设为 600。它已被项目 `.gitignore` 和 Docker 构建上下文排除。下面的说明文字必须替换为实际配置，仓库没有提供可用密码或域名：

```dotenv
ROBOT_DOMAIN=填写你的公开域名，不带https前缀或路径
ROBOT_ACME_EMAIL=填写证书联系邮箱
ROBOT_POSTGRES_ADMIN_PASSWORD=填写独立的高强度数据库管理员密码
ROBOT_POSTGRES_PASSWORD=填写独立的至少32位随机URL安全数据库应用密码
```

例如在可信终端运行 `python3 -c 'import secrets; print(secrets.token_hex(32))'`，为两个数据库密码分别生成不同值。应用密码仅接受字母、数字、`_`、`-`，用于避免连接 URL 中特殊字符的歧义。不要复用连接口令或用户的 DeepSeek Key。

这个骨架通过容器环境注入数据库密码，具有宿主机或 Docker 管理权限的人可以读取它们；它尚未接入外部 secret manager。不要分享完整的 `docker compose config` 输出，静态检查用 `config --quiet`。更严格的部署可采用文件 secrets，但需要同时补充应用读取方式，不能只在 Compose 中替换变量。[Docker secrets 说明](https://docs.docker.com/compose/how-tos/use-secrets/)

## 待在预发布环境执行的步骤

以下命令是操作说明，本轮没有执行。均从仓库根目录运行，且不要将开发版与此配置叠加启动。

```sh
docker compose --env-file .env.production -f infra/compose.production.yaml config --quiet
docker compose --env-file .env.production -f infra/compose.production.yaml build api
docker compose --env-file .env.production -f infra/compose.production.yaml run --rm --no-deps caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
docker compose --env-file .env.production -f infra/compose.production.yaml up -d
docker compose --env-file .env.production -f infra/compose.production.yaml ps
docker compose --env-file .env.production -f infra/compose.production.yaml exec api robot create-user --name '用户名称'
```

最后一条命令会输出该用户的连接口令，应通过私密渠道交给对应用户；不要让多人共用。实际启动会在 PostgreSQL 中执行现有迁移，但不会读取或搬迁本机 SQLite 数据。`depends_on: service_healthy` 只负责启动依赖等待，API `/healthz` 也不是完整的数据库、密钥或模型可用性检查。[Compose 启动依赖](https://docs.docker.com/compose/how-tos/startup-order/)

上线前需固定并记录镜像 digest，验证 Linux 依赖安装和迁移。当前 `python:3.12-slim-bookworm`、`pgvector/pgvector:pg17`、`caddy:2-alpine` 是可变标签；Python 依赖使用现有 `requirements.lock` 约束，仅安装后端运行依赖。根 `.dockerignore` 使用允许列表，构建时不包含 `.env`、私人数据、Git 历史或手机签名材料。[Docker 构建最佳实践](https://docs.docker.com/build/building/best-practices/)

## 上线前仍需完成

- 在目标 Linux 主机执行容器构建、权限、数据库迁移、TLS 签发与续期检查，确认数据库和 API 端口没有直接暴露；从公网实际验证代理头伪造不能绕过 Key 上传的 HTTPS 限制。
- 完成 HTTPS 路径下的多用户 Key 隔离、流式回复、停止/断网恢复、任务重启与容量验收，补充限流、配额、运行监控和告警。
- 确定 SQLite 到 PostgreSQL 的数据迁移方案，并核对用户、会话、记忆、删除账本和加密 Key 的完整性；本配置不会自动迁移已有数据。
- 设计并实际演练 PostgreSQL 备份与恢复。现有 `robot backup/restore` 仅支持 SQLite，不能用于这套 PostgreSQL 服务。
- 升级前按 [v9 升级步骤](../docs/operations.md#v9-联网来源与隐私保护)将原主密钥复制到密钥挂载目录。PostgreSQL 默认使用 `infra/secrets-postgres`，属主为 10001。分别保全 PostgreSQL 一致性备份、独立主密钥及最新的 `robot_private` 删除账本。运行中的 SQLite 账本应采用一致性备份或维护窗口。恢复较早数据库时需要保留最新的删除账本并验证重放，防止已删除内容复活。
- 将备份加密保存到受控的异机位置，制定恢复目标、口令轮换和灾难恢复流程；本轮未创建备份任务或声称通过恢复演练。

不要使用 `docker compose down -v` 作为例行重启，它会删除命名卷。这个模板关闭 Caddy 管理 API；配置变更需通过受控重建/重启生效，操作时需考虑正在进行的聊天请求。

## 保留现有 SQLite 的公网部署

`compose.public.yaml` 和 `Caddyfile.public` 提供另一套单机配置，适合把已有开发数据迁移到资源较少、已经运行 Nginx 的服务器。它与上面的 PostgreSQL 配置分别运行，不叠加使用。

这套配置只发布 443 TCP/UDP；既有 Nginx 继续占用 80。Caddy 使用 TLS-ALPN-01 自动申请及续签证书，因此公网必须能访问 TCP 443。`/robot/*` 转发给应用，其余 HTTPS 路径转发到宿主机 Nginx；手机服务地址填写 `https://域名/robot`。公网入口没有连接口令时拒绝业务请求，演示账号禁用。

在发布目录根部准备权限为 600 的 `.env.public`：

```dotenv
ROBOT_DOMAIN=填写已解析到服务器的域名
ROBOT_RELEASE=填写本次发布编号
ROBOT_UID=填写部署账号的Linux用户ID
ROBOT_GID=填写部署账号的Linux组ID
ROBOT_CADDY_IMAGE=填写已经验证的Caddy镜像及sha256摘要
```

执行以下命令前，先按 [v9 升级步骤](../docs/operations.md#v9-联网来源与隐私保护)准备两个挂载目录。配置 `ROBOT_PRIVATE_DIR` 指向挂载好的加密数据卷（默认 `infra/private`），保留 `robot.db`、`deletion-ledger.sqlite` 及其 WAL。用 `ROBOT_SECRETS_DIR` 指定独立密钥位置（默认 `infra/secrets`），保存原来的 `model-keys.key` 和备份密钥 `backup.key`。两者均由应用 UID/GID 访问。不要直接复制仍在写入的数据库。设 `ROBOT_WEB_SEARCH_ENABLED=false` 可在整个实例停用网页查询。

```sh
docker compose --env-file .env.public -f infra/compose.public.yaml config --quiet
docker compose --env-file .env.public -f infra/compose.public.yaml build api
docker compose --env-file .env.public -f infra/compose.public.yaml up -d
docker compose --env-file .env.public -f infra/compose.public.yaml ps
```

该配置限制 API 和 Caddy 内存，使用关键词记忆检索；不加载本地 embedding 模型。聊天、记忆、账号和加密的个人 Key 保存在服务器，手机通过公网 HTTPS 访问，电脑无需继续运行。容器配置 `unless-stopped`；正常重启主机后由 Docker 恢复服务。已有发布目录和主库快照应保留，用于回滚；不要在云端开始接收新消息后直接切回旧电脑数据库。

上线验收需分别检查可信 TLS、原账号鉴权、历史和记忆迁移、个人 Key 状态、真实模型流式完成，以及手机 Wi-Fi、移动流量两条实际访问路径。`/healthz` 成功只代表后端在线，不能替代模型余额及手机网络验收。
