import { CartesianGrid, Line, LineChart, XAxis, YAxis } from "recharts"
import {
  ChartContainer,
  ChartTooltip,
  ChartTooltipContent,
} from "@/components/ui/chart"
import { fmt, shortDate, type Point } from "./data"

export default function StarHistory({ points }: { points: Point[] }) {
  // Keep gaps in the series, including days missing from the archive entirely.
  const data = points.flatMap((h, i) => {
    const stamp = Date.parse(h.date)
    const row = { stamp, stars: h.stars_total }
    if (i && stamp - Date.parse(points[i - 1].date) > 86400000) {
      return [{ stamp: stamp - 86400000, stars: null }, row]
    }
    return [row]
  })
  if (!data.some((row) => row.stars != null)) {
    return <p className="history-note">暂无累计 Star 数据</p>
  }
  const dateLabel = (value: number) =>
    Number.isFinite(value) ? new Date(value).toISOString().slice(0, 10) : ""
  return (
    <ChartContainer
      config={{ stars: { label: "累计 Star", color: "var(--primary)" } }}
      className="h-40 w-full"
    >
      <LineChart data={data} margin={{ top: 8, right: 14, bottom: 0, left: 0 }}>
        <CartesianGrid vertical={false} />
        <XAxis
          dataKey="stamp"
          type="number"
          domain={["dataMin", "dataMax"]}
          ticks={points.map((h) => Date.parse(h.date))}
          minTickGap={34}
          axisLine={false}
          tickLine={false}
          tickMargin={9}
          tickFormatter={(n) => shortDate(dateLabel(n))}
        />
        <YAxis
          width={60}
          domain={["auto", "auto"]}
          allowDecimals={false}
          tickLine={false}
          axisLine={false}
          tickFormatter={fmt}
        />
        <ChartTooltip
          content={
            <ChartTooltipContent
              labelFormatter={(_, entries) =>
                dateLabel(Number(entries[0]?.payload?.stamp))
              }
            />
          }
        />
        <Line
          type="linear"
          dataKey="stars"
          stroke="var(--color-stars)"
          strokeWidth={2}
          dot={{ r: 2.6, fill: "var(--color-stars)", strokeWidth: 0 }}
          activeDot={{ r: 4 }}
          connectNulls={false}
          isAnimationActive={false}
        />
      </LineChart>
    </ChartContainer>
  )
}
