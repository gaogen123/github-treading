import { useState } from "react"
import { HugeiconsIcon as Icon } from "@hugeicons/react"
import {
  Add01Icon,
  Archive02Icon,
  ArchiveRestoreIcon,
  ArrowDown01Icon,
  Edit02Icon,
  GitBranchIcon,
  MoreHorizontalIcon,
  Refresh01Icon,
  Search01Icon,
} from "@hugeicons/core-free-icons"
import { Button } from "@/components/ui/button"
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible"
import { Input } from "@/components/ui/input"
import {
  InputGroup,
  InputGroupAddon,
  InputGroupInput,
} from "@/components/ui/input-group"
import {
  Popover,
  PopoverContent,
  PopoverTitle,
  PopoverTrigger,
} from "@/components/ui/popover"
import { Separator } from "@/components/ui/separator"
import {
  SidebarGroup,
  SidebarMenu,
  SidebarMenuAction,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
} from "@/components/ui/sidebar"
import { useChats, type ChatSummary } from "./chat-session"
import "./chat-history.css"

function ChatActions({ chat }: { chat: ChatSummary }) {
  const { archive, rename, busy } = useChats()
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState<string | null>(null)
  const title = draft?.trim()
  const label = `管理对话「${chat.title}」`

  return (
    <Popover
      open={open}
      onOpenChange={(value) => {
        setOpen(value)
        if (value) setDraft(null)
      }}
    >
      <PopoverTrigger
        render={<SidebarMenuAction className="chat-history-action" />}
        aria-label={label}
        disabled={busy}
      >
        <Icon icon={MoreHorizontalIcon} />
      </PopoverTrigger>
      {draft === null ? (
        <PopoverContent
          align="end"
          className="w-36 gap-1 p-1.5"
          aria-label={label}
        >
          <Button
            variant="ghost"
            size="sm"
            className="justify-start gap-2 rounded-lg"
            onClick={() => setDraft(chat.title)}
          >
            <Icon icon={Edit02Icon} /> 重命名
          </Button>
          <Button
            variant="ghost"
            size="sm"
            className="justify-start gap-2 rounded-lg"
            disabled={busy}
            onClick={() => {
              setOpen(false)
              archive(chat.id, !chat.archived)
            }}
          >
            <Icon icon={chat.archived ? ArchiveRestoreIcon : Archive02Icon} />
            {chat.archived ? "移回对话" : "归档"}
          </Button>
        </PopoverContent>
      ) : (
        <PopoverContent align="start" className="w-64 gap-2.5">
          <PopoverTitle className="text-sm">重命名对话</PopoverTitle>
          <form
            className="flex flex-col gap-3"
            onSubmit={(event) => {
              event.preventDefault()
              if (busy || !title) return
              if (title !== chat.title) rename(chat.id, title)
              setOpen(false)
            }}
          >
            <Input
              aria-label="对话标题"
              maxLength={80}
              value={draft}
              autoFocus
              onFocus={(event) => event.target.select()}
              onChange={(event) => setDraft(event.target.value)}
            />
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => setOpen(false)}
              >
                取消
              </Button>
              <Button type="submit" size="sm" disabled={busy || !title}>
                保存
              </Button>
            </div>
          </form>
        </PopoverContent>
      )}
    </Popover>
  )
}

export function ProjectHistory() {
  const [open, setOpen] = useState(false)
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        aria-label="本项目的历史对话"
        title="本项目的历史对话"
        render={<Button size="sm" variant="outline" />}
      >
        <Icon icon={Archive02Icon} /> 历史
      </PopoverTrigger>
      <PopoverContent align="start" className="project-chat-history">
        <PopoverTitle className="sr-only">本项目的历史对话</PopoverTitle>
        <ChatHistory onNavigate={() => setOpen(false)} />
      </PopoverContent>
    </Popover>
  )
}

