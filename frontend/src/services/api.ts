/**
 * openBIMAgent 类型化后端 API 客户端
 */

export interface SessionItem {
  session_id: string
  title: string
  playbook?: string | null
  mode?: string | null
  created_at: string
  last_active: string
  event_count: number
  archived?: boolean
  archived_at?: string
  workspace?: string
}

export interface GateReceiptItem {
  receipt_id?: string
  gate_id: string
  stage: string
  verdict: "allow" | "block" | "rollback" | "require_human" | "review_required"
  rule_ids?: string[]
  candidate_sha256?: string | null
  requirement_revision?: number | null
  reason: string
  remediation_hint?: string
  actionable_diagnostics?: {
    error_code?: string
    violated_rules?: Array<Record<string, any>>
    blocking_locks?: string[]
    actionable_parameters?: string[]
    unsat_core?: string[]
    suggested_actions?: string[]
  } | null
  metadata?: Record<string, any>
  at?: string
}

export interface GatePillItem {
  id: "rules" | "solver" | "vision" | "locks_approval" | "delivery" | string
  label: string
  status: "pass" | "fail" | "unknown" | "review_required" | "running" | "idle"
  summary: string
  receipt?: GateReceiptItem | null
}

export interface PinnedActionItem {
  id: string
  kind: "approval" | "question" | "lock_reconfirm" | "rollback" | "error" | "gate_blocked" | string
  title: string
  detail?: string
  remediation?: string
  dry_run_manifest?: {
    target?: string | null
    candidate_sha256?: string | null
    revision?: number | null
    params?: Record<string, any>
  }
  raw?: Record<string, any>
}

export interface RunProjectionViewpoint {
  viewpoint_id: string
  rule_id?: string
  check_name?: string
  status: string
  detail: string
  object_ids: string[]
  field_path?: string | null
  measured_value?: any
  required_value?: any
  unit?: string | null
  focus_center_m?: [number, number, number] | null
  nbv?: Record<string, any> | null
}

export interface RunProjectionSnapshot {
  projection_version: string
  session_id: string
  run_id?: string | null
  engine?: string
  status: string
  goal: string
  stage: string
  active_action: string
  elapsed_ms: number
  blocking_reason?: string | null
  budget: { prompt_tokens: number; completion_tokens: number; total_tokens: number }
  gate_rail: GatePillItem[]
  gate_receipts: GateReceiptItem[]
  gate_interceptions?: { totals: Record<string, number>; by_gate: Record<string, Record<string, number>> }
  pinned_actions: PinnedActionItem[]
  turns: Array<Record<string, any>>
  subagent_tree: Array<Record<string, any>>
  candidate_summary: {
    revision?: number | null
    requirement_revision?: number | null
    candidate_sha256?: string | null
    executable: boolean
    blocking_count: number
    locks_count: number
    degradation_rollback: boolean
    diffs: Array<Record<string, any>>
    viewpoints: RunProjectionViewpoint[]
  }
  ir_updated_seq: number
  last_event_id?: string | null
  event_count: number
  projected_at: string
}

export interface MunicipalVisualIssue {
  observation_kind?: "locatable_suspicion" | "insufficient_evidence" | "parameter_check"
  evidence_source?: "visual_observation" | "deterministic_reference" | "uncertain"
  object_ids?: string[]
  constraint_ids?: string[]
  parameter_paths?: string[]
  view_id?: string
  evidence?: string
  description?: string
  suggestion?: string
  uncertainty?: string
  severity?: string
}

export interface MunicipalVisualAttempt {
  model?: string
  provider?: string
  endpoint?: string
  retry_index?: number
  request_sent?: boolean
  http_status?: number | null
  headers_at_ms?: number
  first_event_at_ms?: number
  first_content_at_ms?: number
  first_reasoning_at_ms?: number
  ended_at_ms?: number
  content_chars?: number
  reasoning_chars?: number
  finish_reason?: string | null
  usage_present?: boolean
  aborted?: boolean
  cancel_reason?: string | null
  close_requested?: boolean
  worker_exited?: boolean
  outcome?: string
  error_type?: string
  error?: string
  [key: string]: any
}

export interface MunicipalVisualDiagnostics {
  deadline_s?: number
  attempts?: MunicipalVisualAttempt[]
  request?: {
    structured_output?: boolean
    view_order?: string[]
    image_count?: number
    images?: { view_id?: string; width_px?: number; height_px?: number; encoded_bytes?: number; decoded_bytes?: number; sha256?: string }[]
    text_chars?: number
    context_chars?: number
    response_schema_chars?: number
    message_count?: number
    reasoning_level?: string
    cancel_reason?: string
    [key: string]: any
  }
  business_outcome?: string
  response_received?: boolean
  model_alias?: string | null
  response_model?: string | null
  selected_model?: string | null
  selected_provider?: string | null
  selected_endpoint?: string | null
  cancel_reason?: string | null
  aborted?: boolean
  error_type?: string
  error?: string
  [key: string]: any
}

export interface MunicipalVisualReport {
  status?: string
  failure_code?: string | null
  failure_stage?: string | null
  summary?: string
  error?: string
  issues?: MunicipalVisualIssue[]
  patches?: { path: string; old_value: any; value: any; reason?: string; object_ids?: string[]; constraint_ids?: string[] }[]
  preview?: { revision?: number; images?: Record<string, string>; image_size_px?: Record<string, number[]> } | null
  revision?: number
  model?: string | null
  model_alias?: string | null
  model_attempted?: string | null
  model_requested?: string | null
  model_effective?: string | null
  provider?: string | null
  endpoint?: string | null
  profile?: string | null
  usage?: { total_tokens?: number; prompt_tokens?: number; completion_tokens?: number; [key: string]: any } | null
  vlm_called?: boolean
  duration_ms?: number | null
  render_duration_ms?: number | null
  vlm_duration_ms?: number | null
  diagnostics?: MunicipalVisualDiagnostics
  vision_config?: MunicipalVisionConfig
  [key: string]: any
}

export interface MunicipalVisionConfig {
  status?: string
  profile?: string | null
  role?: string
  configured_model?: string | null
  effective_model?: string | null
  provider?: string | null
  provider_type?: string | null
  endpoint?: string | null
  credential_env?: string | null
  credential_present?: boolean
  configured_vision?: boolean
  requested_chain?: string[]
  vision_chain?: string[]
  usable_chain?: string[]
  fallback_model?: string | null
  message?: string
  openscad?: { path?: string; available?: boolean }
  error?: string
  [key: string]: any
}

