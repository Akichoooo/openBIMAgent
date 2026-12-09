import React, { useEffect, useState } from "react"
import { api } from "@/services/api"
import { Sidebar } from "./Sidebar"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import {
  ChevronDown,
  Compass,
  Hammer,
  MessageSquare,
  ShieldCheck,
  Grid,
  ArrowUpDown,
  RotateCw,
  Target,
  Tag,
  Download,
  FileText,
  Sun,
  Moon,
  Settings,
  PanelRight,
  Layers,
  Boxes,
  Sparkles,
  Maximize2,
  Minimize2,
  Loader2,
  AlertTriangle,
} from "lucide-react"
import { toast } from "sonner"

export type WorkspaceViewMode = "3d" | "plan" | "prof" | "trace" | "review"

const DISCIPLINE_MAP: Record<string, { label: string; code: string }> = {
  municipal_utility: { label: "市政给排水", code: "GB 50289" },
  residential_building: { label: "住宅洋房", code: "GB 50016" },
  industrial_steel: { label: "工业钢结构", code: "GB 50017" },
  district_planning: { label: "园区规划", code: "GB 50180" },
}

export interface FloatingTopChromeProps {
  currentSessionId: string | null
  activeSessionTitle: string
  currentPlaybook?: string | null
  currentMode?: string | null
  onSelectSession: (sid: string) => void
  onNewChat: (param?: any) => void
  refreshTrigger: number
  runningSessionId?: string | null
  onDisciplineChange: (playbook: string) => void
  onModeChange: (mode: string) => void
  viewMode: WorkspaceViewMode
  onViewModeChange: (mode: WorkspaceViewMode) => void
  problemCount: number
  isExecutable: boolean
  isDark: boolean
  onToggleTheme: () => void
  onOpenSettings: (tab?: string) => void
  onOpenAudit: () => void
  showRightChat: boolean
  onToggleRightChat: () => void
  chatFocusMode: boolean
  onToggleChatFocus: () => void
  usedTokens: number
  contextWindow: number
  // Viewport controls (3D/Plan/Prof)
  gridEnabled: boolean
  onToggleGrid: () => void
  exagEnabled: boolean
  onToggleExag: () => void
  spinEnabled: boolean
  onToggleSpin: () => void
  onResetCamera: () => void
  compactLabels: boolean
  onToggleCompactLabels: () => void
  isFullscreen?: boolean
  onToggleFullscreen?: () => void
  onAutoRefine?: () => void
  autoRefining?: boolean
  agentRunning?: boolean
  pendingApprovals?: number
  currentModel?: string
}

