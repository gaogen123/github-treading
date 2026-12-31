import type { Page, Period } from "./data"

export type PageContext = {
  page: Exclude<Page, "agent" | "knowledge" | "diy">
  date: string
  period: Period
  range?: string
  search: string
  language: string
  tag?: string
  sort: "rank" | "stars_total" | "stars_period"
  pageNumber: number
  total: number
  repos: string[]
}

export type ModelInfo = {
  id: string
  label: string
  efforts: string[]
  defaultEffort: string
  fast: boolean
  ultrafast?: boolean
}
export type Catalog = { models: ModelInfo[]; defaultModel: string }
export type Settings = {
  model: string
  effort: string
  speed: "standard" | "fast" | "ultrafast"
}

export type Source = {
  id: number
  day: string
  start?: string
  period: Period
  capturedAt?: string
}
export type ToolCall = {
  id: string
  name: string
  status: "running" | "success" | "error" | "stopped"
  detail?: string
}
export type Evidence = {
  id: string
  repo: string
  url: string
  label: string
  updatedAt?: string
  excerpt?: string
}
const toolNames: Record<string, string> = {
  apply_project_change: "修改当前项目",
  query_trending: "查询榜单",
  analyze_history: "统计上榜记录",
  search_knowledge: "检索知识库",
  read_evidence: "读取原文",
  project_graph: "查询项目关系",
  read_wiki: "查阅知识 Wiki",
  wiki_search: "检索 Wiki 正文",
  wiki_read_page: "阅读 Wiki 页面",
  wiki_write_page: "保存 Wiki 页面",
  wiki_replace_text: "修订 Wiki 正文",
  wiki_flag_issue: "登记 Wiki 问题",
  wiki_read_issue: "查看 Wiki 问题",
  wiki_update_issue: "更新 Wiki 问题",
  discover_repos: "联网发现项目",
  verify_project: "核实项目资料",
  fallback: "切换到归档查询",
}
export const toolTitle = (name: string) =>
  Object.hasOwn(toolNames, name) ? toolNames[name] : name
function mergeById<T extends { id: string | number }>(
  current: T[] = [],
  added: T[] = []
) {
  const values = new Map(current.map((item) => [item.id, item]))
  for (const item of added)
    values.set(item.id, { ...values.get(item.id), ...item })
  return Array.from(values.values())
}
export type WebVisit = {
  id: string
  kind: "github" | "readme" | "website" | "release" | "search" | "result"
  label: string
  url: string
  sourceUrl?: string
  status: "running" | "success" | "error"
  detail?: string
}

// The server also verifies destination addresses before fetching. Chat history
// can outlive that request, so never blindly turn a saved URL into a link.
export function publicLink(raw: string) {
  try {
    const url = new URL(raw)
    if (
      url.protocol !== "https:" ||
      url.username ||
      url.password ||
      url.port ||
      !/^[a-z0-9.-]+\.[a-z][a-z0-9-]+$/i.test(url.hostname) ||
      /\.(localhost|local|internal|lan|home|test|invalid|example)$/i.test(
        url.hostname
      )
    )
      return null
    return url
  } catch {
    return null
  }
}

export function webSources(turn: Turn) {
  const links = new Map<string, WebVisit>()
  for (const visit of turn.visits ?? []) {
    if (visit.status !== "success" || visit.detail === "已重定向") continue
    const url = publicLink(visit.sourceUrl ?? visit.url)
    if (url) links.set(url.href, visit)
  }
  return links
}
export type CheckTest = {
  name: string
  status: "passed" | "failed" | "skipped"
  detail?: string
}
export type CheckSuite = { name: string; tests: CheckTest[] }
export type CheckLog = { command: string; lines: string[] }
export type CheckResult = CheckLog & {
  code: number
  suites: CheckSuite[]
  checkedAt: number
}
export type Usage = {
  used: number
  limit: number | null
  input: number
  output: number
  cached: number
  reasoning: number
}
export type Turn = {
  pageContext?: PageContext
  id: string
  day: string
  period: Period
  question: string
  answer: string
  error?: string
  trace?: { code: string; frames: string[] }
  elapsedMs?: number
  check?: CheckResult
  settings?: Settings
  steps?: string[]
  expanded?: boolean
  step?: number
  sources?: Source[]
  dynamic?: boolean
  tools?: ToolCall[]
  evidence?: Evidence[]
  visits?: WebVisit[]
  summary?: string
  usage?: Usage
  native?: {
    threadId: string
    turnId: string
    mode: "start" | "continue" | "restore"
    compacted: boolean
  }
  install?: { repo: string; command: string | null }
}

