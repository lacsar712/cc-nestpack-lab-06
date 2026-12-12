# -*- coding: utf-8 -*-
"""nestpack-06 根因修复的回归测试。

对应工单三个隐藏测型：
  失败测甲：JOB-01 仍有底层成员空白未检时，报告通过结论必须整单驳回，主行不双写、计数不偏；
  失败测乙：封存放行附页不得把缺检单认作齐备可引，提前圈占的封存单必须作废/被写口拒绝；
  争用失败测：两个会话/线程并发抢交同一缺检单，串行控制下双双驳回且表间计数稳定；
另覆盖：检满齐备后三处同切通过态、并发齐备抢交归并为唯一主行、聚合详情性能预算、
HTTP 核心路由鉴权与错误体、状态词三态归类。

所有用例使用 tmp_path 作为 NESTPACK_DATA，与任何运行中的服务器数据隔离。
"""
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

BLANK_ID = "OBJ-BLANK-GUARD"


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    """每用例一套全新七表台账 + 用户，并执行启动对账。"""
    monkeypatch.setenv("NESTPACK_DATA", str(tmp_path))
    from auth import ensure_users
    from db import connect
    from seed import seed_data
    from services import completeness as C

    ensure_users()
    seed_data()
    # 模拟 http_core.boot() 的账实核对
    C.reconcile_ledger()
    return C


def _add_blank(conn, object_no=BLANK_ID, status=""):
    conn.execute(
        "INSERT INTO inner_objects(object_no, job_no, declared_type, parent_ref, status, note, actor,"
        " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (object_no, "JOB-01", "负载袋", "9", status, "回归：底层成员空白未检",
         "pytest", "2026-12-12T12:00:00+08:00", "2026-12-12T12:00:00+08:00"),
    )
    conn.commit()


def _set_job_members_pass(conn, job_no="JOB-01"):
    conn.execute(
        "UPDATE inner_objects SET status='核验通过', note='回归补齐' WHERE job_no=?",
        (job_no,),
    )
    conn.commit()


def _counts(conn):
    return {
        "reports": conn.execute("SELECT COUNT(*) c FROM expand_reports").fetchone()["c"],
        "pass_gat01": conn.execute(
            "SELECT COUNT(*) c FROM expand_reports WHERE gate_no='GAT-01' AND status='报告通过'"
        ).fetchone()["c"],
        "seals": conn.execute("SELECT COUNT(*) c FROM seal_stamps").fetchone()["c"],
    }


# --- 状态三态词表 -----------------------------------------------------------
def test_member_state_classification(lab):
    C = lab
    assert C.member_state("") == C.STATE_UNCHECKED
    assert C.member_state("待检") == C.STATE_UNCHECKED
    assert C.member_state("空白") == C.STATE_UNCHECKED
    assert C.member_state("草稿") == C.STATE_UNCHECKED  # 未形成合格结论
    assert C.member_state("核验通过") == C.STATE_OK
    assert C.member_state("内层伪装") == C.STATE_BAD
    assert C.member_state("循环嵌套") == C.STATE_BAD
    assert C.member_state("嵌套过深") == C.STATE_BAD


# --- 启动对账：历史假绿与提前圈占被纠正 -------------------------------------
def test_boot_reconcile_demotes_fake_green_and_voids_claims(lab):
    C = lab
    from db import connect
    with connect() as conn:
        rpt01 = conn.execute(
            "SELECT status,verdict FROM expand_reports WHERE rpt_no='RPT-01'"
        ).fetchone()
        sel01 = conn.execute(
            "SELECT status,stamp FROM seal_stamps WHERE seal_no='SEL-01'"
        ).fetchone()
    assert rpt01["status"] != "报告通过"
    assert rpt01["verdict"] == "禁封存"
    assert sel01["status"] == C.STATUS_VOID
    assert sel01["stamp"] == "作废"
    # 再跑一次对账必须幂等：没有新动作
    again = C.reconcile_ledger()
    assert again == []


