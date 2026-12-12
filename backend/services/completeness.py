# -*- coding: utf-8 -*-
"""缺检完备性闸门（nestpack-06 根治层）。

规则（工单）：
1. 只要内层对象核验对某个作业尚有“空白/未检”的底层成员，任何产出
   “报告通过”结论的提交都必须整单驳回——不写报告主行、不涨计数；
2. 内层对象核验详情、展开对抗报告列表、封存放行附页三处共用本模块的
   同一份链路审计与同一段缺检说明，状态互斥：要么给阻断说明且绝不给
   通过态，要么检满齐备后一同切为报告通过；
3. 封存放行附页只认审计通过的报告号为“可引”，严禁提前圈号；缺检单
   衍生的封存草稿/影子单一律不得充当正式凭证；
4. 出具通过结论的关键区以作业为粒度加进程内串行闩锁，并在 SQLite
   `BEGIN IMMEDIATE` 写事务内完成“审计 -> 判定 -> 主行落库”，
   两路并发抢交同一作业时不会双写主行、不会让表间计数漂移。

本模块只依赖 db，不依赖任何页面服务，避免循环导入；页面服务在写口
里惰性调用它。
"""
from __future__ import annotations

import threading
import time
from typing import Any

from db import audit as db_audit
from db import connect, now_iso

# --- 结论词表 -------------------------------------------------------------
PASS_STATUS = "报告通过"
PASS_VERDICT = "可封存"

# 新引入的受控状态（同步登记进 services.policy.ALLOWED）
STATUS_PENDING = "待检"
STATUS_MISSING_BLOCK = "缺检阻断"
STATUS_REJECTED = "报告未过"
STATUS_VOID = "对账作废"

# 历史假绿报告对账驳回时的回落状态（inner_unchecked 为 0 但存在硬性不合格）
BLOCK_REPORT_STATUS = STATUS_REJECTED

# 首屏明细瀑布的性能预算（毫秒）。聚合详情是单请求单连接，常态远低于此。
DETAIL_BUDGET_MS = 1200

# 成员三态：ok=已形成合格核验结论；bad=已检出硬性不合格；unchecked=空白未检
STATE_OK = "ok"
STATE_BAD = "bad"
STATE_UNCHECKED = "unchecked"

_BAD_MARKERS = (
    "伪装", "循环", "未过", "过深", "未闭", "失败", "阻塞", "驳回", "作废", "损坏",
)
_PENDING_EXACT = {"", "待检", "待核", "待核验", "空白", "未检", "未核验", "待定"}


class CompletenessRejected(ValueError):
    """缺检/不合格闸门驳回；同时是 ValueError，HTTP 层映射为 400。"""

    def __init__(self, reason: str, audit: dict[str, Any] | None = None):
        super().__init__(reason)
        self.reason = reason
        self.audit = audit or {}


# --- 串行控制 ---------------------------------------------------------------
_LOCKS_GUARD = threading.Lock()
_JOB_LOCKS: dict[str, threading.RLock] = {}
_GLOBAL_ISSUE_LOCK = threading.RLock()


def job_lock(key: str) -> threading.RLock:
    """返回某作业（或闸/报告兜底键）专属的可重入串行锁。"""
    with _LOCKS_GUARD:
        lock = _JOB_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _JOB_LOCKS[key] = lock
        return lock


# --- 状态判定 ---------------------------------------------------------------
def member_state(status: Any) -> str:
    """把 inner_objects.status 归为 ok / bad / unchecked 三态。"""
    raw = str(status or "")
    s = raw.strip()
    if s in _PENDING_EXACT:
        return STATE_UNCHECKED
    # 明确的合格结论（“核验通过”，且排除“未通过/不通过”）
    if s == "核验通过" or ("通过" in s and "未通过" not in s and "不通过" not in s):
        return STATE_OK
    if any(marker in s for marker in _BAD_MARKERS):
        return STATE_BAD
    # 草稿/在册/未知等任何没有形成合格核验结论的状态，都算未检齐
    return STATE_UNCHECKED