export interface MunicipalState {
  session_id: string
  revision: number
  requirement_revision: number
  candidate_sha256: string
  review_token: string
  candidate: Record<string, any>
  rule_context?: Record<string, any> | null
  pending_lock_resolutions?: Array<Record<string, any>>
  gate_receipts?: GateReceiptItem[]
  validation: { executable: boolean; compiled_ir: any; issues: any[]; [key: string]: any }
  locks: { path: string; value: any }[]
  proposal: { proposal_id: string; patches: { path: string; old_value: any; value: any; reason?: string }[] } | null
  confirmation: { revision: number } | null
  visual: MunicipalVisualReport | null
  delivery: {
    status?: string
    host_status?: string
    error?: string
    receipt?: any
    host?: string
    revision?: number
    execution_id?: string
    semantic_snapshot?: any
    semantic_comparison_report?: any
    semantic_verified?: boolean
    geometry_snapshot?: any
    geometry_status?: string
    topology_status?: string
    dimension_verified?: boolean
    geometry_verified?: boolean
    geometry_failures?: any[]
    geometry_caveats?: string[]
    ifc?: {
      status?: string
      generation?: {
        status?: string
        ifc_path?: string
        ifc_sha256?: string
        ifc_bytes?: number
        ids_path?: string
        report_path?: string
        geometry_report_path?: string
        rule_evidence_path?: string
        error?: string
      }
      checks?: {
        ifc_schema?: {
          status?: string
          schema?: string
          validator?: string
          scope?: string
          issue_count?: number
          duplicate_global_ids?: string[]
          invalid_global_ids?: string[]
          issues?: { level?: string; message?: string; instance?: string | null }[]
        }
        ids_semantic?: { status?: string; findings?: number; failures?: string[]; scope?: string }
        geometry?: { status?: string; checked_segments?: number; segments?: any[]; failures?: string[] }
        domain_rules?: { status?: string; production_verification?: string; checked_rule_count?: number; scope?: string }
        status?: string
      }
      rule_evidence?: any
      affected_ids?: string[]
      error?: string
    }
    delivery_layers?: Record<string, any>
    ifc_history?: any[]
    [key: string]: any
  }
  history: any[]
}

export interface SessionEvent {
  id: string
  type: string
  event_type?: string
  created_at: string
  timestamp?: string
  parentId?: string | null
  payload?: any
}

export interface ProviderModel {
  id: string
  name: string
  context_length?: number
  context_window?: number
  max_tokens?: number
  max_output_tokens?: number
  input_types?: string[]
  output_types?: string[]
  supports_function_calling?: boolean
  capabilities?: string[]
  status?: string
}

export interface ProviderItem {
  id: string
  name: string
  enabled: boolean
  base_url: string
  api_format: string
  api_key: string
  key_set: boolean
  models: ProviderModel[]
}

export interface BaselineModelInfo {
  model: string
  base_url: string
  api_key_set: boolean
  source: "baseline" | "custom_fallback" | string
  effective_model: string
  effective_base_url: string
  llm_ready: boolean
}

export interface ModelsSettingsData {
  providers: ProviderItem[]
  current: string
  llm_ready?: boolean
  baseline?: BaselineModelInfo
}

export type LocalPermissionMode = "request_review" | "default" | "auto" | "turbo"

export interface InteractiveQuestionOption {
  id: string
  label: string
  description?: string
  recommended?: boolean
  value?: any
}

export interface InteractiveQuestionItem {
  id: string
  question_id: string
  session_id: string
  title: string
  prompt: string
  category?: string
  options: InteractiveQuestionOption[]
  allow_custom?: boolean
  custom_placeholder?: string
  default_option_id?: string | null
  metadata?: Record<string, any>
  status?: string
  requested_at?: string
}

export interface ProjectConstraintsResponse {
  status: string
  constraints: Record<string, any>
  enforcement_status?: "active_deterministic_solver" | "stored_no_active_solver" | string
  effective_limits?: Record<string, any>
  relaxations?: Array<Record<string, any>>
  requires_confirmation?: boolean
  choice_questions?: InteractiveQuestionItem[]
  human_experience_overrides?: Array<Record<string, any>>
}

export interface ApprovalItem {
  id: string
  operation: string
  created_at: string
  status: string
  params?: Record<string, any>
  decision?: string
  instruction?: string
}

export interface UsageRecordItem {
  ts: string
  model: string
  source: string
  session_id?: string | null
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  latency_ms?: number | null
  usage_reported?: boolean
}

export interface UsageSummary {
  total: {
    calls: number
    total_tokens: number
    prompt_tokens: number
    completion_tokens: number
    cost_usd?: number
  }
  by_model?: Record<string, {
    calls: number
    total_tokens: number
    prompt_tokens: number
    completion_tokens: number
    cost_usd?: number
  }>
  by_source?: Record<string, number>
  daily?: Array<{
    date: string
    prompt_tokens: number
    completion_tokens: number
    total_tokens: number
    calls: number
  }>
  history?: Array<{
    date: string
    prompt_tokens: number
    completion_tokens: number
    calls: number
  }>
  recent?: UsageRecordItem[]
  logged_calls?: number
}

export interface ArchiveRecord {
  session_id: string
  brief?: string
  pack: string
  archived_at: string
  files: Array<{ name: string; size: number }>
}

export interface HostStatus {
  id: string
  name: string
  status: "up" | "down" | "restarting" | "external"
  last_seen?: string
  error?: string
}

export interface RuleItem {
  id: string
  category: string
  title: string
  description?: string
  severity: "BLOCKER" | "WARN" | "INFO"
  condition?: string
}

export interface UploadItem {
  id?: string
  name: string
  size: number
  sha256: string
  uploaded_at: string
}

export interface MemoryEntry {
  line: number
  text: string
  source: "user" | "memory"
}

export interface WorkspaceItem {
  id: string
  name: string
  path: string
  created_at?: number
  last_opened?: number
  session_count?: number
  execution_mode?: "agent" | "yolo" | "plan"
  outside_file_access?: "allow" | "ask" | "deny"
  terminal_auto_exec?: "proceed" | "ask"
  artifact_review_policy?: "proceed" | "ask"
  folders?: string[]
}

export interface PluginInfo {
  name: string
  version?: string
  description?: string
  capabilities?: string[]
  [key: string]: any
}

function rid(): string {
  return "fe-" + Math.random().toString(36).slice(2, 10)
}

