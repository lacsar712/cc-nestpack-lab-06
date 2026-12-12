/* 嵌套展开对抗台 · 内层对象核验
 * nestpack-06：新增“作业核验详情”，逐成员展示 ok/bad/空白未检三态，
 * 与报告列表、封存附页共用 /api/gate/job-audit 的同一段缺检说明。
 */
(function () {
  const api = "/api/inners";
  const title = "内层对象核验";

  async function refresh() {
    const rows = await NP.get(api);
    NP.renderTable(document.getElementById("data-table"), rows.items || [], ['id', 'status', 'object_no', 'brief']);
    const sum = await NP.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
  }

  function jobBanner(a) {
    if (a.complete && a.inner_bad === 0) {
      return '<div class="audit-banner ok" data-audit="ok"><span class="chip ok">核验齐备</span>'
        + '<span class="audit-text">作业 ' + NP.esc(a.job_no) + " 的 " + (a.inner_total || 0)
        + " 个底层成员均已形成合格核验结论，可进入展开对抗报告通过结论。</span></div>";
    }
    return '<div class="audit-banner block" data-audit="block"><span class="chip warn">缺检说明</span>'
      + '<span class="audit-text">' + NP.esc(a.reason || "尚有底层成员空白未检") + "</span></div>";
  }

  async function loadJobAudit(jobNo) {
    const box = document.getElementById("job-audit-box");
    const perf = document.getElementById("job-audit-perf");
    if (!box) return;
    box.innerHTML = '<p class="muted">正在挂载作业 ' + NP.esc(jobNo) + " 的核验详情…</p>";
    const t0 = performance.now();
    let data;
    try {
      data = await NP.get("/api/gate/job-audit?job_no=" + encodeURIComponent(jobNo));
    } catch (ex) {
      box.innerHTML = '<div class="audit-banner block"><span class="chip warn">加载失败</span>'
        + '<span class="audit-text">' + NP.esc(ex.message || String(ex)) + "</span></div>";
      return;
    }
    if (perf) perf.innerHTML = NP.perfLine(Math.round(performance.now() - t0), data);
    const a = data.audit || {};
    const rows = (a.members || []).map((m) => {
      const cls = m.member_state === "unchecked" ? "row-blank" : (m.member_state === "bad" ? "row-bad" : "");
      const canVerify = m.member_state === "unchecked";
      return '<tr class="' + cls + '"><td class="mono">' + NP.esc(m.object_no) + "</td>"
        + '<td class="mono">' + NP.esc(m.job_no) + "</td>"
        + "<td>" + NP.esc(m.declared_type) + "</td>"
        + '<td class="mono">' + NP.esc(m.parent_ref) + "</td>"
        + "<td>" + NP.memberChip(m) + "</td>"
        + '<td class="muted">' + NP.esc(m.note || "") + "</td>"
        + '<td>' + (canVerify
          ? '<button type="button" class="btn-verify-one" data-id="' + NP.esc(m.id) + '" data-no="' + NP.esc(m.object_no) + '">标记核验通过</button>'
          : '<span class="muted">已定论</span>') + "</td></tr>";
    }).join("");
    box.innerHTML = jobBanner(a)
      + '<div class="audit-counts"><span class="chip ok">已检通过 ' + (a.inner_ok || 0) + "</span>"
      + '<span class="chip warn">空白未检 ' + (a.inner_unchecked || 0) + "</span>"
      + '<span class="chip warn">不合格 ' + (a.inner_bad || 0) + "</span></div>"
      + '<table class="member-table"><thead><tr><th>对象号</th><th>作业</th><th>声明类型</th><th>父引用</th>'
      + "<th>核验状态</th><th>备注</th><th>补检</th></tr></thead><tbody>"
      + (rows || '<tr><td colspan="7" class="muted">该作业暂无内层对象</td></tr>')
      + "</tbody></table>"
      + '<p class="muted">三处同口径：本详情、展开对抗报告列表、封存放行附页都以本审计为准；空白未齐时报告通过与封存引用一律互斥阻断。</p>';

    box.querySelectorAll(".btn-verify-one").forEach((btn) => {
      btn.onclick = async () => {
        const id = btn.getAttribute("data-id");
        btn.disabled = true;
        try {
          await NP.post("/api/inners/" + id + "/status", { status: "核验通过" });
          NP.flash("对象 " + btn.getAttribute("data-no") + " 已补检为核验通过", false);
          await Promise.all([loadJobAudit(jobNo), refresh()]);
        } catch (ex) {
          NP.flash(ex.message || String(ex), true);
          btn.disabled = false;
        }
      };
    });
  }

  function bind() {
    NP.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => NP.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await NP.post(api, body);
        NP.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
      } catch (ex) { NP.flash(ex, true); }
    };
    document.getElementById("btn-cross").onclick = async () => {
      try {
        const ref = document.getElementById("cross-ref").value.trim();
        const out = await NP.get("/api/gate/snapshot?ref=" + encodeURIComponent(ref));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        NP.renderReadiness(document.getElementById("readiness-box"), out.readiness);
      } catch (ex) { NP.flash(ex, true); }
    };
    const bp = document.getElementById("btn-probe");
    if (bp) bp.onclick = async () => {
      try {
        const body = {
          hex: document.getElementById("probe-hex").value.trim(),
          max_depth: document.getElementById("max-depth").value
        };
        const out = await NP.post("/api/nest/verify", body);
        document.getElementById("probe-out").textContent = JSON.stringify(out, null, 2);
      } catch (ex) { NP.flash(ex, true); }
    };
    const jaBtn = document.getElementById("btn-job-audit");
    if (jaBtn) jaBtn.onclick = () => {
      const jobNo = (document.getElementById("job-ref").value || "JOB-01").trim();
      loadJobAudit(jobNo).catch((e) => NP.flash(e, true));
    };
    const blankForm = document.getElementById("blank-form");
    if (blankForm) blankForm.onsubmit = async (e) => {
      e.preventDefault();
      const fd = new FormData(blankForm);
      const body = {
        object_no: (fd.get("object_no") || "").trim(),
        job_no: (fd.get("job_no") || "JOB-01").trim(),
        declared_type: (fd.get("declared_type") || "负载袋").trim(),
        parent_ref: (fd.get("parent_ref") || "1").trim(),
        status: "待检",
        note: "登记后留空待检的底层成员"
      };
      try {
        await NP.post(api, body);
        NP.flash("已登记空白待检成员 " + body.object_no, false);
        blankForm.reset();
        document.getElementById("job-ref").value = body.job_no;
        await Promise.all([loadJobAudit(body.job_no), refresh()]);
      } catch (ex) { NP.flash(ex, true); }
    };
  }

  async function start() {
    bind();
    try {
      await Promise.all([NP.boot(title), refresh()]);
      const hash = (location.hash || "").replace(/^#/, "");
      const m = hash.match(/job=([^&]+)/);
      const jobNo = m ? decodeURIComponent(m[1]) : "JOB-01";
      const input = document.getElementById("job-ref");
      if (input) input.value = jobNo;
      await loadJobAudit(jobNo);
    } catch (e) { NP.flash(e, true); }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
