// Offline browser distributions. Only explicitly selected modules go in the export.
import { readFileSync, writeFileSync, mkdirSync } from "node:fs"
import { resolve } from "node:path"
const packages = [
  ["sortablejs", "SortableJS/Sortable", "Sortable.min.js", "Sortable"],
  [
    "markdown-it",
    "markdown-it/markdown-it",
    "dist/markdown-it.min.js",
    "markdownit",
  ],
  [
    "chart.js",
    "chartjs/Chart.js",
    "dist/chart.umd.min.js",
    "Chart",
    "LICENSE.md",
  ],
  ["papaparse", "mholt/PapaParse", "papaparse.min.js", "Papa"],
  ["fuse.js", "krisk/Fuse", "dist/fuse.min.js", "Fuse"],
  ["dayjs", "iamkun/dayjs", "dayjs.min.js", "dayjs"],
]
const manifest = {}
for (const [name, repo, file, api, notice = "LICENSE"] of packages) {
  const read = (path) =>
    readFileSync(
      resolve(import.meta.dirname, "../node_modules", name, path),
      "utf8"
    )
  const { version, license, repository } = JSON.parse(read("package.json"))
  if (
    !String(repository.url || repository)
      .toLowerCase()
      .includes(repo.toLowerCase())
  )
    throw Error(name)
  manifest[repo.toLowerCase()] = {
    name,
    version,
    api,
    repo,
    license,
    file,
    notice: read(notice),
    source: read(file),
  }
}
const dir = resolve(import.meta.dirname, "../../dist/assets")
mkdirSync(dir, { recursive: true })
writeFileSync(resolve(dir, "diy-modules.json"), JSON.stringify(manifest))