/** 工作台令牌：优先 window.__WB_TOKEN（后端伺服 dist 时注入），回退 localStorage 缓存；vite dev 下可为空 */
export function getWorkbenchToken(): string {
  let token = typeof window !== "undefined" ? window.__WB_TOKEN || "" : ""
  if (!token && typeof localStorage !== "undefined") {
    token = localStorage.getItem("openbimagent_token") || ""
  }
  return token
}

if (typeof window !== "undefined" && window.__WB_TOKEN) {
  try {
    localStorage.setItem("openbimagent_token", window.__WB_TOKEN)
  } catch {}
}

/**
 * 会话事件 SSE 流地址。EventSource 无法设置请求头，生产环境鉴权（Bearer + X-Request-ID）
 * 由后端改为接受 ?token= 查询参数；无令牌（vite dev）时保持裸地址。
 */
export function buildSessionEventsStreamUrl(sessionId: string): string {
  const base = `/api/v1/sessions/${encodeURIComponent(sessionId)}/events/stream?follow=1`
  const token = getWorkbenchToken()
  return token ? `${base}&token=${encodeURIComponent(token)}` : base
}

/** 事件是否明确声明 IR / 候选状态更新（U-8：优先读取结构化事件类型，淘汰自然语言猜测） */
export function eventSuggestsIrUpdate(ev: SessionEvent): boolean {
  const p = ev.payload || {}
  if (p.ir || p.result_ir || p.ir_updated === true) return true
  if (p.customType === "municipal_checkpoint" || p.customType === "projection_delta") return true
  if (p.customType === "artifact_committed" && p.artifact) {
    const a = p.artifact
    const kind = String(a.kind || "").toLowerCase()
    if (kind === "compiled_utility_ir" || kind === "ir") return true
    const hay = `${kind} ${a.path || ""} ${a.relative_path || ""}`.toLowerCase()
    if (hay.includes("compiled_utility_ir")) return true
  }
  if (ev.type === "tool_call") {
    const ui = p.result_ui_view
    if (ui && typeof ui === "object" && (ui.ir_updated || ui.compiled_ir || ui.candidate_sha256)) {
      return true
    }
    const views = [p.args_summary, p.result_llm_view, p.result_ui_view]
    for (const v of views) {
      const s = typeof v === "string" ? v : v ? JSON.stringify(v) : ""
      if (s.toLowerCase().includes("compiled_utility_ir")) return true
    }
  }
  return false
}

export interface RunActivity {
  role?: string
  tool?: string
  at?: string
}

// ---- 子代理生命周期（customType 见 backend session/schema.py CustomType）----

const SUBAGENT_CREATED_TYPES = new Set(["subagent_created", "subagent_started"])
const SUBAGENT_TERMINAL_TYPES = new Set(["subagent_completed", "subagent_failed", "subagent_cancelled"])

/** 事件是否是审批信号（approval_requested/decided → 立即刷新 HITL 卡片，不等 3s 轮询） */
export function isApprovalSignal(ev: SessionEvent): boolean {
  const ct = ev.payload?.customType
  return ct === "approval_requested" || ct === "approval_decided"
}

/** 从 subagent 工具调用 payload 提取 request_id（result_ui_view 结构化优先，llm_view/args 文本兜底） */
export function extractSubagentRequestId(payload: any): string | undefined {
  if (!payload) return undefined
  const ui = payload.result_ui_view
  if (ui && typeof ui === "object") {
    const rid = ui.request_id || ui.handle?.request_id
    if (typeof rid === "string" && rid) return rid
  }
  const text = `${payload.result_llm_view || ""} ${payload.args_summary || ""}`
  const m = text.match(/request_id=([0-9A-Za-z-]+)/)
  return m?.[1]
}

/** 工具卡视图模型：phase=call/result 事件对按 toolCallId 配对；requestId 对上生命周期事件时携带终态 */
export interface ToolCardModel {
  callEv: SessionEvent
  resultEv?: SessionEvent
  pending: boolean
  role?: string
  requestId?: string
  terminalStatus?: "completed" | "failed" | "cancelled"
  receipt?: boolean
}

/** 内联时间线标记（未与工具卡关联上的子代理终态/交付回执） */
export interface LifecycleMarkerModel {
  ev: SessionEvent
  status: "completed" | "failed" | "cancelled" | "delivery"
  role?: string
  receipt?: boolean
  error?: string
}

export type ThreadItem =
  | { kind: "message"; ev: SessionEvent }
  | { kind: "tool"; card: ToolCardModel }
  | { kind: "marker"; marker: LifecycleMarkerModel }
  | { kind: "checkpoint"; ev: SessionEvent }

function isResultPhase(p: any): boolean {
  return p.phase === "result" || p.status != null || p.result_llm_view != null || p.result_ui_view != null
}

/**
 * 把会话事件流编译为主编排视图渲染序列：
 * message 原样；tool_call 按 toolCallId 配对成卡（未配对 result 的卡为进行中）；
 * subagent 生命周期事件先尝试按 request_id 认领工具卡（卡翻终态徽章，不再渲染标记），
 * 认领不上的渲染为内联时间线标记；delivery_receipt 认领失败时折叠进终态标记。
 */
