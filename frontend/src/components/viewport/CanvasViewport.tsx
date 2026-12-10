import React, { useRef, useEffect, useState, useMemo, useCallback } from "react"
import { Button } from "@/components/ui/button"
import { Scene3D, type CameraBridge } from "./Scene3D"
import { parseSceneGeometry, pipeLabel, pipeReferenceLabel, type Point3, type SceneFrame } from "./sceneGeometry"
import { Grid, ArrowUpDown, RotateCw, Maximize2, Minimize2, Target } from "lucide-react"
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
    const label = (text: string, p: Point2, color = textColor) => {
      ctx.font = "12px ui-monospace, Consolas, monospace"
      const maxWidth = Math.max(80, Math.min(visibleW - 28, 420))
      let shown = text
      while (shown.length > 1 && ctx.measureText(shown).width > maxWidth) shown = shown.slice(0, -2) + "…"
      const width = ctx.measureText(shown).width
      const x = Math.max(10, Math.min(visibleW - width - 10, p[0]))
      const y = Math.max(60, Math.min(H - 65, p[1]))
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
      for (let i = 0; i <= 10; i++) {
        const x = Math.ceil(bounds.min[hx] / step) * step + i * step
        if (x > bounds.max[hx]) break
        ctx.beginPath(); ctx.moveTo(X(x), 76); ctx.lineTo(X(x), H - 72); ctx.stroke()
        ctx.fillText(`${x.toFixed(1)}`, X(x) + 4, H - 58)
      }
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
      const showDetail = !compactLabels || isSel || hasErr || hasWarn || isLocked
      if (showDetail) {
        label(
          compactLabels && !isSel ? `${pipe.id}${hasErr ? " · 碰撞" : hasWarn ? " · 待补" : ""}${isLocked ? " [LOCK]" : ""}` : `${pipeLabel(pipe)}${isLocked ? " [LOCK]" : ""}`,
          [mid[0] - 30, mid[1] + 22 + index % 3 * 18],
          strokeColor
        )
        if (!isPlan && (!compactLabels || isSel)) {
          label(`${pipeReferenceLabel(pipe)} Z ${points[0][2].toFixed(3)} → ${points[points.length - 1][2].toFixed(3)}m${pipe.invert ? ` · 内底 ${pipe.invert[0][2].toFixed(3)} → ${pipe.invert[pipe.invert.length - 1][2].toFixed(3)}m` : " · 内底未知"}`, [mid[0] - 30, mid[1] + 40 + index % 3 * 18])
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
        [top[0] + 8, top[1] - 16 - i % 2 * 18]
      )
      if (!isPlan && showDetail && n.ground !== null) label(`地面 ${n.ground.toFixed(2)}m`, [top[0] + 8, top[1] - 1 - i % 2 * 18])
    })
    hitTargetsRef.current = hits
  }, [viewMode, scene, previewScene, isDark, gridEnabled, exaggeration, hasData, horizontalAxis, selectedId, issueIds, warningIds, lockedIds, compactLabels, bounds, rightInset])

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
      />
    ) : (
      <canvas
        ref={canvasRef}
        onClick={interactive ? handleCanvasClick : undefined}
        className={`w-full h-full block ${interactive ? "cursor-crosshair" : "pointer-events-none"}`}
        aria-label={viewMode === "plan" ? "管网平面投影" : "管网高程正投影"}
      />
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
          <Button variant="outline" size="sm" className={toolClass} onClick={() => { resetCam(); render() }} title="适配全部几何" aria-label="适配全部几何"><Target className="h-4 w-4" /></Button>
          <Button variant="outline" size="sm" className={toolClass} onClick={toggleFullscreen} title={isFullscreen ? "退出全屏" : "全屏视口"} aria-label={isFullscreen ? "退出全屏" : "全屏视口"}>{isFullscreen ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}</Button>
        </div>
      )}
      {!hideTopChrome && (
        <div className="absolute bottom-3 left-3 right-3 z-10 pointer-events-none rounded border border-border bg-background/95 px-2 py-1 text-xs leading-relaxed text-muted-foreground">
          蓝色实体按轴线与 OD 绘制，红色高亮为冲突管段，绿色虚线为修复预览；参考线宽度及井位标记大小仅作示意。{viewMode === "prof" ? "绿色虚线为内底线。" : ""}{viewMode === "3d" ? `网格参考高程 ${scene.bounds.min[2].toFixed(2)}m。` : ""}
          {schematicCount > 0 && " 参考线缺少实体所需的物理尺寸或高程语义；DN 为公称值。"}
        </div>
      )}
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
