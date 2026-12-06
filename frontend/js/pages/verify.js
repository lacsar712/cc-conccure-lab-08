/* 混凝土试块养护台 · 外发核验附页（核码读码包+正文摘要齐套集合） */
(function () {
  const title = "外发核验";
  const input = document.getElementById("verify-code");
  const result = document.getElementById("verify-result");

  function codeFromUrl() {
    const p = new URLSearchParams(location.search);
    return (p.get("code") || p.get("c") || "").trim();
  }

  function renderReject(message) {
    result.innerHTML = `<div class="verify-result err">
      <p class="verify-state err">✕ 核验拒绝</p>
      <p>${CU.esc(message || "码包与正文摘要为空或不一致，核验接口直接拒")}</p>
      <p class="muted-note">处置：退回签发台补齐码包与正文摘要并整笔重签；不得先亮签章再补码包。</p>
    </div>`;
  }

  function renderOk(data) {
    const r = data.report || {};
    result.innerHTML = `<div class="verify-result ok">
      <p class="verify-state ok">✓ 核验通过：码包与正文摘要对得上</p>
      <div class="row" style="gap:16px;flex-wrap:wrap;align-items:flex-start">
        ${CU.qrMatrix(data.code || "")}
        <div style="min-width:280px;flex:1">
          <table>
            <tbody>
              <tr><th>报告号</th><td>${CU.esc(data.report_no)}</td></tr>
              <tr><th>文档编码</th><td>${CU.esc(r.doc_code || "")}</td></tr>
              <tr><th>龄期号</th><td>${CU.esc(r.age_no || "")}</td></tr>
              <tr><th>报告状态</th><td>${CU.esc(r.status || "")}</td></tr>
              <tr><th>签章号</th><td>${CU.esc(data.seal_no || "")}</td></tr>
              <tr><th>码包号</th><td class="qr-code-text">${CU.esc(data.pack_no || "")}</td></tr>
              <tr><th>摘要值</th><td class="qr-code-text">${CU.esc((data.digest || "").slice(0, 32))}…</td></tr>
            </tbody>
          </table>
          <p style="margin-top:8px"><strong>正文摘要</strong></p>
          <div class="verify-summary">${CU.esc(data.summary || "")}</div>
          <p>${CU.lampChip("green", "摘要对账一致 · 可外发")}</p>
        </div>
      </div>
    </div>`;
  }

  async function runVerify() {
    const code = input.value.trim();
    if (!code) { renderReject("请输入核验码"); return; }
    result.innerHTML = `<p class="muted">核验中…</p>`;
    try {
      const data = await CU.get("/api/reports/verify?code=" + encodeURIComponent(code));
      if (data && data.valid === true && data.matched === true) renderOk(data);
      else renderReject((data && data.error) || "核验未通过");
    } catch (e) {
      renderReject(e.message || String(e));
    }
  }

  function bind() {
    CU.wireChrome();
    document.getElementById("btn-verify").onclick = runVerify;
    document.getElementById("btn-clear").onclick = () => { input.value = ""; result.innerHTML = ""; input.focus(); };
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") runVerify(); });
  }

  function start() {
    bind();
    setTimeout(async () => {
      try {
        await CU.boot(title);
        const c = codeFromUrl();
        if (c) { input.value = c; await runVerify(); }
      } catch (e) { CU.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
