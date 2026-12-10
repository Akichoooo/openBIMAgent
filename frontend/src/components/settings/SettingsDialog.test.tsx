import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import "@testing-library/jest-dom/vitest"
import { cleanup, render, screen } from "@testing-library/react"
import { SettingsDialog } from "./SettingsDialog"
import { api } from "@/services/api"

vi.mock("@/services/api", () => ({
  api: {
    listWorkspaces: vi.fn(),
    getModelsSettings: vi.fn(),
    saveModelsSettings: vi.fn(),
    probeModel: vi.fn(),
    fetchProviderModels: vi.fn(),
  },
}))

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.listWorkspaces).mockResolvedValue({
    current: "ws-1",
    items: [{ id: "ws-1", name: "openBIMAgent", path: "/tmp/ws", folders: [] }],
  })
  vi.mocked(api.getModelsSettings).mockResolvedValue({
    current: "glm-5",
    providers: [
      {
        id: "zhipu",
        name: "智谱 GLM",
        base_url: "https://open.bigmodel.cn/api/paas/v4",
        api_key: "sk-test",
        api_format: "Chat Completions (/chat/completions)",
        key_set: true,
        enabled: true,
        models: [{ id: "glm-5", name: "glm-5", context_window: 128000 }],
      },
    ],
  })
})

afterEach(cleanup)

describe("SettingsDialog and ModelsTab narrow-viewport responsiveness", () => {
  it("uses single-column-on-mobile responsive containers and focusable provider buttons", async () => {
    render(
      <SettingsDialog
        open={true}
        onOpenChange={vi.fn()}
        initialTab="models"
      />
    )

    const nav = await screen.findByRole("navigation", { name: "设置分类" })
    expect(nav.className).toContain("w-full")
    expect(nav.className).toContain("md:w-56")
    expect(nav.parentElement?.className).toContain("flex-col")
    expect(nav.parentElement?.className).toContain("md:flex-row")

    const providerBtn = await screen.findByRole("button", { name: /智谱 GLM/ })
    expect(providerBtn.tagName).toBe("BUTTON")
    expect(screen.getByRole("button", { name: "添加供应商" })).toBeInTheDocument()
  })
})
