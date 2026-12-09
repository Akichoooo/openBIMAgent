import { afterEach, describe, expect, it, vi } from "vitest"
import "@testing-library/jest-dom/vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { ContextualConflictCard } from "./ContextualConflictCard"
import type { MunicipalState } from "@/services/api"

afterEach(cleanup)

function makeState(locks: { path: string; value: any }[] = []): MunicipalState {
  return {
    session_id: "s1",
    revision: 2,
    requirement_revision: 1,
    candidate_sha256: "sha",
    review_token: "tok",
    candidate: {
      nodes: [
        { node_id: "MH-1", node_type: "manhole", x_m: 0, y_m: 0, ground_elevation_m: 11.5, invert_anchor_m: 9.8 },
      ],
      segments: [
        { segment_id: "P-1", start_node_id: "MH-1", end_node_id: "MH-2", design_slope: 0.005, surface_context: "driveway" },
      ],
      collision_context: null,
    },
    validation: { executable: false, compiled_ir: null, issues: [] },
    locks,
    proposal: null,
    confirmation: null,
    visual: null,
    delivery: {},
    history: [],
  }
}

describe("ContextualConflictCard regressions", () => {
  it("tracks draggable chatWidth dynamically instead of hardcoded right offset", () => {
    render(
      <ContextualConflictCard
        selectedId="MH-1"
        municipalState={makeState()}
        problems={[]}
        onClose={vi.fn()}
        onSavePatch={vi.fn()}
        onToggleLock={vi.fn()}
        onProposePreview={vi.fn()}
        onApplyPreview={vi.fn()}
        onDiscardPreview={vi.fn()}
        hasPreview={false}
        onJumpToProfile={vi.fn()}
        onOpenReview={vi.fn()}
        rightChatOpen={true}
        chatWidth={540}
        isLgScreen={true}
      />
    )
    const aside = screen.getByLabelText("构件就地处置卡")
    expect(aside).toHaveStyle({ right: "564px" })
  })

  it("enforces path lock on ground_elevation_m and exposes its lock toggle", () => {
    const onToggleLock = vi.fn().mockResolvedValue(undefined)
    render(
      <ContextualConflictCard
        selectedId="MH-1"
        municipalState={makeState([{ path: "/nodes/0/ground_elevation_m", value: 11.5 }])}
        problems={[]}
        onClose={vi.fn()}
        onSavePatch={vi.fn()}
        onToggleLock={onToggleLock}
        onProposePreview={vi.fn()}
        onApplyPreview={vi.fn()}
        onDiscardPreview={vi.fn()}
        hasPreview={false}
        onJumpToProfile={vi.fn()}
        onOpenReview={vi.fn()}
      />
    )

    const inputs = screen.getAllByRole("spinbutton")
    expect(inputs[0]).toBeDisabled()
    expect(inputs[1]).not.toBeDisabled()

    fireEvent.click(screen.getByLabelText("切换地面标高锁"))
    expect(onToggleLock).toHaveBeenCalledWith("/nodes/0/ground_elevation_m", true)
  })
})
