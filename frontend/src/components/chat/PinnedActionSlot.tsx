import React from "react"
import { ShieldAlert, RotateCcw, Lock, HelpCircle, Check, Unlock, AlertOctagon } from "lucide-react"
import type { PinnedActionItem } from "@/services/api"

interface PinnedActionSlotProps {
  items: PinnedActionItem[]
  onResolveLock?: (path: string, decision: "keep" | "unlock") => void
  onJumpToReview?: () => void
  busy?: boolean
}

/**
 * 顶部固钉待办槽（U-6）：待审批（含 Dry-Run 影响面）、待回答、需求变更锁冲突、防退化回滚与错误
 * 固定保留，绝不被后续 SSE 事件流刷走。
 */
export const PinnedActionSlot: React.FC<PinnedActionSlotProps> = ({
  items,
  onResolveLock,
  onJumpToReview,
  busy = false,
}) => {
  if (!items || items.length === 0) return null

  return (
    <div
      data-testid="pinned-action-slot"
      className="border-b border-border/60 bg-muted/20 px-2.5 py-2 space-y-1.5 shrink-0 max-h-44 overflow-y-auto"
    >
      {items.map((item) => {
        const isLock = item.kind === "lock_reconfirm"
        const isRollback = item.kind === "rollback"
        const isApproval = item.kind === "approval"
        const isQuestion = item.kind === "question"
        const tone = isRollback || item.kind === "error" || item.kind === "gate_blocked"
          ? "border-rose-500/35 bg-rose-500/[0.06] text-rose-800 dark:text-rose-200"
          : isLock || isApproval || isQuestion
            ? "border-amber-500/35 bg-amber-500/[0.07] text-amber-900 dark:text-amber-200"
            : "border-border/70 bg-card text-foreground"

        return (
          <div key={item.id} className={`rounded-xl border px-2.5 py-2 text-[11px] space-y-1.5 ${tone}`}>
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-center gap-1.5 font-semibold min-w-0">
                {isRollback ? (
                  <RotateCcw className="h-3.5 w-3.5 shrink-0 text-rose-500" />
                ) : isLock ? (
                  <Lock className="h-3.5 w-3.5 shrink-0 text-amber-500" />
                ) : isApproval ? (
                  <ShieldAlert className="h-3.5 w-3.5 shrink-0 text-amber-500" />
                ) : isQuestion ? (
                  <HelpCircle className="h-3.5 w-3.5 shrink-0 text-sky-500" />
                ) : (
                  <AlertOctagon className="h-3.5 w-3.5 shrink-0 text-rose-500" />
                )}
                <span className="truncate">{item.title}</span>
              </div>

              {isLock && onResolveLock && item.raw?.path && (() => {
                const lockPath = String(item.raw.path)
                return (
                  <div className="flex items-center gap-1 shrink-0">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onResolveLock(lockPath, "keep")}
                      className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-md bg-emerald-600 text-white text-[10px] hover:bg-emerald-700 cursor-pointer disabled:opacity-50"
                    >
                      <Check className="h-2.5 w-2.5" />
                      续认
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onResolveLock(lockPath, "unlock")}
                      className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-md border border-border bg-background text-foreground text-[10px] hover:bg-muted cursor-pointer disabled:opacity-50"
                    >
                      <Unlock className="h-2.5 w-2.5" />
                      解锁
                    </button>
                  </div>
                )
              })()}

              {isApproval && onJumpToReview && (
                <button
                  type="button"
                  onClick={onJumpToReview}
                  className="px-2 py-0.5 rounded-md bg-primary text-primary-foreground text-[10px] font-medium shrink-0 cursor-pointer"
                >
                  去复核
                </button>
              )}
            </div>

            {item.detail && <p className="text-[10.5px] opacity-90 leading-snug break-words">{item.detail}</p>}

            {item.dry_run_manifest && (
              <div className="rounded-lg bg-background/70 border border-border/60 px-2 py-1 text-[10px] font-mono text-muted-foreground flex flex-wrap gap-x-3 gap-y-0.5">
                {item.dry_run_manifest.target && <span>目标: {String(item.dry_run_manifest.target)}</span>}
                {item.dry_run_manifest.revision != null && <span>版本: r{item.dry_run_manifest.revision}</span>}
                {item.dry_run_manifest.candidate_sha256 && (
                  <span>SHA: {String(item.dry_run_manifest.candidate_sha256).slice(0, 10)}</span>
                )}
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}
