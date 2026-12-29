import { describe, it, expect, vi } from "vitest"
import { render, screen, fireEvent } from "@testing-library/react"
import { GateStatusRail } from "./GateStatusRail"
import { FloatingPromptPill } from "./FloatingPromptPill"
import { PinnedActionSlot } from "./PinnedActionSlot"
import { EngineeringProfileStrip } from "../viewport/EngineeringProfileStrip"
import { parseSceneGeometry } from "../viewport/sceneGeometry"

describe("Stitch/Figma Floating Copilot & 8+5 Gate UI", () => {
  it("renders 5 gate pills, expands GateReceipt with Unsat Core, and triggers 3D focus", () => {
    const onFocusGate = vi.fn()
    render(
      <GateStatusRail
        gates={[
          { id: "rules", label: "规则", status: "pass", summary: "33/33 自检通过" },
          {
            id: "solver",
            label: "求解",
            status: "fail",
            summary: "1 项硬违规",
            receipt: {
              gate_id: "monotonic_rollback",
              stage: "solver",
              verdict: "rollback",
              reason: "补丁引入覆土冲突已回滚",
              remediation_hint: "尝试全局求解或解锁 J1",
              actionable_diagnostics: { unsat_core: ["lock:/nodes/0/invert_m", "cover:S1:J1"] },
            },
          },
          { id: "vision", label: "视觉", status: "idle", summary: "未运行" },
          { id: "locks_approval", label: "锁/审批", status: "review_required", summary: "待复核" },
          { id: "delivery", label: "交付", status: "idle", summary: "未导出" },
        ]}
        onFocusGate={onFocusGate}
      />,
    )
    expect(screen.getByText("规则")).toBeTruthy()
    expect(screen.getByText("求解")).toBeTruthy()
    fireEvent.click(screen.getByText("求解"))
    expect(screen.getByText(/补丁引入覆土冲突已回滚/)).toBeTruthy()
    expect(screen.getByText(/Unsat Core:/)).toBeTruthy()
    fireEvent.click(screen.getByText("定位 3D"))
    expect(onFocusGate).toHaveBeenCalledTimes(1)
  })

  it("submits context-bound prompt from FloatingPromptPill and opens drawer", () => {
    const onSubmit = vi.fn()
    const onOpen = vi.fn()
    const onOptimize = vi.fn()
    render(
      <FloatingPromptPill
        selectedObjectId="S1"
        pendingCount={2}
        modelLabel="gpt-6.2-sol"
        onSubmitPrompt={onSubmit}
        onOpenDrawer={onOpen}
        onQuickOptimize={onOptimize}
      />,
    )
    expect(screen.getByText("@S1")).toBeTruthy()
    expect(screen.getByText(/2 项门禁\/审批待处理/)).toBeTruthy()
    const input = screen.getByPlaceholderText(/对 @S1 下达工程指令/)
    fireEvent.change(input, { target: { value: "下调管底避开箱涵" } })
    fireEvent.keyDown(input, { key: "Enter" })
    expect(onSubmit).toHaveBeenCalledWith("[针对画布选中构件 @S1] 下调管底避开箱涵")
    expect(onOpen).toHaveBeenCalled()
    fireEvent.click(screen.getByText("全局求解"))
    expect(onOptimize).toHaveBeenCalledTimes(1)
  })

  it("renders PinnedActionSlot with lock conflict decisions and Dry-Run manifest", () => {
    const onResolveLock = vi.fn()
    render(
      <PinnedActionSlot
        items={[
          {
            id: "lock-1",
            kind: "lock_reconfirm",
            title: "需求变更锁冲突 · /nodes/0/invert_m",
            detail: "旧锁与新需求冲突",
            raw: { path: "/nodes/0/invert_m" },
          },
          {
            id: "ap-1",
            kind: "approval",
            title: "待人工审批 · export_host",
            detail: "导出至 Vectorworks",
            dry_run_manifest: { target: "vectorworks", revision: 3, candidate_sha256: "abcdef1234567890" },
          },
        ]}
        onResolveLock={onResolveLock}
      />,
    )
    expect(screen.getByText(/目标: vectorworks/)).toBeTruthy()
    fireEvent.click(screen.getByText("解锁"))
    expect(onResolveLock).toHaveBeenCalledWith("/nodes/0/invert_m", "unlock")
  })

  it("renders EngineeringProfileStrip with units and triggers object selection", () => {
    const onSelect = vi.fn()
    const scene = parseSceneGeometry({
      protocol_version: "1.1",
      nodes: [
        { node_id: "J1", position: { x_m: 0, y_m: 0, z_m: -1.5 }, ground_elevation_m: 0.0, invert_elevation_m: -1.5 },
        { node_id: "J2", position: { x_m: 30, y_m: 0, z_m: -1.65 }, ground_elevation_m: 0.0, invert_elevation_m: -1.65 },
      ],
      segments: [
        {
          segment_id: "S1",
          centerline_reference: "axis",
          centerline: [
            { x_m: 0, y_m: 0, z_m: -1.35 },
            { x_m: 30, y_m: 0, z_m: -1.5 },
          ],
          diameter_mm: 300,
          inner_diameter_mm: 300,
          outer_diameter_mm: 360,
        },
      ],
    })
    render(<EngineeringProfileStrip scene={scene} onSelectObject={onSelect} />)
    expect(screen.getByText(/市政纵断面施工图数据栏/)).toBeTruthy()
    expect(screen.getByText("J1")).toBeTruthy()
    fireEvent.click(screen.getByText("J1"))
    expect(onSelect).toHaveBeenCalledWith("J1")
  })
})
