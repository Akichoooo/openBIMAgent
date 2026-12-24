import React, { useEffect, useState } from "react"
import { api } from "@/services/api"
import { Sidebar } from "./Sidebar"
import { emit, on } from "@/lib/events"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import {
  ChevronDown,
  Compass,
  Hammer,
  MessageSquare,
  Download,
  FileText,
  Sun,
  Moon,
  Settings,
  PanelRight,
  Layers,
  Boxes,
  Sparkles,
  Loader2,
  AlertTriangle,
  GitCompareArrows,
  Plus,
} from "lucide-react"
import { toast } from "sonner"

export type WorkspaceViewMode = "3d" | "plan" | "prof" | "compare" | "trace" | "review"

/** 工具集预设（全局设置，非权限模式）：与后端 /api/v1/toolset 的三个取值一致 */
const TOOLSET_MODES = [
  { id: "minimal" as const, label: "极简交付", desc: "只保留浏览与导出所需工具", icon: MessageSquare },
  { id: "modeling" as const, label: "建模自愈", desc: "几何生成 + 纠偏自愈工具", icon: Compass },
  { id: "full" as const, label: "全量工具", desc: "含规范检索、审图与全部工具", icon: Hammer },
]

export interface FloatingTopChromeProps {
  currentSessionId: string | null
  activeSessionTitle: string
  onSelectSession: (sid: string) => void
  onNewChat: (param?: any) => void
  refreshTrigger: number
  runningSessionId?: string | null
  viewMode: WorkspaceViewMode
  onViewModeChange: (mode: WorkspaceViewMode) => void
  problemCount: number
  isExecutable: boolean
  isConfirmed?: boolean
  deliveryStatus?: string
  isDark: boolean
  onToggleTheme: () => void
  onOpenSettings: (tab?: string) => void
  onOpenAudit: () => void
  onRequestExport: (host: "vectorworks" | "blender") => void
  showRightChat: boolean
  onToggleRightChat: () => void
  chatFocusMode: boolean
  onToggleChatFocus: () => void
  usedTokens: number
  contextWindow: number
  onAutoRefine?: () => void
  autoRefining?: boolean
  agentRunning?: boolean
  pendingApprovals?: number
  pendingQuestions?: number
  currentModel?: string
  /** 可对比的版本快照数量：为 0 时对比页签给出不可对比的如实提示 */
  snapshotCount?: number
}

