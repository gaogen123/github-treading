import { useState } from "react"
import { HugeiconsIcon as Icon } from "@hugeicons/react"
import { RefreshIcon, SparklesIcon } from "@hugeicons/core-free-icons"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet"
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs"
import { fmt, useApi } from "./data"
import { toolTitle } from "./agent-client"
import "./agent-insights.css"

type Preference = {
  text: string
  enabled: boolean
  id?: number
  revision?: number
}
type Tokens = {
  used: number
  input: number
  output: number
  cached: number
  reasoning: number
}
type Count = { model: string; tokens: Tokens | null }
type Step = {
  name: string
  offset: number
  duration: number
  status: string
} & Partial<Count>
type Turn = Count & {
  id: number
  startedAt: string
  preferences: number
  tools: Step[]
  status: string
  duration: number
  first: number | null
}
type Traces = {
  total: number
  pageSize: number
  failed: number
  p95: number | null
  metrics: (Count & { role: string; calls: number; known: number })[]
  items: Turn[]
}

const path = "/api/insights/"
const clean = { text: "", enabled: true }
const states: Record<string, string> = {
  success: "成功",
  error: "失败",
  stopped: "已停止",
}
const ms = (n: number | null) =>
  n == null ? "未知" : n < 1000 ? n + " ms" : (n / 1000).toFixed(1) + " 秒"

function Preferences({
  version,
  reload,
}: {
  version: number
  reload: () => void
}) {
  const state = useApi<{ items: Preference[] }>(path + "memory", version)
  const [draft, edit] = useState<Preference>(clean)
  const [pending, ask] = useState<Preference>()
  const [busy, lock] = useState(false)
  const [error, warn] = useState("")
  async function change(item: Preference, action = "save") {
    lock(true)
    warn("")
    try {
      const res = await fetch(path + action, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Trending-Agent": "1",
        },
        body: JSON.stringify({ ...item, confirmed: true }),
      })
      if (!res.ok) {
        const message = await res.json().catch(() => null)
        warn(message?.error || "保存失败，请刷新后重试。")
        return
      }
      if (draft.id === item.id) edit(clean)
      ask(undefined)
      reload()
    } catch {
      warn("无法确认修改结果，请刷新后查看。")
    } finally {
      lock(false)
    }
  }
  if (!state?.data) return <Load failed={state?.error} />
  const items = state.data.items
  return (
    <>
      <p className="ins-note">
        只保存你确认的偏好。启用的内容会随下一次提问发送给
        Codex，适用于所有对话和 Ask AI。
        停用或删除不会改写历史回答。请勿填写密钥或敏感信息。
      </p>
      <form
        className="my-4 space-y-2"
        onSubmit={(e) => {
          e.preventDefault()
          if (!busy && draft.text.trim()) void change(draft)
        }}
      >
        <label className="text-sm font-medium" htmlFor="agent-insights-pref">
          {draft.id ? "编辑记忆" : "新增记忆"}
        </label>
        <Input
          id="agent-insights-pref"
          value={draft.text}
          maxLength={200}
          placeholder="例如，优先推荐支持私有化部署的 Python 项目"
          onChange={(e) => edit({ ...draft, text: e.target.value })}
          disabled={busy}
        />
        <div className="flex items-center justify-end gap-2">
          <span className="ins-note mr-auto">{items.length} / 20 条</span>
          {draft.id && (
            <Button
              variant="ghost"
              type="button"
              size="sm"
              onClick={() => edit(clean)}
            >
              取消编辑
            </Button>
          )}
          <Button
            type="submit"
            size="sm"
            disabled={
              busy || !draft.text.trim() || (!draft.id && items.length >= 20)
            }
          >
            {draft.id ? "确认更新" : "确认保存并启用"}
          </Button>
        </div>
      </form>
      {error && (
        <p role="alert" className="text-destructive">
          {error}
        </p>
      )}
      {items.length === 0 && (
        <p className="ins-note mt-6 text-center">尚未保存长期记忆</p>
      )}
      {items.map((item) => (
        <article key={item.id} className="ins-card space-y-2">
          <p className="leading-relaxed break-words">{item.text}</p>
          <div className="flex flex-wrap items-center gap-1">
            {pending?.id === item.id ? (
              <>
                <span className="mr-auto text-xs">确认删除这条记忆？</span>
                <Button
                  variant="ghost"
                  size="xs"
                  disabled={busy}
                  onClick={() => ask(undefined)}
                >
                  取消
                </Button>
                <Button
                  variant="destructive"
                  size="xs"
                  disabled={busy}
                  onClick={() => void change(item, "remove")}
                >
                  确认删除
                </Button>
              </>
            ) : (
              <>
                <span
                  className={
                    "mr-auto text-xs " +
                    (item.enabled ? "text-primary" : "text-muted-foreground")
                  }
                >
                  {item.enabled ? "已启用" : "已停用"}
                </span>
                <Button
                  variant="ghost"
                  size="xs"
                  disabled={busy}
                  onClick={() =>
                    void change({ ...item, enabled: !item.enabled })
                  }
                >
                  {item.enabled ? "停用" : "启用"}
                </Button>
                <Button
                  variant="ghost"
                  size="xs"
                  disabled={busy}
                  onClick={() => {
                    edit(item)
                    ask(undefined)
                    warn("")
                  }}
                >
                  编辑
                </Button>
                <Button
                  variant="ghost"
                  size="xs"
                  disabled={busy}
                  onClick={() => ask(item)}
                >
                  删除
                </Button>
              </>
            )}
          </div>
        </article>
      ))}
    </>
  )
}

