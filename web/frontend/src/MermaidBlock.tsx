import { useEffect, useState, useSyncExternalStore } from "react"
import { Dialog } from "@base-ui/react/dialog"
import { HugeiconsIcon as Icon } from "@hugeicons/react"
import {
  Cancel01Icon,
  Maximize01Icon,
  Add01Icon,
  MinusSignIcon,
} from "@hugeicons/core-free-icons"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import {
  CodeBlock,
  CodeBlockHeader,
  CodeBlockActions,
  CodeBlockContent,
  CodeBlockCopyButton,
} from "@/components/ui/code-block"
import { renderDiagram } from "./mermaid-render"

function watchTheme(notify: () => void) {
  const observer = new MutationObserver(notify)
  observer.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class"],
  })
  return () => observer.disconnect()
}

type Picture = { url: string; width: number; height: number }
function Enlarge({ picture, alt }: { picture: Picture; alt: string }) {
  const [zoom, setZoom] = useState(1)
  return (
    <Dialog.Root onOpenChange={() => setZoom(1)}>
      <Dialog.Trigger
        render={
          <Button
            variant="ghost"
            size="icon-xs"
            aria-label="放大图表"
            title="放大图表"
          />
        }
      >
        <Icon icon={Maximize01Icon} />
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-50 bg-black/60" />
        <Dialog.Popup className="fixed inset-[3%] z-50 flex flex-col overflow-hidden rounded-2xl bg-background text-foreground shadow-xl">
          <div className="flex items-center gap-2 border-b p-3">
            <Dialog.Title className="mr-auto truncate text-sm font-medium">
              {alt}
            </Dialog.Title>
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label="缩小"
              disabled={zoom <= 0.5}
              onClick={() => setZoom(zoom - 0.25)}
            >
              <Icon icon={MinusSignIcon} />
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setZoom(1)}>
              {zoom * 100}%
            </Button>
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label="放大"
              disabled={zoom >= 4}
              onClick={() => setZoom(zoom + 0.25)}
            >
              <Icon icon={Add01Icon} />
            </Button>
            <Dialog.Close
              render={
                <Button variant="ghost" size="icon-sm" aria-label="关闭图表" />
              }
            >
              <Icon icon={Cancel01Icon} />
            </Dialog.Close>
          </div>
          <div className="flex min-h-0 flex-1 overflow-auto p-4">
            <img
              src={picture.url}
              alt={alt}
              className="m-auto max-w-none shrink-0"
              style={{
                width: picture.width * zoom,
                height: picture.height * zoom,
              }}
            />
          </div>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

export function MermaidBlock({
  source,
  waiting,
}: {
  source: string
  waiting: boolean
}) {
  const dark = useSyncExternalStore(watchTheme, () =>
    document.documentElement.classList.contains("dark")
  )
  const [result, setResult] = useState<Picture | { error: string }>()
  const [code, setCode] = useState(false)
  const alt =
    source.match(/^\s*(?:title\s+|accTitle:\s*)(.+)$/im)?.[1]?.trim() ||
    "Mermaid 图表"
  useEffect(() => {
    if (waiting) return
    const controller = new AbortController()
    let url: string | undefined
    renderDiagram(source, dark, controller.signal, (data) => {
      if ("error" in data) {
        setResult(data)
        return
      }
      url = URL.createObjectURL(
        new Blob([data.svg], { type: "image/svg+xml;charset=utf-8" })
      )
      setResult({ url, width: data.width, height: data.height })
    })
    return () => {
      controller.abort()
      if (url) URL.revokeObjectURL(url)
    }
  }, [source, dark, waiting])
  const error = result && "error" in result ? result.error : null
  const picture = result && "url" in result ? result : null
  const raw = code || !!error
  return (
    <CodeBlock data-element="mermaid" size="sm">
      <CodeBlockHeader className="pb-2">
        <div
          role="group"
          aria-label="Mermaid 视图"
          className="flex items-center gap-1"
        >
          <Button
            size="xs"
            variant={raw ? "ghost" : "secondary"}
            aria-pressed={!raw}
            disabled={!!error}
            onClick={() => setCode(false)}
          >
            图表
          </Button>
          <Button
            size="xs"
            variant={raw ? "secondary" : "ghost"}
            aria-pressed={raw}
            onClick={() => setCode(true)}
          >
            源码
          </Button>
        </div>
        <CodeBlockActions>
          {picture && !raw && <Enlarge picture={picture} alt={alt} />}
          <CodeBlockCopyButton
            value={source}
            aria-label="复制 Mermaid 源码"
            title="复制 Mermaid 源码"
          />
        </CodeBlockActions>
      </CodeBlockHeader>
      {error && (
        <p className="px-3 pb-1 text-xs text-muted-foreground" role="status">
          {error}
        </p>
      )}
      {raw ? (
        <CodeBlockContent wrap>{source}</CodeBlockContent>
      ) : picture ? (
        <div className="min-w-0 p-3 pt-1">
          <img
            src={picture.url}
            width={picture.width}
            height={picture.height}
            alt={alt}
            className="mx-auto h-auto max-h-[55dvh] max-w-full object-contain"
            onError={() => setResult({ error: "无法显示此图表，已保留源码。" })}
          />
        </div>
      ) : (
        <div
          role="status"
          className="flex items-center justify-center gap-2 p-6 text-sm text-muted-foreground"
        >
          <Spinner />
          {waiting ? "正在接收图表…" : "正在绘制图表…"}
        </div>
      )}
    </CodeBlock>
  )
}
