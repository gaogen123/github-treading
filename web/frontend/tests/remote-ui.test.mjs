// Run with Node 22.18+ via node --test tests/remote-ui.test.mjs.
import { test } from "node:test"
import assert from "node:assert/strict"
import { ask, checkArchive, webSources } from "../src/agent-client.ts"
import {
  personal,
  refreshPersonal,
  toggleFavorite,
  updatePersonal,
} from "../src/personal.ts"

test("186 days are verified in two batches without losing an early failure", async (t) => {
  const batches = []
  t.mock.method(globalThis, "fetch", async (_, options) => {
    batches.push(JSON.parse(options.body).sources)
    const failed = batches.length === 1
    const events = [
      { type: "start", command: "check" },
      { type: "results", suites: [{ name: "daily", tests: [{ name: "rows", status: failed ? "failed" : "passed" }] }] },
      { type: "exit", code: Number(failed) },
    ]
    return new Response(events.map((event) => JSON.stringify(event)).join("\n") + "\n")
  })
  const result = await checkArchive([{ id: 1, period: "daily", start: "2026-06-29", day: "2026-12-31" }], () => {})
  assert.deepEqual(batches.map(([s]) => [s.start, s.day]), [["2026-06-29", "2026-12-30"], ["2026-12-31", "2026-12-31"]])
  assert.equal(result.code, 1)
  assert.equal(result.suites[0].tests[0].status, "failed")
})

function memoryStore() {
  const data = new Map()
  return {
    setItem(key, value) {
      data.set(key, value)
    },
    getItem(key) {
      return data.get(key) ?? null
    },
    removeItem(key) {
      data.delete(key)
    },
  }
}

test("browser migration preserves order, pending saves serialize, conflicts do not fake success", async (t) => {
  const local = memoryStore()
  const session = memoryStore()
  Object.defineProperty(globalThis, "localStorage", {
    value: local,
    configurable: true,
  })
  Object.defineProperty(globalThis, "sessionStorage", {
    value: session,
    configurable: true,
  })
  let state = {
    enabled: true,
    favorites: [],
    revision: 0,
    lastChat: null,
    model: null,
  }
  let imports = 0
  const stored = Array.from({ length: 18 }, (_, i) => ({
    repo: "org/P" + i,
    description: "cached " + i,
  }))
  const settings = { model: "test", effort: "high", speed: "standard" }
  local.setItem("gh-trending.favorites.v1", JSON.stringify(stored))
  session.setItem("gh-trending.model.v1", JSON.stringify(settings))
  t.mock.method(globalThis, "fetch", async (url, init) => {
    assert.equal(url, "/api/personal")
    assert.equal(init.headers["X-Trending-Agent"], "1")
    if (init.method === "POST") {
      const change = JSON.parse(init.body)
      if (change.revision !== state.revision)
        return Response.json({}, { status: 409 })
      if (change.import) imports++
      state = { ...state, ...change, revision: state.revision + 1 }
    }
    return Response.json(state)
  })
  await refreshPersonal()
  assert.deepEqual(personal().favorites, stored)
  assert.deepEqual(personal().model, settings)
  await Promise.all([
    toggleFavorite({ repo: "ORG/p0" }),
    updatePersonal(() => ({ lastChat: "new-id" })),
    toggleFavorite({ repo: "new/repo" }),
  ])
  await refreshPersonal()
  assert.equal(imports, 1)
  assert.deepEqual(personal().favorites, [
    { repo: "new/repo" },
    ...stored.slice(1),
  ])
  assert.equal(personal().lastChat, "new-id")
  assert.equal(state.revision, 4)
  assert.equal(
    local.getItem("gh-trending.favorites.v1"),
    JSON.stringify(stored)
  )
  state.revision++
  await toggleFavorite({ repo: "new/other" })
  assert.match(personal().error, /未保存/)
  assert.equal(personal().favorites[0].repo, "new/repo")
  await refreshPersonal()
  assert.equal(personal().error, "")
  state = { enabled: false }
  await refreshPersonal()
  await toggleFavorite({ repo: "local/repo" })
  assert.equal(
    JSON.parse(local.getItem("gh-trending.favorites.v1"))[0].repo,
    "local/repo"
  )
})

test("archive, tool, knowledge and web evidence remain separate across incremental updates", async (t) => {
  const row = { id: 1, period: "daily", day: "2026-12-20" }
  const tool = { id: "t1", name: "read_evidence" }
  const ev = {
    id: "k1",
    url: "https://github.com/example/demo",
    label: "README",
    repo: "example/demo",
  }
  const visit = {
    id: "w1",
    url: "https://github.com/example/demo",
    kind: "github",
    label: "项目官网",
  }
  const items = [
    { type: "plan", dynamic: true, steps: ["查询资料", "生成回答"] },
    { type: "sources", sources: [row], summary: "日报" },
    { type: "tool", tool: { ...tool, status: "running" } },
    { type: "evidence", sources: [ev] },
    { type: "tool", tool: { ...tool, status: "success", detail: "读取 1 项" } },
    {
      type: "evidence",
      sources: [
        { ...ev, excerpt: "test" },
        { ...ev, id: "k2" },
      ],
    },
    { type: "web", visit: { ...visit, status: "running" } },
    { type: "web", visit: { ...visit, status: "success" } },
    { type: "sources", sources: [{ ...row, id: 2, period: "weekly" }] },
    { type: "delta", text: "[1][2]" },
    { type: "done" },
  ]
  t.mock.method(
    globalThis,
    "fetch",
    async () => new Response(items.map((v) => JSON.stringify(v)).join("\n"))
  )
  const turn = { id: "turn-1", question: "举例", answer: "" }
  await ask(turn, { id: "chat", active: "branch", revision: 2 }, new AbortController().signal, () => {})
  assert.equal(turn.dynamic, true)
  assert.deepEqual(turn.tools, [
    { ...tool, status: "success", detail: "读取 1 项" },
  ])
  assert.deepEqual(
    turn.sources.map((v) => v.id),
    [1, 2]
  )
  assert.equal(turn.evidence.length, 2)
  assert.equal(turn.evidence[0].excerpt, "test")
  assert.equal(webSources(turn).size, 1)
  assert.equal(turn.answer, "[1][2]")
})

test("follow-up references the saved branch without copying or clipping other turns", async (t) => {
  const chat = { id: "saved-copy", active: "retry", revision: 12, turns: { other: "private" } }
  const native = { threadId: "t", turnId: "b", mode: "continue", compacted: false }
  t.mock.method(globalThis, "fetch", async (url, init) => {
    assert.equal(url, "/api/agent/ask")
    assert.deepEqual(JSON.parse(init.body), {
      id: "pending",
      question: "C选项",
      chat: { id: "saved-copy", branch: "retry", revision: 12 },
    })
    return new Response(JSON.stringify({ type: "native", native }) + '\n{"type":"done"}\n')
  })
  const current = { id: "pending", question: "C选项" }
  await ask(current, chat, new AbortController().signal, () => {})
  assert.deepEqual(current.native, native)
})
