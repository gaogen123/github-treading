import { useEffect, useRef, useState, type ReactNode } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Skeleton } from "@/components/ui/skeleton"
import { Badge } from "@/components/ui/badge"
import { Progress } from "@/components/ui/progress"
import { Textarea } from "@/components/ui/textarea"
import {
  WikiArticle,
  WikiDiff,
  WikiGraph,
  type Neighbor,
  type WikiRef,
} from "./WikiArticle"
import { publicLink } from "./agent-client"
import { fmt, useApi } from "./data"
import "./wiki.css"

type Route = { kind: string; key: string; revision?: number; excerpt?: string }
type Open = (route: Route) => void
type Entry = {
  written?: boolean
  key: string
  title: string
  summary: string
  popularity: number
  revision: number
  pinned: boolean
}
type Catalogue = {
  items: Entry[]
  counts: Record<string, number>
  total: number
  pageSize: number
}
type Trend = {
  days?: number
  first?: string
  last?: string
  bestDaily?: number
  stars?: number
}
type Item = {
  title: string
  language: string
  license: string
  summary: string
  history: Trend
  url: string
}
type Source = {
  kind: string
  label: string
  url: string
  text: string
  revision: number
  pinned: boolean
}
type Edge = {
  peer: string
  from: string
  to: string
  type: string
  label: string
  confidence: number
  reason: string
  links: string[]
}
type Page = {
  markdown?: string
  author?: string
  aliases?: string[]
  refs?: WikiRef[]
  kind: string
  title: string
  summary: string
  tags: string[]
  relations: Edge[]
  language?: string
  license?: string
  highlights?: string
  sections?: { label: string; text: string; path: string }[]
  sources?: Source[]
  pushed?: string
  topics?: string
  history?: Trend
  languages?: [string, number][]
  projects?: Item[]
  body?: string
  url?: string
}
type Version = { revision: number; updatedAt: string; restoredFrom?: number }
type Edition = {
  links?: Neighbor[]
  backlinks?: Neighbor[]
  issues?: Issue[]
  content: Page
  revision: number
  history: { current: number; pinned: boolean; items: Version[] }
}

const root = "/api/wiki/"
const kinds: Record<string, string> = {
  project: "项目 Wiki",
  topic: "专题 Wiki",
  entity: "实体",
  concept: "概念",
  synthesis: "综合分析",
  comparison: "对比",
}
type Issue = { id: number; message: string; status: string }
type Queue = {
  total: number
  done: number
  pending: number
  running: number
  failed: number
  tokens: number
  issues: number
  indexed: number
  paused: boolean
  vectors: number
  chunks: number
  recent: (Neighbor & { status: string; error?: string })[]
}
type Hits = {
  items: (Neighbor & {
    summary: string
    revision: number
    snippet: string
    score: number
    routes?: Record<string, number>
  })[]
}
const channels: Record<string, string> = {
  vector: "向量",
  bm25: "BM25",
  literal: "字面匹配",
  fallback: "补充匹配",
  rerank: "重排",
}
const statusLabel: Record<string, string> = {
  done: "已完成",
  pending: "排队中",
  failed: "失败",
  running: "生成中",
  retry: "等待重试",
  error: "失败",
  queued: "排队中",
  paused: "已暂停",
}

function useAction(changed: () => void) {
  const [busy, setBusy] = useState("")
  const [error, setError] = useState("")
  const [notice, setNotice] = useState("")
  async function send(action: string, body: object, text: string) {
    if (busy) return false
    setBusy(action)
    setError("")
    setNotice("")
    try {
      const res = await fetch(root + action, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Trending-Agent": "1",
        },
        body: JSON.stringify(body),
      })
      const json = await res.json()
      if (!res.ok || json.ok === false)
        throw Error(json.error || "操作未完成，请刷新重试。")
      setNotice(text)
      changed()
      return true
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作未能确认，请刷新核对。")
      return false
    } finally {
      setBusy("")
    }
  }
  const message = error ? (
    <p role="alert" className="text-destructive">
      {error}
    </p>
  ) : notice ? (
    <p role="status" className="kb-note">
      {notice}
    </p>
  ) : null
  return { busy, send, message }
}

