import { useEffect, useRef, useState, type Ref, type ReactNode } from "react"
import { HugeiconsIcon as Icon } from "@hugeicons/react"
import {
  ArrowLeft01Icon,
  ArrowRight01Icon,
  ArrowUpRight01Icon,
  Cancel01Icon,
  Database02Icon,
  GitBranchIcon,
  Layers01Icon,
  RefreshIcon,
  Search01Icon,
} from "@hugeicons/core-free-icons"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Input } from "@/components/ui/input"
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupInput,
} from "@/components/ui/input-group"
import { Progress } from "@/components/ui/progress"
import { Skeleton } from "@/components/ui/skeleton"
import { Spinner } from "@/components/ui/spinner"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs"
import { avatar, fmt, useApi } from "./data"
import { publicLink } from "./agent-client"
import {
  base,
  params,
  percent,
  search,
  statuses,
  retry,
  hit,
  outcome,
  edgeTypes,
  graphPage,
  pageSize,
  type Relation,
  type Detail,
  type PageData,
  type Status,
  type Project,
  type SearchResponse,
  type Graph,
  type Trial,
  type TestCase,
} from "./knowledge-api"
import "./knowledge.css"
import Wiki from "./Wiki"
import RetrievalQuality from "./RetrievalQuality"

const routeName: Record<string,string> = {
  vector:"向量", bm25:"BM25",summary:"摘要",tags:"标签",graph:"图谱",name:"名称",
}

type Field = Ref<HTMLInputElement>
type Open = (repo: string) => void
const ratio = (a: number, b: number) =>
  b ? percent(a, b).toFixed(1) + "%" : "—"
const date = (s: string | null) =>
  s
    ? new Date(s).toLocaleString("zh-CN", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
        timeZone: "Asia/Shanghai",
      })
    : "—"
function SourceLink({
  url,
  children,
}: {
  url?: string | null
  children: ReactNode
}) {
  const href = url && publicLink(url)?.href
  return href ? (
    <a href={href} rel="noreferrer" target="_blank" className="kb-link">
      {children}
      <Icon icon={ArrowUpRight01Icon} size={14} />
    </a>
  ) : (
    <span>{children}</span>
  )
}

function RepoName({ repo }: { repo: string }) {
  const [owner, name] = repo.split("/")
  return (
    <span className="kb-repo">
      <span>{owner} / </span>
      {name}
    </span>
  )
}

function Loading({ failed }: { failed?: boolean }) {
  return failed ? (
    <p role="alert" className="kb-empty">
      资料加载失败，请检查服务后点击顶部刷新。
    </p>
  ) : (
    <div role="status">
      <span className="sr-only">加载中</span>
      <Skeleton className="h-44 rounded-2xl" />
    </div>
  )
}

function Pagination({
  page,
  total,
  pageSize,
  change,
}: {
  page: number
  total: number
  pageSize: number
  change: (p: number) => void
}) {
  const count = Math.ceil(total / pageSize)
  if (count <= 1) return null
  return (
    <nav className="kb-pages" aria-label="分页">
      <Button
        variant="outline"
        size="icon-sm"
        aria-label="上一页"
        disabled={page <= 1}
        onClick={() => change(page - 1)}
      >
        <Icon icon={ArrowLeft01Icon} />
      </Button>
      {[...new Set([1, page - 1, page, page + 1, count])]
        .filter((n) => n >= 1 && n <= count)
        .map((n) => (
          <Button
            variant={n === page ? "default" : "ghost"}
            size="icon-sm"
            aria-current={page === n ? "page" : undefined}
            key={n}
            onClick={() => change(n)}
          >
            {n}
          </Button>
        ))}
      <Button
        variant="outline"
        size="icon-sm"
        aria-label="下一页"
        disabled={page >= count}
        onClick={() => change(page + 1)}
      >
        <Icon icon={ArrowRight01Icon} />
      </Button>
    </nav>
  )
}

function Overview({ s }: { s: Status }) {
  return (
    <div className="kb-metrics">
      <div>
        <span>收录项目</span>
        <strong>{fmt(s.projects)}</strong>
        <small>{fmt(s.fullyEmbedded)} 个项目完成向量化</small>
      </div>
      <div>
        <span>资料文档</span>
        <strong>{fmt(s.documents)}</strong>
        <small>已结构化 {fmt(s.structured)} 份</small>
      </div>
      <div>
        <span>文档切片</span>
        <strong>{fmt(s.chunks)}</strong>
        <small>已生成 {fmt(s.vectors)} 条向量</small>
      </div>
      <div>
        <span>向量化进度</span>
        <strong className="kb-accent">{ratio(s.vectors, s.chunks)}</strong>
        <Progress
          aria-label="向量化进度"
          value={percent(s.vectors, s.chunks)}
        />
      </div>
    </div>
  )
}

