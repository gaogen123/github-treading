"use client"

import {
  useEffect,
  useMemo,
  useRef,
  type ComponentPropsWithoutRef,
} from "react"
import { useInView, useMotionValue, useSpring } from "motion/react"

import { cn } from "@/lib/utils"

interface NumberTickerProps extends ComponentPropsWithoutRef<"span"> {
  /** The value to count to. */
  value: number
  /** The value to start counting from. */
  startValue?: number
  /** The direction to count in. */
  direction?: "up" | "down"
  /** The delay before counting. */
  delay?: number
  /** The number of decimal places to show. */
  decimalPlaces?: number
}

export function NumberTicker({
  value,
  startValue = 0,
  direction = "up",
  delay = 0,
  className,
  decimalPlaces = 0,
  ...props
}: NumberTickerProps) {
  const ref = useRef<HTMLSpanElement>(null)
  const initialValue = direction === "down" ? value : startValue
  const target = direction === "down" ? startValue : value
  const formatter = useMemo(
    () =>
      new Intl.NumberFormat("en-US", {
        minimumFractionDigits: decimalPlaces,
        maximumFractionDigits: decimalPlaces,
      }),
    [decimalPlaces]
  )
  const motionValue = useMotionValue(initialValue)
  const springValue = useSpring(motionValue, {
    damping: 44,
    stiffness: 484,
  })
  const isInView = useInView(ref, { once: true, margin: "0px" })

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | null = null

    if (isInView) {
      timer = setTimeout(() => {
        motionValue.set(target)
      }, delay * 1000)
    }

    return () => {
      if (timer !== null) {
        clearTimeout(timer)
      }
    }
  }, [motionValue, isInView, delay, target])

  useEffect(
    () =>
      springValue.on("change", (latest) => {
        const node = ref.current
        const next = formatter.format(latest)
        if (!node || node.textContent === next) return
        node.textContent = next
        // Single-step changes, such as saving a repo, have no intermediate integers.
        if (
          next === formatter.format(target) &&
          window.matchMedia("(prefers-reduced-motion: no-preference)").matches
        ) {
          const offset = springValue.getVelocity() < 0 ? "-30%" : "30%"
          node.animate?.(
            [
              { transform: `translateY(${offset})`, opacity: 0.5 },
              { transform: "translateY(0)", opacity: 1 },
            ],
            { duration: 140, easing: "ease-out" }
          )
        }
      }),
    [springValue, formatter, target]
  )

  return (
    <span
      ref={ref}
      className={cn("inline-block tabular-nums", className)}
      {...props}
    >
      {formatter.format(initialValue)}
    </span>
  )
}
