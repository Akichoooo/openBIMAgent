import type { MunicipalState, MunicipalVisualIssue } from "@/services/api"
import type { Point3 } from "./sceneGeometry"
import type { RevisionSnapshot } from "./VersionTrack"

export interface MunicipalProblemItem {
  id: string
  kind: "blocking" | "unresolved" | "visual"
  ruleId: string
  title: string
  detail: string
  measured?: unknown
  required?: unknown
  unit?: string
  objectIds: string[]
  parameterPaths: string[]
  canQuickResolveBurial?: boolean
  obstacleId?: string
}

export function extractMunicipalProblems(state: MunicipalState | null): {
  items: MunicipalProblemItem[]
  blockingCount: number
  unresolvedCount: number
  visualCount: number
  issueObjectIds: Set<string>
  warningObjectIds: Set<string>
  lockedObjectIds: Set<string>
} {
  const items: MunicipalProblemItem[] = []
  const issueObjectIds = new Set<string>()
  const warningObjectIds = new Set<string>()
  const lockedObjectIds = new Set<string>()

  if (state) {
    for (const lock of state.locks || []) {
      const m = /^\/(nodes|segments)\/(\d+)/.exec(lock.path || "")
      if (m) {
        const list = state.candidate?.[m[1]]
        const entry = Array.isArray(list) ? list[Number(m[2])] : null
        const objId = entry?.node_id || entry?.segment_id
        if (objId) lockedObjectIds.add(String(objId))
      }
    }

    const rawIssues = state.validation?.issues || []
    rawIssues.forEach((raw: any, idx: number) => {
      if (!raw || raw.status === "pass" || raw.severity === "info" || raw.exception_applied) return
      const objs: string[] = Array.isArray(raw.object_ids) ? raw.object_ids.map(String) : []
      const isUnresolved = raw.status === "unknown" || raw.rule_id === "MU-CLEAR-UNRESOLVED"
      const ruleId = String(raw.rule_id || raw.check_name || "RULE")
      const detail = String(raw.detail || "")
      const missingBurial = detail.includes("burial_method")
      const obstacleId = objs.find((id) => id.startsWith("OB-")) || (/障碍物\s*['"]([A-Za-z0-9_-]+)['"]/.exec(detail)?.[1])

      if (isUnresolved) {
        objs.forEach((id) => warningObjectIds.add(id))
      } else {
        objs.forEach((id) => issueObjectIds.add(id))
      }

      items.push({
        id: String(raw.issue_id || `${ruleId}-${idx}`),
        kind: isUnresolved ? "unresolved" : "blocking",
        ruleId,
        title: `${objs.join("、") || "管网"} · ${isUnresolved ? "待补充工程条件" : ruleId}`,
        detail,
        measured: raw.measured_value,
        required: raw.required_value,
        unit: raw.unit,
        objectIds: objs,
        parameterPaths: raw.field_path ? [String(raw.field_path)] : [],
        canQuickResolveBurial: isUnresolved && missingBurial && !!obstacleId,
        obstacleId,
      })
    })

    const visualIssues: MunicipalVisualIssue[] = state.visual?.issues || []
    visualIssues.forEach((vi, idx) => {
      const objs = Array.isArray(vi.object_ids) ? vi.object_ids.map(String) : []
      if (vi.severity === "error") objs.forEach((id) => issueObjectIds.add(id))
      items.push({
        id: `visual-${idx}`,
        kind: "visual",
        ruleId: vi.view_id ? `VLM(${vi.view_id})` : "VLM",
        title: `${objs.join("、") || "视觉疑点"} · ${vi.view_id || "三视图"}`,
        detail: String(vi.description || vi.evidence || ""),
        objectIds: objs,
        parameterPaths: Array.isArray(vi.parameter_paths) ? vi.parameter_paths.map(String) : [],
      })
    })
  }

  return {
    items,
    blockingCount: items.filter((i) => i.kind === "blocking").length,
    unresolvedCount: items.filter((i) => i.kind === "unresolved").length,
    visualCount: items.filter((i) => i.kind === "visual").length,
    issueObjectIds,
    warningObjectIds,
    lockedObjectIds,
  }
}

export function findFocusPointForIds(irData: any, candidate: any, objectIds: string[]): Point3 | null {
  if (!objectIds.length) return null
  const targets = new Set(objectIds)

  // Prefer obstacle center if one of the objectIds is an obstacle
  const obstacles = irData?.preview_collision_context?.obstacles ?? candidate?.collision_context?.obstacles ?? []
  for (const o of Array.isArray(obstacles) ? obstacles : []) {
    if (!targets.has(String(o.obstacle_id))) continue
    if (o.kind === "aabb" && o.min_corner && o.max_corner) {
      return [
        (Number(o.min_corner.x_m) + Number(o.max_corner.x_m)) / 2,
        (Number(o.min_corner.y_m) + Number(o.max_corner.y_m)) / 2,
        (Number(o.min_corner.z_m) + Number(o.max_corner.z_m)) / 2,
      ]
    }
    if (o.start_center && o.end_center) {
      return [
        (Number(o.start_center.x_m) + Number(o.end_center.x_m)) / 2,
        (Number(o.start_center.y_m) + Number(o.end_center.y_m)) / 2,
        (Number(o.start_center.z_m) + Number(o.end_center.z_m)) / 2,
      ]
    }
  }

  // Segment midpoint in IR
  for (const s of Array.isArray(irData?.segments) ? irData.segments : []) {
    if (!targets.has(String(s.segment_id ?? s.id))) continue
    const cl = Array.isArray(s.centerline) ? s.centerline : []
    if (cl.length >= 2) {
      const a = cl[0], b = cl[cl.length - 1]
      const ax = Number(a.x_m ?? a[0]), ay = Number(a.y_m ?? a[1]), az = Number(a.z_m ?? a[2])
      const bx = Number(b.x_m ?? b[0]), by = Number(b.y_m ?? b[1]), bz = Number(b.z_m ?? b[2])
      if ([ax, ay, az, bx, by, bz].every(Number.isFinite)) {
        return [(ax + bx) / 2, (ay + by) / 2, (az + bz) / 2]
      }
    }
  }

  // Node position in IR / candidate
  for (const n of Array.isArray(irData?.nodes) ? irData.nodes : []) {
    if (!targets.has(String(n.node_id ?? n.id))) continue
    const p = n.position || n
    const x = Number(p.x_m ?? p[0]), y = Number(p.y_m ?? p[1]), z = Number(p.z_m ?? n.ground_elevation_m ?? 0)
    if ([x, y, z].every(Number.isFinite)) return [x, y, z]
  }
  for (const n of Array.isArray(candidate?.nodes) ? candidate.nodes : []) {
    if (!targets.has(String(n.node_id))) continue
    const x = Number(n.x_m), y = Number(n.y_m), z = Number(n.invert_anchor_m ?? n.ground_elevation_m ?? 0)
    if ([x, y, z].every(Number.isFinite)) return [x, y, z]
  }
  return null
}

function setByPointer(obj: any, pointer: string, value: any): void {
  const tokens = pointer.split("/").slice(1).map((t) => t.replace(/~1/g, "/").replace(/~0/g, "~"))
  if (!tokens.length) return
  let cur = obj
  for (let i = 0; i < tokens.length - 1; i++) {
    const key = /^\d+$/.test(tokens[i]) ? Number(tokens[i]) : tokens[i]
    cur = cur?.[key]
    if (cur == null) return
  }
  const last = /^\d+$/.test(tokens[tokens.length - 1]) ? Number(tokens[tokens.length - 1]) : tokens[tokens.length - 1]
  if (cur != null) cur[last] = value
}

function finiteNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null
}

function positiveNumber(value: unknown): number | null {
  const n = finiteNumber(value)
  return n !== null && n > 0 ? n : null
}

/** Build a SceneGeometry-compatible Ghost Diff preview IR without fabricating physical dimensions. */
export function buildPreviewIrFromPatches(
  candidate: any,
  patches: { path: string; value: any }[],
  baseIr?: any
): any | null {
  if (!candidate || !Array.isArray(patches) || patches.length === 0) return null
  try {
    const draft = structuredClone(candidate)
    for (const p of patches) setByPointer(draft, p.path, p.value)
    return buildIrFromCandidate(draft, baseIr, candidate)
  } catch {
    return null
  }
}

/**
 * 由候选（candidate）推导可绘制的 IR，只使用候选里真实存在的字段：
 * 内/外径缺失时退化为参考线，绝不把 DN 当外径，也绝不补造高程。
 * originalCandidate 用于判定哪些管段被补丁改动（预览只画改动段）。
 */
/**
 * 解析市政模型在画布（2D / 纵断面 / 3D）上的展示几何：
 * 1. 校核通过时优先使用真实 compiled_ir（实体几何）；
 * 2. 校核未通过（compiled_ir 为 null，存在待修正问题）时，回退到候选草稿 candidate 的全量预览几何，
 *    避免「越有问题需要看图定位，画布越空白」；仅使用真实坐标、锚点标高与坡度推算，绝不编造尺寸/标高，
 *    并通过 preview_from_candidate 标记供界面如实提示。
 */
export function resolveMunicipalDisplayIr(state: MunicipalState | null | undefined): any | null {
  if (!state) return null
  const collision = state.candidate?.collision_context
  if (state.validation?.compiled_ir) {
    return { ...state.validation.compiled_ir, preview_collision_context: collision }
  }
  if (!state.candidate) return null
  const draftIr = buildIrFromCandidate(state.candidate)
  if (!draftIr) return null
  return { ...draftIr, preview_from_candidate: true, preview_collision_context: collision }
}

export function buildIrFromCandidate(candidate: any, baseIr?: any, originalCandidate?: any): any | null {
  if (!candidate) return null
  try {
    const draft = candidate
    const nodesList: any[] = Array.isArray(draft.nodes) ? draft.nodes : []
    const segsList: any[] = Array.isArray(draft.segments) ? draft.segments : []

    const baseNodeInvert = new Map<string, number>()
    for (const bn of Array.isArray(baseIr?.nodes) ? baseIr.nodes : []) {
      const id = String(bn.node_id ?? bn.id ?? "")
      const inv = finiteNumber(bn.ports?.[0]?.position?.z_m ?? bn.invert_elevation_m ?? bn.position?.z_m)
      if (id && inv !== null) baseNodeInvert.set(id, inv)
    }

    const zMap = new Map<string, number>()
    const nodeById = new Map<string, any>()
    for (const n of nodesList) {
      const nid = String(n.node_id)
      nodeById.set(nid, n)
      const anchor = finiteNumber(n.invert_anchor_m)
      if (anchor !== null) zMap.set(nid, anchor)
    }

    // Propagate downstream invert only when design_slope is an explicit finite number (including 0)
    for (let pass = 0; pass < segsList.length; pass++) {
      for (const s of segsList) {
        const a = nodeById.get(String(s.start_node_id))
        const b = nodeById.get(String(s.end_node_id))
        if (!a || !b) continue
        const za = zMap.get(String(a.node_id))
        const slope = finiteNumber(s.design_slope)
        const ax = finiteNumber(a.x_m), ay = finiteNumber(a.y_m)
        const bx = finiteNumber(b.x_m), by = finiteNumber(b.y_m)
        if (za != null && slope !== null && ax !== null && ay !== null && bx !== null && by !== null && !zMap.has(String(b.node_id))) {
          const len = Math.hypot(bx - ax, by - ay)
          zMap.set(String(b.node_id), za - len * slope)
        }
      }
    }

    // Fallback for untouched nodes using known baseIr invert elevation (never invent magic constants)
    for (const n of nodesList) {
      const nid = String(n.node_id)
      if (!zMap.has(nid) && baseNodeInvert.has(nid)) {
        zMap.set(nid, baseNodeInvert.get(nid)!)
      }
    }

    const origNodeById = new Map<string, any>()
    const origSource = originalCandidate ?? candidate
    for (const on of Array.isArray(origSource.nodes) ? origSource.nodes : []) {
      origNodeById.set(String(on.node_id), on)
    }
    const origSegById = new Map<string, any>()
    for (const os of Array.isArray(origSource.segments) ? origSource.segments : []) {
      origSegById.set(String(os.segment_id), os)
    }

    const irNodes = nodesList
      .map((n) => {
        const x = finiteNumber(n.x_m), y = finiteNumber(n.y_m)
        const z = zMap.get(String(n.node_id)) ?? finiteNumber(n.ground_elevation_m)
        if (x === null || y === null || z === null) return null
        return {
          node_id: n.node_id,
          position: { x_m: x, y_m: y, z_m: z },
          ground_elevation_m: finiteNumber(n.ground_elevation_m),
          invert_elevation_m: zMap.get(String(n.node_id)) ?? null,
        }
      })
      .filter(Boolean)

    const buildIrSeg = (s: any) => {
      const a = nodeById.get(String(s.start_node_id))
      const b = nodeById.get(String(s.end_node_id))
      if (!a || !b) return null
      const ax = finiteNumber(a.x_m), ay = finiteNumber(a.y_m)
      const bx = finiteNumber(b.x_m), by = finiteNumber(b.y_m)
      const za = zMap.get(String(a.node_id)) ?? finiteNumber(a.ground_elevation_m)
      const zb = zMap.get(String(b.node_id)) ?? finiteNumber(b.ground_elevation_m)
      if (ax === null || ay === null || bx === null || by === null || za === null || zb === null) return null
      const inner = positiveNumber(s.inner_diameter_mm)
      const outer = positiveNumber(s.outer_diameter_mm)
      const useAxis = inner !== null
      const offset = useAxis ? inner / 2000 : 0
      return {
        segment_id: s.segment_id,
        centerline_reference: useAxis ? "axis" : "invert",
        inner_diameter_mm: inner,
        outer_diameter_mm: outer,
        diameter_mm: positiveNumber(s.diameter_mm),
        centerline: [
          { x_m: ax, y_m: ay, z_m: za + offset },
          { x_m: bx, y_m: by, z_m: zb + offset },
        ],
      }
    }

    const segChanged = (s: any): boolean => {
      const orig = origSegById.get(String(s.segment_id))
      if (!orig) return true
      if (JSON.stringify(orig) !== JSON.stringify(s)) return true
      const oa = origNodeById.get(String(s.start_node_id))
      const ob = origNodeById.get(String(s.end_node_id))
      const na = nodeById.get(String(s.start_node_id))
      const nb = nodeById.get(String(s.end_node_id))
      return JSON.stringify(oa) !== JSON.stringify(na) || JSON.stringify(ob) !== JSON.stringify(nb)
    }

    const changedSegs = segsList.filter(segChanged).map(buildIrSeg).filter(Boolean)
    const irSegs = changedSegs.length > 0 ? changedSegs : segsList.map(buildIrSeg).filter(Boolean)
    return { protocol_version: "1.1", nodes: irNodes, segments: irSegs }
  } catch {
    return null
  }
}

function isMunicipalCandidateObject(parsed: any): parsed is Record<string, any> {
  return Boolean(
    parsed &&
      typeof parsed === "object" &&
      !Array.isArray(parsed) &&
      Array.isArray(parsed.nodes) &&
      Array.isArray(parsed.segments) &&
      parsed.nodes.length > 0 &&
      parsed.segments.length > 0
  )
}

export interface ProblemHint {
  title: string
  action: string
}

const FIELD_HINT: Record<string, ProblemHint> = {
  surface_context: {
    title: "地面附着类型缺失或非法",
    action: "后端只接受「车行道 driveway」或「人行道 sidewalk」，请在管段就地处置卡的「地表条件」下拉中选择",
  },
  burial_method: {
    title: "敷设方式缺失或非法",
    action: "可选「直埋 direct_buried」或「穿管/管沟 conduit」，可在问题卡一键补充",
  },
  inner_diameter_mm: {
    title: "缺少真实内径",
    action: "DN 只是公称值，必须提供真实内径（IR 1.1），不能把 DN 当外径",
  },
  outer_diameter_mm: {
    title: "缺少真实外径",
    action: "需提供外径，或「内径 + 壁厚」；DN 不能代替外径",
  },
  wall_thickness_mm: {
    title: "缺少壁厚",
    action: "需提供壁厚，或直接给出内外径",
  },
  design_slope: {
    title: "设计坡度缺失或非法",
    action: "请在管段就地处置卡填写有限数值（重力管需为正坡）",
  },
  ground_elevation_m: {
    title: "缺少地面标高",
    action: "请在检查井就地处置卡填写地面标高（m）",
  },
  invert_anchor_m: {
    title: "缺少管底锚点",
    action: "可填写管底锚点，或留空由设计坡度顺坡推算",
  },
}

/**
 * 后端契约报错（INPUT-CONTRACT / NETWORK-CONTRACT）原文是英文 Pydantic 文案，
 * 这里给出中文可操作提示；原文仍保留为次要行，不做伪造翻译。
 */
export function problemHint(prob: MunicipalProblemItem): ProblemHint | null {
  const path = prob.parameterPaths[0] || ""
  const field = path.split("/").filter(Boolean).pop() || ""
  if (prob.ruleId === "INPUT-CONTRACT" || prob.ruleId === "NETWORK-CONTRACT") {
    const known = FIELD_HINT[field]
    if (known) return known
    if (/field required/i.test(prob.detail)) {
      return {
        title: `必填字段缺失：${field || "未知字段"}`,
        action: `请补齐 ${path || "该字段"} 后重新校核`,
      }
    }
    return {
      title: `字段取值不合法：${field || "未知字段"}`,
      action: "请按候选契约修正该字段；后端英文原文见下方次要行",
    }
  }
  if (prob.ruleId === "MU-DRAIN-004") {
    return {
      title: "设计坡度不满足规范下限",
      action: "请调大设计坡度至规范允许的最小值以上",
    }
  }
  return null
}

/** Detect if an assistant text response contains a raw municipal JSON candidate. */
export function extractMunicipalCandidateFromReply(text: string): Record<string, any> | null {
  if (!text || !text.includes("\"nodes\"") || !text.includes("\"segments\"")) return null

  // 1. Prefer fenced code blocks (scan from last to first for final answer)
  const fenceMatches = Array.from(text.matchAll(/```(?:json)?\s*([\s\S]*?)```/gi))
  for (let i = fenceMatches.length - 1; i >= 0; i--) {
    const candidateStr = fenceMatches[i][1]?.trim()
    if (!candidateStr || !candidateStr.startsWith("{")) continue
    try {
      const parsed = JSON.parse(candidateStr)
      if (isMunicipalCandidateObject(parsed)) return parsed
    } catch {
      // continue to next block
    }
  }

  // 2. Fallback: string-aware balanced-brace JSON object scanner
  let depth = 0
  let inString = false
  let escaped = false
  let objStart = -1
  let latestValid: Record<string, any> | null = null
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]
    if (inString) {
      if (escaped) {
        escaped = false
      } else if (ch === "\\") {
        escaped = true
      } else if (ch === "\"") {
        inString = false
      }
      continue
    }
    if (ch === "\"") {
      inString = true
    } else if (ch === "{") {
      if (depth === 0) objStart = i
      depth++
    } else if (ch === "}" && depth > 0) {
      depth--
      if (depth === 0 && objStart >= 0) {
        const snippet = text.slice(objStart, i + 1)
        if (snippet.includes("\"nodes\"") && snippet.includes("\"segments\"")) {
          try {
            const parsed = JSON.parse(snippet)
            if (isMunicipalCandidateObject(parsed)) latestValid = parsed
          } catch {
            // ignore non-JSON braces
          }
        }
        objStart = -1
      }
    }
  }
  return latestValid
}

