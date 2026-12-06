/* 混凝土试块养护台 · 龄期台账（conccure-08：挂签灯同源齐套，拒绝假绿） */
(function () {
  const api = "/api/ages";
  const title = "龄期台账";

  async function refreshLamps() {
    const data = await CU.get(api + "/hanging");
    const items = data.items || [];
    const el = document.getElementById("lamp-table");
    if (!items.length) { el.innerHTML = "<p class=\"muted\">暂无龄期记录</p>"; return; }
    el.innerHTML = "<table><thead><tr>" +
      ["龄期号", "评定", "天数", "台账态", "挂签", "挂签灯", "可外发", "关联报告", "判定原因"].map((h) => `<th>${h}</th>`).join("") +
      "</tr></thead><tbody>" +
      items.map((x) => {
        const lamp = x.lamp || "off";
        return `<tr>
          <td>${CU.esc(x.age_no)}</td>
          <td>${CU.esc(x.grade_no || "")}</td>
          <td>${CU.esc(x.days ?? "")}</td>
          <td>${CU.esc(x.age_status || "")}</td>
          <td>${x.hanging ? "有挂签" : (x.shadow_pending ? `影子×${x.shadow_pending}` : "无")}</td>
          <td>${CU.lampChip(lamp, lamp === "green" ? "齐套" : lamp === "red" ? "缺套红" : "无挂签")}</td>
          <td>${x.deliverable ? '<span class="lamp lamp-green">是</span>' : '<span class="lamp lamp-red">否</span>'}</td>
          <td>${(x.report_nos || []).map((r) => `<a href="/verify.html?code=${encodeURIComponent(r)}" target="_blank">${CU.esc(r)}</a>`).join(" ") || "—"}</td>
          <td class="muted-note">${CU.esc((x.reasons || []).join("；"))}</td>
        </tr>`;
      }).join("") + "</tbody></table>";
  }

  async function refresh() {
    const rows = await CU.get(api);
    CU.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "age_no", "grade_no", "days", "status", "note"]);
    const sum = await CU.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    await refreshLamps();
  }

  function bind() {
    CU.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => CU.flash(e, true));
    document.getElementById("btn-lamp-refresh").onclick = () => refreshLamps().catch((e) => CU.flash(e, true));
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