# --- 失败测甲 ---------------------------------------------------------------
def test_failure_jia_blank_blocks_all_pass_write_paths(lab):
    C = lab
    from db import connect
    from services import expand_report_service as reps

    with connect() as conn:
        _add_blank(conn)
        before = _counts(conn)

    # 统一审计口径：缺检阻断，原因点名空白对象
    audit = C.audit_job("JOB-01")
    assert audit["complete"] is False
    assert audit["inner_unchecked"] == 1
    assert audit["inner_bad"] == 2
    assert audit["pass_allowed"] is False
    assert audit["effective_status"] == C.STATUS_MISSING_BLOCK
    assert BLANK_ID in audit["reason"] and "缺检阻断" in audit["reason"]

    # 路径 1：专用通过口（新单号）——整单驳回，零写入
    with pytest.raises(C.CompletenessRejected) as ei:
        C.issue_pass_conclusion(
            {"rpt_no": "RPT-GUARD-JIA", "gate_no": "GAT-01", "score": 96,
             "verdict": "可封存", "status": "报告通过"}, actor="pytest")
    assert "缺检阻断" in str(ei.value) and BLANK_ID in ei.value.reason
    assert ei.value.audit["inner_unchecked"] == 1

    # 路径 2：通用报告新建口（status=报告通过 委托同一闸门）
    with pytest.raises(C.CompletenessRejected):
        reps.create_item(
            {"rpt_no": "RPT-GUARD-JIA2", "gate_no": "GAT-01", "score": 96,
             "verdict": "可封存", "status": "报告通过", "note": "甲"}, "pytest")

    # 路径 3：既有 RPT-01 的状态翻转口
    with connect() as conn:
        rid = conn.execute("SELECT id FROM expand_reports WHERE rpt_no='RPT-01'").fetchone()["id"]
    with pytest.raises(C.CompletenessRejected):
        reps.update_status(rid, "报告通过", "pytest")

    # 列表读模型同样标注为不可见通过态，且带 inner_ok
    rows = reps.list_items()
    r01 = next(r for r in rows if r["rpt_no"] == "RPT-01")
    chain = r01["chain"]
    assert chain["effective_status"] == C.STATUS_MISSING_BLOCK
    assert chain["pass_visible"] is False
    assert chain["pass_allowed"] is False
    assert chain["inner_unchecked"] == 1 and chain["inner_ok"] == 1
    assert any(m["object_no"] == BLANK_ID for m in chain["blank_members"])

    with connect() as conn:
        after = _counts(conn)
        shadow = conn.execute(
            "SELECT COUNT(*) c FROM expand_reports WHERE rpt_no IN "
            "('RPT-GUARD-JIA','RPT-GUARD-JIA2')"
        ).fetchone()["c"]
        rpt01_now = conn.execute(
            "SELECT status FROM expand_reports WHERE rpt_no='RPT-01'"
        ).fetchone()["status"]
    assert after == before  # 主行总数与各表计数不偏
    assert shadow == 0       # 缺检衍生的影子单子不得落库
    assert rpt01_now == C.STATUS_REJECTED


# --- 失败测乙 ---------------------------------------------------------------
def test_failure_yi_appendix_rejects_citation_and_claim(lab):
    C = lab
    from db import connect
    from services import seal_stamp_service as seals
    from services.nest_gate import seal_check

    with connect() as conn:
        _add_blank(conn)

    appendix = C.seal_appendix()
    item = next(it for it in appendix["items"] if it["rpt_no"] == "RPT-01")
    assert item["citable"] is False
    assert item["pass_allowed"] is False and item["raw_pass"] is False
    assert item["effective_status"] == C.STATUS_MISSING_BLOCK
    assert item["inner_unchecked"] == 1
    assert any(m["object_no"] == BLANK_ID for m in item["blank_members"])
    void_nos = [c["seal_no"] for c in item["void_claims"]]
    assert "SEL-01" in void_nos
    # 任何仍挂在该单上的圈占都不得是正式有效凭证
    assert all(c["status"] == C.STATUS_VOID for c in item["seal_claims"])
    assert appendix["citable_count"] == 0

    # 封存写口：提前圈号整单驳回，封存表不新增
    with pytest.raises(C.CompletenessRejected) as ei:
        seals.create_item(
            {"seal_no": "SEL-GUARD-YI", "rpt_no": "RPT-01", "signer": "测试",
             "stamp": "圈", "status": "已封存"}, "pytest")
    assert "严禁提前圈号" in str(ei.value) and "缺检阻断" in str(ei.value)
    with connect() as conn:
        assert conn.execute(
            "SELECT COUNT(*) c FROM seal_stamps WHERE seal_no='SEL-GUARD-YI'"
        ).fetchone()["c"] == 0

    # 联读 seal-check 与附页同一口径
    check = seal_check("RPT-01")
    assert check["seal_ok"] is False
    assert "缺检阻断" in check["reason"] and BLANK_ID in check["reason"]

    # 直接闸门函数同样拒绝
    with pytest.raises(C.CompletenessRejected):
        C.assert_seal_claim_allowed("RPT-01")


