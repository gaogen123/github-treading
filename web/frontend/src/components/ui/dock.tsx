"use client"

// Adapted from Magic UI Dock. Fixed slots keep pointer and keyboard targets stable.
import { createContext, useContext, useRef, type ComponentProps } from "react"
import {
  motion,
  useMotionValue,
  useMotionValueEvent,
  useReducedMotion,
  useSpring,
  useTransform,
  type MotionValue,
} from "motion/react"
import { cn } from "@/lib/utils"

type Direction = "top" | "middle" | "bottom"

interface DockSettings {
  mouseX: MotionValue<number>
  iconSize: number
  iconMagnification: number
  iconDistance: number
  disableMagnification: boolean
  direction: Direction
}

const DockContext = createContext<DockSettings | null>(null)

export type DockProps = ComponentProps<"div"> &
  Partial<Omit<DockSettings, "mouseX">>

export function Dock({
  className,
  children,
  iconSize = 40,
  iconMagnification = 52,
  iconDistance = 100,
  disableMagnification = false,
  direction = "bottom",
  onPointerMove,
  onPointerLeave,
  onPointerCancel,
  ...props
}: DockProps) {
  const mouseX = useMotionValue(Infinity)
  const reduced = useReducedMotion()
  const disabled = disableMagnification || !!reduced

  return (
    <div
      data-slot="dock"
      {...props}
      className={cn(
        "flex w-max items-center justify-center gap-1.5 rounded-2xl border bg-background/90 p-2 shadow-lg backdrop-blur-md",
        className
      )}
      onPointerMove={(event) => {
        mouseX.set(
          !disabled && event.pointerType === "mouse" ? event.clientX : Infinity
        )
        onPointerMove?.(event)
      }}
      onPointerLeave={(event) => {
        mouseX.set(Infinity)
        onPointerLeave?.(event)
      }}
      onPointerCancel={(event) => {
        mouseX.set(Infinity)
        onPointerCancel?.(event)
      }}
    >
      <DockContext.Provider
        value={{
          mouseX,
          iconSize,
          iconDistance,
          iconMagnification,
          disableMagnification: disabled,
          direction,
        }}
      >
        {children}
      </DockContext.Provider>
    </div>
  )
}

export type DockIconProps = Omit<ComponentProps<"div">, "ref"> & {
  disableMagnification?: boolean
}

export function DockIcon({
  className,
  children,
  disableMagnification,
  style,
  ...props
}: DockIconProps) {
  const dock = useContext(DockContext)
  if (!dock) throw new Error("DockIcon must be rendered inside Dock")
  const { iconSize, iconMagnification, iconDistance, mouseX, direction } = dock
  const disabled = dock.disableMagnification || disableMagnification
  const slot = useRef<HTMLDivElement>(null)
  const distance = useMotionValue(Infinity)
  useMotionValueEvent(mouseX, "change", (x) => {
    if (disabled || !Number.isFinite(x) || !slot.current) {
      distance.set(Infinity)
      return
    }
    const rect = slot.current.getBoundingClientRect()
    distance.set(rect.left + rect.width / 2 - x)
  })

  const zoom = useTransform(
    distance,
    [-iconDistance, 0, iconDistance],
    [1, iconMagnification / iconSize, 1]
  )
  // Give adjacent icons a little room as the hovered icon grows.
  const shift = (iconMagnification - iconSize) / 2
  const near = Math.min(iconSize, iconDistance / 2)
  const offset = useTransform(
    distance,
    [-iconDistance, -near, 0, near, iconDistance],
    [0, -shift, 0, shift, 0]
  )
  const spring = { mass: 0.15, stiffness: 220, damping: 12 }
  const scale = useSpring(zoom, spring)
  const x = useSpring(offset, spring)

  return (
    <div
      data-slot="dock-icon"
      {...props}
      ref={slot}
      className={cn(
        "relative flex shrink-0 items-center justify-center focus-within:z-10 hover:z-10",
        className
      )}
      style={{ width: iconSize, height: iconSize, ...style }}
    >
      <motion.div
        className="flex size-full items-center justify-center motion-reduce:transform-none!"
        style={{
          scale: disabled ? 1 : scale,
          x: disabled ? 0 : x,
          originY: direction === "top" ? 0 : direction === "bottom" ? 1 : 0.5,
        }}
      >
        {children}
      </motion.div>
    </div>
  )
}