def is_pass_conclusion(status: Any, verdict: Any = None) -> bool:
    return str(status or "").strip() == PASS_STATUS


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _elapsed_ms(start: float) -> int:
    return max(0, int((time.perf_counter() - start) * 1000))


# --- 链路取数（单连接、少量查询，供聚合详情/附页复用） -----------------------
def _fetch_chain(conn, *, rpt_no: str | None = None, gate_no: str | None = None,
                 job_no: str | None = None) -> dict[str, Any]:
    report = None
    if rpt_no:
        report = conn.execute(
            "SELECT * FROM expand_reports WHERE rpt_no=?", (rpt_no.strip(),)
        ).fetchone()
        if report is not None and not gate_no:
            gate_no = report["gate_no"]

    gate = None
    if gate_no:
        gate = conn.execute(
            "SELECT * FROM depth_gates WHERE gate_no=?", (gate_no.strip(),)
        ).fetchone()
        if gate is not None and not job_no:
            job_no = gate["job_no"]

    # 只给 job_no 时，反向找该作业最新的闸与报告，保证详情多层可挂载
    if job_no and gate is None:
        gate = conn.execute(
            "SELECT * FROM depth_gates WHERE job_no=? ORDER BY id DESC LIMIT 1",
            (job_no.strip(),),
        ).fetchone()
        if gate is not None and not gate_no:
            gate_no = gate["gate_no"]
    if job_no and report is None and gate_no:
        report = conn.execute(
            "SELECT * FROM expand_reports WHERE gate_no=? ORDER BY id DESC LIMIT 1",
            (gate_no,),
        ).fetchone()
        if report is not None and not rpt_no:
            rpt_no = report["rpt_no"]

    job = None
    sniff = None
    pack = None
    if job_no:
        job = conn.execute(
            "SELECT * FROM nest_jobs WHERE job_no=?", (job_no.strip(),)
        ).fetchone()
        if job is not None:
            sniff = conn.execute(
                "SELECT * FROM outer_sniffs WHERE sniff_no=?", (job["sniff_no"],)
            ).fetchone()
            if sniff is not None:
                pack = conn.execute(
                    "SELECT * FROM packs WHERE pack_code=?", (sniff["pack_code"],)
                ).fetchone()

    members: list[dict[str, Any]] = []
    if job_no:
        members = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM inner_objects WHERE job_no=? ORDER BY id",
                (job_no.strip(),),
            ).fetchall()
        ]

    seals: list[dict[str, Any]] = []
    if rpt_no:
        seals = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM seal_stamps WHERE rpt_no=? ORDER BY id",
                (rpt_no.strip(),),
            ).fetchall()
        ]

    return {
        "rpt_no": rpt_no,
        "gate_no": gate_no,
        "job_no": job_no,
        "report": dict(report) if report is not None else None,
        "gate": dict(gate) if gate is not None else None,
        "job": dict(job) if job is not None else None,
        "sniff": dict(sniff) if sniff is not None else None,
        "pack": dict(pack) if pack is not None else None,
        "members": members,
        "seals": seals,
    }


