import { lazy, Suspense, useEffect, useRef, useState } from "react"
import { ChatProvider } from "./ChatProvider"
import { TagManager, type TagScope } from "./TagManager"
import { useTags } from "./tags"
import type { PageContext } from "./agent-client"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet"
import { useReducedMotion } from "motion/react"
import { HugeiconsIcon as Icon } from "@hugeicons/react"
import {
  Search01Icon,
  RefreshIcon,
  StarIcon,
  Sorting05Icon,
  ArrowUpRight01Icon,
  Cancel01Icon,
  ArrowUpDownIcon,
  AiChat02Icon,
  Tag01Icon,
} from "@hugeicons/core-free-icons"
import {
  SidebarProvider,
  SidebarInset,
  SidebarTrigger,
} from "@/components/ui/sidebar"
import {
  Breadcrumb,
  BreadcrumbList,
  BreadcrumbItem,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from "@/components/ui/breadcrumb"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import {
  Table,
  TableHeader,
  TableBody,
  TableHead,
  TableRow,
  TableCell,
} from "@/components/ui/table"
import {
  Pagination,
  PaginationContent,
  PaginationItem,
  PaginationLink,
} from "@/components/ui/pagination"
import {
  Select,
  SelectTrigger,
  SelectContent,
  SelectValue,
  SelectGroup,
  SelectItem,
} from "@/components/ui/select"
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupInput,
} from "@/components/ui/input-group"
import { Kbd } from "@/components/ui/kbd"
import { Card, CardContent } from "@/components/ui/card"
import { Alert, AlertTitle, AlertDescription } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button, buttonVariants } from "@/components/ui/button"
import { BlurFade } from "@/components/ui/blur-fade"
import { AnimatedThemeToggler } from "@/components/ui/animated-theme-toggler"
import { ScrollProgress } from "@/components/ui/scroll-progress"
import { Highlighter } from "@/components/ui/highlighter"
import { Skeleton } from "@/components/ui/skeleton"
import { Spinner } from "@/components/ui/spinner"
import { Separator } from "@/components/ui/separator"
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
  TooltipProvider,
} from "@/components/ui/tooltip"
import { useTheme } from "@/components/theme-provider"
import { Navigation, QuickDock, sections } from "./Navigation"
import { useIsMobile } from "@/hooks/use-mobile"
import { RepoLinks } from "./RepoLinks"
import {
  DateSelect,
  Project,
  Language,
  Details,
  Save,
  Blank,
  Bars,
} from "./Parts"
import {
  type Repo,
  type HistoryData,
  type Snap,
  type Page,
  type Period,
  periods,
  names,
  growth,
  fmt,
  matches,
  ranks,
  stamp,
  useApi,
} from "./data"
import { refreshPersonal, toggleFavorite, usePersonal } from "./personal"
import "./explorer.css"

const TrendingAgent = lazy(() => import("./TrendingAgent"))
const Knowledge = lazy(() => import("./Knowledge"))
const ProjectDIY = lazy(() => import("./ProjectDIY"))

