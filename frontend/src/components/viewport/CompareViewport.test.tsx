import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import "@testing-library/jest-dom/vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { CompareViewport } from "./CompareViewport"

const canvasCalls: Array<Record<string, any>> = []

vi.mock("./CanvasViewport", () => ({
  CanvasViewport: (props: Record<string, any>) => {
    canvasCalls.push(props)
    return <div data-testid={`canvas-${props.cameraRole}`} data-interactive={String(props.interactive ?? true)} />
  },
}))

const SAMPLE_IR = {
  nodes: [
    { node_id: "MH-1", position: { x_m: 0, y_m: 0, z_m: 8 }, ground_elevation_m: 10 },
    { node_id: "MH-2", position: { x_m: 20, y_m: 0, z_m: 7.8 }, ground_elevation_m: 10 },
  ],
  segments: [
    {
      segment_id: "P-1",
      centerline: [
        { x_m: 0, y_m: 0, z_m: 8 },
        { x_m: 20, y_m: 0, z_m: 7.8 },
      ],
      inner_diameter_mm: 300,
      outer_diameter_mm: 360,
    },
  ],
}

describe("CompareViewport", () => {
  beforeEach(() => {
    canvasCalls.length = 0
  })
  afterEach(cleanup)

  it("renders non-interactive follower above master sharing one stable cameraBridge and handles keyboard split", () => {
    const onSplitChange = vi.fn()
    const { rerender } = render(
      <CompareViewport
        beforeIr={SAMPLE_IR}
        afterIr={SAMPLE_IR}
        beforeLabel="r1"
        afterLabel="r2"
        beforeProblems={2}
        afterProblems={0}
        split={50}
        onSplitChange={onSplitChange}
        dim="3d"
        onDimChange={vi.fn()}
      />
    )

    expect(screen.getByTestId("canvas-master")).toHaveAttribute("data-interactive", "true")
    expect(screen.getByTestId("canvas-follower")).toHaveAttribute("data-interactive", "false")

    const masterCall = canvasCalls.find((c) => c.cameraRole === "master")!
    const followerCall = canvasCalls.find((c) => c.cameraRole === "follower")!
    expect(masterCall.cameraBridge).toBeTruthy()
    expect(masterCall.cameraBridge).toBe(followerCall.cameraBridge)
    const initialBridge = masterCall.cameraBridge

    rerender(
      <CompareViewport
        beforeIr={SAMPLE_IR}
        afterIr={SAMPLE_IR}
        beforeLabel="r1"
        afterLabel="r2"
        split={55}
        onSplitChange={onSplitChange}
        dim="3d"
        onDimChange={vi.fn()}
      />
    )
    const latestMaster = canvasCalls.filter((c) => c.cameraRole === "master").pop()!
    expect(latestMaster.cameraBridge).toBe(initialBridge)

    const separator = screen.getByRole("separator")
    fireEvent.keyDown(separator, { key: "ArrowLeft" })
    fireEvent.keyDown(separator, { key: "ArrowRight" })
    expect(onSplitChange).toHaveBeenNthCalledWith(1, 53)
    expect(onSplitChange).toHaveBeenNthCalledWith(2, 57)
  })

  it("wires real CanvasViewport pointer handling when interactive=false vs interactive=true in plan view", async () => {
    const { CanvasViewport: RealCanvasViewport } = await vi.importActual<typeof import("./CanvasViewport")>("./CanvasViewport")
    const origResizeObserver = globalThis.ResizeObserver
    globalThis.ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    } as any
    try {
      const onSelect = vi.fn()
      const { rerender } = render(
        <RealCanvasViewport
          viewMode="plan"
          irData={SAMPLE_IR}
          interactive={false}
          onSelectObject={onSelect}
        />
      )
      const canvas = screen.getByLabelText("管网平面投影")
      expect(canvas).toHaveClass("pointer-events-none")
      fireEvent.click(canvas)
      expect(onSelect).not.toHaveBeenCalled()

      rerender(
        <RealCanvasViewport
          viewMode="plan"
          irData={SAMPLE_IR}
          interactive={true}
          onSelectObject={onSelect}
        />
      )
      const interactiveCanvas = screen.getByLabelText("管网平面投影")
      expect(interactiveCanvas).toHaveClass("cursor-crosshair")
      fireEvent.click(interactiveCanvas)
      expect(onSelect).toHaveBeenCalledTimes(1)
    } finally {
      globalThis.ResizeObserver = origResizeObserver
    }
  })
})
