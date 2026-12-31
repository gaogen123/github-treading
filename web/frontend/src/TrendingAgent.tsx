import { createContext, useContext, useState, useRef, useEffect } from "react"
import Markdown, { type Components } from "react-markdown"
import { MermaidBlock } from "./MermaidBlock"
import remarkGfm from "remark-gfm"
import { HugeiconsIcon as Icon } from "@hugeicons/react"
import {
  AiChat02Icon,
  Database02Icon,
  ArrowUp02Icon,
  StopIcon,
  Copy01Icon,
  Tick02Icon,
  RefreshIcon,
  ChartIncreaseIcon,
  RankingIcon,
  Layers01Icon,
  SparklesIcon,
  Tag01Icon,
  Search01Icon,
} from "@hugeicons/core-free-icons"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  Popover,
  PopoverContent,
  PopoverTitle,
  PopoverTrigger,
} from "@/components/ui/popover"
import { Spinner } from "@/components/ui/spinner"
import {
  effortNames,
  speedNames,
  initialSettings,
  ModelSettings,
  useModelCatalog,
  type ModelCatalog,
} from "./ModelSettings"
import {
  InputGroup,
  InputGroupTextarea,
  InputGroupAddon,
  InputGroupButton,
} from "@/components/ui/input-group"
import { Bubble, BubbleContent } from "@/components/ui/bubble"
import {
  Message,
  MessageContent,
  MessageHeader,
  MessageFooter,
} from "@/components/ui/message"
import {
  MessageScrollerProvider,
  MessageScroller,
  MessageScrollerViewport,
  MessageScrollerContent,
  MessageScrollerItem,
  MessageScrollerButton,
} from "@/components/ui/message-scroller"
import { fmt, useApi } from "./data"
import { usePersonal, updatePersonal } from "./personal"
import {
  publicLink,
  webSources,
  type Source,
  type PageContext,
  type Settings,
  type Turn,
} from "./agent-client"
import { ChatContext, useChats, useChatSession } from "./chat-session"
import { useTags } from "./tags"
import { BranchBar } from "./BranchBar"
import { AgentInsights } from "./AgentInsights"
import { AgentTrace, Sources, StackTrace } from "./AgentActivity"
import { ArchiveTools } from "./ArchiveTools"
import {
  UsageMeter,
  Snippet,
  Installation,
  Citation,
  SourceSheet,
  Checkpoint,
} from "./AgentElements"
import "./agent.css"

const suggestions = [
  [
    ChartIncreaseIcon,
    "Star 增长榜",
    "最新日榜中新增 Star 最多的 5 个项目是哪些？列出排名、新增和累计 Star。",
  ],
  [SparklesIcon, "新上榜项目", "最新日榜和上一天相比，哪些项目新上榜了？"],
  [
    Layers01Icon,
    "跨榜项目",
    "最新归档有哪些项目同时进入多个榜单？列出各榜排名。",
  ],
  [RankingIcon, "半年常客", "近 6 个月，日榜中上榜天数最多的是哪些项目？"],
  [
    Tag01Icon,
    "标签分布",
    "近半年上榜项目的标签分布如何？按标签统计去重项目数，列出前 10 个和代表项目。",
  ],
] as const

const projectQuestions = [
  [Layers01Icon, "梳理功能", "根据当前项目需求、已选组件和实现，区分已实现、部分完成和尚未实现的功能。"],
  [SparklesIcon, "完善功能", "从实际使用场景出发，挑一个最值得补齐的功能，说明交互、实现步骤和验收条件。"],
  [Search01Icon, "匹配组件", "哪些开源组件可以改进这个项目？结合技术栈、许可证和接口给出接入建议。"],
  [Tick02Icon, "检查问题", "检查当前实现可能出现的错误和边界情况，按影响排序并给出修复方案。"],
] as const

const pageQuestions = [
  [
    SparklesIcon,
    "本页概览",
    "总结当前页项目的主要用途和共同趋势，举出具体项目。",
  ],
  [
    RankingIcon,
    "分析第一项",
    "当前页显示的第一个项目是什么？介绍它的用途和上榜表现。",
  ],
  [
    ChartIncreaseIcon,
    "对比项目",
    "按当前页顺序对比前 3 个项目的用途、累计 Star 和上榜表现。",
  ],
  [Layers01Icon, "语言分布", "统计当前页的编程语言分布，用 Mermaid 饼图展示。"],
  [
    Tag01Icon,
    "标签分布",
    "当前页项目的标签分布如何？按标签统计去重项目数，列出对应项目和未标注数。",
  ],
] as const

