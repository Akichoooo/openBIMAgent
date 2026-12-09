import React, { useState } from "react"
import type { MunicipalState } from "@/services/api"
import type { MunicipalProblemItem } from "./municipalHelpers"
import { AlertTriangle, Eye, LockKeyhole, Sparkles, UnlockKeyhole, X } from "lucide-react"

export interface ContextualConflictCardProps {
  selectedId: string | null
  municipalState: MunicipalState | null
  problems: MunicipalProblemItem[]
  onClose: () => void
  onSavePatch: (nextCandidate: Record<string, any>, source?: string) => Promise<void>
  onToggleLock: (path: string, currentlyLocked: boolean) => Promise<void>
  onProposePreview: () => Promise<void>
  onEnableExistingPreview?: () => void
  onApplyPreview: () => Promise<void>
  onDiscardPreview: () => void
  hasPreview: boolean
  onJumpToProfile: () => void
  onOpenReview: () => void
  busy?: string
  rightChatOpen?: boolean
  chatWidth?: number
  isLgScreen?: boolean
}

function parseOptionalNumber(raw: string, fieldLabel: string): { ok: true; value: number | null } | { ok: false; error: string } {
  const trimmed = raw.trim()
  if (trimmed === "") return { ok: true, value: null }
  const num = Number(trimmed)
  if (!Number.isFinite(num)) {
    return { ok: false, error: `${fieldLabel} 必须是有效数值` }
  }
  return { ok: true, value: num }
}

interface EntityEditorBodyProps {
  selectedId: string
  municipalState: MunicipalState
  candidate: Record<string, any>
  nodeIdx: number
  segIdx: number
  obsIdx: number
  node: any
  seg: any
  obs: any
  relatedProblems: MunicipalProblemItem[]
  onClose: () => void
  onSavePatch: (nextCandidate: Record<string, any>, source?: string) => Promise<void>
  onToggleLock: (path: string, currentlyLocked: boolean) => Promise<void>
  onProposePreview: () => Promise<void>
  onEnableExistingPreview?: () => void
  onApplyPreview: () => Promise<void>
  onDiscardPreview: () => void
  hasPreview: boolean
  onJumpToProfile: () => void
  onOpenReview: () => void
  busy: string
  rightPx: number
}

