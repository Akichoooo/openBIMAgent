import React, { useState, useEffect, useRef } from "react"
import {
  api,
  MunicipalState,
  SessionEvent,
  ApprovalItem,
  InteractiveQuestionItem,
  LocalPermissionMode,
  ModelsSettingsData,
  ProviderItem,
  GatePillItem,
  PinnedActionItem,
  RunProjectionSnapshot,
  buildSessionEventsStreamUrl,
  deriveRunActivity,
  deriveThreadView,
  deriveRunWrapUp,
  isApprovalSignal,
} from "@/services/api"
import { GateStatusRail } from "./GateStatusRail"
import { PinnedActionSlot } from "./PinnedActionSlot"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import {
  Send,
  Wrench,
  ChevronDown,
  ChevronUp,
  ChevronRight,
  Paperclip,
  CheckCircle2,
  XCircle,
  FileCode,
  Sparkles,
  Bot,
  ShieldCheck,
  StopCircle,
  Square,
  Mic,
  MicOff,
  GitBranch,
  X,
  MessageSquare,
  ArrowLeft,
  FileText,
  Maximize2,
  Minimize2,
  Copy,
  RotateCcw,
  RefreshCw,
  Compass,
  Hammer,
  PackageCheck,
  Loader2,
  Ban,
  PanelRightClose,
  Settings,
  Check,
} from "lucide-react"
import type { WorkspaceViewMode } from "@/components/layout/FloatingTopChrome"
import {
  extractMunicipalCandidateFromReply,
  extractMunicipalProblems,
} from "@/components/viewport/municipalHelpers"
import { toast } from "sonner"
import { emit, on } from "@/lib/events"
import { readBool, readStored, writeStored } from "@/lib/storage"
import { ModelPicker, type ReasoningLevel } from "./ModelPicker"
import { PlanSteps, parsePlanSteps } from "./PlanSteps"
import { DiffView } from "./DiffView"

const PERMISSION_ORDER: LocalPermissionMode[] = ["request_review", "default", "auto", "turbo"]

// 斜杠命令:通用(agent 标配)+ 建模专用(匹配 BIM 需求)
const SLASH_COMMANDS = [
  { cmd: "/compact", desc: "上下文压缩说明(服务端自动执行)" },
  { cmd: "/clear", desc: "清空当前输入与流式态" },
  { cmd: "/model", desc: "打开对话设置切换模型" },
  { cmd: "/effort", desc: "切换思考档位(off/low/medium/high/max)" },
  { cmd: "/mode", desc: "切换权限档位(review/default/auto/turbo)" },
  { cmd: "/render", desc: "触发 Blender 渲染环(美学精检)" },
  { cmd: "/scad", desc: "触发 OpenSCAD 结构快检环" },
  { cmd: "/vision", desc: "六维视觉评分(critic_render)" },
  { cmd: "/solve", desc: "市政管网水力/路由求解" },
  { cmd: "/ir", desc: "查看 CompiledUtilityIR 中间表示" },
  { cmd: "/evidence", desc: "查看证据链轨迹" },
  { cmd: "/reflect", desc: "反思本会话教训→写记忆(下次检索注入)" },
  { cmd: "/help", desc: "显示命令帮助" },
]

