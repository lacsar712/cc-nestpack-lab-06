/* 嵌套展开对抗台 · 展开对抗报告
 * nestpack-06：列表状态与内层核验边对账后互斥展示；详情为单请求聚合的
 * 多层明细（首屏只有一个接口瀑布），通过结论走服务端作业串行闩锁。
 */
(function () {
  const api = "/api/reports";
  const title = "展开对抗报告";
  let rowsCache = [];

  function chainState(row) {
    const c = row.chain || null;
    if (!c) return { label: row.status, cls: "", reason: "", pass: String(row.status) === "报告通过" };
    if (c.pass_visible) return { label: row.status || "报告通过", cls: "ok", reason: "", pass: true };
    return { label: c.effective_status || "缺检阻断", cls: "warn", reason: c.reason || "", pass: false };
  }

  function renderList(rows) {
    rowsCache = rows || [];
    const el = document.getElementById("data-table");
    if (!el) return;
    if (!rows.length) { el.innerHTML = '<p class="muted">暂无数据</p>'; return; }
    const head = ["ID", "对账状态", "报告号", "闸号", "作业", "对抗分", "结论", "核验边对账", "操作"];
    const body = rows.map((r) => {
      const st = chainState(r);
      const c = r.chain || {};
      const recon = "检 " + (c.inner_ok ?? "—") + "/" + (c.inner_total ?? "—")
        + " · 空白 " + (c.inner_unchecked ?? 0) + " · 不合格 " + (c.inner_bad ?? 0);
      const reasonCell = st.reason
        ? '<div class="cell-reason" title="' + NP.esc(st.reason) + '">' + NP.esc(st.reason) + "</div>"
        : '<span class="muted">与核验边一致</span>';
      return "<tr class=\"" + (st.pass ? "row-pass" : "row-blocked") + "\">"
        + "<td>" + NP.esc(r.id) + "</td>"
        + "<td>" + NP.chipForStatus(st.label) + "</td>"
        + '<td class="mono">' + NP.esc(r.rpt_no) + "</td>"
        + '<td class="mono">' + NP.esc(r.gate_no) + "</td>"
        + '<td class="mono">' + NP.esc(c.job_no || "—") + "</td>"
        + "<td>" + NP.esc(r.score) + "</td>"
        + "<td>" + NP.chipForStatus(r.verdict) + "</td>"
        + "<td>" + recon + reasonCell + "</td>"
        + '<td><button type="button" class="btn-detail" data-rpt="' + NP.esc(r.rpt_no) + '">多层详情</button></td>'
        + "</tr>";
    }).join("");
    el.innerHTML = "<table class=\"recon-table\"><thead><tr>"
      + head.map((h) => "<th>" + h + "</th>").join("") + "</tr></thead><tbody>" + body + "</tbody></table>";

    el.querySelectorAll(".btn-detail").forEach((btn) => {
      btn.onclick = () => openDetail(btn.getAttribute("data-rpt"));
    });
  }

  function renderBlockBoard(rows) {
    const box = document.getElementById("block-board");
    if (!box) return;
    const blocked = rows.filter((r) => r.chain && !r.chain.pass_visible && (r.chain.inner_unchecked > 0 || r.chain.inner_bad > 0));
    if (!blocked.length) {
      box.innerHTML = '<div class="audit-banner ok"><span class="chip ok">齐备</span>'
        + '<span class="audit-text">当前没有缺检/不合格的展开单。</span></div>';
      return;
    }
    box.innerHTML = blocked.map((r) => {
      const c = r.chain;
      return '<div class="block-item" data-rpt="' + NP.esc(r.rpt_no) + '">'
        + NP.auditBanner({ pass_allowed: false, reason: c.reason })
        + '<div class="row"><span class="mono muted">' + NP.esc(r.rpt_no) + " → " + NP.esc(r.gate_no)
        + " → " + NP.esc(c.job_no || "?") + "</span>"
        + '<button type="button" class="btn-detail" data-rpt="' + NP.esc(r.rpt_no) + '">打开多层详情</button>'
        + '<a class="btn-link" href="/inners.html#job=' + encodeURIComponent(c.job_no || "") + '">去内层核验补齐</a></div></div>';
    }).join("");
    box.querySelectorAll(".btn-detail").forEach((btn) => {
      btn.onclick = () => openDetail(btn.getAttribute("data-rpt"));
    });
  }

  async function refresh() {
    const [rows, sum] = await Promise.all([
      NP.get(api),
      NP.get(api + "/summary").catch(() => null)
    ]);
    renderList(rows.items || []);
    renderBlockBoard(rows.items || []);
    const sumBox = document.getElementById("summary-box");
    if (sumBox && sum) sumBox.textContent = JSON.stringify(sum, null, 2);
  }

  function layerTable(title, rows, cols) {
    if (!rows) return "";
    const arr = Array.isArray(rows) ? rows : [rows];
    if (!arr.length || !arr[0]) return "";
    return '<div class="detail-layer"><h4>' + title + "</h4><table><thead><tr>"
      + cols.map((c) => "<th>" + NP.esc(c[1]) + "</th>").join("") + "</tr></thead><tbody>"
      + arr.map((row) => "<tr>" + cols.map((c) => {
        const v = row[c[0]];
        if (c[0] === "status") return "<td>" + NP.chipForStatus(v) + "</td>";
        return "<td>" + (v === null || v === undefined || v === "" ? '<span class="muted">—</span>' : NP.esc(v)) + "</td>";
      }).join("") + "</tr>").join("") + "</tbody></table></div>";
  }

  async function openDetail(rpt) {
    const box = document.getElementById("detail-box");
    const perf = document.getElementById("detail-perf");
    const card = document.getElementById("detail-card");
    if (card) card.classList.remove("hidden");
    if (box) box.innerHTML = '<p class="muted">正在挂载 ' + NP.esc(rpt) + " 的多层明细…</p>";
    if (perf) perf.textContent = "";
    if (card && card.scrollIntoView) card.scrollIntoView({ behavior: "smooth", block: "start" });
    const t0 = performance.now();
    let data;
    try {
      data = await NP.get("/api/gate/report-detail?rpt_no=" + encodeURIComponent(rpt));
    } catch (ex) {
      if (box) box.innerHTML = '<div class="audit-banner block"><span class="chip warn">加载失败</span>'
        + '<span class="audit-text">' + NP.esc(ex.message || String(ex)) + "</span></div>";
      return;
    }
    const clientMs = Math.round(performance.now() - t0);
    if (perf) perf.innerHTML = NP.perfLine(clientMs, data);
    const a = data.audit || {};
    const report = a.report || {};
    const members = a.members || [];
    const memberRows = members.map((m) => {
      const cls = m.member_state === "unchecked" ? "row-blank" : (m.member_state === "bad" ? "row-bad" : "");
      return '<tr class="' + cls + '"><td class="mono">' + NP.esc(m.object_no) + "</td>"
        + "<td>" + NP.esc(m.declared_type) + "</td>"
        + '<td class="mono">' + NP.esc(m.parent_ref) + "</td>"
        + "<td>" + NP.memberChip(m) + "</td>"
        + '<td class="muted">' + NP.esc(m.note || "") + "</td></tr>";
    }).join("");
    const seals = a.seals || [];
    const sealHtml = seals.length ? ('<table><thead><tr><th>封存号</th><th>报告号</th><th>封存人</th><th>印记</th><th>状态</th><th>备注</th></tr></thead><tbody>'
      + seals.map((s) => "<tr><td class=\"mono\">" + NP.esc(s.seal_no) + "</td><td class=\"mono\">" + NP.esc(s.rpt_no)
        + "</td><td>" + NP.esc(s.signer) + "</td><td>" + NP.esc(s.stamp) + "</td><td>" + NP.chipForStatus(s.status)
        + "</td><td class=\"muted\">" + NP.esc(s.note || "") + "</td></tr>").join("")
      + "</tbody></table>") : '<p class="muted">该报告尚无封存附页圈占记录。</p>';

    if (box) {
      box.innerHTML =
        NP.auditBanner(a)
        + '<div class="detail-actions" data-write-only>'
        + '<button type="button" id="btn-issue-pass" class="btn-primary">提交报告通过结论（串行闩锁）</button>'
        + '<a class="btn-link" href="/inners.html#job=' + encodeURIComponent(a.job_no || "") + '">前往内层核验补齐空白</a>'
        + '<span class="muted">服务端在作业锁与写事务内复核缺检；未齐将整单驳回且不写主行。</span>'
        + "</div>"
        + '<div class="detail-layers">'
        + layerTable("① 报告主行（展开对抗报告）", [report], [
          ["rpt_no", "报告号"], ["id", "主行ID"], ["status", "库内状态"], ["verdict", "结论"],
          ["score", "对抗分"], ["actor", "提交人"], ["updated_at", "更新时间"], ["note", "备注"]
        ])
        + layerTable("② 链路挂载：包册 / 外层嗅探 / 展开作业 / 深度闸",
          [Object.assign({ _layer: "包册" }, a.pack), Object.assign({ _layer: "嗅探" }, a.sniff),
           Object.assign({ _layer: "作业" }, a.job), Object.assign({ _layer: "深度闸" }, a.gate)],
          [["_layer", "层"], ["pack_code", "包代号"], ["sniff_no", "嗅探号"], ["job_no", "作业号"],
           ["gate_no", "闸号"], ["status", "状态"], ["closed_flag", "闭合"], ["measured_depth", "实测深度"],
           ["max_depth", "闸值"], ["inner_count", "声明内层数"]])
        + '<div class="detail-layer"><h4>③ 内层对象核验明细（' + (a.inner_ok || 0) + " 已检通过 / "
          + (a.inner_unchecked || 0) + " 空白未检 / " + (a.inner_bad || 0) + " 不合格）</h4>"
          + '<table class="member-table"><thead><tr><th>对象号</th><th>声明类型</th><th>父引用</th><th>核验状态</th><th>备注</th></tr></thead>'
          + "<tbody>" + (memberRows || '<tr><td colspan="5" class="muted">该作业没有内层对象记录</td></tr>')
          + "</tbody></table></div>"
        + '<div class="detail-layer"><h4>④ 封存放行附页对账</h4>' + sealHtml
        + '<p class="' + (a.pass_allowed && a.raw_pass ? "audit-ok-text" : "audit-block-text") + '">'
        + (a.pass_allowed && a.raw_pass ? "附页对账：该报告齐备可引，允许进入封存放行。" : "附页对账：该报告不可引用，封存附页不得提前圈号。")
        + "</p></div>"
        + "</div>";
    }
    const issueBtn = document.getElementById("btn-issue-pass");
    if (issueBtn) {
      issueBtn.onclick = async () => {
        issueBtn.disabled = true;
        try {
          const out = await NP.post("/api/gate/issue-report-pass", {
            rpt_no: report.rpt_no || rpt,
            gate_no: report.gate_no || a.gate_no || "",
            score: report.score != null ? report.score : 100,
            note: "详情页提交报告通过"
          });
          NP.flash("报告通过结论已串行落库：" + (out.item && out.item.rpt_no), false);
          await Promise.all([openDetail(report.rpt_no || rpt), refresh()]);
        } catch (ex) {
          NP.flash(ex.message || String(ex), true);
          await openDetail(rpt);
        } finally {
          issueBtn.disabled = false;
        }
      };
    }
  }

  function bind() {
    NP.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => NP.flash(e, true));
    const topRefresh = document.getElementById("btn-refresh-top");
    if (topRefresh) topRefresh.onclick = () => refresh().catch((e) => NP.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await NP.post(api, body);
        NP.flash(title + "已写入（通过结论已经缺检闸门复核）", false);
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
        const out = await NP.post("/api/nest/report", body);
        document.getElementById("probe-out").textContent = JSON.stringify(out, null, 2);
      } catch (ex) { NP.flash(ex, true); }
    };
  }

  async function start() {
    bind();
    try {
      await Promise.all([NP.boot(title), refresh()]);
      const hash = (location.hash || "").replace(/^#/, "");
      const m = hash.match(/rpt=([^&]+)/);
      if (m) openDetail(decodeURIComponent(m[1]));
    } catch (e) { NP.flash(e, true); }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