export function deriveThreadView(events: SessionEvent[]): ThreadItem[] {
  const roleByReq = new Map<string, string>()
  const terminalByReq = new Map<string, { status: "completed" | "failed" | "cancelled"; ev: SessionEvent; error?: string }>()
  const receiptByReq = new Map<string, SessionEvent>()
  for (const ev of events) {
    const p = ev.payload || {}
    const ct = p.customType
    const rid = p.request_id ? String(p.request_id) : ""
    if (!rid) continue
    if (SUBAGENT_CREATED_TYPES.has(ct)) {
      if (p.role && !roleByReq.has(rid)) roleByReq.set(rid, String(p.role).toLowerCase())
    } else if (SUBAGENT_TERMINAL_TYPES.has(ct)) {
      terminalByReq.set(rid, {
        status: ct.replace("subagent_", "") as "completed" | "failed" | "cancelled",
        ev,
        error: p.error?.message,
      })
    } else if (ct === "delivery_receipt") {
      receiptByReq.set(rid, ev)
    }
  }

  const cards = new Map<string, ToolCardModel>()
  const cardOrder: ToolCardModel[] = []
  for (const ev of events) {
    if (ev.type !== "tool_call") continue
    const p = ev.payload || {}
    const key = String(p.toolCallId || ev.id)
    let card = cards.get(key)
    if (!card) {
      card = { callEv: ev, pending: true }
      cards.set(key, card)
      cardOrder.push(card)
    }
    if (isResultPhase(p)) {
      card.resultEv = ev
      card.pending = false
    } else {
      card.callEv = ev
    }
  }

  const claimed = new Set<string>()
  for (const card of cardOrder) {
    const merged = { ...(card.callEv.payload || {}), ...(card.resultEv?.payload || {}) }
    const isSub = merged.toolName === "subagent" || !!merged.agent_role || !!merged.agent || !!merged.batch
    if (!isSub) continue
    const rid = extractSubagentRequestId(merged)
    if (!rid) continue
    card.requestId = rid
    claimed.add(rid)
    const argsRole = String(merged.args_summary || "").match(/role=([a-z_]+)/i)?.[1]
    card.role =
      String(merged.agent_role || merged.agent || merged.batch || argsRole || "").toLowerCase() ||
      roleByReq.get(rid)
    const t = terminalByReq.get(rid)
    if (t) card.terminalStatus = t.status
    if (receiptByReq.has(rid)) card.receipt = true
  }

  const items: ThreadItem[] = []
  const emitted = new Set<ToolCardModel>()
  for (const ev of events) {
    if (ev.type === "message") {
      items.push({ kind: "message", ev })
      continue
    }
    if (ev.type === "tool_call") {
      const p = ev.payload || {}
      const card = cards.get(String(p.toolCallId || ev.id))
      if (card && !emitted.has(card)) {
        emitted.add(card)
        items.push({ kind: "tool", card })
      }
      continue
    }
    if (ev.type === "custom") {
      const p = ev.payload || {}
      const ct = p.customType
      if (ct === "municipal_checkpoint") {
        items.push({ kind: "checkpoint", ev })
        continue
      }
      const rid = p.request_id ? String(p.request_id) : ""
      if (SUBAGENT_TERMINAL_TYPES.has(ct)) {
        if (rid && claimed.has(rid)) continue // 卡已翻终态徽章
        const t = terminalByReq.get(rid)
        items.push({
          kind: "marker",
          marker: {
            ev,
            status: (t?.status || "completed") as "completed" | "failed" | "cancelled",
            role: roleByReq.get(rid),
            receipt: receiptByReq.has(rid),
            error: t?.error,
          },
        })
      } else if (ct === "delivery_receipt") {
        if (rid && claimed.has(rid)) continue // 卡内已标注交付
        if (rid && terminalByReq.has(rid)) continue // 折叠进终态标记
        items.push({ kind: "marker", marker: { ev, status: "delivery", role: roleByReq.get(rid), receipt: true } })
      }
    }
  }
  return items
}

/** 运行收尾统计：窗口内已配对 result 的工具调用次数 + 用时秒数（数据全部来自已有事件） */
export function deriveRunWrapUp(
  events: SessionEvent[],
  sinceMs: number,
  untilMs: number
): { toolCalls: number; seconds: number } {
  let toolCalls = 0
  for (const ev of events) {
    if (ev.type !== "tool_call") continue
    if (!isResultPhase(ev.payload || {})) continue
    const t = Date.parse(ev.created_at || "")
    if (!Number.isNaN(t) && t < sinceMs - 5000) continue // 容忍服务端时钟轻微提前
    toolCalls++
  }
  return { toolCalls, seconds: Math.max(0, Math.round((untilMs - sinceMs) / 1000)) }
}

/** 从事件流尾部推导当前活动：最近工具调用的子代理角色 + 工具名（状态行 "modeler · bash" 数据源）。
 *  已达终态的子代理调用不再视为当前活动，继续向前寻找；custom 生命周期事件不算活动。 */
export function deriveRunActivity(events: SessionEvent[]): RunActivity {
  const terminalReqs = new Set<string>()
  for (const ev of events) {
    const p = ev.payload || {}
    if (SUBAGENT_TERMINAL_TYPES.has(p.customType) && p.request_id) {
      terminalReqs.add(String(p.request_id))
    }
  }
  for (let i = events.length - 1; i >= 0; i--) {
    const ev = events[i]
    const p = ev.payload || {}
    if (ev.type === "tool_call") {
      const rid = extractSubagentRequestId(p)
      if (rid && terminalReqs.has(rid)) continue // 该子代理已终态,活动行不停留在它身上
      const role = String(p.agent_role || p.agent || p.batch || "").toLowerCase() || undefined
      return { role, tool: p.toolName || undefined, at: ev.created_at }
    }
    if (ev.type === "message" && p.role === "assistant") {
      return { role: "assistant", at: ev.created_at }
    }
  }
  return {}
}

function getHeaders(custom: Record<string, string> = {}): Record<string, string> {
  const token = getWorkbenchToken()
  const base: Record<string, string> = {
    "X-Request-ID": rid(),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  }
  return {
    ...base,
    ...custom,
  }
}

function parseErrorResponse(text: string, status: number, statusText: string): Error {
  let msg = text
  let code: string | undefined
  try {
    const j = JSON.parse(text)
    const rawDetail = j.detail
    if (j.code) code = String(j.code)
    else if (rawDetail && typeof rawDetail === "object" && !Array.isArray(rawDetail) && rawDetail.code) {
      code = String(rawDetail.code)
    }
    if (typeof j.error === "string" && j.error) {
      msg = j.error
    } else if (typeof rawDetail === "string" && rawDetail) {
      msg = rawDetail
    } else if (Array.isArray(rawDetail) && rawDetail.length > 0) {
      msg = rawDetail
        .map((d: any) => {
          const loc = Array.isArray(d?.loc) ? d.loc.filter((x: any) => x !== "body").join(".") : ""
          return loc ? `${loc}: ${d?.msg || "参数格式不正确"}` : String(d?.msg || d)
        })
        .join("；")
    } else if (rawDetail && typeof rawDetail === "object" && typeof rawDetail.error === "string") {
      msg = rawDetail.error
    } else if (typeof j.message === "string" && j.message) {
      msg = j.message
    }
  } catch {
    // keep raw text
  }
  const err = new Error(msg || `HTTP ${status} ${statusText}`) as Error & { status?: number; code?: string }
  err.status = status
  if (code) err.code = code
  return err
}

async function request<T>(url: string, options: RequestInit = {}): Promise<T> {
  const headers = getHeaders((options.headers as Record<string, string>) || {})
  const resp = await fetch(url, {
    ...options,
    headers,
  })
  if (!resp.ok) {
    const text = await resp.text().catch(() => "")
    throw parseErrorResponse(text, resp.status, resp.statusText)
  }
  return resp.json()
}

