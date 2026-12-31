import { publicLink } from "./agent-client.ts"

export type SuggestedFeature = {
  name: string
  reason: string
  evidence: string
  url: string
}
export type FeatureChoices = Record<string, string[]>

export function planNotes(plan: {
  advantage?: string
  limitation?: string
  design: string
  cost: string
}) {
  function brief(text: string) {
    const line = text.trim().split(/[。！？；\n]/)[0]
    return line.length > 32 ? line.slice(0, 31) + "…" : line || "暂无说明"
  }
  const advantage = brief(plan.advantage?.trim() || plan.design)
  const limitation = brief(plan.limitation?.trim() || plan.cost)
  const displayed = new Set([advantage, limitation])
  const details = [plan.design, plan.cost].filter((value) => {
    const normalized = value.trim().replace(/[。！？；]+$/, "")
    if (!normalized || displayed.has(normalized)) return false
    displayed.add(normalized)
    return true
  })
  return { advantage, limitation, details }
}

type Candidate = {
  id: string
  repo: string
  mode: string
  evidence: { url: string; text: string }[]
  suggestedFeatures?: SuggestedFeature[]
}

export function isMatch(option: Candidate) {
  return option.mode !== "custom" && !!option.repo && !!option.evidence?.length
}

export function suggestions(option: Candidate) {
  if (!isMatch(option)) return []
  const names = new Set<string>()
  return (option.suggestedFeatures ?? []).filter((item) => {
    if (
      !item.name?.trim() ||
      names.has(item.name) ||
      !item.evidence?.trim() ||
      !publicLink(item.url)
    )
      return false
    names.add(item.name)
    return true
  })
}

// A previous option can remain in a saved project after a strategy change.
export function chosenFeatures(
  modules: { id: string; options: Candidate[] }[],
  choices: Record<string, string>,
  requested: FeatureChoices = {}
): FeatureChoices {
  const result: FeatureChoices = {}
  for (const m of modules) {
    const option = m.options.find((o) => o.id === choices[m.id])
    if (!option) continue
    const names = suggestions(option)
      .map((item) => item.name)
      .filter((name) => requested[option.id]?.includes(name))
    if (names.length) result[option.id] = names
  }
  return result
}
