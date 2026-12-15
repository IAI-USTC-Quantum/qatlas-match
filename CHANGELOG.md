# Changelog

本文件格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)；
pre-1.0 期间采用 SemVer（feat → minor，fix → patch）。

## Unreleased

## v0.1.1rc1 (2026-12-15)

- 可选的 PostgreSQL 标题指纹索引加速同词异序查询。安装前或回退后自动使用原查询，匹配连接仍只读。
- 候选超限时明确报告截断，不再将不完整的结果视为唯一命中。
- 参照 README 的在线安装和回退步骤。候选镜像不更新稳定版 latest。

## v0.1.0 (2026-09-12)

### Feat

- **首版**：高精度论文身份匹配微服务。按 qatlas-id / DOI / arXiv id / OpenAlex id /
  论文 URL / 标题判定是否在 qatlas 入库范围内，命中返回统一 `qa_…` id。
- **归一化严格对齐主仓**：DOI（小写 + 7 种 URL 前缀剥离）、arXiv（`arXiv:` 前缀 +
  小写 + `vN` 版本剥离）、OpenAlex（trim + 前缀剥离、大小写兼容比较）、标题（小写 +
  字母数字切词，**每个单词都必须匹配**，顺序无关）——逐条镜像
  `internal/paperassets` / `internal/registry` 的 Go 实现。
- **URL 匹配白名单**：仅 arxiv.org（abs/pdf）、doi.org、openalex.org 三类域名化归为
  内嵌标识符，其余 URL 一律不匹配。
- **合并论文透明解析**：`merged_into:<survivor>` 链（含多跳）一路追到幸存者，返回
  规范 qatlas-id。
- **只读数据库访问**：psycopg3 连接级 `default_transaction_read_only=on`；DOI/arXiv
  优先走 `paper_identities` 身份表（merge 后永远指向幸存者），UNIQUE 列兜底。
- **FastAPI 服务**：`GET /healthz`（永不鉴权）+ `POST /v1/match`（Bearer
  service_token）；`~/.qatlas/match.yaml` / `/etc/qatlas-match/config.yaml` 唯一配置源。
- **CLI 插件**：注册 `qatlas match`（entry point 组 `qatlas.plugins`，协议 v2），
  server 模式走 qatlasd `POST /api/papers/match`（用户 PAT），`--direct` 就地连库；
  grep 风格退出码（0 命中 / 1 全 miss / 2 用法错误）。
- **发布管线**：tag `vX.Y.Z` 驱动 release.yml → ghcr 多架构镜像 `qatlas-match`。
