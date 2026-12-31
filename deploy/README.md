# 远程数据服务

Windows 运行看板、采集、Codex 和后台补采。远程主机运行 PostgreSQL 16、pgvector 和 CPU 向量服务。业务数据目录、数据库备份、模型和证书都应放在源码仓库之外。

## 准备远端

1. 准备持久化的 PostgreSQL 16 实例，安装 `vector` 和 `pg_trgm`。在目标库中由管理员执行 `CREATE EXTENSION IF NOT EXISTS vector` 和 `CREATE EXTENSION IF NOT EXISTS pg_trgm`。创建普通登录角色 `trending`，仅授权它连接目标库并在业务 schema 中建表和读写。使用独立的测试库。
2. 开启 PostgreSQL TLS，在 pg_hba.conf 中按业务库、角色、客户端地址限定 `hostssl` 和 `cert`，拒绝其他网络来源。客户端证书 CN 为 `trending`。数据库和推理服务的服务端证书 SAN 都必须覆盖客户端配置的远程主机名或 IP。只在内网绑定服务端口。
3. 用 Linux、Python 3.12 安装 `pip install -r deploy/requirements-embedding.txt`。从 [multilingual-e5-small 固定版本](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3) 取得适配 CPU 的量化 ONNX 模型和配套 tokenizer。将模型、tokenizer 和只包含该版本提交号的文本文件分别只读挂载为 `/model/model.onnx`、`/model/tokenizer.json` 和 `/model/revision`。模型版本必须和 `web/knowledge_index.py` 一致。
4. 从 [mMARCO MiniLMv2 固定版本](https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1/tree/1427fd652930e4ba29e8149678df786c240d8825) 下载适配服务器 CPU 的量化模型和 tokenizer。当前主机使用 `onnx/model_qint8_avx512_vnni.onnx`。分别挂载为 `/rank/model.onnx`、`/rank/tokenizer.json` 和 `/rank/revision`，均只读。revision 文件只写入提交号 `1427fd652930e4ba29e8149678df786c240d8825`，需与 `web/remote_db.py` 的 RANK_MODEL 匹配。
5. 将签发客户端证书的 CA、推理服务证书和对应私钥分别只读挂载到 `/tls/ca.pem`、`/tls/inference.pem` 和 `/tls/inference.key`。用非特权用户运行 `python deploy/embedding.py`。默认监听回环地址，可用 `BIND` 显式指定监听地址。容器部署时仅向宿主机内网地址映射 19485，数据库映射到 19484。两个模型共用双向 TLS 服务，提供 `/health`、`/embed`、`/rerank`。当前容器使用只读文件系统、2.35 CPU、2100 MiB 内存上限以及 `unless-stopped` 自动重启策略。

### 已有知识库升级

先备份数据库并检查归档目录，再更新远程推理服务和 Windows 应用。升级前的推理容器应保持停止状态，以便需要时换回。应用启动后自动增补表结构，分批重建旧文档的章节、摘要和切片，复用未变更片段的向量。初始化遇到临时错误会退避重试，最长间隔 60 秒。升级时保持后台任务开启。业务逻辑、检索词表和评估用例随 Windows 应用发布，远端只部署数据库和模型服务。

访问 `http://127.0.0.1:18763/api/knowledge/status`，确认 embedding 和 reranker 均为 true。待 structured 等于 documents、vectors 等于 chunks，检查 fullyEmbedded 与 projects 的差异，并在知识库管理页运行质量评估。模型不可用时，检索会提示并退回可用的检索方式。采集失败和资料部分缺失单独排查。

检索与 Wiki 升级沿用远程 PostgreSQL、E5 和 mMARCO，无须另装图数据库。启动时建立资料初始版本。Windows 后台逐批补建 BM25，每批最多 800 个切片，约每五分钟检查 Wiki 变化。检查状态中的 bm25、vectors 与 chunks 一致，并核对 `/api/wiki/list?kind=project` 的 total。资料回滚会产生新版本并固定，原始资料变动后后台会更新对应索引。解除固定后，原始资料在后续采集时更新。Wiki 回滚仅改变页面，不能替代整库备份。

