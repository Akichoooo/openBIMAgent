"""归档范例检索的特征提取纯函数（从 server/runs.py 拆出，零状态依赖）。"""

from __future__ import annotations

import json
import re
from pathlib import Path

DOMAIN_KEYWORDS: dict[str, str] = {
    "污水": "domain:sewage",
    "雨水": "domain:storm",
    "给水": "domain:water_supply",
    "再生水": "domain:reclaimed",
    "电力": "domain:power",
    "通信": "domain:telecom",
    "燃气": "domain:gas",
}

DN_PATTERN = re.compile(r"dn\s*(\d{3,4})")


def bigrams(text: str) -> set[str]:
    """CJK 友好的二元 token 集（英文按词、其余按字 bigram），用于归档相似度检索。"""
    tokens: set[str] = set()
    word = ""
    for ch in text.lower():
        if ch.isascii() and ch.isalnum():
            word += ch
            continue
        if word:
            tokens.add(word)
            word = ""
        if not ch.isspace():
            tokens.add(ch)
    if word:
        tokens.add(word)
    return tokens


def text_features(text: str) -> set[str]:
    """从文本提取结构化特征：领域标签 + DN 管径值（确定性，无向量）。"""
    low = text.lower()
    features = {tag for keyword, tag in DOMAIN_KEYWORDS.items() if keyword in low}
    features.update(f"dn:{m.group(1)}" for m in DN_PATTERN.finditer(low))
    return features


def ir_features(ir_path: Path) -> set[str]:
    """从归档 compiled_utility_ir.json 提取领域/DN/rule_id 特征；读取失败降级为空集。"""
    try:
        data = json.loads(ir_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return set()
    features = text_features(json.dumps(data, ensure_ascii=False))
    for evidence in data.get("evidence") or []:
        rule_id = evidence.get("rule_id")
        if rule_id:
            features.add(f"rule:{rule_id}")
    return features


__all__ = [
    "DN_PATTERN",
    "DOMAIN_KEYWORDS",
    "bigrams",
    "ir_features",
    "text_features",
]
