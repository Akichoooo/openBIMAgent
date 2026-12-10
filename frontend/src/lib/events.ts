/**
 * 类型化 window 事件总线。
 *
 * 事件名与 detail 载荷保持与既有实现完全一致（只加类型，不改传输），
 * 因此跨组件/跨文件的既有监听不会失效；新增事件一律在此登记。
 */
import type { MunicipalState } from "@/services/api"

export interface AppEventMap {
  /** 复核台内部状态变更后广播给画布 */
  "municipal-updated": { sessionId: string; state: MunicipalState }
  /** 画布/对话侧发起的外部状态变更（复核台需决定是否覆盖草稿） */
  "municipal-external-state": { sessionId: string; state: MunicipalState }
  /** 请求打开复核与导出页 */
  "municipal-open": undefined
  /** 请求展开复核台 */
  "municipal-expand": undefined
  /** 当前工作区已切换 */
  "workspace-changed": undefined
  /** 斜杠命令派发（ChatThread 执行） */
  "wb-command": string
  /** 聚焦对话输入框 */
  "wb-focus-composer": undefined
  /** 工具集预设已变更 */
  "wb-toolset-change": { preset: string }
  /** 工程专业已变更 */
  "wb-discipline-change": { playbook: string }
  /** 模型/供应商配置已变更 */
  "wb-models-change": undefined
  /** 通用运行与交互设置已变更 */
  "wb-settings-change": undefined
}

type Handler<K extends keyof AppEventMap> = (detail: AppEventMap[K]) => void

export function emit<K extends keyof AppEventMap>(name: K, detail?: AppEventMap[K]): void {
  window.dispatchEvent(new CustomEvent(name, { detail }))
}

export function on<K extends keyof AppEventMap>(name: K, handler: Handler<K>): () => void {
  const listener = (event: Event) => {
    handler((event as CustomEvent).detail as AppEventMap[K])
  }
  window.addEventListener(name, listener)
  return () => window.removeEventListener(name, listener)
}
