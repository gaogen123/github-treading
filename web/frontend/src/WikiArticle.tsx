import { useMemo, useState } from "react"
import Markdown from "react-markdown"
import remarkGfm from "remark-gfm"
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
  PopoverTitle,
} from "@/components/ui/popover"
import { Button } from "@/components/ui/button"
import { publicLink } from "./agent-client"

export type WikiRef = {
  id: string
  repo: string
  kind: string
  url: string
  text: string
  digest: string
  revision: number
  part: number
  section: string
}
export type Neighbor = { kind: string; key: string; title: string }
type Jump = (route: {
  kind: string
  key: string
  revision?: number
  excerpt?: string
}) => void

// Transform only Markdown text nodes, never code samples, existing links or URL targets.
type MdNode = {
  type: string
  value?: string
  children?: MdNode[]
  url?: string
}
function wikiMarkers() {
  function visit(node: MdNode) {
    if (
      !node.children ||
      ["link", "linkReference", "code", "inlineCode", "html"].includes(
        node.type
      )
    )
      return
    const parts: MdNode[] = []
    for (const child of node.children) {
      if (child.type !== "text" || !child.value) {
        visit(child)
        parts.push(child)
        continue
      }
      let start = 0
      for (const m of child.value.matchAll(
        /\[(S\d+)\]|\[\[((?:project|topic|entity|concept|synthesis|comparison):[^[\]\n]{1,180})\]\]/g
      )) {
        const index = m.index
        if (index > start)
          parts.push({ type: "text", value: child.value.slice(start, index) })
        const dest = m[2]?.split(/:(.*)/)
        const key = dest?.[1]?.trim()
        const slug =
          dest &&
          dest[0] +
            ":" +
            (["project", "entity", "concept"].includes(dest[0])
              ? key.toLowerCase()
              : key)
        const url = m[1] ? "#ref-" + m[1] : "#page-" + encodeURIComponent(slug)
        parts.push({
          type: "link",
          url,
          children: [
            { type: "text", value: m[1] || m[2].slice(m[2].indexOf(":") + 1) },
          ],
        })
        start = index + m[0].length
      }
      if (!start) parts.push(child)
      else if (start < child.value.length)
        parts.push({ type: "text", value: child.value.slice(start) })
    }
    node.children = parts
  }
  return visit
}

function Proof({ source, open }: { source: WikiRef; open?: Jump }) {
  const href = publicLink(source.url)?.href
  return (
    <>
      <strong>
        {source.repo} · {source.kind} · v{source.revision}
      </strong>
      <div className="text-xs text-muted-foreground">
        {source.section ? source.section + " · " : ""}切片 {source.part + 1}
      </div>
      <blockquote>{source.text}</blockquote>
      <div className="kb-inline">
        {open && source.revision > 0 && (
          <button
            className="kb-link"
            onClick={() =>
              open({
                kind: source.kind,
                key: source.repo.toLowerCase(),
                revision: source.revision,
                excerpt: source.text,
              })
            }
          >
            查看引用版本
          </button>
        )}
        {href && (
          <a className="kb-link" href={href} target="_blank" rel="noreferrer">
            原始链接 ↗
          </a>
        )}
      </div>
    </>
  )
}

export function WikiArticle({
  markdown,
  refs = [],
  links = [],
  open,
}: {
  markdown: string
  refs?: WikiRef[]
  links?: Neighbor[]
  open?: Jump
}) {
  const sources = new Map(refs.map((s) => [s.id, s]))
  const citations = Array.from(
    new Set(Array.from(markdown.matchAll(/\[(S\d+)\]/g), (m) => m[1]))
  ).flatMap((id) => sources.get(id) || [])
  const targets = new Map(
    links.map((l) => ["#page-" + encodeURIComponent(l.kind + ":" + l.key), l])
  )
  return (
    <div className="wiki-article">
      <Markdown
        skipHtml
        remarkPlugins={[remarkGfm, wikiMarkers]}
        components={{
          img: () => null,
          table: ({ children }) => (
            <div className="wiki-scroll">
              <table>{children}</table>
            </div>
          ),
          a: ({ href = "", children }) => {
            if (href.startsWith("#ref-")) {
              const source = sources.get(href.slice(5))
              if (!source)
                return (
                  <span className="text-destructive" title="当前版本缺少该引用">
                    [{children}]
                  </span>
                )
              return (
                <Popover>
                  <PopoverTrigger
                    className="wiki-cite"
                    aria-label={"查看引用 " + source.id}
                  >
                    {source.id}
                  </PopoverTrigger>
                  <PopoverContent className="wiki-proof w-[min(390px,91vw)]">
                    <PopoverTitle>引用 {source.id}</PopoverTitle>
                    <Proof source={source} open={open} />
                  </PopoverContent>
                </Popover>
              )
            }
            if (href.startsWith("#page-")) {
              const page = targets.get(href)
              if (page && open)
                return (
                  <button
                    className="wiki-inline-link"
                    onClick={() => open({ kind: page.kind, key: page.key })}
                  >
                    {page.title}
                  </button>
                )
              return (
                <span
                  className="wiki-unlinked"
                  title={page ? "预览中" : "暂无可跳转的页面"}
                >
                  {page?.title || children}
                </span>
              )
            }
            const url = publicLink(href)
            return url ? (
              <a
                href={url.href}
                rel="noopener noreferrer"
                target="_blank"
                title={url.hostname}
              >
                {children}
              </a>
            ) : (
              <>{children}</>
            )
          },
        }}
      >
        {markdown}
      </Markdown>
      {!!citations.length && (
        <details className="wiki-citations">
          <summary>引用原文 · {citations.length}</summary>
          {citations.map((s) => (
            <details key={s.id}>
              <summary>
                <span className="wiki-cite">{s.id}</span> {s.repo} ·{" "}
                {s.section || s.kind}
              </summary>
              <div className="wiki-proof">
                <Proof source={s} open={open} />
              </div>
            </details>
          ))}
        </details>
      )}
    </div>
  )
}

