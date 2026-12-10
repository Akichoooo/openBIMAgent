import React, { useCallback, useEffect, useRef, useState } from "react"
import { api, type HostStatus, type MunicipalVisionConfig } from "@/services/api"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import {
  RefreshCw,
  ChevronDown,
  ChevronUp,
  RotateCw,
  Box,
  Eye,
  Layers,
  Cpu,
  ShieldCheck,
  Terminal,
} from "lucide-react"
import { toast } from "sonner"

interface PluginInfoItem {
  plugin_id: string
  name: string
  version?: string
  description?: string
  author?: string
  state?: string
  provides_capabilities?: string[]
  requires_capabilities?: string[]
}

interface PluginsInventory {
  plugin_count: number
  active_plugins: PluginInfoItem[]
  total_capabilities: number
  capabilities_map: Record<string, string>
  capability_policies?: Array<{ pattern: string; decision: string; justification?: string }>
  toolset?: string
}

interface RuntimeModeInfo {
  mode: string
  direct_host_exports: boolean
  direct_prompt_invocation: boolean
}

interface McpHealthInfo {
  declared_hosts: string[]
  live_probe_endpoint: string
  loop_mcp_governance: string
  tools: string[]
}

export const PluginsTab: React.FC = () => {
  const [loading, setLoading] = useState(true)
  const [expandedId, setExpandedId] = useState<string | null>(null)
  const [restartingHost, setRestartingHost] = useState<string | null>(null)

  const loadSeqRef = useRef(0)
  const [inventory, setInventory] = useState<PluginsInventory | null>(null)
  const [runtimeMode, setRuntimeMode] = useState<RuntimeModeInfo | null>(null)
  const [mcpHealth, setMcpHealth] = useState<McpHealthInfo | null>(null)
  const [visionConfig, setVisionConfig] = useState<MunicipalVisionConfig | null>(null)
  const [hosts, setHosts] = useState<HostStatus[]>([])
  const [loadError, setLoadError] = useState<string | null>(null)

  const loadAll = useCallback(async (showToast = false) => {
    const seq = ++loadSeqRef.current
    setLoading(true)
    setLoadError(null)
    try {
      const [plugRes, rtRes, mcpRes, visRes, hostRes] = await Promise.allSettled([
        api.listPlugins(),
        api.getRuntimeMode(),
        api.getMcpHealth(),
        api.getMunicipalVisionConfig(),
        api.listHosts(),
      ])
      if (seq !== loadSeqRef.current) return

      const failedNames: string[] = []
      if (plugRes.status === "fulfilled") setInventory(plugRes.value)
      else failedNames.push("插件清单")
      if (rtRes.status === "fulfilled") setRuntimeMode(rtRes.value)
      else failedNames.push("运行模式")
      if (mcpRes.status === "fulfilled") setMcpHealth(mcpRes.value)
      else failedNames.push("MCP 健康状态")
      if (visRes.status === "fulfilled") setVisionConfig(visRes.value)
      else failedNames.push("视觉配置")
      if (hostRes.status === "fulfilled") setHosts(hostRes.value)
      else failedNames.push("宿主状态")

      if (failedNames.length === 5) {
        setLoadError("未能连接后端运行时与插件清单接口")
      } else {
        if (failedNames.length > 0) {
          setLoadError(`部分状态读取失败（${failedNames.join("、")}），未成功项保留上次结果`)
        }
        if (showToast) {
          toast.success("已刷新实时插件与运行环境状态")
        }
      }
    } catch (e: any) {
      if (seq === loadSeqRef.current) setLoadError(e?.message || "加载失败")
    } finally {
      if (seq === loadSeqRef.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadAll(false)
    }, 0)
    return () => window.clearTimeout(timer)
  }, [loadAll])

  const handleRestartHost = async (hostId: string) => {
    setRestartingHost(hostId)
    try {
      await api.restartHost(hostId)
      toast.success(`已触发宿主 ${hostId} 重启，正在更新状态`)
      await loadAll(false)
    } catch (e: any) {
      toast.error(`宿主重启失败: ${e?.message || String(e)}`)
    } finally {
      setRestartingHost(null)
    }
  }

  const hostStatusBadge = (status: string) => {
    if (status === "up") {
      return {
        label: "在线 (up)",
        cls: "text-emerald-600 dark:text-emerald-400 bg-emerald-50 dark:bg-emerald-950/40 border-emerald-200/60 dark:border-emerald-900/60",
      }
    }
    if (status === "external") {
      return {
        label: "外部托管 (external)",
        cls: "text-sky-600 dark:text-sky-400 bg-sky-50 dark:bg-sky-950/40 border-sky-200/60 dark:border-sky-900/60",
      }
    }
    if (status === "restarting") {
      return {
        label: "重启中",
        cls: "text-amber-600 dark:text-amber-400 bg-amber-50 dark:bg-amber-950/40 border-amber-200/60 dark:border-amber-900/60",
      }
    }
    return {
      label: status || "未运行 (down)",
      cls: "text-amber-600 dark:text-amber-400 bg-amber-50 dark:bg-amber-950/40 border-amber-200/60 dark:border-amber-900/60",
    }
  }

  const openscadReady = Boolean(visionConfig?.openscad?.available)
  const vlmReady = visionConfig?.status === "ready"

  return (
    <div className="space-y-6 max-w-5xl pb-8 text-neutral-900 dark:text-neutral-100">
      {/* 顶部标题区 */}
      <div className="flex items-start justify-between gap-4">
        <div className="space-y-1">
          <h2 className="text-xl font-bold tracking-tight text-foreground">本地能力与插件</h2>
          <p className="text-xs text-neutral-500">
            实时读取微内核插件清单、运行模式、OpenSCAD/VLM 视觉配置与 CAD 宿主进程状态。
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => void loadAll(true)}
          disabled={loading}
          className="h-8 px-3 text-xs shrink-0"
        >
          <RefreshCw className={`h-3 w-3 mr-1.5 ${loading ? "animate-spin" : ""}`} />
          重新检测全部
        </Button>
      </div>

      {loadError && (
        <div role="alert" className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-600 dark:text-rose-400">
          {loadError}
        </div>
      )}

      {/* 第一板块：运行时与基础渲染组件（真实后端状态） */}
      <div className="space-y-3">
        <h3 className="text-sm font-semibold text-foreground">本地运行与渲染组件</h3>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {/* 卡片 1: 微内核运行时 */}
          <div className="rounded-xl border border-neutral-200/80 dark:border-neutral-800 bg-white dark:bg-neutral-900 p-5 space-y-3 shadow-2xs">
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-start gap-2.5">
                <div className="p-2 rounded-lg bg-neutral-100 dark:bg-neutral-800 text-neutral-600 dark:text-neutral-300 shrink-0">
                  <Cpu className="h-4 w-4" />
                </div>
                <div>
                  <h4 className="text-sm font-semibold text-foreground">微内核运行时与工具治理</h4>
                  <p className="text-xs text-neutral-400 mt-0.5">
                    模式 {runtimeMode?.mode || (loading ? "读取中..." : "未知")} · 工具集 {inventory?.toolset || "default"}
                  </p>
                </div>
              </div>
              <span
                className={`text-xs font-medium px-2 py-0.5 rounded border shrink-0 ${
                  inventory
                    ? "text-emerald-600 dark:text-emerald-400 bg-emerald-50 dark:bg-emerald-950/40 border-emerald-200/60 dark:border-emerald-900/60"
                    : "text-neutral-500 bg-neutral-100 dark:bg-neutral-800 border-neutral-200 dark:border-neutral-700"
                }`}
              >
                {inventory ? "运行中" : loading ? "检测中" : "未连接"}
              </span>
            </div>

            <div className="text-xs text-neutral-600 dark:text-neutral-300 flex flex-wrap gap-x-4 gap-y-1">
              <span>已载插件: {inventory?.plugin_count ?? 0}</span>
              <span>开放能力: {inventory?.total_capabilities ?? 0}</span>
              <span>AgentLoop 工具: {mcpHealth?.tools?.length ?? 0}</span>
            </div>

            <div className="pt-1">
              <button
                type="button"
                onClick={() => setExpandedId(expandedId === "runtime" ? null : "runtime")}
                className="w-full flex items-center justify-between text-xs text-neutral-500 hover:text-neutral-700 dark:hover:text-neutral-300 py-1"
              >
                <span>运行时与策略详情</span>
                {expandedId === "runtime" ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
              </button>
              {expandedId === "runtime" && (
                <div className="mt-2 p-3 rounded-lg bg-neutral-50 dark:bg-neutral-800/60 text-[11px] font-mono text-neutral-600 dark:text-neutral-300 space-y-1 border border-neutral-200/60 dark:border-neutral-700/60">
                  <div>Runtime Mode: {runtimeMode?.mode || "unknown"}</div>
                  <div>Direct Exports Blocked: {runtimeMode ? String(!runtimeMode.direct_host_exports) : "true"}</div>
                  <div>MCP 治理门控: {mcpHealth?.loop_mcp_governance || "未返回"}</div>
                  <div>探针接口: {mcpHealth?.live_probe_endpoint || "未返回"}</div>
                </div>
              )}
            </div>
          </div>

          {/* 卡片 2: OpenSCAD 与 VLM 视觉自检 */}
          <div className="rounded-xl border border-neutral-200/80 dark:border-neutral-800 bg-white dark:bg-neutral-900 p-5 space-y-3 shadow-2xs">
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-start gap-2.5">
                <div className="p-2 rounded-lg bg-neutral-100 dark:bg-neutral-800 text-neutral-600 dark:text-neutral-300 shrink-0">
                  <Eye className="h-4 w-4" />
                </div>
                <div>
                  <h4 className="text-sm font-semibold text-foreground">OpenSCAD 与 VLM 视觉质检</h4>
                  <p className="text-xs text-neutral-400 mt-0.5">
                    模型 {visionConfig?.effective_model || visionConfig?.configured_model || "未配置"}
                  </p>
                </div>
              </div>
              <span
                className={`text-xs font-medium px-2 py-0.5 rounded border shrink-0 ${
                  openscadReady && vlmReady
                    ? "text-emerald-600 dark:text-emerald-400 bg-emerald-50 dark:bg-emerald-950/40 border-emerald-200/60 dark:border-emerald-900/60"
                    : "text-amber-600 dark:text-amber-400 bg-amber-50 dark:bg-amber-950/40 border-amber-200/60 dark:border-amber-900/60"
                }`}
              >
                {openscadReady && vlmReady ? "双组件就绪" : !openscadReady ? "缺少 OpenSCAD" : !visionConfig?.credential_present ? "缺少凭据" : visionConfig?.status || "待配置"}
              </span>
            </div>

            <div className="text-xs text-neutral-600 dark:text-neutral-300 flex flex-wrap gap-x-4 gap-y-1">
              <span>OpenSCAD: {openscadReady ? "可用" : "不可用"}</span>
              <span>视觉凭据: {visionConfig?.credential_present ? "已配置" : `缺失 (${visionConfig?.credential_env || "ENV"})`}</span>
            </div>

            <div className="pt-1">
              <button
                type="button"
                onClick={() => setExpandedId(expandedId === "vision" ? null : "vision")}
                className="w-full flex items-center justify-between text-xs text-neutral-500 hover:text-neutral-700 dark:hover:text-neutral-300 py-1"
              >
                <span>组件配置详情</span>
                {expandedId === "vision" ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
              </button>
              {expandedId === "vision" && (
                <div className="mt-2 p-3 rounded-lg bg-neutral-50 dark:bg-neutral-800/60 text-[11px] font-mono text-neutral-600 dark:text-neutral-300 space-y-1 border border-neutral-200/60 dark:border-neutral-700/60 break-all">
                  <div>OpenSCAD Path: {visionConfig?.openscad?.path || "未检测到"}</div>
                  <div>Provider: {visionConfig?.provider || "未配置"}</div>
                  <div>Credential Env: {visionConfig?.credential_env || "未知"}</div>
                  {visionConfig?.message && <div>说明: {visionConfig.message}</div>}
                </div>
              )}
            </div>
          </div>
        </div>
      </div>

      {/* 第二板块：CAD 宿主协同进程 */}
      <div className="space-y-3">
        <h3 className="text-sm font-semibold text-foreground">CAD 宿主桥接状态</h3>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {hosts.length === 0 ? (
            <div className="rounded-xl border border-dashed border-neutral-300 dark:border-neutral-700 p-4 text-xs text-neutral-500">
              {loading ? "正在查询宿主状态..." : "未返回 CAD 宿主记录"}
            </div>
          ) : (
            hosts.map((host) => {
              const badge = hostStatusBadge(host.status)
              const canRestart =
                host.id.includes("blender") &&
                host.status !== "up" &&
                host.status !== "external" &&
                host.status !== "restarting"
              return (
                <div key={host.id} className="rounded-xl border border-neutral-200/80 dark:border-neutral-800 bg-white dark:bg-neutral-900 p-4 space-y-2.5 shadow-2xs">
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex items-start gap-2.5">
                      <div className="p-2 rounded-lg bg-neutral-100 dark:bg-neutral-800 text-neutral-600 dark:text-neutral-300 shrink-0">
                        <Box className="h-4 w-4" />
                      </div>
                      <div>
                        <h4 className="text-sm font-semibold text-foreground">{host.name}</h4>
                        <p className="text-[11px] font-mono text-neutral-400">
                          {host.id}{host.last_seen ? ` · 最近探针 ${host.last_seen}` : ""}
                        </p>
                      </div>
                    </div>
                    <span className={`text-[11px] font-medium px-2 py-0.5 rounded border shrink-0 ${badge.cls}`}>
                      {badge.label}
                    </span>
                  </div>
                  {host.error && (
                    <p className="text-[11px] text-amber-600 dark:text-amber-400 break-words">{host.error}</p>
                  )}
                  {canRestart && (
                    <div>
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={restartingHost === host.id}
                        onClick={() => void handleRestartHost(host.id)}
                        className="h-7 px-2.5 text-xs"
                      >
                        <RotateCw className={`h-3 w-3 mr-1.5 ${restartingHost === host.id ? "animate-spin" : ""}`} />
                        {restartingHost === host.id ? "重启中..." : "尝试重启宿主"}
                      </Button>
                    </div>
                  )}
                </div>
              )
            })
          )}
        </div>
      </div>

      {/* 第三板块：已装载微内核插件清单（真实 inventory.active_plugins） */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-semibold text-foreground">
            已装载微内核插件 ({inventory?.active_plugins?.length ?? 0})
          </h3>
          {mcpHealth?.declared_hosts?.length ? (
            <span className="text-[11px] font-mono text-neutral-400 flex items-center gap-1">
              <Terminal className="h-3 w-3" />
              声明宿主: {mcpHealth.declared_hosts.join(", ")}
            </span>
          ) : null}
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {(inventory?.active_plugins || []).map((plug) => {
            const isExpanded = expandedId === plug.plugin_id
            const caps = plug.provides_capabilities || []
            return (
              <div
                key={plug.plugin_id}
                className="rounded-xl border border-neutral-200/80 dark:border-neutral-800 bg-white dark:bg-neutral-900 p-4 space-y-2.5 shadow-2xs"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-start gap-2.5 min-w-0">
                    <div className="p-2 rounded-lg bg-neutral-100 dark:bg-neutral-800 text-neutral-600 dark:text-neutral-300 shrink-0">
                      <Layers className="h-4 w-4" />
                    </div>
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <h4 className="text-sm font-semibold text-foreground truncate">{plug.name || plug.plugin_id}</h4>
                        {plug.version && (
                          <Badge variant="outline" className="text-[10px] font-mono px-1.5 py-0">
                            v{plug.version}
                          </Badge>
                        )}
                      </div>
                      <p className="text-xs text-neutral-400 mt-0.5 line-clamp-2">
                        {plug.description || plug.plugin_id}
                      </p>
                    </div>
                  </div>
                  <span className="text-[11px] text-emerald-600 dark:text-emerald-400 font-medium px-2 py-0.5 rounded bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200/60 dark:border-emerald-900/60 shrink-0">
                    {plug.state || "active"}
                  </span>
                </div>

                {caps.length > 0 && (
                  <div className="flex flex-wrap gap-1">
                    {caps.slice(0, 4).map((c) => (
                      <span
                        key={c}
                        className="px-1.5 py-0.5 rounded bg-neutral-100 dark:bg-neutral-800 font-mono text-[10px] text-neutral-600 dark:text-neutral-300"
                      >
                        {c}
                      </span>
                    ))}
                    {caps.length > 4 && (
                      <span className="px-1.5 py-0.5 text-[10px] font-mono text-neutral-400">+{caps.length - 4}</span>
                    )}
                  </div>
                )}

                <div>
                  <button
                    type="button"
                    onClick={() => setExpandedId(isExpanded ? null : plug.plugin_id)}
                    className="w-full flex items-center justify-between text-xs text-neutral-500 hover:text-neutral-700 dark:hover:text-neutral-300 py-0.5"
                  >
                    <span className="flex items-center gap-1">
                      <ShieldCheck className="h-3 w-3" />
                      能力清单与元数据
                    </span>
                    {isExpanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                  </button>
                  {isExpanded && (
                    <div className="mt-2 p-2.5 rounded-lg bg-neutral-50 dark:bg-neutral-800/60 text-[11px] font-mono text-neutral-600 dark:text-neutral-300 space-y-1 border border-neutral-200/60 dark:border-neutral-700/60">
                      <div>ID: {plug.plugin_id}</div>
                      {plug.author && <div>Author: {plug.author}</div>}
                      <div>Capabilities: {caps.length ? caps.join(", ") : "无"}</div>
                      {plug.requires_capabilities?.length ? (
                        <div>Requires: {plug.requires_capabilities.join(", ")}</div>
                      ) : null}
                    </div>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      </div>
    </div>
  )
}