默认允许 Codex 在独立线程中扩展检索词，可能增加首查延迟和模型用量。远端按查询摘要缓存扩展词 14 天。将 Windows 服务的 `TRENDING_QUERY_REWRITE` 环境变量设为 `0` 并重启即可仅使用词表。回归测试会调用相同检索流程，比较性能时应分别记录首次与缓存命中耗时。评审样本按需调用 Codex，人工标注与每次评估结果均保存在远程库。

## Windows 切换步骤

先停止 Web 和每日采集任务，确认没有写入。将原安装目录中的 data、tags、chat、官网映射和旧版本代码完整备份。若有 SQLite 活动连接，使用 SQLite 的备份接口制作一致性副本。

在安装目录根部创建不入库的 `remote.json`，将示例值换成实际地址和受权限保护的目录。该目录应有 `ca.pem`、`trending.pem` 和 `trending.key`。同名环境变量优先。

```json
{
  "TRENDING_REMOTE_HOST": "trending.internal.example",
  "TRENDING_PG_PORT": "19484",
  "TRENDING_EMBED_PORT": "19485",
  "TRENDING_TLS_DIR": "C:/secure/trending",
  "TRENDING_DB": "trending",
  "TRENDING_BACKGROUND": "1",
  "TRENDING_DYNAMIC_TOOLS": "1"
}
```

先按主 README 安装 Python 依赖并构建前端。以下命令在安装根目录逐条执行，任一步失败都应先排查再继续。迁移读取原文件，核对结果中的 `verified` 必须为真。

```powershell
.\.venv\Scripts\python.exe -X utf8 web/migrate_store.py --root .
.\.venv\Scripts\python.exe -X utf8 web/migrate_store.py --root . --verify-only
.\.venv\Scripts\python.exe -X utf8 -c "import sys; sys.path.insert(0, 'web'); import knowledge as k; k.schema(); k.seed(); print(k.status())"
```

确认项目数和向量服务状态，制作远端 `pg_dump -Fc` 备份后恢复计划任务。用原浏览器配置和同一网址打开看板，首次访问会尝试合并旧收藏和偏好。不同浏览器的本地存储相互独立。原始文件保留为切换前备份，后续远程写入不会同步回旧文件。

## 维护和恢复

### GitHub 限流补采

当 GitHub 匿名仓库接口返回限流信息时，后台会通过当前 Windows 用户已登录的 Codex App Server 调用 GitHub 插件。只读会话按需启动，各采集任务复用连接，每个项目单独核实公开状态。这里不发起模型对话。后台任务使用该用户的插件授权，需保持 GitHub 插件可用。

插件从公开仓库读取元数据和 Topics。默认分支的 README.md 未能直接取得时，插件还会检查仓库根目录、.github 和 docs 中的常用 README 文件。超大文件只读前面有限的行数，知识库每篇最多保留 16 万字符。改名项目必须通过 GitHub 的数字仓库 ID 验证；旧榜单键保留。项目官网独立访问，不能通过 GitHub 插件解除其他站点的访问限制。

知识库面板中的「GitHub 插件补采」按成功取得过插件资料的仓库去重，与「已获取仓库信息」可以重叠。插件自身限流时也会退避。缺失的资料会重新排队，近期已经保存的资料在补查时复用。可在远程库执行以下只读查询，检查各类缺口和最近的失败原因。

```sql
SELECT p.name, p.failure, f.plugin_at, f.last_error, p.due,
       EXISTS (SELECT 1 FROM kb_documents d WHERE d.repo=p.repo AND kind='meta') AS has_meta,
       EXISTS (SELECT 1 FROM kb_documents d WHERE d.repo=p.repo AND kind='readme') AS has_readme,
       EXISTS (SELECT 1 FROM kb_documents d WHERE d.repo=p.repo AND kind='website') AS has_site
FROM kb_projects p LEFT JOIN kb_fetch_status f USING (repo)
WHERE p.failure IS NOT NULL OR p.checked IS NULL
ORDER BY p.due;
```

### 日常维护