const EntityEditorBody: React.FC<EntityEditorBodyProps> = ({
  selectedId,
  municipalState,
  candidate,
  nodeIdx,
  segIdx,
  obsIdx,
  node,
  seg,
  obs,
  relatedProblems,
  onClose,
  onSavePatch,
  onToggleLock,
  onProposePreview,
  onEnableExistingPreview,
  onApplyPreview,
  onDiscardPreview,
  hasPreview,
  onJumpToProfile,
  onOpenReview,
  busy,
  rightPx,
}) => {
  const [invertDraft, setInvertDraft] = useState<string>(() => (node?.invert_anchor_m != null ? String(node.invert_anchor_m) : ""))
  const [groundDraft, setGroundDraft] = useState<string>(() => (node?.ground_elevation_m != null ? String(node.ground_elevation_m) : ""))
  const [slopeDraft, setSlopeDraft] = useState<string>(() => (seg?.design_slope != null ? String(seg.design_slope) : ""))
  const [surfaceDraft, setSurfaceDraft] = useState<string>(() => seg?.surface_context || "driveway")
  const [validationError, setValidationError] = useState<string>("")

  const locks = municipalState.locks || []
  const isLocked = (path: string) => locks.some((l) => l.path === path)
  const proposal = municipalState.proposal
  const hasExistingPatches = !!(proposal?.patches?.length)

  const groundPath = `/nodes/${nodeIdx}/ground_elevation_m`
  const invertPath = `/nodes/${nodeIdx}/invert_anchor_m`
  const slopePath = `/segments/${segIdx}/design_slope`

  const handleSaveNode = async () => {
    setValidationError("")
    const next: Record<string, any> = structuredClone(candidate)
    if (!isLocked(groundPath)) {
      const parsedGround = parseOptionalNumber(groundDraft, "地面标高")
      if (!parsedGround.ok) {
        setValidationError(parsedGround.error)
        return
      }
      next.nodes[nodeIdx].ground_elevation_m = parsedGround.value
    }
    if (!isLocked(invertPath)) {
      const parsedInvert = parseOptionalNumber(invertDraft, "管底锚点")
      if (!parsedInvert.ok) {
        setValidationError(parsedInvert.error)
        return
      }
      next.nodes[nodeIdx].invert_anchor_m = parsedInvert.value
    }
    await onSavePatch(next, "correction")
  }

  const handleSaveSegment = async () => {
    setValidationError("")
    const next: Record<string, any> = structuredClone(candidate)
    if (!isLocked(slopePath)) {
      const parsedSlope = parseOptionalNumber(slopeDraft, "设计坡度")
      if (!parsedSlope.ok) {
        setValidationError(parsedSlope.error)
        return
      }
      next.segments[segIdx].design_slope = parsedSlope.value
    }
    next.segments[segIdx].surface_context = surfaceDraft
    await onSavePatch(next, "correction")
  }

  const handleSetBurial = async (method: "direct_buried" | "conduit") => {
    setValidationError("")
    const next: Record<string, any> = structuredClone(candidate)
    next.collision_context.obstacles[obsIdx].burial_method = method
    await onSavePatch(next, "correction")
  }

  return (
    <aside
      aria-label="构件就地处置卡"
      style={{ right: rightPx }}
      className="fixed top-16 z-20 w-[300px] max-w-[calc(100vw-32px)] rounded-2xl border border-border/80 bg-background/95 backdrop-blur-md shadow-xl p-3 text-xs space-y-2.5 transition-[right] duration-150"
    >
      <div className="flex items-center justify-between gap-2 border-b border-border/60 pb-2">
        <div className="font-semibold flex items-center gap-1.5 truncate">
          <span className="font-mono">{selectedId}</span>
          <span className="text-[11px] font-normal text-muted-foreground">
            {node ? "检查井" : seg ? `管段 ${seg.start_node_id}→${seg.end_node_id}` : "既有障碍物"}
          </span>
        </div>
        <button type="button" onClick={onClose} className="p-1 rounded hover:bg-muted text-muted-foreground" aria-label="关闭构件卡">
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      {/* Violations on selected entity */}
      {relatedProblems.length > 0 && (
        <div className="space-y-1.5 max-h-32 overflow-y-auto">
          {relatedProblems.map((p) => (
            <div key={p.id} className="rounded-lg border border-rose-500/40 bg-rose-500/5 p-2 space-y-0.5">
              <div className="font-medium text-rose-600 dark:text-rose-400 flex items-center gap-1">
                <AlertTriangle className="h-3 w-3 shrink-0" />
                <span>{p.ruleId}</span>
              </div>
              <p className="text-[11px] text-muted-foreground leading-snug">{p.detail}</p>
            </div>
          ))}
        </div>
      )}

      {validationError && (
        <div role="alert" className="rounded-md border border-destructive/50 bg-destructive/10 px-2 py-1 text-[11px] text-destructive">
          {validationError}
        </div>
      )}

      {/* Node Editor + Bidirectional Path Lock */}
      {node && (
        <div className="space-y-2">
          <div className="grid grid-cols-2 gap-2">
            <label className="space-y-1">
              <span className="text-[11px] text-muted-foreground flex items-center justify-between">
                <span>地面标高 (m)</span>
                <button
                  type="button"
                  disabled={!!busy}
                  onClick={() => onToggleLock(groundPath, isLocked(groundPath))}
                  className={`p-0.5 rounded ${isLocked(groundPath) ? "text-primary" : "text-muted-foreground hover:text-foreground"}`}
                  title="切换地面标高锁"
                  aria-label="切换地面标高锁"
                  aria-pressed={isLocked(groundPath)}
                >
                  {isLocked(groundPath) ? <LockKeyhole className="h-3 w-3" /> : <UnlockKeyhole className="h-3 w-3" />}
                </button>
              </span>
              <input
                type="number"
                step="any"
                value={groundDraft}
                onChange={(e) => setGroundDraft(e.target.value)}
                disabled={!!busy || isLocked(groundPath)}
                className="w-full rounded border border-input bg-background px-2 py-1 text-xs tabular-nums disabled:opacity-60"
              />
            </label>
            <label className="space-y-1">
              <span className="text-[11px] text-muted-foreground flex items-center justify-between">
                <span>管底锚点 (m)</span>
                <button
                  type="button"
                  disabled={!!busy}
                  onClick={() => onToggleLock(invertPath, isLocked(invertPath))}
                  className={`p-0.5 rounded ${isLocked(invertPath) ? "text-primary" : "text-muted-foreground hover:text-foreground"}`}
                  title="切换双向路径锁"
                  aria-label="切换管底锚点锁"
                  aria-pressed={isLocked(invertPath)}
                >
                  {isLocked(invertPath) ? <LockKeyhole className="h-3 w-3" /> : <UnlockKeyhole className="h-3 w-3" />}
                </button>
              </span>
              <input
                type="number"
                step="any"
                value={invertDraft}
                disabled={!!busy || isLocked(invertPath)}
                onChange={(e) => setInvertDraft(e.target.value)}
                placeholder="顺坡推算"
                className="w-full rounded border border-input bg-background px-2 py-1 text-xs tabular-nums disabled:opacity-60"
              />
            </label>
          </div>
          <button
            type="button"
            disabled={!!busy || (isLocked(groundPath) && isLocked(invertPath))}
            onClick={handleSaveNode}
            className="w-full py-1.5 rounded-lg bg-primary text-primary-foreground font-medium hover:opacity-90 disabled:opacity-50"
          >
            {busy === "保存并校核" ? "保存并重算中..." : "保存井位参数并重算"}
          </button>
        </div>
      )}

      {/* Segment Editor + Slope Lock */}
      {seg && (
        <div className="space-y-2">
          <div className="grid grid-cols-2 gap-2">
            <label className="space-y-1">
              <span className="text-[11px] text-muted-foreground flex items-center justify-between">
                <span>设计坡度</span>
                <button
                  type="button"
                  disabled={!!busy}
                  onClick={() => onToggleLock(slopePath, isLocked(slopePath))}
                  className={`p-0.5 rounded ${isLocked(slopePath) ? "text-primary" : "text-muted-foreground hover:text-foreground"}`}
                  title="切换坡度锁"
                  aria-label="切换坡度锁"
                  aria-pressed={isLocked(slopePath)}
                >
                  {isLocked(slopePath) ? <LockKeyhole className="h-3 w-3" /> : <UnlockKeyhole className="h-3 w-3" />}
                </button>
              </span>
              <input
                type="number"
                step="0.001"
                value={slopeDraft}
                disabled={!!busy || isLocked(slopePath)}
                onChange={(e) => setSlopeDraft(e.target.value)}
                className="w-full rounded border border-input bg-background px-2 py-1 text-xs tabular-nums disabled:opacity-60"
              />
            </label>
            <label className="space-y-1">
              <span className="text-[11px] text-muted-foreground">地表条件</span>
              <select
                value={surfaceDraft}
                disabled={!!busy}
                onChange={(e) => setSurfaceDraft(e.target.value)}
                className="w-full rounded border border-input bg-background px-2 py-1 text-xs"
              >
                <option value="driveway">车行道 (≥0.7m)</option>
                <option value="sidewalk">人行道 (≥0.6m)</option>
              </select>
            </label>
          </div>
          <button
            type="button"
            disabled={!!busy}
            onClick={handleSaveSegment}
            className="w-full py-1.5 rounded-lg bg-primary text-primary-foreground font-medium hover:opacity-90 disabled:opacity-50"
          >
            {busy === "保存并校核" ? "保存并重算中..." : "保存管段参数并重算"}
          </button>
        </div>
      )}

      {/* Obstacle quick attribute resolution */}
      {obs && (
        <div className="space-y-2">
          <div className="text-[11px] text-muted-foreground">
            类别：{obs.category || "未知"} · 类型：{obs.kind} · 埋设：{obs.burial_method || "未提供"}
          </div>
          {!obs.burial_method && obs.kind === "existing_pipe" && (
            <div className="flex gap-1.5">
              <button
                type="button"
                disabled={!!busy}
                onClick={() => handleSetBurial("direct_buried")}
                className="flex-1 py-1 rounded border border-amber-500/60 bg-amber-500/10 hover:bg-amber-500/20 font-medium"
              >
                设为直埋
              </button>
              <button
                type="button"
                disabled={!!busy}
                onClick={() => handleSetBurial("conduit")}
                className="flex-1 py-1 rounded border border-border hover:bg-muted"
              >
                设为管沟
              </button>
            </div>
          )}
        </div>
      )}

      {/* Ghost Diff Preview & Navigation Actions */}
      <div className="pt-1.5 border-t border-border/60 flex flex-wrap gap-1.5">
        {hasPreview && hasExistingPatches ? (
          <>
            <button
              type="button"
              disabled={!!busy}
              onClick={onApplyPreview}
              className="flex-1 py-1 px-2 rounded-lg bg-emerald-600 text-white font-medium hover:bg-emerald-700"
            >
              应用修复 ({proposal!.patches.length} 项)
            </button>
            <button
              type="button"
              onClick={onDiscardPreview}
              className="py-1 px-2 rounded-lg border border-border hover:bg-muted"
            >
              关闭预览
            </button>
          </>
        ) : hasExistingPatches && onEnableExistingPreview ? (
          <button
            type="button"
            disabled={!!busy}
            onClick={onEnableExistingPreview}
            className="flex-1 py-1 px-2 rounded-lg border border-emerald-500/60 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/10 font-medium flex items-center justify-center gap-1"
          >
            <Sparkles className="h-3 w-3" />
            <span>3D 预览已有补丁 ({proposal!.patches.length})</span>
          </button>
        ) : (
          <button
            type="button"
            disabled={!!busy}
            onClick={onProposePreview}
            className="flex-1 py-1 px-2 rounded-lg border border-primary/50 text-primary hover:bg-primary/10 font-medium flex items-center justify-center gap-1"
          >
            <Sparkles className="h-3 w-3" />
            <span>3D 幽灵预演修复</span>
          </button>
        )}
        <button
          type="button"
          onClick={onJumpToProfile}
          className="py-1 px-2 rounded-lg border border-border hover:bg-muted flex items-center gap-1"
          title="切到纵断面图查看"
        >
          <Eye className="h-3 w-3" />
          <span>纵断</span>
        </button>
        <button
          type="button"
          onClick={onOpenReview}
          className="py-1 px-2 rounded-lg border border-border hover:bg-muted"
          title="打开第 5 标签页完整合规台账"
        >
          台账 ↗
        </button>
      </div>
    </aside>
  )
}

