import React from "react"
import { Ban, CheckCircle2, PackageCheck, ShieldAlert, ShieldCheck, XCircle } from "lucide-react"
import { Badge } from "@/components/ui/badge"

export interface CardRenderContext {
  index: number
  formatTime: (iso?: string) => string
  roleLabel: (role?: string) => string
  onFocusObject?: (objectId: string) => void
}

export interface TimelineCardItem {
  kind: string
  ev?: any
  marker?: any
  card?: any
  payload?: Record<string, any>
}

export type CardRendererFn = (item: TimelineCardItem, ctx: CardRenderContext) => React.ReactNode

/**
 * 多态时间线卡片渲染注册表（遵循开闭原则 OCP）：
 * 新增工程卡片（如门禁凭证、水力验算卡、子代理生命周期卡）只需调用 `register(kind, fn)`，
 * 无需在 `ChatThread.tsx` 中继续堆积 `if/else` 渲染分支。
 */
export class CardRendererRegistry {
  private readonly renderers = new Map<string, CardRendererFn>()

  register(kind: string, renderer: CardRendererFn): this {
    this.renderers.set(kind, renderer)
    return this
  }

  has(kind: string): boolean {
    return this.renderers.has(kind)
  }

  kinds(): string[] {
    return Array.from(this.renderers.keys())
  }

  render(item: TimelineCardItem, ctx: CardRenderContext): React.ReactNode {
    const fn = this.renderers.get(item.kind)
    return fn ? fn(item, ctx) : null
  }
}

export const renderLifecycleMarkerCard: CardRendererFn = (item, ctx) => {
  const mk = item.marker
  if (!mk) return null
  const mkRole = ctx.roleLabel(mk.role)
  const MkIcon =
    mk.status === "completed"
      ? CheckCircle2
      : mk.status === "failed"
        ? XCircle
        : mk.status === "cancelled"
          ? Ban
          : PackageCheck
  const mkColor =
    mk.status === "completed" || mk.status === "delivery"
      ? "text-emerald-500"
      : mk.status === "failed"
        ? "text-rose-500"
        : "text-muted-foreground"

  return (
    <div
      key={mk.ev?.id || `mk-${ctx.index}`}
      className="flex items-center gap-1.5 px-1 text-[10px] font-mono text-muted-foreground/80 select-none"
    >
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
        {ctx.formatTime(mk.ev?.created_at || mk.ev?.timestamp)}
      </span>
    </div>
  )
}

export const renderCheckpointCard: CardRendererFn = (item, ctx) => {
  const ev = item.ev
  const cp = (item.payload || ev?.payload || {}) as Record<string, any>
  const executable = cp.executable ?? cp.gate_executable
  const conflicts = cp.fail_count ?? (Array.isArray(cp.conflicts) ? cp.conflicts.length : cp.conflicts)
  const missing = cp.unknown_count ?? (Array.isArray(cp.missing) ? cp.missing.length : cp.missing)
  const patches = cp.patch_count ?? (Array.isArray(cp.patches) ? cp.patches.length : cp.patches)
  const hasAny = Number(conflicts) > 0 || Number(missing) > 0 || Number(patches) > 0

  return (
    <div
      key={ev?.id || `cp-${ctx.index}`}
      className="rounded-xl border border-emerald-500/25 bg-emerald-500/[0.04] px-3 py-2.5 space-y-1.5 text-xs shadow-2xs"
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <ShieldCheck className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400 shrink-0" />
        <span className="font-semibold text-foreground">Harness 工程门禁节点</span>
        {cp.revision != null && (
          <Badge variant="outline" className="text-[10px] h-4 font-mono">
            v{cp.revision}
          </Badge>
        )}
        {executable !== undefined && (
          <Badge
            className={`text-[10px] h-4 border ${
              executable
                ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border-emerald-500/30"
                : "bg-amber-500/10 text-amber-700 dark:text-amber-300 border-amber-500/30"
            }`}
          >
            {executable ? "门禁可执行" : "待修正门禁项"}
          </Badge>
        )}
        {cp.confirmed != null && (
          <span className="text-[10px] text-muted-foreground">{cp.confirmed ? "已人工确认" : "待人工确认"}</span>
        )}
        <span className="ml-auto text-[10px] text-muted-foreground font-mono">
          {ctx.formatTime(ev?.created_at || ev?.timestamp)}
        </span>
      </div>
      {cp.title && <p className="text-[11px] font-medium text-foreground/90">{String(cp.title)}</p>}
      {cp.summary && (
        <p className="text-[11px] text-muted-foreground leading-relaxed break-words">
          {typeof cp.summary === "string" ? cp.summary : JSON.stringify(cp.summary)}
        </p>
      )}
      {hasAny && (
        <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-[10px] font-mono">
          {Number(conflicts) > 0 && <span className="text-rose-600 dark:text-rose-400">冲突 {conflicts}</span>}
          {Number(missing) > 0 && <span className="text-amber-600 dark:text-amber-400">待补充 {missing}</span>}
          {Number(patches) > 0 && <span className="text-sky-600 dark:text-sky-400">补丁 {patches} 处</span>}
        </div>
      )}
    </div>
  )
}

