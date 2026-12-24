import { describe, expect, it } from "vitest"
import {
  buildPreviewIrFromPatches,
  diffCandidates,
  extractMunicipalCandidateFromReply,
  extractMunicipalProblems,
  resolveMunicipalDisplayIr,
  hydrateSnapshotsFromState,
} from "./municipalHelpers"
import { parseSceneGeometry } from "./sceneGeometry"
import type { MunicipalState } from "@/services/api"

describe("municipalHelpers regressions", () => {
  it("extracts JSON candidate from fenced markdown even when prose contains braces", () => {
    const reply = [
      "根据规范公式 {i = Δh / L} 校验结果如下：",
      "```json",
      JSON.stringify({
        nodes: [
          { node_id: "MH-1", x_m: 0, y_m: 0, ground_elevation_m: 11, invert_anchor_m: 9.5 },
          { node_id: "MH-2", x_m: 20, y_m: 0, ground_elevation_m: 11, invert_anchor_m: null },
        ],
        segments: [
          { segment_id: "P-1", start_node_id: "MH-1", end_node_id: "MH-2", diameter_mm: 300, design_slope: 0.005 },
        ],
      }),
      "```",
      "附加说明：{仅用于示意}",
    ].join("\n")

    const extracted = extractMunicipalCandidateFromReply(reply)
    expect(extracted).not.toBeNull()
    expect(extracted?.nodes).toHaveLength(2)
    expect(extracted?.segments).toHaveLength(1)
  })

  it("does not fabricate missing physical diameters or slope in Ghost Diff preview IR", () => {
    const candidate = {
      nodes: [
        { node_id: "MH-1", x_m: 0, y_m: 0, ground_elevation_m: 11, invert_anchor_m: 9.5 },
        { node_id: "MH-2", x_m: 20, y_m: 0, ground_elevation_m: 11, invert_anchor_m: null },
      ],
      segments: [
        {
          segment_id: "P-1",
          start_node_id: "MH-1",
          end_node_id: "MH-2",
          diameter_mm: 300,
          inner_diameter_mm: null,
          outer_diameter_mm: null,
          design_slope: 0.005,
        },
      ],
    }

    const previewIr = buildPreviewIrFromPatches(candidate, [
      { path: "/segments/0/design_slope", value: 0.008 },
    ])
    expect(previewIr).not.toBeNull()
    expect(previewIr.segments).toHaveLength(1)
    expect(previewIr.segments[0].inner_diameter_mm).toBeNull()
    expect(previewIr.segments[0].outer_diameter_mm).toBeNull()

    const parsed = parseSceneGeometry(previewIr)
    expect(parsed.pipes).toHaveLength(1)
    expect(parsed.pipes[0].solid).toBe(false)
    // Downstream invert should reflect 9.5 - 20 * 0.008 = 9.34
    expect(parsed.pipes[0].points[1][2]).toBeCloseTo(9.34, 4)
  })

  it("emits only changed segments into Ghost Diff preview when other segments are untouched", () => {
    const candidate = {
      nodes: [
        { node_id: "MH-1", x_m: 0, y_m: 0, ground_elevation_m: 11, invert_anchor_m: 9.5 },
        { node_id: "MH-2", x_m: 20, y_m: 0, ground_elevation_m: 11, invert_anchor_m: 9.4 },
        { node_id: "MH-3", x_m: 40, y_m: 0, ground_elevation_m: 11, invert_anchor_m: 9.3 },
      ],
      segments: [
        { segment_id: "P-1", start_node_id: "MH-1", end_node_id: "MH-2", diameter_mm: 300, inner_diameter_mm: 300, outer_diameter_mm: 360, design_slope: 0.005 },
        { segment_id: "P-2", start_node_id: "MH-2", end_node_id: "MH-3", diameter_mm: 300, inner_diameter_mm: 300, outer_diameter_mm: 360, design_slope: 0.005 },
      ],
    }

    const previewIr = buildPreviewIrFromPatches(candidate, [
      { path: "/segments/1/design_slope", value: 0.01 },
    ])
    expect(previewIr?.segments.map((s: any) => s.segment_id)).toEqual(["P-2"])
  })

  it("extracts blocking, unresolved, and locked object IDs accurately", () => {
    const summary = extractMunicipalProblems({
      session_id: "s1",
      revision: 1,
      requirement_revision: 1,
      candidate_sha256: "abc",
      review_token: "tok",
      candidate: {
        nodes: [{ node_id: "MH-1" }],
        segments: [{ segment_id: "P-1" }],
      },
      validation: {
        executable: false,
        compiled_ir: null,
        issues: [
          { rule_id: "MU-CLASH-001", status: "fail", severity: "error", object_ids: ["P-1"], detail: "clash" },
          { rule_id: "MU-CLEAR-UNRESOLVED", status: "unknown", severity: "warning", object_ids: ["OB-1"], detail: "missing burial_method" },
        ],
      },
      locks: [{ path: "/nodes/0/ground_elevation_m", value: 11 }],
      proposal: null,
      confirmation: null,
      visual: null,
      delivery: {},
      history: [],
    })
    expect(summary.blockingCount).toBe(1)
    expect(summary.unresolvedCount).toBe(1)
    expect(summary.lockedObjectIds.has("MH-1")).toBe(true)
    expect(summary.items[1].canQuickResolveBurial).toBe(true)
  })
})

