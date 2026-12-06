# 混凝土试块养护台 · cc-conccure-lab

其他垂类 · 混凝土试块养护台（从零新建，禁同皮换骨）。

- 端口：**14200**
- 栈：sanic
- 导航壳：right / 主题 slate
- 主链：试块浇筑 → 拆模编号 → 标养入池 → 同条件养护 → 抗压破型 → 强度评定 → 龄期台账 → 报告签发
- 登录：`dispatcher` / `conccure`；`observer` / `conccure`
- 禁同骨：入窑/釉系/适航/测厚/溶样/扣留匣
- 15 切口：`题库/conccure_15切口规划_20261204.md`

```powershell
cd claude-workspace/scripts
python _smoke_lab_access.py --dir ..\cc-conccure-lab --keep-up
```

---

## conccure-08 · 报告签发齐套门闩（签章 / 码包 / 正文摘要同事务）

核心不变量：签发落账在**同一事务**内落下 `report_seal` 签章、`report_qr_pack` 二维码包、
`report_summary` 正文摘要与 `report_formal_signing` 正式集合；缺码包或缺摘要整笔回滚，
签章不得进正式集合。签发列表、详情、外发核验附页、龄期挂签灯、强度评定图、`cure_gate`
门闩与账实对账**同源**于 `backend/services/signing.py` 的 `completeness_for_report`。

- 甲路径（Alpha）：`POST /api/reports/sign` 原子三写；空码包/空摘要故障注入下整笔回滚。
- 乙路径（Beta）：`POST /api/reports/intent` 写 `sign_shadow_ledger` 双轨（intent/shadow），
  正式 `reports_*` 零改；`POST /api/reports/promote` 升正后改读齐套集合核验；
  空签 `POST /api/reports/archive` 沉 `sign_archive` 只读归档（幂等）。
- 争用（Race）：同评定键 `sign_key = grade_no(优先) 或 age_no`，`BEGIN IMMEDIATE` +
  事务内预检 + `UNIQUE(sign_key)` 硬兜底，双签发恰好一路 200、另一路 409。
- 核验码：`CCR1|{pack_no}|{qr_token}|{pack_hash}`，码包载荷内 `summary_digest` 与
  摘要表 `digest` 双向对账，包哈希 sha256 校验；前端 21×21 CSS 码仅为图形。

### 验收命令（在 /workspace 下）

```bash
# 工单指定的三组测试（红阶段留证：/tmp/cure-red-phase.log 14 failed；实现后全绿）
python3 -m pytest tests/test_cure_sign_alpha.py tests/test_cure_sign_beta.py tests/test_cure_sign_race.py -v -s
python3 -m pytest tests/ -q                      # 全量 17 passed

# 码包摘要并发双请求 + 同评定双签发争用（默认进程内独立 tmpfs 库）
python3 scripts/cure_sign_concurrent.py
python3 scripts/cure_sign_concurrent.py --base http://127.0.0.1:14200   # 打活服务

# 码包与摘要跨表双写联查账实对账（balanced=False 时退出码 1）
python3 scripts/cure_sign_reconcile.py --db /dev/shm/cure-live-data/conccure.sqlite3
python3 scripts/cure_sign_reconcile.py --base http://127.0.0.1:14200

# 五页（报告签发→龄期台账→强度评定→抗压破型→同条件养护）+ 外发核验附页真实 HTTP 走查
bash scripts/cure_five_page_walk.sh http://127.0.0.1:14200   # 69 项断言全过
```

### 本地起服务

```bash
cd backend
CONCCURE_DATA=/dev/shm/cure-live-data CONCCURE_PORT=14200 PYTHONPATH=/workspace/backend \
  python3 -m main
# 打开 http://127.0.0.1:14200/login ；dispatcher/conccure（可写）、observer/conccure（只读 403）
```

Docker：`docker compose up --build` 后冒烟地址为 `http://127.0.0.1:14207/login`
（compose 映射 `14207:14200`，`./frontend` 只读挂载，SQLite 卷 `conccure_sqlite:/data`；
新表均 `CREATE TABLE IF NOT EXISTS`，旧卷自动补表）。

页面：`reports.html`（签发台 + 签章徽 `#seal-badge` + 列表放行灯 + 详情拒示）、
`verify.html`（外发核验附页）、`ages.html`（挂签灯表 `/api/ages/hanging`）、
`grades.html`（评定齐套图 `/api/grades/assessment-map`）、`breaks.html`/`fields.html`
（齐套条 `/api/reports/chain-board`）。