const titles = {
  hot: "热门项目",
  history: "历史趋势",
  cross: "跨榜项目",
  saved: "我的收藏",
  tags: "标签管理",
  knowledge: "知识库管理",
  diy: "项目 DIY",
  agent: "Trending Agent",
}
const parsePage = () => {
  const x = location.hash.slice(1)
  return Object.hasOwn(sections, x) ? (x as Page) : "hot"
}
const all = "全部语言"
const orderBy = {
  rank: "默认排名",
  stars_period: "新增 Star",
  stars_total: "累计 Star",
}
type Sort = keyof typeof orderBy
function Choice({
  options,
  value,
  label,
  change,
}: {
  options: string[]
  value: string
  label: string
  change: (v: string) => void
}) {
  return (
    <Select
      items={options.map((s) => ({ value: s, label: s }))}
      value={value}
      onValueChange={(v) => {
        if (v) change(v)
      }}
    >
      <SelectTrigger aria-label={label}>
        <Icon
          icon={label === "筛选标签" ? Tag01Icon : Sorting05Icon}
          data-icon="inline-start"
        />
        <SelectValue />
      </SelectTrigger>
      <SelectContent
        align="end"
        className={label === "筛选标签" ? "w-max max-w-[85vw]" : undefined}
      >
        <SelectGroup>
          {options.map((s) => (
            <SelectItem key={s} value={s}>
              {s}
            </SelectItem>
          ))}
        </SelectGroup>
      </SelectContent>
    </Select>
  )
}
export default function Explorer() {
  const { theme, setTheme } = useTheme()
  const reduceMotion = useReducedMotion()
  const [page, setPage] = useState<Page>(parsePage)
  const [date, setDate] = useState("")
  const [ver, reload] = useState(0)
  const [p, setP] = useState<Period>("daily")
  const [q, query] = useState("")
  const [animateMarks, setAnimateMarks] = useState(true)
  const [lang, language] = useState(all)
  const { tags, assignments, reload: reloadTags } = useTags()
  const [selectedTag, selectTag] = useState("")
  const [tagScope, setTagScope] = useState<TagScope>()
  const tag =
    tags.includes(selectedTag) || selectedTag === "未标注" ? selectedTag : ""
  const [sort, order] = useState<Sort>("rank")
  const profile = usePersonal()
  const saved = profile.favorites
  const [detail, open] = useState<Repo | null>(null)
  const [agentDraft, setAgentDraft] = useState("")
  const [askOpen, setAskOpen] = useState(false)
  const [range, span] = useState("近 6 个月")
  const [num, move] = useState(1)
  const input = useRef<HTMLInputElement>(null)
  const mobile = useIsMobile()
  const sites = useApi<Record<string, string | null>>("/sites.json", ver)?.data
  const datesReq = useApi<{ dates: string[] }>("/api/dates", ver)
  const dates = datesReq?.data?.dates || []
  const day = date || dates[0] || ""
  const req = useApi<Snap>(day ? "/api/snapshot?date=" + day : null, ver)
  const snap = req?.data
  const trends = useApi<HistoryData>("/api/trends", ver)
  const history = trends?.data
  const spinning =
    ver > 0 &&
    (datesReq?.key !== ver || (day && req?.key !== ver) || trends?.key !== ver)
  const dayIndex = history?.dates.indexOf(day) ?? -1
  const byRepo = ranks(snap)
  const cross = Array.from(byRepo.values()).filter((v) => v.length > 1)
  const agent = page === "agent"
  const knowledge = page === "knowledge"
  const diy = page === "diy"
  const managing = page === "tags"
  const hot = page === "hot",
    past = page === "history",
    fav = page === "saved"
  const showDate = hot || page === "cross"
  const keymap = new Map(
    history?.repos.map((r) => [r.item.repo.toLowerCase(), r])
  )
  const group = (s: string) => byRepo.get(s) || []
  const from = history?.dates.at(-1) || day
  const cut = new Date((from || "2000-01-01") + "T00:00:00Z")
  if (range === "近 3 个月" || range === "近 6 个月") {
    const d = cut.getUTCDate()
    cut.setUTCDate(1)
    cut.setUTCMonth(cut.getUTCMonth() - (range === "近 6 个月" ? 6 : 3))
    cut.setUTCDate(
      Math.min(
        d,
        new Date(
          Date.UTC(cut.getUTCFullYear(), cut.getUTCMonth() + 1, 0)
        ).getUTCDate()
      )
    )
  } else cut.setUTCDate(cut.getUTCDate() - (range === "近 7 天" ? 6 : 29))
  const startDate = cut.toISOString().slice(0, 10)
  const hdates = history?.dates.filter((d) => d >= startDate) || []
  const track = (repo: string) =>
    keymap.get(repo.toLowerCase())?.[p].slice(-hdates.length) || []
  const dayCounts = new Map<string, number>()
  function rankDays(repo: string) {
    if (!dayCounts.has(repo))
      dayCounts.set(repo, track(repo).filter(Boolean).length)
    return dayCounts.get(repo) ?? 0
  }
  const pool: Repo[] = past
    ? (history?.repos || [])
        .map((v) => v.item)
        .filter((r) => rankDays(r.repo) > 0)
        .sort(
          (a, b) =>
            rankDays(b.repo) - rankDays(a.repo) ||
            Number(b.stars_total) - Number(a.stars_total)
        )
    : fav
      ? saved.map((r) => keymap.get(r.repo.toLowerCase())?.item || r)
      : hot
        ? snap?.lists[p] || []
        : page === "cross"
          ? cross.map((g) => g[0])
          : []
  const counts: Record<string, number> = {}
  for (const r of pool) {
    const l = r.language || "未标注"
    counts[l] = (counts[l] || 0) + 1
  }
  const languages: [string, number][] = [
    [all, pool.length],
    ...Object.entries(counts).sort((a, b) => b[1] - a[1]),
  ]
  const labels = (r: Repo) => assignments[r.repo.toLowerCase()]?.tags ?? []
  const present = new Set(pool.flatMap(labels))
  const rows = pool.filter(
    (r) =>
      matches(r, q, lang, assignments[r.repo.toLowerCase()]?.brief) &&
      (!tag || (tag === "未标注" ? !labels(r).length : labels(r).includes(tag)))
  )
  if (sort !== "rank") rows.sort((a, b) => (b[sort] ?? -1) - (a[sort] ?? -1))
  const take = past || fav ? 15 : Math.max(1, rows.length),
    pages = Math.ceil(rows.length / take),
    pageNo = Math.min(num, pages || 1)
  const visibleRows = rows.slice((pageNo - 1) * take, pageNo * take)
  function reset() {
    move(1)
    language(all)
    selectTag("")
    query("")
    order("rank")
  }
  function go(next: Page) {
    setAskOpen(false)
    setAnimateMarks(true)
    setPage(next)
    location.hash = next
    reset()
    open(null)
    window.scrollTo(0, 0)
  }
  function pick(d: string) {
    setAnimateMarks(true)
    setDate(d === dates[0] ? "" : d)
    reset()
  }
  function jump(d: string) {
    pick(d)
    go("hot")
    setP("daily")
  }
  function filter(s: string) {
    setAnimateMarks(false)
    language(s)
    move(1)
  }
  function toggle(r: Repo) {
    void toggleFavorite(r)
  }
  function refresh() {
    reload((v) => v + 1)
    void reloadTags()
    void refreshPersonal()
  }
  useEffect(() => {
    const tick = window.setInterval(() => reload((v) => v + 1), 180000)
    const key = (e: KeyboardEvent) => {
      if (
        e.key === "/" &&
        input.current &&
        !document.querySelector("[role=dialog]") &&
        !document.activeElement?.matches(
          "input,textarea,[contenteditable=true]"
        ) &&
        document.activeElement !== input.current
      ) {
        e.preventDefault()
        input.current?.focus()
      }
    }
    const route = () => {
      setAskOpen(false)
      setPage(parsePage())
      reset()
      open(null)
    }
    const sync = () => void refreshPersonal()
    const initial = window.setTimeout(sync, 0)
    window.addEventListener("focus", sync)
    window.addEventListener("hashchange", route)
    window.addEventListener("keydown", key)
    window.addEventListener("storage", sync)
    return () => {
      window.clearTimeout(initial)
      window.removeEventListener("focus", sync)
      window.clearInterval(tick)
      window.removeEventListener("hashchange", route)
      window.removeEventListener("keydown", key)
      window.removeEventListener("storage", sync)
    }
  }, [])
  const hasError =
    datesReq?.error ||
    req?.error ||
    ((past || managing) && trends?.error) ||
    datesReq?.data?.dates.length === 0
  const active = (item: Repo) =>
    saved.some((x) => x.repo.toLowerCase() === item.repo.toLowerCase())
  const rankFor = (r: Repo, k: Period) =>
    group(r.repo).find((b) => b.period === k)?.rank
  const dayText = stamp(snap?.captured_at || null)
  const today = new Date().toLocaleDateString("sv-SE", {
    timeZone: "Asia/Shanghai",
  })
  const isArchive = showDate && day !== dates[0]
  const dated = showDate && (isArchive || day !== today)
  const column = dated
    ? { daily: "当日新增", weekly: "当周新增", monthly: "当月新增" }[p]
    : growth[p]
  const sortOptions = hot
    ? Object.values(orderBy)
    : [past ? "上榜天数" : "默认排序", orderBy.stars_total]
  function showSort(s: string) {
    order(
      s === orderBy.stars_total
        ? "stars_total"
        : s === orderBy.stars_period
          ? "stars_period"
          : "rank"
    )
    move(1)
  }
  const filtered = lang !== all || q.trim() || tag
  const pageContext: PageContext | undefined =
    page === "agent" || page === "knowledge" || page === "diy"
      ? undefined
      : {
          page,
          date: showDate ? day : from,
          period: hot || past ? p : "daily",
          range: past ? range : undefined,
          language: lang,
          search: (managing ? tagScope?.search || "" : q.trim()).slice(0, 256),
          tag: managing ? tagScope?.tag : tag,
          sort: managing ? "rank" : sort,
          pageNumber: managing ? tagScope?.page || 1 : pageNo,
          total: managing ? tagScope?.total || 0 : rows.length,
          repos: managing
            ? tagScope?.repos || []
            : visibleRows.map((r) => r.repo),
        }
  const scope = [
    sections[page],
    showDate && day,
    past && range,
    (past || hot) && names[p],
    lang !== all && lang,
    pageContext?.tag,
    pageContext?.search && `“${pageContext.search}”`,
    sort !== "rank" && orderBy[sort],
  ]
    .filter(Boolean)
    .join(" · ")
  const chatView = (
    <Suspense fallback={<Skeleton className="m-6 h-40" />}>
      <TrendingAgent
        pageContext={pageContext}
        dates={dates}
        draft={agentDraft}
        edit={setAgentDraft}
        repoCount={history?.repos.length}
        topRepo={
          agent && day === dates[0] ? snap?.lists.daily[0]?.repo : undefined
        }
      />
    </Suspense>
  )
  return (
    <TooltipProvider>
      <SidebarProvider>
        <ChatProvider
          enabled={profile.ready && (agent || askOpen)}
          edit={setAgentDraft}
        >
          <Navigation
            page={page}
            go={go}
            lang={lang}
            choose={filter}
            langs={languages}
            count={saved.length}
            cross={cross.length}
            history={history}
            day={day}
            select={jump}
          />
          <SidebarInset className={agent ? "agent-page" : undefined}>
            {past && !reduceMotion && (
              <ScrollProgress aria-hidden="true" data-slot="history-progress" />
            )}
            <header className="top">
              <div className="flex items-center gap-4">
                <SidebarTrigger aria-label="切换侧边栏" title="切换侧边栏" />
                <div className="h-4">
                  <Separator orientation="vertical" />
                </div>
                <Breadcrumb>
                  <BreadcrumbList>
                    <BreadcrumbItem>GitHub Trending</BreadcrumbItem>
                    <BreadcrumbSeparator />
                    <BreadcrumbItem>
                      <BreadcrumbPage>{sections[page]}</BreadcrumbPage>
                    </BreadcrumbItem>
                  </BreadcrumbList>
                </Breadcrumb>
              </div>
              <div className="tools">
                {snap && showDate && (
                  <span className="status">
                    {!dated && <i />}
                    {dated
                      ? (isArchive ? "历史快照" : "最新快照") +
                        " · " +
                        snap.date
                      : dayText + " 采集"}
                  </span>
                )}
                {!diy && (
                  <>
                    <Tooltip>
                      <TooltipTrigger
                        render={
                          <Button
                            variant="ghost"
                            size="icon"
                            aria-label="刷新数据"
                            aria-busy={!!spinning}
                            onClick={refresh}
                          />
                        }
                      >
                        {spinning ? (
                          <Spinner aria-label="正在刷新" />
                        ) : (
                          <Icon icon={RefreshIcon} />
                        )}
                      </TooltipTrigger>
                      <TooltipContent>
                        {isArchive ? "重新读取所选日期的快照" : "重新读取数据"}
                      </TooltipContent>
                    </Tooltip>
                    <div className="mx-1 h-4">
                      <Separator orientation="vertical" />
                    </div>
                  </>
                )}
                <AnimatedThemeToggler
                  className={buttonVariants({ variant: "ghost", size: "icon" })}
                  aria-label="切换主题"
                  title="切换明暗主题"
                  duration={300}
                  theme={
                    theme === "system"
                      ? matchMedia("(prefers-color-scheme: dark)").matches
                        ? "dark"
                        : "light"
                      : theme
                  }
                  onThemeChange={setTheme}
                />
              </div>
            </header>
            {profile.error && (
              <div
                role="alert"
                className="flex flex-wrap items-center justify-center gap-2 border-b bg-background px-3 py-1 text-xs text-destructive"
              >
                {profile.error}
                <Button
                  variant="outline"
                  size="xs"
                  onClick={() => void refreshPersonal()}
                >
                  重新读取
                </Button>
              </div>
            )}
            {agent && day && !datesReq?.error ? (
              chatView
            ) : (
              <section className="workspace">
                {diy ? (
                  <Suspense fallback={<Skeleton className="h-96" />}>
                    <ProjectDIY />
                  </Suspense>
                ) : knowledge ? (
                  <Suspense fallback={<Skeleton className="h-96" />}>
                    <Knowledge version={ver} inputRef={input} />
                  </Suspense>
                ) : hasError ? (
                  <Alert>
                    <AlertTitle>未能加载榜单归档</AlertTitle>
                    <AlertDescription>
                      检查采集服务与数据库连接后重试。
                      <Button onClick={refresh}>重试</Button>
                    </AlertDescription>
                  </Alert>
                ) : fav && !profile.ready && profile.error ? (
                  <Alert>
                    <AlertTitle>无法读取收藏</AlertTitle>
                  </Alert>
                ) : !snap ||
                  (fav && !profile.ready) ||
                  ((past || managing) && !history) ? (
                  <div className="flex flex-col gap-4">
                    <Skeleton className="h-10 w-44" />
                    <Skeleton className="h-96" />
                  </div>
                ) : managing && history ? (
                  <TagManager
                    history={history}
                    open={open}
                    inputRef={input}
                    onScope={setTagScope}
                  />
                ) : (
                  <>
                    <div className="heading">
                      <div>
                        <div className="flex flex-wrap items-center gap-3">
                          <h1>{titles[page]}</h1>
                          {isArchive && (
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => pick(dates[0])}
                            >
                              返回最新榜单
                            </Button>
                          )}
                        </div>
                        {past && (
                          <p>
                            {hdates[0]} 至 {hdates.at(-1)} ·
                            柱越高排名越靠前，空白表示未上榜
                          </p>
                        )}
                        {page === "cross" && (
                          <p>同一天出现在两个或更多榜单的项目</p>
                        )}
                        {fav && (
                          <p>
                            {profile.enabled
                              ? "收藏同步到远程数据库"
                              : "收藏保存在当前浏览器"}
                            ，展示项目最近一次上榜的数据
                          </p>
                        )}
                      </div>
                      {showDate && (
                        <DateSelect dates={dates} day={day} pick={pick} />
                      )}
                      {past && (
                        <Choice
                          label="时间范围"
                          options={[
                            "近 7 天",
                            "近 30 天",
                            "近 3 个月",
                            "近 6 个月",
                          ]}
                          value={range}
                          change={(s) => {
                            span(s)
                            reset()
                          }}
                        />
                      )}
                    </div>
                    <div className="toolbar">
                      {hot || past ? (
                        <Tabs
                          value={p}
                          onValueChange={(v) => {
                            setP(v as Period)
                            filter(all)
                            setAnimateMarks(true)
                            order("rank")
                          }}
                        >
                          <TabsList aria-label="榜单周期">
                            {periods.map((k) => (
                              <TabsTrigger key={k} value={k}>
                                {names[k]}
                                {hot && (
                                  <span className="total">
                                    {snap.lists[k].length}
                                  </span>
                                )}
                              </TabsTrigger>
                            ))}
                          </TabsList>
                        </Tabs>
                      ) : (
                        <strong>{rows.length} 个项目</strong>
                      )}
                      <div className="filters">
                        <InputGroup className="search">
                          <InputGroupAddon>
                            <Icon icon={Search01Icon} />
                          </InputGroupAddon>
                          <InputGroupInput
                            aria-label="搜索项目"
                            ref={input}
                            value={q}
                            placeholder="搜索项目或简介"
                            onChange={(e) => {
                              query(e.target.value)
                              setAnimateMarks(false)
                              move(1)
                            }}
                          />
                          <InputGroupAddon align="inline-end">
                            {q ? (
                              <InputGroupButton
                                size="icon-xs"
                                aria-label="清空搜索"
                                onClick={() => {
                                  query("")
                                  move(1)
                                }}
                              >
                                <Icon icon={Cancel01Icon} />
                              </InputGroupButton>
                            ) : (
                              <Kbd>/</Kbd>
                            )}
                          </InputGroupAddon>
                        </InputGroup>
                        <Choice
                          label="筛选标签"
                          options={[
                            "全部标签",
                            ...tags.filter((t) => present.has(t) || t === tag),
                            "未标注",
                          ]}
                          value={tag || "全部标签"}
                          change={(t) => {
                            selectTag(t === "全部标签" ? "" : t)
                            setAnimateMarks(false)
                            move(1)
                          }}
                        />
                        <Choice
                          label="排序方式"
                          options={sortOptions}
                          value={
                            sort === "rank" ? sortOptions[0] : orderBy[sort]
                          }
                          change={showSort}
                        />
                      </div>
                    </div>
                    {filtered && (
                      <div className="found">
                        <span>
                          {lang} · {tag && tag + " · "}
                          {rows.length} 个匹配项目
                        </span>
                        <Button variant="ghost" size="sm" onClick={reset}>
                          清除筛选
                          <Icon icon={Cancel01Icon} data-icon="inline-end" />
                        </Button>
                      </div>
                    )}
                    <BlurFade
                      key={[page, p, date, range].join("/")}
                      className="board-transition"
                      duration={0.16}
                      direction="up"
                      offset={2}
                      blur="0px"
                      initial={reduceMotion ? false : "hidden"}
                    >
                      <Card className="board">
                        <CardContent>
                          {!rows.length ? (
                            <Blank saved={fav && !saved.length} />
                          ) : (
                            <Table className={page}>
                              <TableHeader>
                                <TableRow>
                                  {hot && (
                                    <TableHead className="pos">排名</TableHead>
                                  )}
                                  <TableHead className="project">
                                    项目
                                  </TableHead>
                                  <TableHead className="lang">语言</TableHead>
                                  {hot && (
                                    <TableHead className="gain">
                                      <button
                                        onClick={() =>
                                          showSort(
                                            sort === "stars_period"
                                              ? ""
                                              : orderBy.stars_period
                                          )
                                        }
                                      >
                                        <span>
                                          {column}
                                          {dated && (
                                            <small className="block">
                                              {day.slice(5).replace("-", "/")}
                                            </small>
                                          )}
                                        </span>
                                        <Icon icon={ArrowUpDownIcon} />
                                      </button>
                                    </TableHead>
                                  )}
                                  {past && (
                                    <>
                                      <TableHead className="timeline">
                                        排名趋势
                                      </TableHead>
                                      <TableHead className="days">
                                        上榜天数
                                      </TableHead>
                                    </>
                                  )}
                                  {page === "cross" &&
                                    periods.map((k) => (
                                      <TableHead key={k} className="rank-cell">
                                        {names[k]}
                                      </TableHead>
                                    ))}
                                  <TableHead className="stars">
                                    <button
                                      onClick={() =>
                                        showSort(
                                          sort === "stars_total"
                                            ? ""
                                            : orderBy.stars_total
                                        )
                                      }
                                    >
                                      累计 Star
                                      <Icon icon={ArrowUpDownIcon} />
                                    </button>
                                  </TableHead>
                                  {hot && (
                                    <TableHead className="also">
                                      跨榜排名
                                    </TableHead>
                                  )}
                                  {fav && (
                                    <TableHead className="recent">
                                      最近上榜
                                    </TableHead>
                                  )}
                                  <TableHead className="save">
                                    {mobile ? "收藏" : "操作"}
                                  </TableHead>
                                </TableRow>
                              </TableHeader>
                              <TableBody>
                                {visibleRows.map((r) => {
                                  const rank = rankFor(r, p),
                                    other = group(r.repo).filter(
                                      (e) => e.period !== p
                                    )
                                  const series = keymap.get(
                                    r.repo.toLowerCase()
                                  )?.[p]
                                  const homepage = sites?.[r.repo.toLowerCase()]
                                  const newEntry =
                                    hot &&
                                    dayIndex > 0 &&
                                    series?.[dayIndex] != null &&
                                    series[dayIndex - 1] === null
                                  return (
                                    <TableRow
                                      key={r.repo}
                                      onClick={() => open(r)}
                                    >
                                      {hot && (
                                        <TableCell className="pos">
                                          <span data-rank={rank}>{rank}</span>
                                        </TableCell>
                                      )}
                                      <TableCell className="project">
                                        <Project
                                          item={r}
                                          summary={
                                            assignments[r.repo.toLowerCase()]
                                              ?.brief
                                          }
                                          open={open}
                                          links={
                                            mobile && (
                                              <RepoLinks
                                                repo={r.repo}
                                                homepage={homepage}
                                                layout="mobile"
                                              />
                                            )
                                          }
                                          badge={
                                            newEntry && (
                                              <small
                                                className="new-entry shrink-0"
                                                title={`与 ${history?.dates[dayIndex - 1]} ${names[p]}相比新上榜，含重新上榜`}
                                              >
                                                {reduceMotion ? (
                                                  "新上榜"
                                                ) : (
                                                  <Highlighter
                                                    animate={animateMarks}
                                                    color="var(--entry-mark)"
                                                    animationDuration={320}
                                                    iterations={1}
                                                    padding={1}
                                                    multiline={false}
                                                  >
                                                    新上榜
                                                  </Highlighter>
                                                )}
                                              </small>
                                            )
                                          }
                                        />
                                      </TableCell>
                                      <TableCell className="lang">
                                        <Language item={r} />
                                      </TableCell>
                                      {hot && (
                                        <TableCell className="gain">
                                          <span>
                                            <Icon icon={ArrowUpRight01Icon} />
                                            {r.stars_period == null
                                              ? "—"
                                              : "+" + fmt(r.stars_period)}
                                          </span>
                                        </TableCell>
                                      )}
                                      {past && (
                                        <>
                                          <TableCell className="timeline">
                                            <Bars
                                              dates={hdates}
                                              values={track(r.repo)}
                                              label={r.repo + "排名"}
                                              rank
                                            />
                                          </TableCell>
                                          <TableCell className="days">
                                            {rankDays(r.repo)} 天
                                          </TableCell>
                                        </>
                                      )}
                                      {page === "cross" &&
                                        periods.map((k) => (
                                          <TableCell
                                            key={k}
                                            className="rank-cell"
                                          >
                                            {rankFor(r, k)
                                              ? "#" + rankFor(r, k)
                                              : "—"}
                                          </TableCell>
                                        ))}
                                      <TableCell className="stars">
                                        <span>
                                          <Icon icon={StarIcon} />
                                          {fmt(r.stars_total)}
                                        </span>
                                      </TableCell>
                                      {hot && (
                                        <TableCell className="also">
                                          {other.length
                                            ? other.map((x) => (
                                                <div
                                                  className={"tag " + x.period}
                                                  key={x.period}
                                                >
                                                  <Badge variant="secondary">
                                                    {names[x.period]} #{x.rank}
                                                  </Badge>
                                                </div>
                                              ))
                                            : "—"}
                                        </TableCell>
                                      )}
                                      {fav && (
                                        <TableCell className="recent">
                                          {keymap.get(r.repo.toLowerCase())
                                            ?.last || "—"}
                                        </TableCell>
                                      )}
                                      <TableCell className="save">
                                        <div className="row-actions">
                                          {!mobile && (
                                            <RepoLinks
                                              repo={r.repo}
                                              homepage={homepage}
                                              layout="row"
                                            />
                                          )}
                                          <Save
                                            item={r}
                                            active={active(r)}
                                            toggle={toggle}
                                          />
                                        </div>
                                      </TableCell>
                                    </TableRow>
                                  )
                                })}
                              </TableBody>
                            </Table>
                          )}
                        </CardContent>
                      </Card>
                    </BlurFade>
                    <footer>
                      <span>共 {rows.length} 个项目</span>
                      {pages > 1 ? (
                        <Pagination>
                          <PaginationContent>
                            {[
                              1,
                              ...[pageNo - 1, pageNo, pageNo + 1].filter(
                                (n) => n > 1 && n < pages
                              ),
                              pages,
                            ].map((n) => (
                              <PaginationItem key={n}>
                                <PaginationLink
                                  href={"#" + page}
                                  isActive={n === pageNo}
                                  onClick={(e) => {
                                    e.preventDefault()
                                    move(n)
                                    window.scrollTo(0, 0)
                                  }}
                                >
                                  {n}
                                </PaginationLink>
                              </PaginationItem>
                            ))}
                          </PaginationContent>
                        </Pagination>
                      ) : showDate ? (
                        <a
                          target="_blank"
                          rel="noreferrer"
                          href={snap.archive_url || snap.source}
                        >
                          来源 ·{" "}
                          {snap.archive_source || "本机采集 GitHub Trending"} ↗
                        </a>
                      ) : null}
                    </footer>
                  </>
                )}
              </section>
            )}
            {!agent && !diy && (
              <Sheet open={askOpen} onOpenChange={setAskOpen}>
                <SheetTrigger
                  render={
                    <Button
                      type="button"
                      variant="contrast"
                      size="lg"
                      className="ask-ai"
                      aria-label="Ask AI"
                      title={knowledge ? "向 Trending Agent 提问" : "结合当前页面向 Trending Agent 提问"}
                      disabled={
                        !!hasError ||
                        !profile.ready ||
                        !snap ||
                        ((past || fav) && !history) ||
                        (managing && !tagScope)
                      }
                    />
                  }
                >
                  Ask AI
                </SheetTrigger>
                <SheetContent
                  side="right"
                  className="agent-page ask-panel"
                  initialFocus={false}
                >
                  <SheetHeader className="gap-2 border-b pr-14">
                    <SheetTitle className="flex items-center gap-2">
                      <Icon icon={AiChat02Icon} size={20} />
                      Ask AI
                      <Badge variant="secondary">
                        {knowledge && "全库提问"}
                        {!knowledge && (managing ? (tagScope?.total || 0) > 15 : pages > 1) &&
                          `第 ${pageContext?.pageNumber} 页 · `}
                        {!knowledge && `本页 ${pageContext?.repos.length} 个项目`}
                      </Badge>
                    </SheetTitle>
                    <SheetDescription className="truncate" title={scope}>
                      {scope}
                    </SheetDescription>
                  </SheetHeader>
                  {chatView}
                </SheetContent>
              </Sheet>
            )}
            <QuickDock
              page={page}
              go={go}
              search={() => {
                input.current?.focus({ preventScroll: true })
                input.current?.select()
                input.current?.scrollIntoView({ block: "center" })
              }}
            />
          </SidebarInset>
          {detail && (
            <Details
              item={detail}
              summary={assignments[detail.repo.toLowerCase()]?.brief}
              ask={() => {
                setAgentDraft(
                  `分析 ${detail.repo} 截至 ${day} 近 7 天的${names[p]}排名和新增 Star 变化。`
                )
                go("agent")
              }}
              homepage={sites?.[detail.repo.toLowerCase()]}
              active={active(detail)}
              toggle={toggle}
              close={() => open(null)}
              day={day}
              jump={(d) => {
                const t = keymap.get(detail.repo.toLowerCase()),
                  i = history?.dates.indexOf(d) ?? -1
                jump(d)
                setP(periods.find((k) => t?.[k][i]) || "daily")
              }}
            />
          )}
        </ChatProvider>
      </SidebarProvider>
    </TooltipProvider>
  )
}
