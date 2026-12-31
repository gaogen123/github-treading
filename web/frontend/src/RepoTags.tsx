import { useState } from "react"
import { HugeiconsIcon as Icon } from "@hugeicons/react"
import {
  AiMagicIcon,
  ArrowUpRight01Icon,
  ArrowDown01Icon,
  Link01Icon,
  PencilEdit02Icon,
  Tag01Icon,
  Tick02Icon,
} from "@hugeicons/core-free-icons"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  Popover,
  PopoverContent,
  PopoverDescription,
  PopoverHeader,
  PopoverTitle,
  PopoverTrigger,
} from "@/components/ui/popover"
import { Spinner } from "@/components/ui/spinner"
import { useTags, type TagAssignment } from "./tags"
import "./repo-tags.css"

const limit = 8
const efforts: Record<string, string> = {
  low: "低",
  medium: "中",
  high: "高",
  xhigh: "超高",
}

function safeLink(url: string) {
  try {
    if (/^\/api\/snapshot\?date=\d{4}-\d{2}-\d{2}$/.test(url))
      return new URL(url, window.location.origin)
    const link = new URL(url)
    if (link.protocol === "https:" && !link.username && !link.password)
      return link
  } catch {
    // A source may be a local archive record without an external link.
  }
}

function Confidence({ value }: { value?: number }) {
  if (value == null) return null
  return <span className="tag-confidence">置信度 {value}%</span>
}

function Evidence({ data }: { data: TagAssignment }) {
  const { sources = [], unavailable = [], model, effort, updatedAt } = data
  const date = updatedAt ? new Date(updatedAt) : null
  const details = [
    model,
    effort && `推理强度${efforts[effort] || effort}`,
    date && !Number.isNaN(date.valueOf()) && date.toLocaleDateString("zh-CN"),
  ].filter(Boolean)
  return (
    <div className="tag-evidence">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-medium">识别理由</span>
        <Confidence value={data.confidence} />
      </div>
      <p className="text-[var(--ink)]">
        {data.reason || "本次识别未提供理由。"}
      </p>
      <div className="mt-1 font-medium">标签来源</div>
      <ul className="flex flex-col gap-1">
        {sources.map(({ label, url }, i) => {
          const link = safeLink(url)
          return (
            <li key={i}>
              {link ? (
                <a
                  href={link.href}
                  target="_blank"
                  rel="noopener noreferrer"
                  title={link.href}
                >
                  <Icon icon={Link01Icon} size={13} aria-hidden />
                  <span className="truncate">{label}</span>
                  <span className="truncate text-xs text-muted-foreground">
                    {link.hostname}
                  </span>
                  <Icon icon={ArrowUpRight01Icon} size={13} aria-hidden />
                </a>
              ) : (
                <span className="text-[var(--ink)]">{label}</span>
              )}
            </li>
          )
        })}
        {!sources.length && (
          <li className="text-muted-foreground">本次没有可用的来源记录。</li>
        )}
      </ul>
      {unavailable.length > 0 && (
        <details className="text-xs leading-5 text-muted-foreground">
          <summary className="cursor-pointer text-[var(--gold)]">
            未获取的资料（{unavailable.length}）
          </summary>
          <ul className="list-disc pl-5">
            {unavailable.map((note, i) => (
              <li key={i}>{note}</li>
            ))}
          </ul>
        </details>
      )}
      <div className="mt-1 border-t pt-2 text-xs leading-5 text-muted-foreground">
        {details.length > 0 && <p>{details.join(" · ")}</p>}
        {data.confidence != null && (
          <p>置信度由 Codex 对整组标签自评，不能当作准确率。</p>
        )}
      </div>
    </div>
  )
}