export const FloatingTopChrome: React.FC<FloatingTopChromeProps> = ({
  currentSessionId,
  activeSessionTitle,
  onSelectSession,
  onNewChat,
  refreshTrigger,
  runningSessionId,
  viewMode,
  onViewModeChange,
  problemCount,
  isExecutable,
  isConfirmed = false,
  deliveryStatus = "",
  isDark,
  onToggleTheme,
  onOpenSettings,
  onOpenAudit,
  onRequestExport,
  showRightChat,
  onToggleRightChat,
  chatFocusMode,
  onToggleChatFocus,
  usedTokens,
  contextWindow,
  onAutoRefine,
  autoRefining = false,
  agentRunning = false,
  pendingApprovals = 0,
  pendingQuestions = 0,
  currentModel = "",
  snapshotCount = 0,
}) => {
  const [sessionMenuOpen, setSessionMenuOpen] = useState(false)
  const [toolsetPreset, setToolsetPreset] = useState<string>("modeling")

  useEffect(() => {
    const refreshToolset = () => {
      api.getToolset().then((res) => {
        if (res?.preset) setToolsetPreset(res.preset)
      }).catch(() => {})
    }
    refreshToolset()
    return on("wb-toolset-change", refreshToolset)
  }, [])

  // Close session popover when selecting a session
  const handlePickSession = (sid: string) => {
    setSessionMenuOpen(false)
    onSelectSession(sid)
  }

  useEffect(() => {
    const close = () => setSessionMenuOpen(false)
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setSessionMenuOpen(false)
    }
    window.addEventListener("wb-close-session-popover", close)
    window.addEventListener("keydown", onKey)
    return () => {
      window.removeEventListener("wb-close-session-popover", close)
      window.removeEventListener("keydown", onKey)
    }
  }, [])

  // 模式只有一个来源：后端全局工具集预设（不再读会话 mode 字段，避免与权限模式混淆）
  const activeMode = toolsetPreset || "modeling"
  const activeModeDef = TOOLSET_MODES.find((m) => m.id === activeMode) || TOOLSET_MODES[1]
  const ctxRatio = contextWindow > 0 ? usedTokens / contextWindow : 0

  const handleExportTraining = async (fmt: "sft" | "dpo") => {
    try {
      const res = await api.exportTraining(fmt)
      if (!res.count) {
        toast.info(`暂无可导出的 ${fmt.toUpperCase()} 轨迹`, {
          description: "仅成功交付案例可导出（fail-closed）",
        })
        return
      }
      const blob = new Blob([res.items.map((it: any) => JSON.stringify(it)).join("\n")], { type: "application/jsonl" })
      const url = URL.createObjectURL(blob)
      const a = document.createElement("a")
      a.href = url
      a.download = `openbimagent_${fmt}_traces_${new Date().toISOString().slice(0, 10)}.jsonl`
      a.click()
      URL.revokeObjectURL(url)
      toast.success(`已导出 ${res.count} 条 ${fmt.toUpperCase()} 轨迹`)
    } catch (e: any) {
      toast.error("导出失败: " + e.message)
    }
  }

  const tabs: Array<{ id: WorkspaceViewMode; label: string }> = [
    { id: "3d", label: "3D 视口" },
    { id: "plan", label: "2D 平面" },
    { id: "prof", label: "纵断面" },
    { id: "compare", label: "纠偏对比" },
    { id: "trace", label: "证据轨迹" },
    { id: "review", label: "复核与导出" },
  ]

  const delivered = deliveryStatus === "completed" || deliveryStatus === "partial"
  const reviewBadgeText = delivered
    ? "已交付"
    : isExecutable && isConfirmed
    ? "已确认"
    : isExecutable
    ? "待确认"
    : problemCount
  const reviewBadgeTone = (active: boolean) =>
    active
      ? "bg-white/20 text-white"
      : delivered || (isExecutable && isConfirmed)
      ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
      : isExecutable
      ? "bg-amber-500/15 text-amber-700 dark:text-amber-300"
      : problemCount > 0
      ? "bg-rose-500/15 text-rose-600 dark:text-rose-400"
      : "bg-muted text-muted-foreground"

  const capsuleBase = "rounded-full border border-border bg-background shadow-sm"

  return (
    <>
      <div className="pointer-events-none fixed top-3 inset-x-3 z-40 flex items-center justify-between gap-2">
        {/* TOP-LEFT FLOATING CAPSULE (Brand + Session Popover + Mode + Discipline) */}
        <div className="relative flex items-center shrink-0 min-w-0">
          <div className={`pointer-events-auto flex items-center gap-1 px-2 py-1 text-xs ${capsuleBase}`}>
            <span className="font-bold tracking-tight pl-1 pr-1 select-none hidden md:inline">
              openBIM<span className="text-primary">Agent</span>
            </span>
            <span className="font-bold tracking-tight pl-1 select-none md:hidden">BIM</span>
            <button
              type="button"
              aria-label="新建任务"
              onClick={() => { setSessionMenuOpen(false); onNewChat() }}
              title="新建 Harness 工程任务 (Ctrl+K)"
              className="flex items-center gap-1 px-2 py-1 rounded-full text-primary hover:bg-primary/10 font-medium transition-colors cursor-pointer"
            >
              <Plus className="h-3.5 w-3.5" />
              <span className="hidden 2xl:inline">新建任务</span>
            </button>
            <span className="h-3.5 w-px bg-border" />
            <button
              type="button"
              onClick={() => setSessionMenuOpen((v) => !v)}
              className="flex items-center gap-1 px-2 py-0.5 rounded-full hover:bg-muted font-medium max-w-[110px] xl:max-w-[150px] transition-colors"
              title="切换工作区 / 会话列表"
            >
              <span className="truncate">{activeSessionTitle || "选择会话"}</span>
              <ChevronDown className="h-3 w-3 shrink-0 text-muted-foreground" />
            </button>

            <span className="h-3.5 w-px bg-border hidden sm:block" />

            {/* 工具集预设（全局工具挂载范围，非权限） */}
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button
                  type="button"
                  className="hidden sm:flex items-center gap-1 px-2 py-0.5 rounded-full bg-muted/80 text-muted-foreground hover:text-foreground hover:bg-muted text-[11px] font-medium transition-colors"
                  title="切换 Agent 工具集预设（控制模型可用工具范围，非审批权限）"
                >
                  <activeModeDef.icon className="h-3 w-3" />
                  <span>工具集 · {activeModeDef.label}</span>
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start" className="w-56 p-1 text-xs">
                {TOOLSET_MODES.map((m) => (
                  <DropdownMenuItem
                    key={m.id}
                    onClick={() => {
                      const prevPreset = toolsetPreset
                      setToolsetPreset(m.id)
                      api.setToolset(m.id)
                        .then(() => {
                          emit("wb-toolset-change", { preset: m.id })
                          toast.success(`已切换工具集预设：${m.label}`)
                        })
                        .catch((err: any) => {
                          setToolsetPreset(prevPreset)
                          toast.error(`切换工具集失败: ${err?.message || "未知错误"}`)
                        })
                    }}
                    className="gap-2 cursor-pointer"
                  >
                    <m.icon className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                    <div>
                      <div className="font-medium">{m.label}</div>
                      <div className="text-[10px] text-muted-foreground">{m.desc}</div>
                    </div>
                  </DropdownMenuItem>
                ))}
                <div className="px-2 py-1 text-[10px] text-muted-foreground border-t border-border/60 mt-1">
                  工具集为全局设置，对所有会话生效；只读/审批权限由会话的权限模式单独控制。
                </div>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>

          {/* FLOATING WORKSPACE & SESSION DROPDOWN POPOVER (absolute so top chrome never shifts) */}
          {sessionMenuOpen && (
            <>
              <div className="pointer-events-auto fixed inset-0 z-20" onClick={() => setSessionMenuOpen(false)} />
              <div className="pointer-events-auto absolute top-full left-0 mt-2 z-30 max-h-[min(520px,calc(100vh-260px))] w-[300px] rounded-2xl border border-border/80 bg-background/95 backdrop-blur-md shadow-xl overflow-hidden flex flex-col">
                <Sidebar
                  currentSessionId={currentSessionId}
                  onSelectSession={handlePickSession}
                  onOpenSettings={(tab) => { setSessionMenuOpen(false); onOpenSettings(tab) }}
                  onOpenNewTask={() => { setSessionMenuOpen(false); onNewChat() }}
                  onNewChat={(param) => { setSessionMenuOpen(false); onNewChat(param) }}
                  refreshTrigger={refreshTrigger}
                  width={300}
                  runningSessionId={runningSessionId}
                />
              </div>
            </>
          )}
        </div>

        {/* TOP-CENTER FLOATING CAPSULE (6 View Tabs, shown on xl+ to avoid collision at 1024-1279px) */}
        <div className={`pointer-events-auto hidden xl:flex items-center p-1 gap-0.5 text-xs shrink-0 whitespace-nowrap ${capsuleBase}`}>
          {tabs.map((tab) => {
            const active = !chatFocusMode && viewMode === tab.id
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => {
                  if (chatFocusMode) onToggleChatFocus()
                  onViewModeChange(tab.id)
                }}
                title={tab.id === "compare" ? (snapshotCount >= 2 ? `对比本会话 ${snapshotCount} 个版本快照` : "本会话暂无可对比的两个版本") : undefined}
                className={`px-2 xl:px-2.5 py-1 rounded-full font-medium transition-colors flex items-center gap-1 ${
                  active
                    ? "bg-primary text-primary-foreground shadow-sm"
                    : "text-muted-foreground hover:text-foreground hover:bg-muted/60"
                }`}
              >
                {tab.id === "compare" && <GitCompareArrows className="h-3 w-3" />}
                <span>{tab.label}</span>
                {tab.id === "compare" && snapshotCount > 0 && (
                  <span
                    className={`px-1.5 py-0.5 rounded-full text-[10px] leading-none font-mono tabular-nums ${
                      active ? "bg-white/20 text-white" : "bg-muted text-muted-foreground"
                    }`}
                  >
                    {snapshotCount}
                  </span>
                )}
                {tab.id === "review" && (
                  <span
                    className={`px-1.5 py-0.5 rounded-full text-[10px] leading-none font-mono tabular-nums ${reviewBadgeTone(active)}`}
                  >
                    {reviewBadgeText}
                  </span>
                )}
              </button>
            )
          })}
        </div>

        {/* TOP-RIGHT FLOATING CAPSULES (Auto-Refine + 导出与审计 + Theme + 对话卡 + Settings) */}
        <div className="pointer-events-auto flex items-center gap-1.5 text-xs shrink-0 whitespace-nowrap">
          {onAutoRefine && currentSessionId && (
            <button
              type="button"
              disabled={autoRefining}
              onClick={onAutoRefine}
              className={`px-2.5 xl:px-3 py-1.5 font-medium flex items-center gap-1.5 transition-colors hover:bg-primary/10 text-primary disabled:opacity-50 ${capsuleBase}`}
              title="运行后端 /auto-refine（多轮 CEGIS 拓扑自愈 + VLM 闭环）"
            >
              {autoRefining ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
              <span className="hidden sm:inline">{autoRefining ? "自愈中..." : "CEGIS 自愈"}</span>
            </button>
          )}

          <div className={`flex items-center px-1.5 py-1 gap-0.5 ${capsuleBase}`}>
            {agentRunning && (
              <span
                className="hidden xl:flex items-center gap-1 px-2 py-0.5 rounded-full bg-sky-500/10 text-sky-600 dark:text-sky-400 text-[10px] font-medium"
                title={currentModel ? `正在运行 · ${currentModel}` : "智能体运行中"}
              >
                <Loader2 className="h-3 w-3 animate-spin" />
                <span>运行中</span>
              </span>
            )}
            {pendingApprovals > 0 && (
              <button
                type="button"
                onClick={() => { if (!showRightChat) onToggleRightChat() }}
                className="flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-700 dark:text-amber-300 text-[10px] font-semibold"
                title={`有 ${pendingApprovals} 项待人工审批，点击打开对话面板处理`}
              >
                <AlertTriangle className="h-3 w-3" />
                <span>待审批 {pendingApprovals}</span>
              </button>
            )}
            {pendingQuestions > 0 && (
              <button
                type="button"
                onClick={() => { if (!showRightChat) onToggleRightChat() }}
                className="flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-700 dark:text-amber-300 text-[10px] font-semibold"
                title={`模型有 ${pendingQuestions} 个问题等待你回答，点击打开对话面板回答`}
              >
                <MessageSquare className="h-3 w-3" />
                <span>待回答 {pendingQuestions}</span>
              </button>
            )}
            {contextWindow > 0 && usedTokens > 0 && (
              <button
                type="button"
                onClick={() => emit("wb-command", "/compact")}
                className="hidden xl:flex items-center gap-1 px-2 py-0.5 rounded-full hover:bg-muted text-[10px] font-mono text-muted-foreground"
                title={`上下文占用 ${usedTokens}/${contextWindow}${currentModel ? ` · 模型 ${currentModel}` : ""}（点击压缩上下文）`}
              >
                <span>{Math.round(ctxRatio * 100)}%</span>
              </button>
            )}

            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button type="button" className="p-1.5 rounded-full text-muted-foreground hover:text-foreground hover:bg-muted" title="导出工件与审计日志">
                  <Download className="h-3.5 w-3.5" />
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-56 text-xs">
                <DropdownMenuItem onClick={() => onRequestExport("vectorworks")} className="cursor-pointer">
                  <Layers className="h-3.5 w-3.5 mr-2 text-sky-500" />
                  <div>
                    <div>Vectorworks / IFC4X3 交付</div>
                    <div className="text-[10px] text-muted-foreground">打开复核台并进入 Vectorworks 导出确认</div>
                  </div>
                </DropdownMenuItem>
                <DropdownMenuItem onClick={() => onRequestExport("blender")} className="cursor-pointer">
                  <Boxes className="h-3.5 w-3.5 mr-2 text-amber-500" />
                  <div>
                    <div>Blender 真机导出</div>
                    <div className="text-[10px] text-muted-foreground">打开复核台并进入 Blender 导出确认</div>
                  </div>
                </DropdownMenuItem>
                <DropdownMenuItem onClick={() => handleExportTraining("sft")} className="cursor-pointer">
                  <FileText className="h-3.5 w-3.5 mr-2 text-emerald-500" />
                  导出 SFT 微调轨迹
                </DropdownMenuItem>
                <DropdownMenuItem onClick={() => handleExportTraining("dpo")} className="cursor-pointer">
                  <FileText className="h-3.5 w-3.5 mr-2 text-violet-500" />
                  导出 DPO 偏好对
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem onClick={onOpenAudit} className="cursor-pointer">
                  <FileText className="h-3.5 w-3.5 mr-2 text-muted-foreground" />
                  审计日志
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>

            <button type="button" onClick={onToggleTheme} className="p-1.5 rounded-full text-muted-foreground hover:text-foreground hover:bg-muted" title="切换浅色/深色主题">
              {isDark ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
            </button>

            <button
              type="button"
              onClick={onToggleRightChat}
              aria-label={showRightChat ? "收起对话卡片" : "展开对话卡片"}
              aria-pressed={showRightChat}
              className={`relative p-1.5 rounded-full transition-colors ${showRightChat ? "bg-primary/10 text-primary" : "text-muted-foreground hover:text-foreground hover:bg-muted"}`}
              title={showRightChat ? "收起对话卡片" : "展开对话卡片"}
            >
              <PanelRight className="h-3.5 w-3.5" />
              {!showRightChat && (agentRunning || pendingApprovals > 0) && (
                <span className={`absolute top-0.5 right-0.5 h-2 w-2 rounded-full ${pendingApprovals > 0 ? "bg-amber-500" : "bg-sky-500"}`} />
              )}
            </button>

            <button type="button" onClick={() => onOpenSettings("models")} className="p-1.5 rounded-full text-muted-foreground hover:text-foreground hover:bg-muted" title={currentModel ? `系统设置 · 当前模型 ${currentModel} (Ctrl+,)` : "系统设置 (Ctrl+,)"}>
              <Settings className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>

      {/* MOBILE / NARROW / MEDIUM VIEWPORT COMPACT TAB STRIP (<1280px 防顶栏挤压重叠) */}
      {!chatFocusMode && (
        <div
          className={`fixed top-14 left-3 z-20 flex xl:hidden items-center p-1 gap-0.5 text-[11px] overflow-x-auto w-[calc(100vw-24px)] max-w-[calc(100vw-24px)] ${capsuleBase}`}
          style={{ scrollbarWidth: "none" }}
        >
          {tabs.map((tab) => {
            const active = viewMode === tab.id
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => onViewModeChange(tab.id)}
                className={`shrink-0 px-2.5 py-1 rounded-full font-medium whitespace-nowrap flex items-center gap-1 ${
                  active ? "bg-primary text-primary-foreground" : "text-muted-foreground"
                }`}
              >
                <span>{tab.label}</span>
                {tab.id === "review" && (
                  <span
                    className={`px-1 py-0.5 rounded-full text-[9px] leading-none font-mono tabular-nums ${reviewBadgeTone(active)}`}
                  >
                    {reviewBadgeText}
                  </span>
                )}
              </button>
            )
          })}
        </div>
      )}
    </>
  )
}
