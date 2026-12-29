import React, { useRef, useEffect, useState, useMemo, useCallback } from "react"
import { Button } from "@/components/ui/button"
import { Scene3D, type CameraBridge } from "./Scene3D"
import { parseSceneGeometry, pipeLabel, pipeReferenceLabel, type Point3, type SceneFrame } from "./sceneGeometry"
import { Grid, ArrowUpDown, RotateCw, Maximize2, Minimize2, Target, Shield, Scissors } from "lucide-react"
import { EngineeringProfileStrip } from "./EngineeringProfileStrip"
import * as THREE from "three"

export interface CanvasViewportProps {
  viewMode: "3d" | "plan" | "prof"
  onViewModeChange?: (mode: "3d" | "plan" | "prof") => void
  irData?: any
  previewIrData?: any
  isDark?: boolean
  selectedId?: string | null
  onSelectObject?: (id: string | null) => void
  focusTarget?: Point3 | null
  focusSeq?: number
  issueIds?: Set<string>
  warningIds?: Set<string>
  lockedIds?: Set<string>
  compactLabels?: boolean
  onToggleCompactLabels?: () => void
  gridEnabled?: boolean
  onToggleGrid?: () => void
  exagEnabled?: boolean
  onToggleExag?: () => void
  spinEnabled?: boolean
  onToggleSpin?: () => void
  cameraResetKey?: number
  onResetCamera?: () => void
  hideTopChrome?: boolean
  hideRightControls?: boolean
  /** 右侧被浮动对话卡遮挡的宽度（px）：2D 画布与 3D 相机都按可见区居中 */
  rightInset?: number
  /** 共享取景（纠偏前后对比用）：强制使用同一 bounds，避免两侧各自 fit 造成错位 */
  frame?: SceneFrame | null
  /** 对比模式下上层画布不接收指针事件，交互全部落到下层 */
  interactive?: boolean
  /** 相机同步桥（仅 3D 有效）：master 发布、follower 跟随 */
  cameraBridge?: CameraBridge | null
  cameraRole?: "master" | "follower"
  /** 对比叠加层不重复显示解析提示与空状态 */
  hideNotices?: boolean
  hideEmptyState?: boolean
  /** 空画布引导操作区 */
  emptyActions?: React.ReactNode
  /** 当前 BCF 冲突视点（飞镜 NBV 并渲染 3D 净距标注） */
  activeViewpoint?: { focus_center_m?: [number, number, number] | null; detail?: string; rule_id?: string; measured_value?: any; required_value?: any } | null
}

type Point2 = [number, number]
type HitTarget2D =
  | { kind: "node"; id: string; x: number; y: number }
  | { kind: "segment"; id: string; a: Point2; b: Point2 }
  | { kind: "box"; id: string; minX: number; minY: number; maxX: number; maxY: number }