const fmtK = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(1)}K` : String(n))

function normalizeModelError(err: any, streamFrameError?: string): string {
  const code = String(err?.code || "")
  const status = Number(err?.status || 0)
  const raw = String(streamFrameError || err?.message || err || "网络连接异常")
  if (code === "llm_not_configured" || (status === 422 && /模型|Key|API/i.test(raw))) {
    return "未配置模型 API Key（或 Key 已被清除）。请到「模型服务」配置基线 API Key，系统不会运行离线模板冒充模型。"
  }
  if (status === 401 || status === 403 || /401|403|invalid.*key|unauthorized/i.test(raw)) {
    return "模型服务鉴权失败：请检查 API Key 是否有效、是否过期，或在「模型服务」重新填写 Key。"
  }
  if (/fetch failed|Failed to fetch|ECONNREFUSED|ConnectError|连接拒绝/i.test(raw)) {
    return "无法连接模型服务地址（请检查 Base URL、网络代理或本地模型端点是否已启动）。"
  }
  return raw.replace(/^Error:\s*/i, "").slice(0, 400)
}

// 「对话设置」面板的选项：与输入框下方的权限芯片、模型选择器同源，集中一处便于查找
const PERMISSION_MODE_OPTIONS: Array<{ id: LocalPermissionMode; label: string; desc: string }> = [
  { id: "request_review", label: "每次确认", desc: "所有写操作逐条审批" },
  { id: "default", label: "关键确认", desc: "关键操作审批" },
  { id: "auto", label: "工作区自治", desc: "工作区内自主执行" },
  { id: "turbo", label: "极速直通", desc: "自动批准写操作" },
]

const EFFORT_OPTIONS: Array<{ id: ReasoningLevel; label: string }> = [
  { id: "off", label: "关闭" },
  { id: "low", label: "low" },
  { id: "medium", label: "medium" },
  { id: "high", label: "high" },
  { id: "max", label: "max" },
]

const TOOLSET_OPTIONS: Array<{ id: "minimal" | "modeling" | "full"; label: string; desc: string }> = [
  { id: "minimal", label: "极简交付", desc: "只保留浏览与导出所需工具" },
  { id: "modeling", label: "建模自愈", desc: "几何生成 + 纠偏自愈工具" },
  { id: "full", label: "全量工具", desc: "含规范检索、审图与全部工具" },
]

const DEFAULT_CONTEXT_WINDOW = 128000

// 首屏加载与手动切换必须走同一份解析,否则预算条会停在缺省窗口而与所选模型不符
const resolveContextWindow = (providers: ProviderItem[] | undefined, modelId: string): number => {
  for (const p of providers || []) {
    const m = (p.models || []).find((x) => x.name === modelId || x.id === modelId)
    if (m) return m.context_window ?? m.context_length ?? DEFAULT_CONTEXT_WINDOW
  }
  return DEFAULT_CONTEXT_WINDOW
}

const formatMessageTime = (ts?: string | number) => {
  if (!ts) return ""
  try {
    const d = new Date(ts)
    if (isNaN(d.getTime())) return ""
    return d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false })
  } catch {
    return ""
  }
}

const SUBAGENT_ROLES: Record<string, { title: string; desc: string; badgeColor: string; icon: React.FC<{ className?: string }> }> = {
  orchestrator: { title: "总控架构师", desc: "宏观方案编排与任务调度", badgeColor: "border-violet-500/30 text-violet-500 bg-violet-500/10", icon: Bot },
  planner: { title: "管网规划员", desc: "方案推演与标高规划求解", badgeColor: "border-sky-500/30 text-sky-500 bg-sky-500/10", icon: Compass },
  modeler: { title: "几何建模员", desc: "三维放样与管网构件生成", badgeColor: "border-amber-500/30 text-amber-500 bg-amber-500/10", icon: Hammer },
  critic_scad: { title: "结构质检员", desc: "网格流形核验与碰撞规避", badgeColor: "border-emerald-500/30 text-emerald-500 bg-emerald-500/10", icon: ShieldCheck },
  critic_render: { title: "渲染质检员", desc: "六维视觉评分与美学评估", badgeColor: "border-rose-500/30 text-rose-500 bg-rose-500/10", icon: Sparkles },
  researcher: { title: "国标检索员", desc: "GB/行业规范条文实时比对", badgeColor: "border-indigo-500/30 text-indigo-500 bg-indigo-500/10", icon: FileCode },
  deliver: { title: "出图交付员", desc: "CAD/IFC 工程真机导出协同", badgeColor: "border-teal-500/30 text-teal-500 bg-teal-500/10", icon: PackageCheck },
}

interface ChatThreadProps {
  sessionId: string | null
  sessionTitle?: string
  playbook?: string
  irData?: any
  onOpenSettings?: (tab?: string, modelId?: string) => void
  onUsageChange?: (used: number, ctx: number) => void
  onEventsChange?: (events: SessionEvent[]) => void
  onStatusChange?: (status: { running: boolean; currentModel: string; pendingApprovals: number; pendingQuestions?: number }) => void
  onSessionCreated?: (sessionId: string) => void
  isExpanded?: boolean
  onToggleExpand?: () => void
  width?: number
  style?: React.CSSProperties
  floatingMode?: boolean
  onCollapseChat?: () => void
  municipalState?: MunicipalState | null
  onAutoSyncCandidate?: (candidate: Record<string, any>, targetSessionId?: string) => Promise<void>
  onJumpToView?: (mode: WorkspaceViewMode) => void
  onFocusObject?: (id: string) => void
  onQuickExportVectorworks?: (opts?: { retryOf?: string }) => Promise<void>
  onAutoRefine?: () => Promise<void>
  autoRefining?: boolean
  /** 后端统一 RunProjection（驱动特色门禁带、固钉待办槽与三档密度视图） */
  projection?: RunProjectionSnapshot | null
  /** 无限画布当前选中的构件 ID（用于 Figma 式双向上下文芯片） */
  selectedObjectId?: string | null
  onClearSelection?: () => void
  onFocusGate?: (gate: GatePillItem) => void
  onResolveLock?: (path: string, decision: "keep" | "unlock") => void
  /** 来自底部 FloatingPromptPill 的待发送指令 */
  queuedPrompt?: { text: string; seq: number } | null
}

export const ChatThread: React.FC<ChatThreadProps> = ({
  sessionId,
  sessionTitle = "未选择会话",
  playbook,
  irData,
  onOpenSettings,
  onUsageChange,
  onEventsChange,
  onStatusChange,
  onSessionCreated,
  isExpanded = false,
  onToggleExpand,
  width,
  style,
  floatingMode = false,
  onCollapseChat,
  municipalState = null,
  onAutoSyncCandidate,
  onJumpToView,
  onFocusObject,
  onQuickExportVectorworks,
  onAutoRefine,
  autoRefining = false,
  projection = null,
  selectedObjectId = null,
  onClearSelection,
  onFocusGate,
  onResolveLock,
  queuedPrompt = null,
}) => {
  const [viewDensity, setViewDensity] = useState<"engineering" | "audit" | "dev">("engineering")
  const lastQueuedSeqRef = useRef<number>(0)
  useEffect(() => {
    if (!queuedPrompt || queuedPrompt.seq === lastQueuedSeqRef.current) return
    lastQueuedSeqRef.current = queuedPrompt.seq
    setInputText(queuedPrompt.text)
    window.requestAnimationFrame(() => composerRef.current?.focus())
  }, [queuedPrompt])
  const [exportingGate, setExportingGate] = useState(false)
  const [confirmHostExport, setConfirmHostExport] = useState(false)
  const [pendingCandidateImport, setPendingCandidateImport] = useState<{
    candidate: Record<string, any>
    sessionId?: string
  } | null>(null)
  const [events, setEvents] = useState<SessionEvent[]>([])
  const [inputText, setInputText] = useState("")
  const [sending, setSending] = useState(false)
  const [approvals, setApprovals] = useState<ApprovalItem[]>([])
  const [decidingId, setDecidingId] = useState<string | null>(null)
  const [showIR, setShowIR] = useState(false)
  const [runActive, setRunActive] = useState(false)
  const [questions, setQuestions] = useState<InteractiveQuestionItem[]>([])
  const [stopping, setStopping] = useState(false)

  // Current model selection
  const [modelsData, setModelsData] = useState<ModelsSettingsData | null>(null)
  const [currentModel, setCurrentModel] = useState<string>("")
  // 思考模式(统一 5 档)+ 上下文窗口 + 已用 token(用量条)+ 语音 + 斜杠命令
  const [effort, setEffort] = useState<ReasoningLevel>("medium")
  const [contextWindow, setContextWindow] = useState<number>(DEFAULT_CONTEXT_WINDOW)
  const [usedTokens, setUsedTokens] = useState<number>(0)
  // 实时估算/解析会话上下文已用 Token 数量
  useEffect(() => {
    let count = 0
    events.forEach((ev) => {
      const p = ev.payload || {}
      if (p.usage?.total_tokens) {
        count = Math.max(count, p.usage.total_tokens)
      } else if (p.content && typeof p.content === "string") {
        count += Math.ceil(p.content.length * 0.8)
      }
    })
    setUsedTokens(count)
  }, [events])

  // Context 预算比率与百分比 (驱动发送键外围环形进度条)
  const ctxRatio = Math.min(1, Math.max(0, usedTokens / Math.max(contextWindow, 1)))
  const ctxPct = Math.round(ctxRatio * 100)
  // 服务端自动压缩预算比 (/api/v1/context → compaction.context_budget_ratio,缺省 0.8)
  const [budgetRatio, setBudgetRatio] = useState(0.8)
  useEffect(() => {
    api
      .getContextInfo()
      .then((res) => {
        const r = res?.compaction?.context_budget_ratio
        if (typeof r === "number" && r > 0 && r <= 1) setBudgetRatio(r)
      })
      .catch(() => {})
  }, [])
  const budgetPct = Math.round(budgetRatio * 100)

  // Context 预算上报 App → Header 预算条(pi-mono 范式)
  // 用 ref 持有回调，避免父组件未 memo 化内联回调引发 Maximum update depth exceeded 死循环
  const onUsageChangeRef = useRef(onUsageChange)
  const onEventsChangeRef = useRef(onEventsChange)
  const onStatusChangeRef = useRef(onStatusChange)
  useEffect(() => {
    onUsageChangeRef.current = onUsageChange
    onEventsChangeRef.current = onEventsChange
    onStatusChangeRef.current = onStatusChange
  })

  useEffect(() => {
    onUsageChangeRef.current?.(usedTokens, contextWindow)
  }, [usedTokens, contextWindow])

  // 运行事件上报 App → 中央底部终端 (VS Code 范式)
  useEffect(() => {
    onEventsChangeRef.current?.(events)
  }, [events])

  // 运行状态与待审批数上报 App → 全局状态栏 StatusBar (VS Code 范式)
  useEffect(() => {
    onStatusChangeRef.current?.({
      running: runActive || sending,
      currentModel,
      pendingApprovals: approvals.length,
      pendingQuestions: questions.filter((q) => !q.status || q.status === "pending").length,
    })
  }, [runActive, sending, currentModel, approvals.length, questions])
  const [voiceOn, setVoiceOn] = useState(false)
  const [showCommands, setShowCommands] = useState(false)
  // 长 assistant 消息折叠(默认收起显示总结)+ 展开态
  const [expandedMsgs, setExpandedMsgs] = useState<Record<string, boolean>>({})
  // 运行中继续发送 → 排队(当前任务完成后依次自动发送)
  const [queuedMsgs, setQueuedMsgs] = useState<string[]>([])
  const [showQueuedList, setShowQueuedList] = useState(false)
  // 确认后的执行计划 spec(可编辑+Given-When-Then 验收)
  const [, setPlanSpec] = useState<any[] | null>(null)
  // 四档本地 Agent Harness 权限：全局默认值 vs 当前会话运行实例权限隔离
  const [globalPermissionMode, setGlobalPermissionMode] = useState<LocalPermissionMode>(() => {
    const saved = readStored("wb_permission_mode")
    return saved === "request_review" || saved === "auto" || saved === "turbo" ? saved : "default"
  })
  const userChangedGlobalPermRef = useRef(false)
  const [runPermission, setRunPermission] = useState<{ sessionId: string; mode: LocalPermissionMode } | null>(null)
  const permissionMode: LocalPermissionMode =
    (runPermission && runPermission.sessionId === sessionId ? runPermission.mode : null) ?? globalPermissionMode
  // 只读规划 / 智能执行 与 工具审批权限档位 彻底解耦：切换审批强度不会把对话意外变成只读
  const [chatTurnMode, setChatTurnMode] = useState<"plan" | "agent">(() =>
    readStored("wb_chat_turn_mode") === "plan" ? "plan" : "agent"
  )
  const chatMode: "plan" | "agent" = chatTurnMode
  const [modelGateNotice, setModelGateNotice] = useState<string | null>(null)
  const [lastSendError, setLastSendError] = useState<{
    message: string
    code?: string
    status?: number
    text: string
    sessionId: string | null
    ts: number
  } | null>(null)
  useEffect(() => {
    api
      .getPermissionMode()
      .then((res) => {
        if (res?.permission_mode && !userChangedGlobalPermRef.current) {
          setGlobalPermissionMode(res.permission_mode)
          writeStored("wb_permission_mode", res.permission_mode)
        }
      })
      .catch(() => {})
  }, [])
  // 通用交互偏好（与 Settings → 通用 页签实时联动）
  const [sendShortcut, setSendShortcut] = useState<"enter" | "cmd_enter">(() =>
    readStored("wb_send_shortcut") === "cmd_enter" ? "cmd_enter" : "enter"
  )
  const [followupMode, setFollowupMode] = useState<"queue" | "steer">(() =>
    readStored("wb_followup_mode") === "steer" ? "steer" : "queue"
  )
  const [showCtxUsage, setShowCtxUsage] = useState<boolean>(() => readBool("wb_show_ctx_usage", true))
  useEffect(() => {
    return on("wb-settings-change", () => {
      setSendShortcut(readStored("wb_send_shortcut") === "cmd_enter" ? "cmd_enter" : "enter")
      setFollowupMode(readStored("wb_followup_mode") === "steer" ? "steer" : "queue")
      setShowCtxUsage(readBool("wb_show_ctx_usage", true))
    })
  }, [])
  // 全局工具集预设：与顶栏同一来源，切换后广播给顶栏刷新
  const [toolsetPreset, setToolsetPreset] = useState<string>("modeling")
  const [settingsOpen, setSettingsOpen] = useState(false)
  useEffect(() => {
    const refreshToolset = () => {
      api.getToolset().then((res) => {
        if (res?.preset) setToolsetPreset(res.preset)
      }).catch(() => {})
    }
    refreshToolset()
    return on("wb-toolset-change", refreshToolset)
  }, [])
  const handleToolsetChange = (preset: "minimal" | "modeling" | "full") => {
    const prev = toolsetPreset
    setToolsetPreset(preset)
    api.setToolset(preset)
      .then(() => {
        emit("wb-toolset-change", { preset })
        toast.success(`已切换工具集：${TOOLSET_OPTIONS.find((t) => t.id === preset)?.label || preset}`)
      })
      .catch((err: any) => {
        setToolsetPreset(prev)
        toast.error(`切换工具集失败: ${err?.message || "未知错误"}`)
      })
  }

  const handlePermissionModeChange = async (next: LocalPermissionMode) => {
    const labelMap: Record<LocalPermissionMode, string> = {
      request_review: "每次确认（所有写操作与高风险工具逐条审批）",
      default: "关键确认（关键操作审批，常规读取放行）",
      auto: "工作区自治（工作区内自主执行，越界/高危仍需审批）",
      turbo: "极速直通（自动批准写操作，仍受系统安全边界约束）",
    }
    const targetSid = sessionId
    if (runActive && targetSid) {
      const prevRunPerm = runPermission
      setRunPermission({ sessionId: targetSid, mode: next })
      try {
        await api.setRunPermissionMode(targetSid, next)
        toast.success(`当前运行权限已切换: ${labelMap[next]}`)
      } catch (e: any) {
        setRunPermission(prevRunPerm)
        toast.error("权限切换失败: " + (e?.message || String(e)))
      }
      return
    }
    if (resumableRun && targetSid) {
      setRunPermission({ sessionId: targetSid, mode: next })
      toast.info(`恢复后将使用权限档位: ${labelMap[next]}`)
      return
    }
    const prevGlobal = globalPermissionMode
    userChangedGlobalPermRef.current = true
    setGlobalPermissionMode(next)
    writeStored("wb_permission_mode", next)
    try {
      await api.setPermissionMode(next)
      toast.success(`默认权限档位已切换: ${labelMap[next]}`)
    } catch (e: any) {
      setGlobalPermissionMode(prevGlobal)
      writeStored("wb_permission_mode", prevGlobal)
      toast.error("权限切换失败: " + (e?.message || String(e)))
    }
  }

  // 对话内交互式问题卡片 (多选 + 自定义文本) & 打断续跑态
  const [customQuestionInputs, setCustomQuestionInputs] = useState<Record<string, string>>({})
  const [answeringQuestionId, setAnsweringQuestionId] = useState<string | null>(null)
  const [approvalInstructions, setApprovalInstructions] = useState<Record<string, string>>({})
  const [resumableRun, setResumableRun] = useState(false)
  const [resumePrompt, setResumePrompt] = useState("")
  const [resuming, setResuming] = useState(false)
  // @mention 引用(@ir/@rule/@file/@memory)+ 选中引用列表 + 弹出面板键盘游标
  const [mentionOpen, setMentionOpen] = useState(false)
  const [mentionQuery, setMentionQuery] = useState("")
  const [refs, setRefs] = useState<Array<{ kind: string; name: string }>>([])
  const [popupIdx, setPopupIdx] = useState(0)
  // 发送历史回溯 (↑/↓) 与双按 Esc 打断防误触计时
  const [sessionPrompts, setSessionPrompts] = useState<string[]>([])
  const [historyCursor, setHistoryCursor] = useState(-1)
  const [draftBeforeHistory, setDraftBeforeHistory] = useState("")
  const lastEscAtRef = useRef(0)
  const composerRef = useRef<HTMLTextAreaElement | null>(null)

  // Collapsed tool calls
  const [collapsedTools, setCollapsedTools] = useState<Record<string, boolean>>({})

  // 流式对话：正在生成的 assistant 消息（打字机效果）+ 中断控制器
  const [streamingMsg, setStreamingMsg] = useState<{ content: string; reasoning: string } | null>(null)
  const abortRef = useRef<AbortController | null>(null)
  const abortOwnerRef = useRef<string | null>(null)
  const prevEffectSessionIdRef = useRef<string | null | undefined>(sessionId)

  const scrollRef = useRef<HTMLDivElement | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const sessionIdRef = useRef(sessionId)
  useEffect(() => {
    sessionIdRef.current = sessionId
  }, [sessionId])

  // Load events（合并服务端真实账本 + 尚未落盘的乐观用户消息，绝不把刚发出的提问覆盖消失）
  const loadEvents = async () => {
    const targetSid = sessionId
    if (!targetSid) {
      setEvents([])
      return
    }
    try {
      const evs = await api.getSessionEvents(targetSid)
      if (sessionIdRef.current !== targetSid) return
      setEvents((prev) => {
        const serverUsers = new Set(
          evs
            .filter((e) => e.type === "message" && e.payload?.role === "user")
            .map((e) => String(e.payload?.content || "").trim())
        )
        const stillPending = prev.filter((e) => {
          if (!String(e.id || "").startsWith("opt-")) return false
          const content = String(e.payload?.content || "").trim()
          if (serverUsers.has(content)) return false
          const age = Date.now() - Date.parse(String(e.created_at || ""))
          return !Number.isFinite(age) || age < 60000
        })
        const merged = [...evs, ...stillPending]
        if (
          prev.length === merged.length &&
          prev.every((p, i) => p.id === merged[i]?.id)
        ) {
          return prev
        }
        return merged
      })
    } catch (e) {
      console.error(e)
    }
  }

  // Load approvals
  const loadApprovals = async () => {
    try {
      const res = await api.listApprovals().catch(() => [])
      setApprovals(res.filter((a) => a.status === "pending"))
    } catch (e) {
      console.error(e)
    }
  }

  // Load interactive questions (多选/自定义输入)
  const loadQuestions = async () => {
    const targetSid = sessionId
    try {
      const res = await api.getQuestions(targetSid || undefined).catch(() => [])
      if (sessionIdRef.current !== targetSid) return
      setQuestions(res.filter((q) => !q.status || q.status === "pending"))
    } catch (e) {
      console.error(e)
    }
  }

  // Load models config（真实 llm_ready 判定：基线 TOML 或已启用且有 Key 的自定义供应商）
  const loadModels = async () => {
    try {
      const res = await api.getModelsSettings().catch(() => null)
      if (res) {
        setModelsData(res)
        const ready = typeof res.llm_ready === "boolean"
          ? res.llm_ready
          : (typeof res.baseline?.llm_ready === "boolean"
              ? res.baseline.llm_ready
              : (res.providers || []).some((p) => p.enabled !== false && (p.key_set || p.api_key) && (p.models || []).length > 0))
        const effectiveModel = res.baseline?.effective_model || res.current || ""
        if (ready && effectiveModel) {
          setCurrentModel(effectiveModel)
          setContextWindow(resolveContextWindow(res.providers || [], effectiveModel))
        } else {
          setCurrentModel("")
        }
      }
    } catch (e) {
      console.error(e)
    }
  }

  const llmReady = modelsData
    ? (typeof modelsData.llm_ready === "boolean"
        ? modelsData.llm_ready
        : (typeof modelsData.baseline?.llm_ready === "boolean"
            ? modelsData.baseline.llm_ready
            : (modelsData.providers || []).some((p) => p.enabled !== false && (p.key_set || p.api_key) && (p.models || []).length > 0)))
    : null

  useEffect(() => {
    if (llmReady === true) setModelGateNotice(null)
  }, [llmReady])

  useEffect(() => {
    setLastSendError(null)
    setModelGateNotice(null)
  }, [sessionId])

  // 设置弹层或其他视图保存模型配置后广播重拉,避免 modelsData/currentModel/contextWindow 陈旧
  // (loadModels 不读组件 state,空依赖闭包安全)
  useEffect(() => {
    const refreshModels = () => loadModels()
    return on("wb-models-change", refreshModels)
  }, [])

  // 运行状态查询：驱动「停止/打断」「继续恢复」与单次运行权限回显
  const checkRunActive = async () => {
    const targetSid = sessionId
    if (!targetSid) {
      setRunActive(false)
      setResumableRun(false)
      return
    }
    try {
      const res = await api.getActiveRun()
      if (sessionIdRef.current !== targetSid) return
      const runs: any[] = res?.runs || (res?.run ? [res.run] : [])
      const mine = runs.find((r) => r.session_id === targetSid)
      setRunActive(Boolean(mine?.active))
      setResumableRun(Boolean(mine && !mine.active && mine.status === "interrupted"))
      const pm = mine?.permission_mode
      if (pm === "request_review" || pm === "default" || pm === "auto" || pm === "turbo") {
        setRunPermission({ sessionId: targetSid, mode: pm })
      } else if (!mine) {
        setRunPermission((cur) => (cur?.sessionId === targetSid ? null : cur))
      }
    } catch {
      if (sessionIdRef.current === targetSid) {
        setRunActive(false)
        setResumableRun(false)
      }
    }
  }

  // 事件加载：优先 SSE 实时跟随（/events/stream，EventSource 无法设请求头 → ?token= 鉴权），
  // 断开回退 3s 轮询；兜底期间每 ~30s 尝试恢复 SSE，onopen 成功后停轮询（断流自愈）
  useEffect(() => {
    loadEvents()
    loadApprovals()
    loadQuestions()
    loadModels()

    if (!sessionId) {
      const timer = setInterval(() => {
        if (document.hidden) return
        loadApprovals()
        loadQuestions()
      }, 12000)
      return () => clearInterval(timer)
    }

    let disposed = false
    let fallbackTimer: ReturnType<typeof setInterval> | null = null
    let retryTimer: ReturnType<typeof setInterval> | null = null
    let es: EventSource | null = null
    let lastErrorSyncAt = 0

    const stopFallback = () => {
      if (fallbackTimer) clearInterval(fallbackTimer)
      fallbackTimer = null
    }
    const stopRetry = () => {
      if (retryTimer) clearInterval(retryTimer)
      retryTimer = null
    }
    const startFallback = () => {
      if (!fallbackTimer) {
        // SSE 断开时的兜底只补拉事件流；approvals/questions 统一由下方 8s approvalTimer 负责，避免双份重复请求
        fallbackTimer = setInterval(() => {
          if (document.hidden) return
          loadEvents()
        }, 10000)
      }
      if (!retryTimer) {
        retryTimer = setInterval(connect, 30000)
      }
    }

    function connect() {
      if (disposed) return
      try {
        es = new EventSource(buildSessionEventsStreamUrl(sessionId!))
        es.onopen = () => {
          // SSE 恢复成功：停轮询与重试
          stopFallback()
          stopRetry()
        }
        es.onmessage = (msg) => {
          try {
            const ev = JSON.parse(msg.data) as SessionEvent
            if (!ev.created_at && (ev as any).timestamp) {
              ev.created_at = (ev as any).timestamp
            }
            setEvents((prev) => {
              if (ev.id && prev.some((p) => p.id === ev.id)) return prev
              // 服务端真实 user 事件到达：自动移除同内容的乐观 opt- 占位，避免气泡重复
              const filtered = ev.type === "message" && ev.payload?.role === "user"
                ? prev.filter((p) => !(String(p.id || "").startsWith("opt-") && String(p.payload?.content || "").trim() === String(ev.payload?.content || "").trim()))
                : prev
              return [...filtered, ev]
            })
            // 审批请求/交互问题信号：立即刷新决策门卡片
            if (isApprovalSignal(ev)) loadApprovals()
            const ct = ev.payload?.customType
            if (ct === "interactive_question" || ct === "interactive_answer") loadQuestions()
            if (ct === "run_interrupted" || ct === "run_resumed" || ct === "run_completed" || ct === "run_started") checkRunActive()
          } catch {}
        }
        es.onerror = () => {
          // 服务端寿命到期关流或网络断开：关闭旧实例并启动 10s 低频事件兜底 + 30s SSE 重连；
          // 立即补拉做 10s 节流，防止抖动重连时请求风暴
          es?.close()
          es = null
          if (disposed) return
          const now = Date.now()
          if (!document.hidden && now - lastErrorSyncAt > 10000) {
            lastErrorSyncAt = now
            loadEvents()
            checkRunActive()
          }
          startFallback()
        }
      } catch {
        startFallback()
      }
    }
    connect()

    const approvalTimer = setInterval(() => {
      if (document.hidden) return
      loadApprovals()
      loadQuestions()
    }, 8000)
    return () => {
      disposed = true
      es?.close()
      stopFallback()
      stopRetry()
      clearInterval(approvalTimer)
    }
  }, [sessionId])

  // 运行状态轮询：仅随会话或发送态切换刷新 + 8s 低频巡检（不再随 events.length 每条事件打一次接口）
  useEffect(() => {
    if (!sessionId) {
      setRunActive(false)
      return
    }
    checkRunActive()
    const timer = setInterval(() => {
      if (document.hidden) return
      checkRunActive()
    }, 8000)
    return () => clearInterval(timer)
  }, [sessionId, sending])

  const handleStopRun = async () => {
    if (!sessionId || stopping) return
    setStopping(true)
    try {
      await api.stopRun(sessionId)
      toast.success("已发送停止指令：运行将在下一个审批门处安全中止")
      stoppedRef.current = true
      setRunActive(false)
      await loadEvents()
    } catch (e: any) {
      toast.error("停止失败: " + e.message)
    } finally {
      setStopping(false)
    }
  }

  const handleInterruptRun = async () => {
    if (!sessionId || stopping) return
    setStopping(true)
    try {
      await api.interruptRun(sessionId)
      toast.info("已优雅打断当前任务：检查点已保存，可随时补充指示并继续恢复")
      stoppedRef.current = true
      setRunActive(false)
      setResumableRun(true)
      await loadQuestions()
      await loadEvents()
    } catch (e: any) {
      toast.error("打断失败: " + (e?.message || String(e)))
    } finally {
      setStopping(false)
    }
  }

  const handleResumeRun = async (customPrompt?: string) => {
    if (!sessionId || resuming) return
    setResuming(true)
    try {
      const promptToSend = (customPrompt ?? resumePrompt).trim()
      const scopedPerm = runPermission?.sessionId === sessionId ? runPermission.mode : undefined
      await api.resumeRun(sessionId, {
        ...(promptToSend ? { prompt: promptToSend } : {}),
        ...(scopedPerm ? { permission_mode: scopedPerm } : {}),
      })
      toast.success("已从上次中断检查点继续运行任务")
      setResumePrompt("")
      setResumableRun(false)
      setRunActive(true)
      await loadEvents()
    } catch (e: any) {
      toast.error("恢复继续失败: " + (e?.message || String(e)))
    } finally {
      setResuming(false)
    }
  }

  const handleAnswerQuestion = async (
    questionId: string,
    payload: { selected_id?: string; custom_text?: string; cancelled?: boolean }
  ) => {
    setAnsweringQuestionId(questionId)
    try {
      await api.answerQuestion(questionId, payload)
      setCustomQuestionInputs((prev) => {
        const next = { ...prev }
        delete next[questionId]
        return next
      })
      toast.success("已提交决策答复，继续求解中")
      await loadQuestions()
      await loadEvents()
    } catch (e: any) {
      toast.error("提交问题答复失败: " + (e?.message || String(e)))
    } finally {
      setAnsweringQuestionId(null)
    }
  }

  // 实时活动状态行（Claude Code / Devin 风格）：当前子代理角色 · 当前工具 · 已运行时长
  const busy = sending || runActive
  const activity = React.useMemo(() => deriveRunActivity(events), [events])
  const threadItems = React.useMemo(() => deriveThreadView(events), [events])
  const [activityNow, setActivityNow] = useState(() => Date.now())
  const runStartedRef = useRef<number | null>(null)
  useEffect(() => {
    if (!busy) return
    if (runStartedRef.current == null) runStartedRef.current = Date.now()
    setActivityNow(Date.now())
    const t = setInterval(() => setActivityNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [busy])
  const fmtElapsed = (sec: number) =>
    sec < 60 ? `${sec}s` : `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`
  const elapsedSec =
    busy && runStartedRef.current != null
      ? Math.max(0, Math.floor((activityNow - runStartedRef.current) / 1000))
      : 0
  const activityRoleTitle = activity.role
    ? SUBAGENT_ROLES[activity.role]?.title || (activity.role === "assistant" ? "智能体" : activity.role)
    : ""
  const activityText = busy
    ? sending
      ? `模型流式推理中... · ${fmtElapsed(elapsedSec)}`
      : [activityRoleTitle || activity.tool ? "" : "工程求解器运算中...", activityRoleTitle, activity.tool, fmtElapsed(elapsedSec)]
          .filter(Boolean)
          .join(" · ")
    : ""

  // 运行收尾行：run active→idle 时从已有事件推导工具调用次数与用时；被中断的运行显示「已中断」
  const [wrapUp, setWrapUp] = useState<{ interrupted: boolean; toolCalls: number; seconds: number } | null>(null)
  const stoppedRef = useRef(false)
  const prevRunActiveRef = useRef(false)
  useEffect(() => {
    if (runActive && !prevRunActiveRef.current) setWrapUp(null) // 新运行开始,清掉上一次收尾行
    if (!runActive && prevRunActiveRef.current) {
      const until = Date.now()
      const stats = deriveRunWrapUp(events, runStartedRef.current ?? until, until)
      setWrapUp({ interrupted: stoppedRef.current, ...stats })
      stoppedRef.current = false
    }
    prevRunActiveRef.current = runActive
  }, [runActive, events])

  // 会话切换：中止旧流式响应并重置所有会话作用域瞬态，避免跨会话残留
  useEffect(() => {
    const prevSid = prevEffectSessionIdRef.current
    prevEffectSessionIdRef.current = sessionId
    // 草稿会话首次发送自动建会话时：sessionId 从 null -> 新 ID 是在「收养当前新会话」，
    // 正在进行的流正属于这个新 sessionId，绝不能当作「用户切换会话」中止或清空！
    const isAdoptingNewlyCreatedSession =
      !prevSid && !!sessionId && abortOwnerRef.current === sessionId
    if (!isAdoptingNewlyCreatedSession) {
      abortRef.current?.abort()
      abortOwnerRef.current = null
      setSending(false)
      setStreamingMsg(null)
    }
    runStartedRef.current = null
    prevRunActiveRef.current = false
    stoppedRef.current = false
    lastEscAtRef.current = 0
    setWrapUp(null)
    setStopping(false)
    setHistoryCursor(-1)
    setDraftBeforeHistory("")
    setShowCommands(false)
    setMentionOpen(false)
    setSessionPrompts([])
    setRefs([])
    setQueuedMsgs([])
    setShowQueuedList(false)
    setPendingCandidateImport(null)
    setConfirmHostExport(false)
    setApprovalInstructions({})
    setCustomQuestionInputs({})
    setResumePrompt("")
    setResumableRun(false)
    setRunPermission(null)
  }, [sessionId])

  // Esc 全局打断（对齐现有打断按钮 handler；输入框聚焦/组合键/长按重复时不劫持）
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || !busy || e.repeat || e.isComposing) return
      const t = e.target as HTMLElement | null
      if (t && (t.tagName === "TEXTAREA" || t.tagName === "INPUT" || t.isContentEditable)) return
      e.preventDefault()
      handleStopAll()
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [busy])

  // 记录用户是否处于视口底部（若用户向上翻阅查阅历史，轮询/新事件绝不强制滚到底部打扰用户）
  const isNearBottomRef = useRef(true)
  const handleScroll = () => {
    if (!scrollRef.current) return
    const { scrollTop, scrollHeight, clientHeight } = scrollRef.current
    isNearBottomRef.current = scrollHeight - scrollTop - clientHeight < 120
  }

  // 智能平滑贴底：仅在处于底部或流式生成时滚动
  useEffect(() => {
    if (scrollRef.current && (isNearBottomRef.current || streamingMsg)) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight
    }
  }, [events.length, approvals.length, streamingMsg])

  // 运行中插话纠偏(Devin/Codex 范式 mid-run steering):注入指令而不打断当前任务
  const handleSteer = async (overrideText?: string) => {
    const text = (overrideText ?? inputText).trim()
    if (!text || !sessionId || !runActive) return
    try {
      const res = await api.steerRun(sessionId, text)
      if (overrideText === undefined) setInputText("")
      setHistoryCursor(-1)
      setSessionPrompts((prev) => (prev[prev.length - 1] === text ? prev : [...prev.slice(-49), text]))
      toast.success(`纠偏指令已注入（待决 ${res.pending} 条）`, {
        description: "已写会话流+审计留痕；审批门与后续角色可消费",
      })
      await loadEvents()
    } catch (e: any) {
      toast.error("插话失败: " + e.message)
    }
  }

  const handlePromoteQueuedToSteer = async (idx: number, queuedText: string) => {
    if (!sessionId || !runActive) return
    try {
      const res = await api.steerRun(sessionId, queuedText)
      setQueuedMsgs((list) => list.filter((_, i) => i !== idx))
      toast.success(`已转为立即插话纠偏（待决 ${res.pending} 条）`)
      await loadEvents()
    } catch (e: any) {
      toast.error("转插话失败: " + (e?.message || String(e)))
    }
  }

  const handleSendMessage = async (
    e?: React.FormEvent,
    overrideText?: string,
    options?: { forceQueue?: boolean }
  ) => {
    e?.preventDefault()
    const text = (overrideText || inputText).trim()
    if (!text) return
    setShowCommands(false)
    setMentionOpen(false)
    setHistoryCursor(-1)
    setDraftBeforeHistory("")

    // 本地斜杠命令（/solve 除外）直接分派，避免污染模型对话流
    if (text.startsWith("/")) {
      const head = text.split(/\s+/)[0].toLowerCase()
      if (head === "/model") {
        if (!overrideText) setInputText("")
        onOpenSettings?.("models")
        return
      }
      if (head !== "/solve" && SLASH_COMMANDS.some((c) => c.cmd === head)) {
        if (!overrideText) setInputText("")
        runCommand(text)
        return
      }
    }

    // 运行中(sending || runActive)→ 显式点排队按钮必排队，否则按 followupMode 决定插话或排队
    if ((sending || runActive) && !overrideText) {
      if (!options?.forceQueue && runActive && sessionId && followupMode === "steer") {
        await handleSteer(text)
        return
      }
      setQueuedMsgs((q) => [...q, text])
      setInputText("")
      setSessionPrompts((prev) => (prev[prev.length - 1] === text ? prev : [...prev.slice(-49), text]))
      toast.info(`已加入排队：当前任务完成后自动执行 (第 ${queuedMsgs.length + 1} 条)`)
      return
    }
    // 模型引擎预检：未配置 API Key 时前端直接拦截并引导去「模型服务」，输入草稿完整保留，绝不降级跑离线模板
    const keyConfigured = modelsData
      ? (typeof modelsData.llm_ready === "boolean"
          ? modelsData.llm_ready
          : (typeof modelsData.baseline?.llm_ready === "boolean"
              ? modelsData.baseline.llm_ready
              : (modelsData.providers || []).some((p) => p.enabled !== false && (p.key_set || p.api_key))))
      : llmReady
    if (keyConfigured === false) {
      const notice = "未配置模型 API Key：Harness 必须由真实大模型驱动，不会运行离线模板。你的输入已保留，请在「模型服务」填写 Key 后直接发送。"
      setModelGateNotice(notice)
      toast.error("请先配置模型 API Key（已保留你的输入）", { duration: 4000 })
      onOpenSettings?.("models")
      return
    }

    setInputText("")
    setModelGateNotice(null)
    setLastSendError(null)
    setShowIR(false)
    setSessionPrompts((prev) => (prev[prev.length - 1] === text ? prev : [...prev.slice(-49), text]))
    setSending(true)

    // 乐观插入用户消息（即时可见；流式结束或失败重拉时用服务端账本合并替换）
    const fakeEvent: SessionEvent = {
      id: "opt-" + Date.now(),
      type: "message",
      created_at: new Date().toISOString(),
      payload: { role: "user", content: text },
    }
    setEvents((prev) => [...prev.filter((p) => p.id !== fakeEvent.id), fakeEvent])

    // /solve 明确指令走市政 Harness 完整工具循环（HTTP /runs 走 agent + permissionMode，无 Key 后端返回 422）
    if (text.startsWith("/solve")) {
      try {
        const res = await api.startRun(text, playbook || "municipal_utility", "agent", undefined, permissionMode)
        if (res?.session_id && res.session_id !== sessionId) {
          sessionIdRef.current = res.session_id
          onSessionCreated?.(res.session_id)
        } else {
          await loadEvents()
        }
        toast.success("模型 Harness 任务已启动（规划 → 工具校核 → 门禁确认），可在上方查看实时事件")
      } catch (err: any) {
        console.error(err)
        const msg = normalizeModelError(err)
        setLastSendError({
          message: msg,
          code: String(err?.code || ""),
          status: Number(err?.status || 0),
          text,
          sessionId: sessionIdRef.current || null,
          ts: Date.now(),
        })
        setInputText(text)
        toast.error("模型 Harness 启动失败：" + msg, { duration: 5000 })
      } finally {
        setSending(false)
      }
      return
    }

    // 若当前无 session_id，先自动建真实会话并同步 ref（保证乐观消息与流式事件都落在同一 sessionId 下）
    let effectiveSessionId = sessionId
    if (!effectiveSessionId) {
      try {
        const created = await api.createSession({
          title: text.slice(0, 30),
          playbook: playbook || "municipal_utility",
        })
        effectiveSessionId = created.session_id
        sessionIdRef.current = effectiveSessionId
        onSessionCreated?.(created.session_id)
      } catch (e: any) {
        console.error("自动建会话失败:", e)
        const msg = "创建会话失败：" + (e?.message || String(e))
        setSending(false)
        setEvents((prev) => prev.filter((p) => p.id !== fakeEvent.id))
        setInputText(text)
        setLastSendError({ message: msg, text, sessionId: null, ts: Date.now() })
        toast.error(msg)
        return
      }
    }

    // 本轮附带的 @refs 消费后即清空，避免污染后续无关对话
    const outgoingRefs = refs
    if (outgoingRefs.length > 0) setRefs([])

    // 普通对话 → 流式打字机（思考态 + 逐字正文 + 光标 + 可中断；失败由 catch 统一收尾）
    setStreamingMsg({ content: "", reasoning: "" })
    let streamedReplyText = ""
    let streamFrameError = ""
    const ctrl = new AbortController()
    abortRef.current = ctrl
    abortOwnerRef.current = effectiveSessionId || null
    try {
      await api.streamChat(
        text,
        effectiveSessionId || undefined,
        {
          onDelta: (t) => {
            streamedReplyText += t
            setStreamingMsg((prev) => (prev ? { ...prev, content: prev.content + t } : prev))
          },
          onReasoning: (t) =>
            setStreamingMsg((prev) => (prev ? { ...prev, reasoning: prev.reasoning + t } : prev)),
          onUsage: (u) => setUsedTokens((prev) => prev + (u.total_tokens || u.completion_tokens || 0)),
          onError: (m) => { streamFrameError = m || "模型流式输出返回错误" },
        },
        ctrl.signal,
        effort,
        chatMode,
        outgoingRefs,
        permissionMode
      )
      if (sessionIdRef.current !== (effectiveSessionId || null)) {
        return
      }
      // done：后端已落盘 user+assistant，拉真实事件替换乐观/流式态
      let latestEvs: SessionEvent[] = []
      if (effectiveSessionId) {
        latestEvs = await api.getSessionEvents(effectiveSessionId)
        if (sessionIdRef.current !== (effectiveSessionId || null)) {
          return
        }
        setEvents(latestEvs)
      } else {
        await loadEvents()
      }
      if (onAutoSyncCandidate && sessionIdRef.current === (effectiveSessionId || null)) {
        const lastAssistant = [...latestEvs].reverse().find((e) => e.type === "message" && e.payload?.role === "assistant" && !e.payload?.is_error)?.payload?.content
        const candidateText = streamedReplyText || (typeof lastAssistant === "string" ? lastAssistant : "")
        const extracted = extractMunicipalCandidateFromReply(candidateText)
        if (extracted) {
          if (!municipalState && chatMode !== "plan") {
            void onAutoSyncCandidate(extracted, effectiveSessionId || undefined)
          } else {
            setPendingCandidateImport({ candidate: extracted, sessionId: effectiveSessionId || undefined })
          }
        }
      }
    } catch (err: any) {
      const isAbort = err?.name === "AbortError" || ctrl.signal.aborted
      if (sessionIdRef.current !== (effectiveSessionId || null)) {
        return
      }
      if (isAbort) {
        // 用户主动打断：后端 finally 已把已生成部分落盘，重拉展示部分回复
        if (effectiveSessionId) {
          try {
            const latest = await api.getSessionEvents(effectiveSessionId)
            setEvents(latest)
          } catch { /* ignore */ }
        }
        toast.info("已停止生成，已产出的内容已保留并落盘")
      } else {
        const msg = normalizeModelError(err, streamFrameError)
        const errCode = String(err?.code || "")
        const errStatus = Number(err?.status || 0)
        let serverHasUser = false
        let serverPersistedErrorCard = false
        // 发送前已存在的持久错误卡指纹（闭包 events 即本轮发起前快照），防止历史旧红卡误吞本次断网兜底卡
        const prevErrSigs = new Set(
          events
            .filter((e) => e.type === "message" && e.payload?.is_error)
            .map((e) => `${(e as any).timestamp || e.created_at || ""}|${String(e.payload?.content || "")}`)
        )
        if (effectiveSessionId) {
          try {
            const latest = await api.getSessionEvents(effectiveSessionId)
            serverHasUser = latest.some((e) => e.type === "message" && e.payload?.role === "user" && String(e.payload?.content || "").trim() === text)
            serverPersistedErrorCard = latest.some(
              (e) =>
                e.type === "message" &&
                e.payload?.role === "assistant" &&
                !!e.payload?.is_error &&
                !prevErrSigs.has(`${(e as any).timestamp || e.created_at || ""}|${String(e.payload?.content || "")}`)
            )
            if (serverHasUser) {
              // 服务端已把 user + is_error assistant 成对落盘：直接展示真实账本
              setEvents(latest)
            } else {
              // 服务端未写入（如 422 前置拦截或断网）：保留乐观提问气泡并加失败标记
              setEvents((prev) => {
                const rest = prev.filter((p) => p.id !== fakeEvent.id)
                return [...rest, { ...fakeEvent, payload: { ...fakeEvent.payload, failed: true } }]
              })
            }
          } catch {
            setEvents((prev) => {
              const rest = prev.filter((p) => p.id !== fakeEvent.id)
              return [...rest, { ...fakeEvent, payload: { ...fakeEvent.payload, failed: true } }]
            })
          }
        }
        // 草稿回填空输入框（若用户在等待期间输入了新内容则不覆盖）
        setInputText((cur) => (cur.trim() ? cur : text))
        if (serverPersistedErrorCard) {
          // 对话流中已有持久化红色失败卡（含重试与检查配置入口），不再叠一张重复的临时大卡
          setLastSendError(null)
        } else {
          setLastSendError({
            message: msg,
            code: errCode,
            status: errStatus,
            text,
            sessionId: effectiveSessionId || null,
            ts: Date.now(),
          })
        }
        toast.error("模型调用失败（已保留提问，可重试）：" + msg, { duration: 5000 })
      }
    } finally {
      setStreamingMsg(null)
      if (abortRef.current === ctrl) {
        abortRef.current = null
        abortOwnerRef.current = null
      }
      setSending(false)
    }
  }

  // 停止流式生成：中断上游 fetch；已生成内容由后端 worker finally 成对落盘，不丢
  const handleStopStream = () => {
    abortOwnerRef.current = null
    abortRef.current?.abort()
  }

  // 全局打断：流式对话中断 + 后台求解管线安全中止
  const handleStopAll = async () => {
    if (sending) {
      handleStopStream()
    }
    if (runActive && sessionId) {
      await handleStopRun()
    }
  }

  // 排队消息:当前发送结束(sending=false 且非 runActive)后依次自动发送
  useEffect(() => {
    if (sending || runActive || queuedMsgs.length === 0) return
    const [next, ...rest] = queuedMsgs
    setQueuedMsgs(rest)
    handleSendMessage(undefined, next)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sending, runActive, queuedMsgs])

  // 时间旅行:回滚到某事件(截断之后)/ 从此分叉新会话(模仿 Claude Code / Cursor)
  const handleRewind = async (eventId: string) => {
    if (!sessionId) return
    try {
      const res = await api.rewindSession(sessionId, eventId)
      toast.success(
        `已回滚：移除 ${res.removed} 条后续事件` +
          (res.restored_files ? `，恢复 ${res.restored_files} 个文件` : "")
      )
      await loadEvents()
    } catch (e: any) {
      toast.error("回滚失败: " + e.message)
    }
  }
  const handleFork = async (eventId: string) => {
    if (!sessionId) return
    try {
      const res = await api.forkSession(sessionId, undefined, eventId)
      // 权限重验(Claude 范式):fork 后收紧高危全局默认，但不篡改源会话正在运行中的单次任务权限
      let resetNote = ""
      if (!runActive && (globalPermissionMode === "auto" || globalPermissionMode === "turbo")) {
        userChangedGlobalPermRef.current = true
        setGlobalPermissionMode("default")
        writeStored("wb_permission_mode", "default")
        api.setPermissionMode("default").catch(() => {})
        resetNote = "（全局默认权限已收紧为标准审批）"
      }
      toast.success(`已分叉新会话: ${String(res.session_id || "").slice(0, 8)}${resetNote}`)
    } catch (e: any) {
      toast.error("分叉失败: " + e.message)
    }
  }

  const handleRegenerateFromAssistant = async (assistantEventId: string) => {
    if (!sessionId) return
    const evIdx = events.findIndex((e) => e.id === assistantEventId)
    let userMsg: any = null
    for (let i = (evIdx >= 0 ? evIdx : events.length) - 1; i >= 0; i--) {
      if (events[i]?.type === "message" && events[i]?.payload?.role === "user") {
        userMsg = events[i]
        break
      }
    }
    if (!userMsg) {
      toast.error("未找到对应的提问消息")
      return
    }
    const userEventId = userMsg.id
    const promptText = String(userMsg.payload?.content || "")
    if (String(userEventId || "").startsWith("opt-")) {
      await handleSendMessage(undefined, promptText)
      return
    }
    try {
      toast.loading("正在重新生成...", { id: "regen" })
      await api.rewindSession(sessionId, userEventId)
      await loadEvents()
      toast.dismiss("regen")
      await handleSendMessage(undefined, promptText)
    } catch (e: any) {
      toast.error("重新生成失败: " + e.message, { id: "regen" })
    }
  }

  // 失败卡「重试最近提问」：按事件定位前面最近一条用户提问，不抹掉失败审计记录直接重试
  const findPrecedingUserPrompt = (ev: SessionEvent): string => {
    const idx = events.findIndex((e) => e.id === ev.id)
    for (let i = (idx >= 0 ? idx : events.length) - 1; i >= 0; i--) {
      if (events[i]?.type === "message" && events[i]?.payload?.role === "user" && !String(events[i].id || "").startsWith("opt-")) {
        return String(events[i].payload?.content || "")
      }
    }
    return lastSendError?.text || ""
  }

  const handleApproval = async (id: string, decision: "approved" | "rejected", instruction?: string) => {
    setDecidingId(id)
    try {
      const trimmedNote = instruction?.trim() || undefined
      await api.decideApproval(id, decision, trimmedNote)
      setApprovalInstructions((prev) => {
        if (!(id in prev)) return prev
        const next = { ...prev }
        delete next[id]
        return next
      })
      toast.success(decision === "approved" ? "已批准执行" : "已拒绝执行")
      await loadApprovals()
      await loadEvents()
    } catch (e: any) {
      toast.error("审批决策提交失败: " + e.message)
    } finally {
      setDecidingId(null)
    }
  }

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    try {
      toast.loading(`正在上传 ${file.name}...`, { id: "chat-upload" })
      await api.uploadFile(file)
      toast.success(`文件 ${file.name} 上传成功`, { id: "chat-upload" })
      await loadEvents()
    } catch (err: any) {
      toast.error("上传失败: " + err.message, { id: "chat-upload" })
    } finally {
      if (fileInputRef.current) fileInputRef.current.value = ""
    }
  }

  const toggleToolCollapse = (id: string) => {
    setCollapsedTools((prev) => ({ ...prev, [id]: !prev[id] }))
  }

  const handleSelectModel = (modelId: string) => {
    setCurrentModel(modelId)
    setContextWindow(resolveContextWindow(modelsData?.providers, modelId))
    // saveModelsSettings 是整份 PUT:先重取最新配置再合并 current,
    // 否则本地陈旧快照会静默覆盖设置弹层刚保存的供应商/模型修改
    api
      .getModelsSettings()
      .then((fresh) => {
        const next = { ...fresh, current: modelId }
        setModelsData(next)
        return api.saveModelsSettings(next)
      })
      .then(() => emit("wb-models-change"))
      .catch(() => {})
  }

  // @mention 异步候选(@rule/@file/@memory);@ir 从 irData 同步提取
  const [mentionExtra, setMentionExtra] = useState<Array<{ kind: string; name: string }>>([])
  useEffect(() => {
    Promise.all([
      api.getRuleTree().catch(() => ({ rules: [] })),
      api.listUploads().catch(() => ({ uploads: [] })),
      api.getMemory().catch(() => ({ items: [] })),
    ]).then(([rt, up, mem]) => {
      const ex: Array<{ kind: string; name: string }> = []
      ;((rt as any).rules || []).forEach((r: any) => ex.push({ kind: "rule", name: String(r.title || r.id || "") }))
      ;((up as any).uploads || []).forEach((u: any) => ex.push({ kind: "file", name: String(u.name || "") }))
      ;((mem as any).items || []).slice(0, 20).forEach((m: any) =>
        ex.push({ kind: "memory", name: String(m.text || "").slice(0, 40) })
      )
      setMentionExtra(ex.filter((x) => x.name))
    })
  }, [])
  const mentionItems = React.useMemo(() => {
    const items: Array<{ kind: string; name: string }> = []
    ;((irData?.nodes || []) as Array<{ node_id?: string }>).forEach((n) =>
      n.node_id && items.push({ kind: "ir", name: String(n.node_id) })
    )
    ;((irData?.segments || []) as Array<{ segment_id?: string }>).forEach((s) =>
      s.segment_id && items.push({ kind: "ir", name: String(s.segment_id) })
    )
    return [...items, ...mentionExtra]
  }, [irData, mentionExtra])

  const promptHistory = React.useMemo(() => {
    const fromEvents = events
      .filter((ev) => ev.type === "message" && ev.payload?.role === "user" && typeof ev.payload?.content === "string")
      .map((ev) => String(ev.payload.content).trim())
      .filter(Boolean)
    const merged = [...fromEvents]
    for (const p of sessionPrompts) {
      if (merged[merged.length - 1] !== p) merged.push(p)
    }
    return merged.slice(-50)
  }, [events, sessionPrompts])

  const filteredCommands = React.useMemo(() => {
    if (!inputText.startsWith("/")) return []
    const head = inputText.split(/\s+/)[0].toLowerCase()
    return SLASH_COMMANDS.filter((c) => inputText === "/" || c.cmd.startsWith(head))
  }, [inputText])

  const filteredMentions = React.useMemo(
    () => mentionItems.filter((it) => it.name.toLowerCase().includes(mentionQuery)).slice(0, 12),
    [mentionItems, mentionQuery]
  )

  const runCommand = (rawCmd: string) => {
    const trimmed = rawCmd.trim()
    if (!trimmed) return
    const parts = trimmed.split(/\s+/)
    const cmd = parts[0].toLowerCase()
    const arg = parts.slice(1).join(" ").trim().toLowerCase()

    switch (cmd) {
      case "/clear":
        setInputText("")
        setStreamingMsg(null)
        toast.success("已清空输入")
        break
      case "/compact":
        // 后端无手动压缩端点：上下文压缩由服务端按预算自动执行（保留最近分组+总结历史），
        // 前端 token 计数仅为本地估算，不做伪造的乘法修改
        toast.info("上下文压缩由服务端自动执行", {
          description: `用量接近上下文预算时后端自动总结历史并释放窗口。当前估算用量 ${fmtK(usedTokens)} / ${fmtK(contextWindow)} tokens (${ctxPct}%)`,
        })
        break
      case "/model":
        setSettingsOpen(true)
        toast.info("请在右上「对话设置」或输入框下方模型选择器中切换模型")
        break
      case "/effort": {
        if (arg === "off" || arg === "low" || arg === "medium" || arg === "high" || arg === "max") {
          setEffort(arg)
          toast.success(`思考档位已切换为 ${arg}`)
        } else {
          setSettingsOpen(true)
          toast.info("可传入 /effort off|low|medium|high|max，或在右上面板直接选择")
        }
        break
      }
      case "/mode": {
        const normalized: LocalPermissionMode | null =
          arg === "review" || arg === "request_review"
            ? "request_review"
            : arg === "default" || arg === "auto" || arg === "turbo"
              ? (arg as LocalPermissionMode)
              : null
        if (normalized) {
          void handlePermissionModeChange(normalized)
        } else {
          setSettingsOpen(true)
          toast.info("可传入 /mode review|default|auto|turbo，或直接按 Shift+Tab 循环切换")
        }
        break
      }
      case "/ir":
        setShowIR(true)
        break
      case "/reflect": {
        // Reflexion:总结本会话过程教训 → 写 episodic memory(跨任务检索复用)
        const lessons = events
          .slice(-8)
          .map((ev) => {
            const p = ev.payload || {}
            if (ev.type === "tool_call") return `工具 ${p.toolName || "solver"}: ${p.phase || "ok"}`
            if (ev.type === "message" && p.role === "assistant") return String(p.content || "").slice(0, 60)
            return ""
          })
          .filter(Boolean)
          .join("; ")
        const reflection = `[reflect ${new Date().toISOString().slice(0, 10)}] 会话=${sessionTitle} 模型=${currentModel} 思考=${effort} 过程: ${lessons.slice(0, 300)}`
        api
          .recordMemory(reflection)
          .then(() => toast.success("反思已写入记忆：下次同类任务将检索注入"))
          .catch((e) => toast.error("反思写入失败: " + e.message))
        break
      }
      case "/help":
        toast.info("可用命令: " + SLASH_COMMANDS.map((c) => c.cmd).join(" "))
        break
      default:
        api
          .startRun(trimmed, playbook || "municipal_utility", "agent", undefined, permissionMode)
          .then((res) => {
            if (res?.session_id && res.session_id !== sessionId) {
              onSessionCreated?.(res.session_id)
            } else {
              void loadEvents()
            }
          })
          .catch((e) => toast.error("命令执行失败: " + e.message))
        break
    }
  }

  const runCommandRef = useRef(runCommand)
  useEffect(() => {
    runCommandRef.current = runCommand
  })

  const applySlashSelection = (cmd: string, keepEditing = false) => {
    setShowCommands(false)
    if (keepEditing || cmd === "/solve" || cmd === "/effort" || cmd === "/mode") {
      setInputText(`${cmd} `)
      composerRef.current?.focus()
      return
    }
    setInputText("")
    runCommand(cmd)
  }

  const applyMentionSelection = (it: { kind: string; name: string }) => {
    setRefs((r) => (r.some((x) => x.kind === it.kind && x.name === it.name) ? r : [...r, { kind: it.kind, name: it.name }]))
    setInputText((t) => t.replace(/@\S*$/, `@${it.name} `))
    setMentionOpen(false)
    composerRef.current?.focus()
  }

  // ⌘P 命令面板派发的命令(类型化事件总线)→ 通过最新 ref 执行，避免陈旧闭包
  useEffect(() => {
    return on("wb-command", (detail) => runCommandRef.current(String(detail || "")))
  }, [])

  // 新建对话 / 空画布讨论入口触发输入框聚焦
  useEffect(() => {
    return on("wb-focus-composer", () => {
      window.requestAnimationFrame(() => composerRef.current?.focus())
    })
  }, [])

  const toggleVoice = () => {
    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition
    if (!SR) {
      toast.error("当前浏览器不支持语音识别 (Web Speech API)")
      return
    }
    if (voiceOn) {
      setVoiceOn(false)
      return
    }
    const rec = new SR()
    rec.lang = "zh-CN"
    rec.interimResults = true
    rec.onresult = (e: any) => {
      const txt = Array.from(e.results).map((r: any) => r[0].transcript).join("")
      setInputText((prev) => prev + txt)
    }
    rec.onend = () => setVoiceOn(false)
    rec.onerror = () => {
      setVoiceOn(false)
      toast.error("语音识别出错")
    }
    rec.start()
    setVoiceOn(true)
  }

  const containerClasses = isExpanded
    ? "w-full flex-1 bg-background flex flex-col h-full min-h-0 select-none pt-14"
    : floatingMode
      ? "w-full h-full rounded-2xl border border-border/80 bg-background/95 backdrop-blur-md shadow-xl overflow-hidden flex flex-col min-h-0 select-none"
      : "onyx-nav shrink-0 border-l border-neutral-200/80 dark:border-neutral-800 bg-card/30 flex flex-col h-full min-h-0 select-none"

  return (
    <div
      style={!isExpanded && !floatingMode ? { width: width ? `${width}px` : undefined, ...style } : style}
      className={containerClasses}
    >
      {/* 线程顶部信息条（Stitch / Figma UI3 玻璃态极简顶栏 + 三档视图密度切换） */}
      <div className="h-11 border-b border-border/70 px-3 flex items-center justify-between gap-1.5 shrink-0 bg-background/60 backdrop-blur-md overflow-hidden">
        <div className="flex items-center space-x-1.5 min-w-0 flex-1">
          <Bot className="h-4 w-4 text-primary shrink-0" />
          <span className="text-xs font-semibold truncate text-foreground">
            {sessionTitle}
          </span>
          {playbook && !floatingMode && (
            <Badge variant="secondary" className="text-[10px] px-1.5 py-0 shrink-0 font-mono">
              {playbook}
            </Badge>
          )}
        </div>

        {/* 三档过程回显密度：工程决策 / 工程审计 / 开发者 */}
        <div
          className="hidden sm:inline-flex items-center rounded-lg border border-border/70 bg-muted/40 p-0.5 text-[10px] shrink-0"
          role="tablist"
          aria-label="视图信息密度"
        >
          {(
            [
              { id: "engineering", label: "工程" },
              { id: "audit", label: "审计" },
              { id: "dev", label: "开发" },
            ] as const
          ).map((tab) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={viewDensity === tab.id}
              onClick={() => setViewDensity(tab.id)}
              className={`px-1.5 py-0.5 rounded-md transition-colors cursor-pointer ${
                viewDensity === tab.id
                  ? "bg-background text-foreground font-semibold shadow-2xs"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>

        <div className="flex items-center space-x-1.5 shrink-0">
          {runActive && (
            <>
              <button
                onClick={handleInterruptRun}
                disabled={stopping}
                className="px-2 py-1 rounded text-[11px] font-medium text-amber-600 dark:text-amber-400 border border-amber-500/40 hover:bg-amber-500/10 transition-colors flex items-center gap-1"
                title="优雅打断当前任务并保留检查点，支持随时续跑"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                打断
              </button>
              <button
                onClick={handleStopRun}
                disabled={stopping}
                className="px-2 py-1 rounded text-[11px] font-medium text-rose-500 border border-rose-500/40 hover:bg-rose-500/10 transition-colors flex items-center gap-1"
                title="停止当前运行（在下一个审批门处安全中止）"
              >
                <StopCircle className="h-3.5 w-3.5" />
                {stopping ? "停止中" : "停止"}
              </button>
            </>
          )}

          {/* IR 查看切换按钮（对话模式下呈现；IR 模式由卡片内单一返回按钮控制） */}
          {!showIR && (
            <button
              onClick={() => setShowIR(true)}
              className="px-2 py-1 rounded-lg text-[11px] font-mono text-muted-foreground hover:text-foreground hover:bg-muted/70 border border-border/60 transition-colors flex items-center gap-1"
              title="查看 CompiledUtilityIR 规范数据"
            >
              <FileCode className="h-3.5 w-3.5 text-primary" />
              <span>IR</span>
            </button>
          )}

          {/* 对话设置：权限档位 / 思考档位 / 工具集 / 会话导出集中一处（原「…」菜单并入） */}
          <DropdownMenu open={settingsOpen} onOpenChange={setSettingsOpen}>
            <DropdownMenuTrigger asChild>
              <button
                className="p-1.5 rounded-lg text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
                title="对话设置（权限 / 思考档位 / 工具集 / 导出）"
                aria-label="对话设置"
              >
                <Settings className="h-3.5 w-3.5" />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-72 text-xs">
              <div className="px-2 py-1 text-[10px] font-medium text-muted-foreground">运行权限档位</div>
              <div className="grid grid-cols-4 gap-1 px-2 pb-1.5">
                {PERMISSION_MODE_OPTIONS.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    title={item.desc}
                    onClick={() => {
                      handlePermissionModeChange(item.id)
                      setSettingsOpen(false)
                    }}
                    className={`px-1 py-1 rounded-md text-[11px] font-medium transition-colors cursor-pointer ${
                      permissionMode === item.id
                        ? "bg-primary/10 text-primary"
                        : "text-muted-foreground hover:bg-muted hover:text-foreground"
                    }`}
                  >
                    {item.label}
                  </button>
                ))}
              </div>

              <div className="px-2 py-1 text-[10px] font-medium text-muted-foreground">思考档位</div>
              <div className="grid grid-cols-5 gap-1 px-2 pb-1.5">
                {EFFORT_OPTIONS.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => {
                      setEffort(item.id)
                      setSettingsOpen(false)
                    }}
                    className={`px-1 py-1 rounded-md text-[11px] font-mono transition-colors cursor-pointer ${
                      effort === item.id
                        ? "bg-amber-500/15 text-amber-600 dark:text-amber-400 font-semibold"
                        : "text-muted-foreground hover:bg-muted hover:text-foreground"
                    }`}
                  >
                    {item.label}
                  </button>
                ))}
              </div>

              <DropdownMenuSeparator />
              <div className="px-2 py-1 text-[10px] font-medium text-muted-foreground">工具集预设（全局）</div>
              {TOOLSET_OPTIONS.map((item) => (
                <DropdownMenuItem
                  key={item.id}
                  onClick={() => handleToolsetChange(item.id)}
                  className="cursor-pointer justify-between gap-2"
                >
                  <span className={toolsetPreset === item.id ? "font-semibold text-primary" : ""}>{item.label}</span>
                  <span className="flex items-center gap-1.5 text-[10px] text-muted-foreground">
                    {item.desc}
                    {toolsetPreset === item.id && <Check className="h-3.5 w-3.5 text-primary" />}
                  </span>
                </DropdownMenuItem>
              ))}

              <DropdownMenuSeparator />
              <div className="px-2 py-1 text-[10px] font-medium text-muted-foreground">会话历史记录导出</div>
              <DropdownMenuItem
                onClick={() =>
                  sessionId &&
                  api.exportSession(sessionId, "md").catch((e) => toast.error("导出失败: " + e.message))
                }
                className="cursor-pointer"
              >
                <FileText className="h-3.5 w-3.5 mr-2 text-primary" />
                导出 Markdown 纪要
              </DropdownMenuItem>
              <DropdownMenuItem
                onClick={() =>
                  sessionId &&
                  api.exportSession(sessionId, "jsonl").catch((e) => toast.error("导出失败: " + e.message))
                }
                className="cursor-pointer"
              >
                <FileCode className="h-3.5 w-3.5 mr-2 text-primary" />
                导出 JSONL 原始事件流
              </DropdownMenuItem>

              <DropdownMenuSeparator />
              <div className="px-2 py-1.5 text-[10px] leading-relaxed text-muted-foreground">
                卡片宽度：拖拽卡片左边缘调整，双击复位。
              </div>
              <DropdownMenuItem
                onClick={() => onOpenSettings?.("toolset")}
                className="cursor-pointer"
              >
                <Settings className="h-3.5 w-3.5 mr-2 text-muted-foreground" />
                更多设置（执行模式与权限）...
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>

          {/* 展开全宽主台 / 分屏视口切换按钮 */}
          {onToggleExpand && (
            <button
              onClick={onToggleExpand}
              className="p-1.5 rounded-lg text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
              title={isExpanded ? "收起为分屏视口" : "展开为全宽对话工坊"}
            >
              {isExpanded ? (
                <Minimize2 className="h-3.5 w-3.5" />
              ) : (
                <Maximize2 className="h-3.5 w-3.5" />
              )}
            </button>
          )}
          {onCollapseChat && !isExpanded && (
            <button
              type="button"
              onClick={onCollapseChat}
              className="inline-flex items-center gap-1 px-1.5 py-1 rounded-lg text-[11px] font-medium text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
              title="收起对话卡片"
              aria-label="收起对话卡片"
            >
              <PanelRightClose className="h-3.5 w-3.5" />
              {!runActive && <span className="hidden sm:inline">收起</span>}
            </button>
          )}
        </div>
      </div>

      {/* 特色 8+5 全链路门禁状态带（常驻悬浮顶栏下方，点击展开凭证与飞镜 3D） */}
      {(() => {
        const gates: GatePillItem[] =
          projection?.gate_rail && projection.gate_rail.length > 0
            ? projection.gate_rail
            : municipalState
              ? [
                  { id: "rules", label: "规则", status: municipalState.rule_context ? "pass" : "idle", summary: municipalState.rule_context ? "规则包已冻结" : "待加载" },
                  {
                    id: "solver",
                    label: "求解",
                    status: municipalState.validation?.executable ? "pass" : "fail",
                    summary: municipalState.validation?.executable ? "零硬违规 · 可执行" : "存在待解约束",
                  },
                  {
                    id: "vision",
                    label: "视觉",
                    status: municipalState.visual ? (municipalState.visual.failure_code ? "unknown" : "pass") : "idle",
                    summary: municipalState.visual ? "已完成多视角核验" : "未运行视觉复核",
                  },
                  {
                    id: "locks_approval",
                    label: "锁/审批",
                    status: municipalState.confirmation ? "pass" : municipalState.validation?.executable ? "review_required" : "idle",
                    summary: municipalState.confirmation ? `r${municipalState.revision} 已确认` : "待人工确认",
                  },
                  {
                    id: "delivery",
                    label: "交付",
                    status:
                      municipalState.delivery?.status === "completed"
                        ? "pass"
                        : municipalState.delivery?.status === "partial"
                          ? "review_required"
                          : municipalState.delivery?.status
                            ? "fail"
                            : "idle",
                    summary: municipalState.delivery?.status ? `状态：${municipalState.delivery.status}` : "未导出",
                  },
                ]
              : []
        return <GateStatusRail gates={gates} onFocusGate={onFocusGate} onJumpToView={onJumpToView} />
      })()}

      {/* 顶部固钉待办槽（待审批 Dry-Run / 旧锁冲突 / 回滚与错误永不被事件流刷走） */}
      {(() => {
        const pinned: PinnedActionItem[] = projection?.pinned_actions || []
        return (
          <PinnedActionSlot
            items={pinned}
            onResolveLock={onResolveLock}
            onJumpToReview={onJumpToView ? () => onJumpToView("review") : undefined}
            busy={autoRefining}
          />
        )
      })()}

      {/* 审计 / 开发者模式聚合指标条（Gate Interception 归因 + 真实 Token 预算 + 子 Agent 树） */}
      {viewDensity !== "engineering" && projection && (
        <div className="border-b border-border/60 bg-muted/25 px-3 py-2 text-[10px] font-mono space-y-1 shrink-0">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-muted-foreground">
            <span>阶段: <strong className="text-foreground">{projection.stage}</strong></span>
            <span>引擎: <strong className="text-foreground">{projection.engine || "model"}</strong></span>
            <span>Token: <strong className="text-foreground">{projection.budget.total_tokens}</strong></span>
            {projection.gate_interceptions?.totals && (
              <span>
                门禁拦截: <strong className="text-rose-600 dark:text-rose-400">{(projection.gate_interceptions.totals.block || 0) + (projection.gate_interceptions.totals.rollback || 0)}</strong>
              </span>
            )}
            <span>子代理: <strong className="text-foreground">{projection.subagent_tree.length}</strong></span>
          </div>
          {viewDensity === "dev" && projection.subagent_tree.length > 0 && (
            <div className="pt-1 border-t border-border/50 space-y-0.5">
              {projection.subagent_tree.map((sub: any) => (
                <div key={sub.request_id} className="flex items-center justify-between gap-2 text-[10px]">
                  <span className="text-primary">↳ [{sub.role}] {sub.task || sub.request_id}</span>
                  <span className="text-muted-foreground">{sub.status}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* 消息与工具事件滚动区 */}
      <div ref={scrollRef} onScroll={handleScroll} className="flex-1 overflow-y-auto p-3.5 space-y-3 min-h-0">
        {showIR ? (
          <div className="rounded-xl border border-border/70 bg-muted/20 p-3.5 text-xs font-mono space-y-3">
            <div className="flex items-center justify-between pb-2 border-b border-border/60">
              <div className="flex items-center space-x-1.5">
                <FileCode className="h-3.5 w-3.5 text-primary" />
                <span className="font-semibold text-foreground font-sans text-xs">CompiledUtilityIR 规范数据</span>
                <span className="text-[10px] text-muted-foreground font-mono">v1.0</span>
              </div>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => setShowIR(false)}
                className="h-6 px-2 text-xs text-primary hover:text-primary hover:bg-primary/10 gap-1 font-sans"
                title="返回对话"
              >
                <ArrowLeft className="h-3 w-3" />
                返回对话
              </Button>
            </div>

            {irData ? (
              <>
                {(() => {
                  const oldEv = events.find((ev) => (ev.payload || {}).ir || (ev.payload || {}).result_ir)
                  const oldIr = oldEv ? (oldEv.payload.ir || oldEv.payload.result_ir) : null
                  return oldIr ? (
                     <div className="rounded-lg border border-border/60 bg-background/40 p-2 font-sans">
                      <div className="text-[10px] font-medium text-foreground mb-1">IR 变更审查（逐块 accept/reject）</div>
                      <DiffView oldObj={oldIr} newObj={irData} />
                    </div>
                  ) : null
                })()}
                <pre className="text-[10px] text-foreground/90 overflow-x-auto whitespace-pre leading-relaxed max-h-[500px]">
                  {JSON.stringify(irData, null, 2)}
                </pre>
              </>
            ) : (
              <div className="py-12 text-center text-muted-foreground text-xs font-sans space-y-2">
                <div className="w-10 h-10 rounded-full bg-muted/60 flex items-center justify-center mx-auto text-muted-foreground/60 mb-1">
                  <FileCode className="h-5 w-5" />
                </div>
                <p className="font-medium text-foreground">当前会话暂无 CompiledUtilityIR 产物</p>
                <p className="text-[11px] text-muted-foreground/70 max-w-xs mx-auto leading-relaxed">
                  发起工程任务求解后此处将呈现标准化 IR 数据结构
                </p>
              </div>
            )}
          </div>
        ) : events.length === 0 ? (
          <div className="flex-1 flex flex-col items-center justify-center p-6 sm:p-8 select-none my-auto space-y-4">
            {modelsData && !llmReady ? (
              <div className="w-full max-w-md rounded-2xl border border-amber-500/40 bg-amber-500/5 p-5 text-center space-y-3 select-text shadow-xs">
                <div className="mx-auto w-11 h-11 rounded-xl bg-amber-500/15 text-amber-600 dark:text-amber-400 flex items-center justify-center">
                  <Bot className="h-5 w-5" />
                </div>
                <h2 className="text-base font-semibold text-foreground">先配置模型 API Key，启动真正的 Harness</h2>
                <p className="text-xs text-muted-foreground leading-relaxed">
                  我们坚持以模型驱动核心闭环：未配置 API Key 时不会运行离线模板冒充模型。填入 Key 后，即可体验「模型规划 → 工具调用 → 确定性校核 → 失败自愈 → 人工确认交付」。
                </p>
                <Button size="sm" className="w-full sm:w-auto" onClick={() => onOpenSettings?.("models")}>
                  去「模型服务」配置 API Key
                </Button>
              </div>
            ) : (
              <div className="text-center space-y-4 w-full max-w-lg">
                <div className="mx-auto w-12 h-12 rounded-2xl bg-neutral-100 dark:bg-neutral-800/60 border border-neutral-200/80 dark:border-neutral-700/60 flex items-center justify-center text-neutral-500 dark:text-neutral-400 shadow-2xs">
                  <Sparkles className="h-6 w-6 stroke-[1.4]" />
                </div>
                <div>
                  <h1 className="text-2xl font-bold tracking-tight text-neutral-900 dark:text-neutral-100 font-sans">
                    你想构建什么？
                  </h1>
                  <p className="mt-1.5 text-xs text-muted-foreground">
                    模型对话规划 · 工具校核 · 失败自愈 · 人工确认交付（模型：{currentModel || "已就绪"}）
                  </p>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-left">
                  {[
                    { title: "重力雨水管网规划", prompt: "帮我规划一段 3 座检查井的重力雨水管网，说明坡度与覆土要求，并给出市政 IR 参数" },
                    { title: "解释坡度与碰撞校核", prompt: "市政排水管网最小设计坡度如何确定？遇到管线碰撞时工程上怎么处理？" },
                    { title: "启动市政 Harness 求解", prompt: "/solve 按当前管网参数执行水力与碰撞校核并给出修复建议" },
                    { title: "分析当前门禁卡点", prompt: "分析当前管网工程版本，说明离可交付 IFC 还差哪些确认与检查步骤" },
                  ].map((ex) => (
                    <button
                      key={ex.title}
                      type="button"
                      onClick={() => setInputText(ex.prompt)}
                      className="rounded-xl border border-border/70 bg-muted/20 hover:bg-muted/50 hover:border-primary/40 px-3 py-2.5 text-xs transition-all cursor-pointer group"
                    >
                      <div className="font-medium text-foreground group-hover:text-primary">{ex.title}</div>
                      <p className="mt-0.5 text-[11px] text-muted-foreground line-clamp-2">{ex.prompt}</p>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        ) : (
          <>
            {/* 初始引导 */}
            <div className="p-3 rounded-xl border border-border/60 bg-muted/20 text-xs text-muted-foreground space-y-1">
              <div className="flex items-center space-x-1.5 text-foreground font-medium">
                <Sparkles className="h-3.5 w-3.5 text-primary" />
                <span>模型引擎已就绪 · 市政 Harness 协同</span>
                {currentModel && <Badge variant="outline" className="text-[10px] h-4 font-mono">{currentModel}</Badge>}
              </div>
              <p className="leading-relaxed">
                直接提问与模型对话并自动抽取管网参数；输入 <code className="font-mono text-primary">/solve ...</code> 或点击顶部「新建任务」启动完整 Harness 工具循环；关键版本节点与门禁结论会实时记入下方对话流和证据轨迹。
              </p>
            </div>

            {/* 动态事件渲染（deriveThreadView：消息原样 / tool_call 按 toolCallId 配对成卡 / 子代理生命周期内联标记） */}
            {threadItems.map((item, idx) => {
              if (item.kind === "marker") {
                const mk = item.marker
                const mkRole = mk.role
                  ? SUBAGENT_ROLES[mk.role]?.title || mk.role
                  : "子代理"
                const MkIcon =
                  mk.status === "completed" ? CheckCircle2
                  : mk.status === "failed" ? XCircle
                  : mk.status === "cancelled" ? Ban
                  : PackageCheck
                const mkColor =
                  mk.status === "completed" || mk.status === "delivery" ? "text-emerald-500"
                  : mk.status === "failed" ? "text-rose-500"
                  : "text-muted-foreground"
                return (
                  <div key={mk.ev.id || `mk-${idx}`} className="flex items-center gap-1.5 px-1 text-[10px] font-mono text-muted-foreground/80 select-none">
                    <MkIcon className={`h-3 w-3 shrink-0 ${mkColor}`} />
                    <span>
                      {mk.status === "delivery"
                        ? `${mkRole} 交付清单已提交`
                        : mk.status === "completed"
                        ? `${mkRole} 完成${mk.receipt ? " · 交付清单已提交" : ""}`
                        : mk.status === "failed"
                        ? `${mkRole} 失败${mk.error ? ` · ${String(mk.error).slice(0, 60)}` : ""}`
                        : `${mkRole} 已取消`}
                    </span>
                    <span className="ml-auto text-[9px] text-muted-foreground/50">
                      {formatMessageTime(mk.ev.created_at || (mk.ev as any).timestamp)}
                    </span>
                  </div>
                )
              }
              const ev = item.kind === "tool" ? (item.card.resultEv ?? item.card.callEv) : item.ev
              const p = item.kind === "tool"
                ? { ...(item.card.callEv.payload || {}), ...(item.card.resultEv?.payload || {}) }
                : ev.payload || {}
              if (item.kind === "checkpoint") {
                const cp = (ev.payload || {}) as Record<string, any>
                const executable = cp.executable ?? cp.gate_executable
                return (
                  <div key={ev.id || `cp-${idx}`} className="rounded-xl border border-emerald-500/25 bg-emerald-500/[0.04] px-3 py-2.5 space-y-1.5 text-xs shadow-2xs">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <ShieldCheck className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400 shrink-0" />
                      <span className="font-semibold text-foreground">Harness 工程门禁节点</span>
                      {cp.revision != null && <Badge variant="outline" className="text-[10px] h-4 font-mono">v{cp.revision}</Badge>}
                      {executable !== undefined && (
                        <Badge className={`text-[10px] h-4 border ${executable ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border-emerald-500/30" : "bg-amber-500/10 text-amber-700 dark:text-amber-300 border-amber-500/30"}`}>
                          {executable ? "门禁可执行" : "待修正门禁项"}
                        </Badge>
                      )}
                      {cp.confirmed != null && <span className="text-[10px] text-muted-foreground">{cp.confirmed ? "已人工确认" : "待人工确认"}</span>}
                      <span className="ml-auto text-[10px] text-muted-foreground font-mono">{formatMessageTime(ev.created_at || (ev as any).timestamp)}</span>
                    </div>
                    {cp.title && <p className="text-[11px] font-medium text-foreground/90">{String(cp.title)}</p>}
                    {cp.summary && <p className="text-[11px] text-muted-foreground leading-relaxed break-words">{typeof cp.summary === "string" ? cp.summary : JSON.stringify(cp.summary)}</p>}
                    {(() => {
                      const conflicts = cp.fail_count ?? (Array.isArray(cp.conflicts) ? cp.conflicts.length : cp.conflicts);
                      const missing = cp.unknown_count ?? (Array.isArray(cp.missing) ? cp.missing.length : cp.missing);
                      const patches = cp.patch_count ?? (Array.isArray(cp.patches) ? cp.patches.length : cp.patches);
                      const hasAny = Number(conflicts) > 0 || Number(missing) > 0 || Number(patches) > 0;
                      if (!hasAny) return null;
                      return (
                        <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-[10px] font-mono">
                          {Number(conflicts) > 0 && <span className="text-rose-600 dark:text-rose-400">冲突 {conflicts}</span>}
                          {Number(missing) > 0 && <span className="text-amber-600 dark:text-amber-400">待补充 {missing}</span>}
                          {Number(patches) > 0 && <span className="text-sky-600 dark:text-sky-400">补丁 {patches} 处</span>}
                        </div>
                      );
                    })()}
                  </div>
                )
              }
              if (item.kind === "message") {
                const isUser = p.role === "user"
                const isErrorMsg = !isUser && !!p.is_error
                const content = String(p.content || "")
                const msgKey = ev.id || String(idx)
                // 长消息一律折叠：用户长提问不再是一整块紫色气泡，展开后再看全文
                const long = content.length > (isUser ? 240 : 200)
                const expanded = !!expandedMsgs[msgKey]
                const shown = long && !expanded ? content.slice(0, isUser ? 160 : 80).replace(/\s+\S*$/, "") + " …" : content
                const usage = !isUser && !isErrorMsg ? (p.usage || null) : null
                const msgTime = formatMessageTime(ev.created_at || (ev as any).timestamp || (p as any).timestamp || (p as any).created_at)

                return (
                  <div
                    key={msgKey}
                    className={`group relative flex flex-col ${
                      floatingMode ? "items-stretch" : isUser ? "items-end" : "items-start"
                    } gap-1`}
                  >
                    <div
                      className={
                        floatingMode
                          ? `w-full rounded-xl px-3 py-2.5 text-xs leading-relaxed border transition-colors ${
                              isUser
                                ? p.failed
                                  ? "bg-primary/[0.08] text-foreground border-rose-500/45"
                                  : "bg-primary/[0.07] text-foreground border-primary/20"
                                : isErrorMsg
                                  ? "bg-rose-500/10 text-rose-900 dark:text-rose-200 border-rose-500/40"
                                  : "bg-card/85 text-foreground border-border/65 shadow-2xs"
                            }`
                          : `max-w-[88%] rounded-2xl px-3.5 py-2 text-xs leading-relaxed ${
                              isUser
                                ? p.failed
                                  ? "bg-primary/85 text-primary-foreground font-normal rounded-tr-none shadow-sm ring-1 ring-rose-500/50"
                                  : "bg-primary text-primary-foreground font-normal rounded-tr-none shadow-sm"
                                : isErrorMsg
                                  ? "bg-rose-500/10 text-rose-900 dark:text-rose-200 border border-rose-500/40 rounded-tl-none shadow-xs"
                                  : "bg-muted/60 text-foreground border border-border/60 rounded-tl-none shadow-xs"
                            }`
                      }
                    >
                      {floatingMode && (
                        <div className="flex items-center justify-between gap-2 mb-1 text-[10px] font-medium text-muted-foreground">
                          <span className={isUser ? "text-primary font-semibold" : "text-foreground/80"}>
                            {isUser ? "工程师指令" : "openBIMAgent"}
                          </span>
                          {msgTime && <span className="font-mono opacity-75">{msgTime}</span>}
                        </div>
                      )}
                      {isErrorMsg && (
                        <div className="flex flex-wrap items-center gap-1.5 mb-1.5 text-[11px] font-semibold text-rose-600 dark:text-rose-300">
                          <XCircle className="h-3.5 w-3.5 shrink-0" />
                          <span>模型调用失败 · 已记录账本（不计入后续模型上下文）</span>
                        </div>
                      )}
                      {(() => {
                        const steps = !isUser ? parsePlanSteps(content) : null
                        if (steps) {
                          const rest = content.replace(/^\s*[-*]\s+\[[ xX]\]\s+.*$/gm, "").trim()
                          return (
                            <div className="space-y-1.5">
                              <PlanSteps
                                steps={steps}
                                onConfirm={(sp) => {
                                  setPlanSpec(sp)
                                  toast.success(`计划已确认(${sp.length} 步)，将作为 spec 执行`)
                                }}
                              />
                              {rest && <span className="whitespace-pre-wrap">{rest}</span>}
                            </div>
                          )
                        }
                        return (
                          <>
                            <span className="whitespace-pre-wrap">{shown}</span>
                            {long && (
                              <button
                                type="button"
                                onClick={() => setExpandedMsgs((prev) => ({ ...prev, [msgKey]: !expanded }))}
                                className={`ml-1.5 text-[10px] font-medium shrink-0 align-bottom hover:underline ${
                                  isUser ? "text-primary-foreground/85" : "text-primary"
                                }`}
                              >
                                {expanded ? "收起" : "展开全文"}
                              </button>
                            )}
                          </>
                        )
                      })()}

                      {/* 模型回答用量底标 */}
                      {usage && (usage.total_tokens || usage.completion_tokens) && (
                        <div className="mt-1.5 pt-1 border-t border-border/40 text-[10px] font-mono text-muted-foreground/80 flex items-center gap-2">
                          <span>{usage.total_tokens || usage.completion_tokens} tokens</span>
                          {usage.latency_ms != null && <span>{Math.round(usage.latency_ms)}ms</span>}
                          {usage.cost_usd != null && <span>${usage.cost_usd.toFixed(4)}</span>}
                        </div>
                      )}
                    </div>

                    {/* 消息气泡外部工具栏 (1:1 响应用户指示：位于对话框外的右下/左下方) */}
                    {isUser ? (
                      /* 用户消息外部右下角：时间 + 复制 + 回滚(撤销后续) + 分叉 */
                      <div className="flex items-center gap-2 text-[10px] text-muted-foreground font-mono select-none px-1 opacity-0 group-hover:opacity-100 transition-opacity">
                        {msgTime && <span>{msgTime}</span>}
                        <button
                          type="button"
                          title="复制提问"
                          onClick={() => {
                            navigator.clipboard?.writeText(content)
                            toast.success("已复制提问")
                          }}
                          className="p-1 rounded hover:bg-muted hover:text-foreground text-muted-foreground transition-colors cursor-pointer"
                        >
                          <Copy className="h-3 w-3" />
                        </button>
                        <button
                          type="button"
                          title="回滚到此处 (撤销此问题及之后的所有生成和修改)"
                          onClick={() => handleRewind(msgKey)}
                          className="p-1 rounded hover:bg-muted hover:text-amber-500 text-muted-foreground transition-colors cursor-pointer"
                        >
                          <RotateCcw className="h-3 w-3" />
                        </button>
                        <button
                          type="button"
                          title="从此分叉新分支会话 (Fork)"
                          onClick={() => handleFork(msgKey)}
                          className="p-1 rounded hover:bg-muted hover:text-primary text-muted-foreground transition-colors cursor-pointer"
                        >
                          <GitBranch className="h-3 w-3" />
                        </button>
                      </div>
                    ) : isErrorMsg ? (
                      <div className="flex flex-wrap items-center gap-2 text-[11px] px-1 pt-0.5">
                        {msgTime && <span className="text-muted-foreground font-mono text-[10px]">{msgTime}</span>}
                        <Button
                          size="sm"
                          variant="outline"
                          className="h-6 px-2 text-[11px] border-rose-500/40 text-rose-700 dark:text-rose-300 hover:bg-rose-500/10"
                          disabled={sending}
                          onClick={() => {
                            const prompt = findPrecedingUserPrompt(ev) || lastSendError?.text || ""
                            if (prompt) void handleSendMessage(undefined, prompt)
                          }}
                        >
                          重试最近提问
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-6 px-2 text-[11px]"
                          onClick={() => onOpenSettings?.("models")}
                        >
                          去模型服务检查配置
                        </Button>
                      </div>
                    ) : (
                      /* 模型回答外部左下方：时间 + 复制 + 重新生成 + 分叉 */
                      <div className="flex items-center gap-2 text-[10px] text-muted-foreground font-mono select-none px-1 opacity-0 group-hover:opacity-100 transition-opacity">
                        {msgTime && <span>{msgTime}</span>}
                        <button
                          type="button"
                          title="复制回答"
                          onClick={() => {
                            navigator.clipboard?.writeText(content)
                            toast.success("已复制回答内容")
                          }}
                          className="p-1 rounded hover:bg-muted hover:text-foreground text-muted-foreground transition-colors cursor-pointer"
                        >
                          <Copy className="h-3 w-3" />
                        </button>
                        <button
                          type="button"
                          title="重新生成此回答"
                          onClick={() => handleRegenerateFromAssistant(ev.id || String(msgKey))}
                          className="p-1 rounded hover:bg-muted hover:text-emerald-500 text-muted-foreground transition-colors cursor-pointer"
                        >
                          <RefreshCw className="h-3 w-3" />
                        </button>
                        <button
                          type="button"
                          title="从此分叉新分支会话 (Fork)"
                          onClick={() => handleFork(msgKey)}
                          className="p-1 rounded hover:bg-muted hover:text-primary text-muted-foreground transition-colors cursor-pointer"
                        >
                          <GitBranch className="h-3 w-3" />
                        </button>
                      </div>
                    )}
                  </div>
                )
              } else if (item.kind === "tool") {
                const card = item.card
                const toolId = String(p.toolCallId || card.callEv.id || idx)
                const isCollapsed = collapsedTools[toolId]
                const preview =
                  p.result_ui_view || p.result_llm_view || p.args_summary || (card.pending ? "算子执行中..." : "算子执行完毕")
                const isSubAgent = p.toolName === "subagent" || !!p.agent_role || !!p.agent || !!card.requestId
                const rawRole = (card.role || p.agent_role || p.agent || p.batch || (p.toolName === "subagent" ? "planner" : "")).toLowerCase()
                const subRole = SUBAGENT_ROLES[rawRole] || (isSubAgent ? {
                  title: `子代理 · ${rawRole || "协同任务"}`,
                  desc: "专业工程子代理协同计算",
                  badgeColor: "border-sky-500/30 text-sky-500 bg-sky-500/10",
                  icon: Bot,
                } : null)
                // 进行中:未配对 result 的卡显示耗时秒数(秒级跳动由 activityNow 驱动)
                const pendingSec = card.pending
                  ? Math.max(0, Math.floor(((busy ? activityNow : Date.now()) - (Date.parse(card.callEv.created_at || "") || Date.now())) / 1000))
                  : 0
                // 子代理终态(request_id 关联生命周期事件)优先于 judge verdict
                const terminalBadge = card.terminalStatus
                  ? card.terminalStatus === "completed"
                    ? { text: "COMPLETED", cls: "text-emerald-500 border-emerald-500/30 bg-emerald-500/5" }
                    : card.terminalStatus === "failed"
                    ? { text: "FAILED", cls: "text-rose-500 border-rose-500/30 bg-rose-500/5" }
                    : { text: "CANCELLED", cls: "text-muted-foreground border-border bg-muted/30" }
                  : null

                if (isSubAgent && subRole) {
                  const RoleIcon = subRole.icon
                  const verdict = terminalBadge?.text || p.verdict || (card.pending ? "RUNNING" : p.status === "ok" ? "DONE" : p.status?.toUpperCase() || p.phase || "DONE")
                  return (
                    <div
                      key={toolId}
                      className={`rounded-xl border overflow-hidden text-xs shadow-xs ${
                        card.pending ? "border-sky-500/50 bg-card/80 animate-pulse" : "border-border/70 bg-card/80"
                      }`}
                    >
                      <div
                        onClick={() => toggleToolCollapse(toolId)}
                        className="flex items-center justify-between p-2.5 cursor-pointer hover:bg-muted/40 transition-colors"
                      >
                        <div className="flex items-center space-x-2.5">
                          <div className="p-1.5 rounded-lg bg-primary/10 text-primary">
                            {card.pending ? <Loader2 className="h-4 w-4 animate-spin" /> : <RoleIcon className="h-4 w-4" />}
                          </div>
                          <div>
                            <div className="flex items-center space-x-2">
                              <span className="font-semibold text-foreground">{subRole.title}</span>
                              <Badge
                                variant="outline"
                                className={`text-[10px] font-mono px-1.5 py-0 ${
                                  terminalBadge
                                    ? terminalBadge.cls
                                    : verdict === "PASS"
                                    ? "text-emerald-500 border-emerald-500/30 bg-emerald-500/5"
                                    : verdict === "FIX"
                                    ? "text-amber-500 border-amber-500/30 bg-amber-500/5"
                                    : verdict === "ESCALATE"
                                    ? "text-rose-500 border-rose-500/30 bg-rose-500/5"
                                    : "text-sky-500 border-sky-500/30 bg-sky-500/5"
                                }`}
                              >
                                {verdict}
                              </Badge>
                              {card.pending && (
                                <span className="text-[10px] font-mono text-sky-500/80">{pendingSec}s</span>
                              )}
                            </div>
                            <div className="text-[10px] text-muted-foreground">
                              {subRole.desc}
                              {card.receipt && <span className="text-emerald-500/80"> · 交付清单已提交</span>}
                            </div>
                          </div>
                        </div>
                        {isCollapsed ? (
                          <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />
                        ) : (
                          <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
                        )}
                      </div>

                      {!isCollapsed && (
                        <div className="p-3 pt-0 border-t border-border/40 font-mono text-[11px] text-muted-foreground bg-muted/15 leading-relaxed max-h-48 overflow-y-auto space-y-1">
                          {(p.child_session_id || p.child_session_path) && (
                            <div className="text-[10px] text-muted-foreground/70">
                              子会话 ID: {p.child_session_id || p.child_session_path}
                            </div>
                          )}
                          <div className="whitespace-pre-wrap">{typeof preview === "string" ? preview : JSON.stringify(preview)}</div>
                        </div>
                      )}
                    </div>
                  )
                }

                return (
                  <div
                    key={toolId}
                    className={`rounded-xl border overflow-hidden text-xs shadow-xs ${
                      card.pending ? "border-sky-500/50 bg-card/60 animate-pulse" : "border-border/60 bg-card/60"
                    }`}
                  >
                    <div
                      onClick={() => toggleToolCollapse(toolId)}
                      className="flex items-center justify-between p-2.5 cursor-pointer hover:bg-muted/40 transition-colors"
                    >
                      <div className="flex items-center space-x-2">
                        <div className="p-1 rounded-md bg-primary/10 text-primary">
                          {card.pending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Wrench className="h-3.5 w-3.5" />}
                        </div>
                        <span className="font-mono font-medium text-foreground">
                          {p.toolName || "geometry_solver"}
                        </span>
                        {card.pending ? (
                          <>
                            <Badge variant="outline" className="text-[10px] font-mono px-1 py-0 text-sky-500 border-sky-500/30 bg-sky-500/5">
                              RUNNING
                            </Badge>
                            <span className="text-[10px] font-mono text-sky-500/80">{pendingSec}s</span>
                          </>
                        ) : (
                          <Badge variant="outline" className={`text-[10px] font-mono px-1 py-0 ${
                            p.status === "error" || p.status === "denied" || p.status === "rejected"
                              ? "text-rose-500 border-rose-500/30"
                              : "text-emerald-500 border-emerald-500/30"
                          }`}>
                            {p.status?.toUpperCase() || "OK"}
                          </Badge>
                        )}
                      </div>
                      {isCollapsed ? (
                        <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
                      )}
                    </div>

                    {!isCollapsed && (
                      <div className="p-2.5 pt-0 border-t border-border/40 font-mono text-[11px] text-muted-foreground bg-muted/10 leading-relaxed max-h-40 overflow-y-auto">
                        {typeof preview === "string" ? preview : JSON.stringify(preview)}
                      </div>
                    )}
                  </div>
                )
              }
              return null
            })}

            {/* 运行收尾行：active→idle 时从事件推导（被中断的运行显示「已中断」） */}
            {wrapUp && !runActive && (
              <div className="flex items-center justify-center gap-1.5 pt-1 text-[10px] font-mono text-muted-foreground/70 select-none">
                {wrapUp.interrupted ? (
                  <Ban className="h-3 w-3 text-rose-500/70" />
                ) : (
                  <CheckCircle2 className="h-3 w-3 text-emerald-500/70" />
                )}
                <span>
                  {wrapUp.interrupted ? "已中断" : "已完成"} · {wrapUp.toolCalls} 次工具调用 · 用时 {fmtElapsed(wrapUp.seconds)}
                </span>
              </div>
            )}

            {/* 流式生成中的 assistant 气泡：思维链（斜体）+ 逐字正文 + 闪烁光标 */}
            {streamingMsg && (
              <div className="flex justify-start">
                <div className="max-w-[85%] rounded-2xl px-3.5 py-2 text-xs leading-relaxed bg-muted/60 text-foreground border border-border/60 rounded-tl-none shadow-xs">
                  {streamingMsg.reasoning && (
                    <div className="mb-1.5 text-[10px] text-muted-foreground/80 italic border-l-2 border-primary/30 pl-2 whitespace-pre-wrap">
                      {streamingMsg.reasoning}
                    </div>
                  )}
                  <span className="whitespace-pre-wrap">{streamingMsg.content}</span>
                  <span className="inline-block w-1.5 h-3 ml-0.5 bg-primary/70 animate-pulse align-text-bottom" />
                </div>
              </div>
            )}

            {/* 本轮发送失败卡（服务端未写入时展示，保留原始提问 + 一键重试 + 直达模型配置） */}
            {lastSendError && !sending && (
              <div className="rounded-xl border border-rose-500/40 bg-rose-500/[0.06] p-3.5 space-y-2.5 text-xs shadow-xs">
                <div className="flex items-center gap-2 font-semibold text-rose-700 dark:text-rose-300">
                  <XCircle className="h-4 w-4 shrink-0" />
                  <span>本轮模型调用未完成</span>
                  {(lastSendError.status ? <span className="text-[10px] font-mono font-normal opacity-75">HTTP {lastSendError.status}</span> : null)}
                </div>
                <p className="text-rose-800 dark:text-rose-200/90 leading-relaxed break-words">{lastSendError.message}</p>
                <p className="text-[11px] text-muted-foreground bg-background/60 rounded-lg px-2.5 py-1.5 line-clamp-2">
                  原始提问：{lastSendError.text}
                </p>
                <div className="flex flex-wrap items-center gap-2">
                  {(lastSendError.code === "llm_not_configured" || lastSendError.status === 422) && (
                    <Button size="sm" className="h-7 text-xs" onClick={() => onOpenSettings?.("models")}>
                      去「模型服务」配置 Key
                    </Button>
                  )}
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-7 text-xs"
                    onClick={() => void handleSendMessage(undefined, lastSendError.text)}
                  >
                    立即重试
                  </Button>
                  <button
                    type="button"
                    className="ml-auto text-[11px] text-muted-foreground hover:text-foreground underline underline-offset-4"
                    onClick={() => setLastSendError(null)}
                  >
                    收起
                  </button>
                </div>
              </div>
            )}

            {/* 人类在回路 HITL 决策门卡片 */}
            {approvals.map((appr) => (
              <div
                key={appr.id}
                className="p-3.5 rounded-xl border border-amber-500/40 bg-amber-500/5 space-y-2.5 text-xs shadow-sm"
              >
                <div className="flex items-center justify-between">
                  <div className="flex items-center space-x-2">
                    <ShieldCheck className="h-4 w-4 text-amber-500" />
                    <span className="font-semibold text-foreground">工程审批决策门 (HITL)</span>
                  </div>
                  <Badge className="bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/30 text-[10px]">
                    待裁决
                  </Badge>
                </div>

                <p className="text-muted-foreground leading-relaxed">
                  智能体请求执行 <code className="font-mono text-primary">{appr.operation}</code>
                  {appr.operation === "deliver"
                    ? "，交付前请确认产出物清单与验收结论。"
                    : "，请核对下方执行预览后裁决。"}
                </p>

                {/* 执行预览：将要创建/修改的对象清单（typed plan 逐操作 / free-code 批次资产声明） */}
                {appr.params?.operations_preview && (
                  <div className="rounded-lg border border-border/60 bg-background/60 p-2.5 space-y-1.5">
                    <div className="flex items-center justify-between text-[10px] font-mono text-muted-foreground">
                      <span>
                        执行计划 {appr.params.operations_preview.total} 项操作
                        {appr.params.operations_preview.truncated ? "（预览已截断）" : ""}
                      </span>
                      <span>
                        {Object.entries(appr.params.operations_preview.by_kind || {})
                          .map(([k, n]) => `${k}×${n}`)
                          .join(" · ")}
                      </span>
                    </div>
                    <div className="max-h-28 overflow-y-auto font-mono text-[10px] leading-relaxed text-muted-foreground">
                      {(appr.params.operations_preview.items || []).map((it: any, i: number) => (
                        <div key={i} className="truncate">
                          <span className="text-primary/80">{it.op}</span>{" "}
                          <span className="text-foreground/70">{it.object}</span>
                          {it.type ? ` · ${it.type}` : ""}
                          {it.name ? ` · ${it.name}` : ""}
                        </div>
                      ))}
                    </div>
                  </div>
                )}
                {appr.params?.assets_preview && appr.params.assets_preview.length > 0 && (
                  <div className="rounded-lg border border-border/60 bg-background/60 p-2.5 space-y-1.5">
                    <div className="text-[10px] font-mono text-muted-foreground">
                      批次资产声明（代码执行前对象清单）
                    </div>
                    <div className="max-h-28 overflow-y-auto font-mono text-[10px] leading-relaxed text-muted-foreground">
                      {(appr.params.assets_preview || []).map((a: any, i: number) => (
                        <div key={i} className="truncate" title={a.description}>
                          <span className="text-foreground/70">{a.id}</span>
                          {a.category ? ` · ${a.category}` : ""}
                          {a.count > 1 ? ` ×${a.count}` : ""}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                <input
                  type="text"
                  value={approvalInstructions[appr.id] || ""}
                  onChange={(e) =>
                    setApprovalInstructions((prev) => ({ ...prev, [appr.id]: e.target.value }))
                  }
                  placeholder="可选：附加审批批注或修改要求（批准/拒绝均留痕）..."
                  className="w-full h-7 px-2 rounded-md border border-border/60 bg-background text-[11px] outline-none focus:border-amber-500"
                />

                <div className="flex items-center space-x-2 pt-1">
                  <Button
                    size="sm"
                    disabled={decidingId === appr.id}
                    onClick={() => handleApproval(appr.id, "approved", approvalInstructions[appr.id])}
                    className="flex-1 h-7 text-xs bg-emerald-600 hover:bg-emerald-700 text-white gap-1"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    批准放行
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={decidingId === appr.id}
                    onClick={() => handleApproval(appr.id, "rejected", approvalInstructions[appr.id])}
                    className="h-7 px-3 text-xs text-rose-500 hover:text-rose-600 hover:bg-rose-500/10 gap-1"
                  >
                    <XCircle className="h-3.5 w-3.5" />
                    拒绝
                  </Button>
                </div>
              </div>
            ))}

            {/* 对话内交互式选项与自定义文本输入问题卡片 (Interactive Questions) */}
            {questions.map((q) => {
              const qId = q.question_id || q.id
              const customVal = customQuestionInputs[qId] || ""
              const busyQ = answeringQuestionId === qId
              return (
                <div
                  key={qId}
                  className="p-3.5 rounded-xl border border-sky-500/40 bg-sky-500/5 space-y-2.5 text-xs shadow-sm"
                >
                  <div className="flex items-center justify-between">
                    <div className="flex items-center space-x-2">
                      <MessageSquare className="h-4 w-4 text-sky-500" />
                      <span className="font-semibold text-foreground">{q.title}</span>
                    </div>
                    <Badge className="bg-sky-500/15 text-sky-600 dark:text-sky-400 border-sky-500/30 text-[10px]">
                      待选择确认
                    </Badge>
                  </div>
                  <p className="text-muted-foreground leading-relaxed">{q.prompt}</p>
                  {q.options && q.options.length > 0 && (
                    <div className="flex flex-col gap-1.5">
                      {q.options.map((opt) => (
                        <button
                          key={opt.id}
                          type="button"
                          disabled={busyQ}
                          onClick={() => handleAnswerQuestion(qId, { selected_id: opt.id })}
                          className={`text-left px-3 py-2 rounded-lg border transition-colors cursor-pointer ${
                            opt.recommended
                              ? "border-sky-500/50 bg-sky-500/10 hover:bg-sky-500/20"
                              : "border-border/70 bg-background/70 hover:bg-muted/60"
                          }`}
                        >
                          <div className="flex items-center justify-between font-medium text-foreground">
                            <span>{opt.label}</span>
                            {opt.recommended && (
                              <span className="text-[10px] text-sky-600 dark:text-sky-400 font-mono">
                                推荐
                              </span>
                            )}
                          </div>
                          {opt.description && (
                            <div className="text-[11px] text-muted-foreground mt-0.5">{opt.description}</div>
                          )}
                        </button>
                      ))}
                    </div>
                  )}
                  {q.allow_custom !== false && (
                    <div className="flex items-center gap-2 pt-1">
                      <input
                        type="text"
                        value={customVal}
                        onChange={(e) =>
                          setCustomQuestionInputs((prev) => ({ ...prev, [qId]: e.target.value }))
                        }
                        onKeyDown={(e) => {
                          if (e.key === "Enter" && customVal.trim()) {
                            e.preventDefault()
                            handleAnswerQuestion(qId, { custom_text: customVal })
                          }
                        }}
                        placeholder={q.custom_placeholder || "或输入自定义数值/意见..."}
                        className="flex-1 h-7 px-2.5 rounded-lg border border-border/70 bg-background text-xs outline-none focus:border-sky-500"
                      />
                      <Button
                        size="sm"
                        disabled={busyQ || !customVal.trim()}
                        onClick={() => handleAnswerQuestion(qId, { custom_text: customVal })}
                        className="h-7 px-3 text-xs bg-sky-600 hover:bg-sky-700 text-white"
                      >
                        提交自定义
                      </Button>
                    </div>
                  )}
                </div>
              )
            })}
          </>
        )}

        {/* Pending Candidate JSON Import Confirmation Banner (prevents accidental overwrite) */}
        {pendingCandidateImport && onAutoSyncCandidate && (
          <div className="p-3 rounded-xl border border-sky-500/45 bg-sky-500/[0.06] space-y-2 shadow-sm text-xs">
            <div className="font-semibold text-sky-700 dark:text-sky-300">
              检测到回复中包含市政管网 JSON 候选
            </div>
            <p className="text-[11px] text-muted-foreground leading-relaxed">
              {municipalState
                ? `当前会话已有已保存设计（版本 ${municipalState.revision}），直接导入将覆盖当前参数并使旧确认失效。`
                : "当前为只读规划模式，是否将该管网候选导入 3D 视口与合规校核？"}
            </p>
            <div className="flex items-center gap-2">
              <Button
                size="sm"
                className="h-7 text-[11px] bg-primary text-primary-foreground"
                onClick={async () => {
                  const pending = pendingCandidateImport
                  setPendingCandidateImport(null)
                  await onAutoSyncCandidate(pending.candidate, pending.sessionId)
                }}
              >
                确认导入 3D 与校核
              </Button>
              <Button
                size="sm"
                variant="outline"
                className="h-7 text-[11px]"
                onClick={() => setPendingCandidateImport(null)}
              >
                忽略
              </Button>
            </div>
          </div>
        )}

        {/* Municipal Inline Approval Gate & Conflict Summary Card */}
        {municipalState && (() => {
          const summary = extractMunicipalProblems(municipalState)
          const executable = !!municipalState.validation?.executable
          const deliveryStatus = municipalState.delivery?.status
          const confirmed = !!municipalState.confirmation
          const previousVwDelivery = [...(municipalState.history || []), municipalState.delivery]
            .filter((item: any) => item?.host === "vectorworks" && item?.revision === municipalState.revision && item?.status)
            .at(-1)
          const retryVwDelivery = ["failed", "interrupted"].includes(previousVwDelivery?.status || "")

          if (!executable && summary.items.length > 0) {
            return (
              <div className="p-3 rounded-xl border border-amber-500/45 bg-amber-500/[0.06] space-y-2 shadow-sm text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-amber-700 dark:text-amber-300">
                    管网阻塞门禁 · {summary.items.length} 项待处理
                  </span>
                  <span className="text-[10px] font-mono text-muted-foreground">v{municipalState.revision}</span>
                </div>
                <div className="space-y-1">
                  {summary.items.slice(0, 2).map((prob) => (
                    <button
                      key={prob.id}
                      type="button"
                      onClick={() => prob.objectIds[0] && onFocusObject?.(prob.objectIds[0])}
                      className="w-full text-left rounded-md px-2 py-1 bg-background/70 hover:bg-background border border-border/60 transition-colors"
                    >
                      <div className="font-medium truncate">{prob.title}</div>
                      <div className="text-[11px] text-muted-foreground truncate">{prob.detail}</div>
                    </button>
                  ))}
                </div>
                <div className="flex flex-wrap gap-2 pt-0.5">
                  {onAutoRefine && (
                    <Button
                      size="sm"
                      className="h-7 text-[11px] bg-primary text-primary-foreground"
                      disabled={exportingGate || autoRefining}
                      onClick={() => { void onAutoRefine() }}
                    >
                      {autoRefining ? <Loader2 className="h-3 w-3 mr-1 animate-spin" /> : <Sparkles className="h-3 w-3 mr-1" />}
                      {autoRefining ? "自愈中..." : "CEGIS 自愈"}
                    </Button>
                  )}
                  {onJumpToView && (
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-7 text-[11px]"
                      onClick={() => onJumpToView("review")}
                    >
                      复核与导出
                    </Button>
                  )}
                </div>
              </div>
            )
          }
          if (executable && !deliveryStatus) {
            return (
              <div className="p-3 rounded-xl border border-amber-500/45 bg-amber-500/[0.06] space-y-2 shadow-sm text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-foreground">
                    {confirmed ? "审批门 · 已人工确认，可导出至 Vectorworks" : "审批门 · 待人工复核后导出"}
                  </span>
                  <span className="px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 text-[10px] font-semibold">PASS</span>
                </div>
                <p className="text-[11px] text-muted-foreground leading-relaxed">
                  {confirmed
                    ? `版本 ${municipalState.revision} 已通过人工确认，将创建 ${municipalState.candidate?.segments?.length || 0} 段直管实体与 ${municipalState.candidate?.nodes?.length || 0} 座检查井示意对象，并执行 IFC4X3 / IDS 闭环校验。`
                    : `版本 ${municipalState.revision} 确定性规则已通过。请前往「复核与导出」核对未检查范围与视觉结果并勾选人工确认后再执行宿主导出。`}
                </p>
                {confirmed && confirmHostExport ? (
                  <div className="rounded-lg border border-border bg-background/90 p-2 space-y-2">
                    <p className="text-[11px] text-muted-foreground leading-relaxed">
                      执行前需确认：Vectorworks 已启动并加载 runner、当前为空白文档且单位为米；仅支持直管网格实体且闭合性无法在宿主读回验证。
                      {retryVwDelivery ? " 前次导出未完成，请先核对宿主文档后再重新执行。" : ""}
                    </p>
                    <div className="flex items-center gap-2">
                      {onQuickExportVectorworks && (
                        <Button
                          size="sm"
                          disabled={exportingGate}
                          onClick={async () => {
                            setExportingGate(true)
                            try {
                              await onQuickExportVectorworks(
                                retryVwDelivery && previousVwDelivery?.execution_id
                                  ? { retryOf: previousVwDelivery.execution_id }
                                  : undefined
                              )
                              setConfirmHostExport(false)
                            } finally {
                              setExportingGate(false)
                            }
                          }}
                          className="h-7 text-[11px] bg-primary hover:bg-primary/90 text-primary-foreground"
                        >
                          {exportingGate ? "正在导出..." : retryVwDelivery ? "已核对宿主，重新执行" : "确认执行导出"}
                        </Button>
                      )}
                      <Button size="sm" variant="ghost" className="h-7 text-[11px]" onClick={() => setConfirmHostExport(false)}>
                        取消
                      </Button>
                    </div>
                  </div>
                ) : (
                  <div className="flex items-center gap-2">
                    {confirmed && onQuickExportVectorworks ? (
                      <Button
                        size="sm"
                        disabled={exportingGate}
                        onClick={() => setConfirmHostExport(true)}
                        className="h-7 text-[11px] bg-primary hover:bg-primary/90 text-primary-foreground"
                      >
                        导出至 Vectorworks
                      </Button>
                    ) : null}
                    {onJumpToView && (
                      <Button
                        size="sm"
                        variant={confirmed ? "outline" : "default"}
                        className="h-7 text-[11px]"
                        onClick={() => onJumpToView("review")}
                      >
                        {confirmed ? "查看复核台账" : "前往复核并确认"}
                      </Button>
                    )}
                  </div>
                )}
              </div>
            )
          }
          if (deliveryStatus) {
            const isOk = deliveryStatus === "completed"
            const isFailed = deliveryStatus === "failed" || deliveryStatus === "interrupted"
            const cardCls = isOk
              ? "border-emerald-500/35 bg-emerald-500/[0.05]"
              : isFailed
              ? "border-rose-500/40 bg-rose-500/[0.06]"
              : "border-amber-500/40 bg-amber-500/[0.06]"
            const titleCls = isOk
              ? "text-emerald-700 dark:text-emerald-300"
              : isFailed
              ? "text-rose-700 dark:text-rose-300"
              : "text-amber-700 dark:text-amber-300"
            const statusLabel =
              deliveryStatus === "completed"
                ? "已导出与验证"
                : deliveryStatus === "partial"
                ? "部分完成（见回执分层）"
                : deliveryStatus === "running"
                ? "宿主执行中..."
                : deliveryStatus === "interrupted"
                ? "执行中断"
                : "导出失败"
            const detailLine =
              isFailed
                ? municipalState.delivery?.error || municipalState.delivery?.receipt?.errors?.join("；") || "宿主执行未完成，请前往复核页核对"
                : `IFC4X3：${municipalState.delivery?.receipt?.ifc?.status || "未生成或待检查"}`
            return (
              <div className={`p-2.5 rounded-xl border flex items-center justify-between gap-2 text-xs ${cardCls}`}>
                <div className="min-w-0">
                  <div className={`font-semibold ${titleCls}`}>
                    交付状态 · {statusLabel}
                  </div>
                  <div className="text-[11px] text-muted-foreground truncate">
                    {detailLine}
                  </div>
                </div>
                {onJumpToView && (
                  <Button size="sm" variant="outline" className="h-7 text-[11px] shrink-0" onClick={() => onJumpToView("review")}>
                    查看回执
                  </Button>
                )}
              </div>
            )
          }
          return null
        })()}
      </div>

      {/* 底部输入器 Composer (统一贴底对话框，对齐图二与图一环境条) */}
      <div className="p-3 border-t border-border/70 bg-background/50 space-y-2 shrink-0">
        {/* 上下文用量细条 (Claude Code 范式)：已用占比 + 服务端自动压缩阈值 */}
        <div
          className="flex items-center gap-2 px-0.5 select-none"
          title={`上下文占用 ${fmtK(usedTokens)} / ${fmtK(contextWindow)} (${ctxPct}%)；服务端将在 ${budgetPct}% 处自动压缩历史`}
        >
          <div className="flex-1 h-1 rounded-full bg-muted/60 overflow-hidden">
            <div
              className={`h-full rounded-full transition-all duration-500 ${
                ctxPct >= budgetPct ? "bg-rose-500" : ctxRatio >= budgetRatio * 0.75 ? "bg-amber-500" : "bg-primary/70"
              }`}
              style={{ width: `${ctxPct}%` }}
            />
          </div>
          <span className="text-[9px] font-mono text-muted-foreground/60 shrink-0">
            {fmtK(usedTokens)}/{fmtK(contextWindow)} · 自动压缩于 {budgetPct}%
          </span>
        </div>

        {/* Queued Messages 排队条 (对齐现代 Agent IDE 范式) */}
        {queuedMsgs.length > 0 && (
          <div className="rounded-xl border border-border/80 bg-background/95 backdrop-blur-md shadow-xs overflow-hidden transition-all text-xs">
            <div
              onClick={() => setShowQueuedList(!showQueuedList)}
              className="flex items-center justify-between px-3 py-2 cursor-pointer hover:bg-muted/40 transition-colors select-none"
            >
              <div className="flex items-center gap-2">
                <span className="font-medium text-foreground">Queued Messages</span>
                <span className="min-w-4 h-4 px-1 rounded-full bg-muted text-foreground text-[10px] font-mono flex items-center justify-center font-semibold">
                  {queuedMsgs.length}
                </span>
                <span className="text-[11px] text-muted-foreground">Sends after agent finishes working</span>
              </div>
              <ChevronUp
                className={`h-3.5 w-3.5 text-muted-foreground transition-transform duration-200 ${
                  showQueuedList ? "rotate-180" : ""
                }`}
              />
            </div>
            {showQueuedList && (
              <div className="p-2 pt-1 space-y-1.5 border-t border-border/40 bg-muted/20">
                {queuedMsgs.map((q, idx) => (
                  <div
                    key={idx}
                    className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-background border border-border/60 text-xs shadow-xs"
                  >
                    <span className="font-mono text-muted-foreground text-[11px] shrink-0">#{idx + 1}</span>
                    <span className="truncate flex-1 text-foreground">{q}</span>
                    {runActive && sessionId && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          void handlePromoteQueuedToSteer(idx, q)
                        }}
                        className="px-1.5 py-0.5 rounded bg-amber-500/10 text-amber-700 dark:text-amber-300 hover:bg-amber-500/20 text-[10px] font-medium shrink-0 transition-colors cursor-pointer"
                        title="提升为立即插话纠偏指令"
                      >
                        立即插话
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation()
                        setQueuedMsgs((list) => list.filter((_, i) => i !== idx))
                      }}
                      className="text-muted-foreground hover:text-rose-500 p-0.5 rounded transition-colors"
                      title="移除"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                ))}
                <div className="flex justify-end pt-1">
                  <button
                    type="button"
                    onClick={() => setQueuedMsgs([])}
                    className="text-[11px] text-muted-foreground hover:text-rose-500 transition-colors cursor-pointer"
                  >
                    清空全部队列
                  </button>
                </div>
              </div>
            )}
          </div>
        )}

        {/* 1 task running 指示条 */}
        {(sending || runActive) && (
          <div className="rounded-xl border border-border/80 bg-background/95 backdrop-blur-md shadow-xs px-3 py-2 flex items-center justify-between text-xs select-none">
            <div className="flex items-center gap-2">
              <span className="relative flex h-2 w-2">
                <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-500 opacity-75" />
                <span className="relative inline-flex rounded-full h-2 w-2 bg-emerald-500" />
              </span>
              <span className="font-medium text-foreground">1 task running</span>
              <span className="text-[11px] text-muted-foreground font-mono">
                {activityText || "工程求解器运算中..."}
              </span>
            </div>
            <div className="flex items-center gap-1.5">
              {runActive && (
                <button
                  type="button"
                  onClick={handleInterruptRun}
                  className="text-[11px] font-medium text-amber-600 dark:text-amber-400 hover:bg-amber-500/20 bg-amber-500/10 px-2 py-0.5 rounded-md transition-colors cursor-pointer"
                  title="优雅打断并保留检查点"
                >
                  打断保留
                </button>
              )}
              <button
                type="button"
                onClick={handleStopAll}
                className="text-[11px] font-medium text-rose-500 hover:text-rose-600 bg-rose-500/10 hover:bg-rose-500/20 px-2 py-0.5 rounded-md transition-colors cursor-pointer"
                title="打断中止"
              >
                打断中止
              </button>
            </div>
          </div>
        )}

        {/* 运行被打断后的无缝续跑横幅 (Interrupt & Resume) */}
        {!sending && !runActive && resumableRun && sessionId && (
          <div className="rounded-xl border border-amber-500/40 bg-amber-500/5 px-3 py-2 flex items-center gap-2 text-xs">
            <RotateCcw className="h-3.5 w-3.5 text-amber-500 shrink-0" />
            <span className="text-foreground font-medium shrink-0">已中断并保存检查点</span>
            <input
              type="text"
              value={resumePrompt}
              onChange={(e) => setResumePrompt(e.target.value)}
              onKeyDown={(e) => {
                if (e.nativeEvent.isComposing || e.keyCode === 229) return
                if (e.key === "Enter") {
                  e.preventDefault()
                  handleResumeRun()
                }
              }}
              placeholder="可选：补充继续指示（留空则直接接续上次检查点）..."
              className="flex-1 h-7 px-2 rounded-md border border-border/60 bg-background text-xs outline-none focus:border-amber-500"
            />
            <Button
              size="sm"
              disabled={resuming}
              onClick={() => handleResumeRun()}
              className="h-7 px-2.5 text-xs bg-amber-600 hover:bg-amber-700 text-white shrink-0"
            >
              {resuming ? "恢复中..." : "继续上次任务"}
            </Button>
          </div>
        )}

        {/* 视觉主角：双层输入框（外框 21px + 内容卡 20px） */}
        {modelGateNotice && (
          <div role="alert" className="mb-2 rounded-xl border border-amber-500/50 bg-amber-500/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-200 flex items-start gap-2 shadow-xs">
            <ShieldCheck className="h-4 w-4 text-amber-500 shrink-0 mt-0.5" />
            <p className="flex-1 leading-relaxed">{modelGateNotice}</p>
            <div className="flex items-center gap-1 shrink-0">
              <Button size="sm" className="h-6 px-2 text-[11px] bg-amber-600 hover:bg-amber-700 text-white" onClick={() => onOpenSettings?.("models")}>
                去配置 Key
              </Button>
              <button type="button" aria-label="关闭提示" className="p-0.5 rounded hover:bg-amber-500/20" onClick={() => setModelGateNotice(null)}>
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        )}
        <div className="onyx-composer relative">
          <div className="onyx-composer-card relative p-2.5 space-y-2">
          {/* Figma Selection-Aware Context Chip：画布选中构件自动带入输入框 */}
          {selectedObjectId && (
            <div className="flex items-center justify-between gap-2 rounded-lg border border-primary/25 bg-primary/[0.06] px-2 py-1 text-[10px]">
              <button
                type="button"
                onClick={() => {
                  const tag = `@${selectedObjectId} `
                  if (!inputText.includes(tag)) setInputText((prev) => `${tag}${prev}`)
                  composerRef.current?.focus()
                }}
                className="font-mono text-primary hover:underline truncate cursor-pointer text-left"
                title="点击把选中构件写入当前指令"
              >
                画布选中上下文：@{selectedObjectId}（点击注入指令）
              </button>
              {onClearSelection && (
                <button
                  type="button"
                  onClick={onClearSelection}
                  className="text-muted-foreground hover:text-foreground cursor-pointer"
                  aria-label="清除构件上下文"
                >
                  <X className="h-3 w-3" />
                </button>
              )}
            </div>
          )}
          <textarea
            ref={composerRef}
            value={inputText}
            onChange={(e) => {
              const v = e.target.value
              setInputText(v)
              setHistoryCursor(-1)
              const slashOpen = v.startsWith("/") && !/\s/.test(v)
              setShowCommands(slashOpen)
              const at = v.lastIndexOf("@")
              const mentionNowOpen = at >= 0 && !v.slice(at).includes(" ")
              if (mentionNowOpen) {
                setMentionOpen(true)
                setMentionQuery(v.slice(at + 1).toLowerCase())
              } else {
                setMentionOpen(false)
              }
              if (slashOpen || mentionNowOpen) setPopupIdx(0)
            }}
            onKeyDown={(e) => {
              // 中文输入法组合候选阶段（IME）不拦截 Enter / Esc / Tab / 方向键
              if (e.nativeEvent.isComposing || e.keyCode === 229) return

              // Claude Code 范式：Shift+Tab 循环切换四档权限（忽略长按重复）
              if (e.key === "Tab" && e.shiftKey) {
                e.preventDefault()
                if (e.repeat) return
                const nextIdx = (PERMISSION_ORDER.indexOf(permissionMode) + 1) % PERMISSION_ORDER.length
                void handlePermissionModeChange(PERMISSION_ORDER[nextIdx])
                return
              }

              // Smart Esc：先关补全浮层；空输入运行中单按中断；有草稿运行中双按 1.5s 内中断并保留草稿（忽略长按重复）
              if (e.key === "Escape") {
                if (e.repeat) return
                if (showCommands || mentionOpen) {
                  e.preventDefault()
                  setShowCommands(false)
                  setMentionOpen(false)
                  return
                }
                if (busy) {
                  e.preventDefault()
                  if (!inputText.trim()) {
                    void handleStopAll()
                  } else {
                    const now = Date.now()
                    if (now - lastEscAtRef.current <= 1500) {
                      lastEscAtRef.current = 0
                      void handleStopAll()
                    } else {
                      lastEscAtRef.current = now
                      toast.info("再按一次 Esc 打断当前任务（已保留草稿）")
                    }
                  }
                }
                return
              }

              // / 斜杠命令面板键盘导航
              if (showCommands && filteredCommands.length > 0) {
                const safeIdx = Math.min(popupIdx, filteredCommands.length - 1)
                if (e.key === "ArrowDown") {
                  e.preventDefault()
                  setPopupIdx((i) => (i + 1) % filteredCommands.length)
                  return
                }
                if (e.key === "ArrowUp") {
                  e.preventDefault()
                  setPopupIdx((i) => (i - 1 + filteredCommands.length) % filteredCommands.length)
                  return
                }
                if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey)) {
                  e.preventDefault()
                  applySlashSelection(filteredCommands[safeIdx].cmd, e.key === "Tab")
                  return
                }
              }

              // @mention 面板键盘导航
              if (mentionOpen && filteredMentions.length > 0) {
                const safeIdx = Math.min(popupIdx, filteredMentions.length - 1)
                if (e.key === "ArrowDown") {
                  e.preventDefault()
                  setPopupIdx((i) => (i + 1) % filteredMentions.length)
                  return
                }
                if (e.key === "ArrowUp") {
                  e.preventDefault()
                  setPopupIdx((i) => (i - 1 + filteredMentions.length) % filteredMentions.length)
                  return
                }
                if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey)) {
                  e.preventDefault()
                  applyMentionSelection(filteredMentions[safeIdx])
                  return
                }
              }

              // Prompt 历史回溯 (↑/↓)
              if (!e.altKey && !e.ctrlKey && !e.metaKey && e.key === "ArrowUp" && !showCommands && !mentionOpen && promptHistory.length > 0) {
                const atStart = e.currentTarget.selectionStart === 0 && e.currentTarget.selectionEnd === 0
                if (inputText === "" || historyCursor >= 0 || atStart) {
                  e.preventDefault()
                  const nextCursor =
                    historyCursor === -1 ? promptHistory.length - 1 : Math.max(0, historyCursor - 1)
                  if (historyCursor === -1) setDraftBeforeHistory(inputText)
                  setHistoryCursor(nextCursor)
                  setInputText(promptHistory[nextCursor])
                  return
                }
              }
              if (!e.altKey && !e.ctrlKey && !e.metaKey && e.key === "ArrowDown" && !showCommands && !mentionOpen && historyCursor >= 0) {
                e.preventDefault()
                if (historyCursor >= promptHistory.length - 1) {
                  setHistoryCursor(-1)
                  setInputText(draftBeforeHistory)
                } else {
                  const nextCursor = historyCursor + 1
                  setHistoryCursor(nextCursor)
                  setInputText(promptHistory[nextCursor])
                }
                return
              }

              // 发送/跟进快捷键（遵循 GeneralTab 设定的 sendShortcut + followupMode）
              if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                e.preventDefault()
                if (sendShortcut === "cmd_enter") {
                  void handleSendMessage()
                } else if (runActive && sessionId) {
                  void handleSteer()
                } else {
                  void handleSendMessage()
                }
                return
              }
              if (e.key === "Enter" && !e.shiftKey && !e.ctrlKey && !e.metaKey && sendShortcut === "enter") {
                e.preventDefault()
                void handleSendMessage()
              }
            }}
            placeholder={
              busy
                ? runActive && followupMode === "steer"
                  ? "运行中：按 " + (sendShortcut === "cmd_enter" ? "⌘/Ctrl+Enter" : "Enter") + " 立即插话纠偏 · 双按 Esc 保留草稿打断..."
                  : "运行中：按 " + (sendShortcut === "cmd_enter" ? "⌘/Ctrl+Enter" : "Enter") + " 加入排队 · 右下按钮可随时插话..."
                : sendShortcut === "cmd_enter"
                  ? "描述您的 BIM 建模意图或自愈需求（⌘/Ctrl+Enter 发送 · Enter 换行 · Shift+Tab 切权限）..."
                  : "描述您的 BIM 建模意图或自愈需求（Shift+Enter 换行 · Shift+Tab 切权限）..."
            }
            rows={2}
            className="w-full bg-transparent border-none outline-none resize-none text-xs text-foreground placeholder:text-muted-foreground/60 leading-relaxed min-h-[48px]"
          />

          {/* 斜杠命令面板(输入 / 触发,模糊过滤 + ↑↓ Tab Enter) */}
          {showCommands && (
            <div className="absolute left-2 right-2 bottom-full mb-1 rounded-xl border border-border/70 bg-popover shadow-lg z-40 max-h-56 overflow-y-auto p-1 text-xs">
              {filteredCommands.map((c, idx) => (
                <button
                  key={c.cmd}
                  type="button"
                  onMouseEnter={() => setPopupIdx(idx)}
                  onClick={() => applySlashSelection(c.cmd)}
                  className={`w-full flex items-center justify-between px-2 py-1.5 rounded-lg cursor-pointer text-left ${
                    idx === Math.min(popupIdx, Math.max(0, filteredCommands.length - 1))
                      ? "bg-primary/10 text-primary"
                      : "hover:bg-muted/60"
                  }`}
                >
                  <span className="font-mono text-primary shrink-0">{c.cmd}</span>
                  <span className="text-muted-foreground truncate ml-2">{c.desc}</span>
                </button>
              ))}
              {filteredCommands.length === 0 && (
                <div className="px-2 py-1.5 text-muted-foreground">无匹配命令</div>
              )}
            </div>
          )}

          {/* 已选 @mention 引用芯片 */}
          {refs.length > 0 && (
            <div className="flex flex-wrap gap-1 px-0.5">
              {refs.map((r, i) => (
                <span
                  key={i}
                  className="flex items-center gap-1 px-1.5 py-0.5 rounded-full bg-primary/10 text-primary text-[10px] font-mono"
                >
                  @{r.kind}:{r.name}
                  <button
                    type="button"
                    onClick={() => setRefs((x) => x.filter((_, j) => j !== i))}
                    className="hover:text-rose-500"
                  >
                    <X className="h-2.5 w-2.5" />
                  </button>
                </span>
              ))}
            </div>
          )}

          {/* @mention 引用面板(@ir/@rule/@file/@memory 模糊搜索 + ↑↓ Tab Enter) */}
          {mentionOpen && (
            <div className="absolute left-2 right-2 bottom-full mb-1 rounded-xl border border-border/70 bg-popover shadow-lg z-40 max-h-56 overflow-y-auto p-1 text-xs">
              {filteredMentions.map((it, idx) => (
                <button
                  key={`${it.kind}:${it.name}`}
                  type="button"
                  onMouseEnter={() => setPopupIdx(idx)}
                  onClick={() => applyMentionSelection(it)}
                  className={`w-full flex items-center justify-between px-2 py-1.5 rounded-lg cursor-pointer text-left ${
                    idx === Math.min(popupIdx, Math.max(0, filteredMentions.length - 1))
                      ? "bg-primary/10 text-primary"
                      : "hover:bg-muted/60"
                  }`}
                >
                  <span className="font-mono text-primary shrink-0">@{it.kind}</span>
                  <span className="truncate ml-2 text-foreground">{it.name}</span>
                </button>
              ))}
              {filteredMentions.length === 0 && (
                <div className="px-2 py-1.5 text-muted-foreground">无匹配引用</div>
              )}
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1.5 pt-1.5 border-t border-border/40">
            {/* 左侧：附件 + 语音 */}
            <div className="flex items-center gap-1 shrink-0">
              {/* 附件上传 */}
              <input
                type="file"
                ref={fileInputRef}
                onChange={handleFileUpload}
                className="hidden"
              />
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="p-1.5 rounded-lg text-muted-foreground hover:text-foreground hover:bg-muted/60 transition-colors shrink-0"
                title="上传工程底图 CAD/IFC"
              >
                <Paperclip className="h-3.5 w-3.5" />
              </button>

              {/* 语音输入(Web Speech API,中文识别) */}
              <button
                type="button"
                onClick={toggleVoice}
                className={`p-1.5 rounded-lg transition-colors shrink-0 ${voiceOn ? "text-rose-500 bg-rose-500/10 animate-pulse" : "text-muted-foreground hover:text-foreground hover:bg-muted/60"}`}
                title={voiceOn ? "停止语音输入" : "语音输入(中文识别)"}
              >
                {voiceOn ? <MicOff className="h-3.5 w-3.5" /> : <Mic className="h-3.5 w-3.5" />}
              </button>
            </div>

            {/* 右侧：执行/规划模式 + 四档审批权限 + 模型选择器 + 发送/停止按钮 */}
            <div className="flex min-w-0 flex-wrap items-center justify-end gap-1.5">
              {/* 对话模式（只读规划 vs 智能执行），与工具审批权限解耦 */}
              <div
                className="inline-flex items-center rounded-lg border border-border/60 bg-muted/30 p-0.5 text-[10px]"
                title="对话模式与审批权限解耦：智能执行允许模型按权限调用工具；只读规划仅讨论与输出方案，禁止写操作"
              >
                {([{ id: "agent", label: "智能执行" }, { id: "plan", label: "只读规划" }] as const).map((m) => (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => {
                      setChatTurnMode(m.id)
                      writeStored("wb_chat_turn_mode", m.id)
                      if (m.id === "plan") toast.info("已切换为只读规划：本轮只输出方案与建议，不执行写操作")
                    }}
                    className={`px-1.5 py-0.5 rounded-md transition-colors cursor-pointer font-medium ${
                      chatTurnMode === m.id ? "bg-primary/15 text-primary" : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {m.label}
                  </button>
                ))}
              </div>
              {/* 四档审批权限下拉（仅控制工具执行审批强度，不改只读模式；带说明不占横向宽度） */}
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <button
                    type="button"
                    className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[10px] font-medium transition-colors cursor-pointer max-w-[140px] truncate ${
                      permissionMode === "turbo"
                        ? "border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300"
                        : permissionMode === "auto"
                        ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                        : permissionMode === "request_review"
                        ? "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300"
                        : "border-border/60 bg-muted/30 text-foreground hover:bg-muted"
                    }`}
                    title="工具执行审批强度（Shift+Tab 循环，仅决定何时请求你确认工具调用，不改变对话是否只读）"
                    aria-label="工具执行审批强度"
                  >
                    <span className="truncate">{PERMISSION_MODE_OPTIONS.find((o) => o.id === permissionMode)?.label || "关键确认"}</span>
                    <span className="text-[9px] opacity-60 shrink-0">▾</span>
                  </button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" className="w-60 text-xs z-[130]">
                  <div className="px-2 py-1.5 text-[10px] text-muted-foreground">工具执行审批强度（不改只读/执行模式，Shift+Tab 循环）</div>
                  <DropdownMenuSeparator />
                  {PERMISSION_MODE_OPTIONS.map((item) => {
                    const active = permissionMode === item.id;
                    return (
                      <DropdownMenuItem
                        key={item.id}
                        onSelect={() => void handlePermissionModeChange(item.id)}
                        className={`flex flex-col items-start gap-0.5 py-1.5 cursor-pointer ${active ? "bg-primary/10 text-primary" : ""}`}
                      >
                        <span className="font-medium text-xs flex items-center gap-1.5">
                          {active && <span className="text-primary">●</span>}
                          {item.label}
                          {item.id === "turbo" && <span className="text-[10px] text-rose-500 font-normal">（慎用）</span>}
                        </span>
                        <span className="text-[10px] text-muted-foreground pl-0">{item.desc}</span>
                      </DropdownMenuItem>
                    );
                  })}
                </DropdownMenuContent>
              </DropdownMenu>

              {/* 模型+思考+上下文 三合一选择器 */}
              <ModelPicker
                modelsData={modelsData}
                currentModel={currentModel}
                onSelectModel={handleSelectModel}
                effort={effort}
                onEffortChange={setEffort}
                contextWindow={contextWindow}
                onContextWindowChange={setContextWindow}
                onOpenSettings={onOpenSettings}
              />

              {/* 运行中输入文字时呈现的「插话纠偏」与「排队」按钮 */}
              {(sending || runActive) && inputText.trim() && (
                <>
                  {runActive && sessionId && (
                    <button
                      type="button"
                      onClick={() => void handleSteer()}
                      className="px-2 py-1 rounded-full border border-amber-500/50 bg-amber-500/10 text-amber-700 dark:text-amber-300 hover:bg-amber-500/20 text-xs font-medium shadow-xs transition-all cursor-pointer shrink-0 animate-in fade-in"
                      title="在不中断当前求解的前提下立即注入纠偏指令 (Ctrl/Cmd+Enter)"
                    >
                      插话纠偏
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => void handleSendMessage(undefined, undefined, { forceQueue: true })}
                    className="px-2.5 py-1 rounded-full bg-primary text-primary-foreground hover:bg-primary/90 text-xs font-medium shadow-xs transition-all cursor-pointer shrink-0 animate-in fade-in"
                    title="加入消息排队队列，当前任务完成后自动发送"
                  >
                    排队
                  </button>
                </>
              )}

              {/* 发送/打断停止按钮 + 环形上下文进度条 */}
              <div
                className="relative w-8 h-8 flex items-center justify-center shrink-0"
                title={
                  (showCtxUsage ? `上下文占用: ${fmtK(usedTokens)} / ${fmtK(contextWindow)} (${ctxPct}%)\n` : "") +
                  ((sending || runActive)
                    ? "点击立即打断中止任务"
                    : sendShortcut === "cmd_enter"
                      ? "点击或按 Ctrl+Enter 发送指令"
                      : "按 Enter 发送指令")
                }
              >
                {showCtxUsage && (
                  <svg className="absolute inset-0 w-8 h-8 pointer-events-none -rotate-90" viewBox="0 0 32 32">
                    {/* 背景轨道 */}
                    <circle
                      cx="16"
                      cy="16"
                      r="13"
                      stroke="currentColor"
                      strokeWidth="2"
                      fill="none"
                      className="text-muted/30 dark:text-zinc-800"
                    />
                    {/* 进度动态环 */}
                    <circle
                      cx="16"
                      cy="16"
                      r="13"
                      stroke="currentColor"
                      strokeWidth="2.5"
                      fill="none"
                      strokeDasharray={81.68}
                      strokeDashoffset={81.68 * (1 - ctxRatio)}
                      strokeLinecap="round"
                      className={`transition-all duration-500 ${
                        ctxRatio >= 0.85
                          ? "text-rose-500"
                          : ctxRatio >= 0.65
                          ? "text-amber-500"
                          : ctxRatio > 0
                          ? "text-primary"
                          : "text-transparent"
                      }`}
                    />
                  </svg>
                )}

                {/* 核心发送 / 打断停止按钮 */}
                {(sending || runActive) ? (
                  <button
                    type="button"
                    onClick={handleStopAll}
                    className="h-6 w-6 shrink-0 rounded-full bg-rose-500 text-white hover:bg-rose-600 flex items-center justify-center shadow-xs transition-all cursor-pointer z-10 hover:scale-110 active:scale-95 animate-pulse"
                    title="停止生成（已输出内容会自动保留并落盘）"
                  >
                    <Square className="h-2.5 w-2.5 fill-current" />
                  </button>
                ) : (
                  <button
                    type="button"
                    disabled={!inputText.trim()}
                    onClick={handleSendMessage}
                    className={`h-6 w-6 shrink-0 rounded-full flex items-center justify-center transition-all z-10 ${
                      inputText.trim()
                        ? "onyx-send-active bg-primary text-primary-foreground hover:bg-primary/90 cursor-pointer scale-105"
                        : "bg-muted/70 text-muted-foreground/50 cursor-not-allowed"
                    }`}
                    title={sendShortcut === "cmd_enter" ? "发送 (⌘/Ctrl+Enter)" : "发送 (Enter)"}
                  >
                    <Send className="h-3 w-3" />
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
        </div>
      </div>
    </div>
  )
}
