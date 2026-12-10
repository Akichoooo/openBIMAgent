/**
 * localStorage 单一前缀（openbim_*），读取时自动回落并迁移旧的 wb_* 键，
 * 保证老用户偏好（主题、面板宽度、对话折叠）升级后不丢。
 */
const NEW_PREFIX = "openbim_"
const LEGACY_PREFIX = "wb_"

const normalize = (key: string): string => (key.startsWith(NEW_PREFIX) ? key : NEW_PREFIX + key)

export function readStored(key: string): string | null {
  const k = normalize(key)
  try {
    const current = localStorage.getItem(k)
    if (current !== null) return current
    const legacyKey = LEGACY_PREFIX + k.slice(NEW_PREFIX.length)
    const legacy = localStorage.getItem(legacyKey)
    if (legacy !== null) {
      localStorage.setItem(k, legacy)
      return legacy
    }
  } catch {
    // 隐私模式或存储被禁用时静默降级
  }
  return null
}

export function writeStored(key: string, value: string): void {
  try {
    localStorage.setItem(normalize(key), value)
  } catch {
    // 存储不可用时忽略，不影响功能
  }
}

export function readBool(key: string, fallback: boolean): boolean {
  const raw = readStored(key)
  return raw === null ? fallback : raw === "true"
}

export function readNumber(key: string, fallback: number, min: number, max: number): number {
  const raw = readStored(key)
  if (raw === null) return fallback
  const parsed = Number.parseInt(raw, 10)
  if (!Number.isFinite(parsed)) return fallback
  return Math.max(min, Math.min(max, parsed))
}