function Attribution({
  data,
  repo,
  inList,
}: {
  data: TagAssignment
  repo: string
  inList: boolean
}) {
  if (
    data.manual ||
    (data.confidence == null && !data.reason && !data.sources?.length)
  ) {
    return (
      <span className="text-xs text-muted-foreground">
        {data.manual ? "手动标注" : "旧版识别 · 暂无依据"}
      </span>
    )
  }
  if (!inList) return <Evidence data={data} />
  return (
    <Popover>
      <PopoverTrigger
        render={
          <Button
            type="button"
            variant="ghost"
            size="xs"
            className="tag-evidence-trigger"
          />
        }
        aria-label={`查看 ${repo} 的识别理由与标签来源${data.confidence == null ? "" : `，置信度 ${data.confidence}%`}`}
        title={data.reason}
      >
        <Confidence value={data.confidence} />
        <span>
          理由与来源{data.sources?.length ? ` (${data.sources.length})` : ""}
        </span>
        <Icon icon={ArrowDown01Icon} aria-hidden />
      </PopoverTrigger>
      <PopoverContent align="end" className="tag-evidence-popover">
        <PopoverHeader>
          <PopoverTitle className="flex items-center gap-2">
            <Icon
              icon={AiMagicIcon}
              size={16}
              className="text-[var(--action)]"
            />
            Codex 识别依据
          </PopoverTitle>
          <PopoverDescription className="truncate text-xs" title={repo}>
            {repo}
          </PopoverDescription>
        </PopoverHeader>
        <Evidence data={data} />
      </PopoverContent>
    </Popover>
  )
}

export function RepoTags({
  repo,
  editable = false,
  inList = false,
}: {
  repo: string
  editable?: boolean
  inList?: boolean
}) {
  const { assignments } = useTags()
  const assignment = assignments[repo.toLowerCase()]
  const labels = assignment?.tags ?? []
  if (!editable && !labels.length) return null
  const chips = (
    <span
      className={editable ? "repo-tags-editable" : "repo-tags-compact"}
      title={editable ? undefined : labels.join("、")}
      onClick={editable ? (e) => e.stopPropagation() : undefined}
    >
      {(editable ? labels : labels.slice(0, 1)).map((name) => (
        <Badge
          key={name}
          variant="secondary"
          className="repo-tag-chip"
          title={editable ? name : undefined}
        >
          <span className="truncate">{name}</span>
        </Badge>
      ))}
      {!editable && labels.length > 1 && (
        <span className="shrink-0 text-xs text-muted-foreground">
          +{labels.length - 1}
        </span>
      )}
      {editable && <TagEditor key={repo} repo={repo} />}
    </span>
  )
  if (!editable) return chips
  return (
    <div className="repo-tag-group">
      {chips}
      {assignment && (
        <Attribution data={assignment} repo={repo} inList={inList} />
      )}
    </div>
  )
}