const modes = {
  projects: "项目资料",
  wiki: "知识 Wiki",
  search: "检索测试",
  graph: "关系图谱",
  evaluation: "质量评估",
}
export default function Knowledge({
  version,
  inputRef,
}: {
  version: number
  inputRef: Field
}) {
  const [tick, setTick] = useState(0)
  const [revision, refresh] = useState(0)
  const [mode, select] = useState("projects")
  const [wikiRepo, setWikiRepo] = useState("")
  const [quick,setQuick] = useState(false)
  const [selected, open] = useState("")
  const [center, focus] = useState("")
  const [query, setQuery] = useState("")
  const [run, setRun] = useState(0)
  const current = version + revision
  const state = useApi<Status>(base + "status", current + tick)
  const s = state?.data
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (!document.hidden) setTick((n) => n + 1)
    }, 20000)
    return () => window.clearInterval(timer)
  }, [])
  function graph(repo: string) {
    open("")
    focus(repo)
    select("graph")
    window.scrollTo(0, 0)
  }
  function inspect(q: string) {
    setQuery(q)
    setRun((n) => n + 1)
    select("search")
    window.scrollTo(0, 0)
  }
  return (
    <div className="kb">
      <div className="heading">
        <div>
          <h1>知识库管理</h1>
          {s?.enabled && (
            <div className="kb-service">
              <span data-on={s.embedding}>
                向量服务{s.embedding ? "在线" : "不可用"}
              </span>
              <span data-on={s.reranker} title={s.rerankModel}>
                重排服务{s.reranker ? "在线" : "不可用"}
              </span>
              <small>BM25 已索引 {fmt(s.bm25)} / {fmt(s.chunks)} 个切片</small>
            </div>
          )}
        </div>
      </div>
      {!s ? (
        <Loading failed={state?.error} />
      ) : !s.enabled ? (
        <p className="kb-empty">远程知识库未启用。</p>
      ) : (
        <>
          <Overview s={s} />
          <Tabs value={mode} onValueChange={(v) => {setWikiRepo("");select(String(v))}}>
            <div className="kb-tabbar">
              <TabsList variant="line" aria-label="知识库功能">
                {Object.entries(modes).map(([key, label]) => (
                  <TabsTrigger value={key} key={key}>
                    {label}
                  </TabsTrigger>
                ))}
              </TabsList>
            </div>
            <TabsContent value="wiki">
              <Wiki initialRepo={wikiRepo || undefined} />
            </TabsContent>
            <TabsContent value="projects" keepMounted>
              <Projects
                version={current}
                issues={s.failed + s.partial}
                input={mode === "projects" ? inputRef : null}
                open={open}
                graph={graph}
                refresh={() => refresh((v) => v + 1)}
              />
            </TabsContent>
            <TabsContent value="search" keepMounted>
              <Search
                key={run}
                initial={query}
                input={mode === "search" ? inputRef : null}
                open={open}
                model={s.rerankModel}
              />
            </TabsContent>
            <TabsContent value="evaluation">
              <div className="kb-filters mb-4">
                <Button size="sm" variant="ghost" aria-pressed={!quick} onClick={()=>setQuick(false)}>综合评估与历史</Button>
                <Button size="sm" variant="ghost" aria-pressed={quick} onClick={()=>setQuick(true)}>快速评估 · 8 题</Button>
              </div>
              {!quick ? <RetrievalQuality /> : <Evaluation
                version={current}
                input={mode === "evaluation" ? inputRef : null}
                inspect={inspect}
              />}
            </TabsContent>
            <TabsContent value="graph">
              <Relations
                version={current + tick}
                input={inputRef}
                open={open}
                repo={center}
                center={focus}
              />
            </TabsContent>
          </Tabs>
        </>
      )}
      <Sheet
        open={!!selected}
        onOpenChange={(v) => {
          if (!v) open("")
        }}
      >
        <SheetContent className="kb-sheet" initialFocus={false}>
          <SheetHeader className="shrink-0 border-b pr-12">
            <SheetTitle className="break-all">
              <RepoName repo={selected} />
            </SheetTitle>
            <SheetDescription>项目摘要、资料来源与分段索引</SheetDescription>
          </SheetHeader>
          {selected && (
            <Documents
              key={selected}
              repo={selected}
              graph={graph}
              wiki={(repo)=>{open("");setWikiRepo(repo);select("wiki");window.scrollTo(0,0)}}
              version={current}
            />
          )}
        </SheetContent>
      </Sheet>
    </div>
  )
}