const headers = { "Content-Type": "application/json", "X-Trending-Agent": "1" }
const storage = "gh-trending.chat.v1"

export async function getModels(signal: AbortSignal): Promise<Catalog> {
  const response = await fetch("/api/agent/models", {
    method: "POST",
    headers,
    body: "{}",
    signal,
  })
  const result = await response.json()
  if (!response.ok || !result.models?.length)
    throw new Error(result.error || "读取模型失败")
  return result
}

export function readTurns(branch = false): Turn[] {
  const key = branch ? storage + ".original" : storage
  try {
    const turns: Turn[] = JSON.parse(sessionStorage.getItem(key) || "[]")
    return turns.filter(
      (t) =>
        t.id && typeof t.question === "string" && typeof t.answer === "string"
    )
  } catch {
    return []
  }
}

export function saveTurns(turns: Turn[], branch = false) {
  const key = branch ? storage + ".original" : storage
  try {
    if (turns.length)
      sessionStorage.setItem(key, JSON.stringify(turns.slice(-24)))
    else sessionStorage.removeItem(key)
  } catch {
    // Private browsing or a full storage quota should not block the chat.
  }
}

export function cancelTurn(id: string) {
  void fetch("/api/agent/cancel", {
    method: "POST",
    headers,
    body: JSON.stringify({ id }),
    keepalive: true,
  }).catch(() => {})
}