def audit_chain(conn, *, rpt_no: str | None = None, gate_no: str | None = None,
                job_no: str | None = None) -> dict[str, Any]:
    """对一条报告/闸/作业链做缺检完备性审计，返回三处页面共用的判定。"""
    chain = _fetch_chain(conn, rpt_no=rpt_no, gate_no=gate_no, job_no=job_no)
    job_no = chain["job_no"] or job_no or ""

    blank_members: list[dict[str, Any]] = []
    bad_members: list[dict[str, Any]] = []
    ok_members: list[dict[str, Any]] = []
    for member in chain["members"]:
        state = member_state(member.get("status"))
        member["member_state"] = state
        if state == STATE_UNCHECKED:
            blank_members.append(member)
        elif state == STATE_BAD:
            bad_members.append(member)
        else:
            ok_members.append(member)

    gate_reasons: list[str] = []
    gate_ok = True
    gate = chain["gate"]
    if gate is None:
        gate_ok = False
        gate_reasons.append("缺少深度闸记录，深度结论无凭")
    else:
        g_status = str(gate.get("status") or "").strip()
        measured = _f(gate.get("measured_depth"))
        limit = _f(gate.get("max_depth"), 3.0)
        if g_status in ("嵌套过深", "深度未过") or measured > limit:
            gate_ok = False
            gate_reasons.append(
                "深度闸 " + str(gate.get("gate_no")) + " 未过（实测 "
                + str(measured) + " > 允许 " + str(limit) + "，状态 " + g_status + "）"
            )

    sniff_reasons: list[str] = []
    sniff_ok = True
    sniff = chain["sniff"]
    if sniff is None:
        sniff_ok = False
        sniff_reasons.append("缺少外层嗅探记录")
    else:
        s_status = str(sniff.get("status") or "").strip()
        closed = str(sniff.get("closed_flag") or "").strip()
        if s_status in ("嗅探失败", "外层未闭") or closed == "外层未闭":
            sniff_ok = False
            sniff_reasons.append(
                "外层嗅探 " + str(sniff.get("sniff_no")) + " 为 " + (closed or s_status)
            )

    inner_total = len(chain["members"])
    missing = len(blank_members)
    bad_count = len(bad_members)
    # 一个成员都没有，同样属于“底层未检齐”
    complete = inner_total > 0 and missing == 0

    reasons: list[str] = []
    if missing:
        ids = "、".join(
            str(m.get("object_no") or ("#" + str(m.get("id")))) for m in blank_members[:8]
        )
        if missing > 8:
            ids += " 等" + str(missing) + " 个"
        reasons.append(
            "缺检阻断：作业 " + str(job_no or "?") + " 尚有 " + str(missing)
            + " 个底层成员空白未检（" + ids + "），内层对象核验未齐，"
            + "不得出具报告通过结论"
        )
    elif inner_total == 0:
        reasons.append(
            "缺检阻断：作业 " + str(job_no or "?") + " 没有任何内层对象核验记录，"
            + "底层成员未检"
        )
    if bad_count:
        labels = list(dict.fromkeys(str(m.get("status") or "未知") for m in bad_members))
        reasons.append(
            "内层核验有 " + str(bad_count) + " 条硬性不合格结论（" + "、".join(labels) + "）"
        )
    reasons.extend(gate_reasons)
    reasons.extend(sniff_reasons)
    reason = "；".join(reasons)

    pass_allowed = complete and bad_count == 0 and gate_ok and sniff_ok

    report = chain["report"]
    raw_pass = bool(report is not None and is_pass_conclusion(
        report.get("status"), report.get("verdict")
    ))
    # 互斥展示态：只要审计不放行，列表/详情/附页一律给阻断态，绝不并写通过态
    if pass_allowed:
        effective_status = PASS_STATUS if raw_pass else str(
            (report or {}).get("status") or STATUS_PENDING
        )
        pass_visible = bool(raw_pass)
        block_kind = ""
    elif missing:
        effective_status = STATUS_MISSING_BLOCK
        pass_visible = False
        block_kind = "缺检"
    elif bad_count:
        effective_status = "核验未过"
        pass_visible = False
        block_kind = "核验不合格"
    elif not gate_ok:
        effective_status = "嵌套过深" if any("过深" in x for x in gate_reasons) else "深度未过"
        pass_visible = False
        block_kind = "深度未过"
    else:
        effective_status = "外层未闭"
        pass_visible = False
        block_kind = "外层未闭"

    return {
        "job_no": job_no,
        "gate_no": chain["gate_no"],
        "rpt_no": chain["rpt_no"],
        "report": report,
        "gate": chain["gate"],
        "job": chain["job"],
        "sniff": chain["sniff"],
        "pack": chain["pack"],
        "members": chain["members"],
        "seals": chain["seals"],
        "inner_total": inner_total,
        "inner_ok": len(ok_members),
        "inner_unchecked": missing,
        "inner_bad": bad_count,
        "blank_members": blank_members,
        "bad_members": bad_members,
        "gate_ok": gate_ok,
        "sniff_ok": sniff_ok,
        "complete": complete,
        "pass_allowed": pass_allowed,
        "raw_pass": raw_pass,
        "pass_visible": pass_visible,
        "effective_status": effective_status,
        "block_kind": block_kind,
        "reason": reason if not pass_allowed else "",
        "reasons": reasons,
    }


