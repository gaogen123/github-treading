import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { Progress } from "@/components/ui/progress"
import { Spinner } from "@/components/ui/spinner"
import { useApi, fmt } from "./data"
import { publicLink } from "./agent-client"
import { edgeTypes, percent } from "./knowledge-api"
import "./retrieval-quality.css"

type Score = {
  hit: number
  recall: number
  mrr: number
  ndcg: number
  p95: number
}
type ReviewKind = "graph" | "faithfulness" | "citation"
type Metrics = {
  baseline: Score | null
  enhanced: Score | null
  success: number
  failed: number
  reranked: number
  reviews: Record<ReviewKind, { yes: number; count: number }>
}
type Entry = {
  id: number
  startedAt: string
  status: "running" | "done" | "failed"
  total: number
  metrics: Metrics
}
type Source = { repo: string; url: string; kind: string; excerpt: string }
type Trial = {
  query: string
  expected: string[]
  failed?: boolean
  baseline: string[]
  enhanced: string[]
  baselineMs: number
  elapsedMs: number
  expansion?: "cache" | "codex" | "rules" | "fallback" | null
  reranked: boolean
  degraded: boolean
  sources: Source[]
}
type Sample = {
  src: string
  dst: string
  kind: keyof typeof edgeTypes
  confidence: number
  reason: string
  evidence: Source[]
}
type Run = Entry & {
  items: Trial[]
  samples: Sample[]
  answers: Record<string, { text: string; source: number }[]>
  marks: Record<string, boolean>
}
type Report = {
  run: Run | null
  history: Entry[]
  active: number | null
  questionCount: number
}
type Submit = (action: string, body: object, token: string) => Promise<void>
const path = "/api/quality/"
const kinds = {
  graph: "图谱关系准确率",
  citation: "引用准确率",
  faithfulness: "回答忠实度",
}
const statuses = { running: "运行中", done: "已完成", failed: "已中断" }
const tabs = { cases: "题目与回答", graph: "图谱复核", history: "评估历史" }
const show = (v: number) => (v * 100).toFixed(1) + "%"
const time = (date: string) =>
  new Date(date).toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  })
const headings = ["Hit@5", "Recall@5", "MRR@5", "NDCG@5", "P95"]
const cells = (s: Score | null) =>
  s
    ? [
        show(s.hit),
        show(s.recall),
        s.mrr.toFixed(3),
        s.ndcg.toFixed(3),
        fmt(s.p95) + " ms",
      ]
    : headings.map(() => "—")
const match = (repos: string[], expected: string[]) =>
  repos.some((r) => expected.some((p) => r.toLowerCase() === p.toLowerCase()))