关系识别使用 `kb_relation_jobs` 保存候选、状态、模型和任务租约，`kb_relations` 保存审核结果和证据。两张表位于远端业务库，随全库备份。本机后台每两分钟检查新增项目和简介、README、Topics 等资料变化。首次运行和资料变化会消耗 Codex 额度，使用与标签识别相同的高推理强度模型选择策略。可在启动环境设置 `TRENDING_RELATIONS=0` 暂停关系识别，已保存的图谱仍可读取。

任务租约为 5 分钟。进程中断后可重新领取，已过期且被重新领取的旧任务无法覆盖新结果。没有可采信证据时允许返回空集合。输出缺失或异常的项目单独重试，连续三次失败后标记为失败，次日再试。可用以下只读查询核对进度。

```sql
SELECT status, count(*) AS projects, count(shortlist) AS reranked
FROM kb_relation_jobs GROUP BY status;
SELECT kind, count(*) AS relations FROM (
    SELECT DISTINCT src, dst, kind FROM kb_relations r
    JOIN kb_relation_jobs j ON j.repo=r.owner WHERE j.status='done'
) pairs GROUP BY kind;
```

- 公开项目资料按仓库和类型更新，内容变化后重新生成相关向量。对话、收藏、模型偏好不进入项目向量索引。后台只在本机服务运行时补采，进度和重试时间持久化在远端。GitHub 限流时保留已取得的资料并延后补查。向量服务异常时可用关键词检索。
- 可设置 `TRENDING_BACKGROUND` 为 `"0"` 暂停后台补采和向量生成，或将 `TRENDING_DYNAMIC_TOOLS` 设为 `"0"` 停用动态工具，修改后重启 Web。远程数据库不可达时检查内网连接、客户端 IP 白名单和证书有效期。保持远程配置，避免新旧数据分开写入。
- 定期运行 `pg_dump -Fc`。恢复时先停写，在装有同版本扩展的空库中执行 `pg_restore --exit-on-error`，核对日期范围、三榜记录、标签、对话分支、个人数据和知识库，再将 `TRENDING_DB` 切到已验证的库。原文件的 `--verify-only` 适用于迁移当时，后续写入后应与备份时的远端记录核对。
### Codex Wiki 生成和维护

本机 Web 服务使用两个后台线程领取任务。每次处理最多三个项目或一个专题，调用使用独立的临时 Codex 线程，不开启联网及工具。项目取最多 17 个来源切片。专题的统计包含所有成员，文章选择上榜天数靠前的六个项目和末尾两个项目，最多使用 24 个切片。专题综合和项目对比至少要有两个仓库的引文。正文只覆盖实际选取的材料，模型可能对证据作出错误解读。重要结论请点击引用，核对原文版本和上下文。

首次运行自动处理存量页面，会消耗 Codex 额度。可在「知识 Wiki」暂停领取任务，已运行的请求会正常结束。关闭浏览器不影响生成，停止 Windows 服务会中断运行。任务和租约保存在远端 PostgreSQL，重启后会回收过期租约。每次失败后延迟重试，连续三次失败后可在页面重新排队。没有成功的新版本时仍可读旧版。

在 `/api/wiki/status` 查看当前队列、已上报的 Token 数和 Wiki 索引统计。项目和专题是两类主要任务，实体、概念、对比与综合分析通常随任务一同生成。页面数和任务数口径不同。固定页面不参加自动编写，输入资料变化时，相关未固定页面会重新编写。榜单变动只更新结构化数据。Wiki 检索使用独立的 BM25、向量和重排，正在补索引的页面可按字面匹配。

编辑和回滚都会新增版本并固定。Markdown 引用写作 `[S1]`，内部链接写作 `[[project:owner/repo]]` 或 `[[concept:概念名称]]`。新正文发布时检查引文和链接，后台约每 15 分钟复查失效来源、链接和待核查项。对于未固定的 Codex 页面，可复现的结构问题会触发一次自动修复，避免循环消耗。人工反馈和内容矛盾保留给使用者核实。版本差异、检查结果和手动修复入口位于 Wiki 详情页。