/**
 * 从当前会话的 MunicipalState.history 与内存实时快照合并生成版本轨道列表。
 * 绝不跨会话复用快照，也绝不为 history 未记录合规结论的版本伪造问题数/可执行状态。
 */
export function hydrateSnapshotsFromState(
  state: MunicipalState | null,
  liveRevisions: Record<number, RevisionSnapshot> = {}
): RevisionSnapshot[] {
  if (!state?.session_id) return []
  const byRev = new Map<number, RevisionSnapshot>()

  const history = Array.isArray(state.history) ? state.history : []
  for (const entry of history) {
    if (!entry || typeof entry.revision !== "number" || !Number.isFinite(entry.revision)) continue
    if (!entry.candidate || typeof entry.candidate !== "object") continue
    const rev = Number(entry.revision)
    const patchList = Array.isArray(entry.patches)
      ? entry.patches
      : Array.isArray(entry.applied_patches)
        ? entry.applied_patches
        : null
    byRev.set(rev, {
      revision: rev,
      candidate: entry.candidate,
      compiled_ir: null,
      problems: Array.isArray(entry.after_failures) ? entry.after_failures.length : null,
      executable: null,
      patchCount: patchList ? patchList.length : undefined,
      at: String(entry.at || ""),
      action: String(entry.action || ""),
      source: String(entry.source || ""),
    })
  }

  for (const [revKey, liveSnap] of Object.entries(liveRevisions)) {
    const rev = Number(revKey)
    if (!Number.isFinite(rev) || !liveSnap) continue
    const histSnap = byRev.get(rev)
    byRev.set(rev, {
      ...liveSnap,
      patchCount: liveSnap.patchCount ?? histSnap?.patchCount,
    })
  }

  const currentRev = Number(state.revision)
  if (Number.isFinite(currentRev) && state.candidate) {
    const matchingHist = [...history].reverse().find((h) => h && Number(h.revision) === currentRev)
    const patchList = Array.isArray(matchingHist?.patches)
      ? matchingHist.patches
      : Array.isArray(matchingHist?.applied_patches)
        ? matchingHist.applied_patches
        : null
    const existing = byRev.get(currentRev)
    byRev.set(currentRev, {
      revision: currentRev,
      candidate: state.candidate,
      compiled_ir: state.validation?.compiled_ir ?? existing?.compiled_ir ?? null,
      problems: extractMunicipalProblems(state).items.length,
      executable: !!state.validation?.executable,
      patchCount: existing?.patchCount ?? (patchList ? patchList.length : undefined),
      at: String(matchingHist?.at || existing?.at || ""),
      action: String(matchingHist?.action || existing?.action || ""),
      source: String(matchingHist?.source || existing?.source || ""),
    })
  }

  return Array.from(byRev.values()).sort((a, b) => a.revision - b.revision)
}