function makeState(overrides: Partial<MunicipalState> = {}): MunicipalState {
  return {
    session_id: "sess-a",
    revision: 3,
    requirement_revision: 1,
    candidate_sha256: "sha-3",
    review_token: "tok-3",
    candidate: {
      nodes: [{ node_id: "MH-1", x_m: 0, y_m: 0, ground_elevation_m: 10, invert_anchor_m: 8 }],
      segments: [{ segment_id: "P-1", start_node_id: "MH-1", end_node_id: "MH-1", diameter_mm: 400 }],
      collision_context: null,
    },
    validation: {
      executable: true,
      compiled_ir: { nodes: [], segments: [] },
      issues: [],
    },
    locks: [],
    proposal: null,
    confirmation: null,
    visual: null,
    delivery: {},
    history: [
      {
        action: "save",
        source: "correction",
        revision: 1,
        at: "2026-12-10T10:00:00Z",
        candidate: {
          nodes: [{ node_id: "MH-1", x_m: 0, y_m: 0 }],
          segments: [{ segment_id: "P-1", start_node_id: "MH-1", end_node_id: "MH-1", diameter_mm: 300 }],
        },
      },
      {
        action: "repair",
        source: "visual_proposal",
        revision: 2,
        at: "2026-12-10T10:01:00Z",
        patches: [{ path: "/segments/0/diameter_mm", old_value: 300, value: 400 }],
        after_failures: ["MU-CLEAR-001"],
        candidate: {
          nodes: [{ node_id: "MH-1", x_m: 0, y_m: 0 }],
          segments: [{ segment_id: "P-1", start_node_id: "MH-1", end_node_id: "MH-1", diameter_mm: 400 }],
        },
      },
      {
        action: "auto_loop_complete",
        revision: 3,
        at: "2026-12-10T10:02:00Z",
        applied_patches: [{ path: "/segments/0/diameter_mm" }],
        candidate: {
          nodes: [{ node_id: "MH-1", x_m: 0, y_m: 0, ground_elevation_m: 10, invert_anchor_m: 8 }],
          segments: [{ segment_id: "P-1", start_node_id: "MH-1", end_node_id: "MH-1", diameter_mm: 400 }],
        },
      },
    ],
    ...overrides,
  }
}

