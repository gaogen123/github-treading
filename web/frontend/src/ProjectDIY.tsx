import { lazy, Suspense, useState, useEffect, useRef } from "react"
import { HugeiconsIcon as Icon } from "@hugeicons/react"
import {
  SparklesIcon,
  Add01Icon,
  ArrowRight01Icon,
  BlocksIcon,
  ChartLineData01Icon,
  File01Icon,
  Tick02Icon,
  SourceCodeIcon,
  Layers01Icon,
  RefreshIcon,
  GlobeIcon,
  ServerStack01Icon,
  AiChat02Icon,
  Cancel01Icon,
} from "@hugeicons/core-free-icons"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import {
  Sheet,
  SheetContent,
  SheetTitle,
  SheetDescription,
  SheetHeader,
} from "@/components/ui/sheet"
import { publicLink, type Settings } from "./agent-client"
import {
  initialSettings,
  ModelSettings,
  speedNames,
  useModelCatalog,
  type ModelCatalog,
} from "./ModelSettings"
import DIYResult, { type Result } from "./DIYResult"
import DIYServices from "./DIYServices"
import {
  chosenFeatures,
  isMatch,
  planNotes,
  suggestions,
  type FeatureChoices,
  type SuggestedFeature,
} from "./diy-selection"
import "./diy.css"

const TrendingAgent = lazy(() => import("./TrendingAgent"))

const sourceLabels = { knowledge: "知识库", wiki: "Wiki", graph: "关系图谱" }
const kindLabels: Record<string, string> = {
  fullstack: "前后端",
  api: "纯后端 API",
  web: "Web",
  auto: "自动识别类型",
}
type Research = {
  checked: number
  wiki: number
  graph: number
  calls: string[]
  mode: "agent" | "fallback"
  note?: string
}
type Option = {
  origin?: "archive" | "knowledge" | "web" | "library"
  id: string
  mode: "reference" | "dependency" | "custom"
  component: string
  repo: string
  url: string
  license: string
  stars?: number
  language?: string
  reason: string
  integration: string
  evidence: { url: string; text: string; section?: string }[]
  suggestedFeatures?: SuggestedFeature[]
  researchSources?: {
    kind: keyof typeof sourceLabels
    title: string
    url: string
    excerpt: string
  }[]
}
type Module = {
  suggested?: boolean
  suggestionReason?: string
  research?: Research
  breakdown?: {
    repo: string
    url: string
    component: string
    role: string
    interface: string
    dependencies: string
    fit: string
  }[]
  recommendation?: { optionId: string; reason: string; tradeoff: string }
  additional?: { checked: number; added: number }
  id: string
  name: string
  goal: string
  features: string[]
  stack: string[]
  options: Option[]
}
type Row = {
  id: string
  title: string
  updatedAt: string
  status: "draft" | "ready" | "built"
}
type Strategy = {
  id: string
  title: string
  advantage?: string
  limitation?: string
  design: string
  cost: string
  stack: string[]
  choices: Record<string, string>
}
type Project = Result &
  Row & {
    revision: number
    parentId?: string
    version?: number
    changes?: string[]
    brief: string
    model: string
    effort: string
    speed?: Settings["speed"]
    online: boolean
    task: string
    progress: string
    error: string
    stack: string[]
    modules: Module[]
    moduleExpansion?: { added: number; checked: number }
    choices: Record<string, string>
    features?: FeatureChoices
    plans: Strategy[]
    strategy: string
  }
type Run = (action: string, params?: Record<string, unknown>) => void
const examples = [
  {
    icon: BlocksIcon,
    title: "拖拽任务看板",
    desc: "三列看板、拖拽排序与模糊搜索",
    brief:
      "做一个个人任务看板，支持卡片新增、删除，在待办、进行中、已完成三列之间拖拽，能按关键词模糊搜索。",
  },
  {
    icon: ChartLineData01Icon,
    title: "CSV 数据看板",
    desc: "导入表格，选择字段生成图表",
    brief:
      "做一个中文数据看板，可以上传 CSV 文件，预览、筛选明细，选择字段绘制折线图和柱状图，内置一组示例数据。",
  },
  {
    icon: File01Icon,
    title: "Markdown 笔记",
    desc: "双栏实时预览与全文搜索",
    brief:
      "做一个双栏 Markdown 笔记应用，可以创建、编辑多篇笔记，右侧实时预览，支持模糊搜索和日期排序。",
  },
]
const phase = { draft: "需求与研究", ready: "组件选型", built: "代码与部署" }
const mode = { reference: "参考实现", dependency: "直接接入", custom: "自研" }
const storageKey = "trending-diy-id"
const errText = (err: unknown) =>
  err instanceof Error ? err.message : "请求失败，请重试。"
