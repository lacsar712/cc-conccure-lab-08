#!/usr/bin/env bash
# conccure-08 · 五页 + 签发齐套真实 HTTP 走查脚本
# 用法：bash scripts/cure_five_page_walk.sh [BASE_URL]
# 依赖：curl、jq；目标服务需已启动（backend/main.py，默认 127.0.0.1:14200）
set -u
BASE="${1:-http://127.0.0.1:14200}"
JAR="$(mktemp /tmp/cure-walk-cookies.XXXXXX)"
OJAR="$(mktemp /tmp/cure-walk-obs.XXXXXX)"
trap 'rm -f "$JAR" "$OJAR"' EXIT
PASS=0; FAIL=0
ok()   { echo "  ✅ $*"; PASS=$((PASS+1)); }
bad()  { echo "  ❌ $*"; FAIL=$((FAIL+1)); }
check(){ # check <描述> <期望子串> <实际>
  if printf '%s' "$3" | grep -qF "$2"; then ok "$1"; else bad "$1（期望含 [$2]，实际：$(printf '%s' "$3" | head -c 400)）"; fi
}
jget(){ jq -r "$1" <<<"$2"; }
# 把响应体压成紧凑 JSON，便于固定子串断言（json.dumps 默认带 ", " / ": " 空格）
jc(){ jq -c . 2>/dev/null <<<"$1" || printf '%s' "$1"; }
# 条件断言（不经过 check 的计数，避免 || 短路造成误计）
assert_contains(){ local desc="$1" needle="$2" hay="$3"; if printf '%s' "$hay" | grep -qF "$needle"; then ok "$desc"; else bad "$desc（期望含 [$needle]，实际：$(printf '%s' "$hay" | head -c 400)）"; fi; }

echo "############################################################"
echo "# conccure-08 五页走查  BASE=$BASE  $(date '+%F %T')"
echo "############################################################"

# ---------- 0. 登录 dispatcher ----------
LOGIN="$(curl -s -c "$JAR" -X POST "$BASE/api/login" -H 'Content-Type: application/json' \
  -d '{"username":"dispatcher","password":"conccure"}')"
TOKEN="$(jget '.token // empty' "$LOGIN")"
[ -n "$TOKEN" ] && ok "dispatcher 登录拿到 token" || { bad "dispatcher 登录失败：$LOGIN"; exit 1; }
AUTH=(-H "X-Conccure-Token: $TOKEN" -b "$JAR")

echo; echo "== 1. 五页 + 外发核验附页 HTML 与静态资源 =="
for p in reports.html ages.html grades.html breaks.html fields.html verify.html; do
  code="$(curl -s -b "$JAR" -o /tmp/cure-page-$p -w '%{http_code}' "$BASE/$p")"
  [ "$code" = "200" ] && ok "GET /$p -> 200" || bad "GET /$p -> $code"
done
check "reports.html 含签章徽 #seal-badge" 'id="seal-badge"' "$(cat /tmp/cure-page-reports.html)"
check "reports.html 含签发按钮 #btn-sign" 'id="btn-sign"' "$(cat /tmp/cure-page-reports.html)"
check "reports.html 含齐套条 data-sign-strip" 'data-sign-strip' "$(cat /tmp/cure-page-reports.html)"
check "verify.html 含核验输入 #verify-code" 'id="verify-code"' "$(cat /tmp/cure-page-verify.html)"
check "ages.html 含挂签灯表" 'id="lamp-table"' "$(cat /tmp/cure-page-ages.html)"
check "grades.html 含评定齐套表" 'id="grade-sign-table"' "$(cat /tmp/cure-page-grades.html)"
check "breaks.html 含齐套条" 'data-sign-strip' "$(cat /tmp/cure-page-breaks.html)"
check "fields.html 含齐套条" 'data-sign-strip' "$(cat /tmp/cure-page-fields.html)"
NAVCNT="$(grep -l '/verify.html' /tmp/cure-page-*.html | wc -l | tr -d ' ')"
[ "$NAVCNT" = "6" ] && ok "6 个页面抽屉均有外发核验导航（$NAVCNT/6）" || bad "核验导航覆盖 $NAVCNT/6"
for a in /static/css/conccure.css /static/js/common.js /static/js/pages/reports.js \
         /static/js/pages/verify.js /static/js/pages/ages.js /static/js/pages/grades.js; do
  code="$(curl -s -o /dev/null -w '%{http_code}' "$BASE$a")"
  [ "$code" = "200" ] && ok "静态资源 $a -> 200" || bad "静态资源 $a -> $code"
