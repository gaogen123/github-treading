import { useState } from "react"
import { HugeiconsIcon as Icon } from "@hugeicons/react"
import {
  Database02Icon,
  CheckListIcon,
  CodeIcon,
  Tick02Icon,
  Cancel01Icon,
  MinusSignIcon,
  CommandLineIcon,
  ArrowUpRight01Icon,
} from "@hugeicons/core-free-icons"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import {
  CodeBlock,
  CodeBlockActions,
  CodeBlockContent,
  CodeBlockCopyButton,
  CodeBlockHeader,
  CodeBlockTitle,
} from "@/components/ui/code-block"
import {
  Trace,
  TraceCollapsible,
  TraceCollapsibleContent,
  TraceCollapsibleTrigger,
  TraceDescription,
  TraceIcon,
  TraceLine,
  TraceTitle,
} from "@/components/ui/trace"
import {
  publicLink,
  toolTitle,
  type WebVisit,
  type Turn,
  type CheckLog,
  type CheckResult,
  type CheckTest,
} from "./agent-client"
import { useChats } from "./chat-session"
import { caption } from "./AgentElements"

function Output({
  title,
  text,
  failed = false,
}: {
  title: string
  text: string
  failed?: boolean
}) {
  return (
    <CodeBlock size="sm" variant={failed ? "destructive" : "default"}>
      <CodeBlockHeader>
        <CodeBlockTitle>{title}</CodeBlockTitle>
        <CodeBlockActions>
          <CodeBlockCopyButton value={text} aria-label={"复制" + title} />
        </CodeBlockActions>
      </CodeBlockHeader>
      <CodeBlockContent wrap className="max-h-60">
        {text}
      </CodeBlockContent>
    </CodeBlock>
  )
}

function WebCall({ visit, active }: { visit: WebVisit; active: boolean }) {
  const url = publicLink(visit.url)
  const status =
    !active && visit.status === "running" ? "stopped" : visit.status
  const redirected = visit.detail === "已重定向"
  const labels = {
    running: "访问中",
    success: redirected ? "已重定向" : "已读取",
    error: "访问失败",
    stopped: "已中断",
  }
  return (
    <div className="web-call" data-web-visit={visit.id} data-status={status}>
      <TraceIcon>
        {status === "running" ? (
          <Spinner />
        ) : (
          <Icon
            icon={
              status === "success"
                ? Tick02Icon
                : status === "error"
                  ? Cancel01Icon
                  : MinusSignIcon
            }
          />
        )}
      </TraceIcon>
      {url ? (
        <a
          href={url.href}
          title={url.href}
          target="_blank"
          rel="noopener noreferrer"
        >
          {visit.label} · {url.hostname}
          <Icon icon={ArrowUpRight01Icon} aria-hidden="true" size={14} />
        </a>
      ) : (
        <span>{visit.label}</span>
      )}
      <span>{labels[status]}</span>
      {visit.detail && status !== "stopped" && !redirected && (
        <small>{visit.detail}</small>
      )}
    </div>
  )
}

