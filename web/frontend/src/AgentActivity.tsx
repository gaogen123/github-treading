import { useState, type ReactNode } from "react"
import { HugeiconsIcon as Icon } from "@hugeicons/react"
import {
  Tick02Icon,
  Layers01Icon,
  Database02Icon,
  Cancel01Icon,
  ArrowUpRight01Icon,
  SparklesIcon,
  LinkSquare02Icon,
  CodeIcon,
  StopIcon,
} from "@hugeicons/core-free-icons"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import {
  Trace,
  TraceCollapsible,
  TraceCollapsibleTrigger,
  TraceCollapsibleContent,
  TraceLine,
  TraceIcon,
  TraceTitle,
  TraceDescription,
} from "@/components/ui/trace"
import { webSources, type Turn, type Source } from "./agent-client"
import { caption } from "./AgentElements"
import { names, fmt } from "./data"

type State = "running" | "error" | "done" | "stopped"
type Step = { title: string; detail?: string; state: State }
const status = (s: State) => (s === "running" || s === "error" ? s : undefined)
const labels = {
  running: "进行中",
  error: "失败",
  stopped: "已停止",
  done: "完成",
}

function StateIcon({ state }: { state: State }) {
  return (
    <TraceIcon>
      {state === "running" ? (
        <Spinner />
      ) : (
        <Icon
          icon={
            state === "done"
              ? Tick02Icon
              : state === "stopped"
                ? StopIcon
                : Cancel01Icon
          }
        />
      )}
    </TraceIcon>
  )
}

// A task only contains work that has actually started.
function Task({ title, steps }: { title: string; steps: Step[] }) {
  const last = steps.at(-1)
  if (!last) return null
  const state = last.state
  return (
    <TraceCollapsible data-element="task" defaultOpen>
      <TraceCollapsibleTrigger>
        <TraceLine status={status(state)}>
          <StateIcon state={state} />
          <TraceTitle>{title}</TraceTitle>
          <TraceDescription>
            {state === "done" && last.detail ? last.detail : labels[state]}
          </TraceDescription>
        </TraceLine>
      </TraceCollapsibleTrigger>
      <TraceCollapsibleContent keepMounted>
        <Trace>
          {steps.map(({ title, detail, state }) => (
            <TraceLine key={title} status={status(state)}>
              <StateIcon state={state} />
              <TraceTitle>{title}</TraceTitle>
              <TraceDescription>{detail || labels[state]}</TraceDescription>
            </TraceLine>
          ))}
        </Trace>
      </TraceCollapsibleContent>
    </TraceCollapsible>
  )
}