def audit_report(rpt_no: str) -> dict[str, Any]:
    with connect() as conn:
        return audit_chain(conn, rpt_no=rpt_no)


def audit_gate(gate_no: str) -> dict[str, Any]:
    with connect() as conn:
        return audit_chain(conn, gate_no=gate_no)


def audit_job(job_no: str) -> dict[str, Any]:
    with connect() as conn:
        return audit_chain(conn, job_no=job_no)


def audit_ref(ref: str) -> dict[str, Any]:
    """按 rpt_no / gate_no / job_no 任一引用审计（详情接口用）。"""
    key = (ref or "").strip()
    if not key:
        raise ValueError("缺少引用号 rpt_no/gate_no/job_no")
    with connect() as conn:
        # 依次尝试三种单号；以能挂到链上为准
        audit = audit_chain(conn, rpt_no=key)
        if audit["report"] is None and audit["job_no"] in (None, ""):
            audit = audit_chain(conn, gate_no=key)
        if audit["job_no"] in (None, ""):
            audit = audit_chain(conn, job_no=key)
        return audit


def ensure_pass_allowed(audit: dict[str, Any]) -> None:
    if not audit.get("pass_allowed"):
        raise CompletenessRejected(audit.get("reason") or "内层核验未齐，禁止出具报告通过结论", audit)


# --- 列表读模型注解：直接复用审计主口径，三处结论/文案不漂移 -------------
def annotate_report_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """给 expand_reports 列表行附加 chain 对账摘要。

    列表不再自备一套判定，而是在同一连接上逐行调用 audit_chain，
    因此报告列表、详情聚合、作业核验详情与封存附页的状态、计数、原因严格同口径。
    """
    if not rows:
        return rows
    with connect() as conn:
        for row in rows:
            rpt_no = str(row.get("rpt_no") or "").strip()
            if not rpt_no:
                row["chain"] = {
                    "job_no": "", "gate_no": str(row.get("gate_no") or ""),
                    "inner_total": 0, "inner_ok": 0,
                    "inner_unchecked": 0, "inner_bad": 0, "blank_members": [],
                    "pass_allowed": False, "pass_visible": False, "raw_pass": False,
                    "effective_status": STATUS_MISSING_BLOCK,
                    "reason": "报告缺少报告号，无法做链路对账",
                }
                continue
            a = audit_chain(conn, rpt_no=rpt_no)
            row["chain"] = {
                "job_no": a.get("job_no") or "",
                "gate_no": a.get("gate_no") or "",
                "inner_total": a["inner_total"],
                "inner_ok": a["inner_ok"],
                "inner_unchecked": a["inner_unchecked"],
                "inner_bad": a["inner_bad"],
                "blank_members": [
                    {"object_no": m.get("object_no"), "status": m.get("status"), "id": m.get("id")}
                    for m in a["blank_members"]
                ],
                "pass_allowed": a["pass_allowed"],
                "pass_visible": a["pass_visible"],
                "raw_pass": a["raw_pass"],
                "effective_status": a["effective_status"],
                "reason": a["reason"],
            }
    return rows


