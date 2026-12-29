import React from "react"
import { Lock } from "lucide-react"
import type { SceneGeometry } from "./sceneGeometry"

interface EngineeringProfileStripProps {
  scene: SceneGeometry
  selectedId?: string | null
  lockedIds?: Set<string>
  issueIds?: Set<string>
  onSelectObject?: (id: string) => void
}

/**
 * 施工图级市政给排水纵断面表头数据栏（桩号 / 地面标高 / 管底标高 / 埋深 / 管径·坡度·管长）。
 * 补齐纵断面工程图缺单位、缺标注问题，点击任意检查井或管段可与 3D 视口联动选中。
 */
export const EngineeringProfileStrip: React.FC<EngineeringProfileStripProps> = ({
  scene,
  selectedId,
  lockedIds,
  issueIds,
  onSelectObject,
}) => {
  if (!scene || scene.nodes.length === 0) return null

  const xSpan = scene.bounds.max[0] - scene.bounds.min[0]
  const ySpan = scene.bounds.max[1] - scene.bounds.min[1]
  const primary = xSpan >= ySpan ? 0 : 1
  const orderedNodes = [...scene.nodes].sort((a, b) => a.point[primary] - b.point[primary])
  const stations = orderedNodes.reduce<
    Array<{ node: (typeof orderedNodes)[number]; station: number; groundZ: number | null; invertZ: number; depth: number | null }>
  >((acc, node, idx) => {
    const prev = idx > 0 ? acc[idx - 1] : null
    const station = prev
      ? prev.station + Math.hypot(node.point[0] - prev.node.point[0], node.point[1] - prev.node.point[1])
      : 0
    const groundZ = typeof node.ground === "number" ? node.ground : null
    const invertZ = typeof node.invert === "number" ? node.invert : node.point[2]
    const depth = groundZ != null ? groundZ - invertZ : null
    acc.push({ node, station, groundZ, invertZ, depth })
    return acc
  }, [])

  return (
    <div
      data-testid="engineering-profile-strip"
      className="border-t border-border/70 bg-background/95 backdrop-blur-sm px-3 py-2 text-[10px] font-mono overflow-x-auto shrink-0"
    >
      <div className="flex items-center justify-between mb-1.5 text-[10px] font-sans text-muted-foreground">
        <span className="font-semibold text-foreground">市政纵断面施工图数据栏（单位：m / mm / ‰）</span>
        <span>点击桩号或管段联动 3D · 红=违规 · 锁标=人工锁</span>
      </div>
      <table className="w-full border-collapse text-left min-w-[480px]">
        <tbody>
          <tr className="border-b border-border/50">
            <th className="py-1 pr-2 text-muted-foreground font-medium w-28">检查井 / 桩号</th>
            {stations.map(({ node, station }) => {
              const isSelected = selectedId === node.id
              const isLocked = lockedIds?.has(node.id)
              const hasIssue = issueIds?.has(node.id)
              return (
                <td key={node.id} className="py-1 px-2 border-l border-border/40">
                  <button
                    type="button"
                    onClick={() => onSelectObject?.(node.id)}
                    className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded transition-colors cursor-pointer ${
                      isSelected
                        ? "bg-primary text-primary-foreground font-semibold"
                        : hasIssue
                          ? "bg-rose-500/15 text-rose-700 dark:text-rose-300"
                          : "hover:bg-muted text-foreground"
                    }`}
                  >
                    <span>{node.id}</span>
                    <span className="opacity-70">K0+{station.toFixed(1)}m</span>
                    {isLocked && <Lock className="h-2.5 w-2.5 shrink-0" />}
                  </button>
                </td>
              )
            })}
          </tr>
          <tr className="border-b border-border/40">
            <th className="py-1 pr-2 text-muted-foreground font-medium">地面标高 (m)</th>
            {stations.map(({ node, groundZ }) => (
              <td key={node.id} className="py-1 px-2 border-l border-border/40 text-muted-foreground">
                {groundZ != null ? groundZ.toFixed(3) : "—"}
              </td>
            ))}
          </tr>
          <tr className="border-b border-border/40">
            <th className="py-1 pr-2 text-muted-foreground font-medium">管底标高 (m)</th>
            {stations.map(({ node, invertZ }) => (
              <td key={node.id} className="py-1 px-2 border-l border-border/40 text-foreground font-medium">
                {invertZ.toFixed(3)}
              </td>
            ))}
          </tr>
          <tr className="border-b border-border/40">
            <th className="py-1 pr-2 text-muted-foreground font-medium">埋深 (m)</th>
            {stations.map(({ node, depth }) => (
              <td key={node.id} className="py-1 px-2 border-l border-border/40 text-sky-700 dark:text-sky-300">
                {depth != null ? depth.toFixed(2) : "—"}
              </td>
            ))}
          </tr>
          {scene.pipes.length > 0 && (
            <tr>
              <th className="py-1 pr-2 text-muted-foreground font-medium">管段 · 管径 · 坡度</th>
              <td colSpan={Math.max(1, stations.length)} className="py-1 px-2 border-l border-border/40">
                <div className="flex flex-wrap gap-1.5">
                  {scene.pipes.map((pipe) => {
                    const isSelected = selectedId === pipe.id
                    const hasIssue = issueIds?.has(pipe.id)
                    const dn = pipe.dn ?? pipe.inner ?? pipe.outer
                    const startPt = pipe.points[0]
                    const endPt = pipe.points[pipe.points.length - 1]
                    const horizLen = Math.hypot(endPt[0] - startPt[0], endPt[1] - startPt[1])
                    const dz = startPt[2] - endPt[2]
                    const slopePermille = horizLen > 1e-4 ? `${((dz / horizLen) * 1000).toFixed(2)}‰` : "—"
                    return (
                      <button
                        key={pipe.id}
                        type="button"
                        onClick={() => onSelectObject?.(pipe.id)}
                        className={`px-1.5 py-0.5 rounded border text-[10px] transition-colors cursor-pointer ${
                          isSelected
                            ? "border-primary bg-primary/15 text-primary font-semibold"
                            : hasIssue
                              ? "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300"
                              : "border-border/60 bg-muted/40 text-foreground hover:bg-muted"
                        }`}
                      >
                        {pipe.id}: {dn ? `DN${Math.round(dn)}` : "参考管"} · i={slopePermille} · L={horizLen.toFixed(1)}m
                      </button>
                    )
                  })}
                </div>
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}
