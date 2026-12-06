/* 混凝土试块养护台 · 报告签发（conccure-08：签章/码包/摘要同事务齐套） */
(function () {
  const api = "/api/reports";
  const title = "报告签发";

  function setBadge(state, text, sub) {
    const b = document.getElementById("seal-badge");
    b.className = "seal-badge " + state;
    b.innerHTML = `${CU.esc(text)}<span class="seal-sub">${CU.esc(sub || "")}</span>`;
  }

  function renderLamp(cell, lamp, reasons) {
    const tip = (reasons || []).length ? ` title="${CU.esc(reasons.join("；"))}"` : "";
    cell.innerHTML = CU.lampChip(lamp);
    if (lamp === "red" && reasons && reasons.length) {
      cell.innerHTML += `<div class="muted-note"${tip}>${CU.esc(reasons[0])}</div>`;
    }
  }

  async function loadAgeOptions() {
    try {
      const data = await CU.get("/api/ages");
      const dl = document.getElementById("age-options");
      dl.innerHTML = (data.items || []).map((a) => `<option value="${CU.esc(a.age_no)}">${CU.esc(a.grade_no || "")} · ${CU.esc(a.days ?? "")}d</option>`).join("");
    } catch (_) {}
  }

  async function refresh() {
    const rows = await CU.get(api);
    const items = rows.items || [];
    const el = document.getElementById("data-table");
    if (!items.length) { el.innerHTML = "<p class=\"muted\">暂无报告</p>"; }
    else {
      el.innerHTML = "<table><thead><tr>" +
        ["报告号", "龄期", "文档", "状态", "签章", "码包", "摘要", "放行灯", "操作"].map((h) => `<th>${h}</th>`).join("") +
        "</tr></thead><tbody>" +
        items.map((r) => {
          const lamp = r.lamp || "off";
          const ok = !!r.deliverable;
          return `<tr data-report="${CU.esc(r.report_no)}">
            <td>${CU.esc(r.report_no)}</td>
            <td>${CU.esc(r.age_no)}</td>
            <td>${CU.esc(r.doc_code)}</td>
            <td>${CU.esc(r.status)}</td>
            <td>${r.seal_ready ? '<span class="lamp lamp-green">有</span>' : '<span class="lamp lamp-off">无</span>'}</td>
            <td>${r.pack_ready ? '<span class="lamp lamp-green">齐</span>' : '<span class="lamp lamp-red">空</span>'}</td>
            <td>${r.summary_ready ? '<span class="lamp lamp-green">齐</span>' : '<span class="lamp lamp-red">空</span>'}</td>
            <td>${CU.lampChip(lamp, ok ? "可外发" : (lamp === "red" ? "缺套拒" : "未签发"))}</td>
            <td><div class="row-actions">
              <button type="button" data-act="detail">详情</button>
              <button type="button" data-act="verify">核码</button>
            </div></td>
          </tr>`;
        }).join("") + "</tbody></table>";
    }
    const sum = await CU.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    document.getElementById("sign-lamp").innerHTML = CU.lampChip(
      items.some((r) => r.lamp === "red") ? "red" : "off",
      items.some((r) => r.lamp === "red") ? "列表存在缺套空签" : "无缺套空签"
    );
  }

  function renderSignResult(res) {
    const box = document.getElementById("sign-result");
    box.className = "verify-result ok";
    box.classList.remove("hidden");
    const code = res.verify_code || (res.pack && res.pack.qr_code) || "";
    box.innerHTML = `
      <p class="verify-state ok">✓ 签发落账成功：签章已亮，码包与正文摘要同事务齐套</p>
      <div class="row" style="gap:16px;flex-wrap:wrap;align-items:center">
        ${CU.qrMatrix(code)}
        <div style="min-width:260px;flex:1">
          <p><strong>报告：</strong>${CU.esc(res.item.report_no)}　<strong>评定键：</strong>${CU.esc(res.sign_key || "")}</p>
          <p><strong>正文摘要：</strong></p>
          <div class="verify-summary">${CU.esc(res.summary ? res.summary.body_text : "")}</div>
          <p class="qr-code-text">核验码：${CU.esc(code)}</p>
          <p class="muted-note">摘要值 ${CU.esc(res.summary ? res.summary.digest.slice(0, 24) : "")}… 与码包内摘要值对账一致</p>
          <p style="margin-top:8px">
            <a class="chip ok" href="/verify.html?code=${encodeURIComponent(code)}" target="_blank">打开外发核验附页</a>
            <button type="button" id="btn-copy-code" style="margin-left:8px">复制核验码</button>
          </p>
        </div>
      </div>`;
    const copyBtn = document.getElementById("btn-copy-code");
    if (copyBtn) copyBtn.onclick = async () => {
      try { await navigator.clipboard.writeText(code); CU.flash("核验码已复制", false); }
      catch (_) { CU.flash(code, false); }
    };
    setBadge("lit", "签章已亮", "码包·摘要齐套");
  }

  async function showDetail(reportNo) {
    const box = document.getElementById("detail-box");
    try {
      const data = await CU.get(api + "/detail?report_no=" + encodeURIComponent(reportNo));
      if (data && data.error) {
        box.textContent = "详情拒：" + data.error;
        return;
      }
      const it = data.item || {};
      box.textContent = JSON.stringify(it, null, 2);
    } catch (e) {
      box.textContent = "详情加载失败：" + (e.message || e);
    }
  }

  function bind() {
    CU.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => CU.flash(e, true));
    document.getElementById("sign-form").onsubmit = async (e) => {
      e.preventDefault();
      const btn = document.getElementById("btn-sign");
      btn.disabled = true;
      setBadge("off", "签发中…", "同事务落账");
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = String(v); });
        const res = await CU.post(api + "/sign", body);
        CU.flash("报告 " + res.item.report_no + " 签发成功（签章/码包/摘要齐套）", false);
        renderSignResult(res);
        e.target.reset();
        await Promise.all([refresh(), loadAgeOptions()]);
      } catch (ex) {
        // 失败：徽不亮（甲路径整笔回滚，后端无正式行）
        setBadge("red", "签发失败", "整笔回滚·徽不亮");
        document.getElementById("sign-result").classList.add("hidden");
        CU.flash(ex, true);
        await refresh().catch(() => {});
      } finally {
        btn.disabled = false;
      }
    };
    document.getElementById("btn-archive").onclick = async () => {
      try {
        const r = await CU.post(api + "/archive", {});
        CU.flash(`空签归档完成：${r.count} 条沉入只读归档`, false);
        await refresh();
      } catch (e) { CU.flash(e, true); }
    };
    document.getElementById("data-table").addEventListener("click", async (e) => {
      const btn = e.target.closest("button[data-act]");
      if (!btn) return;
      const tr = btn.closest("tr");
      const reportNo = tr ? tr.dataset.report : "";
      const act = btn.dataset.act;
      if (act === "detail") await showDetail(reportNo);
      if (act === "verify") {
        const row = (await CU.get(api)).items.find((r) => r.report_no === reportNo) || {};
        const code = row.verify_code || reportNo;
        window.open("/verify.html?code=" + encodeURIComponent(code), "_blank");
      }
    });
    document.getElementById("btn-cross").onclick = async () => {
      try {
        const ref = document.getElementById("cross-ref").value.trim();
        const out = await CU.get("/api/gate/snapshot?ref=" + encodeURIComponent(ref));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        CU.renderReadiness(document.getElementById("readiness-box"), out.readiness);
      } catch (ex) { CU.flash(ex, true); }
    };
  }

  function start() {
    bind();
    setTimeout(async () => {
      try { await CU.boot(title); await Promise.all([refresh(), loadAgeOptions()]); }
      catch (e) { CU.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