# --- 规范化的通过结论提交（串行 + 事务 + 主行唯一口径） ----------------------
def _next_rpt_no(conn) -> str:
    rows = conn.execute(
        "SELECT rpt_no FROM expand_reports WHERE rpt_no GLOB 'RPT-[0-9]*'"
    ).fetchall()
    max_no = 0
    for r in rows:
        tail = str(r["rpt_no"]).split("-", 1)[1]
        if tail.isdigit():
            max_no = max(max_no, int(tail))
    return "RPT-" + str(max_no + 1).zfill(2)


def issue_pass_conclusion(payload: dict[str, Any], actor: str = "system") -> dict[str, Any]:
    """在作业串行闩锁与 IMMEDIATE 写事务内，审计并落库唯一的报告通过主行。

    缺检/不合格时抛 CompletenessRejected（整单驳回，不产生任何写入）；
    并发两路抢交同一作业时，锁把“审计+落库”变成临界区，且同一闸号的
    通过主行只保留一行（按给定 rpt_no 或闸号既有通过行幂等归并）。
    """
    started = time.perf_counter()
    data = dict(payload or {})
    rpt_no = str(data.get("rpt_no") or "").strip()
    gate_no = str(data.get("gate_no") or "").strip()
    job_no = str(data.get("job_no") or "").strip()

    if not (rpt_no or gate_no or job_no):
        raise ValueError("提交报告通过结论必须指定 rpt_no / gate_no / job_no")

    # 先解析出作业键，用于选择串行闩锁
    with connect() as conn:
        if rpt_no and not gate_no:
            row = conn.execute(
                "SELECT gate_no FROM expand_reports WHERE rpt_no=?", (rpt_no,)
            ).fetchone()
            if row is not None:
                gate_no = row["gate_no"]
        if gate_no and not job_no:
            g = conn.execute(
                "SELECT job_no FROM depth_gates WHERE gate_no=?", (gate_no,)
            ).fetchone()
            if g is not None:
                job_no = g["job_no"]
        if job_no and not gate_no:
            g = conn.execute(
                "SELECT gate_no FROM depth_gates WHERE job_no=? ORDER BY id DESC LIMIT 1",
                (job_no,),
            ).fetchone()
            if g is not None:
                gate_no = g["gate_no"]

    lock_key = job_no or ("gate:" + gate_no) or ("rpt:" + rpt_no)
    with job_lock(lock_key):
        conn = connect()
        item_id = None
        action = "create"
        final_rpt = rpt_no
        try:
            # 立即拿 SQLite 写锁，跨线程/跨连接的写临界区也由文件锁兜底
            conn.execute("BEGIN IMMEDIATE")
            audit = audit_chain(
                conn, rpt_no=rpt_no or None, gate_no=gate_no or None, job_no=job_no or None
            )
            ensure_pass_allowed(audit)

            ts = now_iso()
            try:
                score = float(data.get("score")) if data.get("score") not in (None, "") else 100.0
            except (TypeError, ValueError) as exc:
                raise ValueError("对抗分必须是数字") from exc
            note = str(data.get("note") or "检满齐备，串行闩锁内出具报告通过")
            actor_name = actor or "system"

            existing = None
            if rpt_no:
                existing = conn.execute(
                    "SELECT * FROM expand_reports WHERE rpt_no=?", (rpt_no,)
                ).fetchone()
            if existing is None and gate_no:
                existing = conn.execute(
                    "SELECT * FROM expand_reports WHERE gate_no=? AND status=?",
                    (gate_no, PASS_STATUS),
                ).fetchone()

            if existing is not None:
                item_id = int(existing["id"])
                final_rpt = existing["rpt_no"]
                conn.execute(
                    "UPDATE expand_reports SET score=?, verdict=?, status=?, note=?, actor=?, "
                    "updated_at=? WHERE id=?",
                    (score, PASS_VERDICT, PASS_STATUS, note, actor_name, ts, item_id),
                )
                action = "status"
            else:
                if not final_rpt:
                    final_rpt = _next_rpt_no(conn)
                cur = conn.execute(
                    "INSERT INTO expand_reports(rpt_no, gate_no, score, verdict, status, note, actor, "
                    "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (final_rpt, gate_no or (audit.get("gate_no") or ""), score, PASS_VERDICT,
                     PASS_STATUS, note, actor_name, ts, ts),
                )
                item_id = int(cur.lastrowid)
                action = "create"
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    db_audit(
        "expand_reports", item_id or 0, action,
        "报告通过结论串行提交 rpt=" + str(final_rpt) + " job=" + str(job_no or ""),
        actor or "system",
    )
    # 惰性导入，避免与页面服务形成导入环
    from services.expand_report_service import get_item

    item = get_item(item_id)
    if item is None:
        raise ValueError("报告主行写入后读取失败")
    item["audit"] = audit_report(final_rpt)
    item["issue_ms"] = _elapsed_ms(started)
    return item