export const ContextualConflictCard: React.FC<ContextualConflictCardProps> = ({
  selectedId,
  municipalState,
  problems,
  onClose,
  onSavePatch,
  onToggleLock,
  onProposePreview,
  onEnableExistingPreview,
  onApplyPreview,
  onDiscardPreview,
  hasPreview,
  onJumpToProfile,
  onOpenReview,
  busy = "",
  rightChatOpen = true,
  chatWidth = 388,
  isLgScreen = true,
}) => {
  const candidate = municipalState?.candidate
  const nodes: any[] = Array.isArray(candidate?.nodes) ? candidate.nodes : []
  const segs: any[] = Array.isArray(candidate?.segments) ? candidate.segments : []
  const obstacles: any[] = Array.isArray(candidate?.collision_context?.obstacles) ? candidate.collision_context.obstacles : []

  const nodeIdx = nodes.findIndex((n) => String(n.node_id) === selectedId)
  const segIdx = segs.findIndex((s) => String(s.segment_id) === selectedId)
  const obsIdx = obstacles.findIndex((o) => String(o.obstacle_id) === selectedId)

  const node = nodeIdx >= 0 ? nodes[nodeIdx] : null
  const seg = segIdx >= 0 ? segs[segIdx] : null
  const obs = obsIdx >= 0 ? obstacles[obsIdx] : null

  if (!selectedId || !municipalState || !candidate || (!node && !seg && !obs)) return null

  const relatedProblems = problems.filter((p) => p.objectIds.includes(selectedId))
  const rightPx = isLgScreen && rightChatOpen ? chatWidth + 24 : 16

  return (
    <EntityEditorBody
      key={`${selectedId}:${municipalState.revision}:${municipalState.candidate_sha256 || ""}`}
      selectedId={selectedId}
      municipalState={municipalState}
      candidate={candidate}
      nodeIdx={nodeIdx}
      segIdx={segIdx}
      obsIdx={obsIdx}
      node={node}
      seg={seg}
      obs={obs}
      relatedProblems={relatedProblems}
      onClose={onClose}
      onSavePatch={onSavePatch}
      onToggleLock={onToggleLock}
      onProposePreview={onProposePreview}
      onEnableExistingPreview={onEnableExistingPreview}
      onApplyPreview={onApplyPreview}
      onDiscardPreview={onDiscardPreview}
      hasPreview={hasPreview}
      onJumpToProfile={onJumpToProfile}
      onOpenReview={onOpenReview}
      busy={busy}
      rightPx={rightPx}
    />
  )
}
