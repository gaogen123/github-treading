type Diagram =
  { svg: string; width: number; height: number } | { error: string }

// Share one lazy worker across a thread and limit each diagram's execution time.
let worker: Worker | undefined
let queue = Promise.resolve()
function draw(source: string, dark: boolean): Promise<Diagram> {
  return new Promise((resolve) => {
    const current = (worker ??= new Worker(
      new URL("./mermaid.worker.ts", import.meta.url),
      { type: "module" }
    ))
    const stop = () => {
      clearTimeout(timeout)
      current.terminate()
      worker = undefined
      resolve({ error: "图表加载失败或渲染超时。" })
    }
    const timeout = setTimeout(stop, 15000)
    current.onerror = stop
    current.onmessageerror = stop
    current.onmessage = ({ data }) => {
      clearTimeout(timeout)
      resolve(data)
    }
    current.postMessage({ source, dark })
  })
}

export function renderDiagram(
  source: string,
  dark: boolean,
  signal: AbortSignal,
  show: (result: Diagram) => void
) {
  queue = queue
    .then(async () => {
      if (signal.aborted) return
      const result =
        source.length > 50000
          ? { error: "图表过大，已保留源码。" }
          : await draw(source, dark)
      if (!signal.aborted) show(result)
    })
    .catch(() => {
      if (!signal.aborted) show({ error: "无法启动本机图表渲染器。" })
    })
}