# --- 争用失败测：缺检单双并发，双双驳回且计数稳定 -----------------------------
def test_race_blocked_job_two_sessions_both_reject_no_drift(lab):
    C = lab
    from db import connect

    with connect() as conn:
        _add_blank(conn)
        before = _counts(conn)

    barrier = threading.Barrier(2)
    outcomes = []

    def submit(tag, rpt_no):
        barrier.wait()
        try:
            C.issue_pass_conclusion(
                {"rpt_no": rpt_no, "gate_no": "GAT-01", "score": 88,
                 "status": "报告通过", "note": "争用-" + tag}, actor="race")
            outcomes.append((tag, "ok"))
        except C.CompletenessRejected as exc:
            outcomes.append((tag, "reject:" + exc.reason[:20]))
        except Exception as exc:  # noqa: BLE001 - 测试要把任何异常都暴露出来
            outcomes.append((tag, "error:" + repr(exc)))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(submit, "A", "RPT-RACE-BLK-A"),
                pool.submit(submit, "B", "RPT-RACE-BLK-B")]
        for f in futs:
            f.result(timeout=30)

    assert len(outcomes) == 2
    assert all(status.startswith("reject:") for _, status in outcomes), outcomes
    with connect() as conn:
        after = _counts(conn)
        shadow = conn.execute(
            "SELECT COUNT(*) c FROM expand_reports WHERE rpt_no IN "
            "('RPT-RACE-BLK-A','RPT-RACE-BLK-B')"
        ).fetchone()["c"]
    assert after == before
    assert shadow == 0
    assert after["pass_gat01"] == 0


# --- 齐备后互斥翻转 + 并发归并唯一主行 ---------------------------------------
def test_complete_chain_flips_together_and_race_collapses_to_one_row(lab):
    C = lab
    from db import connect
    from services import seal_stamp_service as seals

    with connect() as conn:
        _set_job_members_pass(conn)
        before = _counts(conn)

    # 详情/附页立即认可“可出具通过”，但在正式提交结论前不得虚构通过态
    audit = C.audit_job("JOB-01")
    assert audit["complete"] is True and audit["pass_allowed"] is True
    assert audit["raw_pass"] is False and audit["pass_visible"] is False
    assert audit["effective_status"] == C.STATUS_REJECTED

    appendix = C.seal_appendix()
    item = next(it for it in appendix["items"] if it["rpt_no"] == "RPT-01")
    # RPT-01 自身仍是驳回态，故尚不可引；闸门已开，等待通过结论落库
    assert item["citable"] is False and item["chain_pass_allowed"] is True

    # 两路用不同新单号并发抢交同一 GAT-01（此刻尚无 GAT-01 通过主行）
    barrier = threading.Barrier(2)
    returned = []
    errors = []

    def submit(tag, rpt_no):
        barrier.wait()
        try:
            item = C.issue_pass_conclusion(
                {"rpt_no": rpt_no, "gate_no": "GAT-01", "score": 93,
                 "note": "齐备争用-" + tag}, actor="race")
            returned.append((tag, item["rpt_no"]))
        except Exception as exc:  # noqa: BLE001
            errors.append((tag, repr(exc)))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(submit, "A", "RPT-GUARD-A"),
                pool.submit(submit, "B", "RPT-GUARD-B")]
        for f in futs:
            f.result(timeout=30)

    assert not errors, errors
    assert len(returned) == 2
    survivor = returned[0][1]
    assert all(rpt == survivor for _, rpt in returned), returned

    with connect() as conn:
        counts = _counts(conn)
        pass_rows = conn.execute(
            "SELECT rpt_no FROM expand_reports WHERE gate_no='GAT-01' AND status='报告通过'"
        ).fetchall()
        shadow_b = conn.execute(
            "SELECT COUNT(*) c FROM expand_reports WHERE rpt_no='RPT-GUARD-B'"
        ).fetchone()["c"]
    assert len(pass_rows) == 1  # 报告主行唯一，无双写
    assert pass_rows[0]["rpt_no"] == survivor
    assert shadow_b == 0 if survivor == "RPT-GUARD-A" else True
    assert counts["reports"] == before["reports"] + 1  # 只多一条归并主行

    # 归并主行落库后，核验详情/报告列表/附页三处口径同切“报告通过”
    final_audit = C.audit_report(survivor)
    assert final_audit["effective_status"] == C.PASS_STATUS
    assert final_audit["pass_visible"] is True
    assert C.job_audit("JOB-01")["audit"]["pass_allowed"] is True

    # 归并后的唯一通过单可被附页引用、可写封存
    appendix = C.seal_appendix()
    assert appendix["citable_count"] >= 1
    seal = seals.create_item(
        {"seal_no": "SEL-GUARD-OK", "rpt_no": survivor, "signer": "放行",
         "stamp": "放行章", "status": "已封存"}, "pytest")
    assert seal["status"] == "已封存"
    # 再次对账不得把这条合法通过/正式封存误作废
    assert C.reconcile_ledger() == []


