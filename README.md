# qatlas-match — QuantumAtlas 的高精度论文身份匹配微服务

[QuantumAtlas](https://github.com/IAI-USTC-Quantum/QuantumAtlas) · [CLI](https://github.com/IAI-USTC-Quantum/qatlas-cli) · [Discovery 客户端](https://github.com/IAI-USTC-Quantum/qatlas-discovery) · [Search 检索](https://github.com/IAI-USTC-Quantum/qatlas-search) · [Apache-2.0](LICENSE)

给定 qatlas-id、DOI、arXiv id、OpenAlex id、论文 URL 或标题，判定该工作**是否已在 qatlas 入库**，
命中则返回统一的 qatlas-id（`qa_…`）。与 qatlas-search 的本质区别：match **只在内部数据库**
（PostgreSQL papers registry）里查找可能的条目，不做任何外部检索；匹配精度优先，宁缺毋滥。

## 匹配规则（全部是精确匹配，只允许极简归一化）

| kind | 归一化（按序） | 匹配 |
|---|---|---|
| qatlas-id | `strip()` + 小写 | `papers.paper_id` 精确等值 |
| doi | `strip()` + 小写 + 剥离 `https://doi.org/` 等 7 种前缀（一次） | 身份表 `doi:<norm>` → `papers.doi` 精确等值 |
| arxiv | `strip()` + 剥 `arXiv:` 前缀（大小写不敏感）+ 小写 + 去尾部 `vN` 版本 | 身份表 `arxiv:<bare>` → `papers.arxiv_id` 精确等值 |
| openalex | `strip()` + 剥 `openalex.org/` URL / `openalex:` 前缀 | `lower(papers.openalex_id)` 等值（大小写兼容） |
| url | 仅识别 arxiv.org（`/abs/`、`/pdf/`）、doi.org、openalex.org 三类域名 | 化归为内嵌标识符后按上述规则匹配 |
| title | 小写 + 按字母数字切词 | **每个单词都必须匹配**（token 多重集相等，顺序无关）；可选 `--author`/`--year` 消歧 |

归一化逐条镜像主仓 Go 实现（`internal/paperassets/doi.go`、`path.go`、`parse.go`、
`internal/registry/identity.go`），保证与库内存储形态一致。**没有**模糊匹配、别名展开或
percent-decode：要么归一化后与存储值完全相等，要么不匹配。

已合并论文（`status = merged_into:<survivor>`）会被透明解析到幸存者，返回的 qatlas-id
永远是当前规范 id。

## 架构

```
qatlas match (CLI, 用户 PAT)  →  qatlasd POST /api/papers/match  →  qatlas-match:8601 POST /v1/match
                                                                      └─ 只读 SQL → PostgreSQL papers registry
```

微服务只走内网（compose 不做端口映射，接 external `shared-infra` 网络）；用户级鉴权
（PAT + `papers:read` scope）全部在 qatlasd 完成，微服务侧用共享 `service_token`
（`Authorization: Bearer …`）鉴权。数据库连接在服务端强制 `default_transaction_read_only=on`。

## 接口协议

`POST /v1/match`：

```json
{
  "inputs": ["2401.12345", "https://doi.org/10.1103/PhysRevLett.123.070501"],
  "doi": null, "arxiv_id": null, "openalex_id": null, "qatlas_id": null,
  "url": null, "title": null, "author": null, "year": null
}
```

`inputs` 逐条自动识别 kind；typed 字段强制 kind。响应：

```json
{
  "results": [
    {
      "input": "2401.12345", "kind": "arxiv", "normalized": "2401.12345",
      "matched": true, "qatlas_id": "qa_01h2…", "method": "arxiv_exact",
      "ambiguous": false,
      "paper": {"paper_id": "qa_01h2…", "title": "…", "year": 2024,
                 "status": "ready", "has_md": true, "doi": "…", "arxiv_id": "…"},
      "candidates": [], "truncated": false, "reason": null
    }
  ]
}
```

标题命中多篇时 `matched=true, ambiguous=true`，`candidates` 列出候选，`truncated=true` 表示结果不完整（用
`--author`/`--year` 消歧）。`GET /healthz` 永不鉴权，返回 `{"status","db","version"}`。

## 配置

唯一配置源是 YAML 文件（无环境变量），按序读取第一个存在的：
`~/.qatlas/match.yaml` → `/etc/qatlas-match/config.yaml`（容器挂载点）。只读顶层
`match:` 段；文件损坏静默回落默认值。**不要与 qatlasd 共用配置文件**（qatlasd 对未知
key 严格报错）。

```yaml
match:
  service_token: <与 qatlasd 的 match.remote.token 同值>
  service_port: 8601
  postgres:
    dsn: postgresql://match_reader:<password>@postgres:5432/qatlas   # 与 qatlasd 同一个库
  request_timeout: 15.0
```

## CLI

日常查询可通过 [Discovery](https://github.com/IAI-USTC-Quantum/qatlas-discovery) 的轻量命令访问主服务。
需要旧版 CLI 插件或 `--direct` 模式时，可把本服务包安装到已有 `qatlas-cli` 的虚拟环境中。

```bash
uv pip install git+https://github.com/IAI-USTC-Quantum/qatlas-match.git

qatlas match 2401.12345 10.1103/physrevlett.123.070501
qatlas match https://arxiv.org/abs/quant-ph/9508027
qatlas match --title "Quantum Error Correction for Beginners" --author Nielsen
qatlas match --doi "https://doi.org/10.1103/PhysRevA.12.010101" --json
```

- server 模式（默认）打 qatlasd 的 `POST /api/papers/match`，需要 `papers:read` scope 的
  PAT（`qatlas auth login`）；qatlas 包在场时自动复用其鉴权/版本协商层。
- `--direct` 在部署机上就地连库（读本机 match 配置），不经 qatlasd。
- 退出码（grep 风格，便于脚本）：`0` 至少一条命中，`1` 全部未命中，`2` 用法/配置错误。

## 本地开发

```bash
git clone https://github.com/IAI-USTC-Quantum/qatlas-match.git
cd qatlas-match
uv sync --locked --extra dev
uv run pytest -q                       # 默认全离线（FakeDB / mock HTTP）
uv run uvicorn qatlas_match.service.app:app --port 8601
uv run qatlas-match --help
```

## 部署

镜像：`ghcr.io/iai-ustc-quantum/qatlas-match`（tag `vX.Y.Z` 驱动 release.yml，与根
`VERSION` 文件强校验）。compose 示例见 `deploy/docker-compose.example.yaml`：接 external
`shared-infra` 网络、不做端口映射、`~/.qatlas/match.yaml` 挂 `/etc/qatlas-match/config.yaml`。
升级顺序永远先下游后上游：qatlas-rag → qatlas-search → **qatlas-match** → qatlasd
（新服务首次上线时：先起 qatlas-match，再升级带 `match.remote` 配置的 qatlasd）。
可从源码运行 `docker build -t qatlas-match:local .`，将 [Compose 示例](deploy/docker-compose.example.yaml) 的 `image` 替换为本地镜像名。
请为服务设置非空的独立共享令牌，数据库使用只读账号。离线测试使用模拟数据库，无需生产访问权限。

## 发版

改 `VERSION`（与 `__init__.py` 的 `__version__` 同步，测试强制一致）→ commit →
`git tag -a vX.Y.Z` → push tag → release.yml 构建多架构镜像推 ghcr 并建 Release。

## 标题匹配索引

安装由 registry 维护者执行。匹配进程始终使用只读连接，无需创建表、函数或索引的权限。
在论文库内以表的所有者运行以下脚本，使用 psql 自动提交模式。先检查同名对象是否已存在。
索引并发构建，普通读写可继续，仍应避开长事务和对 papers 的其他 DDL。

```sh
psql -X -v ON_ERROR_STOP=1 -d qatlas -f deploy/sql/title-index.sql
```

脚本建立版本化的标题指纹函数和非唯一索引。按词排序保留词频，候选仍经 Python 的
Unicode 分词、作者、年份及合并记录校验。标题候选超限时不会将其中一篇报为唯一命中。
每次标题查询会检查索引就绪状态，未完成安装的数据库继续执行原查询。可用
`EXPLAIN (ANALYZE, BUFFERS)` 检查标题查询是否使用 `papers_match_title_v1_idx`。
若安装失败，先检查 `pg_index.indisvalid`，用下面的回退脚本清理本次创建的对象后再试。

```sh
psql -X -v ON_ERROR_STOP=1 -d qatlas -f deploy/sql/drop-title-index.sql
```

删除索引后，新旧服务版本仍可匹配。指纹表达式有变化时另建新版本的函数和索引，避免复用过期键。

## 参与开发

欢迎通过 [Issues](https://github.com/IAI-USTC-Quantum/qatlas-match/issues) 提交可复现的问题，或用 Pull Request 贡献改进。
涉及行为变化时请附离线测试，使用合成样例或模拟响应。请先移除凭据、内部地址和用户数据。

源码按 [Apache License 2.0](LICENSE) 许可。外部数据源、论文全文及托管服务各自的访问条件仍然适用。
