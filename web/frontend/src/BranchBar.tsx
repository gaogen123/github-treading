import { useState } from "react"
import { HugeiconsIcon as Icon } from "@hugeicons/react"
import {
  GitBranchIcon,
  ArrowDown01Icon,
  Tick02Icon,
  ChatAdd01Icon,
  Edit02Icon,
  Database02Icon,
} from "@hugeicons/core-free-icons"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
  PopoverTitle,
} from "@/components/ui/popover"
import { useChats } from "./chat-session"
import { usePersonal } from "./personal"
import { ProjectHistory } from "./ChatHistory"

function Switcher({ focus }: { focus: () => void }) {
  const { current, branch, busy, switchBranch, renameBranch, split } =
    useChats()
  const [open, setOpen] = useState(false)
  const [name, edit] = useState<string | null>(null)
  if (!current || !branch) return null
  return (
    <Popover
      open={open}
      onOpenChange={(v) => {
        setOpen(v)
        edit(null)
      }}
    >
      <PopoverTrigger
        render={
          <Button
            size="sm"
            variant="outline"
            className="switch-branch"
            disabled={busy}
            aria-label="切换对话分支"
          />
        }
      >
        <Icon icon={GitBranchIcon} />
        <span className="truncate">{branch.title}</span>
        <Icon icon={ArrowDown01Icon} />
      </PopoverTrigger>
      <PopoverContent className="branch-menu" align="end" sideOffset={8}>
        <PopoverTitle className="flex items-center justify-between">
          对话分支
          <span className="text-xs font-normal text-muted-foreground">
            共 {current.branches.length} 个分支
          </span>
        </PopoverTitle>
        <div className="branch-list">
          {current.branches.map((b) => {
            const parent = current.branches.find((p) => p.id === b.from)
            const title =
              b.ids.length > b.at
                ? current.turns[b.ids[b.at]].question
                : "等待追问"
            return (
              <button
                key={b.id}
                type="button"
                data-branch-id={b.id}
                aria-current={b.id === branch.id ? "true" : undefined}
                disabled={busy}
                onClick={() => {
                  setOpen(false)
                  switchBranch(b.id)
                }}
              >
                <span className="flex items-center gap-2">
                  <strong className="truncate">{b.title}</strong>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {b.ids.length} 轮
                  </span>
                  {b.id === branch.id && (
                    <Icon className="ml-auto" icon={Tick02Icon} size={16} />
                  )}
                </span>
                {parent && (
                  <small>
                    从{parent.title} · {b.at ? "第 " + b.at + " 轮后" : "起点"}
                    分出
                  </small>
                )}
                <small title={title}>{title}</small>
              </button>
            )
          })}
        </div>
        {name === null ? (
          <div className="flex flex-wrap justify-between gap-1">
            <Button
              size="sm"
              variant="ghost"
              onClick={() => edit(branch.title)}
            >
              <Icon icon={Edit02Icon} />
              重命名
            </Button>
            <Button
              size="sm"
              variant="secondary"
              onClick={() => {
                setOpen(false)
                split(branch.ids.length)
                focus()
              }}
            >
              <Icon icon={GitBranchIcon} />
              新建分支
            </Button>
          </div>
        ) : (
          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault()
              if (name.trim()) {
                renameBranch(name)
                edit(null)
                setOpen(false)
              }
            }}
          >
            <Input
              aria-label="分支名称"
              value={name}
              maxLength={80}
              onChange={(e) => edit(e.target.value)}
              autoFocus
              onFocus={(e) => e.target.select()}
            />
            <Button size="sm" disabled={!name.trim()} type="submit">
              保存
            </Button>
          </form>
        )}
      </PopoverContent>
    </Popover>
  )
}

export function BranchBar({
  hasDraft,
  focus,
  project,
}: {
  hasDraft: boolean
  focus: () => void
  project?: boolean
}) {
  const {
    current,
    active,
    checking,
    fresh,
    busy,
    ready,
    error,
    refresh,
    notice,
    unsaved,
  } = useChats()
  const profile = usePersonal()
  return (
    <>
      <div className="agent-bar">
        {project && <ProjectHistory />}
        {current && (
          <div className="chat-heading">
            <strong className="truncate" title={current.title}>
              {current.title}
            </strong>
            <span className="agent-save-state">
              <Icon icon={Database02Icon} size={13} />
              {unsaved
                ? "未保存"
                : checking
                  ? "校验中…"
                  : active
                    ? "正在生成"
                    : busy
                      ? "同步中…"
                      : profile.enabled
                        ? "已保存到远程"
                        : "已保存到本机"}
            </span>
          </div>
        )}
        <Switcher focus={focus} />
        {(current || hasDraft) && (
          <Button
            size="sm"
            variant="outline"
            disabled={busy || !ready}
            onClick={() => {
              fresh()
              focus()
            }}
          >
            <Icon icon={ChatAdd01Icon} />
            新对话
          </Button>
        )}
      </div>
      {error ? (
        <div className="chat-warning" role="alert">
          {error}
          <Button size="xs" variant="outline" onClick={refresh}>
            {unsaved ? "重试保存" : "重新加载"}
          </Button>
        </div>
      ) : notice ? (
        <div className="chat-warning" role="status">
          {notice}
        </div>
      ) : null}
    </>
  )
}