export interface CandidateParamDiff {
  id: string
  objectId: string
  objectKind: "node" | "segment" | "obstacle"
  field: string
  fieldLabel: string
  before: string
  after: string
}

const ENUM_DIFF_LABELS: Record<string, Record<string, string>> = {
  node_type: { manhole: "检查井", junction: "汇流节点", outlet: "出口", inlet: "入口", terminal: "末端" },
  surface_context: { driveway: "车行道", sidewalk: "人行道" },
  burial_method: { direct_buried: "直埋", conduit: "套管" },
  material: { concrete: "混凝土", hdpe: "HDPE", ductile_iron: "球墨铸铁" },
}

function formatDiffValue(field: string, val: unknown, unit = ""): string {
  if (val === null || val === undefined || val === "") return "未填"
  const enumMap = ENUM_DIFF_LABELS[field]
  if (enumMap && typeof val === "string" && enumMap[val]) return enumMap[val]
  if (typeof val === "number" && Number.isFinite(val)) {
    const clean = String(Number(val.toFixed(6)))
    return unit ? `${clean} ${unit}` : clean
  }
  const text = String(val)
  return unit ? `${text} ${unit}` : text
}

function valuesEqualForDiff(a: unknown, b: unknown): boolean {
  if ((a === null || a === undefined || a === "") && (b === null || b === undefined || b === "")) return true
  if (typeof a === "number" && typeof b === "number" && Number.isFinite(a) && Number.isFinite(b)) {
    return Math.abs(a - b) < 1e-9
  }
  return a === b
}