function Load({ failed }: { failed?: boolean }) {
  return (
    <p className="ins-note" role="status">
      {failed ? "暂时无法读取，请刷新后重试。" : "读取中…"}
    </p>
  )
}

function Breakdown({ value }: { value?: Tokens | null }) {
  return (
    <p className="ins-note">
      {value
        ? "输入 " +
          fmt(value.input) +
          " · 输出 " +
          fmt(value.output) +
          " · 其中缓存 " +
          fmt(value.cached) +
          "、推理 " +
          fmt(value.reasoning)
        : "Token 用量未知"}
    </p>
  )
}

function TraceList({ version }: { version: number }) {
  const [offset, go] = useState(0)
  const state = useApi<Traces>(path + "traces?offset=" + offset, version)
  if (!state?.data) return <Load failed={state?.error} />
  const { metrics, items, total, failed, pageSize, p95 } = state.data
  const known = metrics.reduce((n, item) => n + item.known, 0)
  const tokens = metrics.reduce((n, item) => n + (item.tokens?.used ?? 0), 0)
  return (
    <>
      <p className="ins-note">
        从功能启用起统计已结束的 Agent
        对话轮次及其查询改写，不含后台建库。未上报的用量不计入合计。
        调用链不记录提问、回答、工具参数和原文。
      </p>
      <div className="my-4 grid grid-cols-3 gap-2 text-xs tabular-nums">
        <div>
          对话轮次<strong className="ins-stat">{fmt(total)}</strong>
        </div>
        <div>
          已知 Token
          <strong className="ins-stat">{known ? fmt(tokens) : "未知"}</strong>
        </div>
        <div>
          整轮 P95<strong className="ins-stat">{ms(p95)}</strong>
        </div>
      </div>
      {metrics.map((item) => (
        <div
          className="ins-card space-y-1 tabular-nums"
          key={item.role + item.model}
        >
          <div className="flex flex-wrap justify-between gap-1">
            <strong>
              {item.role === "answer" ? "回答" : "改写"} · {item.model}
            </strong>
            <span>
              {item.tokens ? fmt(item.tokens.used) + " Token" : "未知"}
            </span>
          </div>
          <p className="ins-note">
            {item.calls} 次调用 · {item.known} 次已上报用量
          </p>
          <Breakdown value={item.tokens} />
        </div>
      ))}
      <h3 className="mt-6 mb-2 font-medium">逐轮调用链 · {failed} 轮失败</h3>
      {!items.length && (
        <p className="ins-note">暂无记录，完成一次提问后可在此查看。</p>
      )}
      {items.map((t) => (
        <details key={t.id} className="ins-card tabular-nums">
          <summary>
            #{t.id} ·{" "}
            {new Date(t.startedAt).toLocaleString("zh-CN", { hour12: false })} ·{" "}
            {states[t.status]}
            <div className="ins-note mt-1">
              {t.model} · {ms(t.duration)} · {t.tools.length} 次工具调用 ·{" "}
              {t.tokens ? fmt(t.tokens.used) + " Token" : "用量未知"}
            </div>
          </summary>
          <div className="mt-3 space-y-2 border-t pt-3">
            <p className="ins-note">
              首段回答 {ms(t.first)} · 已注入 {t.preferences} 条记忆
            </p>
            <Breakdown value={t.tokens} />
            {t.tools.map((s, i) => (
              <div className="ins-step" key={i}>
                <div className="flex flex-wrap justify-between gap-1">
                  <span>
                    {i + 1}. {toolTitle(s.name)}
                  </span>
                  <span
                    className={s.status === "error" ? "text-destructive" : ""}
                  >
                    {states[s.status]} · {ms(s.duration)}
                  </span>
                </div>
                <p className="ins-note">开始于 +{ms(s.offset)}</p>
                {s.model && (
                  <p className="ins-note">
                    改写 · {s.model} ·{" "}
                    {s.tokens ? fmt(s.tokens.used) + " Token" : "用量未知"}
                  </p>
                )}
              </div>
            ))}
          </div>
        </details>
      ))}
      {total > pageSize && (
        <div className="mt-3 flex items-center justify-between">
          <Button
            size="xs"
            variant="outline"
            disabled={!offset}
            onClick={() => go(offset - pageSize)}
          >
            上一页
          </Button>
          <span className="ins-note">
            {offset + 1}–{Math.min(offset + pageSize, total)} / {total}
          </span>
          <Button
            size="xs"
            variant="outline"
            disabled={offset + pageSize >= total}
            onClick={() => go(offset + pageSize)}
          >
            下一页
          </Button>
        </div>
      )}
    </>
  )
}

