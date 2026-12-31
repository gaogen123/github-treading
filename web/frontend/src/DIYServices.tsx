import { useEffect, useState } from "react"
import { HugeiconsIcon as Icon } from "@hugeicons/react"
import {
  Copy01Icon,
  RefreshIcon,
  ServerStack01Icon,
  ArrowRight01Icon,
  Tick02Icon,
} from "@hugeicons/core-free-icons"
import {
  Sheet,
  SheetContent,
  SheetTitle,
  SheetHeader,
  SheetDescription,
} from "@/components/ui/sheet"
import {
  Select,
  SelectTrigger,
  SelectContent,
  SelectItem,
  SelectValue,
} from "@/components/ui/select"
import { Button } from "@/components/ui/button"
import "./diy-services.css"

type Props = {
  hosts: string[]
  open: boolean
  onOpenChange: (open: boolean) => void
  onProject: (id: string) => void
  onChange: (id: string) => void
}

const labels = {
  all: "全部状态",
  running: "运行中",
  stopped: "已停止",
  expired: "已到期",
}
export type ServiceKind = "web" | "api" | "fullstack"
type Service = {
  kind?: ServiceKind
  url?: string
  id: string
  title: string
  host: string
  runtime: "docker" | "venv"
  status: Exclude<keyof typeof labels, "all">
  digest: string
  expiresAt: string
  container: string
  linked: boolean
}
type NodeInfo = { host: string; error: string; services: Service[] }
type Operation = "stop" | "uninstall"

async function request(
  action: string,
  params: Record<string, string>,
  signal?: AbortSignal
) {
  const res = await fetch("/api/diy/" + action, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Trending-Agent": "1" },
    body: JSON.stringify(params),
    signal,
  })
  const data = await res.json().catch(() => null)
  if (!res.ok || !data || data.error)
    throw new Error(data?.error || "服务请求失败，请稍后重试。")
  return data
}

const directory = (item: Service) =>
  "/data/github-trending-diy/" + item.id + "/"
const identity = (item: Service) =>
  item.host + "/" + item.id + "/" + item.digest

// A deployment returns a bare origin. Never render credentials, query strings
// or untrusted protocols in the service list or generated request examples.
export function serviceOrigin(raw?: string) {
  if (!raw) return ""
  try {
    const url = new URL(raw)
    if (
      !/^https?:$/.test(url.protocol) ||
      url.username ||
      url.password ||
      url.search ||
      url.hash ||
      url.pathname !== "/"
    )
      return ""
    return url.origin
  } catch {
    return ""
  }
}

export function CopyValue({ text, label }: { text: string; label: string }) {
  const [state, setState] = useState("")
  useEffect(() => {
    if (!state) return
    const timer = window.setTimeout(() => setState(""), 2000)
    return () => window.clearTimeout(timer)
  }, [state])
  return (
    <Button
      variant="ghost"
      size="xs"
      aria-label={state || "复制" + label}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text)
          setState("已复制")
        } catch {
          setState("复制失败")
        }
      }}
    >
      <Icon icon={state === "已复制" ? Tick02Icon : Copy01Icon} />
      <span aria-live="polite">{state || "复制"}</span>
    </Button>
  )
}

export function ServiceAddress({
  url,
  kind,
}: {
  url: string
  kind?: ServiceKind
}) {
  const base = serviceOrigin(url)
  if (!base) return null
  return (
    <div className="dys-address">
      <a
        href={base}
        target="_blank"
        rel="noopener noreferrer"
        title={kind === "api" ? "打开 API 首页" : "打开内网站点"}
      >
        {base}
        <Icon icon={ArrowRight01Icon} size={14} />
      </a>
      <CopyValue text={base} label="内网地址" />
      {(kind === "api" || kind === "fullstack") && (
        <a
          href={base + "/openapi.json"}
          target="_blank"
          rel="noopener noreferrer"
        >
          /openapi.json
        </a>
      )}
    </div>
  )
}

