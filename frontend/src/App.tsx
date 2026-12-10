import React, { useState, useEffect, useMemo, useRef, useCallback } from "react"
import { api, SessionItem, MunicipalState, eventSuggestsIrUpdate } from "@/services/api"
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
  type MunicipalProblemItem,
} from "@/components/viewport/municipalHelpers"
import type { Point3 } from "@/components/viewport/sceneGeometry"
import { CanvasViewport } from "@/components/viewport/CanvasViewport"
import { CompareViewport, type CompareDim } from "@/components/viewport/CompareViewport"
import { VersionTrack, type RevisionSnapshot } from "@/components/viewport/VersionTrack"
import { TraceTimeline } from "@/components/trace/TraceTimeline"
import { ChatThread } from "@/components/chat/ChatThread"
import { SettingsDialog } from "@/components/settings/SettingsDialog"
import { NewTaskDialog } from "@/components/layout/NewTaskDialog"
import { Toaster } from "@/components/ui/sonner"
import { toast } from "sonner"
import { CommandPalette, type PaletteItem } from "@/components/chat/CommandPalette"
import { ErrorBoundary } from "@/components/chat/ErrorBoundary"
import { AuditDialog } from "@/components/chat/AuditDialog"
import { MunicipalWorkbench } from "@/components/viewport/MunicipalWorkbench"
import { emit, on } from "@/lib/events"
import { readBool, readNumber, writeStored } from "@/lib/storage"
import {
  applyTheme,
  readThemePreference,
  resolveIsDark,
  setThemePreference,
  subscribeSystemTheme,
  subscribeThemePreference,
  type ThemePreference,
} from "@/lib/theme"
import { hasStructuredWorkbench } from "@/lib/disciplines"