export const renderGateReceiptCard: CardRendererFn = (item, ctx) => {
  const ev = item.ev
  const rec = (item.payload || ev?.payload || {}) as Record<string, any>
  const verdict = String(rec.verdict || "block").toLowerCase()
  const passed = verdict === "allow"
  const diagnostics: Array<Record<string, any>> = Array.isArray(rec.diagnostics) ? rec.diagnostics : []

  return (
    <div
      key={ev?.id || rec.receipt_id || `gr-${ctx.index}`}
      className={`rounded-xl border px-3 py-2.5 space-y-1.5 text-xs shadow-2xs ${
        passed
          ? "border-emerald-500/30 bg-emerald-500/[0.04]"
          : "border-rose-500/35 bg-rose-500/[0.05]"
      }`}
    >
      <div className="flex items-center gap-1.5 flex-wrap">
        {passed ? (
          <ShieldCheck className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400 shrink-0" />
        ) : (
          <ShieldAlert className="h-3.5 w-3.5 text-rose-600 dark:text-rose-400 shrink-0" />
        )}
        <span className="font-semibold text-foreground">门禁凭证 · {String(rec.gate_id || "gate")}</span>
        <Badge
          variant="outline"
          className={`text-[10px] h-4 font-mono uppercase ${
            passed
              ? "text-emerald-700 dark:text-emerald-300 border-emerald-500/30"
              : "text-rose-700 dark:text-rose-300 border-rose-500/30"
          }`}
        >
          {verdict}
        </Badge>
      </div>
      {rec.reason && <p className="text-[11px] text-muted-foreground leading-relaxed">{String(rec.reason)}</p>}
      {diagnostics.length > 0 && (
        <div className="space-y-1 pt-0.5">
          {diagnostics.slice(0, 3).map((d, i) => {
            const objId = Array.isArray(d.object_ids) && d.object_ids.length > 0 ? String(d.object_ids[0]) : ""
            return (
              <div
                key={`${d.code || "diag"}-${i}`}
                className="flex items-center justify-between gap-2 rounded-md border border-border/60 bg-background/70 px-2 py-1 text-[10px]"
              >
                <span className="truncate text-foreground/90">{String(d.summary || d.code || "")}</span>
                {objId && ctx.onFocusObject && (
                  <button
                    type="button"
                    onClick={() => ctx.onFocusObject?.(objId)}
                    className="text-primary hover:underline font-mono shrink-0 cursor-pointer"
                  >
                    定位 {objId}
                  </button>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

export const defaultCardRendererRegistry = new CardRendererRegistry()
  .register("marker", renderLifecycleMarkerCard)
  .register("checkpoint", renderCheckpointCard)
  .register("gate_receipt", renderGateReceiptCard)
