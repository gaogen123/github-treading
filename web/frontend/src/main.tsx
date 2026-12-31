import { StrictMode } from "react"
import { createRoot } from "react-dom/client"

import "./index.css"
import App from "./Explorer.tsx"
import { TagProvider } from "./tags"
import { ThemeProvider } from "@/components/theme-provider.tsx"

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ThemeProvider defaultTheme="light" storageKey="github.theme">
      <TagProvider>
        <App />
      </TagProvider>
    </ThemeProvider>
  </StrictMode>
)
