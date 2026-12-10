# 凭据记录模板（提交作品时随仓库提供，仅含占位符）

> 本文件可提交到 Git，只写变量名与用途，不写真实值。
> 真实值请写入同目录的 `credentials.md`（已被 `.gitignore` 忽略，不会进入 Git）。

## 1. 数据库

| 变量 | 用途 | 当前值来源 | 说明 |
| --- | --- | --- | --- |
| `MYSQL_USER` | MySQL 账号 | `.env` | 建议使用非 root 账号 |
| `MYSQL_PASSWORD` | MySQL 密码 | `.env` | 必填，无默认值 |
| `CLICKHOUSE_USER` | ClickHouse 账号 | `.env` | 默认 `default` |
| `CLICKHOUSE_PASSWORD` | ClickHouse 密码 | `.env` | 必填 |
| `MYSQL_ROOT_PASSWORD` | MySQL root | 由 `MYSQL_PASSWORD` 注入 | 仅初始化数据卷时生效 |

## 2. 对象存储

| 变量 | 用途 | 说明 |
| --- | --- | --- |
| `MINIO_ACCESS_KEY` | MinIO 账号 | 默认 `minioadmin`，建议修改 |
| `MINIO_SECRET_KEY` | MinIO 密码 | 必填，长度 ≥ 8 |

## 3. 认证

| 变量 | 用途 | 说明 |
| --- | --- | --- |
| `AUTH_USERS` | 账号:密码:角色 | 代码与模板均无默认账号 |
| `JWT_SECRET` | JWT 签名密钥 | 必填；生成方式 `openssl rand -hex 32` |

## 4. 第三方 API

| 变量 | 用途 | 说明 |
| --- | --- | --- |
| `ARK_API_KEY` | 火山方舟大模型 | 留空则不启用语义分类 |

## 5. 轮换与登记

- 任何曾经写入提交、截图、日志或对外分享的密钥，都应视为已泄露并立即轮换。
- 轮换后请同步更新 `.env` 与本目录 `credentials.md`，并在下表登记。

| 日期 | 凭据 | 操作 | 原因 |
| --- | --- | --- | --- |
|  |  |  |  |
