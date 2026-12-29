import React, { Suspense, useState, useEffect, useMemo, useRef, useCallback } from "react"
import { api, SessionItem, MunicipalState, eventSuggestsIrUpdate, type GatePillItem, type RunProjectionSnapshot, type RunProjectionViewpoint } from "@/services/api"
import { FloatingPromptPill } from "@/components/chat/FloatingPromptPill"
import { getSessionTitle } from "@/components/layout/Sidebar"
import { FloatingTopChrome, type WorkspaceViewMode } from "@/components/layout/FloatingTopChrome"
import { ViewportToolsOverlay } from "@/components/layout/ViewportToolsOverlay"
import { FloatingOutputCard } from "@/components/layout/FloatingOutputCard"
import { ContextualConflictCard } from "@/components/viewport/ContextualConflictCard"
import {
  extractMunicipalProblems,
  findFocusPointForIds,
  buildPreviewIrFromPatches,
  buildIrFromCandidate,
  resolveMunicipalDisplayIr,
  hydrateSnapshotsFromState,
  diffCandidates,
  type MunicipalProblemItem,
} from "@/components/viewport/municipalHelpers"
import type { Point3 } from "@/components/viewport/sceneGeometry"
import { CanvasViewport } from "@/components/viewport/CanvasViewport"
import type { CompareDim } from "@/components/viewport/CompareViewport"
import { VersionTrack, type RevisionSnapshot } from "@/components/viewport/VersionTrack"
import { ChatThread } from "@/components/chat/ChatThread"
import { NewTaskDialog } from "@/components/layout/NewTaskDialog"
import { Toaster } from "@/components/ui/sonner"
import { toast } from "sonner"
import { CommandPalette, type PaletteItem } from "@/components/chat/CommandPalette"
import { ErrorBoundary } from "@/components/chat/ErrorBoundary"
import { MunicipalWorkbench } from "@/components/viewport/MunicipalWorkbench"
import { emit, on } from "@/lib/events"
import { readBool, readNumber, readStored, writeStored } from "@/lib/storage"
import {
  applyTheme,
  readThemePreference,
  resolveIsDark,
  setThemePreference,
  subscribeSystemTheme,
  subscribeThemePreference,
} from "@/lib/theme"
import { hasStructuredWorkbench } from "@/lib/disciplines"

const CompareViewport = React.lazy(() =>
  import("@/components/viewport/CompareViewport").then((m) => ({ default: m.CompareViewport }))
)
const TraceTimeline = React.lazy(() =>
  import("@/components/trace/TraceTimeline").then((m) => ({ default: m.TraceTimeline }))
)
const SettingsDialog = React.lazy(() =>
  import("@/components/settings/SettingsDialog").then((m) => ({ default: m.SettingsDialog }))
)
const AuditDialog = React.lazy(() =>
  import("@/components/chat/AuditDialog").then((m) => ({ default: m.AuditDialog }))
)

const VALID_VIEW_MODES: WorkspaceViewMode[] = ["3d", "plan", "prof", "compare", "trace", "review"]

