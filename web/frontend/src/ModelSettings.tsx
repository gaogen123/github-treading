import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import {
  Select,
  SelectTrigger,
  SelectContent,
  SelectItem,
  SelectValue,
  SelectGroup,
  SelectLabel,
} from "@/components/ui/select"
import { getModels, type Catalog, type Settings } from "./agent-client"

export const effortNames: Record<string, string> = {
  none: "关闭",
  minimal: "极低",
  low: "低",
  medium: "中",
  high: "高",
  xhigh: "极高",
  max: "最大",
  ultra: "超高",
  persistent: "持续",
}
export const speedNames = { standard: "标准", fast: "快速", ultrafast: "极速" }
export function initialSettings(
  catalog: Catalog,
  saved: Partial<Settings>
): Settings {
  const model =
    catalog.models.find((m) => m.id === saved.model) ??
    catalog.models.find((m) => m.id === catalog.defaultModel) ??
    catalog.models[0]
  return {
    model: model.id,
    effort:
      saved.effort && model.efforts.includes(saved.effort)
        ? saved.effort
        : model.defaultEffort,
    speed:
      saved.model === model.id &&
      (saved.speed === "fast" || saved.speed === "ultrafast") &&
      model[saved.speed]
        ? saved.speed
        : "standard",
  }
}

function Setting({
  title,
  value,
  items,
  change,
  disabled,
}: {
  title: string
  value: string
  items: { label: string; value: string }[]
  change: (value: string) => void
  disabled: boolean
}) {
  return (
    <Select
      items={items}
      value={value}
      disabled={disabled}
      onValueChange={(v) => {
        if (v) change(v)
      }}
    >
      <SelectTrigger aria-label={title} title={title} size="sm">
        {title !== "Codex 模型" && (
          <span className="hidden text-muted-foreground sm:inline">
            {title === "推理强度" ? "推理" : title}
          </span>
        )}
        <SelectValue />
      </SelectTrigger>
      <SelectContent
        align="start"
        alignItemWithTrigger={false}
        className="w-auto min-w-40"
      >
        <SelectGroup>
          <SelectLabel>{title}</SelectLabel>
          {items.map((item) => (
            <SelectItem key={item.value} value={item.value}>
              {item.label}
            </SelectItem>
          ))}
        </SelectGroup>
      </SelectContent>
    </Select>
  )
}

export type ModelCatalog = {
  catalog?: Catalog
  loadError: string
  retry: () => void
}

// The project and its chat share one catalog and a single retry operation.
export function useModelCatalog(inherited?: ModelCatalog): ModelCatalog {
  const [catalog, setCatalog] = useState<Catalog>()
  const [loadError, setLoadError] = useState("")
  const [version, reload] = useState(0)
  const shared = !!inherited
  useEffect(() => {
    if (shared) return
    const controller = new AbortController()
    getModels(controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return
        setCatalog(result)
      })
      .catch((err) => {
        if (!controller.signal.aborted)
          setLoadError(
            err instanceof TypeError ? "无法连接 Codex" : err.message
          )
      })
    return () => controller.abort()
  }, [shared, version])
  return (
    inherited ?? {
      catalog,
      loadError,
      retry() {
        setLoadError("")
        reload((v) => v + 1)
      },
    }
  )
}

export function ModelSettings({
  models: { catalog, loadError, retry },
  settings,
  configure,
  disabled,
}: {
  models: ModelCatalog
  settings?: Settings
  configure: (next: Settings) => void
  disabled: boolean
}) {
  const current = catalog?.models.find((m) => m.id === settings?.model)
  return (
    <>
      {catalog && current && settings ? (
        <>
          <Setting
            title="Codex 模型"
            value={settings.model}
            disabled={disabled}
            items={catalog.models.map((m) => ({
              label: m.label,
              value: m.id,
            }))}
            change={(id) => {
              const m = catalog.models.find((m) => m.id === id)
              if (m && id !== current.id)
                configure({
                  model: m.id,
                  effort: m.efforts.includes(settings.effort)
                    ? settings.effort
                    : m.defaultEffort,
                  speed: "standard",
                })
            }}
          />
          <Setting
            title="推理强度"
            value={settings.effort}
            disabled={disabled}
            items={current.efforts.map((value) => ({
              label: effortNames[value] ?? value,
              value,
            }))}
            change={(effort) => configure({ ...settings, effort })}
          />
          <Setting
            title="速度"
            value={settings.speed}
            disabled={disabled}
            items={Object.entries(speedNames)
              .filter(
                ([key]) =>
                  key === "standard" ||
                  (key === "fast" ? current.fast : current.ultrafast)
              )
              .map(([value, label]) => ({ value, label }))}
            change={(speed) =>
              configure({
                ...settings,
                speed: speed as Settings["speed"],
              })
            }
          />
        </>
      ) : loadError ? (
        <Button
          size="xs"
          type="button"
          variant="outline"
          disabled={disabled}
          onClick={retry}
        >
          重试加载模型
        </Button>
      ) : (
        <span role="status" className="flex items-center gap-2">
          <Spinner />
          正在读取 Codex 模型…
        </span>
      )}
    </>
  )
}
