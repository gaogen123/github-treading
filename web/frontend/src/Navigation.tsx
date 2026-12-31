import { HugeiconsIcon as Icon } from "@hugeicons/react"
import { ChatHistory } from "./ChatHistory"
import {
  FireIcon,
  Tag01Icon,
  AiChat02Icon,
  ChartLineData01Icon,
  Layers01Icon,
  Bookmark02Icon,
  Database02Icon,
  BlocksIcon,
  GridViewIcon,
  Calendar03Icon,
  ArrowUp01Icon,
  Search01Icon,
} from "@hugeicons/core-free-icons"
import {
  Sidebar,
  SidebarHeader,
  SidebarFooter,
  SidebarContent,
  SidebarMenu,
  SidebarMenuItem,
  SidebarMenuButton,
  SidebarGroup,
  SidebarGroupLabel,
  SidebarGroupContent,
  useSidebar,
} from "@/components/ui/sidebar"
import { Separator } from "@/components/ui/separator"
import { Dock, DockIcon } from "@/components/ui/dock"
import { Button } from "@/components/ui/button"
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip"
import { NumberTicker } from "@/components/ui/number-ticker"
import { cn } from "@/lib/utils"
import { colors, fmt, periods, type HistoryData, type Page } from "./data"
export const sections = {
  hot: "热门发现",
  history: "历史趋势",
  cross: "跨榜分析",
  saved: "我的收藏",
  tags: "标签管理",
  knowledge: "知识库管理",
  diy: "项目 DIY",
  agent: "Trending Agent",
}
const icons = {
  hot: FireIcon,
  history: ChartLineData01Icon,
  cross: Layers01Icon,
  saved: Bookmark02Icon,
  tags: Tag01Icon,
  knowledge: Database02Icon,
  diy: BlocksIcon,
  agent: AiChat02Icon,
}

export function QuickDock({
  page,
  go,
  search,
}: {
  page: Page
  go: (v: Page) => void
  search: () => void
}) {
  const actions = [
    ...(Object.keys(sections) as Page[]).map((key) => ({
      name: sections[key],
      icon: icons[key],
      active: key === page,
      run: () => go(key),
    })),
    ...(page === "diy"
      ? []
      : [{ name: "搜索项目", icon: Search01Icon, active: false, run: search }]),
    {
      name: "回到顶部",
      icon: ArrowUp01Icon,
      active: false,
      run: () =>
        window.scrollTo({
          top: 0,
          behavior: matchMedia("(prefers-reduced-motion: reduce)").matches
            ? "instant"
            : "smooth",
        }),
    },
  ]
  return (
    <nav className="dock-anchor" aria-label="程序坞">
      <Dock
        iconSize={40}
        iconMagnification={50}
        iconDistance={90}
        direction="bottom"
        className="quick-dock"
      >
        {actions
          .slice(
            0,
            page === "agent" ? Object.keys(sections).length : actions.length
          )
          .map(({ name, icon, active, run }) => (
            <DockIcon
              key={name}
              className={icon === Search01Icon ? "dock-search" : undefined}
            >
              <Tooltip>
                <TooltipTrigger
                  render={
                    <Button
                      className="dock-button size-full"
                      variant={active ? "default" : "ghost"}
                      size="icon"
                      aria-label={name}
                      aria-current={active ? "page" : undefined}
                      onClick={run}
                    />
                  }
                >
                  <Icon icon={icon} strokeWidth={1.8} />
                </TooltipTrigger>
                <TooltipContent sideOffset={12}>{name}</TooltipContent>
              </Tooltip>
            </DockIcon>
          ))}
      </Dock>
    </nav>
  )
}

function SidebarCount({ value }: { value: number }) {
  return (
    <span className="relative inline-block min-w-[3ch] text-right tabular-nums">
      {/* Reserve the final width and expose only the actual count to screen readers. */}
      <span className="motion-safe:opacity-0">{fmt(value)}</span>
      <NumberTicker
        value={value}
        aria-hidden="true"
        className="absolute inset-0 motion-reduce:hidden"
      />
    </span>
  )
}

