/**
 * 问题详情：后端契约类报错（英文 Pydantic 原文）先给中文可操作提示，
 * 原文保留为次要行，便于对照后端口径，不做伪造翻译。
 */
import React from "react"
import { problemHint, type MunicipalProblemItem } from "./municipalHelpers"

export const ProblemDetail: React.FC<{ prob: MunicipalProblemItem; clamp?: boolean }> = ({ prob, clamp = false }) => {
  const hint = problemHint(prob)
  if (!hint) {
    return (
      <p className={`text-[11px] text-muted-foreground leading-snug ${clamp ? "line-clamp-2" : ""}`}>
        {prob.detail}
      </p>
    )
  }
  return (
    <div className="space-y-0.5">
      <p className="text-[11px] font-medium text-foreground leading-snug">{hint.title}</p>
      <p className="text-[11px] text-muted-foreground leading-snug">{hint.action}</p>
      <p className="text-[10px] font-mono text-muted-foreground/70 leading-snug break-all">{prob.detail}</p>
    </div>
  )
}
