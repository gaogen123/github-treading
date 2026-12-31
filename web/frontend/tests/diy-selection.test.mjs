import { test } from "node:test"
import assert from "node:assert/strict"
import {
  chosenFeatures,
  isMatch,
  planNotes,
  suggestions,
} from "../src/diy-selection.ts"

test("plan notes keep short comparisons and remove duplicate details", () => {
  assert.deepEqual(
    planNotes({
      advantage: "接入快",
      design: "接入快。",
      limitation: "需适配",
      cost: "需要独立维护接口",
    }),
    { advantage: "接入快", limitation: "需适配", details: ["需要独立维护接口"] }
  )
  const old = planNotes({ design: "保留查询。第二句", cost: "长文".repeat(30) })
  assert.equal(old.advantage, "保留查询")
  assert.ok(old.limitation.length <= 32)
  assert.equal(old.details.length, 2)
})

const feature = {
  name: "按标签筛选",
  evidence: "Filter by tag",
  url: "https://github.com/a/search",
}
const option = {
  id: "one",
  mode: "reference",
  repo: "a/search",
  evidence: [{ text: feature.evidence, url: feature.url }],
  suggestedFeatures: [feature],
}

test("only verified project features are selectable", () => {
  assert.equal(isMatch({ ...option, mode: "custom" }), false)
  assert.equal(isMatch({ ...option, evidence: [] }), false)
  assert.deepEqual(suggestions({ ...option, suggestedFeatures: undefined }), [])
  assert.deepEqual(
    suggestions({
      ...option,
      suggestedFeatures: [
        feature,
        feature,
        { ...feature, name: "fake", url: "javascript:alert(1)" },
        { ...feature, name: "empty", evidence: "" },
      ],
    }),
    [feature]
  )
})

test("changing strategies retains only chosen options and their verified extras", () => {
  const modules = [
    { id: "search", options: [option, { ...option, id: "two" }] },
    { id: "other", options: [{ ...option, id: "three", mode: "custom" }] },
  ]
  const requested = {
    one: [feature.name, "unknown"],
    two: [feature.name],
    three: [feature.name],
  }
  assert.deepEqual(
    chosenFeatures(modules, { search: "one", other: "three" }, requested),
    { one: [feature.name] }
  )
  assert.deepEqual(chosenFeatures(modules, { search: "two" }, requested), {
    two: [feature.name],
  })
  assert.deepEqual(chosenFeatures(modules, {}, requested), {})
  assert.deepEqual(chosenFeatures(modules, { search: "one" }), {})
})
