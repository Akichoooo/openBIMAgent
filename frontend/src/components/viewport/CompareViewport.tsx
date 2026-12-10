/**
 * 纠偏前后对比台：同一取景下把「纠偏前」与「纠偏后」两个版本叠在一起，
 * 中间一条可拖分割线，左侧显示 before、右侧显示 after。
 *
 * 关键约束：
 * - 两侧必须共用同一 frame（origin/radius/bounds 并集），否则分割线两侧不是同一相机；
 * - 上层（before）不接收指针事件，相机由下层（after）通过 bridge 单向同步，避免反馈环；
 * - 只对比本会话内真实出现过的版本快照，缺快照时由调用方拦截，不在这里伪造。
 */
import React, { useCallback, useMemo, useRef, useState } from "react"
import { CanvasViewport } from "./CanvasViewport"
import { createCameraBridge } from "./Scene3D"
import { mergeBounds, parseSceneGeometry, frameFromBounds } from "./sceneGeometry"
import type { Point3 } from "./sceneGeometry"
import { ArrowLeftRight, Columns2, Rows2 } from "lucide-react"

export type CompareDim = "3d" | "plan" | "prof"

export interface CompareViewportProps {
  beforeIr: any
  afterIr: any
  beforeLabel: string
  afterLabel: string
  beforeProblems?: number | null
  afterProblems?: number | null
  isDark?: boolean
  rightInset?: number
  gridEnabled?: boolean
  exagEnabled?: boolean
  spinEnabled?: boolean
  compactLabels?: boolean
  cameraResetKey?: number
  onResetCamera?: () => void
  selectedId?: string | null
  onSelectObject?: (id: string | null) => void
  focusTarget?: Point3 | null
  focusSeq?: number
  split: number
  onSplitChange: (next: number) => void
  dim: CompareDim
  onDimChange: (next: CompareDim) => void
}

const DIMS: Array<{ id: CompareDim; label: string }> = [
  { id: "3d", label: "3D" },
  { id: "plan", label: "平面" },
  { id: "prof", label: "纵断面" },
]

