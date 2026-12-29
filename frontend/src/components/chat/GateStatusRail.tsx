import React, { useState } from "react"
import { ShieldCheck, ShieldAlert, AlertTriangle, Lock, Truck, Eye, Compass, ChevronDown, ChevronUp, Crosshair } from "lucide-react"
import type { GatePillItem } from "@/services/api"

interface GateStatusRailProps {
  gates: GatePillItem[]
  onFocusGate?: (gate: GatePillItem) => void
  onJumpToView?: (mode: "3d" | "plan" | "prof" | "compare" | "trace" | "review") => void
}

const GATE_ICONS: Record<string, React.ComponentType<{ className?: string }>> = {
  rules: ShieldCheck,
  solver: Compass,
  vision: Eye,
  locks_approval: Lock,
  delivery: Truck,
}

const STATUS_STYLES: Record<string, { pill: string; dot: string; label: string }> = {
  pass: {
    pill: "border-emerald-500/30 bg-emerald-500/[0.08] text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/15",
    dot: "bg-emerald-500",
    label: "通过",
  },
  fail: {
    pill: "border-rose-500/40 bg-rose-500/[0.10] text-rose-700 dark:text-rose-300 hover:bg-rose-500/20",
    dot: "bg-rose-500",
    label: "阻断",
  },
  unknown: {
    pill: "border-amber-500/40 bg-amber-500/[0.10] text-amber-700 dark:text-amber-300 hover:bg-amber-500/20",
    dot: "bg-amber-500",
    label: "待补证",
  },
  review_required: {
    pill: "border-amber-500/40 bg-amber-500/[0.10] text-amber-700 dark:text-amber-300 hover:bg-amber-500/20",
    dot: "bg-amber-500",
    label: "待复核",
  },
  running: {
    pill: "border-sky-500/40 bg-sky-500/[0.10] text-sky-700 dark:text-sky-300",
    dot: "bg-sky-500",
    label: "运行中",
  },
  idle: {
    pill: "border-border/70 bg-muted/40 text-muted-foreground hover:bg-muted/70",
    dot: "bg-muted-foreground/50",
    label: "待触发",
  },
}

/**
 * openBIMAgent 特色全链路门禁状态带（Stitch / Figma UI3 风格紧凑胶囊栏）。
 * 展示 5 道核心门禁实时状态，点击任意胶囊展开 GateReceipt 凭证与 3D 冲突定位入口。
 */
export const GateStatusRail: React.FC<GateStatusRailProps> = ({
  gates,
  onFocusGate,
  onJumpToView,
}) => {
  const [expandedId, setExpandedId] = useState<string | null>(null)
  if (!gates || gates.length === 0) return null

  const activeGate = gates.find((g) => g.id === expandedId) || null

  return (
    <div className="border-b border-border/60 bg-background/60 px-2.5 py-2 shrink-0 space-y-1.5">
      <div className="flex items-center gap-1 overflow-x-auto no-scrollbar">
        {gates.map((gate) => {
          const style = STATUS_STYLES[gate.status] || STATUS_STYLES.idle
          const Icon = GATE_ICONS[gate.id] || ShieldAlert
          const isOpen = expandedId === gate.id
          return (
            <button
              key={gate.id}
              type="button"
              onClick={() => setExpandedId(isOpen ? null : gate.id)}
              title={`${gate.label}门禁：${gate.summary}`}
              className={`inline-flex items-center gap-1 px-2 py-1 rounded-full border text-[10px] font-medium transition-all shrink-0 cursor-pointer ${style.pill} ${
                isOpen ? "ring-1 ring-primary/50 shadow-2xs" : ""
              }`}
            >
              <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${style.dot}`} />
              <Icon className="h-3 w-3 shrink-0 opacity-80" />
              <span>{gate.label}</span>
              {isOpen ? <ChevronUp className="h-2.5 w-2.5 opacity-60" /> : <ChevronDown className="h-2.5 w-2.5 opacity-50" />}
            </button>
          )
        })}
      </div>

      {activeGate && (
        <div className="rounded-xl border border-border/70 bg-card/90 px-2.5 py-2 text-[11px] space-y-1.5 shadow-2xs">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 min-w-0">
              {activeGate.status === "fail" ? (
                <ShieldAlert className="h-3.5 w-3.5 text-rose-500 shrink-0" />
              ) : activeGate.status === "pass" ? (
                <ShieldCheck className="h-3.5 w-3.5 text-emerald-500 shrink-0" />
              ) : (
                <AlertTriangle className="h-3.5 w-3.5 text-amber-500 shrink-0" />
              )}
              <span className="font-semibold text-foreground truncate">{activeGate.label}门禁凭证</span>
              <span className="text-[10px] font-mono text-muted-foreground">
                {(STATUS_STYLES[activeGate.status] || STATUS_STYLES.idle).label}
              </span>
            </div>
            <div className="flex items-center gap-1 shrink-0">
              {onFocusGate && (
                <button
                  type="button"
                  onClick={() => onFocusGate(activeGate)}
                  className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md bg-primary/10 text-primary hover:bg-primary/20 text-[10px] font-medium transition-colors cursor-pointer"
                >
                  <Crosshair className="h-3 w-3" />
                  定位 3D
                </button>
              )}
              {onJumpToView && activeGate.id === "delivery" && (
                <button
                  type="button"
                  onClick={() => onJumpToView("review")}
                  className="px-1.5 py-0.5 rounded-md border border-border/70 text-[10px] text-muted-foreground hover:text-foreground cursor-pointer"
                >
                  交付台
                </button>
              )}
            </div>
          </div>

          <p className="text-[11px] text-muted-foreground leading-relaxed">
            {activeGate.receipt?.reason || activeGate.summary}
          </p>

          {activeGate.receipt?.remediation_hint && (
            <div className="rounded-lg bg-muted/50 px-2 py-1 text-[10px] text-foreground/85">
              建议动作：{activeGate.receipt.remediation_hint}
            </div>
          )}

          {Array.isArray(activeGate.receipt?.actionable_diagnostics?.unsat_core) &&
            activeGate.receipt.actionable_diagnostics.unsat_core.length > 0 && (
              <div className="text-[10px] font-mono text-rose-600 dark:text-rose-400 break-all">
                Unsat Core: {activeGate.receipt.actionable_diagnostics.unsat_core.join(" · ")}
              </div>
            )}
        </div>
      )}
    </div>
  )
}
