import { test } from "node:test"
import assert from "node:assert/strict"
import {
  hit,
  outcome,
  neighbors,
  graphPage,
  edgeTypes,
  percent,
  retry,
  search,
  params,
} from "../src/knowledge-api.ts"

test("quality uses a case-insensitive hit in the first five repositories only", () => {
  const expected = ["name/project", "alt/b"]
  assert.equal(hit(expected, ["1", "2", "3", "4", "Alt/B"]), true)
  assert.equal(hit(expected, ["1", "2", "3", "4", "5", "name/project"]), false)
  const trials = Array.from({ length: 20 }, (_, n) => ({
    expected,
    response: {
      elapsedMs: (20 - n) * 10,
      reranked: n < 12,
      baseline: n === 1 ? ["alt/b"] : [],
      results: n === 2 ? [] : [{ repo: "name/project" }, { repo: "alt/b" }],
    },
  }))
  assert.deepEqual(outcome([...trials, { failed: true }, { expected }]), {
    before: 1,
    after: 19,
    total: 20,
    failed: 1,
    p95: 190,
    reranked: 12,
  })
  assert.equal(outcome([]).p95, null)
  assert.equal(percent(3, 0), 0)
  assert.equal(percent(3, 6), 50)
})

test("graph keeps inbound references with their direction and each distinct explanation", () => {
  const graph = {
    repo: "Team/Repo",
    nodes: [{ repo: "Team/Repo" }, { repo: "owner/b" }, { repo: "other/c" }],
    edges: [
      { from: "owner/b", to: "team/repo", type: "link" },
      { from: "Team/Repo", to: "owner/b", type: "tag" },
      { from: "other/c", to: "owner/b", type: "link" },
    ],
  }
  const peers = neighbors(graph)
  assert.deepEqual(
    peers.map((n) => n.repo),
    ["owner/b", "other/c"]
  )
  assert.deepEqual(peers[0].edges, graph.edges.slice(0, 2))
  assert.deepEqual(peers[1].edges, [])
})

test("graph filters before pagination, counts peers once and retains evidence direction", () => {
  const repo = "sample/root"
  const nodes = Array.from({ length: 18 }, (_, i) => ({ repo: "item/" + i }))
  const link = {
    from: "item/17",
    to: repo,
    type: "dependency",
    confidence: 97,
    reason: "Uses the library",
    evidence: [{ repo: "item/17", kind: "readme", excerpt: "see release" }],
  }
  const graph = {
    repo,
    nodes,
    edges: [
      ...nodes.map((n) => ({ from: repo, to: n.repo, type: "similar", confidence: 70 })),
      { ...link, from: "item/3", confidence: 81 },
      link,
    ],
  }
  const all = graphPage(graph, "", 1)
  assert.equal(Object.keys(edgeTypes).length, 6)
  assert.equal(all.items.length, 15)
  assert.equal(all.counts.get(""), 18)
  assert.equal(all.counts.get("dependency"), 2)
  assert.equal(graphPage(graph, "", 2).items.length, 3)
  const scoped = graphPage(graph, "dependency", 2)
  assert.equal(scoped.current, 1)
  assert.deepEqual(scoped.items.map((n) => n.repo), ["item/17", "item/3"])
  assert.deepEqual(scoped.items[0].edges, [link])
  assert.equal(graphPage(graph, "stack", 1).total, 0)
})

test("knowledge endpoints encode the query; rerank comparison and retry use same-origin POST", async (t) => {
  assert.equal(
    params({ q: "C++ & RAG", repo: "a/b" }),
    "?q=C%2B%2B+%26+RAG&repo=a%2Fb"
  )
  const trace = []
  t.mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(options.method, "POST")
    assert.equal(options.headers["X-Trending-Agent"], "1")
    trace.push([url, JSON.parse(options.body)])
    return Response.json({ queued: true })
  })
  const controller = new AbortController()
  await search("  知识库  ", controller.signal, "   ")
  await search("  RAG  ", controller.signal, " Name/Repo ")
  assert.deepEqual(await retry("owner/target"), { queued: true })
  assert.deepEqual(trace, [
    ["/api/knowledge/search", { query: "知识库" }],
    ["/api/knowledge/search", { query: "RAG", repo: "Name/Repo" }],
    ["/api/knowledge/retry", { repo: "owner/target" }],
  ])
})

test("failed retry surfaces the server explanation instead of reporting success", async (t) => {
  t.mock.method(globalThis, "fetch", async () =>
    Response.json({ error: "正在采集" }, { status: 400 })
  )
  await assert.rejects(retry("one/two"), /正在采集/)
})
