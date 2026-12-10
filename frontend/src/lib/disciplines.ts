/**
 * 工程专业（playbook）单一来源。
 *
 * 当前产品只做市政给排水管网：这里只保留后端 `src/openbimagent/server/runs.py`
 * 的 `_PLAYBOOKS` 中真正注册、且有完整剧本与复核工作台的专业。
 * 界面上不再出现后端没有剧本的专业，避免「选了却静默按市政执行」的假选项。
 */
export interface Discipline {
  id: string
  label: string
  /** 绑定的强制性规范代号；无绑定时留空，不虚构代号 */
  code?: string
  desc: string
}

export const DISCIPLINES: Discipline[] = [
  {
    id: "municipal_utility",
    label: "市政给排水",
    code: "GB 50289",
    desc: "重力管网放样、合规校核与交付",
  },
]

export const DEFAULT_DISCIPLINE = DISCIPLINES[0].id

export function disciplineById(id?: string | null): Discipline | undefined {
  return DISCIPLINES.find((d) => d.id === id)
}

/** 结构化复核工作台目前只对市政专业开放。 */
export function hasStructuredWorkbench(id?: string | null): boolean {
  return id === "municipal_utility"
}