# --- 封存放行附页对账 -------------------------------------------------------
def seal_appendix() -> dict[str, Any]:
    """封存放行附页：逐报告对账，给出可否引用（圈号）的唯一结论。"""
    started = time.perf_counter()
    items: list[dict[str, Any]] = []
    with connect() as conn:
        reports = conn.execute("SELECT * FROM expand_reports ORDER BY id").fetchall()
        for r in reports:
            audit = audit_chain(conn, rpt_no=r["rpt_no"])
            claims = [
                {
                    "seal_no": s.get("seal_no"),
                    "status": s.get("status"),
                    "stamp": s.get("stamp"),
                    "signer": s.get("signer"),
                    "formal": str(s.get("status") or "") in ("已封存", "已盖章", "盖章放行", "放行"),
                }
                for s in audit["seals"]
            ]
            items.append({
                "rpt_no": r["rpt_no"],
                "report_id": r["id"],
                "report_status": r["status"],
                "verdict": r["verdict"],
                "score": r["score"],
                "gate_no": r["gate_no"],
                "job_no": audit["job_no"],
                "inner_total": audit["inner_total"],
                "inner_ok": audit["inner_ok"],
                "inner_unchecked": audit["inner_unchecked"],
                "inner_bad": audit["inner_bad"],
                "blank_members": [
                    {"object_no": m.get("object_no"), "status": m.get("status")}
                    for m in audit["blank_members"]
                ],
                "citable": bool(audit["pass_allowed"] and is_pass_conclusion(r["status"], r["verdict"])),
                "pass_allowed": bool(audit["pass_allowed"]),
                "chain_pass_allowed": bool(audit["pass_allowed"]),
                "raw_pass": bool(is_pass_conclusion(r["status"], r["verdict"])),
                "pass_visible": bool(audit["pass_allowed"] and is_pass_conclusion(r["status"], r["verdict"])),
                "effective_status": audit["effective_status"],
                "reason": audit["reason"] or ("三项齐备，报告 " + r["rpt_no"] + " 可引用于封存放行"),
                "seal_claims": claims,
                "shadow_claims": [c for c in claims if not c["formal"] and c["status"] != STATUS_VOID],
                "void_claims": [c for c in claims if c["status"] == STATUS_VOID],
            })
    citable = [it for it in items if it["citable"]]
    blocked = [it for it in items if not it["citable"]]
    return {
        "title": "封存放行附页 · 缺检对账",
        "budget_ms": DETAIL_BUDGET_MS,
        "server_elapsed_ms": _elapsed_ms(started),
        "total": len(items),
        "citable_count": len(citable),
        "blocked_count": len(blocked),
        "items": items,
        "policy": "内层核验空白未齐或存在不合格结论的报告一律不可引用、不得提前圈号；"
                  "只有核验齐备且闸/嗅探通过的报告才可进入封存放行。",
    }