# --- 性能预算：聚合详情单请求 ------------------------------------------------
def test_aggregated_detail_within_budget(lab):
    C = lab
    from db import connect
    with connect() as conn:
        _add_blank(conn)
    detail = C.report_detail("RPT-01")
    job = C.job_audit("JOB-01")
    assert detail["budget_ms"] == C.DETAIL_BUDGET_MS == 1200
    assert detail["within_budget"] is True
    assert detail["server_elapsed_ms"] <= 1200
    assert job["within_budget"] is True
    assert job["server_elapsed_ms"] <= 1200


# --- HTTP 核心层（不起 socket，直接走 handle） --------------------------------
def _handle_json(method, path, body=None, token=None, cookie_token=None):
    import http_core
    headers = {"X-Nestpack-Token": token} if token else {}
    cookies = {"nestpack_session": cookie_token} if cookie_token else {}
    status, payload, _ctype, _setc, _delc, _redir = http_core.handle(
        method, path, body or {}, cookies, headers)
    return status, json.loads(payload.decode("utf-8"))


def test_http_core_guard_routes_auth_and_rejection(lab):
    C = lab
    from auth import login
    from db import connect
    with connect() as conn:
        _add_blank(conn)

    admin = login("admin", "123456")
    observer = login("observer", "123456")
    assert admin and observer

    # 匿名：新通过口 401
    st, body = _handle_json("POST", "/api/gate/issue-report-pass", {"rpt_no": "RPT-01"})
    assert st == 401 and "未登录" in body["error"]

    # observer：403
    st, body = _handle_json(
        "POST", "/api/gate/issue-report-pass", {"rpt_no": "RPT-01"}, token=observer)
    assert st == 403

    # admin 抢交缺检单：400 + 统一原因 + 结构化审计
    st, body = _handle_json(
        "POST", "/api/gate/issue-report-pass",
        {"rpt_no": "RPT-01", "gate_no": "GAT-01", "score": 90}, token=admin)
    assert st == 400
    assert "缺检阻断" in body["error"] and BLANK_ID in body["error"]
    assert body["audit"]["inner_unchecked"] == 1

    # 通用报告写口经 handle 同样 400，且错误体带审计
    st, body = _handle_json(
        "POST", "/api/reports",
        {"rpt_no": "RPT-HTTP-CORE", "gate_no": "GAT-01", "score": 90,
         "verdict": "可封存", "status": "报告通过"}, token=admin)
    assert st == 400 and "缺检阻断" in body["error"]
    assert body.get("audit", {}).get("inner_unchecked") == 1

    # 附页只读路由 200 且结论一致
    st, body = _handle_json("GET", "/api/gate/seal-appendix", token=admin)
    assert st == 200
    item = next(it for it in body["items"] if it["rpt_no"] == "RPT-01")
    assert item["citable"] is False and item["inner_unchecked"] == 1

    # job-audit 查询串解析
    st, body = _handle_json("GET", "/api/gate/job-audit?job_no=JOB-01", token=admin)
    assert st == 200 and body["audit"]["effective_status"] == C.STATUS_MISSING_BLOCK

    # 未登录读附页 401
    st, _ = _handle_json("GET", "/api/gate/seal-appendix")
    assert st == 401
