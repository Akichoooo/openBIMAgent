import React, { useState } from "react"
import { Sparkles, ArrowUp, PanelRightOpen, ShieldAlert, Crosshair, X, Calculator, Waves } from "lucide-react"

interface FloatingPromptPillProps {
  selectedObjectId?: string | null
  onClearSelection?: () => void
  pendingCount?: number
  running?: boolean
  modelLabel?: string
  onSubmitPrompt: (text: string) => void
  onOpenDrawer: () => void
  onQuickOptimize?: () => void
  onQuickHydraulic?: () => void
  busyAction?: boolean
}

/**
 * 无限画布底栏悬浮命令胶囊（模仿 Google Stitch 底部生成条 + Figma UI3 悬浮工具岛）。
 * 当右侧 Copilot 抽屉收起时常驻画布底部居中，不遮挡 3D/2D 视图且随时可发指令、带出选中构件上下文与门禁提醒。
 */
export const FloatingPromptPill: React.FC<FloatingPromptPillProps> = ({
  selectedObjectId,
  onClearSelection,
  pendingCount = 0,
  running = false,
  modelLabel,
  onSubmitPrompt,
  onOpenDrawer,
  onQuickOptimize,
  onQuickHydraulic,
  busyAction = false,
}) => {
  const [draft, setDraft] = useState("")

  const handleSend = () => {
    const trimmed = draft.trim()
    if (!trimmed) {
      onOpenDrawer()
      return
    }
    const prefix = selectedObjectId ? `[针对画布选中构件 @${selectedObjectId}] ` : ""
    onSubmitPrompt(prefix + trimmed)
    setDraft("")
    onOpenDrawer()
  }

  return (
    <div
      data-testid="floating-prompt-pill"
      className="fixed bottom-4 left-1/2 -translate-x-1/2 z-20 w-[min(640px,calc(100vw-32px))] transition-all duration-200"
    >
      <div className="onyx-composer">
        <div className="onyx-composer-card px-3 py-2 flex flex-col gap-1.5">
          {(selectedObjectId || pendingCount > 0) && (
            <div className="flex items-center gap-1.5 flex-wrap text-[10px]">
              {selectedObjectId && (
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-primary/10 text-primary border border-primary/25 font-mono">
                  <Crosshair className="h-2.5 w-2.5" />
                  @{selectedObjectId}
                  {onClearSelection && (
                    <button
                      type="button"
                      onClick={onClearSelection}
                      className="hover:text-foreground ml-0.5 cursor-pointer"
                      aria-label="移除选中构件上下文"
                    >
                      <X className="h-2.5 w-2.5" />
                    </button>
                  )}
                </span>
              )}
              {pendingCount > 0 && (
                <button
                  type="button"
                  onClick={onOpenDrawer}
                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-700 dark:text-amber-300 border border-amber-500/30 font-medium hover:bg-amber-500/25 transition-colors cursor-pointer"
                >
                  <ShieldAlert className="h-2.5 w-2.5" />
                  {pendingCount} 项门禁/审批待处理
                </button>
              )}
            </div>
          )}

          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-primary shrink-0" />
            <input
              type="text"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault()
                  handleSend()
                }
              }}
              placeholder={
                selectedObjectId
                  ? `对 @${selectedObjectId} 下达工程指令（如：加深避开障碍物、锁定管底标高）...`
                  : "向 openBIMAgent 描述管网需求、纠偏或校验任务..."
              }
              className="flex-1 bg-transparent text-xs text-foreground placeholder:text-muted-foreground/75 focus:outline-none min-w-0 py-1"
            />

            <div className="flex items-center gap-1 shrink-0">
              {onQuickOptimize && (
                <button
                  type="button"
                  disabled={busyAction}
                  onClick={onQuickOptimize}
                  title="HiGHS MILP 全局高程/坡度/跌水联合优化"
                  className="hidden sm:inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-border/70 bg-muted/40 hover:bg-muted text-[10px] font-medium text-foreground transition-colors cursor-pointer disabled:opacity-50"
                >
                  <Calculator className="h-3 w-3 text-primary" />
                  全局求解
                </button>
              )}
              {onQuickHydraulic && (
                <button
                  type="button"
                  disabled={busyAction}
                  onClick={onQuickHydraulic}
                  title="多管径动态波 / 回水水力校核（GB 50014 表 5.2.4）"
                  className="hidden sm:inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-border/70 bg-muted/40 hover:bg-muted text-[10px] font-medium text-foreground transition-colors cursor-pointer disabled:opacity-50"
                >
                  <Waves className="h-3 w-3 text-sky-500" />
                  水力
                </button>
              )}
              {modelLabel && (
                <span className="hidden md:inline-block text-[10px] font-mono text-muted-foreground px-1.5 max-w-[110px] truncate">
                  {modelLabel}
                </span>
              )}
              <button
                type="button"
                onClick={onOpenDrawer}
                title="展开右侧 Copilot 对话面板"
                className="p-1.5 rounded-lg text-muted-foreground hover:text-foreground hover:bg-muted transition-colors cursor-pointer"
                aria-label="展开对话面板"
              >
                <PanelRightOpen className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                onClick={handleSend}
                disabled={running && !draft.trim()}
                title="发送指令"
                aria-label="发送指令"
                className="h-7 w-7 rounded-full bg-primary text-primary-foreground flex items-center justify-center hover:opacity-90 transition-opacity cursor-pointer disabled:opacity-50"
              >
                <ArrowUp className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