function TagEditor({ repo }: { repo: string }) {
  const { tags, assignments, job, loading, error, mutate } = useTags()
  const current = assignments[repo.toLowerCase()]
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState<string[]>([])
  const [query, setQuery] = useState("")
  const [confirm, setConfirm] = useState(false)
  const [saving, setSaving] = useState(false)
  const [failure, setFailure] = useState("")
  const mine = job.repo?.toLowerCase() === repo.toLowerCase()
  const identifying = mine && job.running
  const filtered = tags.filter((name) =>
    name.toLowerCase().includes(query.trim().toLowerCase())
  )
  const source = current?.manual
    ? "手动标注"
    : current
      ? current.tags.length
        ? "Codex 识别"
        : "Codex 未匹配到标签"
      : "尚未标注"

  function changeOpen(next: boolean) {
    if (saving) return
    if (next) {
      setDraft(current?.tags ?? [])
      setQuery("")
      setConfirm(false)
      setFailure("")
    }
    setOpen(next)
  }

  async function submit(action: "assign" | "start") {
    setSaving(true)
    setFailure("")
    try {
      await mutate(
        action === "assign" ? { action, repo, tags: draft } : { action, repo }
      )
      setOpen(false)
    } catch (e) {
      setFailure(e instanceof Error ? e.message : "操作失败，请重试。")
      setConfirm(false)
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <Popover open={open} onOpenChange={changeOpen}>
        <PopoverTrigger
          render={
            <Button
              type="button"
              variant="ghost"
              size="xs"
              className="text-muted-foreground"
              aria-label={`编辑 ${repo} 的标签`}
              title={`${source} · 编辑标签`}
              disabled={loading}
            />
          }
        >
          {identifying ? (
            <>
              <Spinner aria-hidden />
              识别中
            </>
          ) : (
            <>
              <Icon
                icon={current?.tags.length ? PencilEdit02Icon : Tag01Icon}
              />
              {!current?.tags.length && "添加标签"}
            </>
          )}
        </PopoverTrigger>
        <PopoverContent className="repo-tag-editor" align="end" sideOffset={6}>
          <PopoverHeader>
            <PopoverTitle className="flex items-center justify-between">
              编辑标签
              <span className="text-xs font-normal text-muted-foreground">
                {source}
              </span>
            </PopoverTitle>
            <PopoverDescription className="truncate text-xs" title={repo}>
              {repo}
            </PopoverDescription>
          </PopoverHeader>
          {confirm ? (
            <>
              <p>
                重新识别成功后，Codex 将替换手动标签，并恢复此项目的自动标注。
              </p>
              <div className="flex justify-end gap-2">
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={saving}
                  onClick={() => setConfirm(false)}
                >
                  取消
                </Button>
                <Button
                  size="sm"
                  disabled={saving || job.running}
                  onClick={() => submit("start")}
                >
                  确认重新识别
                </Button>
              </div>
            </>
          ) : (
            <>
              <Input
                type="search"
                aria-label="搜索标签"
                placeholder="搜索标签"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
              <div
                className="repo-tag-choices"
                role="group"
                aria-label="可选标签"
              >
                {filtered.map((name) => {
                  const active = draft.includes(name)
                  return (
                    <Button
                      type="button"
                      key={name}
                      title={name}
                      variant="outline"
                      size="sm"
                      aria-pressed={active}
                      disabled={saving || (!active && draft.length >= limit)}
                      onClick={() =>
                        setDraft(
                          active
                            ? draft.filter((tag) => tag !== name)
                            : [...draft, name]
                        )
                      }
                    >
                      {active && <Icon icon={Tick02Icon} />}
                      <span className="truncate">{name}</span>
                    </Button>
                  )
                })}
                {!filtered.length && (
                  <p className="text-xs text-muted-foreground">
                    {tags.length
                      ? "没有匹配的标签"
                      : "请先在标签管理中新建标签"}
                  </p>
                )}
              </div>
              <div className="flex items-center gap-1 text-xs text-muted-foreground">
                已选 {draft.length} / {limit}
                <Button
                  type="button"
                  variant="ghost"
                  size="xs"
                  disabled={saving || !draft.length}
                  onClick={() => setDraft([])}
                >
                  清空
                </Button>
              </div>
              <div className="flex items-center justify-between gap-1">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={saving || job.running}
                  onClick={() =>
                    current?.manual ? setConfirm(true) : submit("start")
                  }
                >
                  <Icon icon={AiMagicIcon} data-icon="inline-start" />
                  {identifying
                    ? "识别中"
                    : current
                      ? "Codex 重新识别"
                      : "Codex 识别"}
                </Button>
                <Button
                  type="button"
                  size="sm"
                  disabled={saving || identifying}
                  onClick={() => submit("assign")}
                >
                  保存
                </Button>
              </div>
              <p className="text-xs leading-5 text-muted-foreground">
                {job.running
                  ? "Codex 正在识别，请等待当前任务结束。"
                  : "保存后会保留手动标签。重新识别会联网搜索公开仓库名，将公开资料和标签名发送给 Codex，必要时新建标签。"}
              </p>
            </>
          )}
          {(failure || error) && (
            <p className="text-xs text-destructive" role="alert">
              {failure || error}
            </p>
          )}
        </PopoverContent>
      </Popover>
      {mine && !job.running && job.error && (
        <span
          role="alert"
          className="text-xs whitespace-normal text-destructive"
        >
          {job.error}
        </span>
      )}
    </>
  )
}
