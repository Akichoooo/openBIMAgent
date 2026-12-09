import { describe, expect, it } from "vitest"
import {
  buildPreviewIrFromPatches,
  extractMunicipalCandidateFromReply,
  extractMunicipalProblems,
} from "./municipalHelpers"
import { parseSceneGeometry } from "./sceneGeometry"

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