// Only display observable inputs and results. Never include a prompt or credentials.
function Tool({ turn, active }: { turn: Turn; active: boolean }) {
  const tools = turn.tools ?? []
  const hasArchive =
    !turn.dynamic &&
    !tools.length &&
    !!(turn.steps?.length || turn.sources || turn.summary)
  const visits = turn.visits ?? []
  if (!hasArchive && !turn.install && !visits.length && !tools.length)
    return null
  const calls = []
  const reading = hasArchive && !turn.sources && !turn.summary
  if (hasArchive) {
    const sources =
      turn.sources?.map((s) => "[" + s.id + "] " + caption(s)) ?? []
    const result = [turn.summary, ...sources].filter(Boolean).join("\n")
    calls.push({
      name: "查询榜单归档",
      input: turn.question,
      output: reading ? undefined : result || "未找到匹配的记录",
    })
  }
  if (
    (!tools.length && turn.install) ||
    (turn.step === 2 && turn.steps?.[2] === "查询项目 README")
  ) {
    calls.push({
      name: "查找安装命令",
      input: turn.install?.repo
        ? turn.install.repo + " · README"
        : "从问题和归档匹配项目",
      output: turn.install
        ? turn.install.command ||
          (turn.install.repo ? "未提取到可核对的安装命令" : "未匹配到归档项目")
        : undefined,
    })
  }
  const waiting =
    tools.some((tool) => tool.status === "running") ||
    calls.some((c) => !c.output) ||
    visits.some((v) => v.status === "running") ||
    (turn.step === 2 && turn.steps?.[2]?.includes("联网"))
  const stopped = turn.error === "已停止生成"
  const status = waiting
    ? active
      ? "running"
      : stopped
        ? undefined
        : "error"
    : undefined
  const fallback = active
    ? "正在查询…"
    : stopped
      ? "已停止"
      : turn.error || "查询未完成"
  return (
    <TraceCollapsible data-element="tool" defaultOpen={false}>
      <TraceCollapsibleTrigger>
        <TraceLine status={status}>
          <TraceIcon>
            {status === "running" ? <Spinner /> : <Icon icon={CodeIcon} />}
          </TraceIcon>
          <TraceTitle>工具调用</TraceTitle>
          <TraceDescription>
            {waiting
              ? active
                ? "执行中"
                : stopped
                  ? "已停止"
                  : "未完成"
              : tools.length
                ? tools.length +
                  " 项" +
                  (visits.length ? " · 访问网页 " + visits.length + " 次" : "")
                : calls.length + visits.length + " 项"}
          </TraceDescription>
        </TraceLine>
      </TraceCollapsibleTrigger>
      <TraceCollapsibleContent>
        {tools.map((tool) => {
          const state =
            !active && tool.status === "running" ? "stopped" : tool.status
          return (
            <div
              key={tool.id}
              className="web-call"
              data-tool={tool.name}
              data-status={state}
            >
              <TraceIcon>
                {state === "running" ? (
                  <Spinner />
                ) : (
                  <Icon
                    icon={
                      state === "success"
                        ? Tick02Icon
                        : state === "error"
                          ? Cancel01Icon
                          : MinusSignIcon
                    }
                  />
                )}
              </TraceIcon>
              <span>{toolTitle(tool.name)}</span>
              <span>
                {
                  {
                    running: "执行中",
                    success: "已完成",
                    error: "失败",
                    stopped: "已停止",
                  }[state]
                }
              </span>
              {tool.detail && <small>{tool.detail}</small>}
            </div>
          )
        })}
        {!!visits.length && (
          <div
            className="web-calls"
            aria-live="polite"
            aria-label="联网访问记录"
          >
            {visits.map((visit) => (
              <WebCall visit={visit} active={active} key={visit.id} />
            ))}
          </div>
        )}
        {calls.map((c) => (
          <Output
            key={c.name}
            title={c.name}
            failed={!c.output && status === "error"}
            text={"输入 · " + c.input + "\n输出 · " + (c.output ?? fallback)}
          />
        ))}
      </TraceCollapsibleContent>
    </TraceCollapsible>
  )
}

function Terminal({ log, code }: { log: CheckLog; code?: number }) {
  const [open, setOpen] = useState<boolean>()
  const running = code == null
  return (
    <TraceCollapsible
      data-element="terminal"
      open={open ?? running}
      onOpenChange={setOpen}
    >
      <TraceCollapsibleTrigger>
        <TraceLine status={running ? "running" : code ? "error" : undefined}>
          <TraceIcon>
            {running ? <Spinner /> : <Icon icon={CommandLineIcon} />}
          </TraceIcon>
          <TraceTitle>终端输出</TraceTitle>
          <TraceDescription>
            {running ? "正在校验" : "退出码 " + code}
          </TraceDescription>
        </TraceLine>
      </TraceCollapsibleTrigger>
      <TraceCollapsibleContent>
        <Output
          title="本机只读校验"
          text={
            log.command
              ? ["$ " + log.command, ...log.lines].join("\n")
              : "正在启动校验程序…"
          }
        />
      </TraceCollapsibleContent>
    </TraceCollapsible>
  )
}

