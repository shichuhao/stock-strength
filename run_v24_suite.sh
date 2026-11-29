#!/usr/bin/env bash
# V2.4 全量自测链（含内存同源一致性）
set -u
PY="C:/Users/hh/AppData/Local/Python/pythoncore-3.14-64/python.exe"
cd "$(dirname "$0")"
LOG="v24_full_test.log"
: > "$LOG"
FAIL=0

sec() { echo "" >> "$LOG"; echo "########## $1 ##########" >> "$LOG"; }
run() {
  name="$1"; shift
  sec "$name"
  "$@" >> "$LOG" 2>&1
  rc=$?
  echo "EXIT=$rc" >> "$LOG"
  echo "[$name] EXIT=$rc"
  return $rc
}

# ---------- 0. 内存：memtest（实测）与 memguard（护栏）同源对比 ----------
rm -rf output/v24_mem
sec "E0 memtest 默认规模实测（判据依当时可用内存）"
$PY backtest_runner.py --stage memtest --block-days 60 --ic-step-min 5 --workers 4 \
    --out output/v24_mem >> "$LOG" 2>&1
echo "EXIT=$?（此处的 0/1 是当时可用内存的判定，不参与套件成败）" >> "$LOG"

sec "E0b memguard（只跑护栏判定）"
$PY backtest_runner.py --stage memguard --block-days 60 --ic-step-min 5 --workers 4 \
    --out output/v24_mem >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc" >> "$LOG"

sec "E0c 两处 min_avail 必须一致"
"$PY" - <<'PYEOF' >> "$LOG" 2>&1
import json
from pathlib import Path
mt = json.load(open("output/v24_mem/state/memtest.json"))
mg = json.load(open("output/v24_mem/state/memguard.json"))
a, b = mt["min_avail_required"], mg["min_avail_required"]
print(f"memtest.min_avail_required = {a/1e9:.4f} GB")
print(f"memguard.min_avail_required = {b/1e9:.4f} GB")
print(f"need: memtest {mt['need']/1e9:.4f} / memguard {mg['need']/1e9:.4f} GB")
print(f"worker_rss: memtest {mt['worker_rss']/1e6:.0f} MB / memguard {mg['worker_rss']/1e6:.0f} MB")
ok = abs(a - b) < 1e3 and abs(mt["need"] - mg["need"]) < 1e3
print("一致" if ok else "不一致")
raise SystemExit(0 if ok else 1)
PYEOF
rc=$?; echo "EXIT=$rc (期望 0)" >> "$LOG"; echo "[E0c 同源一致] EXIT=$rc"; [ "$rc" -ne 0 ] && FAIL=1

# ---------- 1..4 ----------
run "B 标签等价性" "$PY" test_label_equivalence.py || FAIL=1

rm -rf output/v24_verify
run "C 预热四档+退档压测" "$PY" backtest_runner.py --stage verify --block-days 60 \
    --pad-days 40 --out output/v24_verify || FAIL=1

rm -rf output/v24_smoke
run "D 四块端到端冒烟（默认 4 worker）" "$PY" backtest_runner.py --stage all \
    --start 2015-05-04 --end 2015-06-26 --block-days 10 --pad-days 40 --ic-step-min 5 \
    --limit-stocks 400 --workers 4 --out output/v24_smoke || FAIL=1

run "D1 断点回滚 A/B（含 beta_hist/seen/final）" "$PY" test_resume_consistency.py || FAIL=1

# ---------- 防呆门 ----------
bash run_v24_guards.sh >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc" >> "$LOG"; echo "[E 防呆门 E1-E8] EXIT=$rc"; [ "$rc" -ne 0 ] && FAIL=1

echo "" >> "$LOG"
echo "==================== 汇总 ====================" >> "$LOG"
[ "$FAIL" -eq 0 ] && echo "ALL SUITES PASS" >> "$LOG" || echo "SOME SUITES FAILED" >> "$LOG"
echo "OVERALL FAIL=$FAIL"
exit $FAIL