export function Navigation({
  page,
  go,
  lang,
  choose,
  langs,
  count,
  cross,
  history,
  day,
  select,
}: {
  page: Page
  go: (v: Page) => void
  lang: string
  choose: (v: string) => void
  langs: [string, number][]
  count: number
  cross: number
  history?: HistoryData
  day: string
  select: (s: string) => void
}) {
  const { isMobile, setOpenMobile } = useSidebar()
  const close = () => {
    if (isMobile) setOpenMobile(false)
  }
  const dates = history?.dates || []
  const totals = dates.map(() => 0)
  for (const repo of history?.repos ?? []) {
    for (const period of periods) {
      repo[period].forEach((rank, i) => {
        if (rank != null) totals[i]++
      })
    }
  }
  const min = Math.min(...totals),
    max = Math.max(...totals)
  return (
    <Sidebar className="rail">
      <SidebarHeader>
        <button
          className="brand"
          onClick={() => {
            go("hot")
            close()
          }}
        >
          <i />
          GitHub Trending
        </button>
      </SidebarHeader>
      <SidebarContent>
        <SidebarGroup>
          <SidebarGroupLabel>工作区</SidebarGroupLabel>
          <SidebarGroupContent>
            <SidebarMenu>
              {(Object.keys(sections) as Page[]).map((p) => (
                <SidebarMenuItem key={p}>
                  <SidebarMenuButton
                    isActive={page === p}
                    onClick={() => {
                      go(p)
                      close()
                    }}
                  >
                    <Icon icon={icons[p]} strokeWidth={1.8} />
                    <span>{sections[p]}</span>
                    {p === "saved" && (
                      <small>
                        <SidebarCount value={count} />
                      </small>
                    )}
                    {p === "cross" && <small>{cross}</small>}
                  </SidebarMenuButton>
                </SidebarMenuItem>
              ))}
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
        {page === "agent" ? (
          <ChatHistory />
        ) : page === "tags" || page === "knowledge" || page === "diy" ? null : (
          <>
            <div className="mx-5">
              <Separator />
            </div>
            <SidebarGroup>
              <SidebarGroupLabel>编程语言</SidebarGroupLabel>
              <SidebarGroupContent>
                <SidebarMenu>
                  {langs.map(([l, n]) => (
                    <SidebarMenuItem key={l}>
                      <SidebarMenuButton
                        isActive={lang === l}
                        onClick={() => {
                          choose(l)
                          close()
                        }}
                      >
                        {l === "全部语言" ? (
                          <Icon icon={GridViewIcon} />
                        ) : (
                          <i
                            className="dot"
                            style={{
                              background:
                                colors[l] || "var(--muted-foreground)",
                            }}
                          />
                        )}
                        <span>{l}</span>
                        <small>{n}</small>
                      </SidebarMenuButton>
                    </SidebarMenuItem>
                  ))}
                </SidebarMenu>
              </SidebarGroupContent>
            </SidebarGroup>
          </>
        )}
      </SidebarContent>
      {history && page !== "agent" && (
        <SidebarFooter>
          <div className="archive">
            <div className="between">
              <Icon icon={Database02Icon} /> 榜单归档{" "}
              <span>
                <SidebarCount value={dates.length} /> 天
              </span>
            </div>
            <div
              className="heat"
              aria-label="每日三榜记录数"
              style={
                dates.length > 98
                  ? { gridTemplateRows: "repeat(14, 1fr)" }
                  : undefined
              }
            >
              {dates.map((d, i) => (
                <button
                  key={d}
                  aria-label={"查看 " + d}
                  title={d + " · " + totals[i] + " 条上榜记录"}
                  className={cn(day === d && "current")}
                  style={
                    {
                      "--strength":
                        16 +
                        Math.round(
                          (80 * (totals[i] - min)) / Math.max(1, max - min)
                        ) +
                        "%",
                    } as React.CSSProperties
                  }
                  onClick={() => {
                    select(d)
                    close()
                  }}
                />
              ))}
            </div>
            <div className="between range">
              <Icon icon={Calendar03Icon} />
              {dates[0]?.replaceAll("-", ".")} –{" "}
              {dates.at(-1)?.slice(5).replace("-", ".")}
            </div>
          </div>
        </SidebarFooter>
      )}
    </Sidebar>
  )
}
