import { lazy, Suspense, useState } from "react"
import { format, parseISO } from "date-fns"
import { zhCN } from "date-fns/locale"
import { HugeiconsIcon as Icon } from "@hugeicons/react"
import { RepoTags } from "./RepoTags"
import {
  ArrowDown01Icon,
  ArrowLeft01Icon,
  ArrowRight01Icon,
  Bookmark02Icon,
  AiChat02Icon,
  Calendar03Icon,
  GitForkIcon,
  SearchRemoveIcon,
  StarIcon,
} from "@hugeicons/core-free-icons"
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { ButtonGroup } from "@/components/ui/button-group"
import { Calendar } from "@/components/ui/calendar"
import {
  Empty,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty"
import { MagicCard } from "@/components/ui/magic-card"
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover"
import { RippleButton } from "@/components/ui/ripple-button"
import { Separator } from "@/components/ui/separator"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import { Skeleton } from "@/components/ui/skeleton"
import {
  avatar,
  brief,
  colors,
  fmt,
  getDate,
  names,
  periods,
  useApi,
  type Point,
  type Repo,
} from "./data"
import "./parts.css"
import { RepoLinks } from "./RepoLinks"

export function DateSelect({
  dates,
  day,
  pick,
}: {
  dates: string[]
  day: string
  pick: (d: string) => void
}) {
  const [open, setOpen] = useState(false)
  const selected = parseISO(day)
  const index = dates.indexOf(day)
  const archived = new Set(dates)
  function choose(d: string) {
    if (archived.has(d)) {
      pick(d)
      setOpen(false)
    }
  }
  return (
    <ButtonGroup aria-label="归档日期" className="date-select">
      <Button
        variant="outline"
        size="icon"
        title="前一天"
        aria-label="前一天"
        disabled={index < 0 || !dates[index + 1]}
        onClick={() => choose(dates[index + 1])}
      >
        <Icon icon={ArrowLeft01Icon} />
      </Button>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger render={<Button variant="outline" />}>
          <Icon icon={Calendar03Icon} data-icon="inline-start" />
          {getDate(day)}
          <Icon icon={ArrowDown01Icon} data-icon="inline-end" />
        </PopoverTrigger>
        <PopoverContent align="end" className="w-auto gap-0 p-0">
          <Calendar
            mode="single"
            selected={selected}
            defaultMonth={selected}
            locale={zhCN}
            weekStartsOn={1}
            showOutsideDays={false}
            startMonth={
              dates.length ? parseISO(dates[dates.length - 1]) : undefined
            }
            endMonth={dates.length ? parseISO(dates[0]) : undefined}
            disabled={(d) => !archived.has(format(d, "yyyy-MM-dd"))}
            onSelect={(d) => d && choose(format(d, "yyyy-MM-dd"))}
            formatters={{ formatCaption: (d) => format(d, "yyyy年M月") }}
            labels={{
              labelNext: () => "下个月",
              labelPrevious: () => "上个月",
            }}
          />
          <Separator />
          <div className="flex justify-center p-2">
            <Button variant="ghost" size="sm" onClick={() => choose(dates[0])}>
              返回最新榜单
            </Button>
          </div>
        </PopoverContent>
      </Popover>
      <Button
        variant="outline"
        size="icon"
        title="后一天"
        aria-label="后一天"
        disabled={index < 1}
        onClick={() => choose(dates[index - 1])}
      >
        <Icon icon={ArrowRight01Icon} />
      </Button>
    </ButtonGroup>
  )
}

function Owner({ owner }: { owner: string }) {
  return (
    <Avatar size="lg" className="owner-image size-10">
      <AvatarImage src={avatar(owner)} alt="" loading="lazy" />
      <AvatarFallback>{owner.slice(0, 2).toUpperCase()}</AvatarFallback>
    </Avatar>
  )
}

export function Project({
  item,
  summary = brief(item),
  open,
  badge,
  hideTags,
  links,
}: {
  item: Repo
  open: (i: Repo) => void
  badge?: React.ReactNode
  hideTags?: boolean
  summary?: string
  links?: React.ReactNode
}) {
  const [owner, name] = item.repo.split("/")
  return (
    <div className="repo">
      <Owner owner={owner} />
      <div className="min-w-0">
        <div className="project-title flex min-w-0 items-center gap-2">
          <button
            type="button"
            className="project-link min-w-0 truncate"
            aria-label={item.repo}
            onClick={(e) => {
              e.stopPropagation()
              open(item)
            }}
            title={item.repo}
          >
            <span>{owner} / </span>
            {name}
          </button>
          {badge}
          {!hideTags && <RepoTags repo={item.repo} />}
        </div>
        <p className="summary truncate" title={summary}>
          {summary}
        </p>
        {links}
      </div>
    </div>
  )
}

export function Language({ item }: { item: Repo }) {
  return (
    <span className="language">
      <i
        style={{
          background: colors[item.language || ""] || "var(--muted-foreground)",
        }}
      />
      {item.language || "未标注"}
    </span>
  )
}

export function Save({
  item,
  active,
  toggle,
  full = false,
}: {
  item: Repo
  active: boolean
  toggle: (i: Repo) => void
  full?: boolean
}) {
  const label = active ? "取消收藏" : "收藏项目"
  return (
    <Button
      render={<RippleButton duration="200ms" rippleColor="var(--chart-1)" />}
      variant={full ? "outline" : "ghost"}
      size={full ? "default" : "icon"}
      title={label}
      aria-label={label + " " + item.repo}
      aria-pressed={active}
      onClick={(e) => {
        e.stopPropagation()
        toggle(item)
      }}
    >
      <Icon
        icon={Bookmark02Icon}
        data-icon={full ? "inline-start" : undefined}
        fill={active ? "currentColor" : "none"}
      />
      {full && label}
    </Button>
  )
}

export function Blank({ saved = false }: { saved?: boolean }) {
  return (
    <Empty>
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <Icon icon={saved ? Bookmark02Icon : SearchRemoveIcon} />
        </EmptyMedia>
        <EmptyTitle>{saved ? "还没有收藏项目" : "没有匹配的项目"}</EmptyTitle>
        <EmptyDescription>
          {saved
            ? "点击榜单右侧的书签，即可在这里查看。"
            : "试试其他关键词、日期或编程语言。"}
        </EmptyDescription>
      </EmptyHeader>
    </Empty>
  )
}

export function Bars({
  dates,
  values,
  label,
  rank = false,
}: {
  dates: string[]
  values: (number | null)[]
  label: string
  rank?: boolean
}) {
  const peak = Math.max(1, ...values.map((n) => n ?? 0))
  return (
    <div
      className="bars"
      data-dense={dates.length > 100}
      role="img"
      aria-label={label}
    >
      {dates.map((d, i) => {
        const n = values[i]
        const caption =
          n == null ? "未上榜" : rank ? "第 " + n + " 名" : fmt(n) + " Stars"
        // A common scale across rows keeps the same rank at the same height.
        const height =
          n == null
            ? 0
            : rank
              ? 100 / Math.sqrt(Math.max(1, n))
              : (100 * n) / peak
        return (
          <span key={d} title={d + " · " + caption}>
            {n != null && <i style={{ height: height + "%" }} />}
          </span>
        )
      })}
    </div>
  )
}

const StarHistory = lazy(() => import("./StarHistory"))

export function Details({
  item,
  summary = brief(item),
  ask,
  homepage,
  close,
  active,
  toggle,
  day,
  jump,
}: {
  item: Repo
  ask: () => void
  summary?: string
  homepage?: string | null
  close: () => void
  active: boolean
  toggle: (r: Repo) => void
  day: string
  jump: (d: string) => void
}) {
  const result = useApi<{ history: Point[] }>(
    "/api/history?repo=" + encodeURIComponent(item.repo)
  )
  const history = result?.data?.history ?? []
  const entries = history
    .filter((h) => periods.some((p) => h[p] != null))
    .reverse()
  const here = history.find((h) => h.date === day)
  const [owner, name] = item.repo.split("/")
  return (
    <Sheet
      open
      onOpenChange={(v) => {
        if (!v) close()
      }}
    >
      <SheetContent className="detail-pane gap-0">
        <div className="min-h-0 overflow-y-auto overscroll-contain">
          <SheetHeader className="gap-4 px-6 pt-7 pb-0">
            <div className="flex items-center gap-3 pr-8">
              <Owner owner={owner} />
              <SheetTitle className="min-w-0">
                <span className="detail-name">
                  <span>{owner} / </span>
                  {name}
                </span>
              </SheetTitle>
            </div>
            <SheetDescription>{summary}</SheetDescription>
            <RepoTags repo={item.repo} editable />
          </SheetHeader>
          <div className="pane-body">
            <MagicCard
              className="repo-stats rounded-2xl"
              gradientSize={180}
              gradientFrom="var(--action)"
              gradientTo="var(--chart-1)"
              gradientColor="var(--chart-2)"
              gradientOpacity={0.15}
            >
              <dl className="meta">
                <div>
                  <dt>主要语言</dt>
                  <dd>
                    <Language item={item} />
                  </dd>
                </div>
                <div>
                  <dt>
                    <Icon icon={StarIcon} size={14} /> 累计 Star
                  </dt>
                  <dd>{fmt(item.stars_total)}</dd>
                </div>
                <div>
                  <dt>
                    <Icon icon={GitForkIcon} size={14} /> Fork
                  </dt>
                  <dd>{fmt(item.forks_total)}</dd>
                </div>
              </dl>
            </MagicCard>
            <div className="flex flex-wrap gap-2">
              <RepoLinks repo={item.repo} homepage={homepage} layout="detail" />
              <Save item={item} active={active} toggle={toggle} full />
              <Button variant="outline" onClick={ask}>
                <Icon icon={AiChat02Icon} data-icon="inline-start" />问 Agent
              </Button>
            </div>
            {item.description && item.description !== summary && (
              <details className="original">
                <summary>项目原文</summary>
                <p>{item.description}</p>
              </details>
            )}
            <Separator />
            {result?.error ? (
              <p role="alert">无法读取历史记录，请重新打开。</p>
            ) : !result?.data ? (
              <Skeleton className="h-40" />
            ) : (
              <>
                <section>
                  <h3>{getDate(day)}上榜情况</h3>
                  <div className="flex flex-wrap gap-2">
                    {periods.map((p) => (
                      <Badge
                        key={p}
                        variant={here?.[p] ? "secondary" : "outline"}
                      >
                        {names[p]} {here?.[p] ? "#" + here[p] : "—"}
                      </Badge>
                    ))}
                  </div>
                </section>
                <section>
                  <h3>累计 Star 变化</h3>
                  <p className="history-note">
                    仅显示上榜时的采集值，缺失日期留空。
                  </p>
                  <Suspense fallback={<Skeleton className="h-40 w-full" />}>
                    <StarHistory points={history} />
                  </Suspense>
                </section>
                <Separator />
                <section>
                  <h3>上榜记录 · {entries.length} 天</h3>
                  <div className="records">
                    <div>
                      <span>归档日期</span>
                      <span>日榜</span>
                      <span>周榜</span>
                      <span>月榜</span>
                    </div>
                    {entries.map((h) => (
                      <Button
                        key={h.date}
                        variant={h.date === day ? "secondary" : "ghost"}
                        aria-current={h.date === day ? "date" : undefined}
                        onClick={() => jump(h.date)}
                      >
                        <span>{h.date}</span>
                        {periods.map((p) => (
                          <span key={p}>{h[p] ? "#" + h[p] : "—"}</span>
                        ))}
                      </Button>
                    ))}
                  </div>
                </section>
              </>
            )}
          </div>
        </div>
      </SheetContent>
    </Sheet>
  )
}