function ScoreTable({ run }: { run: Run }) {
  const m = run.metrics
  return (
    <>
      <div className="rq-table">
        <table>
          <thead>
            <tr>
              <th>检索方式</th>
              {headings.map((h) => (
                <th key={h}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(["baseline", "enhanced"] as const).map((type) => (
              <tr key={type} className={type === "enhanced" ? "kb-accent" : ""}>
                <th>{type === "enhanced" ? "增强检索" : "原混合检索"}</th>
                {cells(m[type]).map((v, i) => (
                  <td key={headings[i]}>{v}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <details className="kb-note rq-notes">
        <summary>指标说明 · 参考答案非穷举</summary>
        <p>
          每题取前五名。Hit 统计至少命中一个参考仓库的题目比例，Recall
          取各题参考仓库找回比例的平均值。MRR 取首个命中排名倒数的平均值，NDCG
          按命中名次折减得分并与理想顺序比较。后两项范围为 0 到 1。
        </p>
        <p>
          P95 为检索服务返回的单题耗时第 95
          百分位，受缓存状态影响，不含生成回答的时间。失败项不计入以上指标。参考仓库只用于评估，其他相关项目也可能满足问题。
        </p>
      </details>
      <div className="rq-votes">
        {(Object.keys(kinds) as ReviewKind[]).map((kind) => {
          const { yes, count } = m.reviews[kind]
          return (
            <div key={kind}>
              <span>{kinds[kind]}</span>
              <strong>{count ? show(yes / count) : "—"}</strong>
              <small>
                {count ? "人工通过 " + yes + " / " + count : "暂无人工评审"}
              </small>
            </div>
          )
        })}
      </div>
    </>
  )
}

function Proof({ item, n }: { item: Source; n: number }) {
  const href = publicLink(item.url)?.href
  const name = "[" + (n + 1) + "] " + item.repo + " · " + item.kind
  return (
    <div className="rq-proof">
      {href ? (
        <a className="kb-link" href={href} target="_blank" rel="noreferrer">
          {name} ↗
        </a>
      ) : (
        name
      )}
      <p>{item.excerpt}</p>
    </div>
  )
}

type Actions = { run: Run; submit: Submit; busy: string }
function Vote({
  run,
  submit,
  busy,
  kind,
  index,
  claim = 0,
}: { kind: ReviewKind; index: number; claim?: number } & Actions) {
  const key = kind + "." + index + (kind === "graph" ? "" : "." + claim)
  const value = run.marks[key]
  const prompt = {
    graph: "关系类型、方向与理由是否正确？",
    citation: "所引原文能支持这条陈述吗？",
    faithfulness: "这条陈述符合整组证据吗？",
  }
  return (
    <div className="rq-choice">
      <span>{prompt[kind]}</span>
      <div className="kb-inline">
        {[true, false, null].map((v) => (
          <Button
            key={String(v)}
            type="button"
            size="sm"
            variant={value === v ? "default" : "outline"}
            disabled={!!busy || (v === null && value == null)}
            aria-pressed={value === v}
            onClick={() =>
              void submit(
                "review",
                { id: run.id, index, claim, kind, value: v },
                key
              )
            }
          >
            {v === true ? "通过" : v === false ? "不通过" : "清除"}
          </Button>
        ))}
      </div>
    </div>
  )
}

function Cases({ run, submit, busy }: Actions) {
  const [missed, filter] = useState(false)
  const actions = { run, submit, busy }
  const missedCount = run.items.filter(
    (t) => t.failed || !match(t.enhanced, t.expected)
  ).length
  return (
    <>
      <div className="kb-toolbar">
        <span className="kb-note">
          展开查看排名和原文。可按题生成公开样本，逐条复核回答与引用。
        </span>
        <Button
          size="sm"
          variant={missed ? "default" : "outline"}
          aria-pressed={missed}
          onClick={() => filter(!missed)}
        >
          仅看未命中与失败 · {missedCount}
        </Button>
      </div>
      {!run.items.length && (
        <p className="kb-note">
          {run.status === "running" ? "正在运行第一题…" : "本次没有可用结果。"}
        </p>
      )}
      {missed && !missedCount && (
        <p className="kb-note">当前没有未命中或失败的题目。</p>
      )}
      {run.items.map((trial, index) => {
        const { expected, failed, baseline, enhanced, sources } = trial
        if (missed && !failed && match(enhanced, expected)) return null
        const claims = run.answers[String(index)]
        const token = "answer." + index
        return (
          <details className="rq-case" key={index}>
            <summary>
              <span>
                {index + 1}. {trial.query}
              </span>
              {failed ? (
                <small>执行失败</small>
              ) : (
                <small className={match(enhanced, expected) ? "kb-accent" : ""}>
                  原{match(baseline, expected) ? "命中" : "未命中"} · 增强
                  {match(enhanced, expected) ? "命中" : "未命中"} ·{" "}
                  {fmt(trial.elapsedMs)} ms
                </small>
              )}
            </summary>
            <p className="rq-key">参考仓库 · {expected.join("，")}</p>
            {!failed && (
              <>
                <div className="rq-top">
                  {[baseline, enhanced].map((rows, col) => (
                    <div key={col}>
                      <strong>
                        {col ? "增强检索" : "原混合检索"} ·{" "}
                        {fmt(col ? trial.elapsedMs : trial.baselineMs)} ms
                      </strong>
                      {rows.map((r, j) => (
                        <p
                          className={match([r], expected) ? "kb-accent" : ""}
                          key={j}
                        >
                          {j + 1}. {r}
                        </p>
                      ))}
                      {!rows.length && <p>未召回项目</p>}
                    </div>
                  ))}
                </div>
                <p className="kb-note">
                  {trial.reranked ? "已重排" : "未使用重排"}
                  {trial.expansion && " · " + ({
                    cache: "命中改写缓存", codex: "实时 Codex 改写",
                    rules: "词表扩展", fallback: "改写失败，回退到词表",
                  })[trial.expansion]}
                  {trial.degraded && " · 检索服务返回了提示"} ·
                  以下为增强检索每个项目的首条可引用片段。
                </p>
                {sources.map((item, n) => (
                  <Proof key={n} item={item} n={n} />
                ))}
                {!claims && sources.length > 0 && (
                  <div className="kb-inline mt-3">
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={!!busy}
                      onClick={() =>
                        void submit("answer", { id: run.id, index }, token)
                      }
                    >
                      {busy === token ? (
                        <>
                          <Spinner />
                          生成中
                        </>
                      ) : (
                        "用 Codex 生成复核样本"
                      )}
                    </Button>
                    <span className="kb-note">
                      仅发送本题与上方公开片段，消耗模型额度。
                    </span>
                  </div>
                )}
                {claims?.length === 0 && (
                  <p>模型判断资料不足，未生成可核对的陈述。</p>
                )}
                {claims?.map(({ text, source }, i) => (
                  <div className="rq-claim" key={i}>
                    <strong>
                      {text} [{source + 1}]
                    </strong>
                    <Vote
                      {...actions}
                      kind="citation"
                      index={index}
                      claim={i}
                    />
                    <Vote
                      {...actions}
                      kind="faithfulness"
                      index={index}
                      claim={i}
                    />
                  </div>
                ))}
              </>
            )}
          </details>
        )
      })}
    </>
  )
}

function GraphReview(props: Actions) {
  const { samples } = props.run
  return (
    <>
      <p className="kb-note">
        每次评估从已完成的关系中按类型各抽取一条，保留当时的证据。人工通过数除以已标注样本数即为图谱关系准确率。
      </p>
      {!samples.length && (
        <p className="kb-note">本次运行时没有可抽取的关系。</p>
      )}
      {samples.map((sample, i) => (
        <details className="rq-case" key={i}>
          <summary>
            <span>
              {edgeTypes[sample.kind]} · {sample.src}{" "}
              {["dependency", "ecosystem"].includes(sample.kind) ? "→" : "与"}{" "}
              {sample.dst}
            </span>
            <small>
              {props.run.marks["graph." + i] == null
                ? "待复核"
                : props.run.marks["graph." + i]
                  ? "已通过"
                  : "未通过"}
            </small>
          </summary>
          <p>
            {sample.reason} · 模型自评 {sample.confidence}%
          </p>
          {sample.evidence.map((item, n) => (
            <Proof key={n} item={item} n={n} />
          ))}
          <Vote {...props} kind="graph" index={i} />
        </details>
      ))}
    </>
  )
}

function History({
  rows,
  select,
}: {
  rows: Entry[]
  select: (id: number) => void
}) {
  return (
    <>
      <p className="kb-note">
        最近 20 次增强检索结果。点击时间可查看该次评估的对照组、样本及人工标注。
      </p>
      <div className="rq-table">
        <table>
          <thead>
            <tr>
              <th>时间</th>
              <th>成功题数</th>
              {headings.map((h) => (
                <th key={h}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td>
                  <button className="kb-link" onClick={() => select(r.id)}>
                    #{r.id} · {time(r.startedAt)}
                  </button>
                </td>
                <td>
                  {r.metrics.success} / {r.total}
                </td>
                {cells(r.metrics.enhanced).map((v, i) => (
                  <td key={headings[i]}>{v}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

export default function RetrievalQuality() {
  const [selected, select] = useState<number | null>(null)
  const [revision, refresh] = useState(0)
  const [busy, working] = useState("")
  const [error, showError] = useState("")
  const [tab, switchTab] = useState<keyof typeof tabs>("cases")
  const state = useApi<Report>(
    path + "status" + (selected ? "?id=" + selected : ""),
    revision
  )
  const data = state?.data
  const run = data?.run
  const active = data?.active
  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => {
      if (!document.hidden) refresh((n) => n + 1)
    }, 4000)
    return () => window.clearInterval(timer)
  }, [active])
  async function submit(action: string, body: object, token: string) {
    if (busy) return
    working(token)
    showError("")
    try {
      const res = await fetch(path + action, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Trending-Agent": "1",
        },
        body: JSON.stringify(body),
      })
      const json = await res.json()
      if (!res.ok) throw new Error(json.error || "操作未完成，请稍后重试。")
      if (action === "start") {
        select(null)
        switchTab("cases")
      }
      refresh((n) => n + 1)
    } catch (e) {
      showError(e instanceof Error ? e.message : "操作未完成，请稍后重试。")
    } finally {
      working("")
    }
  }
  if (!data)
    return state?.error ? (
      <div className="kb-inline">
        暂时无法读取评估记录。
        <Button
          size="sm"
          variant="outline"
          onClick={() => refresh((n) => n + 1)}
        >
          重试
        </Button>
      </div>
    ) : (
      <Spinner />
    )
  return (
    <div className="rq">
      <div className="kb-toolbar">
        <div>
          <h2>检索与证据评估</h2>
          <p className="kb-note">
            {data.questionCount} 道固定题 · 使用远程知识库 ·
            关闭浏览器后继续运行
          </p>
        </div>
        <div className="kb-inline">
          {selected && (
            <Button size="sm" variant="outline" onClick={() => select(null)}>
              返回最新
            </Button>
          )}
          <Button
            size="sm"
            disabled={!!active || !!busy}
            onClick={() => void submit("start", {}, "start")}
          >
            {active || busy === "start" ? (
              <>
                <Spinner />
                评估中
              </>
            ) : (
              "运行全部评估"
            )}
          </Button>
        </div>
      </div>
      {error && (
        <p role="alert" className="text-destructive">
          {error}
        </p>
      )}
      {!run ? (
        <div className="kb-empty">
          运行后将在此对比原混合检索和增强检索，并保存评估历史。查询改写可能消耗
          Codex 额度。
        </div>
      ) : (
        <>
          <div className="kb-note mb-3" role="status">
            #{run.id} · {time(run.startedAt)} · {statuses[run.status]} · 成功{" "}
            {run.metrics.success} / {run.total} · 失败 {run.metrics.failed} ·
            重排 {run.metrics.reranked}
            {run.items.some(t => t.expansion) &&
              ` · 改写缓存命中 ${run.items.filter(t => t.expansion === "cache").length} 题`}
            {run.status === "running" && (
              <Progress
                className="mt-2"
                value={percent(run.items.length, run.total)}
                aria-label="评估进度"
              />
            )}
          </div>
          <ScoreTable run={run} />
          <div className="kb-filters mb-4">
            {(Object.keys(tabs) as (keyof typeof tabs)[]).map((t) => (
              <Button
                size="sm"
                key={t}
                variant="ghost"
                aria-pressed={t === tab}
                onClick={() => switchTab(t)}
              >
                {tabs[t]}
              </Button>
            ))}
          </div>
          {tab === "cases" && (
            <Cases key={run.id} run={run} busy={busy} submit={submit} />
          )}
          {tab === "graph" && (
            <GraphReview key={run.id} run={run} busy={busy} submit={submit} />
          )}
          {tab === "history" && (
            <History
              rows={data.history}
              select={(id) => {
                select(id)
                switchTab("cases")
              }}
            />
          )}
        </>
      )}
    </div>
  )
}