export const api = {
  authHeaders(): Record<string, string> {
    return getHeaders()
  },

  // Sessions
  async listSessions(): Promise<SessionItem[]> {
    const res = await request<any>("/api/v1/sessions")
    if (res && res.data && Array.isArray(res.data.items)) {
      return res.data.items
    }
    return Array.isArray(res) ? res : []
  },

  async createSession(params?: { title?: string; playbook?: string; workspace?: string }): Promise<{ session_id: string; title: string; playbook: string; workspace?: string }> {
    return request("/api/v1/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(params || {}),
    })
  },

  async getSessionEvents(sessionId: string, tail = 300): Promise<SessionEvent[]> {
    const res = await request<any>(`/api/v1/sessions/${sessionId}/events?tail=${tail}`)
    const raw = Array.isArray(res) ? res : (res?.events || res?.data?.items || [])
    return raw.map((ev: any) => ({
      ...ev,
      id: ev.id || ev.event_id || `${ev.seq ?? Math.random()}`,
      type: ev.type || ev.event_type || "",
      created_at: ev.created_at || ev.timestamp || "",
      timestamp: ev.timestamp || ev.created_at || "",
    }))
  },

  async renameSession(sessionId: string, title: string): Promise<any> {
    return request(`/api/v1/sessions/${sessionId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title }),
    })
  },

  async updateSession(
    sessionId: string,
    data: { title?: string; archived?: boolean; playbook?: string; mode?: string }
  ): Promise<any> {
    return request(`/api/v1/sessions/${sessionId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    })
  },

  async setSessionArchived(sessionId: string, archived: boolean): Promise<any> {
    return request(`/api/v1/sessions/${sessionId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ archived }),
    })
  },

  async deleteSession(sessionId: string): Promise<any> {
    return request(`/api/v1/sessions/${sessionId}`, {
      method: "DELETE",
    })
  },

  async forkSession(sessionId: string, title?: string, fromEventId?: string): Promise<{ session_id: string }> {
    return request(`/api/v1/sessions/${sessionId}/fork`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title, ...(fromEventId ? { from_event_id: fromEventId } : {}) }),
    })
  },

  async rewindSession(
    sessionId: string,
    afterEventId: string,
    restoreFiles = true
  ): Promise<{ removed: number; restored_files?: number }> {
    return request(`/api/v1/sessions/${sessionId}/rewind`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ after_event_id: afterEventId, restore_files: restoreFiles }),
    })
  },

  /** 运行中插话纠偏(Devin 范式 mid-run steering):指令写会话流+审计留痕 */
  async steerRun(sessionId: string, instruction: string): Promise<{ pending: number }> {
    return request(`/api/v1/runs/${sessionId}/steer`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ instruction }),
    })
  },

  /** 导出自愈轨迹为 SFT/DPO 微调格式(仅成功交付案例) */
  async exportTraining(fmt: "sft" | "dpo"): Promise<{ format: string; count: number; items: any[] }> {
    return request(`/api/v1/training/export?fmt=${fmt}`)
  },

  // Runs
  async startRun(
    brief: string,
    playbook?: string,
    mode?: string,
    workspaceId?: string,
    permissionMode?: LocalPermissionMode
  ): Promise<any> {
    return request("/api/v1/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        brief,
        playbook,
        ...(mode ? { mode } : {}),
        ...(workspaceId ? { workspace_id: workspaceId } : {}),
        ...(permissionMode ? { permission_mode: permissionMode } : {}),
      }),
    })
  },

  async getActiveRun(): Promise<any> {
    return request("/api/v1/runs/active")
  },

  async stopRun(sessionId: string): Promise<any> {
    return request(`/api/v1/runs/${sessionId}/stop`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    })
  },

  async interruptRun(sessionId: string): Promise<any> {
    return request(`/api/v1/runs/${sessionId}/interrupt`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    })
  },

  async resumeRun(
    sessionId: string,
    payload?: { prompt?: string; permission_mode?: LocalPermissionMode }
  ): Promise<any> {
    return request(`/api/v1/runs/${sessionId}/resume`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    })
  },

  async setRunPermissionMode(
    sessionId: string,
    permissionMode: LocalPermissionMode
  ): Promise<any> {
    return request(`/api/v1/runs/${sessionId}/permission_mode`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ permission_mode: permissionMode }),
    })
  },

  // Session export & search
  async exportSession(sessionId: string, fmt: "md" | "jsonl"): Promise<void> {
    const resp = await fetch(
      `/api/v1/sessions/${sessionId}/export?fmt=${fmt}`,
      { headers: getHeaders() }
    )
    if (!resp.ok) {
      const text = await resp.text().catch(() => "")
      throw new Error(text || `HTTP ${resp.status}`)
    }
    const blob = await resp.blob()
    const dispo = resp.headers.get("Content-Disposition") || ""
    const match = dispo.match(/filename="?([^";]+)"?/)
    const url = URL.createObjectURL(blob)
    const a = document.createElement("a")
    a.href = url
    a.download = match?.[1] || `session-${sessionId.slice(0, 8)}.${fmt}`
    a.click()
    URL.revokeObjectURL(url)
  },

  async searchSessions(q: string, limit = 10): Promise<any[]> {
    const res = await request<any>(
      `/api/v1/sessions/search?q=${encodeURIComponent(q)}&limit=${limit}`
    )
    return res.items || []
  },

  // Workspaces
  async listWorkspaces(): Promise<{ current: string | null; items: WorkspaceItem[] }> {
    const res = await request<any>("/api/v1/workspaces")
    return { current: res.current ?? null, items: res.items || [] }
  },

  async createWorkspace(name: string, path: string): Promise<{ item: WorkspaceItem }> {
    return request("/api/v1/workspaces", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, path }),
    })
  },

  async setCurrentWorkspace(id: string | null): Promise<any> {
    return request("/api/v1/workspaces/current", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id }),
    })
  },

  async deleteWorkspace(id: string): Promise<any> {
    return request(`/api/v1/workspaces/${id}`, { method: "DELETE" })
  },

  async updateWorkspace(
    id: string,
    data: Partial<WorkspaceItem>
  ): Promise<{ item: WorkspaceItem }> {
    return request(`/api/v1/workspaces/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    })
  },

  // CAD export (HITL prompt-gated)
  async exportCad(host: "blender" | "vectorworks", sessionId?: string, state?: MunicipalState): Promise<any> {
    if (!sessionId || !state?.confirmation) throw new Error("请在「管网检查与修复」中确认当前版本后导出。")
    const result = await request<{ state: MunicipalState }>(`/api/v1/municipal/${encodeURIComponent(sessionId)}/export`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm: true, host, base_revision: state.revision, candidate_sha256: state.candidate_sha256 }),
    })
    return { status: result.state.delivery.status === "completed" ? "success" : "error", receipt: result.state.delivery.receipt,
      error: result.state.delivery.error || result.state.delivery.receipt?.errors?.join("；"), state: result.state }
  },

  async retryIfc(sessionId: string, state: MunicipalState): Promise<{ state: MunicipalState }> {
    if (!sessionId || !state?.confirmation) throw new Error("请先确认当前版本后再重试 IFC。")
    return request(`/api/v1/municipal/${encodeURIComponent(sessionId)}/ifc-retry`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm: true, base_revision: state.revision, candidate_sha256: state.candidate_sha256 }),
    })
  },

  municipalIfcDownloadUrl(sessionId: string): string {
    return `/api/v1/municipal/${encodeURIComponent(sessionId)}/delivery/ifc`
  },

  async getMunicipal(sessionId: string): Promise<{ state: MunicipalState | null }> {
    return request(`/api/v1/municipal/${encodeURIComponent(sessionId)}`)
  },

  async getMunicipalVisionConfig(): Promise<MunicipalVisionConfig> {
    return request("/api/v1/municipal/vision-config")
  },

  async saveMunicipal(sessionId: string, body: Record<string, any>): Promise<{ state: MunicipalState }> {
    return request(`/api/v1/municipal/${encodeURIComponent(sessionId)}`, { method: "PUT",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
  },

  async municipalAction(sessionId: string, action: string, body: Record<string, any>): Promise<{ state: MunicipalState; auto_refine?: Record<string, any> }> {
    return request(`/api/v1/municipal/${encodeURIComponent(sessionId)}/${action}`, { method: "POST",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
  },

  async autoRefineMunicipal(sessionId: string, body: Record<string, any>): Promise<{ state: MunicipalState; auto_refine?: Record<string, any> }> {
    return request(`/api/v1/municipal/${encodeURIComponent(sessionId)}/auto-refine`, { method: "POST",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
  },

  // MCP settings
  async getMcpSettings(): Promise<any> {
    return request("/api/v1/settings/mcp")
  },

  async saveMcpSettings(config: Record<string, any>): Promise<any> {
    return request("/api/v1/settings/mcp", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ config }),
    })
  },

  async resetMcpSettings(): Promise<any> {
    return request("/api/v1/settings/mcp", { method: "DELETE" })
  },

  // Plugins
  async listPlugins(): Promise<any> {
    return request("/api/v1/plugins")
  },

  async invokePlugin(capability: string, payload: Record<string, any> = {}, confirm = false): Promise<any> {
    return request("/api/v1/plugins/invoke", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ capability, payload, confirm }),
    })
  },

  // Approvals
  async listApprovals(): Promise<ApprovalItem[]> {
    const res = await request<any>("/api/v1/approvals")
    return res.approvals || (res.data && res.data.items) || []
  },

  async decideApproval(
    id: string,
    decision: "approved" | "rejected",
    instruction?: string
  ): Promise<any> {
    return request(`/api/v1/approvals/${id}/decide`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        decision,
        actor: "human:web-operator",
        ...(instruction ? { instruction } : {}),
      }),
    })
  },

  // Models & Providers
  async getModelsSettings(): Promise<ModelsSettingsData> {
    return request<ModelsSettingsData>("/api/v1/settings/models")
  },

  async saveModelsSettings(data: ModelsSettingsData): Promise<any> {
    return request("/api/v1/settings/models", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    })
  },

  async probeModel(providerId?: string, modelId?: string, extra?: { base_url?: string; api_key?: string }): Promise<{ latency_ms: number; status: string; models?: string[]; error?: string }> {
    const endpoint = providerId ? `/api/v1/settings/providers/${providerId}/probe` : `/api/v1/settings/providers/probe`
    return request(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model_id: modelId, ...extra }),
    })
  },

  async fetchProviderModels(params: { providerId?: string; base_url?: string; api_key?: string }): Promise<{ status: string; models: Array<{ id: string; name: string; input_types?: string[] }>; latency_ms?: number; count?: number; error?: string }> {
    const endpoint = params.providerId ? `/api/v1/settings/providers/${params.providerId}/fetch_models` : `/api/v1/settings/providers/fetch_models`
    return request(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(params),
    })
  },

  async deleteProvider(providerId: string): Promise<any> {
    return request(`/api/v1/settings/providers/${providerId}`, {
      method: "DELETE",
    })
  },

  // Toolset
  async getToolset(): Promise<{
    preset: "minimal" | "modeling" | "full"
    engines?: { openscad?: { available: boolean; path?: string | null; fallback?: string } }
  }> {
    const res = await request<any>("/api/v1/toolset")
    return {
      preset: res.current || res.preset || "modeling",
      engines: res.engines,
    }
  },

  async setToolset(preset: "minimal" | "modeling" | "full"): Promise<any> {
    return request("/api/v1/toolset", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: preset, preset }),
    })
  },

  // Supervisor Hosts
  async listHosts(): Promise<HostStatus[]> {
    const res = await request<any>("/api/v1/hosts")
    const hosts = res.hosts || []
    return hosts.map((h: any) => ({
      id: h.id,
      name: h.name || h.label || h.id,
      status: h.status || h.state || (h.connected ? "up" : "down"),
      last_seen: h.last_seen || (h.last_probe_at ? new Date(h.last_probe_at * 1000).toLocaleTimeString() : undefined),
      error: h.error || h.detail,
    }))
  },

  async restartHost(hostId: string): Promise<any> {
    return request(`/api/v1/hosts/${hostId}/restart`, {
      method: "POST",
    })
  },

  // Memory
  async getMemory(): Promise<{ items: MemoryEntry[] }> {
    const res = await request<any>("/api/v1/memory")
    const items: MemoryEntry[] = []
    if (res) {
      if (Array.isArray(res.user)) {
        res.user.forEach((it: any) => {
          if (typeof it === "string") {
            items.push({ line: 0, text: it, source: "user" })
          } else if (it && typeof it.text === "string") {
            items.push({ line: it.line || 0, text: it.text, source: "user" })
          }
        })
      }
      if (Array.isArray(res.memory)) {
        res.memory.forEach((it: any) => {
          if (typeof it === "string") {
            items.push({ line: 0, text: it, source: "memory" })
          } else if (it && typeof it.text === "string") {
            items.push({ line: it.line || 0, text: it.text, source: "memory" })
          }
        })
      }
    }
    return { items }
  },

  async recordMemory(text: string, confirm = true, file: "user" | "memory" = "user"): Promise<any> {
    return request("/api/v1/memory/record", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ entry: text, text, file, confirm }),
    })
  },

  async deleteMemory(file: "user" | "memory", line: number, confirm = true): Promise<any> {
    return request("/api/v1/memory/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file, line, confirm }),
    })
  },

  // Skills
  async listSkills(): Promise<{ skills: any[]; candidates: any[] }> {
    return request("/api/v1/skills")
  },

  async invokeSkill(name: string): Promise<{
    status: string
    skill?: { name: string; description?: string; when_to_use?: string; source?: string; body: string }
    error?: string
  }> {
    return request("/api/v1/skills/invoke", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    })
  },

  async approveSkillCandidate(candidateId: string): Promise<any> {
    const raw = typeof candidateId === "object" ? ((candidateId as any).file || (candidateId as any).id || "") : String(candidateId || "")
    const file = raw.endsWith(".md") ? raw : `${raw}.md`
    return request("/api/v1/skills/candidates/approve", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file, id: raw }),
    })
  },

  async discardSkillCandidate(candidateId: string): Promise<any> {
    const raw = typeof candidateId === "object" ? ((candidateId as any).file || (candidateId as any).id || "") : String(candidateId || "")
    const file = raw.endsWith(".md") ? raw : `${raw}.md`
    return request("/api/v1/skills/candidates/discard", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file, id: raw }),
    })
  },

  // Archive (Deliverables)
  async listArchive(): Promise<{ items: ArchiveRecord[] }> {
    return request("/api/v1/archive")
  },

  // Usage
  async getUsage(): Promise<{ usage: UsageSummary }> {
    return request("/api/v1/usage")
  },

  // Rules
  async getRuleTree(): Promise<{ rules: RuleItem[] }> {
    return request("/api/v1/demo/rule-tree")
  },

  // Demo Pipeline Solver
  async invokeMunicipalPipeline(): Promise<any> {
    return request("/api/v1/demo/municipal-pipeline")
  },

  // Uploads
  async listUploads(): Promise<{ uploads: UploadItem[] }> {
    const res = await request<any>("/api/v1/uploads")
    const rawList = res.items || res.uploads || []
    return {
      uploads: rawList.map((it: any) => ({
        id: it.id,
        name: it.name || it.id,
        size: it.size || 0,
        sha256: it.sha256 || "",
        uploaded_at: it.uploaded_at || "",
      })),
    }
  },

  async uploadFile(file: File): Promise<any> {
    const buffer = await file.arrayBuffer()
    const headers = getHeaders({
      "Content-Type": "application/octet-stream",
      "X-Filename": encodeURIComponent(file.name),
    })
    const res = await fetch(`/api/v1/uploads?name=${encodeURIComponent(file.name)}`, {
      method: "POST",
      headers,
      body: buffer,
    })
    return res.json()
  },

  async deleteUpload(itemId: string): Promise<any> {
    return request(`/api/v1/uploads/${encodeURIComponent(itemId)}`, {
      method: "DELETE",
    })
  },

  // Chat & Stream
  async sendMessage(message: string, sessionId?: string): Promise<{ reply: string; reasoning?: string }> {
    return request("/api/v1/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, session_id: sessionId }),
    })
  },

  /**
   * 流式对话：POST /api/v1/chat/stream（SSE 序列 meta → reasoning*|delta* → usage? → done|error）。
   * 用 fetch + ReadableStream 按 \n\n 分帧解析，回调增量文本；signal 支持中断（停止按钮）。
   * 非流式 sendMessage 保留为降级回退。后端帧格式见 server/chat.py::_sse。
   */
  async streamChat(
    message: string,
    sessionId: string | undefined,
    handlers: {
      onMeta?: (meta: { model?: string; session_id?: string | null }) => void
      onDelta?: (text: string) => void
      onReasoning?: (text: string) => void
      onUsage?: (usage: {
        prompt_tokens?: number
        completion_tokens?: number
        total_tokens?: number
        latency_ms?: number
      }) => void
      onDone?: (info: { session_id?: string | null; persisted?: boolean }) => void
      onError?: (message: string) => void
    },
    signal?: AbortSignal,
    effort?: string,
    mode?: string,
    refs?: Array<{ kind: string; name: string }>,
    permissionMode?: LocalPermissionMode
  ): Promise<void> {
    const resp = await fetch("/api/v1/chat/stream", {
      method: "POST",
      headers: getHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        message,
        session_id: sessionId,
        ...(effort ? { effort } : {}),
        ...(mode ? { mode } : {}),
        ...(refs && refs.length ? { refs } : {}),
        ...(permissionMode ? { permission_mode: permissionMode } : {}),
      }),
      signal,
    })
    if (!resp.ok || !resp.body) {
      const text = await resp.text().catch(() => "")
      throw parseErrorResponse(text, resp.status, resp.statusText)
    }
    const reader = resp.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ""
    let doneReceived = false
    for (;;) {
      const { done, value } = await reader.read()
      if (done || doneReceived) break
      buffer += decoder.decode(value, { stream: true })
      const frames = buffer.split("\n\n")
      buffer = frames.pop() ?? "" // 末尾不完整帧留待下次拼接
      for (const frame of frames) {
        if (!frame.trim()) continue
        let event = "message"
        let dataStr = ""
        for (const line of frame.split("\n")) {
          if (line.startsWith("event:")) event = line.slice(6).trim()
          else if (line.startsWith("data:")) dataStr += line.slice(5).trim()
        }
        let data: any = {}
        try {
          data = dataStr ? JSON.parse(dataStr) : {}
        } catch {
          // 忽略非 JSON 心跳帧
        }
        switch (event) {
          case "meta":
            handlers.onMeta?.(data)
            break
          case "delta":
            handlers.onDelta?.(data.text ?? "")
            break
          case "reasoning":
            handlers.onReasoning?.(data.text ?? "")
            break
          case "usage":
            handlers.onUsage?.(data)
            break
          case "done":
            handlers.onDone?.(data)
            doneReceived = true
            break
          case "error": {
            const errMsg = data.error ?? "流式对话出错"
            handlers.onError?.(errMsg)
            const err = new Error(errMsg) as Error & { code?: string; inStream?: boolean }
            if (data.code) err.code = String(data.code)
            err.inStream = true
            // 不 await cancel()：底层 chunked 关闭握手可能挂起十余秒，导致 catch/finally 延迟、界面假死「推理中」
            void reader.cancel().catch(() => {})
            try { reader.releaseLock() } catch {}
            throw err
          }
        }
        if (doneReceived) break
      }
    }
    try { reader.releaseLock() } catch {}
  },

  async saveBaselineModel(payload: { model: string; base_url: string; api_key: string }): Promise<any> {
    return request("/api/v1/settings/llm", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
  },

  async clearBaselineModel(): Promise<{ status: string; message?: string; llm_ready?: boolean }> {
    return request("/api/v1/settings/models/baseline/clear", { method: "POST" })
  },

  async probeBaselineModel(): Promise<{ status: string; model?: string; base_url?: string; latency_ms?: number; error?: string }> {
    return request("/api/v1/settings/models/baseline/probe", { method: "POST" })
  },

  async getSessionArtifact(sessionId: string, name = "compiled_utility_ir.json"): Promise<any> {
    return request(`/api/v1/runs/artifact?session=${encodeURIComponent(sessionId)}&name=${encodeURIComponent(name)}`)
  },

  // Runtime Info
  async getRuntimeInfo(): Promise<any> {
    return request("/api/v1/demo/runtime-info")
  },

  async getRuntimeMode(): Promise<{
    status: string
    mode: string
    direct_host_exports: boolean
    direct_prompt_invocation: boolean
  }> {
    return request("/api/v1/runtime")
  },

  async getMcpHealth(): Promise<{
    status: string
    declared_hosts: string[]
    live_probe_endpoint: string
    loop_mcp_governance: string
    tools: string[]
  }> {
    return request("/api/v1/mcp/health")
  },

  // 上下文构成（含服务端自动压缩预算 context_budget_ratio）
  async getContextInfo(): Promise<{ compaction?: { context_budget_ratio?: number } }> {
    return request("/api/v1/context")
  },

  // Audit 审计日志(安全操作留痕,倒序)
  async getAudit(tail = 100): Promise<{ items: any[] }> {
    return request(`/api/v1/audit?tail=${tail}`)
  },

  async reportAudit(payload: {
    action: string
    detail?: Record<string, any>
    result?: string
  }): Promise<any> {
    return request("/api/v1/audit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
  },

  // Interactive Questions (多选 + 自定义文本输入)
  async getQuestions(sessionId?: string): Promise<InteractiveQuestionItem[]> {
    const q = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : ""
    const res = await request<any>(`/api/v1/questions${q}`)
    return res.items || res.questions || []
  },

  async answerQuestion(
    questionId: string,
    payload: { selected_id?: string; custom_text?: string; cancelled?: boolean }
  ): Promise<any> {
    return request(`/api/v1/questions/${encodeURIComponent(questionId)}/answer`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
  },

  // Local Permission Mode (4 档权限: request_review / default / auto / turbo)
  async getPermissionMode(): Promise<{
    permission_mode: LocalPermissionMode
    meta?: Record<string, any>
    modes?: Array<Record<string, any>>
  }> {
    return request("/api/v1/settings/permissions")
  },

  async setPermissionMode(permissionMode: LocalPermissionMode): Promise<any> {
    return request("/api/v1/settings/permissions", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ permission_mode: permissionMode }),
    })
  },

  // Project Constraints Overlay (市政约束后端同步与经验冲突抉择)
  async getConstraints(): Promise<ProjectConstraintsResponse> {
    return request<ProjectConstraintsResponse>("/api/v1/settings/constraints")
  },

  async saveConstraints(payload: Record<string, any>): Promise<ProjectConstraintsResponse> {
    return request<ProjectConstraintsResponse>("/api/v1/settings/constraints", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
  },

  async resetConstraints(): Promise<ProjectConstraintsResponse> {
    return request<ProjectConstraintsResponse>("/api/v1/settings/constraints", {
      method: "DELETE",
    })
  },

  // ---- Unified RunProjection / Policy / 8+5 Gates / Phase 4 Precision Endpoints ----
  async getSessionProjection(sessionId: string): Promise<RunProjectionSnapshot> {
    return request<RunProjectionSnapshot>(`/api/v1/sessions/${encodeURIComponent(sessionId)}/projection`)
  },

  async getMunicipalPolicy(sessionId: string, offline = false): Promise<{
    session_id: string
    policy: { allowed_actions: string[]; forbidden_actions: Array<{ action: string; reason: string; gate_id: string }>; required_human_actions: string[]; can_claim_success: boolean }
    gate_rail: GatePillItem[]
    gate_receipts: GateReceiptItem[]
    gate_interceptions?: { totals: Record<string, number>; by_gate: Record<string, Record<string, number>> }
  }> {
    return request(`/api/v1/municipal/${encodeURIComponent(sessionId)}/policy?offline=${offline ? "true" : "false"}`)
  },

  async reconfirmMunicipalLocks(
    sessionId: string,
    body: { base_revision: number; candidate_sha256: string; decisions: Record<string, "keep" | "unlock"> },
  ): Promise<{ state: MunicipalState }> {
    return request(`/api/v1/municipal/${encodeURIComponent(sessionId)}/locks/reconfirm`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })
  },

  async optimizeMunicipalGlobal(
    sessionId: string,
    body: { allow_tier2_encasement?: boolean; max_burial_depth_m?: number; max_drop_height_m?: number } = {},
  ): Promise<Record<string, any>> {
    return request(`/api/v1/municipal/${encodeURIComponent(sessionId)}/optimize-global`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })
  },

  async sandboxBranchMunicipal(sessionId: string, body: Record<string, any> = {}): Promise<Record<string, any>> {
    return request(`/api/v1/municipal/${encodeURIComponent(sessionId)}/sandbox-branch`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })
  },

  async checkMunicipalHydraulics(sessionId: string, body: Record<string, any> = {}): Promise<Record<string, any>> {
    return request(`/api/v1/municipal/${encodeURIComponent(sessionId)}/hydraulic-check`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })
  },

  async prepareVisualQa(sessionId: string, body: Record<string, any> = {}): Promise<Record<string, any>> {
    return request(`/api/v1/municipal/${encodeURIComponent(sessionId)}/visual-qa`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })
  },

  async listExperience(stage?: "S0" | "S1" | "S2" | "RETIRED"): Promise<{ records: Array<Record<string, any>> }> {
    const q = stage ? `?stage=${encodeURIComponent(stage)}` : ""
    return request(`/api/v1/experience${q}`)
  },

  async promoteExperience(
    recordId: string,
    body: { confirmed_by: string; confirmation_note?: string; verified_task_id?: string; replay_verified?: boolean },
  ): Promise<Record<string, any>> {
    return request(`/api/v1/experience/${encodeURIComponent(recordId)}/promote`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })
  },
}