def assert_seal_claim_allowed(rpt_no: str) -> dict[str, Any]:
    """封存写口（新建封存单/盖章）前的对账闸门。"""
    key = (rpt_no or "").strip()
    if not key:
        raise CompletenessRejected("封存附页对账：必须点名一条展开对抗报告号")
    audit = audit_report(key)
    if not audit["report"]:
        raise CompletenessRejected("封存附页对账：找不到报告号 " + key, audit)
    if not audit["pass_allowed"]:
        raise CompletenessRejected(
            "封存附页严禁提前圈号：" + audit["reason"], audit
        )
    if not audit["raw_pass"]:
        raise CompletenessRejected(
            "封存附页严禁提前圈号：报告 " + key + " 当前结论是 "
            + str(audit["report"].get("status") or "未知")
            + "，尚未出具报告通过，不得圈占为放行凭证",
            audit,
        )
    return audit


# --- 账实核对：把历史遗留的假绿主行/影子圈占单驳回作废 ----------------------
def reconcile_ledger(actor: str = "system-对账") -> list[dict[str, Any]]:
    """启动/按需对账：把“通过主行但核验边不齐”的报告整单驳回，
    把引用这类报告的封存圈占单标记为对账作废（保留痕迹，不作正式凭证）。"""
    actions: list[dict[str, Any]] = []
    ts = now_iso()
    with connect() as conn:
        reports = conn.execute("SELECT * FROM expand_reports ORDER BY id").fetchall()
        for r in reports:
            audit = audit_chain(conn, rpt_no=r["rpt_no"])
            if is_pass_conclusion(r["status"], r["verdict"]) and not audit["pass_allowed"]:
                reason = audit["reason"] or "内层核验未齐"
                note = "[账实对账] 核验边未齐，原报告通过结论整单驳回：" + reason
                conn.execute(
                    "UPDATE expand_reports SET status=?, verdict=?, note=?, actor=?, updated_at=? WHERE id=?",
                    (STATUS_MISSING_BLOCK if audit["inner_unchecked"] else BLOCK_REPORT_STATUS,
                     "禁封存", note, actor, ts, r["id"]),
                )
                actions.append({"table": "expand_reports", "id": r["id"], "no": r["rpt_no"],
                                "action": "reject-pass", "reason": reason})

        seals = conn.execute("SELECT * FROM seal_stamps ORDER BY id").fetchall()
        for s in seals:
            audit = audit_chain(conn, rpt_no=s["rpt_no"])
            if str(s["status"] or "") == STATUS_VOID:
                continue
            if not audit["pass_allowed"]:
                reason = audit["reason"] or "报告不可引"
                conn.execute(
                    "UPDATE seal_stamps SET status=?, stamp=?, note=?, actor=?, updated_at=? WHERE id=?",
                    (STATUS_VOID, "作废", "[账实对账] 缺检/不合格单的提前圈占作废，不得充当正式凭证：" + reason,
                     actor, ts, s["id"]),
                )
                actions.append({"table": "seal_stamps", "id": s["id"], "no": s["seal_no"],
                                "rpt_no": s["rpt_no"], "action": "void-claim", "reason": reason})
        conn.commit()

    for act in actions:
        db_audit(act["table"], act["id"], act["action"],
                 str(act.get("reason") or "")[:500], actor)
    return actions


# --- 首屏聚合详情（单请求，带耗时与预算） -----------------------------------
def report_detail(ref: str) -> dict[str, Any]:
    started = time.perf_counter()
    audit = audit_ref(ref)
    return {
        "ref": ref,
        "budget_ms": DETAIL_BUDGET_MS,
        "server_elapsed_ms": _elapsed_ms(started),
        "within_budget": _elapsed_ms(started) <= DETAIL_BUDGET_MS,
        "audit": audit,
    }


def job_audit(job_no: str) -> dict[str, Any]:
    started = time.perf_counter()
    audit = audit_job(job_no)
    return {
        "job_no": job_no,
        "budget_ms": DETAIL_BUDGET_MS,
        "server_elapsed_ms": _elapsed_ms(started),
        "within_budget": _elapsed_ms(started) <= DETAIL_BUDGET_MS,
        "audit": audit,
    }
