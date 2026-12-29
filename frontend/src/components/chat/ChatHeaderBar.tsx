import React from "react"
import {
  Bot,
  Check,
  FileCode,
  FileText,
  Maximize2,
  Minimize2,
  PanelRightClose,
  RotateCcw,
  Settings,
  StopCircle,
} from "lucide-react"
import { Badge } from "@/components/ui/badge"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import type { LocalPermissionMode } from "@/services/api"
import type { ReasoningLevel } from "./ModelPicker"

export type ChatViewDensity = "engineering" | "audit" | "dev"

export interface ChatHeaderBarProps {
  sessionId?: string | null
  sessionTitle: string
  playbook?: string | null
  floatingMode: boolean
  viewDensity: ChatViewDensity
  onViewDensityChange: (density: ChatViewDensity) => void
  runActive: boolean
  stopping: boolean
  onInterruptRun: () => void
  onStopRun: () => void
  showIR: boolean
  onOpenIR: () => void
  settingsOpen: boolean
  onSettingsOpenChange: (open: boolean) => void
  permissionMode: LocalPermissionMode
  permissionOptions: Array<{ id: LocalPermissionMode; label: string; desc: string }>
  onPermissionModeChange: (mode: LocalPermissionMode) => void
  effort: ReasoningLevel
  effortOptions: Array<{ id: ReasoningLevel; label: string }>
  onEffortChange: (effort: ReasoningLevel) => void
  toolsetPreset: string
  toolsetOptions: Array<{ id: "minimal" | "modeling" | "full"; label: string; desc: string }>
  onToolsetChange: (preset: "minimal" | "modeling" | "full") => void
  onExportSession: (format: "md" | "jsonl") => void
  onOpenSettings?: (tab?: string) => void
  isExpanded?: boolean
  onToggleExpand?: () => void
  onCollapseChat?: () => void
}

const DENSITY_TABS: ReadonlyArray<{ id: ChatViewDensity; label: string }> = [
  { id: "engineering", label: "工程" },
  { id: "audit", label: "审计" },
  { id: "dev", label: "开发" },
]

export const ChatHeaderBar: React.FC<ChatHeaderBarProps> = ({
  sessionTitle,
  playbook,
  floatingMode,
  viewDensity,
  onViewDensityChange,
  runActive,
  stopping,
  onInterruptRun,
  onStopRun,
  showIR,
  onOpenIR,
  settingsOpen,
  onSettingsOpenChange,
  permissionMode,
  permissionOptions,
  onPermissionModeChange,
  effort,
  effortOptions,
  onEffortChange,
  toolsetPreset,
  toolsetOptions,
  onToolsetChange,
  onExportSession,
  onOpenSettings,
  isExpanded,
  onToggleExpand,
  onCollapseChat,
}) => {
  return (
    <div className="h-11 border-b border-border/70 px-3 flex items-center justify-between gap-1.5 shrink-0 bg-background/60 backdrop-blur-md overflow-hidden">
      <div className="flex items-center space-x-1.5 min-w-0 flex-1">
        <Bot className="h-4 w-4 text-primary shrink-0" />
        <span className="text-xs font-semibold truncate text-foreground">{sessionTitle}</span>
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
        {DENSITY_TABS.map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={viewDensity === tab.id}
            onClick={() => onViewDensityChange(tab.id)}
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
              onClick={onInterruptRun}
              disabled={stopping}
              className="px-2 py-1 rounded text-[11px] font-medium text-amber-600 dark:text-amber-400 border border-amber-500/40 hover:bg-amber-500/10 transition-colors flex items-center gap-1"
              title="优雅打断当前任务并保留检查点，支持随时续跑"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              打断
            </button>
            <button
              onClick={onStopRun}
              disabled={stopping}
              className="px-2 py-1 rounded text-[11px] font-medium text-rose-500 border border-rose-500/40 hover:bg-rose-500/10 transition-colors flex items-center gap-1"
              title="停止当前运行（在下一个审批门处安全中止）"
            >
              <StopCircle className="h-3.5 w-3.5" />
              {stopping ? "停止中" : "停止"}
            </button>
          </>
        )}

        {!showIR && (
          <button
            onClick={onOpenIR}
            className="px-2 py-1 rounded-lg text-[11px] font-mono text-muted-foreground hover:text-foreground hover:bg-muted/70 border border-border/60 transition-colors flex items-center gap-1"
            title="查看 CompiledUtilityIR 规范数据"
          >
            <FileCode className="h-3.5 w-3.5 text-primary" />
            <span>IR</span>
          </button>
        )}

        <DropdownMenu open={settingsOpen} onOpenChange={onSettingsOpenChange}>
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
              {permissionOptions.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  title={item.desc}
                  onClick={() => {
                    onPermissionModeChange(item.id)
                    onSettingsOpenChange(false)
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
              {effortOptions.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => {
                    onEffortChange(item.id)
                    onSettingsOpenChange(false)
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
            {toolsetOptions.map((item) => (
              <DropdownMenuItem
                key={item.id}
                onClick={() => onToolsetChange(item.id)}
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
            <DropdownMenuItem onClick={() => onExportSession("md")} className="cursor-pointer">
              <FileText className="h-3.5 w-3.5 mr-2 text-primary" />
              导出 Markdown 纪要
            </DropdownMenuItem>
            <DropdownMenuItem onClick={() => onExportSession("jsonl")} className="cursor-pointer">
              <FileCode className="h-3.5 w-3.5 mr-2 text-primary" />
              导出 JSONL 原始事件流
            </DropdownMenuItem>

            <DropdownMenuSeparator />
            <div className="px-2 py-1.5 text-[10px] leading-relaxed text-muted-foreground">
              卡片宽度：拖拽卡片左边缘调整，双击复位。
            </div>
            <DropdownMenuItem onClick={() => onOpenSettings?.("toolset")} className="cursor-pointer">
              <Settings className="h-3.5 w-3.5 mr-2 text-muted-foreground" />
              更多设置（执行模式与权限）...
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>

        {onToggleExpand && (
          <button
            onClick={onToggleExpand}
            className="p-1.5 rounded-lg text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
            title={isExpanded ? "收起为分屏视口" : "展开为全宽对话工坊"}
          >
            {isExpanded ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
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
  )
}