function BuildStatus({
  version,
  changed,
  open,
}: {
  version: number
  changed: () => void
  open: Open
}) {
  const [tick, poll] = useState(0)
  const [issues, inspect] = useState(false)
  const result = useApi<Queue>(root + "status", tick + version)
  const problems = useApi<{ items: (Issue & Neighbor)[] }>(
    issues ? root + "issues" : null,
    version
  )
  const { send, busy, message } = useAction(changed)
  const job = result?.data
  useEffect(() => {
    const id = window.setInterval(() => {
      if (!document.hidden) poll((t) => t + 1)
    }, 15000)
    return () => window.clearInterval(id)
  }, [])
  if (result?.error)
    return (
      <p role="alert" className="kb-note mb-3">
        暂时无法获取生成进度。
      </p>
    )
  if (!job) return <Skeleton className="mb-3 h-14 rounded-xl" />
  const title = job.paused
    ? "生成已暂停"
    : job.running || job.pending
      ? "Codex 正在整理 Wiki"
      : job.failed
        ? "生成任务待处理"
        : "Wiki 生成进度"
  return (
    <div className="wiki-build">
      <div className="kb-inline justify-between">
        <div className="kb-inline">
          <strong>{title}</strong>
          <span className="kb-note">
            完成 {fmt(job.done)} / {fmt(job.total)}
          </span>
        </div>
        <div className="kb-inline">
          <Button
            size="xs"
            variant="ghost"
            onClick={() => inspect(!issues)}
            aria-expanded={issues}
          >
            待核查 {fmt(job.issues)}
          </Button>
          {!!job.failed && (
            <Button
              size="xs"
              variant="outline"
              disabled={!!busy}
              onClick={() =>
                send("retry", { all: true }, "失败任务已重新排队。")
              }
            >
              重试失败项
            </Button>
          )}
          <Button
            variant="outline"
            size="xs"
            disabled={!!busy}
            onClick={() =>
              send(
                "pause",
                { paused: !job.paused },
                job.paused ? "已恢复生成。" : "已暂停领取新任务。"
              )
            }
          >
            {job.paused ? "继续生成" : "暂停生成"}
          </Button>
        </div>
      </div>
      <Progress
        aria-label="Wiki 生成进度"
        value={job.total ? Math.min(100, (job.done / job.total) * 100) : 0}
      />
      <details>
        <summary className="kb-note">
          任务详情 · 生成中 {fmt(job.running)} · 排队 {fmt(job.pending)} · 失败{" "}
          {fmt(job.failed)} · {fmt(job.tokens)} Token
        </summary>
        <p className="kb-note">
          已索引 {fmt(job.indexed)} 页 · 已向量化 {fmt(job.vectors)} /{" "}
          {fmt(job.chunks)} 个 Wiki 切片
        </p>
        {job.recent?.map((t, i) => (
          <div className="wiki-source" key={i}>
            <button
              className="kb-link"
              onClick={() => open({ kind: t.kind, key: t.key })}
            >
              {t.title || t.key}
            </button>
            <span className="kb-note">{statusLabel[t.status] || t.status}</span>
            {t.error && (
              <span className="col-span-2 text-xs text-destructive">
                {t.error}
              </span>
            )}
          </div>
        ))}
      </details>
      {issues && (
        <div className="wiki-issues">
          {problems?.error ? (
            <p role="alert">无法读取待核查项。</p>
          ) : !problems?.data ? (
            <Skeleton className="h-10" />
          ) : !problems.data.items.length ? (
            <p className="kb-note">暂无待核查项。</p>
          ) : (
            problems.data.items.map((item) => (
              <p key={item.id} className="kb-note">
                <button
                  className="kb-link"
                  onClick={() => open({ kind: item.kind, key: item.key })}
                >
                  {item.title || item.key}
                </button>{" "}
                · {item.message}
              </p>
            ))
          )}
        </div>
      )}
      {message}
    </div>
  )
}

function Search({
  query,
  version,
  open,
}: {
  query: string
  version: number
  open: Open
}) {
  const result = useApi<Hits>(
    query ? root + "search?" + new URLSearchParams({ q: query }) : null,
    version
  )
  if (!query)
    return (
      <p className="kb-empty">输入关键词，跨项目、专题和知识条目检索正文。</p>
    )
  if (result?.error)
    return (
      <p className="kb-empty" role="alert">
        检索失败，请缩短检索词后重试。
      </p>
    )
  if (!result?.data) return <Skeleton className="h-44 rounded-xl" />
  const hits = result.data.items
  if (!hits.length) return <p className="kb-empty">暂无匹配的 Wiki 正文。</p>
  return (
    <>
      <p className="kb-note mb-3">
        “{query}” · 返回 {hits.length} 项
      </p>
      <div className="kb-list">
        {hits.map((hit) => (
          <button
            key={hit.kind + ":" + hit.key}
            className="wiki-item"
            onClick={() => open({ kind: hit.kind, key: hit.key })}
          >
            <span>
              <strong>{hit.title}</strong>
              <span className="kb-note line-clamp-3">
                {hit.snippet || hit.summary}
              </span>
              {hit.routes && (
                <span className="kb-inline mt-2">
                  {Object.entries(hit.routes).map(([k, n]) => (
                    <Badge key={k} variant="secondary">
                      {channels[k] || k} #{n}
                    </Badge>
                  ))}
                </span>
              )}
            </span>
            <span className="kb-note text-right">
              {kinds[hit.kind]} · v{hit.revision}
              <br />
              {Number.isFinite(hit.score) ? "得分 " + hit.score.toFixed(3) : ""}
            </span>
          </button>
        ))}
      </div>
    </>
  )
}
const project = (name: string): Route => ({
  kind: "project",
  key: name.toLowerCase(),
})
const stamp = (time: string) =>
  new Date(time).toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Asia/Shanghai",
    hour12: false,
  })