describe("hydrateSnapshotsFromState", () => {
  it("returns empty snapshots when state is null (prevents cross-session leak)", () => {
    const staleLive = {
      1: {
        revision: 1,
        candidate: { nodes: [] },
        compiled_ir: null,
        problems: 2,
        executable: false,
        at: "2026-12-10T09:00:00Z",
        action: "save",
        source: "correction",
      },
    }
    expect(hydrateSnapshotsFromState(null, staleLive)).toEqual([])
  })

  it("hydrates historical revisions from state.history without fabricating unknown metrics", () => {
    const snaps = hydrateSnapshotsFromState(makeState())
    expect(snaps.map((s) => s.revision)).toEqual([1, 2, 3])

    expect(snaps[0].action).toBe("save")
    expect(snaps[0].problems).toBeNull()
    expect(snaps[0].executable).toBeNull()

    expect(snaps[1].action).toBe("repair")
    expect(snaps[1].problems).toBe(1)
    expect(snaps[1].executable).toBeNull()
    expect(snaps[1].patchCount).toBe(1)

    expect(snaps[2].executable).toBe(true)
    expect(snaps[2].problems).toBe(0)
    expect(snaps[2].patchCount).toBe(1)
    expect(snaps[2].compiled_ir).toEqual({ nodes: [], segments: [] })
  })
})

describe("diffCandidates", () => {
  it("reports node, segment, obstacle changes honestly without fabricating missing values", () => {
    const beforeCandidate = {
      nodes: [
        { node_id: "MH-1", node_type: "manhole", x_m: 0, y_m: 0, ground_elevation_m: 11, invert_anchor_m: 9.5 },
        { node_id: "MH-2", node_type: "manhole", x_m: 20, y_m: 0, ground_elevation_m: 11, invert_anchor_m: null },
      ],
      segments: [
        {
          segment_id: "P-1",
          start_node_id: "MH-1",
          end_node_id: "MH-2",
          diameter_mm: 300,
          inner_diameter_mm: null,
          outer_diameter_mm: 360,
          design_slope: 0.004,
          surface_context: "sidewalk",
        },
      ],
      collision_context: {
        obstacles: [{ obstacle_id: "OB-1", kind: "existing_pipe", burial_method: null }],
      },
    }

    const afterCandidate = {
      nodes: [
        { node_id: "MH-1", node_type: "manhole", x_m: 0, y_m: 0, ground_elevation_m: 11, invert_anchor_m: 9.4 },
        { node_id: "MH-2", node_type: "manhole", x_m: 20, y_m: 0, ground_elevation_m: 11, invert_anchor_m: null },
        { node_id: "MH-3", node_type: "outlet", x_m: 40, y_m: 0, ground_elevation_m: 10.5, invert_anchor_m: 8.8 },
      ],
      segments: [
        {
          segment_id: "P-1",
          start_node_id: "MH-1",
          end_node_id: "MH-2",
          diameter_mm: 300,
          inner_diameter_mm: 300,
          outer_diameter_mm: 360,
          design_slope: 0.008,
          surface_context: "driveway",
        },
      ],
      collision_context: {
        obstacles: [{ obstacle_id: "OB-1", kind: "existing_pipe", burial_method: "conduit" }],
      },
    }

    const diffs = diffCandidates(beforeCandidate, afterCandidate)
    expect(diffs).toEqual([
      {
        id: "node:MH-1:invert_anchor_m",
        objectId: "MH-1",
        objectKind: "node",
        field: "invert_anchor_m",
        fieldLabel: "管底标高",
        before: "9.5 m",
        after: "9.4 m",
      },
      {
        id: "node:MH-3:__added",
        objectId: "MH-3",
        objectKind: "node",
        field: "__added",
        fieldLabel: "构件状态",
        before: "无",
        after: "新增",
      },
      {
        id: "segment:P-1:design_slope",
        objectId: "P-1",
        objectKind: "segment",
        field: "design_slope",
        fieldLabel: "坡度",
        before: "0.004 m/m",
        after: "0.008 m/m",
      },
      {
        id: "segment:P-1:inner_diameter_mm",
        objectId: "P-1",
        objectKind: "segment",
        field: "inner_diameter_mm",
        fieldLabel: "实际内径",
        before: "未填",
        after: "300 mm",
      },
      {
        id: "segment:P-1:surface_context",
        objectId: "P-1",
        objectKind: "segment",
        field: "surface_context",
        fieldLabel: "地表条件",
        before: "人行道",
        after: "车行道",
      },
      {
        id: "obstacle:OB-1:burial_method",
        objectId: "OB-1",
        objectKind: "obstacle",
        field: "burial_method",
        fieldLabel: "埋设方式",
        before: "未填",
        after: "套管",
      },
    ])
  })

  it("treats sub-1e-9 float representation differences as unchanged", () => {
    const a = { nodes: [{ node_id: "MH-1", x_m: 0.1 + 0.2 }], segments: [] }
    const b = { nodes: [{ node_id: "MH-1", x_m: 0.3 }], segments: [] }
    expect(diffCandidates(a, b)).toEqual([])
  })
})

