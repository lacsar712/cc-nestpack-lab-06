# -*- coding: utf-8 -*-
"""联读门闩 · 嵌套容器展开对抗。

nestpack-06：所有跨表联读统一走 services.completeness 的缺检完备性审计，
保证内层核验详情、展开对抗报告列表、封存放行附页三处口径与文案一致、
状态互斥；写结论的并发串行控制也在 completeness 内完成。
"""
from __future__ import annotations

from importlib import import_module
from typing import Any

from db import connect
from services import completeness

BUNDLE_CALLS = [
    ("pack_service", "pack_bundle"),
    ("outersniff_service", "osnf_bundle"),
    ("nest_expand_service", "nest_bundle"),
    ("depth_gate_service", "dpth_bundle"),
    ("inner_verify_service", "innr_bundle"),
    ("expand_report_service", "rprt_bundle"),
    ("seal_stamp_service", "seal_bundle")
]
BAD_STATUS = ('嗅探失败', '外层未闭', '展开失败', '嵌套过深', '深度未过', '内层伪装', '循环嵌套', '核验未过', '报告未过', '阻塞')
TITLES = {'packs': '包册登记', 'outersniffs': '外层嗅探', 'nestjobs': '嵌套展开', 'depthgates': '深度闸', 'inners': '内层对象核验', 'reports': '展开对抗报告', 'seals': '封存放行'}


def snapshot(ref: str = "") -> dict[str, Any]:
    packs = {}
    with connect() as conn:
        packs["packs"] = conn.execute("SELECT * FROM packs ORDER BY id DESC LIMIT 8").fetchall()
        packs["outersniffs"] = conn.execute("SELECT * FROM outer_sniffs ORDER BY id DESC LIMIT 8").fetchall()
        packs["nestjobs"] = conn.execute("SELECT * FROM nest_jobs ORDER BY id DESC LIMIT 8").fetchall()
        packs["depthgates"] = conn.execute("SELECT * FROM depth_gates ORDER BY id DESC LIMIT 8").fetchall()
        packs["inners"] = conn.execute("SELECT * FROM inner_objects ORDER BY id DESC LIMIT 8").fetchall()
        packs["reports"] = conn.execute("SELECT * FROM expand_reports ORDER BY id DESC LIMIT 8").fetchall()
        packs["seals"] = conn.execute("SELECT * FROM seal_stamps ORDER BY id DESC LIMIT 8").fetchall()
    pages = {key: [dict(row) for row in rows] for key, rows in packs.items()}
    checks = []
    for key, rows in pages.items():
        ok = bool(rows)
        detail = ("已有记录" if ok else "尚无记录")
        if ref:
            detail = detail + " · 引用=" + ref
        checks.append({"title": TITLES[key], "ok": ok, "detail": detail})
    from services.rules import rules_bundle
    return {
        "ref": ref,
        "pages": pages,
        "rules": rules_bundle(),
        "readiness": {"summary_zh": "嵌套展开链齐套概览", "checks": checks},
    }


def triage() -> dict[str, Any]:
    items = []
    snap = snapshot()
    for check in snap["readiness"]["checks"]:
        if not check["ok"]:
            items.append({"kind": "缺册", "ref": check["title"], "text": check["detail"]})
    queries = [
        ("packs", "包册登记"),
        ("outer_sniffs", "外层嗅探"),
        ("nest_jobs", "嵌套展开"),
        ("depth_gates", "深度闸"),
        ("inner_objects", "内层对象核验"),
        ("expand_reports", "展开对抗报告"),
        ("seal_stamps", "封存放行"),
    ]
    holders = ",".join("?" for _ in BAD_STATUS)
    for table, title in queries:
        with connect() as conn:
            bad = conn.execute(
                "SELECT count(*) AS c FROM " + table + " WHERE status IN (" + holders + ")",
                BAD_STATUS,
            ).fetchone()["c"]
        if bad:
            items.append({"kind": "未闭合", "ref": title, "text": "有" + str(bad) + "条失败、过深、伪装或未过"})

    # nestpack-06：把“空白未检”的缺检单显式送进每个页面的阻断队列，
    # 与报告列表/内层详情/封存附页使用同一段审计文案。
    try:
        appendix = completeness.seal_appendix()
        for row in appendix["items"]:
            if row["inner_unchecked"] > 0:
                items.append({
                    "kind": "缺检",
                    "ref": "内层对象核验·" + str(row.get("job_no") or row["rpt_no"]),
                    "text": row["reason"],
                    "rpt_no": row["rpt_no"],
                    "job_no": row.get("job_no"),
                })
            elif not row["citable"] and row["inner_bad"] > 0:
                items.append({
                    "kind": "核验未过",
                    "ref": "内层对象核验·" + str(row.get("job_no") or row["rpt_no"]),
                    "text": row["reason"],
                    "rpt_no": row["rpt_no"],
                    "job_no": row.get("job_no"),
                })
    except Exception:
        # 阻断队列是辅助视图，不应因对账异常拖垮首屏
        pass

    from services.rules import all_rule_entries
    for entry in all_rule_entries():
        items.append({"kind": "规则提示", "ref": entry["slug"], "text": entry["hint"]})
    return {"count": len(items), "items": items}