export function WikiGraph({
  title,
  links = [],
  backlinks = [],
  open,
}: {
  title: string
  links?: Neighbor[]
  backlinks?: Neighbor[]
  open: Jump
}) {
  const [more, expand] = useState(false)
  if (!links.length && !backlinks.length) return null
  const column = (label: string, items: Neighbor[]) => (
    <div className="wiki-branches">
      <span className="kb-note">
        {label} · {items.length}
      </span>
      {items.slice(0, more ? items.length : 4).map(({ kind, key, title }) => (
        <button
          key={kind + ":" + key}
          title={kind + ":" + key}
          onClick={() => open({ kind, key })}
        >
          {title}
        </button>
      ))}
      {!items.length && <span className="kb-note">暂无</span>}
    </div>
  )
  return (
    <section>
      <div className="kb-inline justify-between">
        <h3>页面关联</h3>
        {Math.max(links.length, backlinks.length) > 4 && (
          <Button variant="ghost" size="sm" onClick={() => expand(!more)}>
            {more ? "收起" : "展开全部"}
          </Button>
        )}
      </div>
      <nav className="wiki-graph" aria-label="Wiki 双向链接">
        {column("链接到这里", backlinks)}
        <strong>{title}</strong>
        {column("本页指向", links)}
      </nav>
    </section>
  )
}

// Cap the LCS table on long source documents, still showing all changed lines.
function difference(before: string, after: string) {
  const a = before.split("\n"),
    b = after.split("\n")
  const rows: { type: string; value: string }[] = []
  let i = 0,
    j = 0,
    m = a.length,
    n = b.length
  while (i < m && j < n && a[i] === b[j]) {
    i++
    j++
  }
  while (i < m && j < n && a[m - 1] === b[n - 1]) {
    m--
    n--
  }
  const start = i
  const dp =
    (m - i + 1) * (n - j + 1) <= 400000 && i < m && j < n
      ? Array.from({ length: m - i + 1 }, () => new Uint32Array(n - j + 1))
      : null
  if (dp)
    for (let x = m - 1; x >= i; x--)
      for (let y = n - 1; y >= j; y--) {
        dp[x - start][y - start] =
          a[x] === b[y]
            ? 1 + dp[x - start + 1][y - start + 1]
            : Math.max(
                dp[x - start + 1][y - start],
                dp[x - start][y - start + 1]
              )
      }
  while (i < m || j < n) {
    if (i < m && j < n && a[i] === b[j]) {
      i++
      j++
    } else if (
      i < m &&
      (j === n ||
        !dp ||
        dp[i - start + 1][j - start] >= dp[i - start][j - start + 1])
    )
      rows.push({ type: "−", value: a[i++] })
    else rows.push({ type: "+", value: b[j++] })
  }
  return rows
}
export function WikiDiff({ before, after }: { before: string; after: string }) {
  const rows = useMemo(() => difference(before, after), [before, after])
  const additions = rows.filter((r) => r.type === "+").length
  return rows.length ? (
    <>
      <p className="kb-note">
        新增 {additions} 行 · 删除 {rows.length - additions} 行
      </p>
      <pre className="wiki-document wiki-diff">
        {rows.map((row, i) => (
          <span key={i} data-added={row.type === "+"}>
            {row.type} {row.value}
            {"\n"}
          </span>
        ))}
      </pre>
    </>
  ) : (
    <p className="kb-note">两版文本内容一致。</p>
  )
}