// Same line-delimited stream framing for answers and archive checks.
async function* events(response: Response) {
  if (!response.ok) {
    const result = await response.json().catch(() => null)
    throw new Error(result?.error || "本机分析服务暂不可用。")
  }
  if (!response.body) throw new Error("未收到本机服务的回复。")
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ""
  try {
    while (true) {
      const { done, value } = await reader.read()
      buffer += value ?? ""
      const lines = buffer.split("\n")
      buffer = done ? "" : lines.pop() || ""
      for (const line of lines) if (line.trim()) yield JSON.parse(line)
      if (done) throw new Error("回复中断，请重试。")
    }
  } finally {
    void reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}

export async function checkArchive(
  sources: Source[],
  update: (log: CheckLog) => void
): Promise<CheckResult> {
  // The isolated checker accepts at most 185 days per request. Split at
  // UTC day boundaries so a full-history citation can still be verified.
  const dayMs = 86400000
  const iso = (ms: number) => new Date(ms).toISOString().slice(0, 10)
  const first = Math.min(...sources.map((s) => Date.parse(s.start ?? s.day)))
  const last = Math.max(...sources.map((s) => Date.parse(s.day)))
  if (!Number.isFinite(first) || !Number.isFinite(last))
    throw new Error("归档日期无效。")
  if (last - first < 185 * dayMs) return checkBatch(sources, update)
  const suites = new Map<string, Map<string, CheckTest>>()
  const lines: string[] = []
  let command = ""
  let code = 0
  for (let from = first; from <= last; from += 185 * dayMs) {
    const start = iso(from)
    const end = iso(Math.min(last, from + 184 * dayMs))
    const batch = sources.flatMap((s) => {
      const begin = s.start ?? s.day
      if (begin > end || s.day < start) return []
      return [{
        ...s,
        start: begin < start ? start : begin,
        day: s.day > end ? end : s.day,
        capturedAt: s.day <= end ? s.capturedAt : undefined,
      }]
    })
    if (!batch.length) continue
    lines.push(start + " 至 " + end)
    const result = await checkBatch(batch, (log) =>
      update({ ...log, lines: [...lines, ...log.lines] })
    )
    command = result.command
    lines.push(...result.lines)
    code = Math.max(code, result.code)
    for (const suite of result.suites) {
      const tests = suites.get(suite.name) ?? new Map<string, CheckTest>()
      suites.set(suite.name, tests)
      for (const test of suite.tests) {
        const prior = tests.get(test.name)
        const status = [prior?.status, test.status]
        tests.set(test.name, {
          name: test.name,
          status: status.includes("failed") ? "failed" : status.includes("passed") ? "passed" : "skipped",
          detail: [prior?.detail, test.detail && start + " 至 " + end + " · " + test.detail].filter(Boolean).join("\n"),
        })
      }
    }
  }
  return { command, lines, code, checkedAt: Date.now(),
    suites: Array.from(suites, ([name, tests]) => ({name, tests: [...tests.values()]})) }
}

async function checkBatch(
  sources: Source[],
  update: (log: CheckLog) => void
): Promise<CheckResult> {
  const response = await fetch("/api/agent/check", {
    method: "POST",
    headers,
    body: JSON.stringify({ sources }),
    signal: AbortSignal.timeout(45000),
  })
  let log: CheckLog = { command: "", lines: [] }
  let suites: CheckSuite[] = []
  for await (const event of events(response)) {
    switch (event.type) {
      case "start":
        log = { command: event.command, lines: [] }
        update(log)
        break
      case "line":
        log = { ...log, lines: [...log.lines, event.text] }
        update(log)
        break
      case "results":
        suites = event.suites
        break
      case "exit":
        if (
          log.command &&
          suites.length &&
          (event.code === 0 || event.code === 1)
        )
          return { ...log, code: event.code, suites, checkedAt: Date.now() }
        throw new Error("校验输出不完整，请重试。")
      case "error":
        throw new Error(event.text)
    }
  }
  throw new Error("校验中断，请重试。")
}

export async function ask(
  turn: Turn,
  chat: { id: string; active: string; revision: number },
  signal: AbortSignal,
  update: () => void,
  diyId?: string
) {
  const response = await fetch("/api/agent/ask", {
    method: "POST",
    signal,
    headers,
    body: JSON.stringify({
      id: turn.id,
      ...turn.settings,
      question: turn.question,
      diyId,
      pageContext: diyId ? undefined : turn.pageContext,
      chat: { id: chat.id, branch: chat.active, revision: chat.revision },
    }),
  })
  for await (const event of events(response)) {
    switch (event.type) {
      case "scope":
        turn.day = event.day
        turn.period = event.period
        break
      case "plan":
        turn.dynamic = !!event.dynamic
        turn.steps = event.steps
        turn.expanded = event.expanded
        turn.step = 0
        break
      case "analyzing":
        turn.step = 1
        break
      case "lookup":
        turn.step = 2
        break
      case "web": {
        const visit: WebVisit = event.visit
        turn.visits = mergeById(turn.visits, [visit])
        break
      }
      case "tool":
        turn.tools = mergeById<ToolCall>(turn.tools, [event.tool])
        break
      case "evidence":
        turn.evidence = mergeById<Evidence>(turn.evidence, event.sources)
        break
      case "install":
        turn.install = event.install
        break
      case "sources":
        turn.sources = mergeById<Source>(turn.sources, event.sources)
        if (event.summary) turn.summary = event.summary
        break
      case "thinking":
        turn.step = (turn.steps?.length ?? 3) - 1
        break
      case "delta":
        turn.answer += event.text
        break
      case "usage":
        turn.usage = event.usage
        break
      case "native":
        turn.native = event.native
        break
      case "error":
        if (event.trace?.frames?.length) turn.trace = event.trace
        throw new Error(event.text)
      case "done":
        turn.step = turn.steps?.length
        return
      default:
        continue
    }
    update()
  }
}
