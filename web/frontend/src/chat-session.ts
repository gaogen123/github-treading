import { createContext, useContext, useRef, useEffect, useState } from "react"
import {
  ask,
  checkArchive,
  type CheckLog,
  cancelTurn,
  readTurns,
  saveTurns,
  type Settings,
  type PageContext,
  type Turn,
} from "./agent-client"

export type Branch = {
  id: string
  title: string
  ids: string[]
  from: string | null
  at: number
}
export type Chat = {
  id: string
  title: string
  revision: number
  updatedAt: number
  archived: boolean
  active: string
  branches: Branch[]
  turns: Record<string, Turn>
}
export type ChatSummary = Pick<
  Chat,
  "id" | "title" | "revision" | "updatedAt" | "archived"
> & { branchCount: number }
const lastKey = "gh-trending.last-chat.v2"
const uid = () => crypto.randomUUID()
const clip = (q: string) =>
  Array.from(q.replace(/\s+/g, " ").trim()).slice(0, 48).join("") ||
  "未命名对话"
function remember(id: string) {
  try {
    localStorage.setItem(lastKey, id)
  } catch {
    /* Server still has all chats. */
  }
}
function lastId() {
  try {
    return localStorage.getItem(lastKey)
  } catch {
    return null
  }
}
class Conflict extends Error {}
async function api<T>(action: string, body: unknown = {}): Promise<T> {
  const response = await fetch("/api/agent/chats/" + action, {
    method: "POST",
    cache: "no-store",
    headers: { "Content-Type": "application/json", "X-Trending-Agent": "1" },
    body: JSON.stringify(body),
  })
  if (response.status === 409)
    throw new Conflict("该对话已在其他页面更新，请刷新列表后再试。")
  if (!response.ok)
    throw new Error(
      response.status === 413
        ? "对话过长，请新建对话。"
        : "无法读写本机对话，请重试。"
    )
  return response.json()
}
const list = async () => (await api<{ chats: ChatSummary[] }>("list")).chats
const read = (id: string) => api<Chat>("read", { id })
async function write(chat: Chat) {
  const saved = await api<Pick<Chat, "revision" | "updatedAt">>("save", chat)
  return { ...chat, revision: saved.revision, updatedAt: saved.updatedAt }
}
function newChat(question: string): Chat {
  const active = uid()
  return {
    id: uid(),
    title: clip(question),
    updatedAt: 0,
    revision: 0,
    archived: false,
    active,
    branches: [{ id: active, title: "主分支", ids: [], from: null, at: 0 }],
    turns: {},
  }
}
export function activeBranch(chat: Chat) {
  return chat.branches.find((b) => b.id === chat.active)!
}
function fork(chat: Chat, at: number): Chat {
  const current = activeBranch(chat)
  const id = uid()
  const branch = {
    id,
    title: "分支 " + chat.branches.length,
    from: current.id,
    at,
    ids: current.ids.slice(0, at),
  }
  return { ...chat, active: id, branches: [...chat.branches, branch] }
}
function append(chat: Chat, turn: Turn): Chat {
  return {
    ...chat,
    archived: false,
    turns: { ...chat.turns, [turn.id]: turn },
    branches: chat.branches.map((b) =>
      b.id === chat.active ? { ...b, ids: [...b.ids, turn.id] } : b
    ),
  }
}
// Use a stable id so a reload between import and cleanup cannot duplicate a thread.
async function migrate() {
  const recent = readTurns(),
    original = readTurns(true)
  const main = original.length ? original : recent
  if (!main.length) return
  let chat = newChat(main[0].question)
  chat.id = (recent.at(-1) ?? main[main.length - 1]).id
  for (const t of main) chat = append(chat, t)
  if (original.length && recent.length) {
    let n = 0
    while (
      n < Math.min(recent.length, main.length) &&
      main[n].id === recent[n].id
    )
      n++
    chat = fork(chat, n)
    for (const t of recent.slice(n)) chat = append(chat, t)
  }
  try {
    await write(chat)
  } catch (e) {
    if (!(e instanceof Conflict)) throw e
    const existing = await read(chat.id)
    if (!Object.keys(chat.turns).every((id) => existing.turns[id]))
      await write({ ...chat, id: uid() }).then((c) => {
        chat = c
      })
  }
  remember(chat.id)
  saveTurns([])
  saveTurns([], true)
}
function describe(error: unknown) {
  return error instanceof TypeError
    ? "无法连接本机对话服务，请检查后重试。"
    : error instanceof Error
      ? error.message
      : "读取历史对话失败。"
}