done

echo; echo "== 2. 未登录 / 只读权限边界 =="
code="$(curl -s -o /tmp/cure-anon-verify.json -w '%{http_code}' "$BASE/api/reports/verify?code=X")"
[ "$code" = "401" ] && ok "未登录核验 -> 401" || bad "未登录核验 -> $code"
code="$(curl -s -o /tmp/cure-anon-sign.json -w '%{http_code}' -X POST "$BASE/api/reports/sign" \
  -H 'Content-Type: application/json' -d '{}')"
[ "$code" = "401" ] && ok "未登录签发 -> 401" || bad "未登录签发 -> $code"
OLOGIN="$(curl -s -c "$OJAR" -X POST "$BASE/api/login" -H 'Content-Type: application/json' \
  -d '{"username":"observer","password":"conccure"}')"
OTOKEN="$(jget '.token // empty' "$OLOGIN")"
code="$(curl -s -b "$OJAR" -H "X-Conccure-Token: $OTOKEN" -o /tmp/cure-obs-sign.json -w '%{http_code}' \
  -X POST "$BASE/api/reports/sign" -H 'Content-Type: application/json' \
  -d '{"report_no":"REPO-OBS","age_no":"X","grade_no":"Y"}')"
[ "$code" = "403" ] && ok "observer 签发 -> 403" || bad "observer 签发 -> $code ($(cat /tmp/cure-obs-sign.json))"

echo; echo "== 3. 主链造数：同条件养护 → 抗压破型 → 强度评定 → 龄期台账 =="
TAG="$(head -c4 /dev/urandom | od -An -tx1 | tr -d ' \n')"
G="GRAD-WALK-$TAG"; A="AGE-WALK-$TAG"; F="FIELD-WALK-$TAG"; B="BREAK-WALK-$TAG"
post(){ curl -s "${AUTH[@]}" -X POST "$BASE/api/$1" -H 'Content-Type: application/json' -d "$2"; }
R="$(post fields "{\"field_no\":\"$F\",\"pool_no\":\"POOL-WALK-$TAG\",\"site_c\":21.5,\"status\":\"同条件养护中\",\"note\":\"五页走查\"}")"
jget '.ok // .id // .item.id // empty' "$R" | grep -q . && ok "同条件养护写入 $F" || bad "fields 写入：$R"
R="$(post breaks "{\"break_no\":\"$B\",\"field_no\":\"$F\",\"kn\":682.4,\"status\":\"已破型\",\"note\":\"五页走查\"}")"
jget '.ok // .id // .item.id // empty' "$R" | grep -q . && ok "抗压破型写入 $B" || bad "breaks 写入：$R"
R="$(post grades "{\"grade_no\":\"$G\",\"break_no\":\"$B\",\"mpa\":32.6,\"status\":\"已评定\",\"note\":\"五页走查\"}")"
jget '.ok // .id // .item.id // empty' "$R" | grep -q . && ok "强度评定写入 $G" || bad "grades 写入：$R"
R="$(post ages "{\"age_no\":\"$A\",\"grade_no\":\"$G\",\"days\":28,\"status\":\"已到龄\",\"note\":\"五页走查\"}")"
jget '.ok // .id // .item.id // empty' "$R" | grep -q . && ok "龄期台账写入 $A（挂评定 $G）" || bad "ages 写入：$R"

echo; echo "== 4. 甲路径：点签发 = 同事务落签章+码包+摘要 =="
SIGN_BODY="{\"report_no\":\"REPO-WALK-$TAG\",\"age_no\":\"$A\",\"grade_no\":\"$G\",\"doc_code\":\"DOC-WALK-$TAG\",\"summary_text\":\"五页走查齐套摘要 REPO-WALK-$TAG：28天抗压 32.6MPa，签章/码包/摘要同事务落账。\"}"
SIGN="$(post reports/sign "$SIGN_BODY")"
echo "$SIGN" | jq . > /tmp/cure-walk-sign.json
BADGE="$(jget '.badge // empty' "$SIGN")"
VCODE="$(jget '.verify_code // empty' "$SIGN")"
[ "$BADGE" = "lit" ] && ok "签发响应 badge=lit（签章徽亮）" || bad "badge=$BADGE：$SIGN"
[ -n "$VCODE" ] && check "核验码为 CCR1 码包格式" 'CCR1|' "$VCODE"

