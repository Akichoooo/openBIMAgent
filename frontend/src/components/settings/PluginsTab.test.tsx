import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import "@testing-library/jest-dom/vitest"
import { cleanup, render, screen } from "@testing-library/react"
import { PluginsTab } from "./PluginsTab"
import { api } from "@/services/api"

vi.mock("@/services/api", () => ({
  api: {
    listPlugins: vi.fn(),
    getRuntimeMode: vi.fn(),
    getMcpHealth: vi.fn(),
    getMunicipalVisionConfig: vi.fn(),
    listHosts: vi.fn(),
    restartHost: vi.fn(),
  },
}))

describe("PluginsTab", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(api.listPlugins).mockResolvedValue({
      plugin_count: 1,
      total_capabilities: 2,
      toolset: "modeling",
      active_plugins: [
        {
          plugin_id: "municipal-utility-real",
          name: "市政管网核心插件",
          version: "1.4.0",
          description: "来自后端实时清单",
          state: "active",
          provides_capabilities: ["solver:self_healing", "rules:gb50289"],
        },
      ],
    })
    vi.mocked(api.getRuntimeMode).mockResolvedValue({
      status: "success",
      mode: "local-production",
      direct_host_exports: false,
      direct_prompt_invocation: false,
    })
    vi.mocked(api.getMcpHealth).mockResolvedValue({
      status: "success",
      declared_hosts: ["blender", "vectorworks"],
      live_probe_endpoint: "runtime-serve (mcp_call ping)",
      loop_mcp_governance: "execute_plan / ping",
      tools: ["bash", "mcp_call"],
    })
    vi.mocked(api.getMunicipalVisionConfig).mockResolvedValue({
      status: "ready",
      effective_model: "qwen3-vl",
      provider: "dashscope",
      credential_env: "DASHSCOPE_API_KEY",
      credential_present: true,
      openscad: { path: "C:/Program Files/OpenSCAD/openscad.exe", available: true },
    })
    vi.mocked(api.listHosts).mockResolvedValue([
      { id: "blender", name: "Blender 4.2", status: "down", error: "not started" },
      { id: "vectorworks", name: "Vectorworks", status: "external" },
    ])
  })

  afterEach(cleanup)

  it("renders real backend inventory and telemetry without fake mock data", async () => {
    render(<PluginsTab />)

    expect(await screen.findByText("市政管网核心插件")).toBeInTheDocument()
    expect(screen.getByText(/local-production/)).toBeInTheDocument()
    expect(screen.getByText(/qwen3-vl/)).toBeInTheDocument()
    expect(screen.getByText("Blender 4.2")).toBeInTheDocument()
    expect(screen.getByText(/外部托管/)).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "尝试重启宿主" })).toBeInTheDocument()

    // Ensure old hardcoded fake strings are gone
    expect(screen.queryByText(/3\.13\.2/)).not.toBeInTheDocument()
    expect(screen.queryByText(/Qwen-MM-Plugins/)).not.toBeInTheDocument()
  })
})