async function api<T>(path: string, params?: Record<string, unknown>) {
  const r = await fetch("/api/diy/" + path, {
    method: params ? "POST" : "GET",
    headers: { "Content-Type": "application/json", "X-Trending-Agent": "1" },
    body: params ? JSON.stringify(params) : undefined,
    cache: "no-store",
  })
  const data = await r.json()
  if (!r.ok) throw new Error(data.error || "操作失败，请稍后重试。")
  return data as T
}
function Layers() {
  return (
    <div className="diy-symbol" aria-hidden>
      <svg width="164" height="104" viewBox="0 0 164 104" fill="none">
        <g stroke="currentColor" strokeDasharray="2 3" opacity=".45">
          <path d="M4 56H27L57 73M160 40H137L112 25M60 23L36 10H22M104 77l21 12h19" />
        </g>
        {[0, 1, 2].map((i) => (
          <g
            key={i}
            transform={"translate(0 " + (42 - i * 19) + ")"}
            strokeLinejoin="round"
            strokeWidth="1.3"
            stroke="currentColor"
          >
            <path
              d="M43 27L82 6L121 27V34L82 55L43 34Z"
              fill={["#9cdcc2", "#5dc29d", "#00976e"][i]}
            />
            <path
              d="M43 27L82 6L121 27L82 48Z"
              fill={["#d4f4e6", "#b7f2d9", "#ddfaeb"][i]}
            />
            <path d="M82 48V55M63 16L102 37M63 37L102 16" />
          </g>
        ))}
        <path fill="currentColor" d="M63 16L82 6L102 16L82 27Z" />
        <path
          d="M120 5v15m-7-7h14M33 66v10m-5-5h10"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
        />
      </svg>
    </div>
  )
}
function Composer({
  run,
  busy,
  initial,
  models,
}: {
  run: Run
  busy: boolean
  initial: string
  models: ModelCatalog
}) {
  const [brief, setBrief] = useState(initial)
  const [online, setOnline] = useState(true)
  const [kind, setKind] = useState("auto")
  const [choice, setChoice] = useState<Settings>()
  const settings =
    models.catalog && initialSettings(models.catalog, choice ?? {})
  const area = useRef<HTMLTextAreaElement>(null)
  function submit() {
    if (!busy && settings && brief.trim().length >= 3)
      run("start", {
        brief,
        kind,
        online,
        ...settings,
      })
  }
  return (
    <div className="diy-intro">
      <Layers />
      <h2>想搭一个什么项目？</h2>
      <p>
        Trending Agent
        按需求匹配成熟项目，拆解组件、接口和依赖，再根据项目已有能力推荐可选功能。
        <br />
        先看哪些组件可以直接接入、哪些适合参考，再决定是否让 Codex 编写代码。
      </p>
      <div className="diy-box">
        <Textarea
          ref={area}
          value={brief}
          maxLength={4000}
          onChange={(e) => setBrief(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) submit()
          }}
          aria-label="项目需求"
          placeholder="例如，做一个能拖拽任务、搜索卡片的团队看板…"
        />
        <div className="diy-line">
          <Button
            size="sm"
            variant="ghost"
            aria-pressed={online}
            title="优先检索知识库、Wiki 和关系图谱，可联网补充 GitHub 项目资料"
            onClick={() => setOnline(!online)}
          >
            <Icon icon={GlobeIcon} />
            {online ? "联网补充" : "仅知识库"}
          </Button>
          <select
            aria-label="应用类型"
            title="自动识别时，需要页面和业务数据读写的项目默认生成前后端"
            value={kind}
            onChange={(e) => setKind(e.target.value)}
          >
            <option value="auto">自动识别类型</option>
            <option value="fullstack">前后端</option>
            <option value="web">Web 页面</option>
            <option value="api">纯后端 API</option>
          </select>
          <div className="diy-settings" role="group" aria-label="项目模型设置">
            <ModelSettings
              models={models}
              settings={settings}
              configure={setChoice}
              disabled={busy}
            />
          </div>
          <Button
            className="diy-go"
            onClick={submit}
            disabled={busy || !settings || brief.trim().length < 3}
          >
            <Icon icon={SparklesIcon} />
            {busy ? "正在提交" : "搜索项目并推荐组件"}
          </Button>
        </div>
        {models.loadError && <small role="alert">{models.loadError}</small>}
        {settings && settings.speed !== "standard" && (
          <small role="status">
            {speedNames[settings.speed]}模式可能消耗更多 Codex 额度。
          </small>
        )}
      </div>
      <div className="diy-examples">
        {examples.map((ex) => (
          <button
            key={ex.title}
            onClick={() => {
              setBrief(ex.brief)
              area.current?.focus()
            }}
          >
            <Icon size={20} icon={ex.icon} />
            <b>{ex.title}</b>
            <span>{ex.desc}</span>
          </button>
        ))}
      </div>
    </div>
  )
}
function ResearchStats({ research }: { research: Research }) {
  const { mode, checked, wiki, graph, calls, note } = research
  return (
    <div className="diy-research">
      <div className="diy-line">
        <b>{mode === "agent" ? "Trending Agent" : "备用检索"}</b>
        <span>核对 {checked} 个候选仓库</span>
        <span>Wiki 命中 {wiki} 个项目</span>
        <span>图谱关联 {graph} 条</span>
      </div>
      {note && <div className="diy-research-note">{note}</div>}
      {calls.length > 0 && (
        <details>
          <summary>工具调用 · {calls.length} 次</summary>
          <div>{calls.join(" → ")}</div>
        </details>
      )}
    </div>
  )
}
function Evidence({ option }: { option: Option }) {
  const { evidence, researchSources = [] } = option
  if (!researchSources.length && !evidence.length) return null
  const labels = [...new Set(researchSources.map((s) => sourceLabels[s.kind]))]
  return (
    <details className="diy-evidence">
      <summary>
        来源证据 · {evidence.length + researchSources.length}
        {labels.length > 0 && " · " + labels.join(" / ")}
      </summary>
      {researchSources.map((s, i) => (
        <blockquote key={i}>
          <b>{sourceLabels[s.kind]}</b>{" "}
          {/^https:\/\//.test(s.url) ? (
            <a href={s.url} target="_blank" rel="noreferrer">
              {s.title || "查看来源"} ↗
            </a>
          ) : (
            s.title
          )}
          <div>{s.excerpt}</div>
        </blockquote>
      ))}
      {evidence.map((e, i) => (
        <blockquote key={i}>
          {e.text}{" "}
          {/^https:\/\//.test(e.url) && (
            <a href={e.url} target="_blank" rel="noreferrer">
              {e.section || "查看来源"} ↗
            </a>
          )}
        </blockquote>
      ))}
    </details>
  )
}
function ProjectBreakdown({ items }: { items: Module["breakdown"] }) {
  if (!items?.length) return null
  const projects = new Set(items.map((item) => item.repo.toLowerCase())).size
  return (
    <details className="diy-breakdown">
      <summary>
        目标项目拆解 · {projects} 个项目 · {items.length} 个组件
      </summary>
      <ul>
        {items.map((item, i) => {
          const url = publicLink(item.url)
          return (
            <li key={i}>
              <div className="diy-line">
                <strong>{item.component}</strong>
                {url ? (
                  <a href={url.href} target="_blank" rel="noreferrer">
                    {item.repo} ↗
                  </a>
                ) : (
                  item.repo
                )}
              </div>
              <dl>
                <dt>作用</dt>
                <dd>{item.role}</dd>
                <dt>接入接口</dt>
                <dd>{item.interface || "资料未说明"}</dd>
                <dt>依赖边界</dt>
                <dd>{item.dependencies || "资料未说明"}</dd>
                <dt>适配性</dt>
                <dd>{item.fit}</dd>
              </dl>
            </li>
          )
        })}
      </ul>
    </details>
  )
}
function OptionAdvice({
  option,
  recommendation,
}: {
  option: Option
  recommendation?: Module["recommendation"]
}) {
  if (
    !isMatch(option) ||
    !recommendation ||
    recommendation.optionId !== option.id
  )
    return <p>{option.reason}</p>
  return (
    <div className="diy-advice">
      <p>
        <b>推荐理由</b>
        {recommendation.reason || option.reason}
      </p>
      {recommendation.tradeoff && (
        <p>
          <b>取舍</b>
          {recommendation.tradeoff}
        </p>
      )}
    </div>
  )
}
function SelectionRecord({ project }: { project: Project }) {
  const selected = project.modules.flatMap((m) => {
    const option = m.options.find((o) => o.id === project.choices[m.id])
    return option && m.research ? [{ m, option, research: m.research }] : []
  })
  if (!selected.length) return null
  return (
    <details className="diy-record">
      <summary>组件选型记录 · {selected.length} 个模块</summary>
      {selected.map(({ m, option, research }) => (
        <section key={m.id}>
          <b>
            {m.name} · {option.component}
          </b>
          <ResearchStats research={research} />
          <ProjectBreakdown items={m.breakdown} />
          <OptionAdvice option={option} recommendation={m.recommendation} />
          <FeatureList
            option={option}
            selected={project.features?.[option.id] ?? []}
          />
          <Evidence option={option} />
        </section>
      ))}
    </details>
  )
}
function FeatureList({
  option,
  selected,
  toggle,
  busy,
}: {
  option: Option
  selected: string[]
  toggle?: (name: string) => void
  busy?: boolean
}) {
  const items = suggestions(option).filter(
    (f) => toggle || selected.includes(f.name)
  )
  if (!items.length) return null
  return (
    <div className="diy-features">
      <strong>
        {toggle ? "推荐扩展功能" : "已选扩展功能"} · {option.repo}
      </strong>
      {items.map((f) => (
        <div key={f.name}>
          <label>
            {toggle && (
              <input
                type="checkbox"
                disabled={busy}
                checked={selected.includes(f.name)}
                onChange={() => toggle(f.name)}
              />
            )}
            {f.name}
          </label>
          <p>{f.reason}</p>
          <details className="diy-evidence">
            <summary>查看项目依据</summary>
            <blockquote>
              {f.evidence}{" "}
              <a target="_blank" rel="noreferrer" href={f.url}>
                查看原文 ↗
              </a>
            </blockquote>
          </details>
        </div>
      ))}
    </div>
  )
}
function OptionCard({
  o,
  recommendation,
  checked,
  choose,
  busy,
  selected = [],
  toggle,
}: {
  o: Option
  recommendation?: Module["recommendation"]
  checked: boolean
  choose: () => void
  busy: boolean
  selected?: string[]
  toggle?: (name: string) => void
}) {
  return (
    <article className="diy-option" data-active={checked}>
      <button onClick={choose} disabled={busy} aria-pressed={checked}>
        <span className="diy-mark">
          {checked && <Icon size={15} icon={Tick02Icon} />}
        </span>
        <strong>
          {isMatch(o) && recommendation?.optionId === o.id && (
            <span className="diy-pick">
              <Icon size={14} icon={SparklesIcon} />
              推荐
            </span>
          )}
          {o.component}
        </strong>
        <span className="diy-chip">{mode[o.mode]}</span>
      </button>
      {o.repo && (
        <div className="diy-source">
          {o.origin && (
            <span className="diy-chip">
              {
                {
                  archive: "榜单知识库",
                  knowledge: "项目知识库",
                  web: "联网核实",
                  library: "预置依赖",
                }[o.origin]
              }
            </span>
          )}
          <a href={o.url} target="_blank" rel="noreferrer">
            {o.repo} ↗
          </a>{" "}
          {o.language} · {o.license}
          {o.stars != null ? " · ★ " + o.stars.toLocaleString() : ""}
        </div>
      )}
      <OptionAdvice option={o} recommendation={recommendation} />
      <p>{o.integration}</p>
      <Evidence option={o} />
      {checked && (
        <FeatureList
          option={o}
          selected={selected}
          toggle={toggle}
          busy={busy}
        />
      )}
    </article>
  )
}
function Parts({ p, run, busy }: { p: Project; run: Run; busy: boolean }) {
  const [current, setCurrent] = useState(0)
  const panel = useRef<HTMLElement>(null)
  const expanding = p.task === "expand-modules"
  const expansion = p.moduleExpansion
  const firstNew = expansion?.added ? p.modules.length - expansion.added : -1
  function openModule(index: number) {
    setCurrent(index)
    if (window.matchMedia("(max-width: 760px)").matches) {
      requestAnimationFrame(() =>
        panel.current?.scrollIntoView({ block: "start" })
      )
    }
  }
  const m = p.modules[current] || p.modules[0]
  const matched = m.options.filter(isMatch)
  const own = m.options.find((o) => o.mode === "custom")
  const recommended = matched.find((o) => o.id === m.recommendation?.optionId)
  const options = recommended
    ? [recommended, ...matched.filter((o) => o !== recommended)]
    : matched
  const unmatched = p.modules.filter((v) => !v.options.some(isMatch))
  const activePlan = p.plans.find((s) => s.id === p.strategy)
  const restore = activePlan?.choices[m.id] || options[0]?.id
  const count = Object.values(p.choices).filter(Boolean).length
  const features = chosenFeatures(p.modules, p.choices, p.features)
  const totalFeatures = Object.values(features).flat().length
  function choose(id: string) {
    const choices = { ...p.choices, [m.id]: id }
    run("choose", {
      choices,
      features: chosenFeatures(p.modules, choices, features),
    })
  }
  function toggle(id: string, name: string) {
    const current = features[id] ?? []
    const next = current.includes(name)
      ? current.filter((n) => n !== name)
      : [...current, name]
    const requested = { ...features, [id]: next }
    run("choose", {
      choices: p.choices,
      features: chosenFeatures(p.modules, p.choices, requested),
    })
  }
  return (
    <div className="diy-parts">
      <div className="diy-line">
        <h2>{p.title}</h2>
        <Button
          className="diy-go"
          disabled={busy || !count}
          onClick={() => run("assemble", { features })}
        >
          <Icon icon={SourceCodeIcon} />
          组装并编写代码 · {count} 个模块
          {totalFeatures ? ` + ${totalFeatures} 项扩展` : ""}
        </Button>
      </div>
      <p>{p.brief}</p>
      <div className="diy-stack">
        {p.stack.map((t, i) => (
          <span key={i} className="diy-chip">
            {t}
          </span>
        ))}
      </div>
      {p.plans.length > 0 && (
        <p className="diy-guidance">
          选择成熟项目组合后，可在组件下勾选扩展功能，或对 Trending Agent
          说“按所选方案做”。
        </p>
      )}
      {unmatched.length > 0 && (
        <div className="diy-gaps" role="status">
          <strong>暂未匹配到成熟项目</strong>
          {unmatched.map((v) => (
            <Button
              key={v.id}
              variant="outline"
              size="xs"
              onClick={() => openModule(p.modules.indexOf(v))}
            >
              {v.name}
            </Button>
          ))}
          <small>可进入模块继续查找，或手动选择自研。</small>
        </div>
      )}
      <div className="diy-strategies">
        {p.plans.map((s, i) => {
          const active = p.strategy === s.id
          const edited =
            active &&
            p.modules.some(
              (m) => (p.choices[m.id] || "") !== (s.choices[m.id] || "")
            )
          const parts = p.modules.flatMap((v) =>
            v.options.filter((o) => o.id === s.choices[v.id] && isMatch(o))
          )
          const repos = [...new Set(parts.map((o) => o.repo))]
          if (!parts.length) return null
          const notes = planNotes(s)
          return (
            <article key={s.id} data-active={active}>
              {i === 0 ? (
                <span className="diy-pick">
                  <Icon size={15} icon={SparklesIcon} />
                  首选组合
                </span>
              ) : (
                <span>备选 {i}</span>
              )}
              <strong>{s.title}</strong>
              <span className="diy-plan-sources">{repos.join(" · ")}</span>
              <dl>
                <dt>优点</dt>
                <dd>{notes.advantage}</dd>
                <dt>局限</dt>
                <dd>{notes.limitation}</dd>
              </dl>
              {(!!notes.details.length || !!s.stack.length) && (
                <details>
                  <summary>方案详情</summary>
                  {notes.details.map((text) => (
                    <p key={text}>{text}</p>
                  ))}
                  <small>{s.stack.join(" · ")}</small>
                </details>
              )}
              <b>
                覆盖 {parts.length}/{p.modules.length} 个模块 · {repos.length}{" "}
                个项目
              </b>
              <button
                disabled={busy}
                aria-pressed={active}
                aria-label={`${s.title} · ${edited ? "还原方案" : "选择此方案"}`}
                onClick={() =>
                  run("choose", {
                    strategy: s.id,
                    features: chosenFeatures(p.modules, s.choices, features),
                  })
                }
              >
                {edited
                  ? "已调整 · 点击还原"
                  : active
                    ? "✓ 已选方案"
                    : "选择此方案"}
              </button>
            </article>
          )
        })}
      </div>
      <div className="diy-grid">
        <aside>
          <div className="diy-module-heading">
            <b>需求模块 · {p.modules.length}</b>
            <Button
              variant="outline"
              size="xs"
              disabled={busy}
              aria-label="更多推荐需求模块"
              title="根据已匹配项目推荐更多需求模块"
              onClick={() => run("expand-modules")}
            >
              <Icon
                icon={expanding ? RefreshIcon : SparklesIcon}
                className={expanding ? "motion-safe:animate-spin" : ""}
              />
              {expanding ? "推荐中" : "更多推荐"}
            </Button>
          </div>
          {expanding ? (
            <small className="diy-module-status" role="status">
              {p.progress || "正在核对已匹配项目的功能…"}
            </small>
          ) : expansion && !p.error ? (
            <small className="diy-module-status" role="status">
              已核对 {expansion.checked} 个候选模块，
              {expansion.added ? (
                <>
                  新增 {expansion.added} 个可选模块。
                  {firstNew >= 0 && p.modules[firstNew]?.suggested && (
                    <button onClick={() => openModule(firstNew)}>
                      查看新增
                    </button>
                  )}
                </>
              ) : (
                "暂未找到更多有依据的模块。"
              )}
            </small>
          ) : null}
          {p.modules.map((v, i) => (
            <button
              key={v.id}
              aria-pressed={m.id === v.id}
              onClick={() => openModule(i)}
            >
              <span>{String(i + 1).padStart(2, "0")}</span>
              <div>
                <strong>{v.name}</strong>
                {v.suggested && <span className="diy-module-tag">推荐</span>}
                <small>
                  {v.options.find((o) => o.id === p.choices[v.id])?.component ||
                    (v.options.some(isMatch) ? "未选用" : "待匹配")}
                  {features[p.choices[v.id]]?.length
                    ? ` · ${features[p.choices[v.id]].length} 项扩展`
                    : ""}
                </small>
              </div>
              <Icon icon={ArrowRight01Icon} size={15} />
            </button>
          ))}
        </aside>
        <section key={m.id} ref={panel}>
          <div className="diy-line">
            <h3>{m.name}</h3>
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              aria-label={options.length ? "更多推荐组件" : "继续查找组件"}
              onClick={() => run("expand", { moduleId: m.id })}
            >
              <Icon icon={SparklesIcon} />
              {options.length ? "更多推荐" : "继续查找"}
            </Button>
            {(p.choices[m.id] || restore) && (
              <Button
                variant="ghost"
                size="sm"
                disabled={busy}
                onClick={() => choose(p.choices[m.id] ? "" : restore)}
              >
                {p.choices[m.id]
                  ? "跳过此模块"
                  : m.suggested
                    ? "选用此模块"
                    : "恢复选用"}
              </Button>
            )}
          </div>
          <p>{m.goal}</p>
          {m.suggested && (
            <div className="diy-advice diy-module-reason">
              {m.suggestionReason && (
                <p>
                  <b>推荐理由</b>
                  {m.suggestionReason}
                </p>
              )}
              {!!matched.length && (
                <p>
                  <b>匹配项目</b>
                  {[...new Set(matched.map((o) => o.repo))].join(" · ")}
                </p>
              )}
            </div>
          )}
          {!!m.features.length && <p>需求拆解 · {m.features.join(" · ")}</p>}
          {m.research && <ResearchStats research={m.research} />}
          <ProjectBreakdown items={m.breakdown} />
          {m.additional && (
            <small role="status">
              本次核对 {m.additional.checked} 个候选，
              {m.additional.added
                ? "新增 " + m.additional.added + " 个参考项目，已保留当前选件。"
                : "暂无更多有充分证据的推荐。"}
            </small>
          )}
          {options.map((o) => (
            <OptionCard
              key={o.id}
              o={o}
              recommendation={m.recommendation}
              checked={o.id === p.choices[m.id]}
              busy={busy}
              choose={() => choose(o.id)}
              selected={features[o.id]}
              toggle={(name) => toggle(o.id, name)}
            />
          ))}
          {options.length > 0 && (
            <small>
              直接接入会打包所选依赖。参考实现只借鉴功能设计，代码由 Codex
              重新编写。
            </small>
          )}
          {own && (
            <div className="diy-manual">
              <Button
                variant={p.choices[m.id] === own.id ? "secondary" : "outline"}
                size="sm"
                disabled={busy}
                aria-pressed={p.choices[m.id] === own.id}
                onClick={() => choose(p.choices[m.id] === own.id ? "" : own.id)}
              >
                {p.choices[m.id] === own.id
                  ? "✓ 已选自研 · 点击取消"
                  : "手动选择自研"}
              </Button>
              <small>由 Codex 独立实现此模块。</small>
            </div>
          )}
        </section>
      </div>
    </div>
  )
}