function collectObjectFieldDiffs(
  out: CandidateParamDiff[],
  objectKind: "node" | "segment" | "obstacle",
  objectId: string,
  beforeObj: any,
  afterObj: any,
  fields: ReadonlyArray<readonly [string, string, string]>
) {
  for (const [field, fieldLabel, unit] of fields) {
    const a = beforeObj?.[field]
    const b = afterObj?.[field]
    if (valuesEqualForDiff(a, b)) continue
    out.push({
      id: `${objectKind}:${objectId}:${field}`,
      objectId,
      objectKind,
      field,
      fieldLabel,
      before: formatDiffValue(field, a, unit),
      after: formatDiffValue(field, b, unit),
    })
  }
}

/** 对比两个版本的 candidate，生成「构件 · 字段 · 旧值 → 新值」差异列表（空值如实显示为未填）。 */
export function diffCandidates(beforeCandidate: any, afterCandidate: any): CandidateParamDiff[] {
  if (!beforeCandidate && !afterCandidate) return []
  const out: CandidateParamDiff[] = []

  const nodeFields = [
    ["node_type", "节点类型", ""],
    ["x_m", "X 坐标", "m"],
    ["y_m", "Y 坐标", "m"],
    ["ground_elevation_m", "地面标高", "m"],
    ["invert_anchor_m", "管底标高", "m"],
    ["connection_radius_m", "连接半径", "m"],
  ] as const

  const segFields = [
    ["start_node_id", "上游节点", ""],
    ["end_node_id", "下游节点", ""],
    ["design_slope", "坡度", "m/m"],
    ["inner_diameter_mm", "实际内径", "mm"],
    ["outer_diameter_mm", "实际外径", "mm"],
    ["diameter_mm", "名义管径", "mm"],
    ["surface_context", "地表条件", ""],
    ["material", "管材", ""],
  ] as const

  const obsFields = [
    ["burial_method", "埋设方式", ""],
    ["category", "障碍物类别", ""],
  ] as const

  const diffGroup = (
    objectKind: "node" | "segment" | "obstacle",
    beforeList: any[],
    afterList: any[],
    idKey: string,
    fields: ReadonlyArray<readonly [string, string, string]>,
    extra?: (id: string, a: any, b: any) => void
  ) => {
    const bMap = new Map<string, any>()
    for (const item of Array.isArray(beforeList) ? beforeList : []) {
      const id = item?.[idKey] ? String(item[idKey]) : ""
      if (id) bMap.set(id, item)
    }
    const aMap = new Map<string, any>()
    for (const item of Array.isArray(afterList) ? afterList : []) {
      const id = item?.[idKey] ? String(item[idKey]) : ""
      if (id) aMap.set(id, item)
    }
    const orderedIds = Array.from(new Set([...aMap.keys(), ...bMap.keys()]))
    for (const id of orderedIds) {
      const a = bMap.get(id)
      const b = aMap.get(id)
      if (!a && b) {
        out.push({ id: `${objectKind}:${id}:__added`, objectId: id, objectKind, field: "__added", fieldLabel: "构件状态", before: "无", after: "新增" })
        continue
      }
      if (a && !b) {
        out.push({ id: `${objectKind}:${id}:__removed`, objectId: id, objectKind, field: "__removed", fieldLabel: "构件状态", before: "存在", after: "已删除" })
        continue
      }
      if (a && b) {
        collectObjectFieldDiffs(out, objectKind, id, a, b, fields)
        extra?.(id, a, b)
      }
    }
  }

  diffGroup("node", beforeCandidate?.nodes, afterCandidate?.nodes, "node_id", nodeFields)
  diffGroup("segment", beforeCandidate?.segments, afterCandidate?.segments, "segment_id", segFields)
  diffGroup(
    "obstacle",
    beforeCandidate?.collision_context?.obstacles,
    afterCandidate?.collision_context?.obstacles,
    "obstacle_id",
    obsFields,
    (id, a, b) => {
      for (const [corner, cornerLabel] of [["min_corner", "最小"], ["max_corner", "最大"]] as const) {
        for (const axis of ["x_m", "y_m", "z_m"] as const) {
          const av = a?.[corner]?.[axis]
          const bv = b?.[corner]?.[axis]
          if (valuesEqualForDiff(av, bv)) continue
          out.push({
            id: `obstacle:${id}:${corner}.${axis}`,
            objectId: id,
            objectKind: "obstacle",
            field: `${corner}.${axis}`,
            fieldLabel: `${cornerLabel} ${axis[0].toUpperCase()}`,
            before: formatDiffValue(axis, av, "m"),
            after: formatDiffValue(axis, bv, "m"),
          })
        }
      }
    }
  )

  return out
}
