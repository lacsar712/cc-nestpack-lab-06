window.NP = {
  tokenKey: "nestpack_token",
  DETAIL_BUDGET_MS: 1200,
  getToken() { try { return sessionStorage.getItem(this.tokenKey) || ""; } catch (err) { return ""; } },
  setToken(token) {
    try {
      if (token) sessionStorage.setItem(this.tokenKey, token);
      else sessionStorage.removeItem(this.tokenKey);
    } catch (err) { /* 会话存储不可用时仍依赖登录接口返回 */ }
  },
  headers(extra) {
    const h = Object.assign({}, extra || {});
    const token = this.getToken();
    if (token) h["X-Nestpack-Token"] = token;
    return h;
  },
  esc(value) {
    return String(value === null || value === undefined ? "" : value).replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[ch]));
  },
  wireChrome() {
    const btn = document.getElementById("btn-logout");
    if (btn && !btn.dataset.bound) {
      btn.dataset.bound = "1";
      btn.onclick = async () => {
        try { await this.post("/api/logout", {}); } catch (err) { /* 退出失败也回登录页 */ }
        this.setToken("");
        location.href = "/login";
      };
    }
    document.querySelectorAll("aside.np-drawer a").forEach((a) => {
      const href = a.getAttribute("href") || "";
      if (href && location.pathname.endsWith(href)) a.classList.add("active");
    });
  },
  chipForStatus(st) {
    const s = String(st || "");
    // 缺检/空白类与既有失败词同属阻断色；顺序上先判坏态，避免“未通过”被“通过”染绿
    const bad = ["嗅探失败", "外层未闭", "展开失败", "截断", "嵌套过深", "深度未过", "内层伪装",
      "循环嵌套", "核验未过", "报告未过", "缺检", "空白", "未检", "待检", "阻塞", "驳回", "作废", "失败"];
    const good = ["已嗅探", "已展开", "深度通过", "核验通过", "报告通过", "已封存", "在册", "可封存"];
    if (bad.some((x) => s.indexOf(x) >= 0)) return '<span class="chip warn">' + this.esc(s) + "</span>";
    if (good.some((x) => s.indexOf(x) >= 0)) return '<span class="chip ok">' + this.esc(s) + "</span>";
    return '<span class="chip">' + this.esc(s) + "</span>";
  },
  memberChip(m) {
    const state = m && m.member_state;
    const raw = String((m && m.status) || "");
    if (state === "ok" || raw === "核验通过") return '<span class="chip ok">核验通过</span>';
    if (state === "bad") return this.chipForStatus(raw || "核验不合格");
    const label = raw.trim() ? raw : "空白未检";
    return '<span class="chip warn">' + this.esc(label) + "</span>";
  },
  // 互斥结论横幅：同一单子要么给通过态、要么给缺检阻断说明，严禁并写
  auditBanner(audit) {
    if (!audit) return "";
    if (audit.pass_allowed && audit.pass_visible !== false && audit.raw_pass !== false) {
      return '<div class="audit-banner ok" data-audit="pass">'
        + '<span class="chip ok">报告通过</span>'
        + '<span class="audit-text">内层成员已全部检满（' + (audit.inner_ok || 0)
        + '/' + (audit.inner_total || 0) + '），无伪装/循环，深度闸与外层嗅探齐全，结论可封存。</span></div>';
    }
    // 链路已检满齐备、但报告通过结论尚未正式落库：只提示“可出具”，绝不写成缺检，也不预写通过
    if (audit.pass_allowed && audit.pass_visible === false && audit.raw_pass === false) {
      return '<div class="audit-banner ready" data-audit="ready">'
        + '<span class="chip">核验齐备 · 待出结论</span>'
        + '<span class="audit-ready-text">内层 ' + (audit.inner_ok || 0) + '/' + (audit.inner_total || 0)
        + ' 已全部检满且无硬性不合格，深度闸与外层嗅探齐全；提交报告通过结论后，本详情、展开报告列表与封存附页将一同切为报告通过。</span></div>';
    }
    return '<div class="audit-banner block" data-audit="block">'
      + '<span class="chip warn">缺检阻断</span>'
      + '<span class="audit-text">' + this.esc(audit.reason || "内层对象核验尚有空白未齐，不得出具报告通过结论") + "</span></div>";
  },
  perfLine(clientMs, payload) {
    const budget = (payload && payload.budget_ms) || this.DETAIL_BUDGET_MS;
    const server = payload && typeof payload.server_elapsed_ms === "number" ? payload.server_elapsed_ms : null;
    const over = clientMs > budget;
    return '<div class="perf-line ' + (over ? "perf-bad" : "perf-ok") + '">首屏明细瀑布 '
      + clientMs + " ms" + (server !== null ? "（服务端 " + server + " ms）" : "")
      + " · 性能预算 " + budget + " ms · " + (over ? "越界超时" : "未越界") + "</div>";
  },
  async boot(title) {
    this.wireChrome();
    let me = null;
    try { me = await this.get("/api/me"); } catch (err) { me = null; }
    if (!me || !me.user) { location.href = "/login"; return; }
    const banner = document.getElementById("session-banner");
    if (banner) banner.textContent = me.user.username + " · " + me.user.role + (title ? " · " + title : "");
    if (me.user.role !== "dispatcher") {
      document.querySelectorAll("[data-write-only]").forEach((el) => {
        el.style.opacity = 0.55;
        el.querySelectorAll("input,button,select,textarea").forEach((node) => { node.disabled = true; });
      });
    }
    this.renderChainHint();
    return me;
  },
  renderChainHint() {
    const box = document.getElementById("triage-hint");
    if (!box) return;
    this.get("/api/gate/triage").then((data) => {
      if (!data.items || !data.items.length) {
        box.innerHTML = '<span class="chip ok">当前没有阻断提示</span>';
        return;
      }
      box.innerHTML = "<p class=\"muted\">共 " + data.count + " 条</p><ul>" +
        data.items.slice(0, 12).map((item) => "<li>" + this.chipForStatus(item.kind) + " " + this.esc(item.ref) + " · " + this.esc(item.text) + "</li>").join("") +
        "</ul>";
    }).catch((err) => { box.textContent = err.message || String(err); });
  },
  renderReadiness(el, readiness) {
    if (!el || !readiness) return;
    el.innerHTML = "<p>" + this.esc(readiness.summary_zh || "") + "</p>" + (readiness.checks || []).map((c) =>
      '<div class="chip ' + (c.ok ? "ok" : "warn") + '">' + this.esc(c.title) + "：" + (c.ok ? "可继续" : "阻断") + '</div> <span class="muted">' + this.esc(c.detail) + "</span><br/>"
    ).join("");
  },
  async get(url) {
    const r = await fetch(url, { credentials: "same-origin", headers: this.headers() });
    if (r.status === 401) { this.setToken(""); location.href = "/login"; throw new Error("未登录"); }
    return r.json();
  },
  async post(url, body) {
    const r = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: this.headers({ "Content-Type": "application/json" }),
      body: JSON.stringify(body || {})
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || data.reason || ("HTTP " + r.status));
    return data;
  },
  async api(method, url, body) {
    if (method === "GET") return this.get(url);
    const data = await this.post(url, body);
    if (data.token) this.setToken(data.token);
    return data;
  },
  renderTable(el, rows, prefer) {
    if (!el) return;
    if (!rows || !rows.length) { el.innerHTML = "<p class=\"muted\">暂无数据</p>"; return; }
    const keys = prefer && prefer.length ? [...new Set(prefer.concat(Object.keys(rows[0])))] : Object.keys(rows[0]);
    el.innerHTML = "<table><thead><tr>" + keys.map((k) => "<th>" + k + "</th>").join("") + "</tr></thead><tbody>" +
      rows.map((row) => "<tr>" + keys.map((k) => {
        if (k === "status") return "<td>" + NP.chipForStatus(row[k]) + "</td>";
        const val = row[k];
        return "<td>" + (val === undefined || val === null ? "" : NP.esc(val)) + "</td>";
      }).join("") + "</tr>").join("") + "</tbody></table>";
  },
  flash(msg, err) {
    const bar = document.getElementById("flash-bar");
    const text = String(msg && msg.message ? msg.message : msg);
    if (!bar) { alert(text); return; }
    bar.classList.remove("hidden");
    bar.classList.toggle("err", !!err);
    bar.textContent = text;
  }
};
NP.wireChrome();