export default function DIYServices({
  hosts,
  open,
  onOpenChange,
  onProject,
  onChange,
}: Props) {
  const [nodes, setNodes] = useState<NodeInfo[]>([])
  const [host, setHost] = useState("all")
  const [status, setStatus] = useState("all")
  const [error, setError] = useState("")
  const [notice, setNotice] = useState("")
  const [loading, setLoading] = useState(false)
  const [pending, setPending] = useState("")
  const [confirm, setConfirm] = useState("")
  const [version, setVersion] = useState(0)
  const [now, setNow] = useState(() => Date.now())
  const busy = loading || !!pending

  useEffect(() => {
    if (!open || !hosts.length) return
    const controller = new AbortController()
    const signal = controller.signal
    const timer = window.setTimeout(async () => {
      setConfirm("")
      setLoading(true)
      setNotice("")
      setError("")
      try {
        const data = await request("services", { host: "all" }, signal)
        if (!Array.isArray(data.nodes))
          throw new Error("主机数据不完整，请重新刷新。")
        if (!signal.aborted) {
          setNow(Date.now())
          setNodes(data.nodes)
        }
      } catch (err) {
        if (!signal.aborted)
          setError(err instanceof Error ? err.message : "未能刷新远程服务。")
      } finally {
        if (!signal.aborted) setLoading(false)
      }
    }, 0)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [open, version, hosts.length])

  async function manage(item: Service, operation: Operation) {
    if (busy || (operation === "uninstall" && confirm !== identity(item)))
      return
    const { id, host, digest } = item
    setError("")
    setNotice("")
    setPending((operation === "stop" ? "正在停止 " : "正在卸载 ") + item.title)
    try {
      const data = await request("manage", { id, host, digest, operation })
      if (data.ok !== true) throw new Error("操作未确认，请刷新后核对。")
      setNodes((prev) =>
        prev.map((node) =>
          node.host !== host
            ? node
            : {
                ...node,
                services:
                  operation === "uninstall"
                    ? node.services.filter(
                        (s) => identity(s) !== identity(item)
                      )
                    : node.services.map((s) =>
                        identity(s) === identity(item)
                          ? { ...s, status: "stopped" }
                          : s
                      ),
              }
        )
      )
      setNotice(
        (operation === "stop" ? "已停止 " : "已卸载 ") +
          host +
          " 上的 " +
          item.title
      )
      onChange(id)
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败，请刷新后重试。")
    } finally {
      setPending("")
      setConfirm("")
    }
  }

  const shown = nodes.filter(
    (n) => hosts.includes(n.host) && (host === "all" || n.host === host)
  )
  const services = shown
    .flatMap((n) => n.services ?? [])
    .map((item) =>
      item.status === "running" && Date.parse(item.expiresAt) <= now
        ? { ...item, status: "expired" as const }
        : item
    )
  const expiry = Math.min(
    ...services
      .filter((s) => s.status === "running" && s.expiresAt)
      .map((s) => Date.parse(s.expiresAt))
  )
  useEffect(() => {
    if (!open || !Number.isFinite(expiry)) return
    const timer = window.setTimeout(
      () => setNow(Date.now()),
      expiry - Date.now()
    )
    return () => window.clearTimeout(timer)
  }, [expiry, open, now])
  const filtered = services.filter(
    (s) => status === "all" || status === s.status
  )
  const failures = shown.filter((n) => n.error)
  return (
    <Sheet
      open={open}
      onOpenChange={(next) => {
        if (!next && pending) return
        setConfirm("")
        onOpenChange(next)
      }}
    >
      <SheetContent className="dys" showCloseButton={!pending}>
        <SheetHeader>
          <SheetTitle>
            <Icon icon={ServerStack01Icon} size={21} />
            远程服务
          </SheetTitle>
          <SheetDescription>
            地址仅供公司内网访问，停止或到期后失效。请勿上传敏感数据。
          </SheetDescription>
        </SheetHeader>
        <div className="dys-tools">
          <Select
            value={host}
            onValueChange={(value) => {
              setHost(value || "all")
              setConfirm("")
            }}
          >
            <SelectTrigger size="sm" aria-label="筛选服务器">
              <SelectValue>{host === "all" ? "全部服务器" : host}</SelectValue>
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">全部服务器</SelectItem>
              {hosts.map((h) => (
                <SelectItem key={h} value={h}>
                  {h}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select
            value={status}
            onValueChange={(value) => {
              setStatus(value || "all")
              setConfirm("")
            }}
          >
            <SelectTrigger size="sm" aria-label="筛选状态">
              <SelectValue>{labels[status as keyof typeof labels]}</SelectValue>
            </SelectTrigger>
            <SelectContent>
              {Object.entries(labels).map(([value, label]) => (
                <SelectItem key={value} value={value}>
                  {label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button
            size="sm"
            variant="outline"
            disabled={busy || !hosts.length}
            onClick={() => setVersion((v) => v + 1)}
          >
            <Icon
              icon={RefreshIcon}
              className={loading ? "motion-safe:animate-spin" : ""}
            />
            全部刷新
          </Button>
        </div>
        <div className="dys-summary" role="status">
          {!hosts.length ? (
            "尚未配置部署主机。请先配置服务器并刷新页面。"
          ) : busy ? (
            <>
              <Icon
                icon={RefreshIcon}
                size={15}
                className="motion-safe:animate-spin"
              />
              {pending || "正在查询全部服务器"}，预计 10–20 秒…
            </>
          ) : (
            notice ||
            filtered.length +
              " 个实例 · " +
              (shown.length - failures.length) +
              " 台主机响应"
          )}
        </div>
        {error && (
          <div role="alert" className="dys-error">
            {error}
          </div>
        )}
        <div className="dys-body">
          {failures.map((n) => (
            <p key={n.host} className="dys-failure">
              <strong>{n.host}</strong> · {n.error}
            </p>
          ))}
          {hosts.length > 0 && !loading && !filtered.length && !error && (
            <p className="dys-empty">
              {failures.length
                ? "已响应的主机中没有符合条件的实例。"
                : "没有符合当前筛选条件的实例。"}
            </p>
          )}
          {filtered.map((item) => (
            <article key={identity(item)}>
              <header>
                <h3>{item.title || item.id}</h3>
                <span data-status={item.status}>{labels[item.status]}</span>
              </header>
              <div className="dys-info">
                <strong>{item.host}</strong>
                <span>
                  {item.kind === "api"
                    ? "API 服务"
                    : item.kind === "fullstack"
                      ? "前后端"
                      : "网页"}
                </span>
                <span>
                  {item.runtime === "docker" ? "Docker" : "Python venv"}
                </span>
                <span>
                  {item.expiresAt
                    ? new Date(item.expiresAt).toLocaleString("zh-CN", {
                        hour12: false,
                      }) + " 到期"
                    : "无到期时间"}
                </span>
              </div>
              {item.status === "running" &&
                (serviceOrigin(item.url) ? (
                  <ServiceAddress url={item.url!} kind={item.kind} />
                ) : (
                  <p className="dys-private">
                    {item.linked
                      ? "尚无内网地址，打开项目后可在「部署」中发布当前实例。"
                      : "尚无内网地址"}
                  </p>
                ))}
              <code>{directory(item)}</code>
              {confirm === identity(item) ? (
                <section
                  className="dys-confirm"
                  role="group"
                  aria-label="确认卸载"
                >
                  <strong>确认卸载 {item.host} 上的此实例？</strong>
                  <p>
                    将停止服务并删除远程部署目录及该服务的数据，无法撤销。项目历史和归档源码会保留。
                  </p>
                  <code>{directory(item)}</code>
                  <footer>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={busy}
                      onClick={() => setConfirm("")}
                    >
                      取消
                    </Button>
                    <Button
                      size="sm"
                      variant="destructive"
                      disabled={busy}
                      onClick={() => manage(item, "uninstall")}
                    >
                      确认卸载
                    </Button>
                  </footer>
                </section>
              ) : (
                <footer>
                  {item.linked ? (
                    <Button
                      size="xs"
                      variant="ghost"
                      disabled={busy}
                      onClick={() => {
                        onOpenChange(false)
                        onProject(item.id)
                      }}
                    >
                      打开项目
                      <Icon icon={ArrowRight01Icon} />
                    </Button>
                  ) : (
                    <small>未关联项目历史</small>
                  )}
                  {item.status === "running" && (
                    <Button
                      size="xs"
                      variant="outline"
                      disabled={busy}
                      onClick={() => manage(item, "stop")}
                    >
                      停止
                    </Button>
                  )}
                  <Button
                    size="xs"
                    variant="destructive"
                    disabled={busy}
                    onClick={() => setConfirm(identity(item))}
                  >
                    卸载
                  </Button>
                </footer>
              )}
            </article>
          ))}
        </div>
      </SheetContent>
    </Sheet>
  )
}
