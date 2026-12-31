import { useSyncExternalStore } from "react"
import type { Repo } from "./data"
import type { Settings } from "./agent-client"

const favoritesKey = "gh-trending.favorites.v1"
const lastKey = "gh-trending.last-chat.v2"
const modelKey = "gh-trending.model.v1"
const importedKey = "gh-trending.personal.imported.v1"
const headers = { "Content-Type": "application/json", "X-Trending-Agent": "1" }

type Preferences = {
  lastChat: string | null
  model: Settings | null
  favorites: Repo[]
}
type Personal = Preferences & {
  enabled: boolean
  revision: number
}
type Snapshot = Personal & { ready: boolean; error: string; saving: boolean }
let current: Snapshot = {
  enabled: false,
  ready: false,
  saving: false,
  error: "",
  revision: 0,
  favorites: [],
  lastChat: null,
  model: null,
}
const subscribers = new Set<() => void>()
export const personal = () => current
function publish(update: Partial<Snapshot>) {
  current = { ...current, ...update }
  subscribers.forEach((listener) => listener())
}
function subscribe(listener: () => void) {
  subscribers.add(listener)
  return () => subscribers.delete(listener)
}
export function usePersonal() {
  return useSyncExternalStore(subscribe, personal)
}

// Serialize writes from favourites, the model picker and chat navigation. Each
// mutation uses the latest acknowledged revision, not an old React snapshot.
let pending = Promise.resolve()
function enqueue(job: () => Promise<void>) {
  pending = pending.then(job).catch((err: unknown) => {
    publish({
      saving: false,
      error:
        err instanceof Error && !(err instanceof TypeError)
          ? err.message
          : "个人数据同步失败，未确认保存。请重新读取。",
    })
  })
  return pending
}

function browserData(): Preferences {
  const favorites = JSON.parse(localStorage.getItem(favoritesKey) || "[]")
  const model = JSON.parse(sessionStorage.getItem(modelKey) || "null")
  if (
    !Array.isArray(favorites) ||
    favorites.some((r) => typeof r?.repo !== "string")
  )
    throw Error("浏览器中的收藏格式异常，尚未导入。")
  return { favorites, model, lastChat: localStorage.getItem(lastKey) }
}

async function request(
  body?: Partial<Preferences> & { revision: number; import?: true }
) {
  const res = await fetch("/api/personal", {
    method: body ? "POST" : "GET",
    headers,
    cache: "no-store",
    body: body && JSON.stringify(body),
    signal: AbortSignal.timeout(30000),
  })
  if (res.status === 409)
    throw Error("其他页面已更新个人数据，本次修改未保存。请重新读取。")
  if (!res.ok) throw Error("个人数据同步失败，未确认保存。请重新读取。")
  const data: Personal = await res.json()
  if (
    data.enabled !== false &&
    (!data.enabled ||
      !Array.isArray(data.favorites) ||
      !Number.isInteger(data.revision))
  )
    throw Error("个人数据响应无效，请重新读取。")
  return data
}

export const refreshPersonal = () =>
  enqueue(async () => {
    let data = await request()
    if (!data.enabled) {
      try {
        publish({
          ...browserData(),
          enabled: false,
          ready: true,
          revision: 0,
          error: "",
        })
      } catch {
        publish({
          ready: true,
          enabled: false,
          error: "读取浏览器收藏和偏好失败。",
        })
      }
      return
    }
    // Keep the original records intact for rollback. Never reimport a removed
    // favourite or reset a changed preference after a successful migration.
    let imported: boolean
    try {
      imported = localStorage.getItem(importedKey) === "1"
    } catch {
      publish({
        ...data,
        ready: true,
        error: "无法访问本浏览器的旧收藏，请检查站点存储权限。",
      })
      return
    }
    if (!imported) {
      const legacy = browserData()
      if (legacy.favorites.length || legacy.lastChat || legacy.model) {
        data = await request({
          ...legacy,
          import: true,
          revision: data.revision,
        })
        const keys = new Set(data.favorites.map((r) => r.repo.toLowerCase()))
        if (
          !data.enabled ||
          legacy.favorites.some((r) => !keys.has(r.repo.toLowerCase()))
        )
          throw Error("收藏迁移校验失败，原收藏仍保留在浏览器中。")
      }
      localStorage.setItem(importedKey, "1")
    }
    publish({ ...data, ready: true, error: "" })
  })

export function updatePersonal(
  change: (state: Preferences) => Partial<Preferences>
) {
  return enqueue(async () => {
    if (!current.ready || current.error) {
      if (!current.error) publish({ error: "尚未读取个人数据，修改未保存。" })
      return
    }
    const patch = change(current)
    if (!Object.keys(patch).length) return
    if (!current.enabled) {
      if (patch.favorites)
        localStorage.setItem(favoritesKey, JSON.stringify(patch.favorites))
      if (patch.model)
        sessionStorage.setItem(modelKey, JSON.stringify(patch.model))
      if (patch.lastChat !== undefined)
        localStorage.setItem(lastKey, patch.lastChat ?? "")
      publish(patch)
      return
    }
    publish({ saving: true })
    const data = await request({ ...patch, revision: current.revision })
    if (!data.enabled) throw Error("个人数据存储位置已变更，请重新读取。")
    publish({ ...data, saving: false })
  })
}

export function toggleFavorite(repo: Repo) {
  return updatePersonal(({ favorites }) => {
    const other = favorites.filter(
      (v) => v.repo.toLowerCase() !== repo.repo.toLowerCase()
    )
    return {
      favorites:
        other.length === favorites.length ? [repo, ...favorites] : other,
    }
  })
}