describe("resolveMunicipalDisplayIr fallback on failed validation", () => {
  const candidate = {
    nodes: [
      { node_id: "n0", x_m: 0, y_m: 0, ground_elevation_m: 11, invert_anchor_m: 9.79 },
      { node_id: "n1", x_m: 30, y_m: 0, ground_elevation_m: 11, invert_anchor_m: null },
      { node_id: "n2", x_m: 60, y_m: 0, ground_elevation_m: 11, invert_anchor_m: null },
      { node_id: "n3", x_m: 60, y_m: 20, ground_elevation_m: 11, invert_anchor_m: null },
    ],
    segments: [
      { segment_id: "p0", start_node_id: "n0", end_node_id: "n1", inner_diameter_mm: 300, outer_diameter_mm: 360, diameter_mm: 300, design_slope: 0.003 },
      { segment_id: "p1", start_node_id: "n1", end_node_id: "n2", inner_diameter_mm: 300, outer_diameter_mm: 360, diameter_mm: 300, design_slope: 0.002 },
      { segment_id: "p2", start_node_id: "n2", end_node_id: "n3", inner_diameter_mm: 400, outer_diameter_mm: 460, diameter_mm: 400, design_slope: 0.002 },
    ],
    collision_context: { coverage: "complete", obstacles: [{ obstacle_id: "ob1", kind: "aabb", min_corner: { x_m: 10, y_m: 2, z_m: 10 }, max_corner: { x_m: 15, y_m: 8, z_m: 14 } }] },
  }

  it("prefers real compiled_ir when validation provides it", () => {
    const realIr = { protocol_version: "1.1", nodes: [{ node_id: "real", position: { x_m: 1, y_m: 2, z_m: 3 } }], segments: [] }
    const out = resolveMunicipalDisplayIr({ session_id: "s", candidate, validation: { executable: true, compiled_ir: realIr, issues: [] } } as any)
    expect(out).not.toBeNull()
    expect(out.nodes[0].node_id).toBe("real")
    expect(out.preview_from_candidate).toBeUndefined()
  })

  it("falls back to full candidate preview IR when compiled_ir is null so canvas never goes blank on errors", () => {
    const out = resolveMunicipalDisplayIr({ session_id: "s", candidate, validation: { executable: false, compiled_ir: null, issues: [{ status: "fail" }] } } as any)
    expect(out).not.toBeNull()
    expect(out.preview_from_candidate).toBe(true)
    expect(out.preview_collision_context).toEqual(candidate.collision_context)
    const parsed = parseSceneGeometry(out)
    expect(parsed.nodes.length).toBe(4)
    expect(parsed.pipes.length).toBe(3)
    expect(parsed.obstacles.length).toBe(1)
    // p0 invert start 9.79, end = 9.79 - 30 * 0.003 = 9.70 (reference invert)
    expect(parsed.pipes[0].reference).toBe("axis")
    expect(parsed.pipes[0].invert?.[0][2]).toBeCloseTo(9.79, 5)
    expect(parsed.pipes[0].invert?.[1][2]).toBeCloseTo(9.70, 5)
  })

  it("returns null when neither compiled_ir nor candidate exists", () => {
    expect(resolveMunicipalDisplayIr(null)).toBeNull()
    expect(resolveMunicipalDisplayIr({ session_id: "s", candidate: null, validation: { compiled_ir: null } } as any)).toBeNull()
  })
})
