/**
 * 主题单一来源：App 顶栏开关与「设置 → 外观」共用同一份偏好与同一套 DOM 写入，
 * 修掉「跟随系统」重启后丢失、两个开关互相覆盖的问题。
 *
 * 默认明亮（设计宪法：明亮主题为默认，不再强制跟随系统）。
 */
import { readStored, writeStored } from "./storage"

export type ThemePreference = "light" | "dark" | "system"

const STORAGE_KEY = "openbim_theme"
const listeners = new Set<(pref: ThemePreference) => void>()

export function readThemePreference(): ThemePreference {
  const raw = readStored(STORAGE_KEY)
  return raw === "dark" || raw === "light" || raw === "system" ? raw : "light"
}

export function resolveIsDark(pref: ThemePreference): boolean {
  if (pref === "system") {
    return typeof window !== "undefined" && window.matchMedia("(prefers-color-scheme: dark)").matches
  }
  return pref === "dark"
}

/** 写入 DOM（class + data-theme），返回实际是否为暗色。 */
export function applyTheme(pref: ThemePreference): boolean {
  const dark = resolveIsDark(pref)
  if (typeof document !== "undefined") {
    const root = document.documentElement
    root.classList.toggle("dark", dark)
    root.setAttribute("data-theme", dark ? "dark" : "light")
  }
  return dark
}

export function setThemePreference(pref: ThemePreference): void {
  writeStored(STORAGE_KEY, pref)
  applyTheme(pref)
  listeners.forEach((fn) => fn(pref))
}

export function subscribeThemePreference(fn: (pref: ThemePreference) => void): () => void {
  listeners.add(fn)
  return () => {
    listeners.delete(fn)
  }
}

/** 系统外观变化时回调（仅在 pref === "system" 时由调用方决定是否重算）。 */
export function subscribeSystemTheme(fn: () => void): () => void {
  if (typeof window === "undefined") return () => {}
  const mq = window.matchMedia("(prefers-color-scheme: dark)")
  mq.addEventListener("change", fn)
  return () => mq.removeEventListener("change", fn)
}
