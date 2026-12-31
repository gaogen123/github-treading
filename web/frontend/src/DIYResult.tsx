import { useEffect, useState } from "react"
import { HugeiconsIcon as Icon } from "@hugeicons/react"
import {
  BrowserIcon,
  ComputerIcon,
  Download01Icon,
  Edit02Icon,
  File01Icon,
  Layers01Icon,
  RefreshIcon,
  Rocket01Icon,
  ServerStack01Icon,
  SmartPhone01Icon,
  SourceCodeIcon,
  Tick02Icon,
} from "@hugeicons/core-free-icons"
import { Button } from "@/components/ui/button"
import {
  CodeBlock,
  CodeBlockActions,
  CodeBlockContent,
  CodeBlockCopyButton,
  CodeBlockHeader,
  CodeBlockTitle,
} from "@/components/ui/code-block"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import {
  CopyValue,
  serviceOrigin,
  ServiceAddress,
  type ServiceKind,
} from "./DIYServices"
import "./diy-result.css"

type Resource = {
  name: string
  description?: string
  fields: {
    name: string
    description?: string
    type: "string" | "boolean" | "integer" | "number"
    required?: boolean
  }[]
  rows?: Record<string, unknown>[]
}

export type Result = {
  kind?: ServiceKind
  apiSpec?: { title: string; resources: Resource[] }
  apiToken?: string
  id: string
  title: string
  digest: string
  plan: {
    overview: string
    architecture: string
    steps: string[]
    risks: string[]
    interfaces: string[]
    tests: string[]
  }
  files: { path: string; content: string }[]
  deployment?: {
    kind?: ServiceKind
    url?: string
    reachable?: boolean
    host: string
    expiresAt: string
    container: string
    digest: string
    verified?: boolean
    runtime?: string
  }
  resources?: {
    host: string
    nodes: {
      host: string
      available: boolean
      runtime?: string
      cpuFree: number
      memoryGB: number
      diskGB: number
      score: number
      error: string
    }[]
  }
}

type Props = {
  project: Result
  hosts: string[]
  run: (action: string, params?: Record<string, unknown>) => void
  busy: boolean
}

const hostLabel = (value: string) => (value === "auto" ? "自动择优" : value)
const hasOlderDeployment = ({ deployment, digest }: Result) =>
  !!deployment?.digest && !!digest && deployment.digest !== digest

async function fetchAsset(
  id: string,
  type: "preview" | "remote" | "bundle",
  signal?: AbortSignal
) {
  const res = await fetch(
    "/api/diy/" + type + "?id=" + encodeURIComponent(id),
    {
      signal,
      headers: { "X-Trending-Agent": "1" },
      cache: "no-store",
    }
  )
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(body?.error || "无法读取项目文件，请稍后重试。")
  }
  return res
}