export function ChatHistory({ onNavigate }: { onNavigate?: () => void }) {
  const { chats, current, busy, ready, select, fresh, refresh } = useChats()
  const { isMobile, setOpenMobile } = useSidebar()
  const [archiveView, setArchived] = useState<boolean>()
  const archived = archiveView ?? current?.archived ?? false
  const [query, setQuery] = useState("")
  const [expanded, setExpanded] = useState(true)
  const search = query.trim().toLowerCase()
  const visible = chats
    .filter(
      (chat) =>
        chat.archived === archived && chat.title.toLowerCase().includes(search)
    )
    .sort((a, b) => b.updatedAt - a.updatedAt)

  function navigate(id?: string) {
    if (id) select(id)
    else {
      setQuery("")
      setExpanded(true)
      setArchived(false)
      fresh()
    }
    if (onNavigate) onNavigate()
    else if (isMobile) setOpenMobile(false)
  }

  return (
    <SidebarGroup className="chat-history" aria-label="历史对话">
      <Collapsible open={expanded} onOpenChange={setExpanded}>
        <div className="chat-history-tools">
          <Separator />
          <div className="mt-4 flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              className="flex-1 rounded-xl bg-background text-[13px]"
              disabled={!ready || busy}
              onClick={() => navigate()}
            >
              <Icon icon={Add01Icon} /> 新对话
            </Button>
            <Button
              variant="ghost"
              size="sm"
              className="rounded-xl px-2 text-xs text-muted-foreground aria-pressed:bg-sidebar-accent aria-pressed:text-sidebar-accent-foreground"
              aria-pressed={archived}
              title={archived ? "返回最近对话" : "查看已归档对话"}
              onClick={() => {
                setArchived(!archived)
                setExpanded(true)
              }}
            >
              <Icon icon={Archive02Icon} /> 已归档
            </Button>
          </div>
          <InputGroup className="mt-2.5 h-8 rounded-xl shadow-none">
            <InputGroupInput
              type="search"
              aria-label="搜索对话"
              placeholder={archived ? "搜索已归档对话" : "搜索对话"}
              className="h-8 md:text-[13px]"
              value={query}
              onChange={(event) => {
                setQuery(event.target.value)
                setExpanded(true)
              }}
            />
            <InputGroupAddon>
              <Icon icon={Search01Icon} />
            </InputGroupAddon>
          </InputGroup>
          <div className="mt-2 flex items-center justify-between text-muted-foreground">
            <CollapsibleTrigger
              render={
                <Button
                  variant="ghost"
                  size="sm"
                  className="group px-2 text-xs"
                />
              }
            >
              <Icon
                icon={ArrowDown01Icon}
                className="size-3.5 group-aria-[expanded=false]:-rotate-90"
              />
              {archived ? "已归档对话" : "最近对话"}
              {ready && (
                <span className="ml-1 tabular-nums">{visible.length}</span>
              )}
            </CollapsibleTrigger>
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="刷新对话列表"
              title="刷新对话列表"
              disabled={busy}
              onClick={() => refresh()}
            >
              <Icon icon={Refresh01Icon} className="size-3.5" />
            </Button>
          </div>
        </div>
        <CollapsibleContent>
          {!ready || !visible.length ? (
            <p
              role="status"
              className="px-2 py-5 text-center text-xs text-muted-foreground"
            >
              {!ready
                ? "正在读取对话…"
                : search
                  ? "没有匹配的对话"
                  : archived
                    ? "暂无已归档对话"
                    : "暂无历史对话"}
            </p>
          ) : (
            <SidebarMenu>
              {visible.map((chat) => (
                <SidebarMenuItem key={chat.id}>
                  <SidebarMenuButton
                    data-chat-id={chat.id}
                    title={chat.title}
                    isActive={current?.id === chat.id}
                    aria-current={current?.id === chat.id || undefined}
                    disabled={busy}
                    onClick={() => navigate(chat.id)}
                  >
                    <span className="min-w-0 flex-1 truncate">
                      {chat.title}
                    </span>
                    <span
                      className="chat-branches"
                      title={`${chat.branchCount} 个分支`}
                    >
                      <Icon icon={GitBranchIcon} aria-hidden="true" />
                      {chat.branchCount}
                      <span className="sr-only"> 个分支</span>
                    </span>
                  </SidebarMenuButton>
                  <ChatActions chat={chat} />
                </SidebarMenuItem>
              ))}
            </SidebarMenu>
          )}
        </CollapsibleContent>
      </Collapsible>
    </SidebarGroup>
  )
}
