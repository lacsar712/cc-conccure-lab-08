/* 混凝土试块养护台 · 强度评定（conccure-08：评定键→签发齐套灯） */
(function () {
  const api = "/api/grades";
  const title = "强度评定";

  async function refreshSignMap() {
    const data = await CU.get(api + "/assessment-map");
    const items = data.items || [];
    const el = document.getElementById("grade-sign-table");
    if (!el) return;
    if (!items.length) { el.innerHTML = "<p class=\"muted\">暂无强度评定记录</p>"; return; }
    el.innerHTML = "<table><thead><tr>" +
      ["评定号", "破型号", "MPa", "评定态", "挂接龄期", "签发报告", "放行灯", "原因"].map((h) => `<th>${h}</th>`).join("") +
      "</tr></thead><tbody>" +
      items.map((g) => `<tr>
        <td>${CU.esc(g.grade_no)}</td>
        <td>${CU.esc(g.break_no || "")}</td>
        <td>${CU.esc(g.mpa ?? "")}</td>
        <td>${CU.esc(g.grade_status || "")}</td>
        <td>${(g.ages || []).map((a) => CU.esc(a.age_no)).join("、") || "—"}</td>
        <td>${(g.report_nos || []).map((r) => `<a href="/verify.html?code=${encodeURIComponent(r)}" target="_blank">${CU.esc(r)}</a>`).join(" ") || "—"}</td>
        <td>${CU.lampChip(g.lamp, g.deliverable ? "可签发外发" : (g.lamp === "red" ? "缺套红" : "未签发"))}</td>
        <td class="muted-note">${CU.esc((g.reasons || []).join("；"))}</td>
      </tr>`).join("") + "</tbody></table>";
  }

  async function refresh() {
    const rows = await CU.get(api);
    CU.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "grade_no", "break_no", "mpa", "status", "note"]);
    const sum = await CU.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    await refreshSignMap();
  }

  function bind() {
    CU.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => CU.flash(e, true));
    const gb = document.getElementById("btn-grade-sign-refresh");
    if (gb) gb.onclick = () => refreshSignMap().catch((e) => CU.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await CU.post(api, body);
        CU.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
      } catch (ex) { CU.flash(ex, true); }
    };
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
      try { await CU.boot(title); await refresh(); }
      catch (e) { CU.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
