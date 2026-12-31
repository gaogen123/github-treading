import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react"

export type TagAssignment = {
  tags: string[]
  manual: boolean
  confidence?: number
  reason?: string
  brief?: string
  sources?: { label: string; url: string }[]
  unavailable?: string[]
  model?: string
  effort?: string
  updatedAt?: string
}

type Snapshot = {
  tags: string[]
  generated?: string[]
  assignments: Record<string, TagAssignment>
  job: {
    running: boolean
    total: number
    done: number
    failed: number
    error: string
    repo?: string
    stage?: string
  }
}
type TagState = Snapshot & {
  loading: boolean
  error: string
  mutate: (body: Record<string, unknown>) => Promise<void>
  reload: () => Promise<void>
}
const Context = createContext<TagState | null>(null)
const empty: Snapshot = {
  tags: [],
  assignments: {},
  job: { running: false, total: 0, done: 0, failed: 0, error: "" },
}
export function useTags() {
  const ctx = useContext(Context)
  if (!ctx) throw new Error("缺少标签上下文")
  return ctx
}

export function TagProvider({ children }: { children: ReactNode }) {
  const [data, setData] = useState<Snapshot>()
  const [error, setError] = useState("")
  const seq = useRef(0)
  const writing = useRef(false)
  const request = useCallback(async (body?: Record<string, unknown>) => {
    if (writing.current) {
      if (body) throw Error("上一次操作正在保存，请稍后重试。")
      return
    }
    const id = ++seq.current
    if (body) writing.current = true
    try {
      const res = await fetch("/api/tags", {
        cache: "no-store",
        ...(body
          ? {
              method: "POST",
              body: JSON.stringify(body),
              headers: {
                "Content-Type": "application/json",
                "X-Trending-Agent": "1",
              },
            }
          : {}),
      })
      const json = await res.json()
      if (!res.ok) throw Error(json.error || "标签操作失败")
      if (id === seq.current) {
        setError("")
        setData(json)
      }
    } catch (err) {
      if (body)
        throw err instanceof TypeError ? Error("本机服务不可用，请重试。") : err
      if (id === seq.current) setError("无法读取本机标签，请刷新重试。")
    } finally {
      if (body) writing.current = false
    }
  }, [])
  const reload = useCallback(() => request(), [request])
  useEffect(() => {
    const initial = window.setTimeout(reload, 0)
    window.addEventListener("focus", reload)
    return () => {
      window.clearTimeout(initial)
      window.removeEventListener("focus", reload)
    }
  }, [reload])
  useEffect(() => {
    if (!data?.job.running) return
    const timer = window.setInterval(reload, 1800)
    return () => window.clearInterval(timer)
  }, [data?.job.running, reload])
  return (
    <Context.Provider
      value={{
        ...(data ?? empty),
        error,
        loading: !data && !error,
        mutate: request,
        reload,
      }}
    >
      {children}
    </Context.Provider>
  )
}