def collect_bundles() -> list[dict[str, Any]]:
    found = []
    for mod_name, fn_name in BUNDLE_CALLS:
        module = import_module("services." + mod_name)
        lines = getattr(module, fn_name)()
        found.append({"module": mod_name, "lines": lines, "count": len(lines)})
    return found


def board() -> dict[str, Any]:
    bundles = collect_bundles()
    from services.rules import rules_bundle
    return {
        "title": "嵌套展开对抗台",
        "chain": "包册登记 → 外层嗅探 → 嵌套展开 → 深度闸 → 内层对象核验 → 展开对抗报告 → 封存放行",
        "triage": triage(),
        "rules": rules_bundle(),
        "bundles": bundles,
        "bundle_count": len(bundles),
        "missing_gate": {
            "detail_budget_ms": completeness.DETAIL_BUDGET_MS,
            "block_status": completeness.STATUS_MISSING_BLOCK,
            "void_status": completeness.STATUS_VOID,
        },
    }


# --- nestpack-06 三处一致的联读入口 -----------------------------------------
def seal_check(rpt_no: str) -> dict[str, Any]:
    """封存判断：以报告自身链路为作用域，缺检/不合格一律阻塞并给出统一说明。"""
    key = (rpt_no or "").strip()
    if not key:
        return {"status": "阻塞", "seal_ok": False, "reason": "要先点名一条展开对抗报告"}
    audit = completeness.audit_report(key)
    row = audit.get("report")
    if not row:
        return {"status": "阻塞", "seal_ok": False, "reason": "找不到报告号 " + key}
    if audit["pass_allowed"] and audit["raw_pass"]:
        return {
            "status": "已封存",
            "seal_ok": True,
            "reason": "报告通过且内层成员全部检满、无伪装/循环，深度闸与外层嗅探齐全，可以封存",
            "report": row,
            "audit": _audit_public(audit),
        }
    return {
        "status": "阻塞",
        "seal_ok": False,
        "reason": audit["reason"] or "报告未过，不得封存放行",
        "report": row,
        "audit": _audit_public(audit),
        "open_inner": audit["bad_members"] + audit["blank_members"],
        "open_depth": [audit["gate"]] if audit.get("gate") and not audit["gate_ok"] else [],
        "open_sniff": [audit["sniff"]] if audit.get("sniff") and not audit["sniff_ok"] else [],
    }


def _audit_public(audit: dict[str, Any]) -> dict[str, Any]:
    """去掉体积较大的原始行，保留页面需要的对账字段。"""
    return {
        "job_no": audit.get("job_no"),
        "gate_no": audit.get("gate_no"),
        "rpt_no": audit.get("rpt_no"),
        "inner_total": audit.get("inner_total"),
        "inner_ok": audit.get("inner_ok"),
        "inner_unchecked": audit.get("inner_unchecked"),
        "inner_bad": audit.get("inner_bad"),
        "blank_members": audit.get("blank_members"),
        "bad_members": audit.get("bad_members"),
        "gate_ok": audit.get("gate_ok"),
        "sniff_ok": audit.get("sniff_ok"),
        "complete": audit.get("complete"),
        "pass_allowed": audit.get("pass_allowed"),
        "pass_visible": audit.get("pass_visible"),
        "effective_status": audit.get("effective_status"),
        "block_kind": audit.get("block_kind"),
        "reason": audit.get("reason"),
    }


def report_detail(ref: str) -> dict[str, Any]:
    """展开报告详情：单请求聚合多层明细（首屏瀑布只发一次接口）。"""
    return completeness.report_detail(ref)


def job_audit(job_no: str) -> dict[str, Any]:
    """内层对象核验详情：按作业返回逐成员三态与缺检说明。"""
    return completeness.job_audit(job_no)


def seal_appendix() -> dict[str, Any]:
    """封存放行附页：逐报告对账与可引/圈号结论。"""
    return completeness.seal_appendix()


def issue_report_pass(body: dict[str, Any], actor: str) -> dict[str, Any]:
    """并发安全的报告通过结论提交（作业串行闩锁 + IMMEDIATE 事务）。"""
    return completeness.issue_pass_conclusion(body or {}, actor or "system")


def reconcile_ledger() -> list[dict[str, Any]]:
    """账实核对：驳回历史假绿主行、作废提前圈占的封存影子单。"""
    return completeness.reconcile_ledger()