function Preview({
  project,
  live,
  busy,
}: Pick<Props, "project" | "busy"> & { live: boolean }) {
  const { deployment } = project
  const target =
    live && deployment ? deployment.host + "/" + deployment.expiresAt : ""
  const [selected, setSelected] = useState("")
  const remote = !!target && target === selected
  const source = remote ? target : "preview"
  const [result, setResult] = useState<{
    source: string
    html?: string
    error?: string
  }>()
  const { html, error } = result?.source === source ? result : {}
  const [mobile, setMobile] = useState(false)
  const [version, setVersion] = useState(0)
  useEffect(() => {
    const request = new AbortController()
    fetchAsset(project.id, remote ? "remote" : "preview", request.signal)
      .then((res) => res.json())
      .then((data) => {
        if (typeof data?.html !== "string" || !data.html)
          throw new Error("预览内容为空。")
        if (!request.signal.aborted) setResult({ source, html: data.html })
      })
      .catch((err) => {
        if (!request.signal.aborted)
          setResult({ source, error: err.message || "预览失败。" })
      })
    return () => request.abort()
  }, [project.id, remote, source, version])

  function reload() {
    setResult(undefined)
    setVersion((v) => v + 1)
  }

  function switchSource() {
    setSelected(remote ? "" : target)
    setResult(undefined)
  }

  return (
    <div className="dyr-panel">
      <div className="dyr-bar">
        <div className="dyr-origin">
          <span className="dyr-caption">
            {project.kind === "fullstack"
              ? "离线预览 · 部署后打开网站体验真实接口"
              : (remote ? deployment?.host : "归档预览") + " · 前端沙箱"}
          </span>
          {live && (
            <Button
              size="xs"
              variant="outline"
              onClick={switchSource}
              disabled={busy && !remote}
            >
              <Icon icon={remote ? BrowserIcon : ServerStack01Icon} />
              {remote ? "切回归档" : "读取远程"}
            </Button>
          )}
        </div>
        <div className="dyr-actions">
          {([false, true] as const).map((phone) => {
            const label = phone ? "手机预览" : "自适应预览"
            return (
              <Button
                key={label}
                size="icon-sm"
                variant="ghost"
                title={label}
                aria-label={label}
                aria-pressed={mobile === phone}
                onClick={() => setMobile(phone)}
              >
                <Icon icon={phone ? SmartPhone01Icon : ComputerIcon} />
              </Button>
            )
          })}
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label="重新加载预览"
            title="重新加载预览"
            onClick={reload}
            disabled={!html && !error}
          >
            <Icon icon={RefreshIcon} />
          </Button>
        </div>
      </div>
      <div className="dyr-screen" data-mobile={mobile}>
        {html ? (
          <iframe
            title={project.title + "前端预览"}
            sandbox="allow-scripts"
            referrerPolicy="no-referrer"
            srcDoc={html}
          />
        ) : error ? (
          <div className="dyr-status" role="alert">
            {error}
            <div className="dyr-actions">
              <Button variant="outline" size="sm" onClick={reload}>
                重试
              </Button>
              {remote && (
                <Button size="sm" onClick={switchSource}>
                  返回归档预览
                </Button>
              )}
            </div>
          </div>
        ) : (
          <div className="dyr-status" role="status">
            {remote ? (
              <>
                <Icon
                  icon={RefreshIcon}
                  size={20}
                  className="motion-safe:animate-spin"
                />
                正在读取远程站点，预计需要 10–25 秒…
              </>
            ) : (
              "正在加载预览…"
            )}
          </div>
        )}
      </div>
    </div>
  )
}

function Example({ title, value }: { title: string; value: string }) {
  return (
    <CodeBlock size="sm">
      <CodeBlockHeader>
        <CodeBlockTitle>{title}</CodeBlockTitle>
        <CodeBlockActions>
          <CodeBlockCopyButton value={value} />
        </CodeBlockActions>
      </CodeBlockHeader>
      <CodeBlockContent wrap>
        <code>{value}</code>
      </CodeBlockContent>
    </CodeBlock>
  )
}

function TestGet({
  id,
  resource,
  busy,
}: {
  id: string
  resource: string
  busy: boolean
}) {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState("")
  const [response, setResponse] = useState<{ status: number; body: unknown }>()
  async function test() {
    setPending(true)
    setError("")
    setResponse(undefined)
    try {
      const res = await fetch("/api/diy/testapi", {
        method: "POST",
        signal: AbortSignal.timeout(15000),
        headers: {
          "Content-Type": "application/json",
          "X-Trending-Agent": "1",
        },
        body: JSON.stringify({ id, resource }),
      })
      const data = await res.json().catch(() => null)
      if (!res.ok || !data?.status || data.error)
        throw new Error(data?.error || "未收到接口响应。")
      setResponse(data)
    } catch (err) {
      setError(
        err instanceof TypeError || err instanceof DOMException
          ? "请求未完成，请检查内网连接和部署状态。"
          : err instanceof Error
            ? err.message
            : "请求失败，请重试。"
      )
    } finally {
      setPending(false)
    }
  }
  return (
    <>
      <div className="dyr-actions">
        <Button size="sm" disabled={pending || busy} onClick={test}>
          {pending ? "正在请求…" : "测试 GET"}
        </Button>
        <span className="dyr-caption">
          从本机请求远程服务，最多读取 5 条记录。
        </span>
      </div>
      {error && (
        <p role="alert" className="text-destructive">
          {error}
        </p>
      )}
      {response && (
        <Example
          title={"实测响应 · HTTP " + response.status}
          value={JSON.stringify(response.body, null, 2)}
        />
      )}
    </>
  )
}

