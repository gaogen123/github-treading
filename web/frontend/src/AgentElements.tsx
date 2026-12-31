import { useState } from "react"
import { HugeiconsIcon as Icon } from "@hugeicons/react"
import { ArrowLeft01Icon } from "@hugeicons/core-free-icons"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import { Marker, MarkerContent } from "@/components/ui/marker"
import { Progress } from "@/components/ui/progress"
import {
  Popover,
  PopoverTrigger,
  PopoverContent,
  PopoverTitle,
} from "@/components/ui/popover"
import {
  HoverCard,
  HoverCardTrigger,
  HoverCardContent,
} from "@/components/ui/hover-card"
import {
  Sheet,
  SheetContent,
  SheetTitle,
  SheetHeader,
  SheetDescription,
} from "@/components/ui/sheet"
import {
  CodeBlock,
  CodeBlockHeader,
  CodeBlockTitle,
  CodeBlockContent,
  CodeBlockActions,
  CodeBlockCopyButton,
} from "@/components/ui/code-block"

import type { Source, Turn, Usage } from "./agent-client"
import { names, fmt, useApi, type Snap } from "./data"

export function UsageMeter({ usage, native }: { usage: Usage; native?: Turn["native"] }) {
  const percent = usage.limit ? (100 * usage.used) / usage.limit : null
  return (
    <Popover>
      <PopoverTrigger render={<Button variant="ghost" size="xs" />}>
        上下文{" "}
        {percent == null
          ? fmt(usage.used) + " tokens"
          : percent.toFixed(1) + "%"}
      </PopoverTrigger>
      <PopoverContent side="top" align="center">
        <PopoverTitle>本轮上下文</PopoverTitle>
        {native && (
          <p className="text-xs text-muted-foreground">
            Codex · {native.mode === "continue" ? "原生续聊" : native.mode === "restore" ? "已从分支历史恢复" : "新建线程"}
            {native.compacted && " · 已压缩上下文"}
          </p>
        )}
        <div>
          {fmt(usage.used)}
          {usage.limit ? " / " + fmt(usage.limit) : ""} tokens
        </div>
        {percent != null && (
          <Progress value={Math.min(percent, 100)} aria-label="上下文用量" />
        )}
        <dl className="grid grid-cols-[1fr_auto] gap-1 tabular-nums">
          <dt>输入</dt>
          <dd>{fmt(usage.input)}</dd>
          <dt>其中缓存</dt>
          <dd>{fmt(usage.cached)}</dd>
          <dt>输出</dt>
          <dd>{fmt(usage.output)}</dd>
          <dt>其中推理</dt>
          <dd>{fmt(usage.reasoning)}</dd>
        </dl>
        <p className="text-xs text-muted-foreground">
          来自 Codex 本轮最后一次模型请求，包含本轮使用的对话上下文和资料。
        </p>
      </PopoverContent>
    </Popover>
  )
}

export function Snippet({ text, title }: { text: string; title: string }) {
  return (
    <CodeBlock>
      <CodeBlockHeader>
        <CodeBlockTitle>{title}</CodeBlockTitle>
        <CodeBlockActions>
          <CodeBlockCopyButton
            aria-label="复制代码"
            title="复制代码"
            value={text}
          />
        </CodeBlockActions>
      </CodeBlockHeader>
      <CodeBlockContent wrap>{text}</CodeBlockContent>
    </CodeBlock>
  )
}

export function Installation({
  install,
}: {
  install: NonNullable<Turn["install"]>
}) {
  if (!install.repo)
    return <p>请用完整的 owner/repo 指定一个归档项目，以便核对安装命令。</p>
  return (
    <div className="grid min-w-0 gap-2">
      {install.command ? (
        <Snippet text={install.command} title="安装命令" />
      ) : (
        <p>未能从项目 README 提取可核对的安装命令。</p>
      )}
      <p className="text-xs text-muted-foreground">
        来源为{" "}
        <a
          className="underline"
          href={"https://github.com/" + install.repo + "#readme"}
          target="_blank"
          rel="noopener noreferrer"
        >
          {install.repo} README
        </a>
        。请先核对环境要求和包来源。
      </p>
    </div>
  )
}