function Query({
  input,
  value,
  change,
  placeholder,
}: {
  input: Field
  value: string
  change: (s: string) => void
  placeholder: string
}) {
  return (
    <InputGroup>
      <InputGroupAddon>
        <Icon icon={Search01Icon} />
      </InputGroupAddon>
      <InputGroupInput
        ref={input}
        value={value}
        onChange={(e) => change(e.target.value)}
        placeholder={placeholder}
        aria-label={placeholder}
        maxLength={180}
      />
      {value && (
        <InputGroupAddon align="inline-end">
          <InputGroupButton
            size="icon-xs"
            type="button"
            aria-label="清空"
            onClick={() => change("")}
          >
            <Icon icon={Cancel01Icon} />
          </InputGroupButton>
        </InputGroupAddon>
      )}
    </InputGroup>
  )
}

function Projects({
  version,
  input,
  issues,
  open,
  graph,
  refresh,
}: {
  version: number
  input: Field
  issues: number
  open: Open
  graph: Open
  refresh: () => void
}) {
  const [q, edit] = useState("")
  const [text, commit] = useState("")
  const [page, move] = useState(1)
  const [filter, choose] = useState("all")
  const [pending, setPending] = useState("")
  const [message, setMessage] = useState("")
  const top = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const timer = window.setTimeout(() => {
      commit(q.trim())
      move(1)
    }, 300)
    return () => window.clearTimeout(timer)
  }, [q])
  const state = useApi<PageData<Project>>(
    base + "projects" + params({ q: text, status: filter, page: String(page) }),
    version
  )
  const data = state?.data
  async function queue(repo: string) {
    setMessage("")
    setPending(repo)
    try {
      const { queued } = await retry(repo)
      setMessage(
        queued ? repo + " 已加入采集队列。" : "未加入队列，请稍后重试。"
      )
      refresh()
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "重试请求失败。")
    } finally {
      setPending("")
    }
  }
  return (
    <>
      <div ref={top} className="kb-toolbar">
        <div className="kb-filters">
          {Object.entries({
            all: "全部",
            pending: "处理中",
            ready: "就绪",
            issues: "异常 " + fmt(issues),
            partial: "部分缺失",
            failed: "采集失败",
          }).map(([key, label]) => (
            <Button
              key={key}
              size="sm"
              variant="ghost"
              aria-pressed={filter === key}
              onClick={() => {
                choose(key)
                move(1)
              }}
            >
              {label}
            </Button>
          ))}
        </div>
        <div className="kb-query">
          <Query
            input={input}
            value={q}
            change={edit}
            placeholder="搜索项目或简介"
          />
        </div>
      </div>
      {message && (
        <p role="status" className="kb-note mb-3">
          {message}
        </p>
      )}
      {!data ? (
        <Loading failed={state?.error} />
      ) : (
        <>
          <div className="kb-list">
            <div className="kb-row kb-head">
              <span>项目 · {fmt(data.total)}</span>
              <span>文档</span>
              <span>已向量化 / 切片</span>
              <span>状态</span>
              <span>操作</span>
            </div>
            {!data.items.length && <p className="kb-empty">当前筛选没有项目</p>}
            {data.items.map((row) => {
              const owner = row.repo.split("/")[0]
              const image = avatar(owner)
              const issue = row.status === "failed" || row.status === "partial"
              return (
                <div key={row.repo} className="kb-row">
                  <button className="kb-name" onClick={() => open(row.repo)}>
                    <span className="kb-avatar">
                      {image ? (
                        <img src={image} alt="" />
                      ) : (
                        owner.slice(0, 2).toUpperCase()
                      )}
                    </span>
                    <span className="min-w-0">
                      <RepoName repo={row.repo} />
                      {row.source === "榜外补充" && (
                        <Badge className="ml-2" variant="secondary">
                          榜外
                        </Badge>
                      )}
                      <small className="block truncate" title={row.summary}>
                        {row.summary || "暂无摘要"}
                      </small>
                      {issue && row.error && (
                        <small className="block break-words text-destructive">
                          {row.error}
                        </small>
                      )}
                    </span>
                  </button>
                  <div className="kb-count">
                    {fmt(row.documents)}
                    <span> 份文档</span>
                  </div>
                  <div className="kb-ratio">
                    <span>
                      {fmt(row.vectors)} / {fmt(row.chunks)}
                    </span>
                    <Progress
                      aria-label={row.repo + " 向量化进度"}
                      value={percent(row.vectors, row.chunks)}
                    />
                  </div>
                  <div>
                    <span
                      className={"kb-state " + row.status}
                      title={"更新于 " + date(row.updatedAt)}
                    >
                      {statuses[row.status]}
                    </span>
                  </div>
                  <div className="kb-actions">
                    {issue && (
                      <Button
                        size="icon-sm"
                        variant="ghost"
                        disabled={!!pending}
                        aria-label={"重新采集 " + row.repo}
                        title="重新采集"
                        onClick={() => void queue(row.repo)}
                      >
                        {pending === row.repo ? (
                          <Spinner />
                        ) : (
                          <Icon icon={RefreshIcon} />
                        )}
                      </Button>
                    )}
                    <Button
                      size="icon-sm"
                      variant="ghost"
                      aria-label={"查看关系 " + row.repo}
                      title="查看关系"
                      onClick={() => graph(row.repo)}
                    >
                      <Icon icon={GitBranchIcon} />
                    </Button>
                    <Button
                      size="icon-sm"
                      variant="ghost"
                      aria-label={"查看文档 " + row.repo}
                      title="查看文档"
                      onClick={() => open(row.repo)}
                    >
                      <Icon icon={ArrowRight01Icon} />
                    </Button>
                  </div>
                </div>
              )
            })}
          </div>
          <Pagination
            {...data}
            change={(n) => {
              move(n)
              top.current?.scrollIntoView({ block: "start" })
            }}
          />
        </>
      )}
    </>
  )
}