function DIYAssistant({
  p,
  busy,
  close,
  refresh,
  models,
  configure,
}: {
  p: Project
  busy: boolean
  close: () => void
  refresh: (id: string) => void
  models: ModelCatalog
  configure: (next: Settings) => void
}) {
  return (
    <aside
      className="diy-assistant"
      aria-label="项目助手"
      onKeyDown={(e) => {
        if (e.key === "Escape" && !e.defaultPrevented) close()
      }}
    >
      <div className="diy-assistant-head">
        <Icon icon={AiChat02Icon} size={22} />
        <div>
          <b>Trending Agent</b>
          <small title={p.title}>{p.title}</small>
        </div>
        <Button
          size="icon-sm"
          aria-label="收起项目助手"
          variant="ghost"
          onClick={close}
        >
          <Icon icon={Cancel01Icon} />
        </Button>
      </div>
      {p.task === "improve" && (
        <div className="diy-wait" role="status">
          <Icon icon={RefreshIcon} className="animate-spin" size={16} />
          {p.progress}
        </div>
      )}
      {p.error && (
        <div className="diy-alert" role="alert">
          {p.error}
        </div>
      )}
      <div className="diy-assistant-body">
        <Suspense fallback={<div className="diy-wait">正在加载对话…</div>}>
          <TrendingAgent
            diy={{
              id: p.id,
              title: p.title,
              refresh,
              busy,
              models,
              settings: p,
              configure,
            }}
          />
        </Suspense>
      </div>
    </aside>
  )
}

