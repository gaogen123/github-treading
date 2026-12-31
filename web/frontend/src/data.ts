import { useEffect, useState } from "react"
import briefs from "./briefs.json"
import icons from "./owners.json"

export const periods = ["daily", "weekly", "monthly"] as const
export type Period = (typeof periods)[number]
export const names = { daily: "日榜", weekly: "周榜", monthly: "月榜" }
export const growth = {
  daily: "今日新增",
  weekly: "本周新增",
  monthly: "本月新增",
}
export interface Repo {
  repo: string
  description: string | null
  language: string | null
  stars_total: number | null
  stars_period: number | null
  forks_total: number | null
  built_by?: string[]
}
export interface Snap {
  date: string
  captured_at: string | null
  captured_by_period?: Partial<Record<Period, string>>
  lists: Record<Period, Repo[]>
  archive_source?: string
  archive_url?: string
  source: string
}
export type Ranked = Repo & { rank: number; period: Period }
export type Entry = { item: Repo; first: string; last: string } & Record<
  Period,
  (number | null)[]
>
export type HistoryData = { dates: string[]; repos: Entry[] }
export type Point = { date: string; stars_total: number | null } & Record<
  Period,
  number | null
>
export type Page = "hot" | "history" | "cross" | "saved" | "tags" | "knowledge" | "diy" | "agent"
export const fmt = (n?: number | null) =>
  n == null ? "—" : n.toLocaleString("en-US")
export const brief = (r: Repo) =>
  (briefs as Record<string, string>)[r.repo] || r.description || "暂无项目描述"
export const avatar = (owner: string) =>
  (icons as Record<string, string>)[owner.toLowerCase()]
export const matches = (r: Repo, q: string, lang: string, summary?: string) =>
  (lang === "全部语言" || (r.language || "未标注") === lang) &&
  [r.repo, summary || brief(r), r.description || ""]
    .join(" ")
    .toLowerCase()
    .includes(q.trim().toLowerCase())
export const getDate = (d: string) =>
  d.replace(/^(\d+)-(\d+)-(\d+)$/, "$1年$2月$3日")
export const stamp = (d: string | null) =>
  d
    ? new Date(d).toLocaleTimeString("zh-CN", {
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
        timeZone: "Asia/Shanghai",
      })
    : ""
export const shortDate = (d: string) => d.slice(5).replace("-", "/")
export function ranks(s?: Snap) {
  const map = new Map<string, Ranked[]>()
  if (s)
    for (const p of periods)
      s.lists[p].forEach((r, i) => {
        const group = map.get(r.repo) || []
        group.push({ ...r, rank: i + 1, period: p })
        map.set(r.repo, group)
      })
  return map
}
export function useApi<T>(url: string | null, key = 0) {
  const [result, setResult] = useState<{
    url: string
    key: number
    data?: T
    error?: boolean
  }>()
  useEffect(() => {
    if (!url) return
    const controller = new AbortController()
    fetch(url, { signal: controller.signal, cache: "no-store" })
      .then(async (res) => {
        if (!res.ok) throw Error()
        const data: T = await res.json()
        if (!controller.signal.aborted) setResult({ url, key, data })
      })
      .catch(() => {
        if (!controller.signal.aborted) setResult({ url, key, error: true })
      })
    return () => controller.abort()
  }, [url, key])
  return result?.url === url ? result : undefined
}
export const colors: Record<string, string> = {
  Python: "#3572a5",
  Rust: "#dea584",
  TypeScript: "#3178c6",
  JavaScript: "#ebcc2a",
  "C++": "#f34b7d",
  "C#": "#178600",
  C: "#626977",
  Go: "#00add8",
  Java: "#b07219",
  Shell: "#6eaf31",
  Swift: "#f05138",
  Ruby: "#ce4341",
  HTML: "#e34c26",
  Vue: "#41b883",
  Kotlin: "#a97bff",
  Dart: "#00b4ab",
  "Jupyter Notebook": "#da5b0b",
  CSS: "#663399",
}
