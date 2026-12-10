/**
 * 版本轨道：只列本会话内真实出现过快照的 revision。
 * 没有快照的版本一律不显示「可对比」，避免用当前状态冒充历史版本。
 */
import React from "react"
import { CheckCircle2, Crosshair, History, X } from "lucide-react"
import type { CandidateParamDiff } from "./municipalHelpers"

export interface RevisionSnapshot {
  revision: number
  candidate: any
  compiled_ir: any
  problems: number | null
  executable: boolean | null
  patchCount?: number
  at: string
  action: string
  source: string
}

export interface VersionTrackProps {
  snapshots: RevisionSnapshot[]
  beforeRevision: number | null
  afterRevision: number | null
  diffs?: CandidateParamDiff[]
  selectedObjectId?: string | null
  onFocusObject?: (objectId: string) => void
  onPick: (slot: "before" | "after", revision: number) => void
  onClose: () => void
}

const ACTION_LABEL: Record<string, string> = {
  "import-ir": "导入 IR",
  save: "保存校核",
  correction: "人工纠偏",
  preference: "偏好补充",
  requirement_change: "需求变更",
  propose: "生成方案",
  apply: "应用修复",
  repair: "自动修复",
  lock: "参数锁",
  unlock: "解锁参数",
  export: "导出",
  "auto-refine": "CEGIS 自愈",
  auto_loop_complete: "自愈闭环",
}

const actionLabel = (raw: string): string => ACTION_LABEL[raw] || raw || "未知动作"

const timeLabel = (iso: string): string => {
  if (!iso) return "--:--"
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return "--:--"
  return d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" })
}

