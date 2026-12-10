import React, { useEffect, useMemo, useRef, useState } from "react"
import type { MunicipalProblemItem } from "@/components/viewport/municipalHelpers"
import { ProblemDetail } from "@/components/viewport/ProblemDetail"
import { BottomTerminalPanel } from "./BottomTerminalPanel"
import { readBool, writeStored } from "@/lib/storage"
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronUp, Crosshair, Maximize2, Minimize2, Wrench } from "lucide-react"

export interface FloatingOutputCardProps {
  events: any[]
  sessionId: string | null
  running?: boolean
  sessionTitle?: string
  problems: MunicipalProblemItem[]
  isExecutable: boolean
  onFocusProblem: (problem: MunicipalProblemItem) => void
  onQuickFixBurial?: (obstacleId: string, burialMethod: "direct_buried" | "conduit") => void
  onOpenReviewTab: () => void
  busyFix?: boolean
}

export const FloatingOutputCard: React.FC<FloatingOutputCardProps> = ({
  events,
  sessionId,
  running = false,
  sessionTitle,
  problems,
  isExecutable,
  onFocusProblem,
  onQuickFixBurial,
  onOpenReviewTab,
  busyFix = false,
}) => {
  // 默认收起成胶囊：问题列表与「复核与导出」页签同源，日常不必常驻占位；展开状态按用户选择记忆
  const [collapsed, setCollapsed] = useState(() => readBool("openbim_output_collapsed", true))
  const [expanded, setExpanded] = useState(false)
  useEffect(() => {
    writeStored("openbim_output_collapsed", String(collapsed))
  }, [collapsed])
  const [selectedTab, setSelectedTab] = useState<"problems" | "terminal" | null>(null)
  const activeTab: "problems" | "terminal" = selectedTab ?? (problems.length > 0 ? "problems" : "terminal")
  // 手动选中页签后不再自动切换是已知痛点：只在「问题数增加」时回到自动页签，
  // 保证新出现的冲突不会被终端页签挡住。
  const prevProblemCount = useRef(problems.length)
  useEffect(() => {
    if (problems.length > prevProblemCount.current) setSelectedTab(null)
    prevProblemCount.current = problems.length
  }, [problems.length])

  const recentOutputs = useMemo(() => {
    const out: { ts: string; tag: string; text: string; tone: "ok" | "warn" | "err" | "muted" }[] = []
    events.slice(-15).forEach((ev) => {
      const ts = String(ev.timestamp || ev.created_at || "").slice(11, 19) || "--:--:--"
      const p = ev.payload || {}
      if (ev.type === "tool_call") {
        out.push({
          ts,
          tag: "TOOL",
          text: `${p.tool || p.name || "?"} → ${p.status || (p.error ? "error" : "ok")}`,
          tone: p.error ? "err" : "ok",
        })
      } else if (ev.type === "custom") {
        const ct = p.customType || p.custom_type || "event"
        if (ct === "approval_requested" || ct === "approval_decided") {
          out.push({ ts, tag: "GATE", text: `${ct} · ${p.operation || p.approval_id || ""}`, tone: "warn" })
        } else if (ct === "artifact_committed") {
          out.push({ ts, tag: "IR", text: `${p.artifact?.relative_path || "artifact committed"}`, tone: "ok" })
        }
      } else if (ev.type === "error") {
        out.push({ ts, tag: "ERR", text: String(p.message || "error").slice(0, 100), tone: "err" })
      }
    })
    return out
  }, [events])

  if (collapsed) {
    return (
      <button
        type="button"
        onClick={() => setCollapsed(false)}
        className="fixed bottom-3 left-3 z-20 flex items-center gap-2 rounded-full border border-border/80 bg-background/95 backdrop-blur-md px-3 py-1.5 text-xs shadow-sm hover:bg-muted/80 transition-colors"
      >
        <span
          className={`h-2 w-2 rounded-full ${
            problems.length > 0 ? "bg-rose-500" : isExecutable ? "bg-emerald-500" : "bg-amber-500"
          }`}
        />
        <span className="font-medium">输出</span>
        <span
          className={`px-1.5 py-0.5 rounded-full text-[10px] leading-none font-mono tabular-nums ${
            problems.length > 0
              ? "bg-rose-500/15 text-rose-600 dark:text-rose-400"
              : "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
          }`}
        >
          问题 {problems.length}
        </span>
        <ChevronUp className="h-3.5 w-3.5 text-muted-foreground" />
      </button>
    )
  }

  return (
    <section
      aria-label="输出与问题面板"
      className={`fixed bottom-3 left-3 z-20 max-w-[calc(100vw-24px)] rounded-2xl border border-border/80 bg-background/95 backdrop-blur-md shadow-lg overflow-hidden flex flex-col text-xs transition-[width] duration-150 ${
        expanded ? "w-[min(640px,calc(100vw-24px))]" : "w-[370px]"
      }`}
    >
      {/* Header Bar */}
      <div className="shrink-0 px-3 py-2 border-b border-border/70 bg-muted/30 flex items-center justify-between gap-2">
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => setSelectedTab("problems")}
            className={`px-2 py-0.5 rounded-md font-medium flex items-center gap-1.5 transition-colors ${
              activeTab === "problems" ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground"
            }`}
          >
            <span>问题</span>
            <span
              className={`px-1.5 rounded-full text-[10px] font-mono tabular-nums ${
                problems.length > 0
                  ? "bg-rose-500/15 text-rose-600 dark:text-rose-400"
                  : "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
              }`}
            >
              {problems.length}
            </span>
          </button>
          <button
            type="button"
            onClick={() => setSelectedTab("terminal")}
            className={`px-2 py-0.5 rounded-md font-medium transition-colors ${
              activeTab === "terminal" ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground"
            }`}
          >
            终端输出
          </button>
        </div>

        <div className="flex items-center gap-1">
          {problems.length > 0 && (
            <button
              type="button"
              onClick={onOpenReviewTab}
              className="text-[11px] text-primary hover:underline mr-1"
            >
              全量台账
            </button>
          )}
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted"
            title={expanded ? "还原面板尺寸" : "放大面板尺寸"}
            aria-label={expanded ? "还原面板尺寸" : "放大面板尺寸"}
          >
            {expanded ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
          </button>
          <button
            type="button"
            onClick={() => setCollapsed(true)}
            className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted"
            title="收起面板"
            aria-label="收起面板"
          >
            <ChevronDown className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Body */}
      {activeTab === "problems" ? (
        <div className={`${expanded ? "max-h-96" : "max-h-56"} overflow-y-auto p-2 space-y-1.5`}>
          {problems.length === 0 ? (
            <div className="p-2.5 rounded-lg border border-emerald-500/30 bg-emerald-500/5 text-emerald-700 dark:text-emerald-300 flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <span>{isExecutable ? "当前无阻断冲突，满足国标规则，可前往确认交付。" : "尚未载入市政管网参数，可在右侧输入需求或导入模型。"}</span>
            </div>
          ) : (
            problems.map((prob) => (
              <div
                key={prob.id}
                className="rounded-lg border border-border/70 bg-background/80 p-2 hover:border-primary/50 transition-colors space-y-1.5"
              >
                <div className="flex items-start justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => onFocusProblem(prob)}
                    className="text-left flex-1 min-w-0 group"
                    title="点击在 3D 中聚焦定位该冲突"
                  >
                    <div className="flex items-center gap-1.5 font-medium">
                      <AlertTriangle
                        className={`h-3.5 w-3.5 shrink-0 ${
                          prob.kind === "blocking"
                            ? "text-rose-500"
                            : prob.kind === "unresolved"
                            ? "text-amber-500"
                            : "text-sky-500"
                        }`}
                      />
                      <span className="truncate group-hover:text-primary">{prob.title}</span>
                    </div>
                    <div className="mt-0.5">
                      <ProblemDetail prob={prob} clamp />
                    </div>
                  </button>
                  <button
                    type="button"
                    onClick={() => onFocusProblem(prob)}
                    className="shrink-0 p-1 rounded border border-border hover:bg-muted text-muted-foreground hover:text-primary"
                    title="3D 对焦"
                  >
                    <Crosshair className="h-3 w-3" />
                  </button>
                </div>

                {prob.canQuickResolveBurial && prob.obstacleId && onQuickFixBurial && (
                  <div className="flex items-center gap-1.5 pt-0.5 flex-wrap">
                    <span className="text-[10px] text-amber-600 dark:text-amber-400 flex items-center gap-1">
                      <Wrench className="h-3 w-3" />快速补充：
                    </span>
                    <button
                      type="button"
                      disabled={busyFix}
                      onClick={() => onQuickFixBurial(prob.obstacleId!, "direct_buried")}
                      className="px-2 py-0.5 rounded border border-amber-500/50 bg-amber-500/10 hover:bg-amber-500/20 text-[10px] font-medium"
                    >
                      设为直埋 (direct_buried)
                    </button>
                    <button
                      type="button"
                      disabled={busyFix}
                      onClick={() => onQuickFixBurial(prob.obstacleId!, "conduit")}
                      className="px-2 py-0.5 rounded border border-border hover:bg-muted text-[10px]"
                    >
                      设为穿管/管沟
                    </button>
                  </div>
                )}
              </div>
            ))
          )}

          {recentOutputs.length > 0 && (
            <div className="pt-1 border-t border-border/50 font-mono text-[10px] text-muted-foreground space-y-0.5">
              {recentOutputs.slice(-2).map((line, i) => (
                <div key={i} className="truncate tabular-nums">
                  {line.ts} [{line.tag}] {line.text}
                </div>
              ))}
            </div>
          )}
        </div>
      ) : (
        <div className={`${expanded ? "h-[380px]" : "h-60"} overflow-hidden`}>
          <BottomTerminalPanel
            embedded
            events={events}
            sessionId={sessionId}
            running={running}
            sessionTitle={sessionTitle}
            onClose={() => setSelectedTab("problems")}
          />
        </div>
      )}
    </section>
  )
}
