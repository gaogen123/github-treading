import { useEffect, useRef, useState, type Ref } from "react"
import { HugeiconsIcon as Icon } from "@hugeicons/react"
import {
  Add01Icon,
  ArrowDown01Icon,
  Delete02Icon,
  Edit02Icon,
  Search01Icon,
  SparklesIcon,
  StopCircleIcon,
  Tag01Icon,
} from "@hugeicons/core-free-icons"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import {
  Empty,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty"
import { Input } from "@/components/ui/input"
import {
  InputGroup,
  InputGroupAddon,
  InputGroupInput,
} from "@/components/ui/input-group"
import {
  Pagination,
  PaginationContent,
  PaginationItem,
  PaginationLink,
} from "@/components/ui/pagination"
import {
  Popover,
  PopoverContent,
  PopoverDescription,
  PopoverTitle,
  PopoverTrigger,
} from "@/components/ui/popover"
import { Progress } from "@/components/ui/progress"
import { Skeleton } from "@/components/ui/skeleton"
import { Spinner } from "@/components/ui/spinner"
import { matches, periods, type HistoryData, type Repo } from "./data"
import { Project } from "./Parts"
import { RepoTags } from "./RepoTags"
import { useTags } from "./tags"
import "./tag-manager.css"

const untagged = "未标注"
const pageSize = 15
const featuredLimit = 8
const minFeaturedCount = 5
const titles = {
  create: "新建标签",
  rename: "重命名标签",
  delete: "删除标签",
  start: "Codex 批量识别",
}

export type TagScope = {
  repos: string[]
  page: number
  tag: string
  search: string
  total: number
}

function TagAction({
  action,
  name = "",
  count = 0,
  pending = 0,
  select,
}: {
  action: keyof typeof titles
  name?: string
  count?: number
  pending?: number
  select?: (tag: string) => void
}) {
  const { job, mutate } = useTags()
  const [show, setShow] = useState(false)
  const [draft, setDraft] = useState("")
  const [refresh, setRefresh] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const batch = action === "start"
  const create = action === "create"
  const deleting = action === "delete"
  const edit = create || action === "rename"
  const value = draft.trim()
  const title = titles[action]
  const disabled = busy || job.running || (batch && !count)

  async function submit() {
    if (disabled || (edit && (!value || value === name))) return
    setBusy(true)
    setError("")
    try {
      if (batch) await mutate({ action: refresh ? "refresh" : "start" })
      else {
        if (deleting) await mutate({ action, name })
        else if (create) await mutate({ action, name: value })
        else await mutate({ action, name, newName: value })
        select?.(deleting ? "" : value)
      }
      setShow(false)
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败，请重试")
    } finally {
      setBusy(false)
    }
  }

  return (
    <Popover
      open={show}
      onOpenChange={(next) => {
        if (busy) return
        setShow(next)
        if (next) {
          setDraft(name)
          setRefresh(!pending)
          setError("")
        }
      }}
    >
      <PopoverTrigger
        render={
          <Button
            variant={batch ? "default" : create ? "outline" : "ghost"}
            size={name ? "icon-sm" : "default"}
            className={deleting ? "hover:text-destructive" : undefined}
          />
        }
        disabled={disabled}
        aria-label={title}
        title={title}
      >
        <Icon
          icon={
            batch
              ? SparklesIcon
              : create
                ? Add01Icon
                : deleting
                  ? Delete02Icon
                  : Edit02Icon
          }
        />
        {!name && title}
      </PopoverTrigger>
      <PopoverContent
        align={name ? "start" : "end"}
        className="max-h-[min(90dvh,var(--available-height,90dvh))] w-80 max-w-[calc(100vw-24px)] gap-3 overflow-y-auto wrap-anywhere"
      >
        <PopoverTitle>{title}</PopoverTitle>
        {batch ? (
          <>
            <PopoverDescription className="text-[13px] leading-5">
              每个项目都会尝试读取仓库名、简介、主要语言、GitHub
              Topics、README、项目官网和联网搜索结果。Codex
              使用高推理强度，汇总取得的资料后一次生成中文简介和标签。没有匹配项时会自动新建标签。手动标注保持不变。
            </PopoverDescription>
            <p className="border-b pb-3 text-xs leading-5 text-muted-foreground">
              将公开仓库信息、标签名和查到的公开资料发送给
              Codex，公开仓库名会发送给搜索服务。
            </p>
          </>
        ) : deleting ? (
          <PopoverDescription>
            将从 {count} 个项目中移除「{name}
            」，项目和其他标签会保留。删除后无法撤销。
          </PopoverDescription>
        ) : (
          !create && (
            <PopoverDescription>
              同步更新 {count} 个项目上的「{name}」。
            </PopoverDescription>
          )
        )}
        <form
          className="flex flex-col gap-3"
          onSubmit={(event) => {
            event.preventDefault()
            void submit()
          }}
        >
          {edit && (
            <Input
              aria-label="标签名称"
              placeholder="输入标签名，如量化交易"
              maxLength={16}
              autoFocus
              value={draft}
              disabled={busy}
              onFocus={(event) => event.target.select()}
              onChange={(event) => {
                setDraft(event.target.value)
                setError("")
              }}
            />
          )}
          {batch && (
            <fieldset className="flex flex-col gap-2 text-sm" disabled={busy}>
              <legend className="sr-only">识别范围</legend>
              <label className="flex items-center gap-2 has-disabled:text-muted-foreground">
                <input
                  type="radio"
                  name="scope"
                  className="accent-primary"
                  checked={!refresh}
                  disabled={!pending}
                  onChange={() => setRefresh(false)}
                />
                仅识别未处理项目（{pending}）
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="radio"
                  name="scope"
                  className="accent-primary"
                  checked={refresh}
                  onChange={() => setRefresh(true)}
                />
                重新识别所有非手动项目（{count}）
              </label>
              {refresh && (
                <p className="text-xs text-muted-foreground">
                  将替换这些项目原有的 Codex 标签。
                </p>
              )}
            </fieldset>
          )}
          {error && (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              size="sm"
              variant="ghost"
              disabled={busy}
              onClick={() => setShow(false)}
            >
              取消
            </Button>
            <Button
              type="submit"
              size="sm"
              variant={deleting ? "destructive" : "default"}
              disabled={disabled || (edit && (!value || value === name))}
            >
              {busy && <Spinner />}
              {batch
                ? refresh
                  ? "确认重新识别"
                  : "开始识别"
                : deleting
                  ? "确认删除"
                  : create
                    ? "创建"
                    : "保存"}
            </Button>
          </div>
        </form>
      </PopoverContent>
    </Popover>
  )
}

export function TagManager({
  history,
  open,
  inputRef,
  onScope,
}: {
  history: HistoryData
  open: (repo: Repo) => void
  inputRef?: Ref<HTMLInputElement>
  onScope?: (scope: TagScope) => void
}) {
  const {
    tags,
    generated = [],
    assignments,
    loading,
    job,
    mutate,
    error,
  } = useTags()
  const [selected, setSelected] = useState("")
  const [expanded, setExpanded] = useState(false)
  const [tagSearch, setTagSearch] = useState("")
  const [generatedOnly, setGeneratedOnly] = useState(false)
  const [search, setSearch] = useState("")
  const [current, setCurrent] = useState(1)
  const [stopping, setStopping] = useState(false)
  const [stopError, setStopError] = useState("")
  const results = useRef<HTMLDivElement>(null)
  const tag = selected === untagged || tags.includes(selected) ? selected : ""
  const counts = new Map<string, number>([["", history.repos.length]])
  let pending = 0,
    automatic = 0
  const rows = history.repos
    .filter(({ item }) => {
      const assignment = assignments[item.repo.toLowerCase()]
      if (!assignment) pending++
      if (!assignment?.manual) automatic++
      const labels = assignment?.tags.length ? assignment.tags : [untagged]
      for (const name of labels) counts.set(name, (counts.get(name) || 0) + 1)
      return (
        (!tag || labels.includes(tag)) &&
        matches(item, search, "全部语言", assignment?.brief)
      )
    })
    .sort(
      (a, b) =>
        b.last.localeCompare(a.last) ||
        Number(b.item.stars_total) - Number(a.item.stars_total)
    )
  const pages = Math.ceil(rows.length / pageSize)
  const page = Math.min(current, pages || 1)
  const visible = rows.slice((page - 1) * pageSize, page * pageSize)
  // Publish only changes to the visible projects, not every job progress tick.
  const repoNames = visible.map(({ item }) => item.repo).join("\n")
  useEffect(() => {
    if (!loading)
      onScope?.({
        repos: repoNames ? repoNames.split("\n") : [],
        tag,
        search: search.trim(),
        page,
        total: rows.length,
      })
  }, [onScope, repoNames, tag, search, page, rows.length, loading])

  function filter(name: string) {
    setSelected(name)
    setCurrent(1)
  }
  async function stop() {
    setStopping(true)
    setStopError("")
    try {
      await mutate({ action: "stop" })
    } catch (err) {
      setStopError(err instanceof Error ? err.message : "停止失败，请重试")
    } finally {
      setStopping(false)
    }
  }
  if (loading) return <Skeleton aria-label="正在读取标签" className="h-96" />
  const rankedTags = [...tags].sort(
    (a, b) => (counts.get(b) ?? 0) - (counts.get(a) ?? 0)
  )
  const filters = expanded
    ? rankedTags.filter(
        (name) =>
          (!generatedOnly || generated.includes(name)) &&
          name.toLowerCase().includes(tagSearch.trim().toLowerCase())
      )
    : rankedTags.filter(
        (name, index) =>
          name === tag ||
          (index < featuredLimit && (counts.get(name) ?? 0) >= minFeaturedCount)
      )
  const problem = error || (job.running && stopError) || job.error

  return (
    <div className="tag-manager">
      <div className="heading flex-wrap">
        <div>
          <h1>标签管理</h1>
          <p>
            {history.repos.length} 个项目 · {tags.length} 个标签 · {pending}{" "}
            个待识别
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <TagAction
            action="create"
            select={(name) => {
              filter(name)
              setSearch("")
            }}
          />
          {job.running ? (
            <Button variant="outline" disabled={stopping} onClick={stop}>
              <Icon icon={StopCircleIcon} />
              {stopping ? "正在停止" : "停止识别"}
            </Button>
          ) : (
            <TagAction action="start" count={automatic} pending={pending} />
          )}
        </div>
      </div>
      {job.running && (
        <div className="tag-progress" role="status">
          <Spinner />
          <span>{job.stage || "Codex 正在识别"}</span>
          <Progress
            aria-label="识别进度"
            value={job.done}
            max={job.total || 1}
            className="min-w-12 flex-1"
          />
          <span>
            {job.done} / {job.total}
          </span>
        </div>
      )}
      {(problem || job.failed > 0) && (
        <Alert className="mb-4" variant="destructive">
          <AlertDescription>
            {job.failed > 0 && `${job.failed} 个项目识别失败。`}
            {problem}
          </AlertDescription>
        </Alert>
      )}
      {expanded && (
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <Input
            type="search"
            className="h-8 w-48 max-w-full"
            aria-label="查找标签"
            placeholder="查找标签"
            value={tagSearch}
            onChange={(e) => setTagSearch(e.target.value)}
          />
          <Button
            variant={generatedOnly ? "secondary" : "ghost"}
            size="sm"
            aria-pressed={generatedOnly}
            onClick={() => setGeneratedOnly(!generatedOnly)}
          >
            <Icon icon={SparklesIcon} />
            Codex 新建 ({generated.length})
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className="ml-auto"
            onClick={() => setExpanded(false)}
          >
            收起标签
          </Button>
        </div>
      )}
      <div className="tag-filters" role="group" aria-label="按标签筛选">
        {["", ...filters, untagged].map((name) => (
          <Button
            key={name}
            variant="ghost"
            size="sm"
            aria-pressed={name === tag}
            onClick={() => {
              filter(name)
              setExpanded(false)
            }}
            title={
              generated.includes(name)
                ? name + " · Codex 自动创建"
                : name || "全部项目"
            }
          >
            {generated.includes(name) && (
              <Icon
                icon={SparklesIcon}
                className="size-3 text-[var(--action)]"
                aria-hidden
              />
            )}
            <span className="truncate">{name || "全部"}</span>
            <span className="tag-count">{counts.get(name) || 0}</span>
          </Button>
        ))}
        {expanded && !filters.length && (
          <span className="text-xs text-muted-foreground">没有匹配的标签</span>
        )}
        {!expanded && filters.length < tags.length && (
          <Button
            variant="ghost"
            size="sm"
            aria-expanded={expanded}
            title={`默认展示项目数不少于 ${minFeaturedCount} 的前 ${featuredLimit} 个标签，当前选中的标签会保留`}
            onClick={() => {
              setTagSearch("")
              setGeneratedOnly(false)
              setExpanded(true)
            }}
          >
            更多标签 ({tags.length - filters.length})
            <Icon icon={ArrowDown01Icon} />
          </Button>
        )}
      </div>
      <div ref={results} className="toolbar scroll-mt-5">
        <div className="flex min-w-0 items-center gap-1" key={tag}>
          <h2 className="truncate text-base font-semibold" title={tag}>
            {tag || "全部项目"}
          </h2>
          {tag && tag !== untagged && (
            <>
              <TagAction
                action="rename"
                name={tag}
                count={counts.get(tag)}
                select={filter}
              />
              <TagAction
                action="delete"
                name={tag}
                count={counts.get(tag)}
                select={filter}
              />
            </>
          )}
        </div>
        <InputGroup className="search">
          <InputGroupInput
            type="search"
            ref={inputRef}
            aria-label="搜索项目"
            placeholder="搜索项目或简介"
            value={search}
            onChange={(event) => {
              setSearch(event.target.value)
              setCurrent(1)
            }}
          />
          <InputGroupAddon>
            <Icon icon={Search01Icon} />
          </InputGroupAddon>
        </InputGroup>
      </div>
      <Card className="board">
        <CardContent>
          {!visible.length ? (
            <Empty>
              <EmptyHeader>
                <EmptyMedia variant="icon">
                  <Icon icon={Tag01Icon} />
                </EmptyMedia>
                <EmptyTitle>
                  {search.trim()
                    ? "没有匹配的项目"
                    : tag === untagged
                      ? "所有项目均已标注"
                      : "还没有项目"}
                </EmptyTitle>
                {tag && tag !== untagged && !search.trim() && (
                  <EmptyDescription>
                    从全部项目中选择项目，编辑标签即可添加「{tag}」。
                  </EmptyDescription>
                )}
              </EmptyHeader>
              {(tag || search) && (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    filter("")
                    setSearch("")
                  }}
                >
                  查看全部项目
                </Button>
              )}
            </Empty>
          ) : (
            <ul className="divide-y divide-[var(--outline)]">
              {visible.map((entry) => {
                const { item, last } = entry
                const days = history.dates.filter((_, i) =>
                  periods.some((period) => entry[period][i] != null)
                ).length
                return (
                  <li key={item.repo} className="tag-project">
                    <Project
                      hideTags
                      item={item}
                      open={open}
                      summary={assignments[item.repo.toLowerCase()]?.brief}
                    />
                    <dl className="tag-history">
                      <div
                        title={`${history.dates[0]} 至 ${history.dates.at(-1)}，同一天上多个榜只计 1 天`}
                      >
                        <dt>上榜天数</dt>
                        <dd>{days} 天</dd>
                      </div>
                      <div>
                        <dt>最后上榜</dt>
                        <dd>
                          <time dateTime={last}>{last}</time>
                        </dd>
                      </div>
                    </dl>
                    <div className="min-w-0">
                      <RepoTags repo={item.repo} editable inList />
                    </div>
                  </li>
                )
              })}
            </ul>
          )}
        </CardContent>
      </Card>
      <footer>
        <span>共 {rows.length} 个项目</span>
        {pages > 1 && (
          <Pagination aria-label="标签项目分页">
            <PaginationContent>
              {[
                1,
                ...[page - 1, page, page + 1].filter((n) => n > 1 && n < pages),
                pages,
              ].map((n) => (
                <PaginationItem key={n}>
                  <PaginationLink
                    href="#tags"
                    isActive={n === page}
                    onClick={(event) => {
                      event.preventDefault()
                      setCurrent(n)
                      results.current?.scrollIntoView({ block: "start" })
                    }}
                  >
                    {n}
                  </PaginationLink>
                </PaginationItem>
              ))}
            </PaginationContent>
          </Pagination>
        )}
      </footer>
    </div>
  )
}
