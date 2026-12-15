#!/usr/bin/env bash
# 本周菜单预览：不传 week_start 时应同时带上上周、本周、下周。
# 先把 TOKEN 换成管理端登录拿到的 access_token。

BASE="${BASE:-http://127.0.0.1:8000}"
TOKEN="${TOKEN:?请设置 TOKEN}"
STORE_ID="${STORE_ID:-1}"
AUTH="Authorization: Bearer ${TOKEN}"

echo "== lunch 上周/本周/下周 =="
curl -sS -H "$AUTH" "$BASE/api/admin/menu/weekly-slots?store_id=$STORE_ID&meal_period=lunch"
echo
echo "== dinner 上周/本周/下周 =="
curl -sS -H "$AUTH" "$BASE/api/admin/menu/weekly-slots?store_id=$STORE_ID&meal_period=dinner"
echo