function readHashRoute(): { sessionId: string | null; viewMode: WorkspaceViewMode | null } {
  if (typeof window === "undefined") return { sessionId: null, viewMode: null }
  const raw = window.location.hash.replace(/^#/, "")
  if (!raw) return { sessionId: null, viewMode: null }
  const params = new URLSearchParams(raw)
  const s = params.get("s") || raw.trim() || null
  const vRaw = params.get("v") as WorkspaceViewMode | null
  return {
    sessionId: s,
    viewMode: vRaw && VALID_VIEW_MODES.includes(vRaw) ? vRaw : null,
  }
}

export default function App() {
  const [currentSessionId, setCurrentSessionId] = useState<string | null>(() => readHashRoute().sessionId)
  const [currentSession, setCurrentSession] = useState<SessionItem | null>(null)
  const [viewMode, setViewMode] = useState<WorkspaceViewMode>(() => readHashRoute().viewMode || "3d")
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settingsTab, setSettingsTab] = useState<string>("appearance")
  const [settingsModel, setSettingsModel] = useState<string | undefined>(undefined)

  // 智能体全局运行状态
  const [agentStatus, setAgentStatus] = useState({
    running: false,
    currentModel: "",
    pendingApprovals: 0,
    pendingQuestions: 0,
  })

  // 右侧浮动对话卡片折叠与全宽对话聚焦切换
  // 默认收起：画布为王（D 方案），对话按需展开；已保存的偏好优先
  const [showRightChat, setShowRightChat] = useState<boolean>(() => readBool("openbim_panel_right", false))
  // 全宽对话工坊焦点模式 (与 D 画布为王一键互切)
  const [chatFocusMode, setChatFocusMode] = useState<boolean>(() => readBool("openbim_chat_focus", false))

  const toggleChatFocus = () => {
    setChatFocusMode((prev) => {
      const next = !prev
      writeStored("openbim_chat_focus", String(next))
      return next
    })
  }
  const [sessionEvents, setSessionEvents] = useState<any[]>([])

  const toggleRightChat = () => {
    setShowRightChat((prev) => {
      const next = !prev
      writeStored("openbim_panel_right", String(next))
      return next
    })
  }

  // 右侧浮动对话卡片宽度持久化与左侧边缘拖拽调整
  const [chatWidth, setChatWidth] = useState<number>(() => readNumber("openbim_chat_width", 388, 340, 680))

  useEffect(() => {
    writeStored("openbim_chat_width", String(chatWidth))
  }, [chatWidth])

  const startDraggingRight = (e: React.PointerEvent) => {
    e.preventDefault()
    const target = e.currentTarget as HTMLElement
    const startX = e.clientX
    const startW = chatWidth
    try {
      target.setPointerCapture(e.pointerId)
    } catch {
      // 某些环境不支持指针捕获，退化为 window 监听
    }

    const onMove = (moveEvent: PointerEvent) => {
      const delta = startX - moveEvent.clientX
      setChatWidth(Math.max(340, Math.min(680, startW + delta)))
    }

    const onUp = () => {
      window.removeEventListener("pointermove", onMove)
      window.removeEventListener("pointerup", onUp)
      window.removeEventListener("pointercancel", onUp)
      document.body.style.removeProperty("cursor")
      document.body.style.removeProperty("user-select")
    }

    document.body.style.cursor = "col-resize"
    document.body.style.userSelect = "none"
    window.addEventListener("pointermove", onMove)
    window.addEventListener("pointerup", onUp)
    window.addEventListener("pointercancel", onUp)
  }

  const handleOpenSettings = (tab = "appearance", modelId?: string) => {
    setSettingsTab(tab)
    setSettingsModel(modelId)
    setSettingsOpen(true)
  }
  const [newTaskOpen, setNewTaskOpen] = useState(false)
  const [refreshTrigger, setRefreshTrigger] = useState(0)
  const [irData, setIrData] = useState<any>(null)
  const [irSessionId, setIrSessionId] = useState<string | null>(null)
  const [municipalModel, setMunicipalModel] = useState<{ sessionId: string; ir: any } | null>(null)
  const [municipalState, setMunicipalState] = useState<MunicipalState | null>(null)
  const [municipalCheckedSession, setMunicipalCheckedSession] = useState<string | null>(null)
  const [municipalBusy, setMunicipalBusy] = useState("")
  const [autoRefining, setAutoRefining] = useState(false)
  const [selectedObjectId, setSelectedObjectId] = useState<string | null>(null)
  const [focusTarget, setFocusTarget] = useState<Point3 | null>(null)
  const [focusSeq, setFocusSeq] = useState(0)
  const [projection, setProjection] = useState<RunProjectionSnapshot | null>(null)
  const [activeViewpoint, setActiveViewpoint] = useState<RunProjectionViewpoint | null>(null)
  const [queuedPrompt, setQueuedPrompt] = useState<{ text: string; seq: number } | null>(null)
  const [previewPatches, setPreviewPatches] = useState<{ path: string; value: any }[] | null>(null)
  const [gridEnabled, setGridEnabled] = useState(true)
  const [exagEnabled, setExagEnabled] = useState(true)
  const [spinEnabled, setSpinEnabled] = useState(false)
  const [cameraResetKey, setCameraResetKey] = useState(0)
  const [compactLabels, setCompactLabels] = useState(true)
  const [isFullscreen, setIsFullscreen] = useState(false)
  const [isLgScreen, setIsLgScreen] = useState(() => (typeof window !== "undefined" ? window.innerWidth >= 1024 : true))
  const [isXlScreen, setIsXlScreen] = useState(() => (typeof window !== "undefined" ? window.innerWidth >= 1280 : true))
  const [isReviewSplitScreen, setIsReviewSplitScreen] = useState(() => (typeof window !== "undefined" ? window.innerWidth >= 1440 : true))
  // 版本快照：只记录本会话真实出现过的 revision，用于纠偏前后对比
  const [snapshotBook, setSnapshotBook] = useState<{ sessionId: string | null; revisions: Record<number, RevisionSnapshot> }>({
    sessionId: null,
    revisions: {},
  })
  const [comparePick, setComparePick] = useState<{ sessionId: string | null; before: number | null; after: number | null }>({
    sessionId: null,
    before: null,
    after: null,
  })
  const [compareSplit, setCompareSplit] = useState(50)
  const [compareDim, setCompareDim] = useState<CompareDim>("3d")
  // 导出菜单 → 复核台导出面板（绑定 sessionId 与确认门禁，区分 Vectorworks / Blender 两种宿主）
  const [exportRequest, setExportRequest] = useState<{ sessionId: string | null; host: "vectorworks" | "blender"; seq: number; scrollOnly?: boolean } | null>(null)
  const autoImportAttemptedRef = useRef<string | null>(null)
  const viewportContainerRef = useRef<HTMLElement | null>(null)
  const currentSessionIdRef = useRef<string | null>(currentSessionId)
  const municipalStateRef = useRef<MunicipalState | null>(municipalState)

  useEffect(() => {
    currentSessionIdRef.current = currentSessionId
    municipalStateRef.current = municipalState
  })

  // 同步后端统一 RunProjection（保证实时 SSE、门禁状态带、固钉待办槽与历史回放同源）
  useEffect(() => {
    if (!currentSessionId) return
    let cancelled = false
    api
      .getSessionProjection(currentSessionId)
      .then((snap) => {
        if (!cancelled) setProjection(snap)
      })
      .catch(() => {
        // 离线或旧接口未就绪时由前端 municipalState 兜底渲染门禁带
      })
    return () => {
      cancelled = true
    }
  }, [currentSessionId, sessionEvents.length, municipalState?.revision, refreshTrigger])
  const activeProjection = currentSessionId && projection?.session_id === currentSessionId ? projection : null

  const handleFocusGate = useCallback(
    (gate: GatePillItem) => {
      const vps = activeProjection?.candidate_summary?.viewpoints || []
      const match =
        vps.find((v) => (gate.id === "vision" ? true : v.status === "fail" || v.status === "unknown")) || vps[0] || null
      if (match?.focus_center_m) {
        setActiveViewpoint(match)
        setFocusTarget(match.focus_center_m)
        setFocusSeq((s) => s + 1)
        setViewMode("3d")
        setChatFocusMode(false)
        if (match.object_ids[0]) setSelectedObjectId(match.object_ids[0])
        toast.info(`已飞镜到冲突视点：${match.rule_id || gate.label}`)
      } else if (gate.id === "delivery" || gate.id === "locks_approval") {
        setViewMode("review")
        setChatFocusMode(false)
      }
    },
    [activeProjection],
  )

  const handleResolveLock = useCallback(
    async (path: string, decision: "keep" | "unlock") => {
      if (!currentSessionId || !municipalState) return
      setMunicipalBusy("reconfirm_locks")
      try {
        const res = await api.reconfirmMunicipalLocks(currentSessionId, {
          base_revision: municipalState.revision,
          candidate_sha256: municipalState.candidate_sha256,
          decisions: { [path]: decision },
        })
        setMunicipalState(res.state)
        setRefreshTrigger((c) => c + 1)
        toast.success(decision === "keep" ? `已续认旧锁 ${path}` : `已解除冲突锁 ${path}`)
      } catch (err: any) {
        toast.error(err?.message || "旧锁复核失败")
      } finally {
        setMunicipalBusy("")
      }
    },
    [currentSessionId, municipalState],
  )

  const handleQuickGlobalOptimize = useCallback(async () => {
    if (!currentSessionId) {
      toast.info("请先新建或选择一个市政工程会话")
      return
    }
    setMunicipalBusy("optimize_global")
    try {
      const res = await api.optimizeMunicipalGlobal(currentSessionId)
      if (res.feasible && Array.isArray(res.patches) && res.patches.length > 0) {
        setPreviewPatches(res.patches)
        toast.success(`HiGHS MILP 全局最优解已预览（${res.patches.length} 项参数优化，造价=${res.objective_cost}）`)
      } else if (!res.feasible) {
        toast.error(res.notes || "全局约束不可满足，请查看 Unsat Core")
      } else {
        toast.info("当前方案已处于全局最优区间")
      }
    } catch (err: any) {
      toast.error(err?.message || "全局优化请求失败")
    } finally {
      setMunicipalBusy("")
    }
  }, [currentSessionId])

  const handleQuickHydraulicCheck = useCallback(async () => {
    if (!currentSessionId) {
      toast.info("请先新建或选择一个市政工程会话")
      return
    }
    setMunicipalBusy("hydraulic_check")
    try {
      const res = await api.checkMunicipalHydraulics(currentSessionId)
      if (res.ok) {
        toast.success(res.summary || "多管径动态波水力校核通过")
      } else {
        toast.warning(res.summary || "水力校核存在充满度/流速/回水超限项")
      }
    } catch (err: any) {
      toast.error(err?.message || "水力校核请求失败")
    } finally {
      setMunicipalBusy("")
    }
  }, [currentSessionId])

  useEffect(() => {
    const onFsChange = () => setIsFullscreen(document.fullscreenElement === viewportContainerRef.current)
    document.addEventListener("fullscreenchange", onFsChange)
    return () => document.removeEventListener("fullscreenchange", onFsChange)
  }, [])

  const toggleViewportFullscreen = async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen?.()
      else await viewportContainerRef.current?.requestFullscreen?.()
    } catch {
      // Fullscreen may be blocked in embedded views
    }
  }

  useEffect(() => {
    const narrow = window.matchMedia("(max-width: 1023px)")
    const adapt = () => {
      setIsLgScreen(!narrow.matches)
      setIsXlScreen(window.innerWidth >= 1280)
      setIsReviewSplitScreen(window.innerWidth >= 1440)
      if (narrow.matches) {
        setShowRightChat(false)
      } else {
        // 窄屏收起后回到宽屏时恢复用户上次的选择（不能永久吃掉偏好）
        setShowRightChat(readBool("openbim_panel_right", false))
      }
    }
    adapt()
    narrow.addEventListener("change", adapt)
    window.addEventListener("resize", adapt)
    return () => {
      narrow.removeEventListener("change", adapt)
      window.removeEventListener("resize", adapt)
    }
  }, [])
  const sessionIr = irSessionId === currentSessionId ? irData : null
  const displayedIr = municipalModel?.sessionId === currentSessionId ? municipalModel.ir : sessionIr
  const activeMunicipalState = useMemo(
    () => (municipalState?.session_id === currentSessionId ? municipalState : null),
    [municipalState, currentSessionId]
  )

  const problemSummary = useMemo(() => extractMunicipalProblems(activeMunicipalState), [activeMunicipalState])
  const previewIrData = useMemo(() => {
    if (!previewPatches?.length || !activeMunicipalState?.candidate) return null
    return buildPreviewIrFromPatches(activeMunicipalState.candidate, previewPatches, displayedIr)
  }, [previewPatches, activeMunicipalState, displayedIr])

  const recordLiveSnapshot = useCallback((next: MunicipalState | null) => {
    if (!next?.session_id) return
    const sid = next.session_id
    const rev = next.revision
    setSnapshotBook((prev) => {
      const base = prev.sessionId === sid ? prev.revisions : {}
      const matchingHist = [...(next.history || [])].reverse().find((h) => h && Number(h.revision) === rev)
      const patchList = Array.isArray(matchingHist?.patches)
        ? matchingHist.patches
        : Array.isArray(matchingHist?.applied_patches)
          ? matchingHist.applied_patches
          : null
      const snapshot: RevisionSnapshot = {
        revision: rev,
        candidate: structuredClone(next.candidate ?? null),
        compiled_ir: structuredClone(next.validation?.compiled_ir ?? null),
        problems: extractMunicipalProblems(next).items.length,
        executable: !!next.validation?.executable,
        patchCount: patchList ? patchList.length : base[rev]?.patchCount,
        at: String(matchingHist?.at || new Date().toISOString()),
        action: String(matchingHist?.action || ""),
        source: String(matchingHist?.source || ""),
      }
      return { sessionId: sid, revisions: { ...base, [rev]: snapshot } }
    })
  }, [])

  const snapshots = useMemo(() => {
    const live = snapshotBook.sessionId === currentSessionId ? snapshotBook.revisions : {}
    return hydrateSnapshotsFromState(activeMunicipalState, live)
  }, [activeMunicipalState, snapshotBook, currentSessionId])

  const effectiveAfterRevision = useMemo(() => {
    if (snapshots.length === 0) return null
    if (comparePick.sessionId === currentSessionId && comparePick.after !== null && snapshots.some((s) => s.revision === comparePick.after)) {
      return comparePick.after
    }
    return snapshots[snapshots.length - 1].revision
  }, [snapshots, comparePick, currentSessionId])

  const effectiveBeforeRevision = useMemo(() => {
    if (snapshots.length < 2) return null
    if (comparePick.sessionId === currentSessionId && comparePick.before !== null && snapshots.some((s) => s.revision === comparePick.before)) {
      return comparePick.before
    }
    return snapshots[snapshots.length - 2].revision
  }, [snapshots, comparePick, currentSessionId])

  const beforeSnap = useMemo(
    () => snapshots.find((s) => s.revision === effectiveBeforeRevision) ?? null,
    [snapshots, effectiveBeforeRevision]
  )
  const afterSnap = useMemo(
    () => snapshots.find((s) => s.revision === effectiveAfterRevision) ?? null,
    [snapshots, effectiveAfterRevision]
  )

  const irOfSnapshot = useCallback(
    (snap: RevisionSnapshot | null) => {
      if (!snap) return null
      if (snap.compiled_ir) {
        return { ...snap.compiled_ir, preview_collision_context: snap.candidate?.collision_context }
      }
      // 校核未通过时没有 compiled_ir：按候选真实字段推导几何（不伪造物理尺寸）
      return buildIrFromCandidate(snap.candidate, sessionIr)
    },
    [sessionIr]
  )

  const compareDiffs = useMemo(
    () => (beforeSnap && afterSnap ? diffCandidates(beforeSnap.candidate, afterSnap.candidate) : []),
    [beforeSnap, afterSnap]
  )

  const beforeIr = useMemo(() => irOfSnapshot(beforeSnap), [irOfSnapshot, beforeSnap])
  const afterIr = useMemo(() => irOfSnapshot(afterSnap), [irOfSnapshot, afterSnap])

  // 画布右侧被浮动对话卡遮挡的宽度：仅 ≥1280 宽屏让位，中小屏对话卡悬浮覆盖不挤压画布主体
  const canvasInset = isXlScreen && showRightChat && !chatFocusMode ? chatWidth + 24 : 0

  const applyExternalMunicipalState = useCallback((next: MunicipalState, broadcast = false) => {
    if (!next?.session_id || next.session_id !== currentSessionIdRef.current) return
    setMunicipalState(next)
    recordLiveSnapshot(next)
    setPreviewPatches(null)
    const nextDisplayIr = resolveMunicipalDisplayIr(next)
    setMunicipalModel(nextDisplayIr ? { sessionId: next.session_id, ir: nextDisplayIr } : null)
    if (broadcast) {
      emit("municipal-external-state", { sessionId: next.session_id, state: next })
    }
  }, [recordLiveSnapshot])

  useEffect(() => {
    return on("municipal-updated", (detail) => {
      if (!detail?.state) return
      if (detail.sessionId === currentSessionId && detail.state.session_id === currentSessionId) {
        setMunicipalState(detail.state)
        recordLiveSnapshot(detail.state)
        setPreviewPatches(null)
      }
    })
  }, [currentSessionId, recordLiveSnapshot])

  useEffect(() => {
    let cancelled = false
    const sid = currentSessionId
    const resetTimer = window.setTimeout(() => {
      if (cancelled) return
      setSelectedObjectId(null)
      setFocusTarget(null)
      setPreviewPatches(null)
      if (!sid) {
        setMunicipalState(null)
        setMunicipalCheckedSession(null)
      }
    }, 0)
    if (!sid) {
      return () => {
        cancelled = true
        window.clearTimeout(resetTimer)
      }
    }
    api.getMunicipal(sid)
      .then((res) => {
        if (cancelled || currentSessionIdRef.current !== sid) return
        setMunicipalCheckedSession(sid)
        if (res?.state) {
          setMunicipalState(res.state)
          recordLiveSnapshot(res.state)
          const loadedIr = resolveMunicipalDisplayIr(res.state)
          setMunicipalModel(loadedIr ? { sessionId: sid, ir: loadedIr } : null)
        } else {
          setMunicipalState(null)
        }
      })
      .catch(() => {
        if (!cancelled && currentSessionIdRef.current === sid) {
          setMunicipalCheckedSession(sid)
          setMunicipalState(null)
        }
      })
    return () => {
      cancelled = true
      window.clearTimeout(resetTimer)
    }
  }, [currentSessionId, recordLiveSnapshot])

  useEffect(() => {
    const sid = currentSessionId
    if (
      !sid ||
      municipalCheckedSession !== sid ||
      activeMunicipalState !== null ||
      !sessionIr?.segments?.length ||
      municipalBusy ||
      autoImportAttemptedRef.current === sid
    ) {
      return
    }
    if (currentSession?.playbook && currentSession.playbook !== "municipal_utility") return
    autoImportAttemptedRef.current = sid
    api.municipalAction(sid, "import-ir", { base_revision: 0, compiled_ir: sessionIr })
      .then((res) => {
        if (res?.state && currentSessionIdRef.current === sid) applyExternalMunicipalState(res.state)
      })
      .catch(() => {})
  }, [currentSessionId, municipalCheckedSession, activeMunicipalState, sessionIr, municipalBusy, currentSession?.playbook, applyExternalMunicipalState])

  const focusObjectOnCanvas = (objectIds: string[], opts?: { stayInCompare?: boolean }) => {
    const primary = objectIds[0] || null
    setSelectedObjectId(primary)
    const stayInCompare = !!opts?.stayInCompare && viewMode === "compare"
    const pt = stayInCompare
      ? findFocusPointForIds(afterIr || beforeIr || displayedIr, afterSnap?.candidate || beforeSnap?.candidate, objectIds)
      : findFocusPointForIds(displayedIr, activeMunicipalState?.candidate, objectIds)
    if (pt) {
      setFocusTarget(pt)
      setFocusSeq((s) => s + 1)
    }
    if (!stayInCompare && (viewMode === "review" || viewMode === "trace" || viewMode === "compare")) {
      setViewMode("3d")
    }
  }

  const handleSaveMunicipalPatch = async (nextCandidate: Record<string, any>, source = "correction") => {
    const sid = currentSessionId
    const state = activeMunicipalState
    if (!sid || !state) return
    setMunicipalBusy("保存并校核")
    try {
      const res = await api.saveMunicipal(sid, {
        base_revision: state.revision,
        candidate_sha256: state.candidate_sha256,
        candidate: nextCandidate,
        source,
      })
      if (res?.state && currentSessionIdRef.current === sid) {
        applyExternalMunicipalState(res.state)
        toast.success(res.state.validation?.executable ? "已保存并全部通过合规校验" : "已保存修改并刷新校核")
      }
    } catch (e: any) {
      if (currentSessionIdRef.current === sid) toast.error("保存失败: " + e.message)
    } finally {
      if (currentSessionIdRef.current === sid) setMunicipalBusy("")
    }
  }

  const handleQuickFixBurial = async (obstacleId: string, burialMethod: "direct_buried" | "conduit") => {
    if (!activeMunicipalState?.candidate) return
    const next = structuredClone(activeMunicipalState.candidate)
    const obs = next?.collision_context?.obstacles
    if (!Array.isArray(obs)) return
    const idx = obs.findIndex((o: any) => String(o.obstacle_id) === obstacleId)
    if (idx < 0) return
    obs[idx].burial_method = burialMethod
    await handleSaveMunicipalPatch(next, "preference")
  }

  const handleToggleLock = async (path: string, currentlyLocked: boolean) => {
    const sid = currentSessionId
    const state = activeMunicipalState
    if (!sid || !state) return
    setMunicipalBusy(currentlyLocked ? "解锁参数" : "锁定参数")
    try {
      const res = await api.municipalAction(sid, "lock", {
        base_revision: state.revision,
        candidate_sha256: state.candidate_sha256,
        path,
        locked: !currentlyLocked,
      })
      if (res?.state && currentSessionIdRef.current === sid) {
        applyExternalMunicipalState(res.state)
        toast.success(!currentlyLocked ? `已锁定 ${path}` : `已解锁 ${path}`)
      }
    } catch (e: any) {
      if (currentSessionIdRef.current === sid) toast.error("锁操作失败: " + e.message)
    } finally {
      if (currentSessionIdRef.current === sid) setMunicipalBusy("")
    }
  }

  const handleProposePreview = async () => {
    const sid = currentSessionId
    const state = activeMunicipalState
    if (!sid || !state) return
    setMunicipalBusy("生成方案预览")
    try {
      const res = await api.municipalAction(sid, "propose", {
        base_revision: state.revision,
        candidate_sha256: state.candidate_sha256,
      })
      if (res?.state && currentSessionIdRef.current === sid) {
        applyExternalMunicipalState(res.state)
        const patches = res.state.proposal?.patches || []
        if (patches.length > 0) {
          setPreviewPatches(patches)
          toast.success(`已生成 ${patches.length} 项预览补丁，视口中绿色虚线为预览轨迹`)
        } else {
          toast.info("当前没有可自动生成的安全补丁，请先补充未知条件或解锁冲突段")
        }
      }
    } catch (e: any) {
      if (currentSessionIdRef.current === sid) toast.error("生成预览失败: " + e.message)
    } finally {
      if (currentSessionIdRef.current === sid) setMunicipalBusy("")
    }
  }

  const handleApplyPreview = async () => {
    const sid = currentSessionId
    const state = activeMunicipalState
    if (!sid || !state?.proposal?.proposal_id) return
    setMunicipalBusy("应用修复")
    try {
      const res = await api.municipalAction(sid, "apply", {
        base_revision: state.revision,
        candidate_sha256: state.candidate_sha256,
        proposal_id: state.proposal.proposal_id,
      })
      if (res?.state && currentSessionIdRef.current === sid) {
        applyExternalMunicipalState(res.state)
        toast.success("已应用修复方案并完成确定性复核")
      }
    } catch (e: any) {
      if (currentSessionIdRef.current === sid) toast.error("应用修复失败: " + e.message)
    } finally {
      if (currentSessionIdRef.current === sid) setMunicipalBusy("")
    }
  }

  const handleAutoRefine = async () => {
    const sid = currentSessionId
    const state = activeMunicipalState
    if (!sid || !state || autoRefining) return
    setAutoRefining(true)
    try {
      const res = await api.autoRefineMunicipal(sid, {
        base_revision: state.revision,
        candidate_sha256: state.candidate_sha256,
        reason: "floating_auto_refine",
      })
      if (res?.state && currentSessionIdRef.current === sid) {
        applyExternalMunicipalState(res.state)
        const ar = res.auto_refine
        const appliedCount = Array.isArray(ar?.applied_patches) ? ar.applied_patches.length : 0
        const rounds = typeof ar?.rounds_completed === "number" ? ar.rounds_completed : 0
        const isExec = Boolean(res.state.validation?.executable)
        const remaining = extractMunicipalProblems(res.state).items.length
        if (ar?.rolled_back) {
          toast.warning(ar.rollback_reason || "CEGIS 自愈检测到指标退化，已安全回滚本轮补丁")
        } else if (isExec) {
          toast.success(
            appliedCount > 0
              ? `CEGIS 自愈完成（${Math.max(1, rounds)} 轮，应用 ${appliedCount} 项补丁），全部硬约束已通过`
              : "当前管网已满足全部硬约束，无需额外修补"
          )
        } else if (appliedCount > 0) {
          toast.info(`已应用 ${appliedCount} 项自愈补丁，仍余 ${remaining} 项需补充条件或手动核对`)
        } else {
          toast.info("未找到可自动消除的新补丁，请核对锁定参数或补充未知工程条件")
        }
      }
    } catch (e: any) {
      if (currentSessionIdRef.current === sid) toast.error("CEGIS 自愈失败: " + e.message)
    } finally {
      setAutoRefining(false)
    }
  }

  const handleQuickExportVectorworks = async (opts?: { retryOf?: string }) => {
    const sid = currentSessionId
    const state = activeMunicipalState
    if (!sid || !state) return
    if (!state.confirmation) {
      toast.info("请先在「复核与导出」核对未检查范围与视觉结果，并完成人工确认")
      setChatFocusMode(false)
      setViewMode("review")
      return
    }
    setMunicipalBusy("导出至 Vectorworks")
    try {
      const exp = await api.municipalAction(sid, "export", {
        base_revision: state.revision,
        candidate_sha256: state.candidate_sha256,
        host: "vectorworks",
        confirm: true,
        ...(opts?.retryOf ? { retry_of: opts.retryOf } : {}),
      })
      if (exp?.state && currentSessionIdRef.current === sid) {
        applyExternalMunicipalState(exp.state)
        const st = exp.state.delivery?.status
        if (st === "completed") {
          toast.success("Vectorworks 导出与校验已完成")
        } else if (st === "partial") {
          toast.info("Vectorworks 已部分完成，请前往复核页查看分层回执")
        } else {
          toast.error(`Vectorworks 导出未完成：${exp.state.delivery?.error || st || "未知错误"}`)
        }
      }
    } catch (e: any) {
      if (currentSessionIdRef.current === sid) toast.error("导出失败: " + e.message)
    } finally {
      if (currentSessionIdRef.current === sid) setMunicipalBusy("")
    }
  }

  const handleAutoSyncCandidateFromChat = async (candidate: Record<string, any>, targetSessionId?: string) => {
    const sid = targetSessionId || currentSessionIdRef.current
    if (!sid) return
    const latestState = municipalStateRef.current?.session_id === sid ? municipalStateRef.current : null
    try {
      const res = await api.saveMunicipal(sid, {
        base_revision: latestState?.revision || 0,
        candidate_sha256: latestState?.candidate_sha256,
        candidate,
        source: "requirement_change",
      })
      if (res?.state) {
        applyExternalMunicipalState(res.state)
        toast.success("已将对话生成的管网导入 3D 视口与合规校核")
      }
    } catch (e: any) {
      toast.error("导入对话管网失败: " + (e?.message || "格式不满足市政校核契约"))
    }
  }
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [paletteQuery, setPaletteQuery] = useState("")
  const [auditOpen, setAuditOpen] = useState(false)
  // Context 预算(ChatThread 上报 → Header 预算条;pi-mono 范式)
  const [ctxUsage, setCtxUsage] = useState({ used: 0, ctx: 0 })
  const handleUsageChange = useCallback((used: number, ctx: number) => {
    setCtxUsage((prev) => (prev.used === used && prev.ctx === ctx ? prev : { used, ctx }))
  }, [])
  const handleStatusChange = useCallback(
    (next: { running: boolean; currentModel: string; pendingApprovals: number; pendingQuestions?: number }) => {
      setAgentStatus((prev) => {
        const nextQ = next.pendingQuestions ?? prev.pendingQuestions
        return prev.running === next.running &&
          prev.currentModel === next.currentModel &&
          prev.pendingApprovals === next.pendingApprovals &&
          prev.pendingQuestions === nextQ
          ? prev
          : { running: next.running, currentModel: next.currentModel, pendingApprovals: next.pendingApprovals, pendingQuestions: nextQ }
      })
    },
    []
  )
  const handleEventsChange = useCallback((evs: any[]) => {
    setSessionEvents((prev) => (prev === evs ? prev : evs))
  }, [])
  const [showCtxUsage, setShowCtxUsage] = useState<boolean>(() => readBool("wb_show_ctx_usage", true))
  const [paletteSessions, setPaletteSessions] = useState<SessionItem[]>([])

  useEffect(() => {
    return on("wb-settings-change", () => {
      setShowCtxUsage(readBool("wb_show_ctx_usage", true))
    })
  }, [])

  // Theme —— 单一来源 lib/theme.ts（App 顶栏开关与「设置 → 外观」共用），同时启动恢复字号偏好
  const [isDark, setIsDark] = useState<boolean>(() => resolveIsDark(readThemePreference()))

  useEffect(() => {
    applyTheme(readThemePreference())
    const savedFontSize = readStored("openbim_font_size")
    if (savedFontSize) document.body.style.fontSize = savedFontSize
    const offPref = subscribeThemePreference((pref) => {
      setIsDark(applyTheme(pref))
    })
    const offSystem = subscribeSystemTheme(() => {
      if (readThemePreference() === "system") setIsDark(applyTheme("system"))
    })
    return () => {
      offPref()
      offSystem()
    }
  }, [])

  const toggleTheme = () => {
    setThemePreference(isDark ? "light" : "dark")
  }

  // 容错:网络断开/恢复提示(离线时 agent 调用可能失败)
  useEffect(() => {
    const on = () => toast.success("网络已恢复")
    const off = () => toast.error("网络已断开：agent 调用可能失败，视图为本地缓存")
    window.addEventListener("online", on)
    window.addEventListener("offline", off)
    return () => {
      window.removeEventListener("online", on)
      window.removeEventListener("offline", off)
    }
  }, [])

  // Load initial session if available (URL hash 指定的会话优先，不被默认首会话覆盖)
  useEffect(() => {
    const init = async () => {
      try {
        const sessions = await api.listSessions()
        const active = sessions.filter((s) => !s.archived)
        const hashSid = readHashRoute().sessionId
        if (hashSid && active.some((s) => s.session_id === hashSid)) {
          const found = active.find((s) => s.session_id === hashSid)!
          setCurrentSessionId(found.session_id)
          currentSessionIdRef.current = found.session_id
          setCurrentSession(found)
        } else if (active.length > 0 && !currentSessionIdRef.current) {
          setCurrentSessionId(active[0].session_id)
          setCurrentSession(active[0])
        }
      } catch (e) {
        console.error("Failed to load initial session:", e)
      }
    }
    init()
  }, [])

  // 路由状态同步到 URL hash（#s=<sessionId>&v=<viewMode>），刷新/分享链接后可复原现场
  useEffect(() => {
    const params = new URLSearchParams()
    if (currentSessionId) params.set("s", currentSessionId)
    params.set("v", viewMode)
    const nextHash = `#${params.toString()}`
    if (window.location.hash !== nextHash) {
      try { window.history.replaceState(null, "", nextHash) } catch {}
    }
  }, [currentSessionId, viewMode])

  useEffect(() => {
    const onHashChange = () => {
      const route = readHashRoute()
      if (route.sessionId && route.sessionId !== currentSessionIdRef.current) {
        setCurrentSessionId(route.sessionId)
        currentSessionIdRef.current = route.sessionId
      }
      if (route.viewMode) {
        setViewMode(route.viewMode)
        setChatFocusMode(false)
      }
    }
    window.addEventListener("hashchange", onHashChange)
    return () => window.removeEventListener("hashchange", onHashChange)
  }, [])

  // When currentSessionId changes, update currentSession object
  useEffect(() => {
    if (!currentSessionId) return
    api.listSessions().then((list) => {
      const found = list.find((s) => s.session_id === currentSessionId)
      if (found) setCurrentSession(found)
    })
  }, [currentSessionId, refreshTrigger])

  // 创建纯净空白新对话（支持指定 workspace / playbook 及交互入口动作）
  const handleNewChat = async (
    param?:
      | string
      | {
          playbook?: string
          workspace?: string
          openChat?: boolean
          focusComposer?: boolean
          switchToReview?: boolean
        }
  ) => {
    try {
      const ws = await api.listWorkspaces().catch(() => ({ current: null, items: [] }))
      let targetPlaybook = currentSession?.playbook || "municipal_utility"
      let targetWorkspace = ws.current || (ws.items && ws.items.length > 0 ? ws.items[0].id : undefined)
      let openChat = true
      let focusComposer = true
      let switchToReview = false

      if (typeof param === "string") {
        const isKnownWs = ws.items?.some((it) => it.id === param)
        if (isKnownWs || param.startsWith("ws-") || param === "default") {
          targetWorkspace = param === "default" ? (ws.current || undefined) : param
        } else {
          targetPlaybook = param
        }
      } else if (param && typeof param === "object") {
        if (param.playbook) targetPlaybook = param.playbook
        if (param.workspace) targetWorkspace = param.workspace
        if (param.openChat !== undefined) openChat = param.openChat
        if (param.focusComposer !== undefined) focusComposer = param.focusComposer
        if (param.switchToReview !== undefined) switchToReview = param.switchToReview
      }

      if (targetWorkspace && ws.current !== targetWorkspace) {
        await api.setCurrentWorkspace(targetWorkspace).catch(() => {})
        emit("workspace-changed")
      }

      const newSess = await api.createSession({
        title: "新工程对话",
        playbook: targetPlaybook,
        workspace: targetWorkspace,
      })
      setCurrentSessionId(newSess.session_id)
      currentSessionIdRef.current = newSess.session_id
      setCurrentSession({
        session_id: newSess.session_id,
        title: newSess.title,
        playbook: newSess.playbook,
        created_at: new Date().toISOString(),
        last_active: new Date().toISOString(),
        event_count: 0,
        workspace: newSess.workspace,
      })
      setIrData(null)
      setRefreshTrigger((c) => c + 1)
      if (switchToReview) {
        setChatFocusMode(false)
        setViewMode("review")
      }
      if (openChat) {
        setShowRightChat(true)
        writeStored("openbim_panel_right", "true")
        if (focusComposer) emit("wb-focus-composer")
      }
      toast.success("已创建新对话")
    } catch (err: any) {
      toast.error("新建对话失败: " + err.message)
    }
  }

  const handleManualEntry = async () => {
    setChatFocusMode(false)
    if (!currentSessionIdRef.current) {
      await handleNewChat({
        playbook: "municipal_utility",
        openChat: false,
        focusComposer: false,
        switchToReview: true,
      })
    } else {
      setViewMode("review")
    }
  }

  // Load 3D IR geometry whenever session changes or run/events update
  useEffect(() => {
    let cancelled = false
    if (!currentSessionId) {
      const t = window.setTimeout(() => {
        if (!cancelled) setIrData(null)
      }, 0)
      return () => {
        cancelled = true
        window.clearTimeout(t)
      }
    }
    api.getSessionArtifact(currentSessionId, "compiled_utility_ir.json")
      .then((res) => {
        if (cancelled) return
        setIrSessionId(currentSessionId)
        if (res && res.data) {
          setIrData(res.data)
        } else {
          setIrData(null)
        }
      })
      .catch(() => {
        if (cancelled) return
        setIrSessionId(currentSessionId)
        setIrData(null)
      })
    return () => { cancelled = true }
  }, [currentSessionId, refreshTrigger, agentStatus.running])

  // 运行中 IR 产物实时投影：事件流出现 compiled_utility_ir 新建/更新信号时合并触发 refreshTrigger，
  // 3D 视口无需手动切换会话即可跟进（窗口内多次命中只刷新一次，间隔 ≥2.5s）
  const irScanRef = React.useRef(0)
  const irTimerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null)
  useEffect(() => {
    const from = irScanRef.current
    irScanRef.current = sessionEvents.length
    if (from >= sessionEvents.length) return
    const hit = sessionEvents.slice(from).some((ev) => eventSuggestsIrUpdate(ev))
    if (!hit || irTimerRef.current) return
    irTimerRef.current = setTimeout(() => {
      irTimerRef.current = null
      setRefreshTrigger((c) => c + 1)
    }, 2500)
  }, [sessionEvents])


  // Global keyboard shortcuts（Windows 优先：Ctrl+K 新建 Harness 任务，Ctrl+/ 或 Ctrl+Shift+K 命令面板，Ctrl+, 设置）
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey)) return
      const key = e.key.toLowerCase()
      if (key === "k" && !e.shiftKey) {
        e.preventDefault()
        window.dispatchEvent(new Event("wb-close-session-popover"))
        setNewTaskOpen(true)
      } else if (key === "/" || key === "p" || (key === "k" && e.shiftKey)) {
        e.preventDefault()
        setPaletteOpen((o) => !o)
      } else if (key === ",") {
        e.preventDefault()
        handleOpenSettings("general")
      }
    }
    window.addEventListener("keydown", handleKeyDown)
    return () => window.removeEventListener("keydown", handleKeyDown)
  }, [])

  useEffect(() => {
    return on("municipal-open", () => {
      setChatFocusMode(false)
      setViewMode("review")
      window.setTimeout(() => emit("municipal-expand"), 0)
    })
  }, [])

  // 工作区切换：刷新数据；若当前会话不属于新工作区则自动切到可见会话
  useEffect(() => {
    const handler = async () => {
      setRefreshTrigger((c) => c + 1)
      try {
        const [sessions, ws] = await Promise.all([api.listSessions(), api.listWorkspaces()])
        const visible = sessions
          .filter((s) => !s.archived)
          .filter((s) => (ws.current ? s.workspace === ws.current : !s.workspace))
        if (!visible.some((s) => s.session_id === currentSessionId)) {
          setCurrentSessionId(visible[0]?.session_id ?? null)
          setCurrentSession(visible[0] ?? null)
        }
      } catch {}
    }
    return on("workspace-changed", handler)
  }, [currentSessionId])

  const handleSelectSession = async (sessionId: string) => {
    setCurrentSessionId(sessionId)
    currentSessionIdRef.current = sessionId
    try {
      const list = await api.listSessions()
      if (currentSessionIdRef.current !== sessionId) return
      const found = list.find((s) => s.session_id === sessionId)
      if (found) {
        setCurrentSession(found)
        if (found.workspace) {
          const ws = await api.listWorkspaces().catch(() => ({ current: null, items: [] }))
          if (currentSessionIdRef.current !== sessionId) return
          if (ws.current !== found.workspace) {
            await api.setCurrentWorkspace(found.workspace).catch(() => {})
            emit("workspace-changed")
          }
        }
      }
    } catch {}
  }

  const handleTaskStarted = (sessionId: string) => {
    setCurrentSessionId(sessionId)
    setRefreshTrigger((c) => c + 1)
  }

  // ⌘P 打开时加载会话列表；输入 ≥2 字符时触发后端全文检索 GET /api/v1/sessions/search 并按 session_id 去重合并标题
  useEffect(() => {
    if (!paletteOpen) return
    let cancelled = false
    const q = paletteQuery.trim()
    if (q.length < 2) {
      api
        .listSessions()
        .then((s) => {
          if (!cancelled) setPaletteSessions(s.filter((x) => !x.archived).slice(0, 8))
        })
        .catch(() => {})
      return () => {
        cancelled = true
      }
    }
    const timer = window.setTimeout(() => {
      Promise.all([
        api.searchSessions(q, 12),
        api.listSessions().catch(() => [] as SessionItem[]),
      ])
        .then(([hits, allSessions]) => {
          if (cancelled) return
          const byId = new Map(allSessions.map((s) => [s.session_id, s]))
          const deduped = new Map<string, any>()
          for (const h of hits) {
            const sid = String(h.session_id || h.id || "")
            if (!sid || deduped.has(sid)) continue
            const base = byId.get(sid)
            if (base?.archived) continue
            deduped.set(sid, {
              session_id: sid,
              title: base?.title || h.title,
              playbook: base?.playbook || h.playbook || "municipal_utility",
              created_at: base?.created_at || h.created_at || "",
              last_active: base?.last_active || h.ts || "",
              event_count: base?.event_count || 0,
              workspace: base?.workspace || h.workspace,
              snippet: h.snippet || "",
            })
            if (deduped.size >= 8) break
          }
          setPaletteSessions(Array.from(deduped.values()))
        })
        .catch(() => {})
    }, 180)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [paletteOpen, paletteQuery])

  const paletteItems: PaletteItem[] = [
    ...["/compact", "/reflect", "/render", "/scad", "/vision", "/solve", "/ir", "/evidence", "/mode", "/effort"].map((c) => ({
      group: "命令",
      label: c,
      hint: "斜杠命令",
      run: () => emit("wb-command", c),
    })),
    ...([
      { v: "3d" as const, l: "视图:3D 视口" },
      { v: "plan" as const, l: "视图:2D 平面" },
      { v: "prof" as const, l: "视图:纵断面" },
      { v: "compare" as const, l: "视图:纠偏前后对比" },
      { v: "trace" as const, l: "视图:证据轨迹" },
      { v: "review" as const, l: "视图:复核与导出" },
    ].map((x) => ({ group: "导航", label: x.l, hint: "切换视图", run: () => { setChatFocusMode(false); setViewMode(x.v) } }))),
    { group: "导航", label: "打开设置", hint: "Ctrl+,", run: () => handleOpenSettings("appearance") },
    { group: "导航", label: "新建 Harness 工程任务", hint: "Ctrl+K", run: () => setNewTaskOpen(true) },
    ...paletteSessions.map((s: any) => ({
      id: `session:${s.session_id}`,
      group: "会话",
      label: getSessionTitle(s),
      hint: s.snippet ? String(s.snippet).slice(0, 36) : "跳转会话",
      keywords: [s.session_id, s.snippet, s.title].filter(Boolean).join(" "),
      run: () => handleSelectSession(s.session_id),
    })),
  ]

  return (
    <div className="relative h-screen w-screen overflow-hidden bg-background text-foreground">
      {/* 顶部三组浮动胶囊（左上会话/工具集 · 中央五段式视图 · 右上自愈/导出/主题/设置） */}
      <FloatingTopChrome
        currentSessionId={currentSessionId}
        activeSessionTitle={getSessionTitle(currentSession)}
        onSelectSession={handleSelectSession}
        onNewChat={handleNewChat}
        refreshTrigger={refreshTrigger}
        runningSessionId={agentStatus.running ? currentSessionId : null}
        viewMode={viewMode}
        onViewModeChange={(m) => {
          setChatFocusMode(false)
          setViewMode(m)
        }}
        problemCount={problemSummary.items.length}
        snapshotCount={snapshots.length}
        isExecutable={!!activeMunicipalState?.validation?.executable}
        isConfirmed={!!activeMunicipalState?.confirmation}
        deliveryStatus={
          activeMunicipalState?.delivery?.status &&
          (activeMunicipalState.delivery.revision == null ||
            activeMunicipalState.delivery.revision === activeMunicipalState.revision)
            ? activeMunicipalState.delivery.status
            : ""
        }
        onRequestExport={(host) => {
          // 顶栏导出 → 切到复核台；仅在已确认且可执行的当前会话解锁导出面板，否则定位到确认门禁
          setChatFocusMode(false)
          setViewMode("review")
          const confirmed = !!activeMunicipalState?.confirmation && !!activeMunicipalState?.validation?.executable
          if (!confirmed) {
            toast.info("导出前需先在复核台确认当前合规版本", {
              description: "已为您定位至复核与版本确认区",
            })
          }
          setExportRequest((prev) => ({
            sessionId: currentSessionId,
            host,
            seq: (prev?.seq ?? 0) + 1,
            scrollOnly: !confirmed,
          }))
        }}
        isDark={isDark}
        onToggleTheme={toggleTheme}
        onOpenSettings={(tab) => handleOpenSettings(tab || "appearance")}
        onOpenAudit={() => setAuditOpen(true)}
        showRightChat={showRightChat}
        onToggleRightChat={toggleRightChat}
        chatFocusMode={chatFocusMode}
        onToggleChatFocus={toggleChatFocus}
        usedTokens={showCtxUsage ? ctxUsage.used : 0}
        contextWindow={showCtxUsage ? ctxUsage.ctx : 0}
        onAutoRefine={activeMunicipalState ? handleAutoRefine : undefined}
        autoRefining={autoRefining}
        agentRunning={agentStatus.running}
        pendingApprovals={agentStatus.pendingApprovals}
        pendingQuestions={agentStatus.pendingQuestions}
        currentModel={agentStatus.currentModel}
      />

      {/* 视口工具浮层：只对空间视图（含对比模式）有意义，贴在画布右下角并避让右侧对话卡 */}
      {!chatFocusMode && (viewMode === "3d" || viewMode === "plan" || viewMode === "prof" || viewMode === "compare") && (
        <ViewportToolsOverlay
          viewMode={viewMode === "compare" ? compareDim : viewMode}
          rightInset={canvasInset}
          gridEnabled={gridEnabled}
          onToggleGrid={() => setGridEnabled((v) => !v)}
          exagEnabled={exagEnabled}
          onToggleExag={() => {
            setFocusTarget(null)
            setExagEnabled((v) => !v)
          }}
          spinEnabled={spinEnabled}
          onToggleSpin={() => setSpinEnabled((v) => !v)}
          compactLabels={compactLabels}
          onToggleCompactLabels={() => setCompactLabels((v) => !v)}
          onResetCamera={() => {
            setFocusTarget(null)
            setCameraResetKey((k) => k + 1)
          }}
          isFullscreen={isFullscreen}
          onToggleFullscreen={toggleViewportFullscreen}
        />
      )}

      {/* 主画布铺满视口 (ErrorBoundary 容错隔离) */}
      <ErrorBoundary>
        <main ref={viewportContainerRef} className="h-full w-full relative overflow-hidden bg-background">
          {!chatFocusMode && (
            <>
              {viewMode === "trace" ? (
                <div
                  style={isXlScreen && showRightChat ? { paddingRight: chatWidth + 24 } : undefined}
                  className="h-full w-full pt-28 xl:pt-16 overflow-y-auto px-4 pb-64 transition-[padding] duration-150"
                >
                  <Suspense fallback={<div className="p-6 text-xs text-muted-foreground">正在加载证据轨迹...</div>}>
                    <TraceTimeline sessionId={currentSessionId} eventsVersion={sessionEvents.length} />
                  </Suspense>
                </div>
              ) : viewMode === "compare" ? (
                <div className="h-full w-full relative">
                  {snapshots.length >= 2 && beforeSnap && afterSnap ? (
                    <>
                      <Suspense fallback={<div className="h-full w-full flex items-center justify-center text-xs text-muted-foreground">正在加载对比视口...</div>}>
                        <CompareViewport
                          beforeIr={beforeIr}
                          afterIr={afterIr}
                          beforeLabel={`r${beforeSnap.revision}`}
                          afterLabel={`r${afterSnap.revision}`}
                          beforeProblems={beforeSnap.problems}
                          afterProblems={afterSnap.problems}
                          isDark={isDark}
                          rightInset={canvasInset}
                          gridEnabled={gridEnabled}
                          exagEnabled={exagEnabled}
                          spinEnabled={spinEnabled}
                          compactLabels={compactLabels}
                          cameraResetKey={cameraResetKey}
                          onResetCamera={() => {
                            setFocusTarget(null)
                            setCameraResetKey((k) => k + 1)
                          }}
                          selectedId={selectedObjectId}
                          onSelectObject={setSelectedObjectId}
                          focusTarget={focusTarget}
                          focusSeq={focusSeq}
                          split={compareSplit}
                          onSplitChange={setCompareSplit}
                          dim={compareDim}
                          onDimChange={setCompareDim}
                        />
                      </Suspense>
                      <VersionTrack
                        snapshots={snapshots}
                        beforeRevision={effectiveBeforeRevision}
                        afterRevision={effectiveAfterRevision}
                        diffs={compareDiffs}
                        selectedObjectId={selectedObjectId}
                        onFocusObject={(id) => focusObjectOnCanvas([id], { stayInCompare: true })}
                        onPick={(slot, rev) => {
                          setComparePick((prev) => ({
                            sessionId: currentSessionId,
                            before: slot === "before" ? rev : (prev.sessionId === currentSessionId ? prev.before : effectiveBeforeRevision),
                            after: slot === "after" ? rev : (prev.sessionId === currentSessionId ? prev.after : effectiveAfterRevision),
                          }))
                        }}
                        onClose={() => setViewMode("3d")}
                      />
                    </>
                  ) : (
                    <div className="h-full w-full flex items-center justify-center p-6">
                      <div className="max-w-md rounded-2xl border border-border bg-card/80 p-6 text-center space-y-3 shadow-sm">
                        <h2 className="text-sm font-semibold text-foreground">本会话暂无可对比的两个版本</h2>
                        <p className="text-xs text-muted-foreground leading-relaxed">
                          版本轨道只记录本会话内真实出现过的版本快照（当前 {snapshots.length} 个）。先完成一次纠偏、锁参数、应用修复或 CEGIS 自愈，产生新版本后即可对比纠偏前后。
                        </p>
                        <div className="flex items-center justify-center gap-2 pt-1">
                          <button
                            type="button"
                            onClick={() => setViewMode("3d")}
                            className="px-3 py-1.5 rounded-lg bg-primary text-primary-foreground text-xs font-medium hover:opacity-90"
                          >
                            返回 3D 视口
                          </button>
                          <button
                            type="button"
                            onClick={() => setViewMode("review")}
                            className="px-3 py-1.5 rounded-lg border border-border text-xs hover:bg-muted"
                          >
                            去复核台产生新版本
                          </button>
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              ) : (
                <div className={viewMode === "review" ? "hidden" : "h-full w-full"}>
                  <CanvasViewport
                    hideTopChrome
                    hideRightControls={isLgScreen}
                    viewMode={viewMode === "plan" || viewMode === "prof" ? viewMode : "3d"}
                    onViewModeChange={(m) => setViewMode(m)}
                    irData={displayedIr}
                    previewIrData={previewIrData}
                    isDark={isDark}
                    rightInset={canvasInset}
                    selectedId={selectedObjectId}
                    onSelectObject={setSelectedObjectId}
                    focusTarget={focusTarget}
                    focusSeq={focusSeq}
                    activeViewpoint={activeViewpoint}
                    issueIds={problemSummary.issueObjectIds}
                    warningIds={problemSummary.warningObjectIds}
                    lockedIds={problemSummary.lockedObjectIds}
                    compactLabels={compactLabels}
                    gridEnabled={gridEnabled}
                    onToggleGrid={() => setGridEnabled((v) => !v)}
                    exagEnabled={exagEnabled}
                    onToggleExag={() => {
                      setFocusTarget(null)
                      setExagEnabled((v) => !v)
                    }}
                    spinEnabled={spinEnabled}
                    onToggleSpin={() => setSpinEnabled((v) => !v)}
                    cameraResetKey={cameraResetKey}
                    onResetCamera={() => {
                      setFocusTarget(null)
                      setCameraResetKey((k) => k + 1)
                    }}
                    emptyActions={
                      <>
                        <button
                          type="button"
                          onClick={() => {
                            setShowRightChat(true)
                            writeStored("openbim_panel_right", "true")
                            emit("wb-focus-composer")
                          }}
                          className="px-3 py-1.5 rounded-lg bg-primary text-primary-foreground text-xs font-medium hover:opacity-90 shadow-xs cursor-pointer"
                        >
                          讨论方案（打开对话）
                        </button>
                        <button
                          type="button"
                          onClick={() => setNewTaskOpen(true)}
                          className="px-3 py-1.5 rounded-lg border border-border bg-background/95 text-xs font-medium hover:bg-muted cursor-pointer"
                        >
                          启动 Harness 任务（Ctrl+K）
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleManualEntry()}
                          className="px-3 py-1.5 rounded-lg border border-border bg-background/95 text-xs hover:bg-muted cursor-pointer"
                        >
                          手动录入管网条件
                        </button>
                      </>
                    }
                  />
                </div>
              )}

              {/* 第五 Tab：Master-Detail 复核与导出控制台 */}
              {(!currentSession?.playbook || hasStructuredWorkbench(currentSession.playbook)) ? (
                <div
                  style={viewMode === "review" && isReviewSplitScreen && showRightChat ? { paddingRight: chatWidth + 20 } : undefined}
                  className={viewMode === "review" ? "absolute inset-0 z-10 bg-background flex flex-col min-h-0 transition-[padding] duration-150" : "hidden"}
                >
                  <MunicipalWorkbench
                    key={currentSessionId || "no-session"}
                    variant="tab"
                    sessionId={currentSessionId}
                    sourceIr={sessionIr}
                    externalState={activeMunicipalState}
                    externalLoaded={municipalCheckedSession === currentSessionId}
                    exportHostRequest={exportRequest}
                    onCreateSession={() => void handleManualEntry()}
                    onStateChange={(next) => applyExternalMunicipalState(next, false)}
                    onLocateObject={(objId) => focusObjectOnCanvas([objId])}
                    onModelChange={(ir) => {
                      if (currentSessionId) setMunicipalModel({ sessionId: currentSessionId, ir })
                    }}
                  />
                </div>
              ) : viewMode === "review" ? (
                <div
                  style={isReviewSplitScreen && showRightChat ? { paddingRight: chatWidth + 20 } : undefined}
                  className="absolute inset-0 z-10 bg-background flex items-center justify-center p-6 pt-24 transition-[padding] duration-150"
                >
                  <div className="max-w-md rounded-2xl border border-border bg-card/80 p-6 text-center space-y-3 shadow-sm">
                    <h2 className="text-sm font-semibold text-foreground">当前工程专业暂无结构化复核工作台</h2>
                    <p className="text-xs text-muted-foreground leading-relaxed">
                      当前会话专业为 <span className="font-mono">{currentSession.playbook}</span>。结构化管网校核、三视图视觉审查与 Vectorworks / IFC4X3 交付台账目前面向「市政给排水 (municipal_utility)」专业开放。
                    </p>
                    <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
                      <button
                        type="button"
                        onClick={() => setViewMode("3d")}
                        className="px-3 py-1.5 rounded-lg bg-primary text-primary-foreground text-xs font-medium hover:opacity-90"
                      >
                        返回 3D 视口
                      </button>
                      <button
                        type="button"
                        onClick={() => setViewMode("trace")}
                        className="px-3 py-1.5 rounded-lg border border-border text-xs hover:bg-muted"
                      >
                        查看证据轨迹
                      </button>
                    </div>
                  </div>
                </div>
              ) : null}
            </>
          )}
        </main>

        {/* 左下角浮动输出/问题胶囊（带 3D 联动定位与一步解决未知条件） */}
        {!chatFocusMode && viewMode !== "review" && (
          <FloatingOutputCard
            events={sessionEvents}
            sessionId={currentSessionId}
            running={agentStatus.running}
            sessionTitle={getSessionTitle(currentSession)}
            problems={problemSummary.items}
            isExecutable={!!activeMunicipalState?.validation?.executable}
            onFocusProblem={(prob: MunicipalProblemItem) => focusObjectOnCanvas(prob.objectIds)}
            onQuickFixBurial={handleQuickFixBurial}
            onOpenReviewTab={() => setViewMode("review")}
            busyFix={!!municipalBusy || autoRefining}
          />
        )}

        {/* 画布右上角就地冲突/参数与双向锁浮卡（点击 3D/2D 构件或问题项触发） */}
        {!chatFocusMode && (viewMode === "3d" || viewMode === "plan" || viewMode === "prof") && (
          <ContextualConflictCard
            selectedId={selectedObjectId}
            municipalState={activeMunicipalState}
            problems={problemSummary.items}
            onClose={() => {
              setSelectedObjectId(null)
              setPreviewPatches(null)
            }}
            onSavePatch={handleSaveMunicipalPatch}
            onToggleLock={handleToggleLock}
            onProposePreview={handleProposePreview}
            onEnableExistingPreview={() => {
              const patches = municipalState?.proposal?.patches
              if (patches?.length) setPreviewPatches(patches)
            }}
            onApplyPreview={handleApplyPreview}
            onDiscardPreview={() => setPreviewPatches(null)}
            hasPreview={!!previewIrData}
            onJumpToProfile={() => setViewMode("prof")}
            onOpenReview={() => setViewMode("review")}
            busy={municipalBusy}
            rightChatOpen={showRightChat}
            chatWidth={chatWidth}
            isLgScreen={isLgScreen}
          />
        )}

        {/* 无限画布底栏 Stitch/Figma 悬浮命令胶囊（右侧对话抽屉收起时展示，不挡 3D 视口） */}
        {!showRightChat && !chatFocusMode && viewMode !== "review" && (
          <FloatingPromptPill
            selectedObjectId={selectedObjectId}
            onClearSelection={() => setSelectedObjectId(null)}
            pendingCount={
              (activeProjection?.pinned_actions?.length || 0) +
              agentStatus.pendingApprovals +
              agentStatus.pendingQuestions
            }
            running={agentStatus.running}
            modelLabel={agentStatus.currentModel}
            onSubmitPrompt={(text) => {
              setQueuedPrompt({ text, seq: Date.now() })
            }}
            onOpenDrawer={() => {
              setShowRightChat(true)
              writeStored("openbim_panel_right", "true")
            }}
            onQuickOptimize={activeMunicipalState ? handleQuickGlobalOptimize : undefined}
            onQuickHydraulic={activeMunicipalState ? handleQuickHydraulicCheck : undefined}
            busyAction={!!municipalBusy || autoRefining}
          />
        )}

        {/* 单实例保活智能体对话容器：在全宽聚焦 / 右侧浮卡 / 隐藏收起之间切换时不卸载，确保 SSE、命令监听与草稿不中断 */}
        <div
          style={!chatFocusMode && showRightChat ? { width: chatWidth } : undefined}
          className={
            chatFocusMode
              ? "fixed inset-0 z-20 bg-background flex flex-col overflow-hidden"
              : showRightChat
              ? "fixed top-16 right-3 bottom-3 z-20 max-w-[calc(100vw-24px)] flex"
              : "hidden"
          }
        >
          {!chatFocusMode && showRightChat && (
            <div
              onPointerDown={startDraggingRight}
              onDoubleClick={() => setChatWidth(388)}
              className="hidden lg:block w-1.5 -ml-1.5 cursor-col-resize hover:bg-primary/40 rounded-l-full transition-colors shrink-0 touch-none"
              title="拖拽调整对话卡片宽度，双击复位"
            />
          )}
          <div className="flex-1 min-w-0 min-h-0 flex">
            <ChatThread
              floatingMode={!chatFocusMode}
              sessionId={currentSessionId}
              sessionTitle={getSessionTitle(currentSession)}
              playbook={currentSession?.playbook || "municipal_utility"}
              irData={displayedIr}
              onOpenSettings={handleOpenSettings}
              onUsageChange={handleUsageChange}
              onEventsChange={handleEventsChange}
              onStatusChange={handleStatusChange}
              onSessionCreated={(newId) => {
                setCurrentSessionId(newId)
                setRefreshTrigger((c) => c + 1)
              }}
              isExpanded={chatFocusMode}
              onToggleExpand={toggleChatFocus}
              onCollapseChat={toggleRightChat}
              municipalState={activeMunicipalState}
              onAutoSyncCandidate={handleAutoSyncCandidateFromChat}
              onJumpToView={(m) => {
                setChatFocusMode(false)
                setViewMode(m)
              }}
              onFocusObject={(id) => {
                setChatFocusMode(false)
                focusObjectOnCanvas([id])
              }}
              onQuickExportVectorworks={handleQuickExportVectorworks}
              onAutoRefine={handleAutoRefine}
              autoRefining={autoRefining}
              projection={activeProjection}
              selectedObjectId={selectedObjectId}
              onClearSelection={() => setSelectedObjectId(null)}
              onFocusGate={handleFocusGate}
              onResolveLock={handleResolveLock}
              queuedPrompt={queuedPrompt}
            />
          </div>
        </div>
      </ErrorBoundary>

      {/* 现代双栏设置弹层 (对标 Cursor / OpenDesign 范式) */}
      {settingsOpen && (
        <Suspense fallback={null}>
          <SettingsDialog
            open={settingsOpen}
            onOpenChange={(open) => {
              setSettingsOpen(open)
              if (!open) {
                setSettingsModel(undefined)
              }
            }}
            initialTab={settingsTab}
            initialModelEdit={settingsModel}
            onClearInitialModelEdit={() => setSettingsModel(undefined)}
            onSelectSession={(sid) => {
              setCurrentSessionId(sid)
              setRefreshTrigger((c) => c + 1)
            }}
          />
        </Suspense>
      )}

      {/* 新建工程任务弹层 (⌘K) */}
      <NewTaskDialog
        open={newTaskOpen}
        onOpenChange={setNewTaskOpen}
        onTaskStarted={handleTaskStarted}
        onOpenSettings={(tab) => handleOpenSettings(tab || "models")}
      />

      {/* ⌘P 全局命令面板(命令/导航/会话三组) */}
      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        items={paletteItems}
        onQueryChange={setPaletteQuery}
      />

      {/* 审计日志弹层(安全操作留痕) */}
      {auditOpen && (
        <Suspense fallback={null}>
          <AuditDialog open={auditOpen} onOpenChange={setAuditOpen} />
        </Suspense>
      )}

      {/* 全局 toast 通知（sonner）：审批/上传/发送失败等反馈的唯一出口 */}
      <Toaster theme={isDark ? "dark" : "light"} />
    </div>
  )
}