export function caption(source: Source) {
  return (
    (source.start ? source.start + " 至 " : "") +
    source.day +
    " · " +
    names[source.period]
  )
}
export function Citation({
  source,
  view,
}: {
  source: Source
  view: (source: Source) => void
}) {
  return (
    <HoverCard>
      <HoverCardTrigger
        delay={180}
        render={
          <Button
            variant="secondary"
            size="xs"
            className="inline-source"
            aria-label={"查看来源 " + source.id + " " + caption(source)}
            onClick={() => view(source)}
          />
        }
      >
        {source.id}
      </HoverCardTrigger>
      <HoverCardContent className="grid gap-1">
        <strong>{caption(source)}</strong>
        <span className="text-muted-foreground">
          查看归档中的原始排名、新增和累计 Star
        </span>
      </HoverCardContent>
    </HoverCard>
  )
}

export function SourceSheet({
  source,
  close,
  dates,
}: {
  source: Source
  close: () => void
  dates: string[]
}) {
  const options = dates.filter(
    (d) => d >= (source.start || source.day) && d <= source.day
  )
  const [day, setDay] = useState(source.day)
  const request = useApi<Snap>("/api/snapshot?date=" + encodeURIComponent(day))
  const snap = request?.data
  const captured =
    snap?.captured_by_period?.[source.period] || snap?.captured_at
  return (
    <Sheet
      open
      onOpenChange={(open) => {
        if (!open) close()
      }}
    >
      <SheetContent className="agent-source-panel">
        <SheetHeader>
          <SheetTitle>来源 {source.id} · 原始榜单</SheetTitle>
          <SheetDescription>{caption(source)}</SheetDescription>
          {source.start && (
            <select
              className="archive-picker"
              aria-label="查看区间内的原始快照"
              value={day}
              onChange={(e) => setDay(e.target.value)}
            >
              {options.map((d) => (
                <option key={d}>{d}</option>
              ))}
            </select>
          )}
          {captured && (
            <p className="text-xs text-muted-foreground">
              采集于{" "}
              {new Date(captured).toLocaleString("zh-CN", {
                timeZone: "Asia/Shanghai",
              })}
              （北京时间）
            </p>
          )}
          {snap && source.capturedAt && captured !== source.capturedAt && (
            <p role="status">回答后归档已更新，以下为当前记录。</p>
          )}
        </SheetHeader>
        <div className="min-h-0 overflow-auto px-5 pb-6">
          {request?.error ? (
            <p role="alert">无法加载这份归档。</p>
          ) : !snap ? (
            <Spinner />
          ) : (
            <table>
              <thead>
                <tr>
                  <th>排名</th>
                  <th>项目</th>
                  <th>新增 Star</th>
                  <th>累计 Star</th>
                </tr>
              </thead>
              <tbody>
                {snap.lists[source.period].map((repo, i) => (
                  <tr key={repo.repo}>
                    <td>{i + 1}</td>
                    <td>
                      <a
                        href={"https://github.com/" + repo.repo}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        {repo.repo}
                      </a>
                    </td>
                    <td>
                      {repo.stars_period != null ? "+" : ""}
                      {fmt(repo.stars_period)}
                    </td>
                    <td>{fmt(repo.stars_total)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}

export function Checkpoint({
  restore,
  index,
}: {
  restore: () => void
  index: number
}) {
  return (
    <Marker variant="separator">
      <MarkerContent>
        <Button
          variant="ghost"
          size="xs"
          onClick={restore}
          aria-label={"从第 " + (index + 1) + " 轮继续提问"}
        >
          <Icon icon={ArrowLeft01Icon} data-icon="inline-start" />
          从这里新建分支
        </Button>
      </MarkerContent>
    </Marker>
  )
}
