import React, { useState, useEffect } from "react"
import { api, LocalPermissionMode, WorkspaceItem } from "@/services/api"
import { emit } from "@/lib/events"
import { DISCIPLINES, DEFAULT_DISCIPLINE } from "@/lib/disciplines"
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from "@/components/ui/dialog"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { Input } from "@/components/ui/input"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import {
  Sparkles,
  Folder,
  ShieldCheck,
  Lock,
  Zap,
  Bot,
} from "lucide-react"

interface NewTaskDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onTaskStarted: (sessionId: string) => void
}

export const NewTaskDialog: React.FC<NewTaskDialogProps> = ({
  open,
  onOpenChange,
  onTaskStarted,
}) => {
  const [brief, setBrief] = useState("")
  const playbook = DEFAULT_DISCIPLINE
  const [workspaces, setWorkspaces] = useState<WorkspaceItem[]>([])
  const [selectedWorkspaceId, setSelectedWorkspaceId] = useState<string>("none")
  const [isCustomFolder, setIsCustomFolder] = useState(false)
  const [customPath, setCustomPath] = useState("")
  const [customName, setCustomName] = useState("")
  const [permissionMode, setPermissionMode] = useState<LocalPermissionMode>("default")
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const userPickedPermRef = React.useRef(false)
  const userPickedWsRef = React.useRef(false)

  useEffect(() => {
    if (!open) return
    let cancelled = false
    userPickedPermRef.current = false
    userPickedWsRef.current = false
    const load = async () => {
      try {
        const [wsRes, permRes] = await Promise.allSettled([
          api.listWorkspaces(),
          api.getPermissionMode(),
        ])
        if (cancelled) return
        if (wsRes.status === "fulfilled" && !userPickedWsRef.current) {
          const res = wsRes.value
          setWorkspaces(res.items || [])
          setSelectedWorkspaceId(res.current || "none")
        } else if (wsRes.status === "fulfilled") {
          setWorkspaces(wsRes.value.items || [])
        }
        if (permRes.status === "fulfilled" && permRes.value?.permission_mode && !userPickedPermRef.current) {
          setPermissionMode(permRes.value.permission_mode)
        }
      } catch (e) {
        console.error(e)
      }
    }
    void load()
    return () => {
      cancelled = true
    }
  }, [open])

  const handleWorkspaceChange = (val: string) => {
    userPickedWsRef.current = true
    setSelectedWorkspaceId(val)
    setIsCustomFolder(val === "custom")
  }

  const handleSubmit = async () => {
    if (!brief.trim()) return
    setSubmitting(true)
    setError(null)
    try {
      let wsId: string | undefined = undefined
      if (isCustomFolder && customPath.trim()) {
        const created = await api.createWorkspace(customName.trim(), customPath.trim())
        wsId = created?.item?.id
      } else if (selectedWorkspaceId !== "none" && selectedWorkspaceId !== "custom") {
        wsId = selectedWorkspaceId
      }

      if (wsId) {
        await api.setCurrentWorkspace(wsId)
        emit("workspace-changed")
      }

      const res = await api.startRun(brief.trim(), playbook, "agent", wsId, permissionMode)
      if (res?.session_id) {
        onOpenChange(false)
        setBrief("")
        onTaskStarted(res.session_id)
      } else {
        setError("未能获取新建会话 ID")
      }
    } catch (e: any) {
      setError(e.message || "新建任务启动失败")
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle className="text-base flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-primary" />
            新建数字化工程任务
          </DialogTitle>
        </DialogHeader>

        <div className="space-y-3.5 py-2">
          {/* 项目 / 文件夹选择 */}
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-foreground">
              所属工程项目 / 文件夹 (Project Folder)
            </label>
            <Select value={selectedWorkspaceId} onValueChange={handleWorkspaceChange}>
              <SelectTrigger className="text-xs h-9">
                <SelectValue placeholder="选择所属工程项目目录" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="none" className="text-xs">
                  不在特定项目中工作（全局根目录）
                </SelectItem>
                {workspaces.map((w) => (
                  <SelectItem key={w.id} value={w.id} className="text-xs">
                    <span className="flex items-center gap-1.5">
                      <Folder className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                      <span>{w.name}</span>
                      <span className="text-muted-foreground">({w.path})</span>
                    </span>
                  </SelectItem>
                ))}
                <SelectItem value="custom" className="text-xs text-primary font-medium">
                  + 指定新项目文件夹...
                </SelectItem>
              </SelectContent>
            </Select>

            {isCustomFolder && (
              <div className="p-2.5 rounded-lg border border-border/60 bg-muted/30 space-y-2 mt-1.5">
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-foreground">文件夹绝对路径</label>
                  <Input
                    value={customPath}
                    onChange={(e) => setCustomPath(e.target.value)}
                    placeholder="例如: D:\workSpace\my-bim-project"
                    className="h-8 text-xs font-mono"
                    autoFocus
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-foreground">项目名称（可选）</label>
                  <Input
                    value={customName}
                    onChange={(e) => setCustomName(e.target.value)}
                    placeholder="缺省取文件夹名"
                    className="h-8 text-xs"
                  />
                </div>
              </div>
            )}
          </div>

          {/* 运行审批档位 (四档 Harness 权限) */}
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-foreground">
              运行权限与审批档位 (Permission Mode)
            </label>
            <Select
              value={permissionMode}
              onValueChange={(m) => {
                userPickedPermRef.current = true
                setPermissionMode(m as LocalPermissionMode)
              }}
            >
              <SelectTrigger className="text-xs h-9">
                <SelectValue placeholder="选择审批档位" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="request_review" className="text-xs">
                  <div className="flex items-center space-x-2">
                    <Lock className="h-3.5 w-3.5 text-amber-500" />
                    <span className="font-medium">Requests Review · 全程审批</span>
                    <span className="text-muted-foreground text-[11px]">（每一步写入与宿主导出均需人工确认）</span>
                  </div>
                </SelectItem>
                <SelectItem value="default" className="text-xs">
                  <div className="flex items-center space-x-2">
                    <ShieldCheck className="h-3.5 w-3.5 text-sky-500" />
                    <span className="font-medium">Default · 标准门禁</span>
                    <span className="text-muted-foreground text-[11px]">（推荐：工作区受限读写 + 关键动作审批）</span>
                  </div>
                </SelectItem>
                <SelectItem value="auto" className="text-xs">
                  <div className="flex items-center space-x-2">
                    <Bot className="h-3.5 w-3.5 text-emerald-500" />
                    <span className="font-medium">Auto · 工作区自治</span>
                    <span className="text-muted-foreground text-[11px]">（工作区内自动放行，高危脚本/外部目录仍审批）</span>
                  </div>
                </SelectItem>
                <SelectItem value="turbo" className="text-xs">
                  <div className="flex items-center space-x-2">
                    <Zap className="h-3.5 w-3.5 text-rose-500" />
                    <span className="font-medium">Turbo · 极速全放行</span>
                    <span className="text-muted-foreground text-[11px]">（跳过一般确认，仍受组织 DENY 锁约束）</span>
                  </div>
                </SelectItem>
              </SelectContent>
            </Select>
          </div>

          {/* 工程专业领域：当前只做市政给排水管网，静态展示，不提供选择 */}
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-foreground">
              工程专业领域 (Engineering Discipline)
            </label>
            <div className="flex items-center gap-2 rounded-md border border-border/60 bg-muted/30 px-3 h-9 text-xs">
              <ShieldCheck className="h-3.5 w-3.5 text-sky-500 shrink-0" />
              <span className="font-medium">{DISCIPLINES[0].label}</span>
              {DISCIPLINES[0].code && (
                <span className="font-mono text-[11px] text-muted-foreground">{DISCIPLINES[0].code}</span>
              )}
              <span className="text-muted-foreground truncate">· {DISCIPLINES[0].desc}</span>
            </div>
          </div>

          {/* 任务意图 Brief */}
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-foreground">
              工程设计意图 (Task Brief)
            </label>
            <Textarea
              value={brief}
              onChange={(e) => setBrief(e.target.value)}
              placeholder="例如：对东侧商业地块进行 DN400 重力污水主管线放样，自动避让 1# 燃气干管与既有建筑地下室并收敛满足 MU-CLEAR-001..."
              className="text-xs min-h-[90px] leading-relaxed"
            />
          </div>

          {error && <p className="text-xs text-rose-500">{error}</p>}
        </div>

        <DialogFooter>
          <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button
            size="sm"
            disabled={submitting || !brief.trim()}
            onClick={handleSubmit}
            className="gap-1.5"
          >
            <Sparkles className="h-3.5 w-3.5" />
            {submitting ? "正在初始化智能体..." : "启动工程管道"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
