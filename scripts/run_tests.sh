#!/usr/bin/env bash
# 系統測試：依序執行 tests/ 下的所有測試（不需安裝 pytest），學習紀錄一律寫到暫存資料庫。
# 加上 --full 會再跑 20 局 akochan 整合驗證（約 3–5 分鐘）。用法：bash scripts/run_tests.sh [--full]
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT"
failed=0
for test in tests/test_*.py; do
  echo "== $test"
  output="$(python3 "$test" 2>&1)"
  status=$?
  grep -v -i "warn" <<< "$output"
  [ "$status" -eq 0 ] || { echo "FAILED: $test"; failed=1; }
done

if [ "${1:-}" = "--full" ]; then
  echo "== akochan 整合驗證（20 局）"
  output="$(python3 scripts/validate_akochan.py 20 2>&1)"
  status=$?
  grep -v -i "warn" <<< "$output"
  [ "$status" -eq 0 ] || failed=1
fi

[ "$failed" -eq 0 ] && echo "全部通過" || { echo "有測試失敗"; exit 1; }