function SourceLink({ url, children }: { url?: string; children: ReactNode }) {
  const href = url && publicLink(url)?.href
  return href ? (
    <a className="kb-link" href={href} target="_blank" rel="noreferrer">
      {children} ↗
    </a>
  ) : null
}

function Compare({ items, open }: { items: Item[]; open: Open }) {
  const [size, setSize] = useState(12)
  const [filter, search] = useState("")
  const filtered = items.filter((p) =>
    [p.title, p.summary, p.language]
      .join(" ")
      .toLowerCase()
      .includes(filter.trim().toLowerCase())
  )
  return (
    <section>
      <div className="kb-inline justify-between">
        <h3>项目对比 · {fmt(filtered.length)}</h3>
        <Input
          aria-label="筛选专题内项目"
          placeholder="项目、语言或功能"
          className="max-w-56"
          value={filter}
          onChange={(e) => {
            search(e.target.value)
            setSize(12)
          }}
        />
      </div>
      <p className="kb-note">
        按上榜天数排序，同天跨榜只计一次。Star 取项目最后一次上榜的快照。
      </p>
      <div className="wiki-scroll">
        <table>
          <thead>
            <tr>
              <th>项目与用途</th>
              <th>语言 / 协议</th>
              <th>上榜天数</th>
              <th>Star</th>
            </tr>
          </thead>
          <tbody>
            {filtered.slice(0, size).map((p) => (
              <tr key={p.title}>
                <td>
                  <button
                    className="kb-link"
                    onClick={() => open(project(p.title))}
                  >
                    {p.title}
                  </button>
                  <p className="kb-note">{p.summary}</p>
                </td>
                <td>
                  {p.language || "—"}
                  <p className="kb-note">{p.license || "—"}</p>
                </td>
                <td>{fmt(p.history.days)}</td>
                <td>{fmt(p.history.stars)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {filtered.length > size && (
        <Button
          variant="outline"
          size="sm"
          onClick={() => setSize((n) => n + 12)}
        >
          继续显示
        </Button>
      )}
    </section>
  )
}

function SourceDocument({ body, excerpt }: { body: string; excerpt?: string }) {
  const highlight = useRef<HTMLElement>(null)
  const pos = excerpt ? body.indexOf(excerpt) : -1
  useEffect(() => {
    const mark = highlight.current
    const box = mark?.parentElement
    if (mark && box)
      box.scrollTop = Math.max(
        0,
        mark.getBoundingClientRect().top - box.getBoundingClientRect().top - 48
      )
  }, [body, excerpt])
  if (!excerpt || pos < 0)
    return (
      <>
        {!!excerpt && (
          <p className="kb-note">未能在这份原文中精确定位，以下为引用快照。</p>
        )}
        {!!excerpt && (
          <blockquote className="wiki-document">{excerpt}</blockquote>
        )}
        <pre className="wiki-document">{body}</pre>
      </>
    )
  return (
    <>
      <p className="kb-note">
        {body.indexOf(excerpt, pos + 1) < 0
          ? "已在原文中标出引用片段。"
          : "原文包含多处相同片段，已标出第一处。"}
      </p>
      <pre className="wiki-document">
        {body.slice(0, pos)}
        <mark className="bg-amber-200 text-stone-950" ref={highlight}>
          {excerpt}
        </mark>
        {body.slice(pos + excerpt.length)}
      </pre>
    </>
  )
}

function PageBody({
  data,
  open,
  historical,
  links,
  backlinks,
  excerpt,
}: {
  data: Page
  open: Open
  historical: boolean
  links?: Neighbor[]
  backlinks?: Neighbor[]
  excerpt?: string
}) {
  const { history, projects, relations } = data
  if (data.body !== undefined)
    return (
      <>
        <SourceLink url={data.url}>查看来源</SourceLink>
        <SourceDocument body={data.body} excerpt={excerpt} />
      </>
    )
  return (
    <>
      <p className="wiki-lead">{data.summary}</p>
      {!!data.tags?.length && (
        <div className="kb-inline">
          {data.tags.map((t) => (
            <Button
              key={t}
              variant="secondary"
              size="sm"
              onClick={() => open({ kind: "topic", key: t })}
            >
              {t}
            </Button>
          ))}
        </div>
      )}
      {history && (
        <section>
          <div className="wiki-facts">
            <div>
              主要语言<strong>{data.language || "—"}</strong>
            </div>
            <div>
              开源协议<strong>{data.license || "—"}</strong>
            </div>
            <div>
              上榜天数<strong>{fmt(history.days)}</strong>
            </div>
            <div>
              最高日榜排名
              <strong>
                {history.bestDaily ? "#" + history.bestDaily : "—"}
              </strong>
            </div>
            <div>
              最近上榜<strong>{history.last || "—"}</strong>
            </div>
            <div>
              最近上榜时的 Star<strong>{fmt(history.stars)}</strong>
            </div>
          </div>
          <p className="kb-note">
            {history.first
              ? "首次收录在榜 " + history.first + "，同一天跨榜合并计数。"
              : "归档中暂未找到上榜记录。"}
            {data.pushed ? " GitHub 最近推送 " + data.pushed.slice(0, 10) : ""}
          </p>
        </section>
      )}
      {!!data.markdown && (
        <WikiArticle
          markdown={data.markdown}
          refs={data.refs}
          links={links}
          open={open}
        />
      )}
      {data.highlights && (
        <section>
          <h3>项目要点</h3>
          <p>{data.highlights}</p>
        </section>
      )}
      {data.topics && <p className="kb-note">GitHub Topics · {data.topics}</p>}
      {!!data.sections?.length && (
        <section>
          <h3>README 章节摘录</h3>
          {data.sections.map((s) => (
            <details key={s.label} open={s.label === "核心功能"}>
              <summary>
                {s.label} <span className="kb-note">{s.path}</span>
              </summary>
              <p>{s.text}</p>
            </details>
          ))}
        </section>
      )}
      {!!data.languages?.length && (
        <section>
          <h3>主要语言分布</h3>
          <div className="kb-inline">
            {data.languages.map(([name, count]) => (
              <Badge key={name} variant="secondary">
                {name} · {count}
              </Badge>
            ))}
          </div>
        </section>
      )}
      <WikiGraph
        title={data.title}
        links={links}
        backlinks={backlinks}
        open={open}
      />
      {!!relations?.length && (
        <section>
          <h3>
            {projects ? "专题内关联示例" : "相关项目"} · {relations.length}
          </h3>
          <p className="kb-note">
            置信度为 Codex
            根据资料给出的自评。技术依赖和生态配套按说明方向阅读。
          </p>
          {relations.map((r, i) => (
            <details key={i}>
              <summary>
                {r.label} · {r.confidence}%{" "}
                <span className="kb-note">
                  {projects ? r.from + " / " + r.to : r.peer}
                </span>
              </summary>
              {["dependency", "ecosystem"].includes(r.type) && (
                <p>
                  {r.from}
                  {r.type === "dependency" ? " 依赖 " : " 为 "}
                  {r.to}
                  {r.type === "ecosystem" ? " 提供配套" : ""}
                </p>
              )}
              <p>{r.reason}</p>
              <div className="kb-inline">
                {[r.from, r.to]
                  .filter((n) => n !== data.title)
                  .map((n) => (
                    <button
                      key={n}
                      className="kb-link"
                      onClick={() => open(project(n))}
                    >
                      {n}
                    </button>
                  ))}
                {r.links.map((url, i) => (
                  <SourceLink key={url} url={url}>
                    来源 {i + 1}
                  </SourceLink>
                ))}
              </div>
            </details>
          ))}
        </section>
      )}
      {projects && <Compare items={projects} open={open} />}
      {!!data.sources?.length && (
        <section>
          <h3>资料与版本 · {data.sources.length}</h3>
          {data.sources.map((d) => (
            <div key={d.kind} className="wiki-source">
              <button
                className="kb-link"
                onClick={() =>
                  open({
                    kind: d.kind,
                    key: data.title.toLowerCase(),
                    revision: historical ? d.revision : undefined,
                  })
                }
              >
                {d.label} · v{d.revision}
                {d.pinned ? " · 固定" : ""}
              </button>
              <SourceLink url={d.url}>来源</SourceLink>
            </div>
          ))}
        </section>
      )}
    </>
  )
}

function printable(page: Page) {
  if (page.body !== undefined) return page.body
  return [
    page.title,
    page.summary,
    page.markdown,
    ...(page.sections || []).map((s) => s.label + " · " + s.text),
    ...Object.entries(page.history || {}).map(([k, v]) => k + " " + v),
    ...(page.projects || []).map((p) => p.title + " · " + p.summary),
    ...(page.refs || []).map((r) => r.id + " " + r.repo + " · " + r.text),
  ]
    .filter(Boolean)
    .join("\n")
}
function Changes({ route, edition }: { route: Route; edition: Edition }) {
  const [shown, toggle] = useState(false)
  const args = new URLSearchParams({
    kind: route.kind,
    key: route.key,
    revision: String(edition.history.current),
  })
  const latest = useApi<Edition>(shown ? root + "page?" + args : null)
  return (
    <details onToggle={(e) => toggle(e.currentTarget.open)}>
      <summary>
        对比文本 · v{edition.revision} → v{edition.history.current}
      </summary>
      {latest?.error ? (
        <p role="alert">无法读取当前版本。</p>
      ) : !latest?.data ? (
        <Skeleton className="h-16" />
      ) : (
        <WikiDiff
          before={printable(edition.content)}
          after={printable(latest.data.content)}
        />
      )}
    </details>
  )
}

function Editor({
  route,
  edition,
  done,
  cancel,
}: {
  route: Route
  edition: Edition
  done: () => void
  cancel: () => void
}) {
  const { markdown = "", refs } = edition.content
  const [value, write] = useState(markdown)
  const [mode, view] = useState("编辑")
  const [confirm, ask] = useState(false)
  const { send, busy, message } = useAction(done)
  const dirty = value !== markdown
  useEffect(() => {
    if (!dirty) return
    function protect(e: BeforeUnloadEvent) {
      e.preventDefault()
      e.returnValue = true
    }
    window.addEventListener("beforeunload", protect)
    return () => window.removeEventListener("beforeunload", protect)
  }, [dirty])
  return (
    <section>
      <div className="kb-inline mb-3 justify-between">
        <div className="kb-filters">
          {["编辑", "预览", "差异"].map((label) => (
            <Button
              key={label}
              size="sm"
              variant="ghost"
              aria-pressed={mode === label}
              onClick={() => view(label)}
            >
              {label}
            </Button>
          ))}
        </div>
        <span className="kb-note">Markdown · {fmt(value.length)} / 20,000</span>
      </div>
      {mode === "编辑" ? (
        <>
          <Textarea
            value={value}
            onChange={(e) => write(e.target.value)}
            maxLength={20000}
            disabled={!!busy}
            aria-label="编辑 Wiki 正文"
            className="wiki-editor"
            placeholder="撰写正文，使用 [[project:owner/repo]] 链接到相关项目。"
          />
          <p className="kb-note mt-2">
            使用 [[类型:页面键]] 添加链接，例如
            [[project:remotion-dev/remotion]]。
            {refs?.length
              ? "点击编号在光标处插入引用。"
              : "当前版本没有可插入的原文引用。"}
          </p>
          {!!refs?.length && (
            <details>
              <summary>插入原文引用 · {refs.length}</summary>
              {refs.map((s) => (
                <button
                  key={s.id}
                  className="wiki-insert"
                  disabled={!!busy || value.length + s.id.length + 2 > 20000}
                  onClick={(e) => {
                    const el = e.currentTarget
                      .closest("section")
                      ?.querySelector("textarea")
                    if (!el) return
                    const pos = el.selectionStart
                    write(
                      value.slice(0, pos) +
                        "[" +
                        s.id +
                        "]" +
                        value.slice(el.selectionEnd)
                    )
                    requestAnimationFrame(() => {
                      el.focus()
                      el.setSelectionRange(
                        pos + s.id.length + 2,
                        pos + s.id.length + 2
                      )
                    })
                  }}
                >
                  <span className="kb-link">
                    [{s.id}] {s.repo} · {s.section || s.kind}
                  </span>
                  <span className="kb-note line-clamp-2">{s.text}</span>
                </button>
              ))}
            </details>
          )}
        </>
      ) : mode === "预览" ? (
        <WikiArticle markdown={value} refs={refs} links={edition.links} />
      ) : (
        <WikiDiff before={markdown} after={value} />
      )}
      <p className="kb-note my-3">
        保存会创建新版本并固定此页面，自动更新将暂停。
      </p>
      {message}
      {confirm ? (
        <div className="wiki-verify">
          <p>放弃尚未保存的改动？</p>
          <div className="kb-inline">
            <Button size="sm" variant="outline" onClick={() => ask(false)}>
              继续编辑
            </Button>
            <Button size="sm" variant="destructive" onClick={cancel}>
              放弃改动
            </Button>
          </div>
        </div>
      ) : (
        <div className="kb-inline">
          <Button
            size="sm"
            disabled={!dirty || !!busy || !value.trim() || value.length > 20000}
            onClick={() =>
              send(
                "edit",
                {
                  kind: route.kind,
                  key: route.key,
                  expected: edition.revision,
                  markdown: value,
                  digests: (refs ?? []).map((s) => s.digest),
                },
                ""
              )
            }
          >
            {busy ? "保存中…" : "保存并固定"}
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={!!busy}
            onClick={() => (dirty ? ask(true) : cancel())}
          >
            取消
          </Button>
        </div>
      )}
    </section>
  )
}

function Tools({
  route,
  edition,
  edit,
  changed,
}: {
  route: Route
  edition: Edition
  edit: () => void
  changed: () => void
}) {
  const { send, busy, message } = useAction(changed)
  const items = (edition.issues || []).filter((t) => t.status === "pending")
  const pinned = edition.history.pinned
  const target = { kind: route.kind, key: route.key }
  const [requested, set] = useState("")
  return (
    <div className="wiki-tools">
      <div className="kb-inline">
        <Button variant="outline" size="sm" disabled={!!busy} onClick={edit}>
          编辑正文
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={!!busy || pinned}
          onClick={() => set("generate")}
        >
          {edition.content.markdown ? "重新生成" : "Codex 生成"}
        </Button>
        <Button
          variant="ghost"
          size="sm"
          disabled={!!busy}
          onClick={() => send("lint", target, "检查完成，请查看待核查项。")}
        >
          {busy === "lint" ? "检查中…" : "检查页面"}
        </Button>
        {!!items.length && (
          <Button
            variant="secondary"
            size="sm"
            disabled={!!busy || pinned}
            onClick={() => set("fix")}
          >
            Codex 修复
          </Button>
        )}
      </div>
      {requested && (
        <div className="wiki-verify mt-2">
          <p>
            将调用 Codex{" "}
            {requested === "fix"
              ? "修复待核查的内容"
              : "根据已收录的资料编写正文"}
            ，可能消耗模型额度。原版本会保留。
          </p>
          <div className="kb-inline">
            <Button
              size="sm"
              disabled={!!busy}
              onClick={async () => {
                if (
                  await send(
                    requested,
                    target,
                    "已加入生成队列。可在 Wiki 列表查看进度。"
                  )
                )
                  set("")
              }}
            >
              确认加入队列
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={!!busy}
              onClick={() => set("")}
            >
              取消
            </Button>
          </div>
        </div>
      )}
      {message}
      {!!items.length && (
        <details className="wiki-issues" open>
          <summary>待核查 · {items.length}</summary>
          {items.map((t) => (
            <div key={t.id} className="kb-inline justify-between py-1">
              <span className="kb-note">{t.message}</span>
              <div className="kb-inline">
                <Button
                  variant="outline"
                  size="xs"
                  disabled={!!busy}
                  onClick={() =>
                    send(
                      "resolve",
                      { id: t.id, status: "resolved" },
                      "已标记为解决。"
                    )
                  }
                >
                  标记已解决
                </Button>
                <Button
                  variant="ghost"
                  size="xs"
                  disabled={!!busy}
                  onClick={() =>
                    send(
                      "resolve",
                      { id: t.id, status: "ignored" },
                      "已忽略该项。"
                    )
                  }
                >
                  忽略
                </Button>
              </div>
            </div>
          ))}
        </details>
      )}
    </div>
  )
}

function Detail({
  route,
  version,
  open,
  back,
  changed,
}: {
  route: Route
  version: number
  open: Open
  back: () => void
  changed: () => void
}) {
  const [confirm, ask] = useState<"resume" | "restore" | null>(null)
  const [busy, wait] = useState(false)
  const [error, show] = useState("")
  const [preview, setPreview] = useState(route.revision)
  const [editing, edit] = useState<Edition>()
  const reader = useRef<HTMLElement>(null)
  useEffect(() => {
    if ((reader.current?.getBoundingClientRect().top ?? 0) < 0)
      reader.current?.scrollIntoView({ block: "start" })
  }, [])
  const args = new URLSearchParams({ kind: route.kind, key: route.key })
  if (preview) args.set("revision", String(preview))
  const result = useApi<Edition>(root + "page?" + args, version)
  const edition = result?.data
  async function apply() {
    if (!edition || !confirm || busy) return
    wait(true)
    show("")
    try {
      const res = await fetch(root + confirm, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Trending-Agent": "1",
        },
        body: JSON.stringify({
          kind: route.kind,
          key: route.key,
          expected: edition.history.current,
          ...(confirm === "restore" ? { revision: edition.revision } : {}),
        }),
      })
      if (!res.ok) throw Error("版本操作未完成，请重新打开页面核对最新版本。")
      setPreview(undefined)
      ask(null)
      changed()
    } catch {
      show("版本操作未能确认，请重新打开页面核对最新版本。")
    } finally {
      wait(false)
    }
  }
  const current = edition?.history.current
  const historical = edition?.revision !== current
  const doc = !Object.hasOwn(kinds, route.kind)
  if (editing)
    return (
      <article className="wiki-reader">
        <h2>{editing.content.title}</h2>
        <Editor
          route={route}
          edition={editing}
          cancel={() => edit(undefined)}
          done={() => {
            edit(undefined)
            setPreview(undefined)
            changed()
          }}
        />
      </article>
    )
  return (
    <article ref={reader} className="wiki-reader">
      <div className="kb-inline justify-between">
        <div className="kb-inline">
          <Button variant="outline" size="sm" disabled={busy} onClick={back}>
            ← 返回
          </Button>
          {!doc && (
            <Button size="sm" variant="ghost" disabled={busy} onClick={changed}>
              刷新页面
            </Button>
          )}
        </div>
        {edition && (
          <div className="kb-inline">
            <span className="kb-note">版本记录</span>
            <select
              aria-label="选择版本"
              disabled={busy}
              value={edition.revision}
              onChange={(e) => {
                setPreview(Number(e.target.value))
                ask(null)
                show("")
              }}
            >
              {edition.history.items.map((v) => (
                <option key={v.revision} value={v.revision}>
                  v{v.revision} · {stamp(v.updatedAt)}
                  {v.restoredFrom ? " · 恢复自 v" + v.restoredFrom : ""}
                  {current === v.revision ? " · 当前" : ""}
                </option>
              ))}
            </select>
            {historical ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() => ask("restore")}
              >
                恢复此版本
              </Button>
            ) : (
              edition.history.pinned && (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => ask("resume")}
                >
                  恢复自动更新
                </Button>
              )
            )}
          </div>
        )}
      </div>
      {result?.error ? (
        <p role="alert" className="kb-empty">
          无法读取该版本，请返回列表重试。
        </p>
      ) : !edition ? (
        <Skeleton className="h-44 rounded-2xl" />
      ) : (
        <>
          {historical ? (
            <p className="kb-note">
              正在预览历史版本 v{edition.revision}。
              <button
                className="kb-link"
                disabled={busy}
                onClick={() => {
                  setPreview(undefined)
                  ask(null)
                }}
              >
                查看当前版本
              </button>
            </p>
          ) : (
            edition.history.pinned && (
              <p className="kb-note">此版本已固定，自动更新已暂停。</p>
            )
          )}
          {confirm && (
            <div className="wiki-verify">
              <p>
                {confirm === "restore"
                  ? "将此快照另存为新版本，并暂停这项资料的自动更新。已有版本会保留。"
                  : "解除固定后，新的采集或生成结果将更新此项。"}
              </p>
              {doc && <p>原文变更后会重新切片，向量与相关页面将陆续更新。</p>}
              <div className="kb-inline">
                <Button size="sm" disabled={busy} onClick={apply}>
                  {busy ? "处理中…" : "确认"}
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy}
                  onClick={() => ask(null)}
                >
                  取消
                </Button>
              </div>
            </div>
          )}
          {error && <p role="alert">{error}</p>}
          <div>
            <span className="kb-note">
              {doc ? "来源原文 · " + route.kind : kinds[route.kind]} · v
              {edition.revision}
              {edition.content.author && " · " + edition.content.author}
            </span>
            <h2>{edition.content.title}</h2>
            {!!edition.content.aliases?.length && (
              <p className="kb-note">
                别名 · {edition.content.aliases.join(" / ")}
              </p>
            )}
          </div>
          {historical && (
            <Changes key={edition.revision} route={route} edition={edition} />
          )}
          {!doc && !historical && !confirm && (
            <Tools
              route={route}
              edition={edition}
              edit={() => edit(edition)}
              changed={changed}
            />
          )}
          <PageBody
            key={edition.revision}
            data={edition.content}
            excerpt={
              route.revision === edition.revision ? route.excerpt : undefined
            }
            links={edition.links}
            backlinks={edition.backlinks}
            open={open}
            historical={historical || edition.history.pinned}
          />
        </>
      )}
    </article>
  )
}

