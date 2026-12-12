/* 嵌套展开对抗台 · 封存放行
 * nestpack-06：新增“封存放行附页”对账，缺检单绝不认作齐备可引、
 * 绝不提前圈号；与内层核验详情、展开报告列表共用同一审计口径。
 */
(function () {
  const api = "/api/seals";
  const title = "封存放行";

  async function refresh() {
    const rows = await NP.get(api);
    NP.renderTable(document.getElementById("data-table"), rows.items || [], ['id', 'status', 'seal_no', 'brief']);
    const sum = await NP.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
  }

  async function runSealCheck(rpt) {
    const out = await NP.post("/api/gate/seal-check", { rpt_no: rpt });
    document.getElementById("probe-out").textContent = JSON.stringify(out, null, 2);
    return out;
  }

  async function loadAppendix() {
    const box = document.getElementById("appendix-box");
    const perf = document.getElementById("appendix-perf");
    if (!box) return;
    box.innerHTML = '<p class="muted">正在生成封存放行附页对账…</p>';
    const t0 = performance.now();
    let data;
    try {
      data = await NP.get("/api/gate/seal-appendix");
    } catch (ex) {
      box.innerHTML = '<div class="audit-banner block"><span class="chip warn">附页加载失败</span>'
        + '<span class="audit-text">' + NP.esc(ex.message || String(ex)) + "</span></div>";
      return;
    }
    if (perf) perf.innerHTML = NP.perfLine(Math.round(performance.now() - t0), data);
    const items = data.items || [];
    const summary = '<div class="audit-counts">'
      + '<span class="chip ok">可引 ' + (data.citable_count || 0) + "</span>"
      + '<span class="chip warn">禁圈 ' + (data.blocked_count || 0) + "</span>"
      + '<span class="muted">' + NP.esc(data.policy || "") + "</span></div>";
    const rows = items.map((it) => {
      const stateChip = it.citable
        ? '<span class="chip ok">齐备可引</span>'
        : '<span class="chip warn">' + NP.esc(it.effective_status || "缺检阻断") + " · 禁圈</span>";
      const blank = (it.blank_members || []).map((m) => NP.esc(m.object_no)).join("、");
      const claims = (it.seal_claims || []).map((c) =>
        NP.esc(c.seal_no) + "(" + NP.esc(c.status) + "/" + NP.esc(c.stamp) + ")").join("<br/>")
        || '<span class="muted">无圈占</span>';
      const action = it.citable
        ? '<button type="button" class="btn-appendix-check" data-rpt="' + NP.esc(it.rpt_no) + '">封存判断</button>'
        : '<span class="no-circle" title="缺检未齐，附页严禁提前圈号">🚫 禁止圈号</span>';
      return '<tr class="' + (it.citable ? "row-pass" : "row-blocked") + '">'
        + '<td class="mono">' + NP.esc(it.rpt_no) + "</td>"
        + '<td class="mono">' + NP.esc(it.job_no || "—") + "</td>"
        + "<td>通过 " + (it.inner_ok ?? 0) + "/" + (it.inner_total ?? 0)
        + '<br/><span class="warn-text">空白 ' + (it.inner_unchecked ?? 0)
        + " · 不合格 " + (it.inner_bad ?? 0) + "</span>"
        + (blank ? '<br/><span class="blank-ids">空白对象：' + blank + "</span>" : "") + "</td>"
        + "<td>" + stateChip + "</td>"
        + '<td><div class="cell-reason">' + NP.esc(it.reason || "") + "</div></td>"
        + '<td class="mono small">' + claims + "</td>"
        + "<td>" + action + "</td></tr>";
    }).join("");
    box.innerHTML = summary
      + '<table class="recon-table appendix-table"><thead><tr><th>报告号</th><th>作业</th><th>内层核验边</th>'
      + "<th>附页对账结论</th><th>缺检/阻断说明（三处一致）</th><th>封存单圈占</th><th>操作</th></tr></thead>"
      + "<tbody>" + (rows || '<tr><td colspan="7" class="muted">暂无报告</td></tr>') + "</tbody></table>";
    box.querySelectorAll(".btn-appendix-check").forEach((btn) => {
      btn.onclick = async () => {
        const rpt = btn.getAttribute("data-rpt");
        document.getElementById("rpt-no").value = rpt;
        try {
          const out = await runSealCheck(rpt);
          NP.flash(out.seal_ok ? "报告 " + rpt + " 可封存" : ("封存被拦：" + out.reason), !out.seal_ok);
        } catch (ex) { NP.flash(ex, true); }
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
        NP.flash(title + "已写入（封存圈占已经附页对账闸门复核）", false);
        e.target.reset();
        await Promise.all([refresh(), loadAppendix()]);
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

    const bp = document.getElementById("btn-seal");
    if (bp) bp.onclick = async () => {
      try {
        const out = await runSealCheck(document.getElementById("rpt-no").value.trim());
        NP.flash(out.seal_ok ? "封存检查通过" : ("封存被拦：" + out.reason), !out.seal_ok);
      } catch (ex) { NP.flash(ex, true); }
    };
    const apBtn = document.getElementById("btn-appendix-refresh");
    if (apBtn) apBtn.onclick = () => loadAppendix().catch((e) => NP.flash(e, true));
  }

  async function start() {
    bind();
    try {
      await Promise.all([NP.boot(title), refresh(), loadAppendix()]);
    } catch (e) { NP.flash(e, true); }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
