export type Status = {
  enabled: boolean
  projects: number
  documents: number
  chunks: number
  vectors: number
  bm25: number
  failed: number
  partial: number
  fullyEmbedded: number
  structured: number
  embedding: boolean
  reranker: boolean
  rerankModel: string
}
export const statuses = {
  ready: "就绪",
  pending: "处理中",
  partial: "部分缺失",
  failed: "采集失败",
}
export type Project = {
  repo: string
  source: string
  summary: string
  documents: number
  chunks: number
  vectors: number
  status: keyof typeof statuses
  error: string | null
  updatedAt: string | null
}
export type PageData<T> = {
  items: T[]
  total: number
  page: number
  pageSize: number
}
export type Detail = PageData<{
  part: number
  section: string
  sectionSummary: string
  blockType: string
  text: string
  embedded: boolean
}> & {
  repo: string
  summary: string
  kind: string
  documents: {
    kind: string
    label: string
    url: string
    summary: string
    chunks: number
    vectors: number
    updatedAt: string | null
  }[]
}
export type SearchResponse = {
  query: string
  expansion: "codex" | "cache" | "rules" | "fallback"
  expandedTerms: string[]
  terms: string[]
  reranked: boolean
  warning: string
  elapsedMs: number
  baselineMs: number
  baseline: string[]
  results: {
    repo: string
    routes: Record<string, number>
    path: string[]
    source: string
    score: number
    summary: string
    passages: {
      kind: string
      section: string
      text: string
      url: string
      score: number
    }[]
  }[]
}
export const edgeTypes = {
  similar: "语义相似",
  alternative: "竞品替代",
  dependency: "技术依赖",
  ecosystem: "生态配套",
  synergy: "协同使用",
  stack: "技术栈相同",
}
export type Relation = {
  from: string
  to: string
  type: keyof typeof edgeTypes | "link" | "tag" | "owner" | "topic"
  label: string
  weight: number
  url: string | null
  confidence?: number
  reason?: string
  evidence?: { repo: string; kind: string; url: string; excerpt: string }[]
}
export type Graph = {
  repo: string
  nodes: { repo: string; summary: string }[]
  edges: Relation[]
  progress?: { total: number; done: number; failed: number; relations: number }
  status?: "pending" | "done" | "failed"
}
export type TestCase = { query: string; expected: string[] }
export type Trial = TestCase & { response?: SearchResponse; failed?: boolean }

export const base = "/api/knowledge/"
export const params = (fields: Record<string, string>) =>
  "?" + new URLSearchParams(fields)

async function submit<T>(
  action: string,
  body: object,
  signal?: AbortSignal
): Promise<T> {
  const res = await fetch(base + action, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Trending-Agent": "1" },
    body: JSON.stringify(body),
    signal,
  })
  if (!res.ok) {
    const error = (await res.json().catch(() => null))?.error
    throw new Error(
      typeof error === "string" ? error : "暂时无法完成请求，请稍后重试。"
    )
  }
  return res.json()
}

export const search = (query: string, signal: AbortSignal, repo?: string) =>
  submit<SearchResponse>(
    "search",
    { query: query.trim(), repo: repo?.trim() || undefined },
    signal
  )
export const retry = (repo: string) =>
  submit<{ queued: boolean }>("retry", { repo })
export const percent = (done: number, total: number) =>
  total ? Math.min(100, (100 * done) / total) : 0
export const hit = (expected: string[], found: string[]) =>
  found
    .slice(0, 5)
    .some((name) =>
      expected.some((r) => r.toLowerCase() === name.toLowerCase())
    )

export function outcome(trials: Trial[]) {
  const times: number[] = []
  let before = 0,
    after = 0,
    failed = 0,
    reranked = 0
  for (const { expected, response, failed: error } of trials) {
    if (error) failed++
    if (!response) continue
    times.push(response.elapsedMs)
    if (response.reranked) reranked++
    if (hit(expected, response.baseline)) before++
    if (
      hit(
        expected,
        response.results.map((r) => r.repo)
      )
    )
      after++
  }
  times.sort((a, b) => a - b)
  return {
    before,
    after,
    total: times.length,
    failed,
    reranked,
    p95: times[Math.ceil(times.length * 0.95) - 1] ?? null,
  }
}

export function neighbors(graph: Graph) {
  const root = graph.repo.toLowerCase()
  const byRepo = new Map<string, Relation[]>()
  for (const edge of graph.edges) {
    const from = edge.from.toLowerCase()
    const to = edge.to.toLowerCase()
    if (from !== root && to !== root) continue
    const peer = from === root ? to : from
    const edges = byRepo.get(peer) ?? []
    edges.push(edge)
    byRepo.set(peer, edges)
  }
  return graph.nodes
    .filter((n) => n.repo.toLowerCase() !== root)
    .map((n) => ({
      ...n,
      edges: (byRepo.get(n.repo.toLowerCase()) ?? []).sort(
        (a, b) => (b.confidence ?? 0) - (a.confidence ?? 0)
      ),
    }))
}

export const pageSize = 15
export function graphPage(graph: Graph, filter: string, page: number) {
  const counts = new Map<string, number>()
  const matches = []
  for (const node of neighbors(graph)) {
    if (!node.edges.length) continue
    for (const type of new Set(["", ...node.edges.map((e) => e.type)]))
      counts.set(type, (counts.get(type) ?? 0) + 1)
    const edges = filter ? node.edges.filter((e) => e.type === filter) : node.edges
    if (edges.length) matches.push({ ...node, edges })
  }
  if (filter)
    matches.sort(
      (a, b) => (b.edges[0].confidence ?? 0) - (a.edges[0].confidence ?? 0)
    )
  const current = Math.max(1, Math.min(page, Math.ceil(matches.length / pageSize)))
  return {
    counts,
    total: matches.length,
    current,
    items: matches.slice((current - 1) * pageSize, current * pageSize),
  }
}
