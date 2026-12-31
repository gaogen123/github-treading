import type { Page, Period } from "./data"

export type PageContext = {
  page: Exclude<Page, "agent">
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
  visits?: WebVisit[]
  summary?: string
  usage?: Usage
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
    return turns
      .filter(
        (t) =>
          t.id && typeof t.question === "string" && typeof t.answer === "string"
      )
      .slice(-24)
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
  prior: Turn[],
  signal: AbortSignal,
  update: () => void
) {
  const history = prior
    .filter((t) => !t.error && t.answer)
    .slice(-4)
    .flatMap((t) => [
      {
        role: "user",
        content: ("[" + t.day + " " + t.period + "] " + t.question).slice(
          0,
          1300
        ),
      },
      { role: "assistant", content: t.answer.slice(0, 1300) },
    ])
  const response = await fetch("/api/agent/ask", {
    method: "POST",
    signal,
    headers,
    body: JSON.stringify({
      id: turn.id,
      ...turn.settings,
      question: turn.question,
      pageContext: turn.pageContext,
      history,
    }),
  })
  for await (const event of events(response)) {
    switch (event.type) {
      case "scope":
        turn.day = event.day
        turn.period = event.period
        break
      case "plan":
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
        const visits = turn.visits ?? []
        const index = visits.findIndex((v) => v.id === visit.id)
        turn.visits =
          index < 0
            ? [...visits, visit]
            : visits.map((v, i) => (i === index ? visit : v))
        break
      }
      case "install":
        turn.install = event.install
        break
      case "sources":
        turn.sources = event.sources
        turn.summary = event.summary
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
