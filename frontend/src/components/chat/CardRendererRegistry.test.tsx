import { describe, it, expect, vi } from "vitest"
import { render, screen, fireEvent } from "@testing-library/react"
import {
  CardRendererRegistry,
  defaultCardRendererRegistry,
  type CardRenderContext,
} from "./cardRenderers"
import { ChatHeaderBar } from "./ChatHeaderBar"

const baseCtx: CardRenderContext = {
  index: 0,
  formatTime: () => "12:00",
  roleLabel: (r) => (r ? `角色:${r}` : "子代理"),
}

describe("CardRendererRegistry & ChatHeaderBar (Cut 4 Polymorphism)", () => {
  it("supports OCP polymorphic registration of custom timeline card kinds", () => {
    const reg = new CardRendererRegistry().register("hydraulic_card", (item) => (
      <div data-testid="custom-hydraulic">SWMM 流速 {String(item.payload?.velocity)} m/s</div>
    ))

    expect(reg.has("hydraulic_card")).toBe(true)
    expect(reg.has("unknown_kind")).toBe(false)
    expect(reg.kinds()).toEqual(["hydraulic_card"])

    render(<>{reg.render({ kind: "hydraulic_card", payload: { velocity: 1.25 } }, baseCtx)}</>)
    expect(screen.getByTestId("custom-hydraulic").textContent).toContain("1.25 m/s")
  })

  it("renders built-in checkpoint and gate_receipt cards with 3D object focus callback", () => {
    const onFocusObject = vi.fn()
    const ctx: CardRenderContext = { ...baseCtx, onFocusObject }

    render(
      <div>
        {defaultCardRendererRegistry.render(
          {
            kind: "checkpoint",
            ev: {
              id: "ev-cp-1",
              payload: {
                revision: 3,
                executable: true,
                confirmed: false,
                title: "应用修复补丁并重新校核 · r3",
                patch_count: 2,
              },
            },
          },
          ctx,
        )}
        {defaultCardRendererRegistry.render(
          {
            kind: "gate_receipt",
            payload: {
              gate_id: "monotonic_rollback",
              verdict: "rollback",
              reason: "引入新违规码，已自动回滚到 r2",
              diagnostics: [
                {
                  code: "SLOPE_FAIL",
                  summary: "管段 SEG-2 坡度低于 0.003",
                  object_ids: ["SEG-2"],
                },
              ],
            },
          },
          ctx,
        )}
      </div>,
    )

    expect(screen.getByText("Harness 工程门禁节点")).toBeTruthy()
    expect(screen.getByText("门禁可执行")).toBeTruthy()
    expect(screen.getByText(/门禁凭证 · monotonic_rollback/)).toBeTruthy()

    const focusBtn = screen.getByText("定位 SEG-2")
    fireEvent.click(focusBtn)
    expect(onFocusObject).toHaveBeenCalledWith("SEG-2")
  })

  it("renders ChatHeaderBar and switches 3-tier view density tabs", () => {
    const onDensity = vi.fn()
    const onOpenIR = vi.fn()

    render(
      <ChatHeaderBar
        sessionId="sess-test"
        sessionTitle="市政污水主干线设计"
        playbook="municipal_utility"
        floatingMode={true}
        viewDensity="engineering"
        onViewDensityChange={onDensity}
        runActive={false}
        stopping={false}
        onInterruptRun={vi.fn()}
        onStopRun={vi.fn()}
        showIR={false}
        onOpenIR={onOpenIR}
        settingsOpen={false}
        onSettingsOpenChange={vi.fn()}
        permissionMode="default"
        permissionOptions={[{ id: "default", label: "关键确认", desc: "默认" }]}
        onPermissionModeChange={vi.fn()}
        effort="medium"
        effortOptions={[{ id: "medium", label: "medium" }]}
        onEffortChange={vi.fn()}
        toolsetPreset="modeling"
        toolsetOptions={[{ id: "modeling", label: "建模自愈", desc: "默认" }]}
        onToolsetChange={vi.fn()}
        onExportSession={vi.fn()}
      />,
    )

    expect(screen.getByText("市政污水主干线设计")).toBeTruthy()
    fireEvent.click(screen.getByRole("tab", { name: "审计" }))
    expect(onDensity).toHaveBeenCalledWith("audit")

    fireEvent.click(screen.getByText("IR"))
    expect(onOpenIR).toHaveBeenCalledTimes(1)
  })
})
