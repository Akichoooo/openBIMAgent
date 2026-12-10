import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import "@testing-library/jest-dom/vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { Sidebar } from "./Sidebar"
import { FloatingTopChrome } from "./FloatingTopChrome"
import { api } from "@/services/api"

vi.mock("@/services/api", () => ({
  api: {
    listWorkspaces: vi.fn(),
    listSessions: vi.fn(),
    searchSessions: vi.fn(),
    setCurrentWorkspace: vi.fn(),
    getToolset: vi.fn(),
    setToolset: vi.fn(),
  },
}))

vi.mock("./WorkspacePicker", () => ({
  WorkspacePicker: () => <div data-testid="workspace-picker" />,
}))

beforeEach(() => {
  vi.clearAllMocks()
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  })
  vi.mocked(api.listWorkspaces).mockResolvedValue({
    current: "ws-1",
    items: [{ id: "ws-1", name: "市政示范工程", path: "/tmp/ws-1", folders: [] }],
  })
  vi.mocked(api.listSessions).mockResolvedValue([
    {
      session_id: "sess-1",
      title: "污水主干管方案",
      playbook: "municipal_utility",
      created_at: "2026-12-10T10:00:00Z",
      last_active: "2026-12-10T10:05:00Z",
      event_count: 3,
      workspace: "ws-1",
    },
  ])
  vi.mocked(api.getToolset).mockResolvedValue({ preset: "modeling" })
})

afterEach(cleanup)

describe("Sidebar keyboard accessibility and FloatingTopChrome honest review state", () => {
  it("renders folder groups and session rows as focusable native buttons without nested buttons", async () => {
    const onSelectSession = vi.fn()
    render(
      <Sidebar
        currentSessionId="sess-1"
        onSelectSession={onSelectSession}
        onOpenSettings={vi.fn()}
        onOpenNewTask={vi.fn()}
      />
    )

    const folderBtn = await screen.findByRole("button", { name: /^市政示范工程\s*\d*$/ })
    expect(folderBtn).toHaveAttribute("aria-expanded", "true")
    fireEvent.click(folderBtn)
    expect(folderBtn).toHaveAttribute("aria-expanded", "false")
    fireEvent.click(folderBtn)

    const sessionBtn = await screen.findByRole("button", { name: /污水主干管方案/ })
    expect(sessionBtn).toHaveAttribute("aria-current", "page")
    expect(sessionBtn.querySelector("button")).toBeNull()
    fireEvent.click(sessionBtn)
    expect(onSelectSession).toHaveBeenCalledWith("sess-1")
  })

  it("distinguishes unconfirmed pass, confirmed, and delivered stages in top bar", () => {
    const baseProps = {
      currentSessionId: "sess-1",
      activeSessionTitle: "污水主干管方案",
      onSelectSession: vi.fn(),
      onNewChat: vi.fn(),
      refreshTrigger: 0,
      viewMode: "3d" as const,
      onViewModeChange: vi.fn(),
      problemCount: 0,
      isExecutable: true,
      isConfirmed: false,
      deliveryStatus: "",
      isDark: false,
      onToggleTheme: vi.fn(),
      onOpenSettings: vi.fn(),
      onOpenAudit: vi.fn(),
      onRequestExport: vi.fn(),
      showRightChat: false,
      onToggleRightChat: vi.fn(),
      chatFocusMode: false,
      onToggleChatFocus: vi.fn(),
      usedTokens: 0,
      contextWindow: 128000,
    }

    const { rerender } = render(<FloatingTopChrome {...baseProps} />)
    expect(screen.getAllByText("待确认").length).toBeGreaterThan(0)
    expect(screen.queryByText("PASS")).not.toBeInTheDocument()

    rerender(<FloatingTopChrome {...baseProps} isConfirmed={true} />)
    expect(screen.getAllByText("已确认").length).toBeGreaterThan(0)

    rerender(<FloatingTopChrome {...baseProps} isConfirmed={true} deliveryStatus="partial" />)
    expect(screen.getAllByText("已交付").length).toBeGreaterThan(0)
  })
})