function TagQuestions({
  draft,
  edit,
  focus,
  inPanel,
  compact = false,
}: {
  draft: string
  edit: (text: string) => void
  focus: () => HTMLTextAreaElement | null
  inPanel: boolean
  compact?: boolean
}) {
  const { tags, assignments, loading, error } = useTags()
  const [open, setOpen] = useState(false)
  const [search, setSearch] = useState("")
  const picked = useRef(false)
  const usage = new Map<string, number>()
  if (open) {
    for (const entry of Object.values(assignments))
      for (const name of entry.tags) usage.set(name, (usage.get(name) ?? 0) + 1)
  }
  const options = tags
    .filter((name) => name.toLowerCase().includes(search.trim().toLowerCase()))
    .sort((a, b) => (usage.get(b) ?? 0) - (usage.get(a) ?? 0))
  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        if (next) {
          picked.current = false
          setSearch("")
        }
        setOpen(next)
      }}
    >
      <PopoverTrigger
        aria-label="按标签提问"
        title="按标签提问"
        render={
          <Button
            type="button"
            size={compact ? "icon-sm" : "sm"}
            variant={compact ? "ghost" : "outline"}
          />
        }
      >
        <Icon
          icon={compact ? Tag01Icon : Search01Icon}
          data-icon={compact ? undefined : "inline-start"}
        />
        {!compact && "按标签提问"}
      </PopoverTrigger>
      <PopoverContent
        align="end"
        className="max-h-[min(24rem,var(--available-height))] w-80 max-w-[calc(100vw-24px)] gap-3"
        finalFocus={() => (picked.current ? focus() : true)}
      >
        <PopoverTitle className="text-sm">选择项目标签，填入问题</PopoverTitle>
        <Input
          type="search"
          aria-label="搜索项目标签"
          placeholder="搜索标签，如金融"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <div className="flex min-h-0 flex-wrap gap-1.5 overflow-y-auto overscroll-contain p-1">
          {options.map((name) => {
            const question = draft.trim()
              ? draft.trimEnd() + " 「" + name + "」标签"
              : inPanel
                ? `当前页有哪些项目带有「${name}」标签？列出上榜天数和最后上榜日期。`
                : `近半年「${name}」标签下有哪些项目？按最后上榜日期倒序，列出上榜天数和最后上榜日期。`
            return (
              <Button
                key={name}
                type="button"
                size="sm"
                variant="outline"
                disabled={question.length > 2000}
                className="max-w-full"
                title={question}
                onClick={() => {
                  picked.current = true
                  edit(question)
                  setOpen(false)
                }}
              >
                <span className="truncate">{name}</span>
              </Button>
            )
          })}
          {!options.length && (
            <span className="text-xs text-muted-foreground" role="status">
              {loading
                ? "正在读取标签…"
                : error || (tags.length ? "没有匹配的标签" : "暂无项目标签")}
            </span>
          )}
        </div>
      </PopoverContent>
    </Popover>
  )
}

function CopyAnswer({ text }: { text: string }) {
  const [label, setLabel] = useState("复制")
  return (
    <Button
      variant="ghost"
      size="xs"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text)
          setLabel("已复制")
        } catch {
          setLabel("请手动复制")
        }
        setTimeout(() => setLabel("复制"), 1800)
      }}
    >
      <Icon
        icon={label === "已复制" ? Tick02Icon : Copy01Icon}
        data-icon="inline-start"
      />
      {label}
    </Button>
  )
}

const StreamingText = createContext("")

