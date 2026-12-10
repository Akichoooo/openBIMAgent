import React from "react"
import { Grid, ArrowUpDown, RotateCw, Tag, Target, Maximize2, Minimize2 } from "lucide-react"

export interface ViewportToolsOverlayProps {
  /** 仅空间视图（3D / 2D 平面 / 纵断面）显示 */
  viewMode: string
  /** 画布右侧被对话卡遮挡的宽度，浮层据此右移，避免被盖住 */
  rightInset: number
  gridEnabled: boolean
  onToggleGrid: () => void
  exagEnabled: boolean
  onToggleExag: () => void
  spinEnabled: boolean
  onToggleSpin: () => void
  compactLabels: boolean
  onToggleCompactLabels: () => void
  onResetCamera: () => void
  isFullscreen?: boolean
  onToggleFullscreen?: () => void
}

/**
 * 视口工具浮层：网格 / 垂直比例 / 自动环绕 / 简标全标 / 适配 / 全屏。
 * 只对空间视图有意义，因此从顶栏挪到画布右下角，跟随画布可见区（rightInset）。
 */
export const ViewportToolsOverlay: React.FC<ViewportToolsOverlayProps> = ({
  viewMode,
  rightInset,
  gridEnabled,
  onToggleGrid,
  exagEnabled,
  onToggleExag,
  spinEnabled,
  onToggleSpin,
  compactLabels,
  onToggleCompactLabels,
  onResetCamera,
  isFullscreen = false,
  onToggleFullscreen,
}) => {
  return (
    <div
      style={{ right: rightInset + 12 }}
      className="fixed bottom-3 z-20 hidden lg:flex items-center px-1.5 py-1 gap-0.5 rounded-full border border-border/80 bg-background/95 backdrop-blur-md shadow-sm text-xs transition-[right] duration-150"
    >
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
  )
}