export const FloatingTopChrome: React.FC<FloatingTopChromeProps> = ({
  currentSessionId,
  activeSessionTitle,
  currentPlaybook,
  currentMode,
  onSelectSession,
  onNewChat,
  refreshTrigger,
  runningSessionId,
  onDisciplineChange,
  onModeChange,
  viewMode,
  onViewModeChange,
  problemCount,
  isExecutable,
  isDark,
  onToggleTheme,
  onOpenSettings,
  onOpenAudit,
  showRightChat,
  onToggleRightChat,
  chatFocusMode,
  onToggleChatFocus,
  usedTokens,
  contextWindow,
  gridEnabled,
  onToggleGrid,
  exagEnabled,
  onToggleExag,
  spinEnabled,
  onToggleSpin,
  onResetCamera,
  compactLabels,
  onToggleCompactLabels,
  isFullscreen = false,
  onToggleFullscreen,
  onAutoRefine,
  autoRefining = false,
  agentRunning = false,
  pendingApprovals = 0,
  currentModel = "",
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
    window.addEventListener("wb-toolset-change", refreshToolset)
    return () => window.removeEventListener("wb-toolset-change", refreshToolset)
  }, [])

  // Close session popover when selecting a session
  const handlePickSession = (sid: string) => {
    setSessionMenuOpen(false)
    onSelectSession(sid)
  }

  const activeMode = currentMode || toolsetPreset || "full"
  const currentDiscipline = (currentPlaybook && DISCIPLINE_MAP[currentPlaybook]) || DISCIPLINE_MAP.municipal_utility
  const ctxRatio = contextWindow > 0 ? usedTokens / contextWindow : 0
  const isSpatialView = viewMode === "3d" || viewMode === "plan" || viewMode === "prof"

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
    { id: "trace", label: "证据轨迹" },
    { id: "review", label: "复核与导出" },
  ]

  const capsuleBase = "rounded-full border border-border/80 bg-background/95 backdrop-blur-md shadow-sm"

  return (
    <>
      <div className="pointer-events-none fixed top-3 inset-x-3 z-40 flex items-center justify-between gap-2">
        {/* TOP-LEFT FLOATING CAPSULE (Brand + Session Popover + Mode + Discipline) */}
        <div className="relative flex items-center shrink-0 min-w-0">
          <div className={`pointer-events-auto flex items-center gap-1 px-2 py-1 text-xs ${capsuleBase}`}>
            <span className="font-bold tracking-tight pl-1 pr-1 select-none hidden xl:inline">openBIMAgent</span>
            <span className="font-bold tracking-tight pl-1 pr-1 select-none xl:hidden">openBIM</span>
            <span className="h-3.5 w-px bg-border" />
            <button
              type="button"
              onClick={() => setSessionMenuOpen((v) => !v)}
              className="flex items-center gap-1 px-2 py-0.5 rounded-full hover:bg-muted font-medium max-w-[110px] xl:max-w-[150px] transition-colors"
              title="切换工作区 / 会话列表 (⌘K 新建)"
            >
              <span className="truncate">{activeSessionTitle || "未选择会话"}</span>
              <ChevronDown className="h-3 w-3 shrink-0 text-muted-foreground" />
            </button>

            <span className="h-3.5 w-px bg-border hidden sm:block" />

            {/* Mode Selector */}
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button
                  type="button"
                  className="hidden sm:flex items-center gap-1 px-2 py-0.5 rounded-full bg-primary/10 text-primary text-[11px] font-medium hover:bg-primary/15 transition-colors"
                  title="切换工作交互模式"
                >
                  {activeMode === "minimal" ? (
                    <>
                      <MessageSquare className="h-3 w-3" />
                      <span>Ask 答疑</span>
                    </>
                  ) : activeMode === "modeling" ? (
                    <>
                      <Compass className="h-3 w-3" />
                      <span>Plan 规划</span>
                    </>
                  ) : (
                    <>
                      <Hammer className="h-3 w-3" />
                      <span>Build 建模</span>
                    </>
                  )}
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start" className="w-52 p-1 text-xs">
                {[
                  { id: "minimal", label: "Ask 方案答疑", desc: "只读分析、查规范与审图", icon: MessageSquare },
                  { id: "modeling", label: "Plan 规划与追问", desc: "方案推演、主动追问缺项", icon: Compass },
                  { id: "full", label: "Build 直接建模", desc: "放样推演、碰撞自愈与导出", icon: Hammer },
                ].map((m) => (
                  <DropdownMenuItem
                    key={m.id}
                    onClick={() => {
                      const prevPreset = toolsetPreset
                      setToolsetPreset(m.id)
                      onModeChange(m.id)
                      api.setToolset(m.id as any)
                        .then(() => {
                          window.dispatchEvent(new CustomEvent("wb-toolset-change", { detail: { preset: m.id } }))
                          toast.success(`已切换模式：${m.label}`)
                        })
                        .catch((err: any) => {
                          setToolsetPreset(prevPreset)
                          toast.error(`切换模式失败: ${err?.message || "未知错误"}`)
                        })
                    }}
                    className="gap-2 cursor-pointer"
                  >
                    <m.icon className="h-3.5 w-3.5 text-primary shrink-0" />
                    <div>
                      <div className="font-medium">{m.label}</div>
                      <div className="text-[10px] text-muted-foreground">{m.desc}</div>
                    </div>
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>

            {/* Discipline Selector */}
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button
                  type="button"
                  className="hidden md:flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] text-sky-600 dark:text-sky-400 hover:bg-muted transition-colors"
                  title="切换工程专业与国标规范"
                >
                  <ShieldCheck className="h-3 w-3" />
                  <span>{currentDiscipline.label}</span>
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start" className="w-56 p-1 text-xs">
                {Object.entries(DISCIPLINE_MAP).map(([key, disc]) => {
                  const isActiveDisc = (currentPlaybook || "municipal_utility") === key
                  return (
                    <DropdownMenuItem
                      key={key}
                      onClick={() => {
                        onDisciplineChange(key)
                        window.dispatchEvent(new CustomEvent("wb-discipline-change", { detail: { playbook: key } }))
                        toast.success(`已切换专业领域：${disc.label}`)
                      }}
                      className="cursor-pointer justify-between"
                    >
                      <span className={isActiveDisc ? "font-semibold text-primary" : ""}>{disc.label}</span>
                      <span className="font-mono text-[10px] text-muted-foreground">
                        {isActiveDisc ? `${disc.code} · 当前` : disc.code}
                      </span>
                    </DropdownMenuItem>
                  )
                })}
              </DropdownMenuContent>
            </DropdownMenu>
          </div>

          {/* FLOATING WORKSPACE & SESSION DROPDOWN POPOVER (absolute so top chrome never shifts) */}
          {sessionMenuOpen && (
            <>
              <div className="pointer-events-auto fixed inset-0 z-20" onClick={() => setSessionMenuOpen(false)} />
              <div className="pointer-events-auto absolute top-full left-0 mt-2 z-30 h-[min(560px,calc(100vh-80px))] w-[300px] rounded-2xl border border-border/80 bg-background/95 backdrop-blur-md shadow-xl overflow-hidden flex flex-col">
                <Sidebar
                  currentSessionId={currentSessionId}
                  onSelectSession={handlePickSession}
                  onOpenSettings={(tab) => { setSessionMenuOpen(false); onOpenSettings(tab) }}
                  onOpenNewTask={() => { setSessionMenuOpen(false); onNewChat() }}
                  onNewChat={(param) => { setSessionMenuOpen(false); onNewChat(param) }}
                  refreshTrigger={refreshTrigger}
                  isDark={isDark}
                  onToggleTheme={onToggleTheme}
                  width={300}
                  runningSessionId={runningSessionId}
                />
              </div>
            </>
          )}
        </div>

        {/* TOP-CENTER FLOATING CAPSULE (5 View Tabs including Review & Export) */}
        <div className={`pointer-events-auto hidden lg:flex items-center p-1 gap-0.5 text-xs shrink-0 whitespace-nowrap ${capsuleBase}`}>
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
                className={`px-2 xl:px-2.5 py-1 rounded-full font-medium transition-colors flex items-center gap-1 ${
                  active
                    ? "bg-primary text-primary-foreground shadow-sm"
                    : "text-muted-foreground hover:text-foreground hover:bg-muted/60"
                }`}
              >
                <span>{tab.label}</span>
                {tab.id === "review" && (
                  <span
                    className={`px-1.5 py-0.5 rounded-full text-[10px] leading-none font-mono tabular-nums ${
                      active
                        ? "bg-white/20 text-white"
                        : isExecutable
                        ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                        : problemCount > 0
                        ? "bg-rose-500/15 text-rose-600 dark:text-rose-400"
                        : "bg-muted text-muted-foreground"
                    }`}
                  >
                    {isExecutable ? "PASS" : problemCount}
                  </span>
                )}
              </button>
            )
          })}
        </div>

        {/* TOP-RIGHT FLOATING CAPSULES (Viewport tools + Auto-Refine + Export + Theme + Settings) */}
        <div className="pointer-events-auto flex items-center gap-1.5 text-xs shrink-0 whitespace-nowrap">
          {isSpatialView && !chatFocusMode && (
            <div className={`hidden lg:flex items-center px-1.5 py-1 gap-0.5 ${capsuleBase}`}>
              <button
                type="button"
                onClick={onToggleGrid}
                className={`px-1.5 2xl:px-2 py-0.5 rounded-full transition-colors flex items-center gap-1 ${
                  gridEnabled ? "bg-primary/10 text-primary" : "text-muted-foreground hover:text-foreground"
                }`}
                title="切换参考网格"
                aria-label="切换参考网格"
                aria-pressed={gridEnabled}
              >
                <Grid className="h-3.5 w-3.5" />
                <span className="hidden 2xl:inline">网格</span>
              </button>
              {viewMode !== "plan" && (
                <button
                  type="button"
                  onClick={onToggleExag}
                  className={`px-1.5 2xl:px-2 py-0.5 rounded-full transition-colors flex items-center gap-1 tabular-nums ${
                    exagEnabled ? "bg-primary/10 text-primary" : "text-muted-foreground hover:text-foreground"
                  }`}
                  title={`切换垂直比例（当前 ×${exagEnabled ? 3 : 1}）`}
                  aria-label="切换垂直比例"
                  aria-pressed={exagEnabled}
                >
                  <ArrowUpDown className="h-3.5 w-3.5" />
                  <span className="hidden 2xl:inline">垂直×{exagEnabled ? 3 : 1}</span>
                </button>
              )}
              {viewMode === "3d" && (
                <button
                  type="button"
                  onClick={onToggleSpin}
                  className={`px-1.5 py-0.5 rounded-full transition-colors ${
                    spinEnabled ? "bg-primary/10 text-primary" : "text-muted-foreground hover:text-foreground"
                  }`}
                  title="自动环绕旋转"
                  aria-label="自动环绕旋转"
                  aria-pressed={spinEnabled}
                >
                  <RotateCw className="h-3.5 w-3.5" />
                </button>
              )}
              <button
                type="button"
                onClick={onToggleCompactLabels}
                className={`px-1.5 2xl:px-2 py-0.5 rounded-full transition-colors flex items-center gap-1 ${
                  !compactLabels ? "bg-primary/10 text-primary" : "text-muted-foreground hover:text-foreground"
                }`}
                title={compactLabels ? "当前为紧凑简标，点击展开全标" : "当前为展开全标，点击切换简标"}
                aria-label="切换简标与全标"
                aria-pressed={!compactLabels}
              >
                <Tag className="h-3.5 w-3.5" />
                <span className="hidden 2xl:inline">{compactLabels ? "简标" : "全标"}</span>
              </button>
              {viewMode === "3d" && (
                <button
                  type="button"
                  onClick={onResetCamera}
                  className="px-1.5 2xl:px-2 py-0.5 rounded-full text-muted-foreground hover:text-foreground transition-colors flex items-center gap-1"
                  title="适配全局几何"
                  aria-label="适配全局几何"
                >
                  <Target className="h-3.5 w-3.5" />
                  <span className="hidden 2xl:inline">适配</span>
                </button>
              )}
              {onToggleFullscreen && (
                <button
                  type="button"
                  onClick={onToggleFullscreen}
                  className="px-1.5 py-0.5 rounded-full text-muted-foreground hover:text-foreground transition-colors"
                  title={isFullscreen ? "退出全屏" : "全屏视口"}
                  aria-label={isFullscreen ? "退出全屏" : "全屏视口"}
                >
                  {isFullscreen ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
                </button>
              )}
            </div>
          )}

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
                className="flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-700 dark:text-amber-300 text-[10px] font-semibold animate-pulse"
                title={`有 ${pendingApprovals} 项待人工审批，点击打开对话面板处理`}
              >
                <AlertTriangle className="h-3 w-3" />
                <span>审批 {pendingApprovals}</span>
              </button>
            )}
            {contextWindow > 0 && usedTokens > 0 && (
              <button
                type="button"
                onClick={() => window.dispatchEvent(new CustomEvent("wb-command", { detail: "/compact" }))}
                className="hidden 2xl:flex items-center gap-1 px-2 py-0.5 rounded-full hover:bg-muted text-[10px] font-mono text-muted-foreground"
                title={`上下文占用 ${usedTokens}/${contextWindow}${currentModel ? ` · 模型 ${currentModel}` : ""}`}
              >
                <span>{Math.round(ctxRatio * 100)}%</span>
              </button>
            )}

            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button type="button" className="p-1.5 rounded-full text-muted-foreground hover:text-foreground hover:bg-muted" title="导出工件与轨迹">
                  <Download className="h-3.5 w-3.5" />
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-48 text-xs">
                <DropdownMenuItem onClick={() => onViewModeChange("review")} className="cursor-pointer">
                  <Layers className="h-3.5 w-3.5 mr-2 text-sky-500" />
                  Vectorworks / IFC4X3 交付
                </DropdownMenuItem>
                <DropdownMenuItem onClick={() => onViewModeChange("review")} className="cursor-pointer">
                  <Boxes className="h-3.5 w-3.5 mr-2 text-amber-500" />
                  Blender 真机导出
                </DropdownMenuItem>
                <DropdownMenuItem onClick={() => handleExportTraining("sft")} className="cursor-pointer">
                  <FileText className="h-3.5 w-3.5 mr-2 text-emerald-500" />
                  导出 SFT 微调轨迹
                </DropdownMenuItem>
                <DropdownMenuItem onClick={() => handleExportTraining("dpo")} className="cursor-pointer">
                  <FileText className="h-3.5 w-3.5 mr-2 text-violet-500" />
                  导出 DPO 偏好对
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>

            <button type="button" onClick={onOpenAudit} className="p-1.5 rounded-full text-muted-foreground hover:text-foreground hover:bg-muted" title="审计日志">
              <FileText className="h-3.5 w-3.5" />
            </button>

            <button type="button" onClick={onToggleTheme} className="p-1.5 rounded-full text-muted-foreground hover:text-foreground hover:bg-muted" title="切换浅色/深色主题">
              {isDark ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
            </button>

            <button
              type="button"
              onClick={onToggleRightChat}
              className={`relative p-1.5 rounded-full transition-colors ${showRightChat ? "bg-primary/10 text-primary" : "text-muted-foreground hover:text-foreground hover:bg-muted"}`}
              title={showRightChat ? "收起对话卡片" : "展开对话卡片"}
            >
              <PanelRight className="h-3.5 w-3.5" />
              {!showRightChat && (agentRunning || pendingApprovals > 0) && (
                <span className={`absolute top-0.5 right-0.5 h-2 w-2 rounded-full ${pendingApprovals > 0 ? "bg-amber-500" : "bg-sky-500"}`} />
              )}
            </button>

            <button type="button" onClick={() => onOpenSettings("appearance")} className="p-1.5 rounded-full text-muted-foreground hover:text-foreground hover:bg-muted" title={currentModel ? `系统设置 · 当前模型 ${currentModel} (⌘,)` : "系统设置 (⌘,)"}>
              <Settings className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>

      {/* MOBILE / NARROW VIEWPORT COMPACT TAB STRIP */}
      {!chatFocusMode && (
        <div className={`fixed top-14 left-3 z-20 flex lg:hidden items-center p-0.5 gap-0.5 text-[11px] overflow-x-auto max-w-[calc(100vw-24px)] ${capsuleBase}`}>
          {tabs.map((tab) => {
            const active = viewMode === tab.id
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => onViewModeChange(tab.id)}
                className={`px-2.5 py-1 rounded-full font-medium whitespace-nowrap flex items-center gap-1 ${
                  active ? "bg-primary text-primary-foreground" : "text-muted-foreground"
                }`}
              >
                <span>{tab.label}</span>
                {tab.id === "review" && (
                  <span
                    className={`px-1 py-0.5 rounded-full text-[9px] leading-none font-mono tabular-nums ${
                      active
                        ? "bg-white/20 text-white"
                        : isExecutable
                        ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                        : problemCount > 0
                        ? "bg-rose-500/15 text-rose-600 dark:text-rose-400"
                        : "bg-muted text-muted-foreground"
                    }`}
                  >
                    {isExecutable ? "PASS" : problemCount}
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