// Keep the renderer's identity stable as Markdown receives additional chunks.
const AnswerCode: Components["pre"] = ({ node, children }) => {
  const stream = useContext(StreamingText)
  const code = node?.children[0]
  if (code?.type !== "element" || code.tagName !== "code")
    return <pre>{children}</pre>
  const content = code.children
    .map((c) => (c.type === "text" ? c.value : ""))
    .join("")
    .replace(/\n$/, "")
  const language = String(code.properties.className || "代码").replace(
    /^language-/,
    ""
  )
  if (language.toLowerCase() !== "mermaid")
    return <Snippet text={content} title={language} />
  const end = node?.position?.end.offset
  const waiting =
    !!stream &&
    (!end || !/\n[ \t]*(?:`{3,}|~{3,})[ \t]*$/.test(stream.slice(0, end)))
  return (
    <MermaidBlock
      key={waiting ? "pending" : content}
      source={content}
      waiting={waiting}
    />
  )
}

function Answer({
  turn,
  view,
  streaming,
}: {
  turn: Turn
  view: (source: Source) => void
  streaming: boolean
}) {
  const sources = turn.sources ?? []
  const web = webSources(turn)
  const evidence = new Set(
    turn.evidence?.map((item) => publicLink(item.url)?.href)
  )
  const text = turn.answer.replace(
    /(`{3}[\s\S]*?(?:`{3}|$)|~{3}[\s\S]*?(?:~{3}|$)|`[^`\n]*`)|\[(\d{1,2})\](?!\()/g,
    (raw, code, id) =>
      !code && sources.some((s) => s.id === Number(id))
        ? "[" + id + "](#archive-" + id + ")"
        : raw
  )
  return (
    <div className="agent-markdown">
      <StreamingText value={streaming ? text : ""}>
        <Markdown
          remarkPlugins={[remarkGfm]}
          skipHtml
          components={{
            img: () => null,
            a: ({ href, children }) => {
              const source = sources.find((s) => href === "#archive-" + s.id)
              if (source) return <Citation source={source} view={view} />
              const url = href && publicLink(href)
              return url &&
                (web.has(url.href) ||
                  evidence.has(url.href) ||
                  /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/?$/i.test(
                    url.href
                  )) ? (
                <a
                  href={url.href}
                  title={url.hostname}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {children}
                </a>
              ) : (
                <>{children}</>
              )
            },
            pre: AnswerCode,
            table: ({ children }) => (
              <div className="answer-table">
                <table>{children}</table>
              </div>
            ),
          }}
        >
          {text}
        </Markdown>
      </StreamingText>
    </div>
  )
}

type ProjectContext = {
  models: ModelCatalog
  settings: Partial<Settings>
  configure: (settings: Settings) => void
  id: string
  title: string
  refresh: (id: string) => void
  busy: boolean
}

type Props = {
  diy?: ProjectContext
  pageContext?: PageContext
  dates: string[]
  draft: string
  edit: (text: string) => void
  repoCount?: number
  topRepo?: string
}

type KnowledgeStatus = {
  enabled: boolean
  projects: number
  documents: number
  chunks: number
  vectors: number
  pending: number
  failed: number
  partial?: number
  readmes?: number
  websites?: number
  metadata?: number
  pluginProjects?: number
  embedding: boolean
}

function KnowledgeSummary() {
  const [version, refresh] = useState(0)
  const state = useApi<KnowledgeStatus>("/api/knowledge/status", version)
  const data = state?.data
  if (!data?.enabled && !state?.error) return null
  return (
    <Popover>
      <PopoverTrigger
        render={
          <Button variant="ghost" size="xs" className="text-muted-foreground" />
        }
      >
        <Icon icon={Database02Icon} data-icon="inline-start" />
        {data
          ? "知识库 · " + fmt(data.projects) + " 个项目"
          : "知识库状态暂不可用"}
      </PopoverTrigger>
      <PopoverContent align="center" className="w-64 gap-3 text-sm">
        <div className="flex items-center justify-between">
          <PopoverTitle>远程知识库</PopoverTitle>
          <Button
            variant="ghost"
            size="icon-xs"
            aria-label="刷新知识库状态"
            onClick={() => refresh((n) => n + 1)}
          >
            <Icon icon={RefreshIcon} />
          </Button>
        </div>
        {data ? (
          <dl className="space-y-1.5 text-xs">
            {[
              ["项目", fmt(data.projects)],
              ["已获取仓库信息", fmt(data.metadata ?? 0)],
              ["GitHub 插件补采", fmt(data.pluginProjects ?? 0) + " 个项目"],
              ["文档", fmt(data.documents)],
              ["README / 官网", fmt(data.readmes ?? 0) + " / " + fmt(data.websites ?? 0)],
              [
                "已生成向量 / 文档段落",
                fmt(data.vectors) + " / " + fmt(data.chunks),
              ],
              ["等待首次采集", fmt(data.pending)],
              ["部分资料待补查", fmt(data.partial ?? 0)],
              ["采集失败，等待重试", fmt(data.failed)],
              ["向量服务", data.embedding ? "可用" : "暂不可用"],
            ].map(([name, value]) => (
              <div key={name} className="flex justify-between gap-3">
                <dt className="text-muted-foreground">{name}</dt>
                <dd className="font-medium tabular-nums">{value}</dd>
              </div>
            ))}
          </dl>
        ) : (
          <span role="status" className="text-xs">
            暂时无法获取知识库状态，请重试。
          </span>
        )}
      </PopoverContent>
    </Popover>
  )
}

function ProjectAgent({ diy, dates }: { diy: ProjectContext; dates?: string[] }) {
  const [draft, edit] = useState("")
  const profile = usePersonal()
  const session = useChatSession(profile.ready && !!diy.id, edit, diy.id)
  const { id, refresh } = diy
  const active = !!session.active
  const changed = session.active?.tools?.some(
    (tool) => tool.name === "apply_project_change" && tool.status === "success"
  )
  const wasActive = useRef(false)
  useEffect(() => {
    // Only read the project after a live tool call or turn, never replay a saved change.
    if (changed || (wasActive.current && !active)) refresh(id)
    wasActive.current = active
  }, [active, changed, id, refresh])
  return (
    <ChatContext.Provider value={session}>
      <div className="agent-page ask-panel project-agent">
        <AgentBody diy={diy} draft={draft} edit={edit} dates={dates ?? []} />
      </div>
    </ChatContext.Provider>
  )
}

type AgentProps =
  | (Props & { diy?: never })
  | { diy: ProjectContext; dates?: string[] }

export default function TrendingAgent(props: AgentProps) {
  if (props.diy) return <ProjectAgent key={props.diy.id} diy={props.diy} dates={props.dates} />
  return <AgentBody {...props} />
}

function AgentBody({
  diy,
  pageContext,
  dates,
  draft,
  edit,
  repoCount,
  topRepo,
}: Props) {
  const chat = useChats()
  const profile = usePersonal()
  const { past, active, busy, ready, stop } = chat
  const [source, view] = useState<Source>()
  const models = useModelCatalog(diy?.models)
  const { catalog, loadError } = models
  const [choice, setChoice] = useState<Settings>()
  const settings =
    catalog && profile.ready
      ? initialSettings(catalog, diy?.settings ?? choice ?? profile.model ?? {})
      : undefined
  function configure(next: Settings) {
    if (diy) return diy.configure(next)
    setChoice(next)
    void updatePersonal(() => ({ model: next })).then(() =>
      setChoice((old) => (old === next ? undefined : old))
    )
  }
  const field = useRef<HTMLTextAreaElement>(null)
  const inPanel = !!pageContext || !!diy
  useEffect(() => {
    if (ready && inPanel) field.current?.focus({ preventScroll: true })
  }, [ready, inPanel])
  const turns = active ? [...past.slice(0, -1), active] : past
  const empty = turns.length === 0
  function send(question: string, retry?: Turn) {
    if (settings && !diy?.busy) chat.send(question, settings, !!retry, pageContext)
  }
  function restore(index: number) {
    chat.split(index + 1)
    field.current?.focus()
  }

  const composer = (
    <form
      className="agent-compose"
      onSubmit={(e) => {
        e.preventDefault()
        void send(draft)
      }}
    >
      <InputGroup>
        <InputGroupTextarea
          ref={field}
          value={draft}
          maxLength={2000}
          aria-label="向 Trending Agent 提问"
          placeholder={
            diy
              ? diy.busy ? "项目更新中，可先输入下一条需求…" : "直接描述改动，或继续提问…"
              : inPanel
              ? "针对当前页面提问，或继续追问…"
              : empty
                ? "例如，昨天周榜里哪些 Python 项目新增 Star 最多？"
                : "继续追问…"
          }
          onChange={(e) => edit(e.target.value)}
          onKeyDown={(e) => {
            if (
              e.key === "Enter" &&
              !e.shiftKey &&
              !e.nativeEvent.isComposing &&
              e.keyCode !== 229
            ) {
              e.preventDefault()
              if (!active) void send(draft)
            }
          }}
        />
        <InputGroupAddon align="block-end">
          <div className="agent-settings" role="group" aria-label="Codex 设置">
            <ModelSettings
              models={models}
              settings={settings}
              configure={configure}
              disabled={!!active || !!diy?.busy}
            />
          </div>
          {!diy && !empty && (
            <TagQuestions
              compact
              draft={draft}
              edit={edit}
              focus={() => field.current}
              inPanel={!!pageContext?.repos.length}
            />
          )}
          {active ? (
            <InputGroupButton
              key="stop"
              aria-label="停止生成"
              title="停止生成"
              variant="default"
              size="icon-sm"
              type="button"
              onClick={stop}
            >
              <Icon icon={StopIcon} fill="currentColor" />
            </InputGroupButton>
          ) : (
            <InputGroupButton
              key="send"
              aria-label="发送问题"
              title="发送问题"
              type="submit"
              variant="default"
              size="icon-sm"
              disabled={!draft.trim() || !settings || !ready || busy || diy?.busy}
            >
              <Icon icon={ArrowUp02Icon} strokeWidth={2.3} />
            </InputGroupButton>
          )}
        </InputGroupAddon>
      </InputGroup>
      {loadError && (
        <p className="agent-error" role="alert">
          {loadError}
        </p>
      )}
      {settings && settings.speed !== "standard" && (
        <div className="agent-speed-note" role="status">
          {speedNames[settings.speed]}模式可能消耗更多 Codex 额度。
        </div>
      )}
    </form>
  )
  return (
    <section className="agent-body" aria-label="Trending Agent">
      <BranchBar project={!!diy} hasDraft={!!draft} focus={() => field.current?.focus()} />
      {!ready ? (
        <div className="agent-welcome">
          <div className="agent-center">
            {!chat.error && <Spinner className="mx-auto" />}
          </div>
        </div>
      ) : empty ? (
        <div className="agent-welcome">
          <div className="agent-center">
            <div className="agent-symbol">
              <Icon icon={AiChat02Icon} size={32} strokeWidth={1.75} />
            </div>
            <h1>
              {diy ? "想怎样完善这个项目？" : inPanel ? "想了解这页的哪些项目？" : "想了解哪些开源趋势？"}
            </h1>
            {diy ? (
              <p>可以咨询「{diy.title}」的实现方式，也可以直接说“帮我添加搜索功能”。明确要求修改时，Agent 会直接更新当前项目。</p>
            ) : pageContext ? (
              <p>
                {pageContext.repos.length
                  ? "回答会参考本页的项目顺序、筛选条件和榜单归档。"
                  : "本页暂无项目。你仍可以提问其他榜单或日期。"}
              </p>
            ) : (
              <p>
                基于 {dates.length} 天 GitHub Trending 归档
                {repoCount ? "，覆盖 " + repoCount + " 个项目" : ""}
              </p>
            )}
            {composer}
            {!diy && profile.enabled && (
              <div className="mt-2 flex flex-wrap items-center justify-center gap-1">
                <KnowledgeSummary />
                <AgentInsights />
              </div>
            )}
            <div className="agent-suggestions">
              {(diy ? projectQuestions : pageContext?.repos.length ? pageQuestions : suggestions).map(
                ([icon, label, text]) => (
                  <Button
                    key={label}
                    disabled={!settings || busy || diy?.busy}
                    title={text}
                    size="sm"
                    variant="outline"
                    onClick={() => void send(text)}
                  >
                    <Icon icon={icon} data-icon="inline-start" />
                    {label}
                  </Button>
                )
              )}
              {!diy && <TagQuestions
                draft={draft}
                edit={edit}
                focus={() => field.current}
                inPanel={!!pageContext?.repos.length}
              />}
            </div>
            {topRepo && (
              <Button
                className="agent-example"
                size="sm"
                variant="ghost"
                onClick={() => {
                  edit(
                    "分析 " + topRepo + " 在近 7 天日榜的排名和新增 Star 变化。"
                  )
                  field.current?.focus()
                }}
              >
                分析日榜第一名 · {topRepo}
              </Button>
            )}
          </div>
        </div>
      ) : (
        <>
          <MessageScrollerProvider autoScroll key={chat.branch?.id}>
            <MessageScroller>
              <MessageScrollerViewport>
                <MessageScrollerContent className="agent-thread">
                  {turns.flatMap((turn, index) => [
                    <MessageScrollerItem
                      key={turn.id + "-q"}
                      messageId={turn.id + "-q"}
                      scrollAnchor
                    >
                      <Message align="end">
                        <MessageContent>
                          <Bubble variant="tinted" align="end">
                            <BubbleContent className="whitespace-pre-wrap">
                              {turn.question}
                            </BubbleContent>
                          </Bubble>
                        </MessageContent>
                      </Message>
                    </MessageScrollerItem>,
                    <MessageScrollerItem key={turn.id} messageId={turn.id}>
                      <Message align="start">
                        <MessageContent>
                          <MessageHeader className="agent-byline">
                            <Icon icon={AiChat02Icon} size={19} />
                            Trending Agent
                            {turn.pageContext && (
                              <span className="text-xs text-muted-foreground">
                                {
                                  {
                                    hot: "热门发现",
                                    history: "历史趋势",
                                    cross: "跨榜分析",
                                    saved: "我的收藏",
                                    tags: "标签管理",
                                  }[turn.pageContext.page]
                                }
                                {" · "}
                                {turn.pageContext.repos.length} 个项目
                              </span>
                            )}
                          </MessageHeader>
                          <AgentTrace
                            turn={turn}
                            active={active?.id === turn.id}
                          />
                          <Bubble variant="ghost">
                            <BubbleContent>
                              {turn.answer && (
                                <Answer
                                  turn={turn}
                                  view={view}
                                  streaming={active?.id === turn.id}
                                />
                              )}
                              {turn.install && (
                                <Installation install={turn.install} />
                              )}
                              {active?.id === turn.id &&
                                ((!turn.steps && !turn.tools?.length) ||
                                  turn.answer) && (
                                  <div className="agent-pending" role="status">
                                    <Spinner aria-label="生成中" />
                                    {turn.answer
                                      ? "正在生成"
                                      : turn.steps?.[turn.step ?? 0] ||
                                        "正在准备查询…"}
                                  </div>
                                )}
                              {turn.error && (
                                <p role="alert" className="agent-error">
                                  {turn.error}
                                </p>
                              )}
                            </BubbleContent>
                          </Bubble>
                          {turn.error && turn.trace && (
                            <StackTrace trace={turn.trace} />
                          )}
                          <Sources turn={turn} view={view} />
                          <ArchiveTools
                            turn={turn}
                            active={active?.id === turn.id}
                          />
                          {active?.id !== turn.id && (
                            <MessageFooter className="gap-1">
                              {turn.settings && (
                                <span className="agent-meta">
                                  {catalog?.models.find(
                                    (m) => m.id === turn.settings?.model
                                  )?.label || turn.settings.model}{" "}
                                  ·{" "}
                                  {effortNames[turn.settings.effort] ??
                                    turn.settings.effort}{" "}
                                  · {speedNames[turn.settings.speed]}
                                </span>
                              )}
                              {turn.usage && <UsageMeter usage={turn.usage} native={turn.native} />}
                              {turn.answer && <CopyAnswer text={turn.answer} />}
                              {!diy && index === turns.length - 1 && (
                                <Button
                                  variant="ghost"
                                  size="xs"
                                  disabled={!settings || busy}
                                  title="重新生成会创建新分支，并保留当前回答"
                                  onClick={() => void send(turn.question, turn)}
                                >
                                  <Icon
                                    icon={RefreshIcon}
                                    data-icon="inline-start"
                                  />
                                  {turn.error ? "重试" : "重新生成"}
                                </Button>
                              )}
                            </MessageFooter>
                          )}
                          {!busy && !turn.error && (
                            <Checkpoint
                              index={index}
                              restore={() => restore(index)}
                            />
                          )}
                        </MessageContent>
                      </Message>
                    </MessageScrollerItem>,
                  ])}
                </MessageScrollerContent>
              </MessageScrollerViewport>
              <MessageScrollerButton />
            </MessageScroller>
          </MessageScrollerProvider>
          {composer}
        </>
      )}
      <p className="agent-note">
        {!diy && profile.enabled && !empty && <AgentInsights />}
        {profile.ready &&
          (profile.enabled ? "对话保存在远程数据库。" : "对话保存在本机。")}
        {diy ? (
          <>问题、当前分支对话和项目资料会发给 Codex。</>
        ) : (
          <>问题、当前分支对话{inPanel && "、本页筛选条件"}及相关资料会发给 Codex，按需包含项目标签。</>
        )}
        联网时，公开搜索词或仓库名会发给对应网站。
      </p>
      {source && (
        <SourceSheet
          key={source.id}
          source={source}
          dates={dates}
          close={() => view(undefined)}
        />
      )}
    </section>
  )
}