const stateNames = { passed: "通过", failed: "失败", skipped: "跳过" }
const stateIcons = {
  passed: Tick02Icon,
  failed: Cancel01Icon,
  skipped: MinusSignIcon,
}
function counts(tests: CheckTest[]) {
  const failed = tests.filter((t) => t.status === "failed").length
  const skipped = tests.filter((t) => t.status === "skipped").length
  const parts = [tests.length - failed - skipped + " 项通过"]
  if (failed) parts.push(failed + " 项失败")
  if (skipped) parts.push(skipped + " 项跳过")
  return { failed: failed > 0, label: parts.join(" · ") }
}
function TestRow({ test }: { test: CheckTest }) {
  const failed = test.status === "failed"
  const line = (
    <TraceLine
      status={
        failed ? "error" : test.status === "skipped" ? "pending" : undefined
      }
    >
      <TraceIcon>
        <Icon icon={stateIcons[test.status]} />
      </TraceIcon>
      <TraceTitle>{test.name}</TraceTitle>
      <TraceDescription>{stateNames[test.status]}</TraceDescription>
    </TraceLine>
  )
  if (!test.detail) return <div data-result={test.status}>{line}</div>
  return (
    <TraceCollapsible data-result={test.status} defaultOpen={failed}>
      <TraceCollapsibleTrigger>{line}</TraceCollapsibleTrigger>
      <TraceCollapsibleContent>
        {failed ? (
          <Output title="异常详情" text={test.detail} failed />
        ) : (
          test.detail
        )}
      </TraceCollapsibleContent>
    </TraceCollapsible>
  )
}

function TestResults({ result }: { result: CheckResult }) {
  const { failed, label } = counts(result.suites.flatMap((s) => s.tests))
  return (
    <TraceCollapsible data-element="test-results" defaultOpen={failed}>
      <TraceCollapsibleTrigger>
        <TraceLine status={failed ? "error" : undefined}>
          <TraceIcon>
            <Icon icon={failed ? Cancel01Icon : CheckListIcon} />
          </TraceIcon>
          <TraceTitle>校验结果</TraceTitle>
          <TraceDescription aria-live="polite">{label}</TraceDescription>
        </TraceLine>
      </TraceCollapsibleTrigger>
      <TraceCollapsibleContent>
        <p className="mb-2">
          榜单快照 ·{" "}
          {new Date(result.checkedAt).toLocaleString("zh-CN", {
            hour12: false,
          })}{" "}
          · 未比对 GitHub 实时榜单
        </p>
        <Trace>
          {result.suites.map((s) => {
            const suite = counts(s.tests)
            return (
              <TraceCollapsible
                key={s.name}
                data-suite={s.name}
                defaultOpen={suite.failed || result.suites.length === 1}
              >
                <TraceCollapsibleTrigger>
                  <TraceLine status={suite.failed ? "error" : undefined}>
                    <TraceIcon>
                      <Icon icon={Database02Icon} />
                    </TraceIcon>
                    <TraceTitle>{s.name}</TraceTitle>
                    <TraceDescription>{suite.label}</TraceDescription>
                  </TraceLine>
                </TraceCollapsibleTrigger>
                <TraceCollapsibleContent>
                  <Trace>
                    {s.tests.map((t) => (
                      <TestRow key={t.name} test={t} />
                    ))}
                  </Trace>
                </TraceCollapsibleContent>
              </TraceCollapsible>
            )
          })}
        </Trace>
      </TraceCollapsibleContent>
    </TraceCollapsible>
  )
}

export function ArchiveTools({
  turn,
  active,
}: {
  turn: Turn
  active: boolean
}) {
  const { check, checking, busy } = useChats()
  if (
    !turn.steps?.length &&
    !turn.summary &&
    !turn.sources?.length &&
    !turn.visits?.length &&
    !turn.tools?.length &&
    !turn.install
  )
    return null
  const pending = checking?.id === turn.id ? checking.log : null
  const result = pending ? undefined : turn.check
  const log = pending ?? result
  return (
    <Trace className="agent-trace archive-tools">
      <div className="flex min-w-0 flex-wrap items-start gap-x-3 gap-y-1">
        <Tool turn={turn} active={active} />
        {!active && !!turn.sources?.length && (
          <Button
            className="archive-run"
            variant="outline"
            size="xs"
            disabled={busy}
            aria-label="校验归档"
            title="只读检查这条回答引用的榜单，不调用模型"
            onClick={() => check(turn)}
          >
            {pending ? (
              <Spinner data-icon="inline-start" />
            ) : (
              <Icon icon={CheckListIcon} data-icon="inline-start" />
            )}
            {pending ? "校验中…" : result ? "重新校验" : "校验归档"}
          </Button>
        )}
      </div>
      {log && <Terminal log={log} code={result?.code} />}
      {result && <TestResults result={result} />}
    </Trace>
  )
}