export const CompareViewport: React.FC<CompareViewportProps> = ({
  beforeIr,
  afterIr,
  beforeLabel,
  afterLabel,
  beforeProblems,
  afterProblems,
  isDark = false,
  rightInset = 0,
  gridEnabled = true,
  exagEnabled = true,
  spinEnabled = false,
  compactLabels = true,
  cameraResetKey = 0,
  onResetCamera,
  selectedId = null,
  onSelectObject,
  focusTarget = null,
  focusSeq = 0,
  split,
  onSplitChange,
  dim,
  onDimChange,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [cameraBridge] = useState(() => createCameraBridge())
  const [dragging, setDragging] = useState(false)

  const beforeScene = useMemo(() => parseSceneGeometry(beforeIr), [beforeIr])
  const afterScene = useMemo(() => parseSceneGeometry(afterIr), [afterIr])
  const hasBefore = beforeScene.nodes.length + beforeScene.pipes.length + beforeScene.obstacles.length > 0
  const hasAfter = afterScene.nodes.length + afterScene.pipes.length + afterScene.obstacles.length > 0

  const vscale = exagEnabled && dim !== "plan" ? 3 : 1
  const frame = useMemo(
    () => frameFromBounds(mergeBounds(beforeScene.bounds, afterScene.bounds), vscale),
    [beforeScene.bounds, afterScene.bounds, vscale]
  )

  // split 以「可见区宽度」（容器宽 - 右侧对话卡 inset）为 100%，避免分割线与角标落到被遮挡区域
  const clampSplit = useCallback(
    (clientX: number) => {
      const el = containerRef.current
      if (!el) return
      const rect = el.getBoundingClientRect()
      const visible = Math.max(120, rect.width - rightInset)
      const raw = ((clientX - rect.left) / visible) * 100
      onSplitChange(Math.max(4, Math.min(96, raw)))
    },
    [onSplitChange, rightInset]
  )

  const startDrag = (e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault()
    e.stopPropagation()
    const target = e.currentTarget
    target.setPointerCapture(e.pointerId)
    setDragging(true)
    clampSplit(e.clientX)
  }

  const onDrag = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!dragging) return
    clampSplit(e.clientX)
  }

  const stopDrag = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!dragging) return
    setDragging(false)
    try {
      e.currentTarget.releasePointerCapture(e.pointerId)
    } catch {
      // 指针已释放时忽略
    }
  }

  const shared = {
    isDark,
    rightInset,
    gridEnabled,
    exagEnabled,
    spinEnabled,
    compactLabels,
    cameraResetKey,
    onResetCamera,
    selectedId,
    onSelectObject,
    focusTarget,
    focusSeq,
    hideTopChrome: true,
    hideRightControls: true,
    frame,
  }

  return (
    <div ref={containerRef} className="relative h-full w-full overflow-hidden">
      {/* 下层：纠偏后（可交互，相机为 master） */}
      <div className="absolute inset-0">
        <CanvasViewport
          {...shared}
          viewMode={dim}
          irData={afterIr}
          cameraBridge={cameraBridge}
          cameraRole="master"
        />
      </div>

      {/* 上层：纠偏前（裁剪到分割线左侧，不接收指针事件，相机跟随 master） */}
      {hasBefore && (
        <div
          className="absolute inset-0 pointer-events-none"
          style={{ clipPath: `inset(0 calc(100% - (100% - ${rightInset}px) * ${split / 100}) 0 0)` }}
          aria-hidden
        >
          <CanvasViewport
            {...shared}
            viewMode={dim}
            irData={beforeIr}
            interactive={false}
            hideNotices
            hideEmptyState
            cameraBridge={cameraBridge}
            cameraRole="follower"
          />
        </div>
      )}

      {/* 分割线（可拖） */}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="纠偏前后分割线，可左右拖动"
        aria-valuenow={Math.round(split)}
        tabIndex={0}
        onPointerDown={startDrag}
        onPointerMove={onDrag}
        onPointerUp={stopDrag}
        onPointerCancel={stopDrag}
        onKeyDown={(e) => {
          if (e.key === "ArrowLeft") onSplitChange(Math.max(4, split - 2))
          if (e.key === "ArrowRight") onSplitChange(Math.min(96, split + 2))
        }}
        style={{ left: `calc((100% - ${rightInset}px) * ${split / 100})` }}
        className="absolute top-0 bottom-0 z-20 -ml-2 w-4 cursor-col-resize touch-none select-none group"
      >
        <div className="absolute inset-y-0 left-1/2 w-px -translate-x-1/2 bg-primary/70 shadow-[0_0_0_1px_rgba(255,255,255,.25)]" />
        <div className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 h-8 w-4 rounded-full border border-primary/70 bg-background/95 shadow flex items-center justify-center text-primary">
          <ArrowLeftRight className="h-3 w-3" />
        </div>
        {split > 18 && (
          <div className="pointer-events-none absolute top-16 right-5 whitespace-nowrap rounded-full border border-border/80 bg-background/95 px-2 py-0.5 text-[11px] shadow-sm flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-amber-500" />
            <span className="font-medium">纠偏前 · {beforeLabel}</span>
            {typeof beforeProblems === "number" && (
              <span className="font-mono text-[10px] text-muted-foreground">问题 {beforeProblems}</span>
            )}
          </div>
        )}
        {split < 78 && (
          <div className="pointer-events-none absolute top-16 left-5 whitespace-nowrap rounded-full border border-border/80 bg-background/95 px-2 py-0.5 text-[11px] shadow-sm flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-emerald-500" />
            <span className="font-medium">纠偏后 · {afterLabel}</span>
            {typeof afterProblems === "number" && (
              <span className="font-mono text-[10px] text-muted-foreground">问题 {afterProblems}</span>
            )}
          </div>
        )}
      </div>

      {/* 维度切换（3D / 平面 / 纵断面），按可见区居中 */}
      <div
        className="absolute bottom-3 z-10 -translate-x-1/2 flex items-center gap-0.5 rounded-full border border-border/80 bg-background/95 p-1 text-[11px] shadow-sm"
        style={{ left: `calc((100% - ${rightInset}px) / 2)` }}
      >
        {DIMS.map((d) => (
          <button
            key={d.id}
            type="button"
            onClick={() => onDimChange(d.id)}
            className={`px-2 py-0.5 rounded-full font-medium transition-colors flex items-center gap-1 ${
              dim === d.id ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:text-foreground"
            }`}
          >
            {d.id === "3d" ? <Rows2 className="h-3 w-3" /> : <Columns2 className="h-3 w-3" />}
            <span>{d.label}</span>
          </button>
        ))}
      </div>

      {!hasAfter && (
        <div
          className="absolute inset-y-0 left-0 flex items-center justify-center pointer-events-none"
          style={{ width: `calc(100% - ${rightInset}px)` }}
        >
          <div className="max-w-sm px-8 text-center space-y-2">
            <p className="text-sm font-medium text-foreground">当前版本暂无可显示的几何</p>
            <p className="text-xs leading-relaxed text-muted-foreground">对比需要两个版本都含可解析的管网几何。</p>
          </div>
        </div>
      )}
    </div>
  )
}