function distPointToSegment2D(p: Point2, a: Point2, b: Point2): number {
  const dx = b[0] - a[0]
  const dy = b[1] - a[1]
  const lenSq = dx * dx + dy * dy
  if (lenSq < 1e-9) return Math.hypot(p[0] - a[0], p[1] - a[1])
  const t = Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / lenSq))
  return Math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))
}
function convexHull(points: Point2[]): Point2[] {
  const sorted = [...points].sort((a, b) => a[0] - b[0] || a[1] - b[1])
  const cross = (a: Point2, b: Point2, c: Point2) => (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
  const half = (ps: Point2[]) => {
    const out: Point2[] = []
    for (const p of ps) { while (out.length > 1 && cross(out[out.length - 2], out[out.length - 1], p) <= 0) out.pop(); out.push(p) }
    return out.slice(0, -1)
  }
  return [...half(sorted), ...half([...sorted].reverse())]
}

/** Orthographic footprint of a straight circular cylinder, with no interpolated bends. */
function cylinderVertices(a: Point3, b: Point3, radius: number): Point3[] {
  const direction = new THREE.Vector3(...b).sub(new THREE.Vector3(...a)).normalize()
  const u = new THREE.Vector3().crossVectors(direction, Math.abs(direction.z) > 0.9 ? new THREE.Vector3(1, 0, 0) : new THREE.Vector3(0, 0, 1)).normalize()
  const v = new THREE.Vector3().crossVectors(direction, u).normalize()
  return [a, b].flatMap(p => Array.from({ length: 32 }, (_, i) => {
    const angle = i * Math.PI / 16
    return new THREE.Vector3(...p).addScaledVector(u, Math.cos(angle) * radius).addScaledVector(v, Math.sin(angle) * radius).toArray() as Point3
  }))
}

export const CanvasViewport: React.FC<CanvasViewportProps> = ({
  viewMode,
  irData,
  previewIrData,
  isDark = true,
  selectedId = null,
  onSelectObject,
  focusTarget = null,
  focusSeq = 0,
  issueIds,
  warningIds,
  lockedIds,
  compactLabels = true,
  gridEnabled: controlledGrid,
  onToggleGrid,
  exagEnabled: controlledExag,
  onToggleExag,
  spinEnabled: controlledSpin,
  onToggleSpin,
  cameraResetKey: controlledResetKey,
  onResetCamera,
  hideTopChrome = false,
  hideRightControls = false,
  rightInset = 0,
  frame = null,
  interactive = true,
  cameraBridge = null,
  cameraRole = "master",
  hideNotices = false,
  hideEmptyState = false,
  emptyActions,
  activeViewpoint = null,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const containerRef = useRef<HTMLDivElement | null>(null)
  const hitTargetsRef = useRef<HitTarget2D[]>([])
  const scene = useMemo(() => parseSceneGeometry(irData), [irData])
  const previewScene = useMemo(() => (previewIrData ? parseSceneGeometry(previewIrData) : null), [previewIrData])
  const [internalGrid, setInternalGrid] = useState(true)
  const [internalExag, setInternalExag] = useState(false)
  const [internalSpin, setInternalSpin] = useState(false)
  const [isFullscreen, setIsFullscreen] = useState(false)
  const [internalResetKey, setInternalResetKey] = useState(0)
  const [showClearanceGhost, setShowClearanceGhost] = useState(false)
  const [sectionRatio, setSectionRatio] = useState<number | null>(null)
  const gridEnabled = controlledGrid ?? internalGrid
  const exagEnabled = controlledExag ?? internalExag
  const spinEnabled = controlledSpin ?? internalSpin
  const cameraResetKey = controlledResetKey ?? internalResetKey
  const toggleGrid = () => (onToggleGrid ? onToggleGrid() : setInternalGrid(v => !v))
  const toggleExag = () => (onToggleExag ? onToggleExag() : setInternalExag(v => !v))
  const toggleSpin = () => (onToggleSpin ? onToggleSpin() : setInternalSpin(v => !v))
  const resetCam = () => {
    if (onResetCamera) onResetCamera()
    else setInternalResetKey(v => v + 1)
  }
  const hasData = scene.nodes.length + scene.pipes.length + scene.obstacles.length > 0
  const solids = scene.pipes.filter(p => p.solid).length
  const bounds = frame?.bounds ?? scene.bounds
  const horizontalAxis = bounds.max[0] - bounds.min[0] >= bounds.max[1] - bounds.min[1] ? 0 : 1
  const axisName = horizontalAxis === 0 ? "X" : "Y"
  const exaggeration = exagEnabled && viewMode !== "plan" ? 3 : 1

  const render = useCallback(() => {
    const canvas = canvasRef.current
    if (!canvas || viewMode === "3d") return
    const ctx = canvas.getContext("2d")
    if (!ctx) return
    const W = canvas.clientWidth, H = canvas.clientHeight
    if (!W || !H) return
    const dpr = Math.min(window.devicePixelRatio || 1, 2)
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr)
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, W, H)
    const hits: HitTarget2D[] = []
    if (!hasData) {
      hitTargetsRef.current = []
      return
    }
    const visibleW = Math.max(120, W - rightInset)
    const isPlan = viewMode === "plan"
    const hx = isPlan ? 0 : horizontalAxis, vy = isPlan ? 1 : 2
    const spanX = Math.max(bounds.max[hx] - bounds.min[hx], 1)
    const spanY = Math.max(bounds.max[vy] - bounds.min[vy], 1)
    const scale = Math.max(0.01, Math.min(Math.max(1, visibleW - 160) / spanX, Math.max(1, H - 200) / (spanY * exaggeration)))
    const sx = scale, sy = scale * exaggeration
    const X = (x: number) => visibleW / 2 + (x - bounds.center[hx]) * sx
    const Y = (y: number) => H / 2 - (y - bounds.center[vy]) * sy
    const project = (p: Point3): Point2 => [X(p[hx]), Y(p[vy])]
    const textColor = isDark ? "#e2e8f0" : "#1e293b"
    const labelBoxes: Array<[number, number, number, number]> = []
    const label = (text: string, p: Point2, color = textColor, avoid = false) => {
      ctx.font = "12px ui-monospace, Consolas, monospace"
      const maxWidth = Math.max(80, Math.min(visibleW - 28, 420))
      let shown = text
      while (shown.length > 1 && ctx.measureText(shown).width > maxWidth) shown = shown.slice(0, -2) + "…"
      const width = ctx.measureText(shown).width
      const x = Math.max(10, Math.min(visibleW - width - 10, p[0]))
      let y = Math.max(60, Math.min(H - 65, p[1]))
      if (avoid) {
        // 同一投影点或邻近节点的标签（如纵断面同 X 不同 Y 的井位）按实测文本框向上错层，杜绝文字叠字
        for (let attempt = 0; attempt < 16; attempt++) {
          const cy = Math.max(60, Math.min(H - 65, p[1] - attempt * 19))
          const box: [number, number, number, number] = [x - 4, cy - 13, x + width + 4, cy + 6]
          const hit = labelBoxes.some((b) => !(box[2] <= b[0] || box[0] >= b[2] || box[3] <= b[1] || box[1] >= b[3]))
          y = cy
          if (!hit) break
        }
        labelBoxes.push([x - 4, y - 13, x + width + 4, y + 6])
      }
      ctx.fillStyle = isDark ? "rgba(11,18,32,.92)" : "rgba(248,250,252,.94)"
      ctx.fillRect(x - 3, y - 12, width + 6, 17)
      ctx.fillStyle = color; ctx.fillText(shown, x, y)
    }
    const path = (points: Point3[], color: string, dashed = false) => {
      if (!points.length) return
      ctx.beginPath(); ctx.strokeStyle = color; ctx.lineWidth = 1.5; ctx.setLineDash(dashed ? [5, 4] : [])
      points.forEach((p, i) => { const q = project(p); if (i) ctx.lineTo(...q); else ctx.moveTo(...q) })
      ctx.stroke(); ctx.setLineDash([])
    }
    const polygon = (points: Point3[], color: string) => {
      const hull = convexHull(points.map(project))
      if (!hull.length) return
      ctx.beginPath(); hull.forEach((p, i) => i ? ctx.lineTo(...p) : ctx.moveTo(...p)); ctx.closePath()
      ctx.fillStyle = `${color}30`; ctx.strokeStyle = color; ctx.lineWidth = 1
      ctx.fill(); ctx.stroke()
    }
    const pipeFootprint = (points: Point3[], radius: number, color: string, capsule = false) => {
      points.slice(1).forEach((p, i) => polygon(cylinderVertices(points[i], p, radius), color))
      if (capsule) points.forEach(p => {
        const q = project(p); ctx.beginPath(); ctx.ellipse(q[0], q[1], radius * sx, radius * sy, 0, 0, Math.PI * 2)
        ctx.fillStyle = `${color}30`; ctx.strokeStyle = color; ctx.fill(); ctx.stroke()
      })
    }
    if (gridEnabled) {
      const step = 10 ** Math.floor(Math.log10(Math.max(spanX, spanY) / 5))
      ctx.lineWidth = 1; ctx.strokeStyle = isDark ? "#1e293b" : "#e2e8f0"
      ctx.fillStyle = isDark ? "#cbd5e1" : "#475569"; ctx.font = "11px ui-monospace, Consolas, monospace"
      if (!isPlan) {
        ctx.save()
        ctx.fillStyle = isDark ? "#e2e8f0" : "#334155"
        ctx.font = "bold 11px ui-monospace, Consolas, monospace"
        ctx.fillText("标高 (m)", 12, 64)
        ctx.restore()
      }
      for (let i = 0; i <= 10; i++) {
        const x = Math.ceil(bounds.min[hx] / step) * step + i * step
        if (x > bounds.max[hx]) break
        ctx.beginPath(); ctx.moveTo(X(x), 76); ctx.lineTo(X(x), H - 72); ctx.stroke()
        ctx.fillText(`${x.toFixed(1)}`, X(x) + 4, H - 58)
      }
      ctx.save()
      ctx.fillStyle = isDark ? "#cbd5e1" : "#334155"
      ctx.font = "bold 11px ui-monospace, Consolas, monospace"
      ctx.fillText(`${isPlan ? "Y" : axisName} 距离刻度 (m)`, Math.max(64, visibleW - 150), H - 38)
      ctx.restore()
      for (let i = 0; i <= 10; i++) {
        const y = Math.ceil(bounds.min[vy] / step) * step + i * step
        if (y > bounds.max[vy]) break
        ctx.beginPath(); ctx.moveTo(60, Y(y)); ctx.lineTo(visibleW - 60, Y(y)); ctx.stroke()
        ctx.fillText(`${y.toFixed(2)}m`, 12, Y(y) - 4)
      }
    }
    scene.obstacles.forEach(o => {
      const hasErr = issueIds?.has(o.id) ?? false
      const isSel = selectedId === o.id
      const obsColor = isSel ? "#e11d48" : hasErr ? "#ef4444" : "#d97706"
      if (o.kind === "aabb") {
        const corners: Point3[] = [0, 1].flatMap(x => [0, 1].flatMap(y => [0, 1].map(z => [x ? o.max[0] : o.min[0], y ? o.max[1] : o.min[1], z ? o.max[2] : o.min[2]] as Point3)))
        polygon(corners, obsColor)
        const projected = corners.map(project)
        hits.push({
          kind: "box",
          id: o.id,
          minX: Math.min(...projected.map(c => c[0])),
          minY: Math.min(...projected.map(c => c[1])),
          maxX: Math.max(...projected.map(c => c[0])),
          maxY: Math.max(...projected.map(c => c[1])),
        })
        const p = project(o.max)
        label(
          compactLabels && !isSel && !hasErr ? o.id : `${o.id} · 包围盒 Z ${o.min[2]}–${o.max[2]}m`,
          [p[0] + 8, p[1] - 12],
          isSel ? "#e11d48" : isDark ? "#fcd34d" : "#92400e"
        )
      } else {
        pipeFootprint([o.start, o.end], o.outer / 2000, obsColor, true)
        hits.push({ kind: "segment", id: o.id, a: project(o.start), b: project(o.end) })
        const p = project(o.start)
        label(
          compactLabels && !isSel && !hasErr ? o.id : `${o.id} · 既有管 OD ${o.outer}mm · 胶囊体`,
          [p[0] + 8, p[1] - 12],
          isSel ? "#e11d48" : isDark ? "#fcd34d" : "#92400e"
        )
      }
    })
    scene.pipes.forEach((pipe, index) => {
      const points = pipe.axis ?? pipe.points
      const hasErr = issueIds?.has(pipe.id) ?? false
      const hasWarn = warningIds?.has(pipe.id) ?? false
      const isLocked = lockedIds?.has(pipe.id) ?? false
      const isSel = selectedId === pipe.id
      const pipeColor = isSel ? "#6366f1" : hasErr ? "#ef4444" : hasWarn ? "#f59e0b" : "#3b82f6"
      const strokeColor = isSel ? "#4f46e5" : hasErr ? "#dc2626" : hasWarn ? "#d97706" : (isDark ? "#93c5fd" : "#1d4ed8")
      if (pipe.solid) pipeFootprint(points, pipe.outer! / 2000, pipeColor)
      path(points, strokeColor, !pipe.solid)
      points.slice(1).forEach((pt, idx) => {
        hits.push({ kind: "segment", id: pipe.id, a: project(points[idx]), b: project(pt) })
      })
      if (!isPlan && pipe.axis && pipe.invert) path(pipe.invert, isDark ? "#6ee7b7" : "#047857", true)
      const a = points[Math.floor((points.length - 1) / 2)], b = points[Math.ceil((points.length - 1) / 2)]
      const mid = project(a.map((v, i) => (v + b[i]) / 2) as Point3)
      const isProf = viewMode === "prof"
      const showDetail = isProf || !compactLabels || isSel || hasErr || hasWarn || isLocked
      if (showDetail) {
        const startPt = pipe.invert?.[0] ?? points[0]
        const endPt = pipe.invert?.[pipe.invert.length - 1] ?? points[points.length - 1]
        const dx = points[points.length - 1][0] - points[0][0]
        const dy = points[points.length - 1][1] - points[0][1]
        const horizLen = Math.hypot(dx, dy)
        const slopeVal = horizLen > 0 ? Math.abs(endPt[2] - startPt[2]) / horizLen : null
        const slopeText = slopeVal !== null && Number.isFinite(slopeVal) ? `i=${Number(slopeVal.toFixed(4))}` : ""
        const tierY = mid[1] + 22 + (index % 3) * (isProf ? 28 : 18)
        if (isProf) {
          label(
            `${pipe.id} · ${pipe.dn != null ? `DN${Math.round(pipe.dn)}` : "DN?"}${slopeText ? ` · ${slopeText}` : ""}${hasErr ? " · 冲突" : hasWarn ? " · 待补" : ""}${isLocked ? " [锁定]" : ""}`,
            [mid[0] - 36, tierY],
            strokeColor
          )
          const invColor = pipe.invert ? (isDark ? "#6ee7b7" : "#047857") : (isDark ? "#cbd5e1" : "#334155")
          label(
            `${pipe.invert ? "内底" : "轴线"} ${startPt[2].toFixed(3)} → ${endPt[2].toFixed(3)} m`,
            [mid[0] - 36, tierY + 14],
            invColor
          )
        } else {
          label(
            compactLabels && !isSel ? `${pipe.id}${hasErr ? " · 碰撞" : hasWarn ? " · 待补" : ""}${isLocked ? " [LOCK]" : ""}` : `${pipeLabel(pipe)}${isLocked ? " [LOCK]" : ""}`,
            [mid[0] - 30, tierY],
            strokeColor
          )
          if (!isPlan && (!compactLabels || isSel)) {
            label(`${pipeReferenceLabel(pipe)} Z ${points[0][2].toFixed(3)} → ${points[points.length - 1][2].toFixed(3)}m${pipe.invert ? ` · 内底 ${pipe.invert[0][2].toFixed(3)} → ${pipe.invert[pipe.invert.length - 1][2].toFixed(3)}m` : " · 内底未知"}`, [mid[0] - 30, mid[1] + 40 + index % 3 * 18])
          }
        }
      }
    })
    if (previewScene) {
      previewScene.pipes.forEach((pipe) => {
        const points = pipe.axis ?? pipe.points
        path(points, "#10b981", true)
      })
    }
    scene.nodes.forEach((n, i) => {
      const p = project(n.point)
      const isSel = selectedId === n.id
      const isLocked = lockedIds?.has(n.id) ?? false
      const hasErr = issueIds?.has(n.id) ?? false
      if (!isPlan && n.ground !== null && n.invert !== null) path([[n.point[0], n.point[1], n.ground], [n.point[0], n.point[1], n.invert]], isDark ? "#cbd5e1" : "#475569", true)
      ctx.beginPath(); ctx.arc(p[0], p[1], isSel ? 6 : 4, 0, Math.PI * 2); ctx.fillStyle = isSel ? "#6366f1" : textColor; ctx.fill()
      hits.push({ kind: "node", id: n.id, x: p[0], y: p[1] })
      const top = !isPlan && n.ground !== null ? project([n.point[0], n.point[1], n.ground]) : p
      const showDetail = !compactLabels || isSel || isLocked || hasErr
      label(
        showDetail ? `${n.id}${isLocked ? " [LOCK]" : ""} · 井位示意` : n.id,
        [top[0] + 8, top[1] - 16 - (isPlan ? i % 2 * 18 : 0)],
        undefined,
        true
      )
      if (!isPlan && showDetail && n.ground !== null) label(`地面 ${n.ground.toFixed(2)}m`, [top[0] + 8, top[1] - 1], undefined, true)
    })
    hitTargetsRef.current = hits
  }, [viewMode, scene, previewScene, isDark, gridEnabled, exaggeration, hasData, horizontalAxis, axisName, selectedId, issueIds, warningIds, lockedIds, compactLabels, bounds, rightInset])

  const handleCanvasClick = useCallback((e: React.MouseEvent<HTMLCanvasElement>) => {
    if (!onSelectObject || !canvasRef.current) return
    const rect = canvasRef.current.getBoundingClientRect()
    const pt: Point2 = [e.clientX - rect.left, e.clientY - rect.top]
    const targets = hitTargetsRef.current
    // Priority 1: Nodes
    let bestId: string | null = null
    let bestDist = 14
    for (const t of targets) {
      if (t.kind !== "node") continue
      const d = Math.hypot(pt[0] - t.x, pt[1] - t.y)
      if (d < bestDist) { bestDist = d; bestId = t.id }
    }
    if (bestId) { onSelectObject(bestId); return }
    // Priority 2: Segments / existing pipes
    bestDist = 10
    for (const t of targets) {
      if (t.kind !== "segment") continue
      const d = distPointToSegment2D(pt, t.a, t.b)
      if (d < bestDist) { bestDist = d; bestId = t.id }
    }
    if (bestId) { onSelectObject(bestId); return }
    // Priority 3: AABB obstacles
    for (const t of targets) {
      if (t.kind !== "box") continue
      if (pt[0] >= t.minX - 6 && pt[0] <= t.maxX + 6 && pt[1] >= t.minY - 6 && pt[1] <= t.maxY + 6) {
        onSelectObject(t.id)
        return
      }
    }
    onSelectObject(null)
  }, [onSelectObject])

  useEffect(() => { render(); const observer = new ResizeObserver(render); if (containerRef.current) observer.observe(containerRef.current); return () => observer.disconnect() }, [render])
  useEffect(() => {
    const changed = () => setIsFullscreen(document.fullscreenElement === containerRef.current)
    document.addEventListener("fullscreenchange", changed)
    return () => document.removeEventListener("fullscreenchange", changed)
  }, [])
  const toggleFullscreen = async () => {
    if (document.fullscreenElement) await document.exitFullscreen?.()
    else await containerRef.current?.requestFullscreen?.()
  }
  const toolClass = "h-8 w-8 p-0 rounded-lg border-border bg-background/95 text-muted-foreground hover:text-foreground shadow-sm"
  const schematicCount = scene.pipes.length - solids

  return <div ref={containerRef} className="onyx-viewport relative w-full h-full min-h-0 overflow-hidden bg-background flex flex-col">
    {viewMode === "3d" && hasData ? (
      <Scene3D
        irData={irData}
        previewIrData={previewIrData}
        isDark={isDark}
        showGrid={gridEnabled}
        verticalExag={exagEnabled}
        autoRotate={spinEnabled}
        cameraResetKey={cameraResetKey}
        selectedId={selectedId}
        onSelectObject={onSelectObject}
        focusTarget={focusTarget}
        focusSeq={focusSeq}
        issueIds={issueIds}
        warningIds={warningIds}
        lockedIds={lockedIds}
        compactLabels={compactLabels}
        frame={frame}
        rightInset={rightInset}
        interactive={interactive}
        cameraBridge={cameraBridge}
        cameraRole={cameraRole}
        showClearanceGhost={showClearanceGhost}
        sectionRatio={sectionRatio}
        activeViewpoint={activeViewpoint}
      />
    ) : (
      <div className="w-full h-full flex flex-col min-h-0">
        <div className="flex-1 min-h-0 relative">
          <canvas
            ref={canvasRef}
            onClick={interactive ? handleCanvasClick : undefined}
            className={`w-full h-full block ${interactive ? "cursor-crosshair" : "pointer-events-none"}`}
            aria-label={viewMode === "plan" ? "管网平面投影" : "管网高程正投影"}
          />
        </div>
        {viewMode === "prof" && hasData && !hideNotices && (
          <EngineeringProfileStrip
            scene={scene}
            selectedId={selectedId}
            lockedIds={lockedIds}
            issueIds={issueIds}
            onSelectObject={(id) => onSelectObject?.(id)}
          />
        )}
      </div>
    )}
    {hasData && <>
      {!hideTopChrome && (
        <div className="absolute top-3 left-3 right-14 pointer-events-none z-10 space-y-1 text-xs text-foreground">
          <div className="inline-block rounded border border-border bg-background/95 px-2 py-1 shadow-sm">{scene.nodes.length} 个井位 · {solids} 段实体 · {schematicCount} 段参考线 · {scene.obstacles.length} 个障碍物</div>
          <div className="w-fit max-w-full rounded border border-border bg-background/95 px-2 py-1 text-muted-foreground">
            {viewMode === "3d" ? "拖动旋转 · 滚轮缩放 · 点击井/管段可就地调参锁定" : viewMode === "plan" ? "平面 X–Y 正投影 · 坐标单位 m" : `${axisName}–高程正投影 · 非路线里程，前后几何可能重叠`}
            {viewMode !== "plan" && ` · 垂直比例 ×${exaggeration}`}
          </div>
        </div>
      )}
      {!hideRightControls && (
        <div className="absolute top-3 right-3 flex flex-col gap-1.5 z-10">
          <Button variant="outline" size="sm" className={toolClass} onClick={toggleGrid} title="切换参考网格" aria-label="切换参考网格" aria-pressed={gridEnabled}><Grid className="h-4 w-4" /></Button>
          {viewMode !== "plan" && <Button variant="outline" size="sm" className={toolClass} onClick={toggleExag} title="切换垂直比例：×1 / ×3" aria-label="切换垂直比例：×1 / ×3" aria-pressed={exagEnabled}><ArrowUpDown className="h-4 w-4" /></Button>}
          {viewMode === "3d" && <Button variant="outline" size="sm" className={toolClass} onClick={toggleSpin} title="自动环绕旋转" aria-label="自动环绕旋转" aria-pressed={spinEnabled}><RotateCw className="h-4 w-4" /></Button>}
          {viewMode === "3d" && (
            <Button
              variant="outline"
              size="sm"
              className={`${toolClass} ${showClearanceGhost ? "border-rose-500 text-rose-600 dark:text-rose-400" : ""}`}
              onClick={() => setShowClearanceGhost((v) => !v)}
              title="切换规范净距安全包络（Clearance Ghost）"
              aria-label="切换规范净距包络"
              aria-pressed={showClearanceGhost}
            >
              <Shield className="h-4 w-4" />
            </Button>
          )}
          {viewMode === "3d" && (
            <Button
              variant="outline"
              size="sm"
              className={`${toolClass} ${sectionRatio != null ? "border-sky-500 text-sky-600 dark:text-sky-400" : ""}`}
              onClick={() => setSectionRatio((v) => (v == null ? 0.5 : null))}
              title="开关 3D 桩号交互剖切面"
              aria-label="开关 3D 剖切面"
              aria-pressed={sectionRatio != null}
            >
              <Scissors className="h-4 w-4" />
            </Button>
          )}
          <Button variant="outline" size="sm" className={toolClass} onClick={() => { resetCam(); render() }} title="适配全部几何" aria-label="适配全部几何"><Target className="h-4 w-4" /></Button>
          <Button variant="outline" size="sm" className={toolClass} onClick={toggleFullscreen} title={isFullscreen ? "退出全屏" : "全屏视口"} aria-label={isFullscreen ? "退出全屏" : "全屏视口"}>{isFullscreen ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}</Button>
        </div>
      )}
      {viewMode === "3d" && sectionRatio != null && !hideRightControls && (
        <div className="absolute top-3 right-16 z-10 rounded-xl border border-sky-500/40 bg-background/95 backdrop-blur-md px-3 py-1.5 flex items-center gap-2 text-[11px] shadow-sm">
          <span className="font-medium text-sky-600 dark:text-sky-400 whitespace-nowrap">剖切桩号</span>
          <input
            type="range"
            min={0.05}
            max={0.95}
            step={0.05}
            value={sectionRatio}
            onChange={(e) => setSectionRatio(Number(e.target.value))}
            className="w-24 accent-sky-500 cursor-pointer"
          />
          <span className="font-mono text-[10px] text-muted-foreground w-8">{Math.round(sectionRatio * 100)}%</span>
        </div>
      )}
      {/* 图例固定左上安全区（不受 hideTopChrome 影响）：避开右上工具栏、底部 X/Y 坐标刻度、左下「输出」胶囊与右侧对话卡 */}
      <div
        className="absolute top-20 left-3 z-10 pointer-events-auto rounded-xl border border-border/80 bg-background/95 shadow-sm px-3 py-2 text-[11px] leading-relaxed text-foreground select-none"
        style={{
          maxWidth: `max(240px, calc(100% - ${rightInset + 64}px))`,
        }}
        aria-label="图纸图例"
      >
        <div className="flex items-center justify-between gap-3 mb-1">
          <span className="font-semibold text-foreground">图例{irData?.preview_from_candidate ? "（候选草稿预览）" : ""}</span>
          <span className="text-[10px] text-muted-foreground font-mono">
            {viewMode === "3d"
              ? "左键旋转 · 滚轮缩放 · 右键平移"
              : viewMode === "plan"
              ? "平面 X–Y · 单位 m"
              : `${axisName}–Z 投影 · 横距 m / 纵标高 m · 垂直比例 ×${exaggeration}`}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-muted-foreground">
          <span className="inline-flex items-center gap-1"><i className="inline-block w-3.5 h-2 rounded-[2px] bg-[#3b82f6] border border-[#1d4ed8]" />实体管段</span>
          <span className="inline-flex items-center gap-1"><i className="inline-block w-4 h-0 border-t-2 border-dashed border-[#1d4ed8]" />参考管段（虚线）</span>
          <span className="inline-flex items-center gap-1"><i className="inline-block w-3.5 h-0 border-t-2 border-[#6366f1]" />选中</span>
          <span className="inline-flex items-center gap-1"><i className="inline-block w-3.5 h-0 border-t-2 border-[#ef4444]" />冲突 / 错误</span>
          <span className="inline-flex items-center gap-1"><i className="inline-block w-3.5 h-0 border-t-2 border-[#f59e0b]" />警告 / 待补充</span>
          {viewMode !== "plan" && (
            <span className="inline-flex items-center gap-1">
              <i className="inline-block w-4 h-0 border-t-2 border-dashed border-[#047857] dark:border-[#6ee7b7]" />
              内底线
            </span>
          )}
          {previewScene && (
            <span className="inline-flex items-center gap-1"><i className="inline-block w-4 h-0 border-t-2 border-dashed border-[#10b981]" />修复预览</span>
          )}
          <span className="inline-flex items-center gap-1"><i className="inline-block w-2.5 h-2.5 rounded-full bg-[#38bdf8] border border-sky-600" />检查井</span>
          <span className="inline-flex items-center gap-1"><i className="inline-block w-2.5 h-2.5 bg-[#d97706]/60 border border-[#d97706]" />障碍物</span>
        </div>
      </div>
    </>}
    {scene.notices.length > 0 && !hideNotices && (
      <div
        role="status"
        className={`absolute ${hideTopChrome ? "top-16 left-3 max-w-md" : "top-24 left-3 right-14"} z-10 max-h-28 overflow-auto rounded-xl border border-amber-600/50 bg-background/95 backdrop-blur-md px-2.5 py-1.5 text-xs text-amber-700 dark:text-amber-300 shadow-sm`}
      >
        {scene.notices.map((n, i) => <p key={i}>{n}</p>)}
      </div>
    )}
    {!hasData && !hideEmptyState && (
      <div className="absolute inset-0 flex items-center justify-center pointer-events-none">
        <div className="max-w-md px-8 text-center space-y-2">
          <p className="text-sm font-medium text-foreground">暂无可显示的几何</p>
          <p className="text-xs leading-relaxed text-muted-foreground">选择设计候选或已有会话后显示真实路径与高程。</p>
          {emptyActions && (
            <div className="pointer-events-auto pt-2 flex flex-wrap items-center justify-center gap-2">
              {emptyActions}
            </div>
          )}
        </div>
      </div>
    )}
  </div>
}