function Library({ initialRepo }: { initialRepo?: string }) {
  const [routes, go] = useState<Route[]>(() =>
    initialRepo ? [project(initialRepo)] : []
  )
  const [kind, setKind] = useState("project")
  const [q, search] = useState("")
  const [submitted, submit] = useState("")
  const hybrid = kind === "search"
  const [page, move] = useState(1)
  const [version, refresh] = useState(0)
  const route = routes.at(-1)
  const args = new URLSearchParams({ kind, q, page: String(page) })
  const counts = useApi<{ counts: Record<string, number> }>(
    hybrid && !route ? root + "list?kind=project" : null,
    version
  )
  const result = useApi<Catalogue>(
    route || hybrid ? null : root + "list?" + args,
    version
  )
  const list = result?.data
  const open = (r: Route) => go((prev) => [...prev, r])
  if (route)
    return (
      <Detail
        key={JSON.stringify(route) + routes.length}
        route={route}
        open={open}
        version={version}
        back={() => go((s) => s.slice(0, -1))}
        changed={() => refresh((v) => v + 1)}
      />
    )
  return (
    <div className="wiki-library">
      <BuildStatus
        version={version}
        changed={() => refresh((v) => v + 1)}
        open={open}
      />
      <div className="kb-toolbar">
        <div className="kb-filters">
          {[...Object.keys(kinds), "search"].map((k) => (
            <Button
              key={k}
              size="sm"
              variant="ghost"
              aria-pressed={kind === k}
              onClick={() => {
                setKind(k)
                move(1)
                search("")
                submit("")
              }}
            >
              {kinds[k] || "全文检索"}{" "}
              {k !== "search" && (list || counts?.data)
                ? fmt((list || counts?.data)?.counts[k] ?? 0)
                : ""}
            </Button>
          ))}
        </div>
        <form
          className="kb-inline"
          onSubmit={(e) => {
            e.preventDefault()
            if (hybrid) submit(q.trim())
            refresh((n) => n + 1)
          }}
        >
          <Input
            className="kb-query"
            value={q}
            maxLength={hybrid ? 180 : 100}
            placeholder={hybrid ? "检索所有 Wiki 正文" : "筛选标题或摘要"}
            aria-label="检索 Wiki"
            onChange={(e) => {
              search(e.target.value)
              if (hybrid && !e.target.value.trim()) submit("")
              move(1)
            }}
          />
          <Button
            variant={hybrid ? "default" : "outline"}
            size="sm"
            type="submit"
            disabled={hybrid && !q.trim()}
          >
            {hybrid ? "开始检索" : "刷新"}
          </Button>
        </form>
      </div>
      {hybrid ? (
        <Search query={submitted} version={version} open={open} />
      ) : result?.error ? (
        <p role="alert" className="kb-empty">
          暂时无法读取 Wiki。
        </p>
      ) : !list ? (
        <Skeleton className="h-44 rounded-2xl" />
      ) : list.items.length === 0 ? (
        <p className="kb-empty">
          {q ? "未找到匹配页面。" : "尚无页面，后台整理后请刷新。"}
        </p>
      ) : (
        <>
          <div className="kb-list">
            {list.items.map((i) => (
              <button
                key={i.key}
                className="wiki-item"
                onClick={() => open({ kind, key: i.key })}
              >
                <span>
                  <span className="kb-inline">
                    <strong>{i.title}</strong>
                    {i.written && <span className="wiki-written">含正文</span>}
                  </span>
                  <span className="kb-note line-clamp-2">{i.summary}</span>
                </span>
                <span className="kb-note text-right">
                  {kind === "topic"
                    ? fmt(i.popularity) + " 个项目"
                    : kind !== "project"
                      ? kinds[kind]
                      : i.popularity
                        ? "上榜 " + fmt(i.popularity) + " 天"
                        : "榜外补充"}
                  <br />v{i.revision}
                  {i.pinned ? " · 固定" : ""}
                </span>
              </button>
            ))}
          </div>
          {list.total > list.pageSize && (
            <nav aria-label="Wiki 分页" className="kb-pages">
              <Button
                size="sm"
                variant="outline"
                disabled={page === 1}
                onClick={() => move(page - 1)}
              >
                上一页
              </Button>
              <span className="kb-note">
                {page} / {Math.ceil(list.total / list.pageSize)}
              </span>
              <Button
                size="sm"
                variant="outline"
                disabled={page * list.pageSize >= list.total}
                onClick={() => move(page + 1)}
              >
                下一页
              </Button>
            </nav>
          )}
        </>
      )}
    </div>
  )
}

export default function Wiki({ initialRepo }: { initialRepo?: string }) {
  return <Library key={initialRepo} initialRepo={initialRepo} />
}
