import { createMermaid, MermaidError } from "mermaid"

// Only the image is returned. No diagram markup or callbacks are mounted in the page.
self.onmessage = async ({
  data,
}: {
  data: { source: string; dark: boolean }
}) => {
  const { source, dark } = data
  try {
    const renderer = createMermaid()
    renderer.initialize({
      securityLevel: "stricter",
      theme: dark ? "dark" : "default",
      themeVariables: {
        fontFamily: '"DM Sans Variable", "Microsoft YaHei", sans-serif',
        pie1: dark ? "#34d399" : "#19b88a",
        pie2: "#60a5fa",
        pie3: "#fbbf24",
        pie4: "#a78bfa",
        pieSectionTextColor: "#10202b",
      },
      output: { cssVariables: false },
    })
    const { svg, width, height } = await renderer.render(
      "trending-diagram",
      source
    )
    self.postMessage({ svg, width, height })
  } catch (error) {
    const line = error instanceof MermaidError ? error.line : undefined
    self.postMessage({
      error: line
        ? "请检查第 " + line + " 行附近的 Mermaid 语法。"
        : "图表无法渲染，请检查 Mermaid 语法。",
    })
  }
}