function Documents({
  repo,
  graph,
  wiki,
  version,
}: {
  repo: string
  graph: Open
  wiki: Open
  version: number
}) {
  const [kind, select] = useState("")
  const [page, setPage] = useState(1)
  const scroll = useRef<HTMLDivElement>(null)
  const state = useApi<Detail>(
    base + "detail" + params({ repo, kind, page: String(page) }),
    version
  )
  const data = state?.data
  const doc = data?.documents.find((d) => d.kind === data.kind)
  return (
    <div ref={scroll} className="kb-documents min-h-0 overflow-auto p-5">
      {!data ? (
        <Loading failed={state?.error} />
      ) : (
        <>
          <div className="kb-inline justify-between">
            <SourceLink url={"https://github.com/" + repo}>
              GitHub 仓库
            </SourceLink>
            <Button size="sm" variant="outline" onClick={() => wiki(repo)}>项目 Wiki 与版本</Button>
            <Button size="sm" variant="outline" onClick={() => graph(repo)}>
              <Icon icon={GitBranchIcon} />
              查看关系
            </Button>
          </div>
          <p className="my-4">{data.summary || "暂无项目摘要"}</p>
          <div className="kb-filters">
            {data.documents.map((d) => (
              <Button
                key={d.kind}
                variant="ghost"
                size="sm"
                aria-pressed={data.kind === d.kind}
                onClick={() => {
                  select(d.kind)
                  setPage(1)
                }}
              >
                {d.label} · {fmt(d.chunks)}
              </Button>
            ))}
          </div>
          {doc ? (
            <div className="mt-4 mb-5 border-y py-4">
              <div className="kb-inline justify-between">
                <strong>{doc.label} 摘要</strong>
                <SourceLink url={doc.url}>查看原文</SourceLink>
              </div>
              <p className="my-2 whitespace-pre-wrap">
                {doc.summary || "暂无文档摘要"}
              </p>
              <p className="kb-note">
                已向量化 {fmt(doc.vectors)} / {fmt(doc.chunks)} · 更新于{" "}
                {date(doc.updatedAt)}
              </p>
            </div>
          ) : (
            <p className="kb-empty">该项目暂时没有文档</p>
          )}
          {data.items.map((item, i) => (
            <article key={item.part} className="kb-piece">
              <div className="kb-inline justify-between">
                <span className="kb-note">
                  #{(data.page - 1) * data.pageSize + i + 1} · {item.blockType}
                </span>
                <span className={item.embedded ? "kb-accent" : "kb-note"}>
                  {item.embedded ? "已向量化" : "待向量化"}
                </span>
              </div>
              <h3>{item.section || "正文"}</h3>
              {item.sectionSummary && (
                <details>
                  <summary>章节摘要</summary>
                  <p className="kb-note mt-1">{item.sectionSummary}</p>
                </details>
              )}
              <pre>{item.text}</pre>
            </article>
          ))}
          <Pagination
            {...data}
            change={(n) => {
              setPage(n)
              scroll.current?.scrollTo(0, 0)
            }}
          />
        </>
      )}
    </div>
  )
}
function Search({
  input,
  initial,
  open,
  model,
}: {
  input: Field
  initial: string
  open: Open
  model: string
}) {
  const [q, edit] = useState(initial)
  const [repo, filter] = useState("")
  const [request, run] = useState<{ query: string; repo?: string } | null>(
    initial ? { query: initial } : null
  )
  const [response, save] = useState<{
    request: typeof request
    data?: SearchResponse
    error?: string
  }>()
  useEffect(() => {
    if (!request) return
    const job = new AbortController()
    search(request.query, job.signal, request.repo)
      .then((data) => {
        if (!job.signal.aborted) save({ request, data })
      })
      .catch((e) => {
        if (!job.signal.aborted)
          save({ request, error: e.message || "检索失败，请稍后重试。" })
      })
    return () => job.abort()
  }, [request])
  const busy = !!request && request !== response?.request
  const data = busy ? null : response?.data
  return (
    <>
      <form
        className="kb-form"
        onSubmit={(e) => {
          e.preventDefault()
          if (q.trim()) run({ query: q.trim(), repo: repo.trim() })
        }}
      >
        <Query
          input={input}
          value={q}
          change={edit}
          placeholder="输入中文或英文检索词"
        />
        <Input
          placeholder="限定 owner/repo（可选）"
          aria-label="限定仓库"
          maxLength={145}
          value={repo}
          onChange={(e) => filter(e.target.value)}
        />
        {busy ? (
          <Button
            type="button"
            variant="outline"
            onClick={() => {
              run(null)
              save(undefined)
            }}
          >
            <Spinner />
            取消
          </Button>
        ) : (
          <Button disabled={!q.trim()} type="submit">
            <Icon icon={Search01Icon} />
            开始检索
          </Button>
        )}
      </form>
      {!request && (
        <div className="kb-example">
          <Icon icon={Layers01Icon} size={30} />
          <strong>对比同一问题的检索结果</strong>
          <p>查看查询扩展、候选排名与命中的原文片段。</p>
          <div className="kb-inline justify-center">
            {["用代码制作产品宣传片", "本地知识库问答", "数据库迁移工具"].map(
              (t) => (
                <Button
                  key={t}
                  size="sm"
                  variant="outline"
                  onClick={() => edit(t)}
                >
                  {t}
                </Button>
              )
            )}
          </div>
        </div>
      )}
      {busy ? (
        <Loading />
      ) : response?.error ? (
        <p role="alert" className="kb-empty">
          {response.error}
        </p>
      ) : (
        data && (
          <>
            <p className="kb-note">
              “{data.query}” · {request?.repo && request.repo + " · "}
              {data.reranked ? "已重排 " + (model || "") : "未使用重排"} ·{" "}
              增强检索 {fmt(data.elapsedMs)} ms · 原混合检索 {fmt(data.baselineMs)} ms
            </p>
            {data.warning && <p className="kb-warning">{data.warning}</p>}
            <div className="kb-inline my-4">
              <span className="kb-note">{data.expansion==="cache"?"Codex 改写 · 缓存":data.expansion==="codex"?"Codex 改写":"词表扩展"}</span>
              {data.terms.map((t, i) => (
                <Badge key={i} variant="secondary">
                  {t}
                </Badge>
              ))}
            </div>
            <div className="kb-compare">
              <div>
                <h2>原混合检索 · {data.baseline.length}</h2>
                <div className="kb-list">
                  {data.baseline.map((r, i) => (
                    <button key={r} className="kb-base" onClick={() => open(r)}>
                      {i + 1}
                      <RepoName repo={r} />
                    </button>
                  ))}
                  {!data.baseline.length && <p className="kb-empty">无匹配</p>}
                </div>
              </div>
              <div>
                <h2>增强检索 · {data.results.length}</h2>
                {data.results.map((r, i) => {
                  const original = data.baseline.findIndex(
                    (name) => name.toLowerCase() === r.repo.toLowerCase()
                  )
                  const diff = original - i
                  return (
                    <article key={r.repo} className="kb-piece">
                      <div className="kb-inline">
                        <span className="kb-accent">{i + 1}</span>
                        <button
                          className="text-left"
                          onClick={() => open(r.repo)}
                        >
                          <RepoName repo={r.repo} />
                        </button>
                        <Badge variant="secondary">{r.source}</Badge>
                        <span className="kb-note ml-auto">
                          {original === -1
                            ? "新增"
                            : diff === 0
                              ? "排名不变"
                              : (diff > 0 ? "↑ " : "↓ ") + Math.abs(diff)}{" "}
                          · 得分 {r.score.toFixed(3)}
                        </span>
                      </div>
                      <div className="kb-inline my-2">
                        <span className="kb-note">RRF 召回排名</span>
                        {Object.entries(r.routes || {}).map(([name,rank])=><Badge key={name} variant="secondary">{routeName[name] || name} #{rank}</Badge>)}
                      </div>
                      {!!r.path?.length && <p className="kb-note break-all">关联路径 · {r.path.join(" → ")}</p>}
                      <p className="kb-note my-2">{r.summary}</p>
                      <details open={i === 0}>
                        <summary>原文片段 · {r.passages.length}</summary>
                        {r.passages.map((part, n) => (
                          <div className="mt-3" key={n}>
                            <div className="kb-inline justify-between">
                              <SourceLink url={part.url}>
                                {part.section || part.kind}
                              </SourceLink>
                              <span className="kb-note">
                                {part.kind} · {part.score.toFixed(3)}
                              </span>
                            </div>
                            <pre>{part.text}</pre>
                          </div>
                        ))}
                      </details>
                    </article>
                  )
                })}
                {!data.results.length && <p className="kb-empty">无匹配</p>}
              </div>
            </div>
          </>
        )
      )}
    </>
  )
}

function Evaluation({
  version,
  input,
  inspect,
}: {
  version: number
  input: Field
  inspect: Open
}) {
  const state = useApi<{ cases: TestCase[] }>(base + "evaluation", version)
  const controller = useRef<AbortController | null>(null)
  const [busy, setBusy] = useState(false)
  const [trials, update] = useState<Trial[]>([])
  const [q, edit] = useState("")
  const stats = outcome(trials)
  const cases = state?.data?.cases || []
  useEffect(() => () => controller.current?.abort(), [])
  async function run() {
    if (controller.current) return
    const job = new AbortController()
    controller.current = job
    setBusy(true)
    update([])
    for (const item of cases) {
      if (job.signal.aborted) break
      try {
        const response = await search(item.query, job.signal)
        if (!job.signal.aborted) update((t) => [...t, { ...item, response }])
      } catch {
        if (!job.signal.aborted)
          update((t) => [...t, { ...item, failed: true }])
      }
    }
    if (controller.current === job) {
      controller.current = null
      setBusy(false)
    }
  }
  const filtered = cases.filter((t) =>
    [t.query, ...t.expected]
      .join(" ")
      .toLowerCase()
      .includes(q.trim().toLowerCase())
  )
  if (!state?.data) return <Loading failed={state?.error} />
  return (
    <>
      <div className="kb-inline justify-between">
        <h2>检索质量 · {cases.length} 道测试题</h2>
        <Button
          disabled={!cases.length}
          onClick={() => (busy ? controller.current?.abort() : void run())}
        >
          {busy ? <Spinner /> : <Icon icon={RefreshIcon} />}
          {busy ? "停止评估" : trials.length ? "重新评估" : "运行全部"}
        </Button>
      </div>
      <p className="kb-note my-3">
        Hit@5 统计前五名包含任一预期仓库的题目比例。失败项不计入命中率。P95
        统计增强检索的单题耗时，不含对照组和回答生成时间。
      </p>
      <div className="kb-metrics">
        <div>
          <span>原混合检索</span>
          <strong>{ratio(stats.before, stats.total)}</strong>
          <small>
            命中 {stats.before} / {stats.total}
          </small>
        </div>
        <div>
          <span>增强检索</span>
          <strong className="kb-accent">
            {ratio(stats.after, stats.total)}
          </strong>
          <small>
            命中 {stats.after} / {stats.total}
          </small>
        </div>
        <div>
          <span>增强检索 P95</span>
          <strong>{fmt(stats.p95)} ms</strong>
          <small>{stats.reranked} 题使用重排</small>
        </div>
        <div>
          <span>评估进度 · {stats.failed} 项失败</span>
          <strong>
            {trials.length} / {cases.length}
          </strong>
          <Progress
            aria-label="评估进度"
            value={percent(trials.length, cases.length)}
          />
        </div>
      </div>
      <div className="kb-toolbar">
        <div className="kb-query">
          <Query
            input={input}
            value={q}
            change={edit}
            placeholder="筛选题目或预期项目"
          />
        </div>
        <span className="kb-note">点击题目可在检索测试中重跑单题</span>
      </div>
      <div className="kb-list">
        <div className="kb-eval kb-head">
          <span>问题与预期项目</span>
          <span>原检索</span>
          <span>增强</span>
          <span>增强耗时</span>
        </div>
        {filtered.map((item) => {
          const trial = trials.find((t) => t.query === item.query)
          const r = trial?.response
          const mark = (repos: string[]) =>
            hit(item.expected, repos) ? (
              <span className="kb-accent">命中</span>
            ) : (
              <span>未命中</span>
            )
          return (
            <button
              className="kb-eval"
              key={item.query}
              onClick={() => inspect(item.query)}
            >
              <span>
                {item.query}
                <small className="kb-note block">
                  {item.expected.join(" · ")}
                </small>
              </span>
              {r ? (
                <>
                  {mark(r.baseline)}
                  {mark(r.results.map((p) => p.repo))}
                  <span>{fmt(r.elapsedMs)} ms</span>
                </>
              ) : (
                <span className="col-span-3 text-right">
                  {trial?.failed ? "请求失败" : "待评估"}
                </span>
              )}
            </button>
          )
        })}
        {!filtered.length && <p className="kb-empty">无匹配题目</p>}
      </div>
    </>
  )
}

const sourceKinds: Record<string, string> = {
  meta: "GitHub",
  topics: "GitHub Topics",
  readme: "README",
  website: "官网",
  release: "发布记录",
  intro: "归档简介与标签",
  discovery: "联网发现",
}
const graphStatuses = {
  done: "已识别",
  pending: "待完成",
  failed: "识别失败",
}

function RelationDetail({ edge }: { edge: Relation }) {
  const { from, to, type, confidence, evidence } = edge
  const directed =
    type === "dependency"
      ? from + " 依赖 " + to
      : type === "ecosystem"
        ? from + " 为 " + to + " 提供配套"
        : type === "link"
          ? from + " 引用 " + to
          : ""
  return (
    <section className="kb-edge" data-edge={type}>
      <div className="kb-inline justify-between">
        {confidence == null ? (
          <SourceLink url={edge.url}>{edge.label}</SourceLink>
        ) : (
          <>
            <strong>{edge.label}</strong>
            <span className="kb-confidence">置信度 {confidence}%</span>
          </>
        )}
      </div>
      {directed && <p className="kb-note mt-1">{directed}</p>}
      {edge.reason && <p className="my-2 leading-relaxed">{edge.reason}</p>}
      {!!evidence?.length && (
        <details>
          <summary>证据来源 · {evidence.length}</summary>
          {evidence.map((item, index) => (
            <div className="mt-3" key={index}>
              <SourceLink url={item.url}>
                {item.repo} · {sourceKinds[item.kind] ?? item.kind}
              </SourceLink>
              <blockquote className="kb-note mt-1">{item.excerpt}</blockquote>
            </div>
          ))}
        </details>
      )}
    </section>
  )
}

function GraphRoutes({ repo,center,hops,version }: {repo:string;center:Open;hops:number;version:number}) {
  const state = useApi<{paths:{nodes:string[];edges:Relation[]}[];note:string;total:number}>(
    base + "paths" + params({repo,hops:String(hops)}),version)
  if (!state?.data) return <Loading failed={state?.error} />
  const data=state.data
  return <div className="mt-3">
    <p className="kb-note mb-4">{repo} · {hops === 2 ? "两跳" : "三跳"}路径 · 展示 {data.paths.length} / {data.total} 条。{data.note}</p>
    {!data.paths.length && <p className="kb-empty">当前项目没有可展示的间接路径。</p>}
    {data.paths.map(({nodes,edges},i)=><details className="kb-piece" key={nodes.join("/")} open={i===0}>
      <summary className="break-words">{nodes.join(" → ")}</summary>
      {edges.map((edge,j)=><div key={j} className="my-4">
        <div className="kb-inline">
          <span className="kb-note">第 {j+1} 步</span>
          <Button size="sm" variant="outline" onClick={()=>center(nodes[j])}>{nodes[j]}</Button>
          <span>与</span>
          <Button size="sm" variant="outline" onClick={()=>center(nodes[j+1])}>{nodes[j+1]}</Button>
        </div>
        <RelationDetail edge={edge}/>
      </div>)}
    </details>)}
  </div>
}

function Relations({
  input,
  repo,
  center,
  open,
  version,
}: {
  input: Field
  repo: string
  center: Open
  open: Open
  version: number
}) {
  const state = useApi<Graph>(base + "graph" + params({ repo }), version)
  const [hops,setHops]=useState(1)
  const [q, edit] = useState("")
  function change(name: string) {
    setHops(1)
    center(name)
    edit("")
  }
  return (
    <>
      <form
        className="kb-form kb-graphform"
        onSubmit={(e) => {
          e.preventDefault()
          change(q.trim())
        }}
      >
        <Query
          input={input}
          value={q}
          change={edit}
          placeholder="输入完整 owner/repo，或在项目列表选择"
        />
        <Button type="submit" disabled={!q.trim()}>
          <Icon icon={GitBranchIcon} />
          查看关系
        </Button>
        {repo && (
          <Button variant="outline" type="button" onClick={() => change("")}>
            默认项目
          </Button>
        )}
      </form>
      <div className="kb-filters my-3">
        {["直接关系","两跳探索","三跳探索"].map((name,i)=>
          <Button key={name} size="sm" variant="ghost" aria-pressed={hops===i+1} onClick={()=>setHops(i+1)}>{name}</Button>)}
      </div>
      {state?.error ? (
        <p role="alert" className="kb-empty">
          未能读取关系，请核对仓库名及其收录状态。
        </p>
      ) : state?.data && hops>1 ? <GraphRoutes repo={state.data.repo} center={change} hops={hops} version={version}/> : state?.data ? (
        <GraphView
          data={state.data}
          key={state.data.repo}
          open={open}
          center={change}
        />
      ) : (
        <Loading />
      )}
    </>
  )
}

function GraphView({
  data,
  open,
  center,
}: {
  data: Graph
  open: Open
  center: Open
}) {
  const [selected, select] = useState("")
  const [filter, choose] = useState("")
  const [page, move] = useState(1)
  const { progress, status } = data
  const { items: around, total, counts, current } = graphPage(data, filter, page)
  const active = around.find((n) => n.repo === selected) ?? around[0]
  const rows = Math.max(4, Math.ceil(around.length / 2))
  const height = rows * 68 + 30
  const nodes = around.map((n, i) => {
    const left = i % 2 === 0
    const count = left
      ? Math.ceil(around.length / 2)
      : Math.floor(around.length / 2)
    const top = (100 * (Math.floor(i / 2) + 0.5)) / count
    const category = n.edges[0].type
    return { ...n, left, top, category }
  })
  return (
    <>
      {progress && (
        <div className="kb-graph-progress kb-note">
          <div className="kb-inline justify-between">
            <div className="kb-inline">
              <strong>全库关系识别</strong>
              <span>{fmt(progress.done)} / {fmt(progress.total)} 个项目完成</span>
              <span>· {fmt(progress.relations)} 条关系</span>
              {progress.failed > 0 && (
                <span className="text-destructive">失败 {fmt(progress.failed)}</span>
              )}
            </div>
            {status && (
              <span data-state={status}>{data.repo} · {graphStatuses[status]}</span>
            )}
          </div>
          {progress.done < progress.total && (
            <Progress
              aria-label="全库关系识别进度"
              value={percent(progress.done, progress.total)}
              className="mt-2"
            />
          )}
        </div>
      )}
      <div className="kb-toolbar">
        <div className="kb-filters">
          {Object.entries({ "": "全部", ...edgeTypes }).map(([key, label]) => (
            <Button
              key={key}
              size="sm"
              variant="ghost"
              data-edge={key}
              aria-pressed={filter === key}
              onClick={() => {
                choose(key)
                move(1)
                select("")
              }}
            >
              {key && <span aria-hidden="true" className="kb-edge-dot" />}
              {label}
              <small>{counts.get(key) ?? 0}</small>
            </Button>
          ))}
        </div>
        <span className="kb-note">
          {total} 个关联项目{total > pageSize && " · 每页 15 个"}
        </span>
      </div>
      <div className="kb-graph">
        <div
          className="kb-plot"
          style={{ "--height": height + "px" } as React.CSSProperties}
        >
          <svg
            viewBox="0 0 100 100"
            preserveAspectRatio="none"
            aria-hidden="true"
          >
            {nodes.map((n) => (
              <path
                key={n.repo}
                vectorEffect="non-scaling-stroke"
                data-edge={n.category}
                d={`M50,50 C${n.left ? 34 : 66},50 ${n.left ? 37 : 63},${n.top} ${n.left ? 17 : 83},${n.top}`}
                opacity={n.repo === active?.repo ? 1 : 0.42}
                strokeWidth={n.repo === active?.repo ? 2.4 : 1.3}
                fill="none"
              />
            ))}
          </svg>
          <button
            className="kb-node kb-center"
            title="查看中心项目资料"
            onClick={() => open(data.repo)}
          >
            <Icon icon={Database02Icon} size={17} />
            <span>{data.repo}</span>
          </button>
          {nodes.map((n) => (
            <button
              key={n.repo}
              className="kb-node"
              data-edge={n.category}
              style={{ top: n.top + "%", left: n.left ? "17%" : "83%" }}
              aria-pressed={active?.repo === n.repo}
              onClick={() => select(n.repo)}
              title={n.repo + " · " + n.edges[0].label}
            >
              <span>{n.repo.split("/")[1]}</span>
              <small>
                {n.edges[0].confidence == null
                  ? n.repo.split("/")[0]
                  : n.edges[0].label + " · " + n.edges[0].confidence + "%"}
              </small>
            </button>
          ))}
        </div>
        <aside className="kb-relations" key={active?.repo + filter}>
          {active ? (
            <>
              <h2>
                <RepoName repo={active.repo} />
              </h2>
              <div className="kb-inline">
                <Button size="sm" onClick={() => center(active.repo)}>
                  设为中心
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => open(active.repo)}
                >
                  查看文档
                </Button>
              </div>
              {active.edges.map((e, i) => (
                <RelationDetail key={e.type + i} edge={e} />
              ))}
              {active.summary && (
                <details className="kb-note">
                  <summary>项目摘要</summary>
                  <p className="mt-2 whitespace-pre-wrap">{active.summary}</p>
                </details>
              )}
              {active.edges[0].confidence != null && (
                <p className="kb-note mt-4">
                  置信度由 Codex 根据现有资料评估，可展开来源核对原文。
                </p>
              )}
            </>
          ) : (
            <p className="kb-note">
              {filter && counts.has("")
                ? "当前项目暂无这类关系，可切换到全部查看。"
                : status === "pending"
                  ? "该项目的关系识别尚未完成，结果会自动刷新。"
                  : status === "failed"
                    ? "本次识别失败，暂时无法判断项目关系。"
                    : "现有资料不足以确认关联项目，可点击中心节点查看项目资料。"}
            </p>
          )}
        </aside>
      </div>
      <Pagination
        page={current}
        total={total}
        pageSize={pageSize}
        change={(next) => {
          move(next)
          select("")
        }}
      />
    </>
  )
}