function ChainOfThought({ turn, active }: { turn: Turn; active: boolean }) {
  const steps = turn.steps
  if (!steps?.length) return null
  const last = steps.length - 1
  const index = turn.step ?? 0
  const stopped = turn.error === "已停止生成"
  const state: State = stopped
    ? "stopped"
    : turn.error
      ? "error"
      : active
        ? "running"
        : index === steps.length
          ? "done"
          : "stopped"
  const archive: Step[] = []
  const lookup: Step[] = []
  const reply: Step[] = []
  if (index >= 0)
    archive.push({
      title: steps[0],
      state: index > 0 ? "done" : state,
      detail: index > 0 ? turn.day + " · " + names[turn.period] : undefined,
    })
  if (index >= 1 && last > 1)
    archive.push({
      title: steps[1],
      state: index > 1 ? "done" : state,
      detail:
        index > 1
          ? turn.sources?.length
            ? turn.sources.length + " 份归档"
            : "无匹配记录"
          : undefined,
    })
  if (last > 2 && index >= 2) {
    const result = turn.install
    const visits = turn.visits ?? []
    const succeeded = visits.filter(
      (v) => v.status === "success" && v.detail !== "已重定向"
    ).length
    const failed = visits.filter((v) => v.status === "error").length
    const fetching = active && index === 2
    const complete = index > 2 && (succeeded > 0 || !!result?.command)
    lookup.push({
      title: steps[2],
      state: complete
        ? "done"
        : fetching
          ? "running"
          : stopped
            ? "stopped"
            : "error",
      detail: result
        ? result.command
          ? "已提取命令"
          : result.repo
            ? "未取得命令"
            : "未指定项目"
        : visits.length
          ? [
              succeeded + " 项成功",
              failed && failed + " 项失败",
              fetching && "访问中",
            ]
              .filter(Boolean)
              .join(" · ")
          : fetching
            ? "准备查询"
            : stopped
              ? "已停止"
              : "未获取网页资料",
    })
  }
  if (index >= last) {
    reply.push({ title: "等待首段回复", state: turn.answer ? "done" : state })
    if (turn.answer)
      reply.push({
        title: "接收回答",
        state,
        detail:
          state === "done" || state === "running"
            ? fmt(Array.from(turn.answer).length) + " 字符"
            : undefined,
      })
  }
  const running = state === "running"
  const elapsed =
    turn.elapsedMs == null
      ? ""
      : " · " +
        (turn.elapsedMs < 1000
          ? turn.elapsedMs + " 毫秒"
          : (turn.elapsedMs / 1000).toFixed(1) + " 秒")
  return (
    <TraceCollapsible data-element="chain-of-thought" defaultOpen={false}>
      <TraceCollapsibleTrigger>
        <TraceLine status={status(state)}>
          {state === "done" ? (
            <TraceIcon>
              <Icon icon={Layers01Icon} />
            </TraceIcon>
          ) : (
            <StateIcon state={state} />
          )}
          <TraceTitle>分析过程</TraceTitle>
          <TraceDescription aria-live="polite">
            {running
              ? turn.answer
                ? "接收回答"
                : steps[index]
              : state === "done"
                ? "已完成"
                : labels[state]}{" "}
            · {index}/{steps.length} 步{elapsed}
          </TraceDescription>
        </TraceLine>
      </TraceCollapsibleTrigger>
      <TraceCollapsibleContent keepMounted>
        <Trace>
          <Task title="归档查询" steps={archive} />
          <Task
            title={steps[2] === "查询项目 README" ? "核对安装方式" : "联网查询"}
            steps={lookup}
          />
          <Task title="生成回答" steps={reply} />
          {active && index + 1 < steps.length && (
            <TraceLine status="pending">
              <TraceTitle>
                接下来 · {steps.slice(index + 1).join("、")}
              </TraceTitle>
            </TraceLine>
          )}
        </Trace>
      </TraceCollapsibleContent>
    </TraceCollapsible>
  )
}

// The local query engine describes the scope and method in the sources event.
function Reasoning({
  summary,
  running,
}: {
  summary: string
  running: boolean
}) {
  return (
    <TraceCollapsible data-element="reasoning" defaultOpen={false}>
      <TraceCollapsibleTrigger>
        <TraceLine status={running ? "running" : undefined}>
          <TraceIcon>
            <Icon icon={SparklesIcon} />
          </TraceIcon>
          <TraceTitle>分析摘要</TraceTitle>
          <TraceDescription>数据范围与统计口径</TraceDescription>
        </TraceLine>
      </TraceCollapsibleTrigger>
      <TraceCollapsibleContent className="whitespace-pre-wrap">
        {summary}
      </TraceCollapsibleContent>
    </TraceCollapsible>
  )
}

export function AgentTrace({ turn, active }: { turn: Turn; active: boolean }) {
  if (!turn.steps?.length && !turn.summary) return null
  return (
    <Trace className="agent-trace">
      <ChainOfThought turn={turn} active={active} />
      {turn.summary && (
        <Reasoning summary={turn.summary} running={active && !turn.answer} />
      )}
    </Trace>
  )
}