function WriteToken({ token }: { token: string }) {
  const [visible, setVisible] = useState(false)
  useEffect(() => {
    if (!visible) return
    const timer = window.setTimeout(() => setVisible(false), 30000)
    return () => window.clearTimeout(timer)
  }, [visible])
  return (
    <div className="dyr-token">
      <span>写入令牌</span>
      <code>{visible ? token : "••••••••••••"}</code>
      <Button
        size="xs"
        variant="outline"
        aria-pressed={visible}
        onClick={() => setVisible(!visible)}
      >
        {visible ? "隐藏" : "显示"}
      </Button>
      <CopyValue text={token} label="写入令牌" />
    </div>
  )
}

function ApiDocs({
  project,
  base,
  busy,
}: Pick<Props, "project" | "busy"> & { base: string }) {
  const resources = project.apiSpec?.resources ?? []
  const fullstack = project.kind === "fullstack"
  const checkout =
    fullstack &&
    ["products", "orders"].every((name) =>
      resources.some((r) => r.name === name)
    )
  const [selected, setSelected] = useState("")
  const resource = resources.find((r) => r.name === selected) ?? resources[0]
  if (!resource)
    return <p className="dyr-caption">当前版本缺少接口描述，请重新组装项目。</p>
  const path = "/api/" + encodeURIComponent(resource.name)
  const endpoint = (base || "<内网地址>") + path
  const sample = Object.fromEntries(
    resource.fields.map((field) => [
      field.name,
      resource.rows?.[0]?.[field.name] ??
        { string: "示例", boolean: false, integer: 1, number: 1.5 }[field.type],
    ])
  )
  const example = [
    "GET " + endpoint + "?limit=5",
    "",
    "POST " + endpoint,
    ...(fullstack ? [] : ["Authorization: Bearer <写入令牌>"]),
    "Content-Type: application/json",
    "",
    JSON.stringify(sample, null, 2),
  ].join("\n")
  return (
    <div className="dyr-api">
      <div className="dyr-panel">
        <div className="dyr-bar">
          <h3>
            <Icon icon={ServerStack01Icon} size={17} />
            API 文档与测试
          </h3>
          <Select
            value={resource.name}
            onValueChange={(name) => name && setSelected(name)}
          >
            <SelectTrigger size="sm" aria-label="选择 API 资源">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {resources.map((r) => (
                <SelectItem key={r.name} value={r.name}>
                  {r.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="dyr-api-body">
          {base ? (
            <ServiceAddress kind={project.kind} url={base} />
          ) : (
            !hasOlderDeployment(project) && (
              <p className="dyr-caption">
                请在「部署」页发布内网地址，再访问 /openapi.json 或测试 GET。
              </p>
            )
          )}
          {resource.description && <h3>{resource.description}</h3>}
          <div className="dyr-endpoints">
            <span>GET · POST</span>
            <div>
              {base ? (
                <a href={endpoint} target="_blank" rel="noopener noreferrer">
                  {endpoint}
                </a>
              ) : (
                <code>{path}</code>
              )}
              <CopyValue text={base ? endpoint : path} label="资源地址" />
            </div>
            <span>GET · PUT · PATCH · DELETE</span>
            <code>{path + "/{id}"}</code>
            {checkout && (
              <>
                <span>POST · 结算</span>
                <code>/api/checkout</code>
              </>
            )}
          </div>
          <p className="dyr-caption">
            {fullstack
              ? "页面与接口使用同一内网地址。网页可直接写入，请仅使用演示数据。接口详情见 /openapi.json。"
              : "内网可直接读取。列表支持 limit（1–100）、offset 和按字段精确筛选。写入、更新和删除需要 Bearer 令牌。演示数据仅保存在内存中，重启后恢复为样例。"}
          </p>
          {base && (
            <TestGet
              key={resource.name}
              id={project.id}
              resource={resource.name}
              busy={busy}
            />
          )}
          {base && !fullstack && project.apiToken && (
            <WriteToken token={project.apiToken} />
          )}
        </div>
      </div>
      <h3>字段</h3>
      <div className="dyr-table">
        <table>
          <thead>
            <tr>
              <th>名称</th>
              <th>类型</th>
              <th>写入要求</th>
              <th>说明</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>id</td>
              <td>integer</td>
              <td>自动生成</td>
              <td>记录编号</td>
            </tr>
            {resource.fields.map((field) => (
              <tr key={field.name}>
                <td>{field.name}</td>
                <td>{field.type}</td>
                <td>{field.required ? "必填" : "可选"}</td>
                <td>{field.description || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Example
        title={fullstack ? "请求示例 · 同源网页" : "请求示例 · 写入时替换令牌"}
        value={example}
      />
    </div>
  )
}

function Plan({ plan }: Pick<Result, "plan">) {
  return (
    <article className="dyr-plan">
      <h3>架构与数据流</h3>
      <p>{plan.architecture}</p>
      {(
        [
          ["组装步骤", plan.steps],
          ["接口约定", plan.interfaces],
          ["验收测试", plan.tests],
          ["风险与限制", plan.risks],
        ] as const
      ).map(
        ([name, list]) =>
          list.length > 0 && (
            <section key={name}>
              <h3>{name}</h3>
              <ol>
                {list.map((text, i) => (
                  <li key={i}>{text}</li>
                ))}
              </ol>
            </section>
          )
      )}
    </article>
  )
}

function Source({ files }: Pick<Result, "files">) {
  const [path, setPath] = useState("")
  const current = files.find((f) => f.path === path) ?? files[0]
  if (!current)
    return (
      <p className="dyr-caption">
        本次未生成独立源码，可下载 ZIP 查看项目文件。
      </p>
    )
  return (
    <>
      <p className="dyr-caption">
        共 {files.length} 个工程文件，由 Agent
        生成，未经自动执行测试。请审阅后再运行。
      </p>
      <div className="dyr-code">
        <nav aria-label="工程文件">
          {files.map((file) => (
            <button
              key={file.path}
              type="button"
              aria-current={current === file ? "true" : undefined}
              onClick={() => setPath(file.path)}
            >
              <Icon icon={File01Icon} size={15} />
              {file.path}
            </button>
          ))}
        </nav>
        <CodeBlock key={current.path}>
          <CodeBlockHeader>
            <CodeBlockTitle title={current.path}>{current.path}</CodeBlockTitle>
            <CodeBlockActions>
              <CodeBlockCopyButton value={current.content} />
            </CodeBlockActions>
          </CodeBlockHeader>
          <CodeBlockContent>
            <code>{current.content}</code>
          </CodeBlockContent>
        </CodeBlock>
      </div>
    </>
  )
}

function useLiveDeployment(expiresAt?: string) {
  const [now, setNow] = useState(() => Date.now())
  const expiry = expiresAt ? Date.parse(expiresAt) : 0
  useEffect(() => {
    if (!(expiry > now)) return
    const timer = window.setTimeout(
      () => setNow(Date.now()),
      expiry - Date.now()
    )
    return () => window.clearTimeout(timer)
  }, [expiry, now])
  return expiry > now
}

function Deploy({ project, hosts, run, busy, live }: Props & { live: boolean }) {
  const { deployment, resources } = project
  const outdated = hasOlderDeployment(project)
  const api = project.kind === "api"
  const fullstack = project.kind === "fullstack"
  const base = live && serviceOrigin(deployment?.url)
  const [host, setHost] = useState("auto")
  const [confirmRemoval, setConfirmRemoval] = useState(false)
  const verified = deployment?.verified && deployment.digest === project.digest
  const targets = ["auto", ...hosts]
  if (!hosts.length || (deployment && !hosts.includes(deployment.host))) {
    return (
      <p className="dyr-note" role="status">
        {deployment
          ? "原部署主机不在当前配置中。请恢复主机配置后再管理服务。"
          : "尚未配置部署主机。请先配置服务器并刷新页面。"}
      </p>
    )
  }

  return (
    <div className="dyr-deploy">
      <div className="dyr-panel">
        <div className="dyr-access">
          <p>仅供公司内网访问，停止或到期后地址失效。请勿放入敏感数据。</p>
          {base && (
            <ServiceAddress
              kind={deployment?.kind ?? project.kind}
              url={base}
            />
          )}
          {live && deployment && !deployment.url && !outdated && (
            <div className="dyr-publish">
              <p>旧实例尚无内网地址。重新发布会短暂重启此实例。</p>
              <Button
                size="sm"
                disabled={busy || confirmRemoval}
                onClick={() => run("publish")}
              >
                发布内网地址
              </Button>
            </div>
          )}
        </div>
        {deployment ? (
          <>
            <div className="dyr-bar">
              <h3>
                <Icon icon={ServerStack01Icon} size={18} />
                {deployment.host}
              </h3>
              <div className="dyr-actions">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={busy || !live || outdated}
                  onClick={() => run("verify")}
                >
                  <Icon icon={RefreshIcon} />
                  验证部署
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={busy}
                  onClick={() => {
                    setConfirmRemoval(false)
                    run("stop")
                  }}
                >
                  {live ? "停止服务" : "清除到期记录"}
                </Button>
                <Button
                  variant="destructive"
                  size="sm"
                  disabled={busy}
                  onClick={() => setConfirmRemoval(true)}
                >
                  卸载服务
                </Button>
              </div>
            </div>
            {confirmRemoval && (
              <div className="dyr-note bg-destructive/5" role="alert">
                <strong>确认卸载「{project.title}」？</strong>
                <p>
                  将停止 {deployment.host}{" "}
                  上的实例，并删除以下目录及其中的部署文件和服务数据，无法撤销。项目历史和源码包会保留。
                </p>
                <code>/data/github-trending-diy/{project.id}/</code>
                <div className="dyr-actions mt-3">
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => setConfirmRemoval(false)}
                  >
                    取消
                  </Button>
                  <Button
                    size="sm"
                    variant="destructive"
                    disabled={busy}
                    onClick={() => {
                      setConfirmRemoval(false)
                      run("uninstall")
                    }}
                  >
                    确认卸载
                  </Button>
                </div>
              </div>
            )}
            <dl>
              <dt>服务校验</dt>
              <dd>
                {!live
                  ? "演示已到期。清除记录会保留部署文件，卸载会删除文件和服务数据。"
                  : outdated
                    ? "当前项目已有改动，重新部署后可验证。"
                    : verified
                      ? api
                        ? "远程 API 服务已通过校验"
                        : fullstack
                          ? "远程前后端服务已通过校验"
                          : "上次校验通过，预览与远程站点内容一致"
                      : "请验证远程实例状态及服务内容"}
              </dd>
              <dt>到期时间</dt>
              <dd>
                {new Date(deployment.expiresAt).toLocaleString("zh-CN", {
                  hour12: false,
                })}
                （本地时间）
              </dd>
              <dt>运行环境</dt>
              <dd>
                {deployment.runtime === "venv"
                  ? "独立 Python 虚拟环境"
                  : "Docker 容器"}
              </dd>
              <dt>实例</dt>
              <dd>{deployment.container}</dd>
              <dt>SHA-256</dt>
              <dd>{deployment.digest}</dd>
            </dl>
          </>
        ) : (
          <div className="dyr-bar">
            <Select
              value={host}
              onValueChange={(value) => value && setHost(value)}
              disabled={busy}
            >
              <SelectTrigger aria-label="部署主机">
                <Icon icon={ServerStack01Icon} />
                <SelectValue>{hostLabel(host)}</SelectValue>
              </SelectTrigger>
              <SelectContent>
                {targets.map((value) => (
                  <SelectItem value={value} key={value}>
                    {hostLabel(value)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <div className="dyr-actions">
              <Button
                size="sm"
                variant="outline"
                disabled={busy || !targets.includes(host)}
                onClick={() => run("probe", { host })}
              >
                评估资源
              </Button>
              <Button
                size="sm"
                disabled={busy || !targets.includes(host)}
                onClick={() => run("deploy", { host })}
              >
                <Icon icon={Rocket01Icon} />
                {api ? "部署 API" : fullstack ? "部署前后端" : "部署前端"}
              </Button>
            </div>
          </div>
        )}
        <div className="dyr-note">
          <p>
            自动择优取可用主机最高分。评分 = 50 × CPU 空闲率 + 30 × M / (M + 8)
            + 20 × D / (D + 40)，M 和 D 分别为可用内存和磁盘空间（GiB）。
          </p>
          <p>
            使用 Docker 或独立 Python 虚拟环境，运行 2 小时。
            {fullstack
              ? "网页与 API 共用内网地址，请仅使用演示数据。在同一主机重新部署同一构建可保留数据，升级时不会自动迁移，卸载会删除服务数据。"
              : api
                ? "演示数据仅保存在内存中，重启后恢复为样例。部署后可在接口页测试 GET 和获取写入令牌。"
                : "仅部署前端演示，其他源码随 ZIP 提供。"}
          </p>
          <code>/data/github-trending-diy/{project.id}/</code>
          <p>停止服务后保留部署文件，可在「远程服务」中查看和卸载。</p>
        </div>
      </div>
      {!!resources?.nodes.length && (
        <div className="dyr-resources">
          <h3>上次资源评估</h3>
          <div className="dyr-table">
            <table>
              <thead>
                <tr>
                  <th>主机</th>
                  <th>空闲 CPU</th>
                  <th>可用内存</th>
                  <th>可用磁盘</th>
                  <th>评分</th>
                </tr>
              </thead>
              <tbody>
                {resources.nodes.map((node) => (
                  <tr key={node.host}>
                    <td>
                      {node.host}
                      {node.runtime && (
                        <small>
                          {" "}
                          · {node.runtime === "venv" ? "venv" : "Docker"}
                        </small>
                      )}
                      {resources.host === node.host && node.available && (
                        <strong>已选</strong>
                      )}
                    </td>
                    {node.available && !node.error ? (
                      <>
                        <td>{node.cpuFree}%</td>
                        <td>{node.memoryGB} GiB</td>
                        <td>{node.diskGB} GiB</td>
                        <td>{node.score}</td>
                      </>
                    ) : (
                      <td colSpan={4}>{node.error || "不可用"}</td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}

function ResultView({ project, hosts, busy, run }: Props) {
  const live = useLiveDeployment(project.deployment?.expiresAt)
  const outdated = live && hasOlderDeployment(project)
  const api = project.kind === "api"
  const fullstack = project.kind === "fullstack"
  const base = live && !outdated ? serviceOrigin(project.deployment?.url) : ""
  const [downloading, setDownloading] = useState(false)
  const [error, setError] = useState("")
  async function download() {
    setDownloading(true)
    setError("")
    try {
      const res = await fetchAsset(project.id, "bundle")
      const link = document.createElement("a")
      link.href = URL.createObjectURL(await res.blob())
      link.download = "project-diy-" + project.id + ".zip"
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(link.href), 30000)
    } catch (err) {
      setError(err instanceof Error ? err.message : "下载失败，请重试。")
    } finally {
      setDownloading(false)
    }
  }
  return (
    <section className="dyr" aria-label="组装结果">
      <div className="dyr-title">
        <h2>
          <Icon icon={Tick02Icon} size={21} strokeWidth={2.2} />
          {project.title}
        </h2>
        <div className="dyr-actions">
          {base && (
            <Button
              size="sm"
              variant="outline"
              nativeButton={false}
              render={
                <a href={base} target="_blank" rel="noopener noreferrer" />
              }
            >
              <Icon icon={api ? ServerStack01Icon : BrowserIcon} />
              {api ? "打开 API" : "打开网站"}
            </Button>
          )}
          <Button
            size="sm"
            variant="outline"
            disabled={busy || !!project.deployment}
            title={project.deployment ? "请先停止部署" : undefined}
            onClick={() => run("reset")}
          >
            <Icon icon={Edit02Icon} />
            调整选件
          </Button>
          <Button size="sm" disabled={busy || downloading} onClick={download}>
            <Icon icon={Download01Icon} />
            {downloading ? "正在下载…" : "下载 ZIP"}
          </Button>
        </div>
      </div>
      {error && (
        <p role="alert" className="text-destructive">
          {error}
        </p>
      )}
      {outdated && (
        <p role="status" className="dyr-unreachable">
          已部署服务运行的是修改前的代码，请在「部署」页停止服务并重新部署以更新。
        </p>
      )}
      {base && project.deployment?.reachable === false && (
        <p role="status" className="dyr-unreachable">
          本机暂时无法访问此地址，请确认公司内网连接。
        </p>
      )}
      <p className="dyr-overview">{project.plan.overview}</p>
      <Tabs defaultValue={api ? "api" : "preview"}>
        <TabsList variant="line" aria-label="项目视图">
          {!api && (
            <TabsTrigger value="preview">
              <Icon icon={BrowserIcon} />
              预览
            </TabsTrigger>
          )}
          {(api || fullstack) && (
            <TabsTrigger value="api">
              <Icon icon={ServerStack01Icon} />
              接口
            </TabsTrigger>
          )}
          <TabsTrigger value="plan">
            <Icon icon={Layers01Icon} />
            方案
          </TabsTrigger>
          <TabsTrigger value="files">
            <Icon icon={SourceCodeIcon} />
            源码
          </TabsTrigger>
          <TabsTrigger value="deploy">
            <Icon icon={Rocket01Icon} />
            部署{live && <i aria-label="已有部署" />}
          </TabsTrigger>
        </TabsList>
        {!api && (
          <TabsContent value="preview" keepMounted>
            <Preview
              project={project}
              busy={busy}
              live={live && !outdated && !fullstack}
            />
          </TabsContent>
        )}
        {(api || fullstack) && (
          <TabsContent value="api">
            <ApiDocs
              key={base + project.deployment?.expiresAt}
              project={project}
              busy={busy}
              base={base}
            />
          </TabsContent>
        )}
        <TabsContent value="plan">
          <Plan plan={project.plan} />
        </TabsContent>
        <TabsContent value="files" keepMounted>
          <Source files={project.files} />
        </TabsContent>
        <TabsContent value="deploy" keepMounted>
          <Deploy
            project={project}
            hosts={hosts}
            run={run}
            busy={busy}
            live={live}
          />
        </TabsContent>
      </Tabs>
    </section>
  )
}

export default function DIYResult(props: Props) {
  return <ResultView key={props.project.id + props.project.digest} {...props} />
}