export function useChatSession(enabled: boolean, edit: (text: string) => void) {
  const [chats, setChats] = useState<ChatSummary[]>([])
  const [current, setCurrent] = useState<Chat | null>(null)
  const [active, setActive] = useState<Turn | null>(null)
  const [checking, setChecking] = useState<{
    id: string
    log: CheckLog
  } | null>(null)
  const [ready, setReady] = useState(false)
  const [working, setWorking] = useState(false)
  const [error, setError] = useState("")
  const [unsaved, setUnsaved] = useState<Chat | null>(null)
  const [notice, setNotice] = useState("")
  const locked = useRef(false)
  const pending = useRef<{ id: string; controller: AbortController } | null>(
    null
  )
  const busy = working || !!unsaved
  const branch = current ? activeBranch(current) : null
  const past =
    current && branch ? branch.ids.map((id) => current.turns[id]) : []

  function display(chat: Chat | null) {
    setCurrent(chat)
    remember(chat?.id ?? "")
  }
  function updateList(chat: Chat) {
    const { id, title, revision, updatedAt, archived, branches } = chat
    setChats((rows) => [
      {
        id,
        title,
        revision,
        updatedAt,
        archived,
        branchCount: branches.length,
      },
      ...rows.filter((r) => r.id !== id),
    ])
  }
  async function run(job: () => Promise<void>) {
    if (locked.current) return
    locked.current = true
    setWorking(true)
    setError("")
    setNotice("")
    try {
      await job()
    } catch (e) {
      setError(describe(e))
    } finally {
      locked.current = false
      setWorking(false)
    }
  }
  async function persist(chat: Chat, copyIfStale = false) {
    let saved
    try {
      saved = await write(chat)
    } catch (e) {
      if (!copyIfStale || !(e instanceof Conflict)) throw e
      saved = await write({
        ...chat,
        id: uid(),
        revision: 0,
        title: clip(chat.title) + "（副本）",
      })
      setNotice("其他页面更新了原对话，本次内容已另存为副本。")
    }
    display(saved)
    updateList(saved)
    return saved
  }
  async function load() {
    if (!ready) await migrate()
    const rows = await list()
    setChats(rows)
    const target = ready ? current?.id : lastId()
    const id = target === null ? rows.find((r) => !r.archived)?.id : target
    if (id && rows.some((r) => r.id === id)) display(await read(id))
    else setCurrent(null)
    setReady(true)
  }
  useEffect(() => {
    if (!enabled || ready) return
    const timer = window.setTimeout(() => void run(load), 0)
    return () => window.clearTimeout(timer)
    // Bootstrap once, even if the user visits other dashboard pages.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, ready])
  function refresh() {
    void run(async () => {
      if (unsaved) {
        await persist(unsaved, true)
        setUnsaved(null)
      } else await load()
    })
  }
  function select(id: string) {
    if (busy) return
    void run(async () => {
      const chat = await read(id)
      display(chat)
      edit("")
    })
  }
  function fresh() {
    if (busy || !ready) return
    setError("")
    setNotice("")
    display(null)
    edit("")
  }
  function change(
    id: string,
    patch: Partial<Pick<Chat, "title" | "archived">>
  ) {
    if (busy) return
    void run(async () => {
      const base = current?.id === id ? current : await read(id)
      const saved = await write({ ...base, ...patch })
      updateList(saved)
      if (id === current?.id) {
        display(saved.archived ? null : saved)
        if (saved.archived) edit("")
      }
    })
  }
  function switchBranch(id: string) {
    if (busy || !current || id === current.active) return
    void run(async () => {
      await persist({ ...current, active: id })
      edit("")
    })
  }
  function renameBranch(title: string) {
    if (busy || !current || !title.trim()) return
    void run(async () => {
      await persist({
        ...current,
        branches: current.branches.map((b) =>
          b.id === current.active ? { ...b, title: title.trim() } : b
        ),
      })
    })
  }
  function split(at: number) {
    if (busy || !current) return
    void run(async () => {
      await persist(fork(current, at))
      edit("")
    })
  }
  function stop() {
    const job = pending.current
    if (job) {
      job.controller.abort()
      cancelTurn(job.id)
    }
  }
  function check(turn: Turn) {
    const sources = turn.sources
    if (
      !ready ||
      busy ||
      !current ||
      !sources?.length ||
      !current.turns[turn.id]
    )
      return
    void run(async () => {
      const update = (log: CheckLog) => setChecking({ id: turn.id, log })
      update({ command: "", lines: [] })
      try {
        const result = await checkArchive(sources, update).catch((error) => {
          if (error instanceof TypeError)
            throw new Error("无法连接本机校验服务。")
          if (error instanceof DOMException && error.name === "TimeoutError")
            throw new Error("校验超时，请稍后重试。")
          throw error
        })
        const updated = { ...turn, check: result }
        await persist({
          ...current,
          turns: { ...current.turns, [turn.id]: updated },
        })
      } finally {
        setChecking(null)
      }
    })
  }
  function send(
    question: string,
    settings: Settings,
    retry = false,
    pageContext?: PageContext
  ) {
    if (!ready || busy || !question.trim()) return
    void run(async () => {
      const turn: Turn = {
        id: uid(),
        question: question.trim(),
        pageContext: retry ? past.at(-1)?.pageContext : pageContext,
        day: "",
        period: "daily",
        settings,
        answer: "",
      }
      const base = current ?? newChat(turn.question)
      const prior = retry ? past.slice(0, -1) : past
      const path = retry ? fork(base, prior.length) : base
      // Persist the question first. A closed tab can't leave a fake running response.
      const saved = await persist(
        append(path, { ...turn, error: "生成中断，可重试。" }),
        true
      )
      if (!retry) edit("")
      const controller = new AbortController()
      pending.current = { id: turn.id, controller }
      setActive({ ...turn })
      const started = performance.now()
      try {
        await ask(turn, prior, controller.signal, () => setActive({ ...turn }))
      } catch (e) {
        turn.error = controller.signal.aborted ? "已停止生成" : describe(e)
      } finally {
        turn.elapsedMs = Math.round(performance.now() - started)
        pending.current = null
      }
      const finished = { ...saved, turns: { ...saved.turns, [turn.id]: turn } }
      try {
        await persist(finished, true)
      } catch (e) {
        setUnsaved(finished)
        setCurrent(finished)
        throw e
      } finally {
        setActive(null)
      }
    })
  }
  return {
    chats,
    current,
    branch,
    active,
    check,
    checking,
    past,
    busy,
    ready,
    error,
    notice,
    unsaved,
    refresh,
    select,
    fresh,
    rename: (id: string, title: string) => change(id, { title: title.trim() }),
    archive: (id: string, archived: boolean) => change(id, { archived }),
    switchBranch,
    renameBranch,
    split,
    stop,
    send,
  }
}
export const ChatContext = createContext<ReturnType<
  typeof useChatSession
> | null>(null)
export function useChats() {
  const value = useContext(ChatContext)
  if (!value) throw new Error("对话服务尚未初始化")
  return value
}