export function Sources({
  turn,
  view,
}: {
  turn: Turn
  view: (s: Source) => void
}) {
  const unique = new Map<string, Source>()
  for (const s of turn.sources ?? []) {
    const key = [s.period, s.start, s.day, s.capturedAt].join("|")
    if (!unique.has(key)) unique.set(key, s)
  }
  const web = webSources(turn)
  // Older installation answers predate web events.
  const repo =
    !turn.visits?.length && turn.install?.command && turn.install.repo
  const total = unique.size + Number(!!repo) + web.size
  if (!total) return null
  return (
    <Trace className="agent-trace agent-sources" data-element="sources">
      <TraceCollapsible defaultOpen={false}>
        <TraceCollapsibleTrigger>
          <TraceLine>
            <TraceIcon>
              <Icon icon={LinkSquare02Icon} />
            </TraceIcon>
            <TraceTitle>参考来源</TraceTitle>
            <TraceDescription>
              {web.size
                ? `网页 ${web.size} 项 · 归档 ${unique.size} 份`
                : `${total} 项`}
            </TraceDescription>
          </TraceLine>
        </TraceCollapsibleTrigger>
        <TraceCollapsibleContent>
          <Trace>
            {web.size > 0 && (
              <Trace className="agent-web-sources" aria-label="网页来源">
                {Array.from(web, ([href, visit]) => (
                  <a
                    key={href}
                    href={href}
                    title={href}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    <TraceLine>
                      <TraceIcon>
                        <Icon icon={LinkSquare02Icon} />
                      </TraceIcon>
                      <TraceTitle>
                        {visit.label} · {new URL(href).hostname}
                      </TraceTitle>
                      <TraceIcon>
                        <Icon icon={ArrowUpRight01Icon} />
                      </TraceIcon>
                    </TraceLine>
                  </a>
                ))}
              </Trace>
            )}
            {Array.from(unique.values(), (s) => (
              <button
                key={s.id}
                type="button"
                className="source-chip"
                onClick={() => view(s)}
                aria-label={"查看来源 " + s.id + " " + caption(s)}
              >
                <TraceLine>
                  <TraceIcon>
                    <Icon icon={Database02Icon} />
                  </TraceIcon>
                  <TraceTitle>
                    [{s.id}] {caption(s)}
                  </TraceTitle>
                  <TraceIcon>
                    <Icon icon={ArrowUpRight01Icon} />
                  </TraceIcon>
                </TraceLine>
              </button>
            ))}
            {repo && (
              <a
                href={"https://github.com/" + repo + "#readme"}
                target="_blank"
                rel="noopener noreferrer"
              >
                <TraceLine>
                  <TraceIcon>
                    <Icon icon={CodeIcon} />
                  </TraceIcon>
                  <TraceTitle>
                    {repo} README
                    <span className="sr-only">（在新标签页打开）</span>
                  </TraceTitle>
                  <TraceIcon>
                    <Icon icon={ArrowUpRight01Icon} />
                  </TraceIcon>
                </TraceLine>
              </a>
            )}
          </Trace>
        </TraceCollapsibleContent>
      </TraceCollapsible>
    </Trace>
  )
}

function CopyTrace({
  value,
  children,
}: {
  value: string
  children: ReactNode
}) {
  const [label, setLabel] = useState("")
  return (
    <Button
      size="xs"
      variant="outline"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(value)
          setLabel("已复制")
        } catch {
          setLabel("请手动复制")
        }
      }}
    >
      {label || children}
    </Button>
  )
}

export function StackTrace({ trace }: { trace: NonNullable<Turn["trace"]> }) {
  if (!trace.frames?.length) return null
  return (
    <Trace className="agent-trace" data-element="stack-trace">
      <TraceCollapsible>
        <TraceCollapsibleTrigger>
          <TraceLine status="error">
            <TraceIcon>
              <Icon icon={Cancel01Icon} />
            </TraceIcon>
            <TraceTitle>错误堆栈</TraceTitle>
            <TraceDescription>{trace.code}</TraceDescription>
          </TraceLine>
        </TraceCollapsibleTrigger>
        <TraceCollapsibleContent>
          <Trace>
            {trace.frames.map((frame, i) => (
              <TraceLine key={i}>
                <TraceIcon>
                  <Icon icon={CodeIcon} />
                </TraceIcon>
                <code className="min-w-0 wrap-anywhere select-text">
                  {frame}
                </code>
              </TraceLine>
            ))}
          </Trace>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            仅显示本机服务的调用位置
            <CopyTrace value={[trace.code, ...trace.frames].join("\n")}>
              复制诊断信息
            </CopyTrace>
          </div>
        </TraceCollapsibleContent>
      </TraceCollapsible>
    </Trace>
  )
}