export const VersionTrack: React.FC<VersionTrackProps> = ({
  snapshots,
  beforeRevision,
  afterRevision,
  diffs,
  selectedObjectId = null,
  onFocusObject,
  onPick,
  onClose,
}) => {
  const before = snapshots.find((s) => s.revision === beforeRevision) || null
  const after = snapshots.find((s) => s.revision === afterRevision) || null

  return (
    <aside
      aria-label="版本轨道"
      className="absolute top-16 left-3 z-20 w-64 max-w-[calc(100vw-24px)] max-h-[calc(100%-220px)] overflow-y-auto rounded-2xl border border-border/80 bg-background/95 backdrop-blur-md shadow-lg p-2.5 text-xs space-y-2"
    >
      <div className="flex items-center justify-between gap-2 border-b border-border/60 pb-2">
        <div className="flex items-center gap-1.5 font-semibold">
          <History className="h-3.5 w-3.5 text-primary" />
          <span>版本轨道</span>
          <span className="font-mono text-[10px] font-normal text-muted-foreground">本会话 {snapshots.length} 个快照</span>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="p-1 rounded hover:bg-muted text-muted-foreground"
          title="关闭对比"
          aria-label="关闭对比"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      {snapshots.length === 0 ? (
        <p className="text-[11px] leading-relaxed text-muted-foreground">
          本会话尚无版本快照，不可对比。产生新版本（纠偏、锁参数、应用修复、自愈）后会自动记录。
        </p>
      ) : (
        <ol className="space-y-1">
          {snapshots.map((snap) => {
            const isBefore = snap.revision === beforeRevision
            const isAfter = snap.revision === afterRevision
            return (
              <li
                key={snap.revision}
                className={`rounded-lg border px-2 py-1.5 transition-colors ${
                  isBefore || isAfter ? "border-primary/60 bg-primary/5" : "border-border/60"
                }`}
              >
                <div className="flex items-center justify-between gap-1">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <span className="font-mono font-semibold">r{snap.revision}</span>
                    {snap.executable === true ? (
                      <CheckCircle2 className="h-3 w-3 text-emerald-500 shrink-0" />
                    ) : snap.executable === false ? (
                      <span className="px-1 rounded bg-rose-500/15 text-rose-600 dark:text-rose-400 font-mono text-[10px]">
                        {snap.problems ?? "!"}
                      </span>
                    ) : (
                      <span className="px-1 rounded bg-muted text-muted-foreground font-mono text-[10px]">
                        历史
                      </span>
                    )}
                    <span className="truncate text-[11px] text-muted-foreground">{actionLabel(snap.action)}</span>
                    {typeof snap.patchCount === "number" && snap.patchCount > 0 && (
                      <span className="px-1 rounded bg-primary/10 text-primary font-mono text-[10px] shrink-0">
                        {snap.patchCount}处修改
                      </span>
                    )}
                  </div>
                  <span className="font-mono text-[10px] text-muted-foreground shrink-0">{timeLabel(snap.at)}</span>
                </div>
                <div className="mt-1 flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => onPick("before", snap.revision)}
                    className={`flex-1 rounded border py-0.5 text-[10px] font-medium transition-colors ${
                      isBefore
                        ? "border-amber-500/70 bg-amber-500/15 text-amber-700 dark:text-amber-300"
                        : "border-border hover:bg-muted text-muted-foreground"
                    }`}
                  >
                    设为纠偏前
                  </button>
                  <button
                    type="button"
                    onClick={() => onPick("after", snap.revision)}
                    className={`flex-1 rounded border py-0.5 text-[10px] font-medium transition-colors ${
                      isAfter
                        ? "border-emerald-500/70 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                        : "border-border hover:bg-muted text-muted-foreground"
                    }`}
                  >
                    设为纠偏后
                  </button>
                </div>
              </li>
            )
          })}
        </ol>
      )}

      {before && after && (
        <div className="rounded-lg border border-border/60 bg-muted/30 p-2 space-y-1">
          <div className="text-[11px] font-medium">
            r{before.revision} → r{after.revision} 差异
          </div>
          <div className="flex items-center justify-between text-[11px]">
            <span className="text-muted-foreground">问题数</span>
            <span className="font-mono tabular-nums">
              {before.problems ?? "—"} → {after.problems ?? "—"}
              {before.problems !== null && after.problems !== null && (
                <span
                  className={`ml-1 ${
                    after.problems < before.problems
                      ? "text-emerald-600 dark:text-emerald-400"
                      : after.problems > before.problems
                      ? "text-rose-600 dark:text-rose-400"
                      : "text-muted-foreground"
                  }`}
                >
                  ({after.problems - before.problems >= 0 ? "+" : ""}
                  {after.problems - before.problems})
                </span>
              )}
            </span>
          </div>
          <div className="flex items-center justify-between text-[11px]">
            <span className="text-muted-foreground">可执行</span>
            <span className="font-mono">
              {before.executable === null ? "未记录" : before.executable ? "是" : "否"} → {after.executable === null ? "未记录" : after.executable ? "是" : "否"}
            </span>
          </div>
          {before.revision === after.revision ? (
            <p className="text-[10px] text-amber-600 dark:text-amber-400">两侧为同一版本，画面不会有差异。</p>
          ) : diffs ? (
            <div className="pt-1 border-t border-border/50 space-y-1">
              <div className="flex items-center justify-between text-[10px] text-muted-foreground">
                <span>参数变更清单（点击定位）</span>
                <span className="font-mono">{diffs.length} 项</span>
              </div>
              {diffs.length === 0 ? (
                <p className="text-[10px] text-muted-foreground">两版工程参数无字段差异。</p>
              ) : (
                <div className="max-h-44 overflow-y-auto space-y-1 pr-0.5">
                  {diffs.map((d) => {
                    const isFocused = selectedObjectId === d.objectId
                    return (
                      <button
                        key={d.id}
                        type="button"
                        onClick={() => onFocusObject?.(d.objectId)}
                        className={`w-full text-left rounded border px-1.5 py-1 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                          isFocused
                            ? "border-primary bg-primary/10"
                            : "border-border/60 bg-background/80 hover:bg-muted/80"
                        }`}
                        title={`定位 ${d.objectId}`}
                      >
                        <div className="flex items-center justify-between gap-1 text-[10px]">
                          <span className="font-mono font-semibold text-foreground truncate">
                            {d.objectId} · {d.fieldLabel}
                          </span>
                          <Crosshair className="h-3 w-3 shrink-0 text-muted-foreground" />
                        </div>
                        <div className="font-mono text-[10px] text-muted-foreground break-all">
                          {d.before} → <span className="text-foreground font-medium">{d.after}</span>
                        </div>
                      </button>
                    )
                  })}
                </div>
              )}
            </div>
          ) : null}
        </div>
      )}
    </aside>
  )
}
