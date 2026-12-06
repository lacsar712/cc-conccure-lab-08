window.CU = {
  tokenKey: "conccure_token",
  getToken() { try { return sessionStorage.getItem(this.tokenKey) || ""; } catch (_) { return ""; } },
  setToken(token) {
    try {
      if (token) sessionStorage.setItem(this.tokenKey, token);
      else sessionStorage.removeItem(this.tokenKey);
    } catch (_) {}
  },
  headers(extra) {
    const h = Object.assign({}, extra || {});
    const token = this.getToken();
    if (token) h["X-Conccure-Token"] = token;
    return h;
  },
  wireChrome() {
    const btn = document.getElementById("btn-logout");
    if (btn && !btn.dataset.bound) {
      btn.dataset.bound = "1";
      btn.onclick = async () => {
        try { await this.post("/api/logout", {}); } catch (_) {}
        this.setToken("");
        location.href = "/login";
      };
    }
    this.ensureVerifyNav();
  },
  ensureVerifyNav() {
    // 五个业务页抽屉统一补「外发核验附页」入口（verify.html 自带，不重复插）
    const drawer = document.querySelector(".drawer");
    if (!drawer || drawer.querySelector('a[href="/verify.html"]')) return;
    const a = document.createElement("a");
    a.href = "/verify.html";
    a.textContent = "外发核验";
    const logout = document.getElementById("btn-logout");
    if (logout) drawer.insertBefore(a, logout);
    else drawer.appendChild(a);
  },
  esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[c]));
  },
  lampChip(lamp, text) {
    const map = {
      green: ["lamp-green", "可外发"],
      red: ["lamp-red", "缺套红"],
      off: ["lamp-off", "无挂签"],
      shadow: ["lamp-shadow", "影子待升正"]
    };
    const [cls, def] = map[lamp] || map.off;
    return `<span class="lamp ${cls}"><span class="dot"></span>${this.esc(text || def)}</span>`;
  },
  // 由核验码/哈希生成确定性 21x21 码矩阵图形（仅作码包图形展示；核验以码串+服务端对账为准）
  qrMatrix(seed) {
    const s = String(seed || "conccure");
    let h = 2166136261;
    for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
    const N = 21;
    const cells = [];
    const inFinder = (r, c) =>
      (r < 7 && c < 7) || (r < 7 && c >= N - 7) || (r >= N - 7 && c < 7);
    const finderOn = (r, c) => {
      const fr = r < 7 ? r : r - (N - 7);
      const fc = c < 7 ? c : c - (N - 7);
      if (fr === 0 || fr === 6 || fc === 0 || fc === 6) return true;
      return fr >= 2 && fr <= 4 && fc >= 2 && fc <= 4;
    };
    for (let r = 0; r < N; r++) {
      for (let c = 0; c < N; c++) {
        let on;
        if (inFinder(r, c)) on = finderOn(r, c);
        else {
          h = Math.imul(h ^ (r * 31 + c * 17 + 7), 2654435761) >>> 0;
          on = (h >> (h % 13)) & 1;
        }
        cells.push(`<i class="${on ? "on" : ""}"></i>`);
      }
    }
    return `<div class="qr-matrix" aria-label="二维码包图形">${cells.join("")}</div>`;
  },
  async mountSignStrips() {
    const nodes = document.querySelectorAll("[data-sign-strip]");
    if (!nodes.length) return;
    try {
      const b = await this.get("/api/reports/chain-board");
      const html = `<span class="strip-title">签发放行</span>` +
        this.lampChip(b.incomplete_count ? "red" : "green",
          b.incomplete_count ? `缺套空签 ${b.incomplete_count}` : `齐套 ${b.complete_count} 路`) +
        this.lampChip(b.shadow_pending ? "shadow" : "off", `乙轨待升正 ${b.shadow_pending}`) +
        this.lampChip(b.archived_count ? "red" : "off", `只读归档 ${b.archived_count}`) +
        `<span class="muted-note">账实对账${b.balanced ? "平" : "不平"}</span>`;
      nodes.forEach((n) => { n.innerHTML = `<div class="sign-strip">${html}</div>`; });
    } catch (e) {
      nodes.forEach((n) => { n.innerHTML = `<span class="lamp lamp-red">签发条加载失败：${this.esc(e.message || e)}</span>`; });
    }
  },
  async boot(title) {
    this.wireChrome();
    let me = null;
    try { me = await this.get("/api/me"); } catch (_) { me = null; }
    if (!me || !me.user) { location.href = "/login"; return; }
    const banner = document.getElementById("session-banner");
    if (banner) banner.textContent = me.user.username + " · " + me.user.role + (title ? " · " + title : "");
    if (me.user.role !== "dispatcher") {
      document.querySelectorAll("[data-write-only]").forEach((el) => {
        el.style.opacity = .5;
        el.querySelectorAll("input,button,select").forEach(i => i.disabled = true);
      });
    }
    this.renderChainHint();
    this.mountSignStrips();
  },
  renderChainHint() {
    const box = document.getElementById("triage-hint");
    if (!box) return;
    this.get("/api/gate/triage").then((data) => {
      if (!data.items || !data.items.length) {
        box.innerHTML = '<span class="chip ok">当前无阻断提示</span>';
        return;
      }
      box.innerHTML = `<p class="muted">共 ${data.count} 条</p><ul>` +
        data.items.slice(0, 12).map(i => `<li><span class="chip warn">${i.kind}</span> ${i.ref} · ${i.text}</li>`).join("") +
        "</ul>";
    }).catch((e) => { box.textContent = e.message || String(e); });
  },
  renderReadiness(el, readiness) {
    if (!el || !readiness) return;
    el.innerHTML = `<p>${readiness.summary_zh || ""}</p>` + (readiness.checks || []).map(c =>
      `<div class="chip ${c.ok ? "ok" : "warn"}">${c.title}: ${c.ok ? "可继续" : "阻断"}</div> <span class="muted">${c.detail}</span><br/>`
    ).join("");
  },
  async get(url) {
    const r = await fetch(url, { credentials: "same-origin", headers: this.headers() });
    if (r.status === 401) { this.setToken(""); location.href = "/login"; throw new Error("未登录"); }
    return r.json();
  },
  async post(url, body) {
    const r = await fetch(url, {
      method: "POST", credentials: "same-origin",
      headers: this.headers({ "Content-Type": "application/json" }),
      body: JSON.stringify(body || {})
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || ("HTTP " + r.status));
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
    const keys = prefer && prefer.length ? [...new Set([...prefer, ...Object.keys(rows[0])])] : Object.keys(rows[0]);
    el.innerHTML = "<table><thead><tr>" + keys.map(k => `<th>${k}</th>`).join("") + "</tr></thead><tbody>" +
      rows.map(r => "<tr>" + keys.map(k => `<td>${r[k] ?? ""}</td>`).join("") + "</tr>").join("") + "</tbody></table>";
  },
  flash(msg, err) {
    const bar = document.getElementById("flash-bar");
    if (!bar) { alert(msg); return; }
    bar.classList.remove("hidden");
    bar.classList.toggle("err", !!err);
    bar.textContent = String(msg && msg.message ? msg.message : msg);
  }
};
CU.wireChrome();