export default function App() {
  const [currentSessionId, setCurrentSessionId] = useState<string | null>(null)
  const [currentSession, setCurrentSession] = useState<SessionItem | null>(null)
  const [viewMode, setViewMode] = useState<WorkspaceViewMode>("3d")
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settingsTab, setSettingsTab] = useState<string>("appearance")
  const [settingsModel, setSettingsModel] = useState<string | undefined>(undefined)

  // 智能体全局运行状态
  const [agentStatus, setAgentStatus] = useState({
    running: false,
    currentModel: "",
    pendingApprovals: 0,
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
  const [previewPatches, setPreviewPatches] = useState<{ path: string; value: any }[] | null>(null)
  const [gridEnabled, setGridEnabled] = useState(true)
  const [exagEnabled, setExagEnabled] = useState(true)
  const [spinEnabled, setSpinEnabled] = useState(false)
  const [cameraResetKey, setCameraResetKey] = useState(0)
  const [compactLabels, setCompactLabels] = useState(true)
  const [isFullscreen, setIsFullscreen] = useState(false)
  const [isLgScreen, setIsLgScreen] = useState(() => (typeof window !== "undefined" ? window.innerWidth >= 1024 : true))
  // 版本快照：只记录本会话真实出现过的 revision，用于纠偏前后对比
  const [snapshotBook, setSnapshotBook] = useState<{ sessionId: string | null; revisions: Record<number, RevisionSnapshot> }>({
    sessionId: null,
    revisions: {},
  })
  const [beforeRevision, setBeforeRevision] = useState<number | null>(null)
  const [afterRevision, setAfterRevision] = useState<number | null>(null)
  const [compareSplit, setCompareSplit] = useState(50)
  const [compareDim, setCompareDim] = useState<CompareDim>("3d")
  // 导出菜单 → 复核台导出面板（区分 Vectorworks / Blender 两种宿主）
  const [exportRequest, setExportRequest] = useState<{ host: "vectorworks" | "blender"; seq: number } | null>(null)
  const autoImportAttemptedRef = useRef<string | null>(null)
  const viewportContainerRef = useRef<HTMLElement | null>(null)
  const currentSessionIdRef = useRef<string | null>(currentSessionId)
  const municipalStateRef = useRef<MunicipalState | null>(municipalState)

  useEffect(() => {
    currentSessionIdRef.current = currentSessionId
    municipalStateRef.current = municipalState
  })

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
      if (narrow.matches) {
        setShowRightChat(false)
      } else {
        // 窄屏收起后回到宽屏时恢复用户上次的选择（不能永久吃掉偏好）
        setShowRightChat(readBool("openbim_panel_right", false))
      }
    }
    adapt()
    narrow.addEventListener("change", adapt)
    return () => narrow.removeEventListener("change", adapt)
  }, [])
  const sessionIr = irSessionId === currentSessionId ? irData : null
  const displayedIr = municipalModel?.sessionId === currentSessionId ? municipalModel.ir : sessionIr

  const problemSummary = useMemo(() => extractMunicipalProblems(municipalState), [municipalState])
  const previewIrData = useMemo(() => {
    if (!previewPatches?.length || !municipalState?.candidate) return null
    return buildPreviewIrFromPatches(municipalState.candidate, previewPatches, displayedIr)
  }, [previewPatches, municipalState, displayedIr])

  // 每次市政状态变化都记一份版本快照（深拷贝），供版本轨道与纠偏前后对比使用。
  // 只记录真实出现过的 revision；跨会话自动清空，绝不拿当前状态冒充历史版本。
  useEffect(() => {
    if (!municipalState?.session_id) return
    const sid = municipalState.session_id
    const rev = municipalState.revision
    setSnapshotBook((prev) => {
      const base = prev.sessionId === sid ? prev.revisions : {}
      if (base[rev]) return prev
      const last = municipalState.history?.[municipalState.history.length - 1]
      const snapshot: RevisionSnapshot = {
        revision: rev,
        candidate: structuredClone(municipalState.candidate ?? null),
        compiled_ir: structuredClone(municipalState.validation?.compiled_ir ?? null),
        problems: extractMunicipalProblems(municipalState).items.length,
        executable: !!municipalState.validation?.executable,
        at: last?.at || new Date().toISOString(),
        action: last?.action || "",
        source: last?.source || "",
      }
      return { sessionId: sid, revisions: { ...base, [rev]: snapshot } }
    })
  }, [municipalState])

  const snapshots = useMemo(
    () => Object.values(snapshotBook.revisions).sort((a, b) => a.revision - b.revision),
    [snapshotBook]
  )

  const beforeSnap = useMemo(() => snapshots.find((s) => s.revision === beforeRevision) ?? null, [snapshots, beforeRevision])
  const afterSnap = useMemo(() => snapshots.find((s) => s.revision === afterRevision) ?? null, [snapshots, afterRevision])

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

  const beforeIr = useMemo(() => irOfSnapshot(beforeSnap), [irOfSnapshot, beforeSnap])
  const afterIr = useMemo(() => irOfSnapshot(afterSnap), [irOfSnapshot, afterSnap])

  // 进入对比视图时默认「前 = 倒数第二版、后 = 最新版」；只在版本仍存在时沿用用户选择
  useEffect(() => {
    if (viewMode !== "compare" || snapshots.length < 2) return
    const last = snapshots[snapshots.length - 1]
    const prev = snapshots[snapshots.length - 2]
    setAfterRevision((cur) => (cur !== null && snapshots.some((s) => s.revision === cur) ? cur : last.revision))
    setBeforeRevision((cur) => (cur !== null && snapshots.some((s) => s.revision === cur) ? cur : prev.revision))
  }, [viewMode, snapshots])

  useEffect(() => {
    setBeforeRevision(null)
    setAfterRevision(null)
  }, [currentSessionId])

  // 画布右侧被浮动对话卡遮挡的宽度：3D 相机与 2D 画布都按可见区居中，标签不再被盖住
  const canvasInset = isLgScreen && showRightChat && !chatFocusMode ? chatWidth + 24 : 0

  const applyExternalMunicipalState = useCallback((next: MunicipalState, broadcast = false) => {
    setMunicipalState(next)
    setPreviewPatches(null)
    if (next.validation?.compiled_ir) {
      setMunicipalModel({
        sessionId: next.session_id,
        ir: { ...next.validation.compiled_ir, preview_collision_context: next.candidate?.collision_context },
      })
    }
    if (broadcast) {
      emit("municipal-external-state", { sessionId: next.session_id, state: next })
    }
  }, [])

  useEffect(() => {
    return on("municipal-updated", (detail) => {
      if (!detail?.state) return
      if (detail.sessionId === currentSessionId) {
        setMunicipalState(detail.state)
        setPreviewPatches(null)
      }
    })
  }, [currentSessionId])

  useEffect(() => {
    let cancelled = false
    const resetTimer = window.setTimeout(() => {
      if (cancelled) return
      setSelectedObjectId(null)
      setFocusTarget(null)
      setPreviewPatches(null)
      if (!currentSessionId) {
        setMunicipalState(null)
        setMunicipalCheckedSession(null)
      }
    }, 0)
    if (!currentSessionId) {
      return () => {
        cancelled = true
        window.clearTimeout(resetTimer)
      }
    }
    api.getMunicipal(currentSessionId)
      .then((res) => {
        if (cancelled) return
        setMunicipalCheckedSession(currentSessionId)
        if (res?.state) {
          setMunicipalState(res.state)
          if (res.state.validation?.compiled_ir) {
            setMunicipalModel({
              sessionId: res.state.session_id,
              ir: { ...res.state.validation.compiled_ir, preview_collision_context: res.state.candidate?.collision_context },
            })
          }
        } else {
          setMunicipalState(null)
        }
      })
      .catch(() => {
        if (!cancelled) {
          setMunicipalCheckedSession(currentSessionId)
          setMunicipalState(null)
        }
      })
    return () => {
      cancelled = true
      window.clearTimeout(resetTimer)
    }
  }, [currentSessionId])

  useEffect(() => {
    if (
      !currentSessionId ||
      municipalCheckedSession !== currentSessionId ||
      municipalState !== null ||
      !sessionIr?.segments?.length ||
      municipalBusy ||
      autoImportAttemptedRef.current === currentSessionId
    ) {
      return
    }
    if (currentSession?.playbook && currentSession.playbook !== "municipal_utility") return
    autoImportAttemptedRef.current = currentSessionId
    api.municipalAction(currentSessionId, "import-ir", { base_revision: 0, compiled_ir: sessionIr })
      .then((res) => {
        if (res?.state) applyExternalMunicipalState(res.state)
      })
      .catch(() => {})
  }, [currentSessionId, municipalCheckedSession, municipalState, sessionIr, municipalBusy, currentSession?.playbook, applyExternalMunicipalState])

  const focusObjectOnCanvas = (objectIds: string[]) => {
    const primary = objectIds[0] || null
    setSelectedObjectId(primary)
    const pt = findFocusPointForIds(displayedIr, municipalState?.candidate, objectIds)
    if (pt) {
      setFocusTarget(pt)
      setFocusSeq((s) => s + 1)
    }
    if (viewMode === "review" || viewMode === "trace") {
      setViewMode("3d")
    }
  }

  const handleSaveMunicipalPatch = async (nextCandidate: Record<string, any>, source = "correction") => {
    if (!currentSessionId || !municipalState) return
    setMunicipalBusy("保存并校核")
    try {
      const res = await api.saveMunicipal(currentSessionId, {
        base_revision: municipalState.revision,
        candidate_sha256: municipalState.candidate_sha256,
        candidate: nextCandidate,
        source,
      })
      if (res?.state) {
        applyExternalMunicipalState(res.state)
        toast.success(res.state.validation?.executable ? "已保存并全部通过合规校验" : "已保存修改并刷新校核")
      }
    } catch (e: any) {
      toast.error("保存失败: " + e.message)
    } finally {
      setMunicipalBusy("")
    }
  }

  const handleQuickFixBurial = async (obstacleId: string, burialMethod: "direct_buried" | "conduit") => {
    if (!municipalState?.candidate) return
    const next = structuredClone(municipalState.candidate)
    const obs = next?.collision_context?.obstacles
    if (!Array.isArray(obs)) return
    const idx = obs.findIndex((o: any) => String(o.obstacle_id) === obstacleId)
    if (idx < 0) return
    obs[idx].burial_method = burialMethod
    await handleSaveMunicipalPatch(next, "preference")
  }

  const handleToggleLock = async (path: string, currentlyLocked: boolean) => {
    if (!currentSessionId || !municipalState) return
    setMunicipalBusy(currentlyLocked ? "解锁参数" : "锁定参数")
    try {
      const res = await api.municipalAction(currentSessionId, "lock", {
        base_revision: municipalState.revision,
        candidate_sha256: municipalState.candidate_sha256,
        path,
        locked: !currentlyLocked,
      })
      if (res?.state) {
        applyExternalMunicipalState(res.state)
        toast.success(!currentlyLocked ? `已锁定 ${path}` : `已解锁 ${path}`)
      }
    } catch (e: any) {
      toast.error("锁操作失败: " + e.message)
    } finally {
      setMunicipalBusy("")
    }
  }

  const handleProposePreview = async () => {
    if (!currentSessionId || !municipalState) return
    setMunicipalBusy("生成方案预览")
    try {
      const res = await api.municipalAction(currentSessionId, "propose", {
        base_revision: municipalState.revision,
        candidate_sha256: municipalState.candidate_sha256,
      })
      if (res?.state) {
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
      toast.error("生成预览失败: " + e.message)
    } finally {
      setMunicipalBusy("")
    }
  }

  const handleApplyPreview = async () => {
    if (!currentSessionId || !municipalState?.proposal?.proposal_id) return
    setMunicipalBusy("应用修复")
    try {
      const res = await api.municipalAction(currentSessionId, "apply", {
        base_revision: municipalState.revision,
        candidate_sha256: municipalState.candidate_sha256,
        proposal_id: municipalState.proposal.proposal_id,
      })
      if (res?.state) {
        applyExternalMunicipalState(res.state)
        toast.success("已应用修复方案并完成确定性复核")
      }
    } catch (e: any) {
      toast.error("应用修复失败: " + e.message)
    } finally {
      setMunicipalBusy("")
    }
  }

  const handleAutoRefine = async () => {
    if (!currentSessionId || !municipalState || autoRefining) return
    setAutoRefining(true)
    try {
      const res = await api.autoRefineMunicipal(currentSessionId, {
        base_revision: municipalState.revision,
        candidate_sha256: municipalState.candidate_sha256,
        reason: "floating_auto_refine",
      })
      if (res?.state) {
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
      toast.error("CEGIS 自愈失败: " + e.message)
    } finally {
      setAutoRefining(false)
    }
  }

  const handleQuickExportVectorworks = async (opts?: { retryOf?: string }) => {
    if (!currentSessionId || !municipalState) return
    if (!municipalState.confirmation) {
      toast.info("请先在「复核与导出」核对未检查范围与视觉结果，并完成人工确认")
      setChatFocusMode(false)
      setViewMode("review")
      return
    }
    setMunicipalBusy("导出至 Vectorworks")
    try {
      const exp = await api.municipalAction(currentSessionId, "export", {
        base_revision: municipalState.revision,
        candidate_sha256: municipalState.candidate_sha256,
        host: "vectorworks",
        confirm: true,
        ...(opts?.retryOf ? { retry_of: opts.retryOf } : {}),
      })
      if (exp?.state) {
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
      toast.error("导出失败: " + e.message)
    } finally {
      setMunicipalBusy("")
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
  const [auditOpen, setAuditOpen] = useState(false)
  // Context 预算(ChatThread 上报 → Header 预算条;pi-mono 范式)
  const [ctxUsage, setCtxUsage] = useState({ used: 0, ctx: 0 })
  const [paletteSessions, setPaletteSessions] = useState<SessionItem[]>([])

  // Theme —— 单一来源 lib/theme.ts（App 顶栏开关与「设置 → 外观」共用）
  const [themePref, setThemePrefState] = useState<ThemePreference>(() => readThemePreference())
  const [isDark, setIsDark] = useState<boolean>(() => resolveIsDark(readThemePreference()))

  useEffect(() => {
    setIsDark(applyTheme(themePref))
    const offPref = subscribeThemePreference((pref) => {
      setThemePrefState(pref)
      setIsDark(applyTheme(pref))
    })
    const offSystem = subscribeSystemTheme(() => {
      if (readThemePreference() === "system") setIsDark(applyTheme("system"))
    })
    return () => {
      offPref()
      offSystem()
    }
  }, [themePref])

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

  // Load initial session if available
  useEffect(() => {
    const init = async () => {
      try {
        const sessions = await api.listSessions()
        const active = sessions.filter((s) => !s.archived)
        if (active.length > 0 && !currentSessionIdRef.current) {
          setCurrentSessionId(active[0].session_id)
          setCurrentSession(active[0])
        }
      } catch (e) {
        console.error("Failed to load initial session:", e)
      }
    }
    init()
  }, [])

  // When currentSessionId changes, update currentSession object
  useEffect(() => {
    if (!currentSessionId) return
    api.listSessions().then((list) => {
      const found = list.find((s) => s.session_id === currentSessionId)
      if (found) setCurrentSession(found)
    })
  }, [currentSessionId, refreshTrigger])

  // 创建纯净空白新对话（支持指定 workspace 或 playbook）
  const handleNewChat = async (param?: string | { playbook?: string; workspace?: string }) => {
    try {
      const ws = await api.listWorkspaces().catch(() => ({ current: null, items: [] }))
      let targetPlaybook = currentSession?.playbook || "municipal_utility"
      let targetWorkspace = ws.current || (ws.items && ws.items.length > 0 ? ws.items[0].id : undefined)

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
      toast.success("已创建新对话")
    } catch (err: any) {
      toast.error("新建对话失败: " + err.message)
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


  // Global keyboard shortcuts (⌘K 新建工程任务, ⌘P 命令面板, ⌘, 设置)
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault()
        setNewTaskOpen(true)
      } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "p") {
        e.preventDefault()
        setPaletteOpen((o) => !o)
      } else if ((e.metaKey || e.ctrlKey) && e.key === ",") {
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
    try {
      const list = await api.listSessions()
      const found = list.find((s) => s.session_id === sessionId)
      if (found) {
        setCurrentSession(found)
        if (found.workspace) {
          const ws = await api.listWorkspaces().catch(() => ({ current: null, items: [] }))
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

  // ⌘P 打开时加载会话列表(会话组条目)
  useEffect(() => {
    if (paletteOpen)
      api
        .listSessions()
        .then((s) => setPaletteSessions(s.filter((x) => !x.archived).slice(0, 8)))
        .catch(() => {})
  }, [paletteOpen])

  const paletteItems: PaletteItem[] = [
    ...["/compact", "/reflect", "/render", "/scad", "/vision", "/solve", "/ir", "/evidence"].map((c) => ({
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
    { group: "导航", label: "打开设置", hint: "⌘,", run: () => handleOpenSettings("appearance") },
    { group: "导航", label: "新建工程任务", hint: "⌘K", run: () => setNewTaskOpen(true) },
    ...paletteSessions.map((s) => ({
      group: "会话",
      label: getSessionTitle(s),
      hint: "跳转会话",
      run: () => setCurrentSessionId(s.session_id),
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
        isExecutable={!!municipalState?.validation?.executable}
        onRequestExport={(host) => {
          // 顶栏导出 → 切到复核台并打开对应宿主的导出确认面板（Vectorworks / Blender 行为区分）
          setViewMode("review")
          setExportRequest((prev) => ({ host, seq: (prev?.seq ?? 0) + 1 }))
        }}
        isDark={isDark}
        onToggleTheme={toggleTheme}
        onOpenSettings={(tab) => handleOpenSettings(tab || "appearance")}
        onOpenAudit={() => setAuditOpen(true)}
        showRightChat={showRightChat}
        onToggleRightChat={toggleRightChat}
        chatFocusMode={chatFocusMode}
        onToggleChatFocus={toggleChatFocus}
        usedTokens={ctxUsage.used}
        contextWindow={ctxUsage.ctx}
        onAutoRefine={municipalState ? handleAutoRefine : undefined}
        autoRefining={autoRefining}
        agentRunning={agentStatus.running}
        pendingApprovals={agentStatus.pendingApprovals}
        currentModel={agentStatus.currentModel}
      />

      {/* 视口工具浮层：只对空间视图有意义，贴在画布右下角并避让右侧对话卡 */}
      {!chatFocusMode && (viewMode === "3d" || viewMode === "plan" || viewMode === "prof") && (
        <ViewportToolsOverlay
          viewMode={viewMode}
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
                  style={isLgScreen && showRightChat ? { paddingRight: chatWidth + 24 } : undefined}
                  className="h-full w-full pt-28 lg:pt-16 overflow-y-auto px-4 pb-64 transition-[padding] duration-150"
                >
                  <TraceTimeline sessionId={currentSessionId} eventsVersion={sessionEvents.length} />
                </div>
              ) : viewMode === "compare" ? (
                <div className="h-full w-full relative">
                  {snapshots.length >= 2 && beforeSnap && afterSnap ? (
                    <>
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
                      <VersionTrack
                        snapshots={snapshots}
                        beforeRevision={beforeRevision}
                        afterRevision={afterRevision}
                        onPick={(slot, rev) => {
                          if (slot === "before") setBeforeRevision(rev)
                          else setAfterRevision(rev)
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
                  />
                </div>
              )}

              {/* 第五 Tab：Master-Detail 复核与导出控制台 */}
              {(!currentSession?.playbook || hasStructuredWorkbench(currentSession.playbook)) ? (
                <div
                  style={viewMode === "review" && isLgScreen && showRightChat ? { paddingRight: chatWidth + 20 } : undefined}
                  className={viewMode === "review" ? "absolute inset-0 z-10 bg-background flex flex-col min-h-0 transition-[padding] duration-150" : "hidden"}
                >
                  <MunicipalWorkbench
                    key={currentSessionId || "no-session"}
                    variant="tab"
                    sessionId={currentSessionId}
                    sourceIr={sessionIr}
                    externalState={municipalState}
                    externalLoaded={municipalCheckedSession === currentSessionId}
                    exportHostRequest={exportRequest}
                    onStateChange={(next) => applyExternalMunicipalState(next, false)}
                    onLocateObject={(objId) => focusObjectOnCanvas([objId])}
                    onModelChange={(ir) => {
                      if (currentSessionId) setMunicipalModel({ sessionId: currentSessionId, ir })
                    }}
                  />
                </div>
              ) : viewMode === "review" ? (
                <div
                  style={isLgScreen && showRightChat ? { paddingRight: chatWidth + 20 } : undefined}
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
            isExecutable={!!municipalState?.validation?.executable}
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
            municipalState={municipalState}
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
              onUsageChange={(used, ctx) => setCtxUsage({ used, ctx })}
              onEventsChange={setSessionEvents}
              onStatusChange={setAgentStatus}
              onSessionCreated={(newId) => {
                setCurrentSessionId(newId)
                setRefreshTrigger((c) => c + 1)
              }}
              isExpanded={chatFocusMode}
              onToggleExpand={toggleChatFocus}
              onCollapseChat={toggleRightChat}
              municipalState={municipalState}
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
            />
          </div>
        </div>
      </ErrorBoundary>

      {/* 现代双栏设置弹层 (对标 Cursor / OpenDesign 范式) */}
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

      {/* 新建工程任务弹层 (⌘K) */}
      <NewTaskDialog
        open={newTaskOpen}
        onOpenChange={setNewTaskOpen}
        onTaskStarted={handleTaskStarted}
      />

      {/* ⌘P 全局命令面板(命令/导航/会话三组) */}
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} items={paletteItems} />

      {/* 审计日志弹层(安全操作留痕) */}
      <AuditDialog open={auditOpen} onOpenChange={setAuditOpen} />

      {/* 全局 toast 通知（sonner）：审批/上传/发送失败等反馈的唯一出口 */}
      <Toaster theme={isDark ? "dark" : "light"} />
    </div>
  )
}