echo; echo "== 5. 外发核验附页：核码对上正文摘要 =="
V="$(curl -s "${AUTH[@]}" "$BASE/api/reports/verify?code=$(python3 -c 'import urllib.parse,sys;print(urllib.parse.quote(sys.argv[1]))' "$VCODE")")"
echo "$V" | jq . > /tmp/cure-walk-verify.json
VC="$(jc "$V")"
check "核验 valid=true" '"valid":true' "$VC"
check "核验 matched=true" '"matched":true' "$VC"
check "核验摘要含原文" "五页走查齐套摘要 REPO-WALK-$TAG" "$(jget '.summary // ""' "$V")"
DV="$(jget '.digest // ""' "$V")"; [ ${#DV} -eq 64 ] && ok "摘要 digest 为 sha256(64)：${DV:0:16}…" || bad "digest 异常：$DV"
V2="$(curl -s "${AUTH[@]}" "$BASE/api/reports/verify?code=REPO-WALK-$TAG")"
check "仅凭报告号也能齐套核验" '"matched":true' "$(jc "$V2")"
VBAD="$(curl -s "${AUTH[@]}" -w '\n%{http_code}' "$BASE/api/reports/verify?code=CCR1%7CNOPE%7Cbad%7C00")"
CODE_BAD="$(printf '%s' "$VBAD" | tail -1)"; BODY_BAD="$(printf '%s' "$VBAD" | sed '$d')"
[ "$CODE_BAD" = "400" ] && check "坏码核验 -> 400 且 valid=false" '"valid":false' "$(jc "$BODY_BAD")" || bad "坏码状态 $CODE_BAD"

echo; echo "== 6. 签发列表 / 详情 / 龄期灯 / 评定图 / 门闩 同源灯态 =="
LIST="$(curl -s "${AUTH[@]}" "$BASE/api/reports")"
ROW="$(jq -c --arg r "REPO-WALK-$TAG" '.items[] | select(.report_no==$r)' <<<"$LIST")"
check "列表行 lamp=green" '"lamp":"green"' "$ROW"
check "列表行 deliverable=true" '"deliverable":true' "$ROW"
check "列表行三件齐 ready" '"seal_ready":true' "$ROW"
D="$(curl -s "${AUTH[@]}" "$BASE/api/reports/detail?report_no=REPO-WALK-$TAG")"
check "详情 complete=true" '"complete":true' "$(jc "$D")"
H="$(curl -s "${AUTH[@]}" "$BASE/api/ages/hanging?age_no=$A")"
echo "$H" | jq . > /tmp/cure-walk-lamps.json
HC="$(jc "$H")"
check "龄期挂签灯 green" '"lamp":"green"' "$HC"
check "龄期可外发 deliverable=true" '"deliverable":true' "$HC"
check "龄期挂接本报告" "REPO-WALK-$TAG" "$HC"
AM="$(curl -s "${AUTH[@]}" "$BASE/api/grades/assessment-map")"
GROW="$(jq -c --arg g "$G" '.items[] | select(.grade_no==$g)' <<<"$AM")"
check "评定图灯 green" '"lamp":"green"' "$GROW"
GATE="$(curl -s "${AUTH[@]}" "$BASE/api/gate/snapshot")"
check "门闩 signing 快照存在" '"signing"' "$(jc "$GATE")"
RSOK="$(jq -r '.readiness.checks[] | select(.title=="reports_sign") | .ok' <<<"$GATE")"
[ "$RSOK" = "true" ] && ok "门闩 reports_sign 检查 ok=true" || bad "门闩 reports_sign ok=$RSOK（$(jq -c '.readiness.checks[] | select(.title=="reports_sign")' <<<"$GATE")）"
INC="$(jget '.signing.incomplete | length' "$GATE")"
[ "$INC" = "0" ] && ok "门闩齐套缺套数=0" || bad "门闩 incomplete=$INC"
REC="$(curl -s "${AUTH[@]}" "$BASE/api/reports/reconcile")"
check "账实对账 balanced=true" '"balanced":true' "$(jc "$REC")"

echo; echo "== 7. 甲路径事务边界：空正文自动起草齐套 / 同评定重复 409 / 败者无残行 =="
# 7a. 正文留空时域层按主链事实自动生成非空摘要（auto_generated），签章/码包/摘要仍同事务齐套
GA="GRAD-AUTO-$TAG"; AA="AGE-AUTO-$TAG"
post grades "{\"grade_no\":\"$GA\",\"break_no\":\"B-AUTO-$TAG\",\"mpa\":31.5,\"status\":\"已完成\"}" >/dev/null
post ages "{\"age_no\":\"$AA\",\"grade_no\":\"$GA\",\"days\":28,\"status\":\"已到龄\"}" >/dev/null
AUTORAW="$(curl -s "${AUTH[@]}" -w '\n%{http_code}' -X POST "$BASE/api/reports/sign" -H 'Content-Type: application/json' \
  -d "{\"report_no\":\"REPO-AUTO-$TAG\",\"age_no\":\"$AA\",\"grade_no\":\"$GA\",\"doc_code\":\"DOC-AUTO-$TAG\",\"summary_text\":\"\"}")"
AUTOCODE="$(printf '%s' "$AUTORAW" | tail -1)"; AUTO="$(printf '%s' "$AUTORAW" | sed '$d')"
echo "$AUTO" | jq . > /tmp/cure-walk-auto.json
if [ "$AUTOCODE" = "200" ] && printf '%s' "$(jc "$AUTO")" | grep -qF '"badge":"lit"'; then
  ok "留空正文 -> 自动起草摘要并齐套签发 200（badge=lit）"
else
  bad "留空正文自动起草失败：状态 $AUTOCODE：$AUTO"
fi
AUTO_GEN="$(jget '.summary.source_json | fromjson | .auto_generated' "$AUTO")"
[ "$AUTO_GEN" = "true" ] && ok "自动摘要 source_json.auto_generated=true" || bad "auto_generated 标记异常：$AUTO_GEN"
AUTO_VCODE="$(jget '.verify_code // ""' "$AUTO" | python3 -c 'import urllib.parse,sys;print(urllib.parse.quote(sys.stdin.read().strip()))')"
AUTOV="$(curl -s "${AUTH[@]}" "$BASE/api/reports/verify?code=$AUTO_VCODE")"
check "自动摘要码核验 matched=true" '"matched":true' "$(jc "$AUTOV")"
check "自动摘要正文含报告号" "REPO-AUTO-$TAG" "$(jget '.summary // ""' "$AUTOV")"
# 注：缺码包/缺摘要的「夹具故障注入整笔回滚」由 tests/test_cure_sign_alpha.py
# （monkeypatch build_pack/build_summary 返回空 + 计数断言）钉死，不在 HTTP 正常入口制造故障。

# 7b. 同评定键重复签发（字段齐）-> 409，败者整笔回滚无残行
DUPRAW="$(curl -s "${AUTH[@]}" -w '\n%{http_code}' -X POST "$BASE/api/reports/sign" -H 'Content-Type: application/json' \
  -d "{\"report_no\":\"REPO-DUP-$TAG\",\"age_no\":\"$A\",\"grade_no\":\"$G\",\"doc_code\":\"DOC-DUP\",\"summary_text\":\"重复评定键必须被拒\"}")"
DUPCODE="$(printf '%s' "$DUPRAW" | tail -1)"; DUPBODY="$(printf '%s' "$DUPRAW" | sed '$d')"
[ "$DUPCODE" = "409" ] && ok "同评定重复签发 -> 409（双签发只一路）" || bad "同评定重复签发 -> $DUPCODE $DUPBODY"
LISTALL="$(curl -s "${AUTH[@]}" "$BASE/api/reports")"
DUPROW="$(jq -r --arg r "REPO-DUP-$TAG" '.items[] | select(.report_no==$r)' <<<"$LISTALL")"
[ -z "$DUPROW" ] && ok "败者 REPO-DUP 无列表残行（冲突整笔回滚）" || bad "败者报告残留：$DUPROW"

echo; echo "== 8. 乙路径：旁路意图双轨 → 正式零改 → 升正核验 → 空签归档 =="
GB="GRAD-BETA-$TAG"; AB="AGE-BETA-$TAG"
post grades "{\"grade_no\":\"$GB\",\"break_no\":\"BREA-BETA-$TAG\",\"mpa\":31.0,\"status\":\"已评定\"}" >/dev/null
post ages "{\"age_no\":\"$AB\",\"grade_no\":\"$GB\",\"days\":28,\"status\":\"已到龄\"}" >/dev/null
INTENT="$(post reports/intent "{\"report_no\":\"REPO-BETA-$TAG\",\"age_no\":\"$AB\",\"grade_no\":\"$GB\",\"doc_code\":\"DOC-BETA-$TAG\",\"summary_text\":\"乙轨影子签票摘要 REPO-BETA-$TAG\"}")"
TICKET="$(jget '.ticket_no // empty' "$INTENT")"
[ -n "$TICKET" ] && check "意图返回票号" 'SHD-' "$TICKET" || bad "intent 失败：$INTENT"
check "意图 formal_changed=false" '"formal_changed":false' "$(jc "$INTENT")"
LB="$(curl -s "${AUTH[@]}" "$BASE/api/ages/hanging?age_no=$AB")"
LBC="$(jc "$LB")"
check "乙轨待升正时龄期灯 off（不刷假绿）" '"lamp":"off"' "$LBC"
check "龄期提示乙轨影子待升正" '影子' "$LBC"
PRE="$(curl -s "${AUTH[@]}" "$BASE/api/reports/verify?code=REPO-BETA-$TAG")"
check "升正前正式核验读空被拒" '"valid":false' "$(jc "$PRE")"
PROM="$(post reports/promote "{\"ticket_no\":\"$TICKET\"}")"
echo "$PROM" | jq . > /tmp/cure-walk-promote.json
check "升正后 badge=lit" '"badge":"lit"' "$(jc "$PROM")"
PB="$(jget '.item.report_no // .item.report.report_no // empty' "$PROM")"
[ "$PB" = "REPO-BETA-$TAG" ] && ok "升正报告号=$PB" || bad "升正报告号异常：$PB"
PCODE="$(jget '.verify_code // ""' "$PROM" | python3 -c 'import urllib.parse,sys;print(urllib.parse.quote(sys.stdin.read().strip()))')"
PV="$(curl -s "${AUTH[@]}" "$BASE/api/reports/verify?code=$PCODE")"
PVC="$(jc "$PV")"
check "升正后核验 matched" '"matched":true' "$PVC"
check "升正摘要可读" '乙轨影子签票摘要 REPO-BETA-' "$(jget '.summary // ""' "$PV")"
PROM2="$(curl -s "${AUTH[@]}" -w '\n%{http_code}' -X POST "$BASE/api/reports/promote" -H 'Content-Type: application/json' \
  -d "{\"ticket_no\":\"$TICKET\"}")"
[ "$(printf '%s' "$PROM2" | tail -1)" = "400" ] && ok "重复升正被拒(400)" || bad "重复升正：$(printf '%s' "$PROM2" | tail -1)"

GI="GRAD-GHOST-$TAG"; AI="AGE-GHOST-$TAG"
post grades "{\"grade_no\":\"$GI\",\"break_no\":\"B-GHOST-$TAG\",\"mpa\":29.0,\"status\":\"已评定\"}" >/dev/null
post ages "{\"age_no\":\"$AI\",\"grade_no\":\"$GI\",\"days\":28,\"status\":\"已到龄\"}" >/dev/null
GINT="$(post reports/intent "{\"report_no\":\"REPO-GHOST-$TAG\",\"age_no\":\"$AI\",\"grade_no\":\"$GI\",\"doc_code\":\"DOC-GHOST-$TAG\",\"summary_text\":\"\"}")"
GT="$(jget '.ticket_no // empty' "$GINT")"
GP="$(curl -s "${AUTH[@]}" -o /tmp/cure-walk-gprom.json -w '%{http_code}' -X POST "$BASE/api/reports/promote" \
  -H 'Content-Type: application/json' -d "{\"ticket_no\":\"$GT\"}")"
[ "$GP" = "400" ] && ok "空摘要意图升正被拒 -> 400" || bad "空意图升正状态 $GP"
ARC="$(post reports/archive '{}')"
echo "$ARC" | jq . > /tmp/cure-walk-archive.json
ACNT="$(jget '.count // 0' "$ARC")"
[ "${ACNT:-0}" -ge 1 ] && ok "空签沉归档执行，归档条数=$ACNT" || bad "归档返回：$ARC"
ARC2="$(post reports/archive '{}')"
ACNT2="$(jget '.count // 0' "$ARC2")"
[ "$ACNT2" = "0" ] && ok "归档幂等：第二次归档新增 0（实际 $ACNT2）" || bad "归档非幂等：$ARC2"

echo; echo "== 9. 最终同源对账 =="
REC2="$(curl -s "${AUTH[@]}" "$BASE/api/reports/reconcile")"
check "走查后对账仍 balanced=true" '"balanced":true' "$(jc "$REC2")"
echo "$REC2" | jq '.counts'
echo "$REC2" | jq '.checks' 2>/dev/null || echo "$REC2"

echo; echo "############################################################"
echo "# 走查结果：PASS=$PASS FAIL=$FAIL"
echo "############################################################"
[ "$FAIL" -eq 0 ]