export default function ProjectDIY() {
  const [p, setProject] = useState<Project | null>(null)
  const models = useModelCatalog()
  const settings =
    models.catalog && p ? initialSettings(models.catalog, p) : undefined
  const unavailable =
    p &&
    settings &&
    ((p.model && p.model !== settings.model) ||
      (p.effort && p.effort !== settings.effort) ||
      (p.speed && p.speed !== settings.speed))
  const [rows, setRows] = useState<Row[]>([])
  const [hosts, setHosts] = useState<string[]>([])
  const [open, setOpen] = useState(false)
  const [services, setServices] = useState(false)
  const [assistant, setAssistant] = useState(
    () => window.matchMedia("(min-width: 1430px)").matches
  )
  const [loadedAssist, setLoadedAssist] = useState(assistant)
  const [pending, setPending] = useState(false)
  const [problem, setProblem] = useState("")
  const [initial, setInitial] = useState("")
  const [restore, setRestore] = useState(
    () => sessionStorage.getItem(storageKey) || ""
  )
  const request = useRef(0)
  const busy = pending || !!p?.task
  const canAssist = p && p.status !== "draft"
  const visible = Boolean(canAssist && assistant)
  const id = p?.id,
    task = p?.task
  useEffect(() => {
    let active = true
    api<{ projects: Row[]; hosts: string[] }>("list")
      .then((x) => {
        if (active) {
          setRows(x.projects)
          setHosts(x.hosts ?? [])
        }
      })
      .catch((e) => {
        if (active) setProblem(errText(e))
      })
    return () => {
      active = false
    }
  }, [id, task, open, services])
  useEffect(() => {
    const key = restore || (task ? id : "")
    if (!key) return
    let active = true,
      timer = 0
    async function refresh() {
      try {
        const next = await api<Project>(
          "get?id=" + encodeURIComponent(key || "")
        )
        if (!active) return
        setRestore("")
        setProject(next)
        setProblem("")
        if (task && next.task === task) timer = window.setTimeout(refresh, 1900)
      } catch (e) {
        if (active) {
          setProblem(errText(e))
          setRestore("")
          if (task) timer = window.setTimeout(refresh, 4500)
        }
      }
    }
    timer = window.setTimeout(refresh, restore ? 0 : 1300)
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [restore, task, id])
  function show(key = "", text = "") {
    request.current++
    setOpen(false)
    setServices(false)
    setRestore(key)
    setInitial(text)
    setProject(null)
    setProblem("")
    setPending(false)
    sessionStorage.setItem(storageKey, key)
  }
  async function run(action: string, params?: Record<string, unknown>) {
    const seq = ++request.current
    setProblem("")
    setPending(true)
    try {
      const next = await api<Project>(action, {
        id: p?.id,
        revision: p?.revision,
        ...params,
      })
      if (request.current === seq) {
        sessionStorage.setItem(storageKey, next.id)
        setProject(next)
      }
    } catch (e) {
      if (request.current === seq) {
        setProblem(errText(e))
      }
    } finally {
      if (request.current === seq) setPending(false)
    }
  }
  function configure(next: Settings) {
    if (!busy) void run("configure", next)
  }
  function history(items: Row[]) {
    return items.map((row) => (
      <button key={row.id} onClick={() => show(row.id)} className="diy-history">
        <Icon icon={BlocksIcon} size={16} />
        <strong>{row.title}</strong>
        <span>{phase[row.status]}</span>
        <time>{new Date(row.updatedAt).toLocaleDateString("zh-CN")}</time>
      </button>
    ))
  }
  return (
    <div className="diy" data-assist={visible}>
      <div className="diy-line diy-heading">
        <h1>项目 DIY</h1>
        {canAssist && (
          <Button
            size="sm"
            aria-expanded={visible}
            variant={visible ? "secondary" : "default"}
            onClick={() => {
              setLoadedAssist(true)
              setAssistant(!assistant)
            }}
          >
            <Icon icon={AiChat02Icon} />
            Trending Agent
          </Button>
        )}
        <Button size="sm" variant="outline" onClick={() => setServices(true)}>
          <Icon icon={ServerStack01Icon} />
          远程服务
        </Button>
        <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
          <Icon icon={Layers01Icon} />
          项目历史
        </Button>
        {p?.status === "built" && (
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => run("fork")}
          >
            试其他方案
          </Button>
        )}
        {p && (
          <Button size="sm" variant="outline" onClick={() => show()}>
            <Icon icon={Add01Icon} />
            新建
          </Button>
        )}
      </div>
      <DIYServices
        hosts={hosts}
        open={services}
        onOpenChange={setServices}
        onProject={(key) => show(key)}
        onChange={(key) => {
          if (key === id) setRestore(key)
        }}
      />
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent className="diy-drawer">
          <SheetHeader>
            <SheetTitle>项目历史</SheetTitle>
            <SheetDescription>
              已保存 {rows.length} 个项目，可随时继续组装或预览。
            </SheetDescription>
          </SheetHeader>
          <div>{history(rows)}</div>
        </SheetContent>
      </Sheet>
      <div className="diy-layout">
        <div className="diy-main">
          {(problem || p?.error) && (
            <div className="diy-alert" role="alert">
              {problem || p?.error}
              {problem && p && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setRestore(p.id)}
                >
                  刷新
                </Button>
              )}
            </div>
          )}
          {restore && !p ? (
            <div className="diy-wait">读取项目中…</div>
          ) : !p ? (
            <>
              <Composer
                initial={initial}
                busy={busy}
                run={run}
                models={models}
              />
              {rows.length > 0 && (
                <div className="diy-recent">
                  <b>最近项目</b>
                  {history(rows.slice(0, 3))}
                </div>
              )}
            </>
          ) : (
            <>
              <div className="diy-steps">
                {Object.entries(phase).map(([k, label], i) => (
                  <span
                    key={k}
                    data-active={
                      (task === "assemble" ? "built" : p.status) === k
                    }
                  >
                    {i + 1} · {label}
                  </span>
                ))}
                <div
                  className="diy-settings"
                  role="group"
                  aria-label="项目模型设置"
                >
                  <small>{kindLabels[p.kind ?? "web"]}</small>
                  <ModelSettings
                    models={models}
                    settings={settings}
                    configure={configure}
                    disabled={busy}
                  />
                  <small>{p.online ? "联网补充" : "仅知识库"}</small>
                </div>
                {models.loadError ? (
                  <small role="alert">
                    {p.model} · {models.loadError}
                  </small>
                ) : task ? (
                  <small role="status">
                    任务完成后可切换模型、推理强度和速度。
                  </small>
                ) : unavailable && settings ? (
                  <small role="status">
                    之前的模型设置已不可用。
                    <Button
                      size="xs"
                      variant="outline"
                      disabled={busy}
                      onClick={() => configure(settings)}
                    >
                      保存当前设置
                    </Button>
                  </small>
                ) : (
                  settings &&
                  settings.speed !== "standard" && (
                    <small role="status">
                      {speedNames[settings.speed]}模式可能消耗更多 Codex 额度。
                    </small>
                  )
                )}
              </div>
              {p.parentId && (
                <div className="diy-parent">
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => show(p.parentId)}
                  >
                    查看上一版
                  </Button>
                  <details>
                    <summary>第 {p.version} 版 · 本次改动</summary>
                    <p>{p.changes?.at(-1)}</p>
                  </details>
                </div>
              )}
              {task && (
                <div className="diy-wait" role="status">
                  <Icon icon={RefreshIcon} className="animate-spin" size={17} />
                  {p.progress}
                  {[
                    "analyse",
                    "assemble",
                    "expand",
                    "expand-modules",
                    "improve",
                  ].includes(task) && (
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={pending}
                      onClick={() => run("cancel")}
                    >
                      取消
                    </Button>
                  )}
                </div>
              )}
              {p.status === "draft" ? (
                <div className="diy-draft">
                  <Layers />
                  <h2>{p.title}</h2>
                  <p>{p.brief}</p>
                  {p.modules.length > 0 && (
                    <ol className="diy-study">
                      {p.modules.map((m) => (
                        <li key={m.id}>
                          <b>{m.name}</b>
                          {m.research && (
                            <ResearchStats research={m.research} />
                          )}
                          <ProjectBreakdown items={m.breakdown} />
                        </li>
                      ))}
                    </ol>
                  )}
                  <div>
                    {busy ? (
                      <small>可以离开页面，稍后从项目历史继续。</small>
                    ) : (
                      <>
                        <Button
                          onClick={() => show("", p.brief)}
                          variant="outline"
                        >
                          修改需求
                        </Button>{" "}
                        <Button onClick={() => run("analyse")}>重新拆解</Button>
                      </>
                    )}
                  </div>
                </div>
              ) : p.status === "ready" ? (
                p.task === "assemble" && p.parentId ? (
                  <div className="diy-draft">
                    <Layers />
                    <h2>{p.title}</h2>
                    <p>生成完成后可直接预览，也可以稍后从项目历史打开。</p>
                  </div>
                ) : (
                  <Parts key={p.id} p={p} run={run} busy={busy} />
                )
              ) : (
                <>
                  <SelectionRecord project={p} />
                  <DIYResult
                    key={p.id}
                    project={p}
                    hosts={hosts}
                    run={run}
                    busy={busy}
                  />
                </>
              )}
            </>
          )}
        </div>
        {canAssist && loadedAssist && (
          <div className="diy-side" hidden={!visible}>
            <button
              aria-label="关闭侧栏"
              className="diy-scrim"
              onClick={() => setAssistant(false)}
            />
            <DIYAssistant
              key={p.id}
              p={p}
              models={models}
              configure={configure}
              busy={busy}
              close={() => setAssistant(false)}
              refresh={setRestore}
            />
          </div>
        )}
      </div>
    </div>
  )
}