export function AgentInsights() {
  const [version, setVersion] = useState(0)
  const reload = () => setVersion((v) => v + 1)
  return (
    <Sheet
      onOpenChange={(open) => {
        if (open) reload()
      }}
    >
      <SheetTrigger
        render={
          <Button size="xs" variant="ghost" className="text-muted-foreground" />
        }
      >
        <Icon icon={SparklesIcon} data-icon="inline-start" /> 记忆与用量
      </SheetTrigger>
      <SheetContent className="ins-sheet" initialFocus={false}>
        <SheetHeader className="shrink-0 border-b pr-14">
          <SheetTitle className="flex items-center gap-2">
            记忆与用量
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label="刷新记忆与用量"
              onClick={reload}
            >
              <Icon icon={RefreshIcon} />
            </Button>
          </SheetTitle>
          <SheetDescription>Trending Agent · 远程存储</SheetDescription>
        </SheetHeader>
        <Tabs defaultValue="memory" className="min-h-0 flex-1 px-5 pb-5">
          <TabsList className="mb-2 shrink-0">
            <TabsTrigger value="memory">长期记忆</TabsTrigger>
            <TabsTrigger value="traces">调用链与 Token</TabsTrigger>
          </TabsList>
          <TabsContent
            value="memory"
            keepMounted
            className="min-h-0 overflow-y-auto px-1 pb-6"
          >
            <Preferences version={version} reload={reload} />
          </TabsContent>
          <TabsContent
            value="traces"
            className="min-h-0 overflow-y-auto px-1 pb-6"
          >
            <TraceList version={version} />
          </TabsContent>
        </Tabs>
      </SheetContent>
    </Sheet>
  )
}
