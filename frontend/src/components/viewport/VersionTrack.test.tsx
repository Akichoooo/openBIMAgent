import { afterEach, describe, expect, it, vi } from "vitest"
import "@testing-library/jest-dom/vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { VersionTrack, type RevisionSnapshot } from "./VersionTrack"

afterEach(cleanup)

describe("VersionTrack parameter diff list", () => {
  const snapshots: RevisionSnapshot[] = [
    {
      revision: 1,
      candidate: { nodes: [], segments: [] },
      compiled_ir: null,
      problems: 2,
      executable: false,
      at: "2026-12-10T10:00:00Z",
      action: "save",
      source: "correction",
    },
    {
      revision: 2,
      candidate: { nodes: [], segments: [] },
      compiled_ir: { nodes: [], segments: [] },
      problems: 0,
      executable: true,
      at: "2026-12-10T10:02:00Z",
      action: "apply",
      source: "correction",
    },
  ]

  it("renders parameter-level diffs and focuses the clicked object", () => {
    const onFocusObject = vi.fn()
    render(
      <VersionTrack
        snapshots={snapshots}
        beforeRevision={1}
        afterRevision={2}
        diffs={[
          {
            id: "segment:P-1:design_slope",
            objectId: "P-1",
            objectKind: "segment",
            field: "design_slope",
            fieldLabel: "坡度",
            before: "0.004 m/m",
            after: "0.008 m/m",
          },
        ]}
        selectedObjectId="P-1"
        onFocusObject={onFocusObject}
        onPick={vi.fn()}
        onClose={vi.fn()}
      />
    )

    expect(screen.getByText(/参数变更清单/)).toBeInTheDocument()
    const rowBtn = screen.getByRole("button", { name: /P-1 · 坡度/ })
    expect(rowBtn).toHaveTextContent("0.004 m/m → 0.008 m/m")
    fireEvent.click(rowBtn)
    expect(onFocusObject).toHaveBeenCalledWith("P-1")
  })
})
