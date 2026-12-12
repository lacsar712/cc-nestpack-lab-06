# -*- coding: utf-8 -*-
from __future__ import annotations

_BASE_STATUSES = [
    '草稿', '在册', '已嗅探', '嗅探失败', '外层未闭', '展开中', '已展开',
    '展开失败', '嵌套过深', '深度通过', '深度未过', '内层伪装', '循环嵌套',
    '核验通过', '核验未过', '报告通过', '报告未过', '已封存', '阻塞', '观察中',
    # nestpack-06 缺检闸门新增的受控状态
    '待检', '缺检阻断', '对账作废', '作废',
]

# 七张台账共用同一份状态词表（保持历史取值全部合法，仅做超集扩展）
ALLOWED = {table: list(_BASE_STATUSES) for table in (
    'packs', 'outer_sniffs', 'nest_jobs', 'depth_gates', 'inner_objects',
    'expand_reports', 'seal_stamps',
)}


def validate_status(table: str, status: str) -> None:
    allowed = ALLOWED.get(table)
    if allowed is None:
        return
    if status not in allowed:
        raise ValueError("状态不允许: " + str(status))


def transition_note(table: str, old: str, new: str) -> str:
    return str(table) + " " + str(old) + " -> " + str(new)


def policy_bundle() -> dict:
    return {
        "product": "cc-nestpack-lab",
        "title": "嵌套展开对抗台",
        "chain": "包册登记 → 外层嗅探 → 嵌套展开 → 深度闸 → 内层对象核验 → 展开对抗报告 → 封存放行",
        "port": 15500,
        "tables": list(ALLOWED.keys()),
        "missing_gate": {
            "pending_statuses": ["", "待检", "待核", "空白", "未检", "草稿", "在册"],
            "block_status": "缺检阻断",
            "void_status": "对账作废",
            "detail_budget_ms": 1200,
        },
    }
