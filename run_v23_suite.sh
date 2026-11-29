#!/usr/bin/env bash
# V2.3 全量自测链：逐个跑、逐个记 EXIT，汇总到一个日志
set -u
PY="C:/Users/hh/AppData/Local/Python/pythoncore-3.14-64/python.exe"
cd "$(dirname "$0")"
LOG="v23_full_test.log"
: > "$LOG"

run() {
  name="$1"; shift
  echo "" >> "$LOG"
  echo "########## $name ##########" >> "$LOG"
  "$@" >> "$LOG" 2>&1
  rc=$?
  echo "EXIT=$rc" >> "$LOG"
  echo "[$name] EXIT=$rc"
  return $rc
}

FAIL=0

run "B 标签等价性" "$PY" test_label_equivalence.py || FAIL=1

rm -rf output/v23_verify
run "C 预热四档 + 退档压测" "$PY" backtest_runner.py --stage verify --block-days 60 --pad-days 40 --out output/v23_verify || FAIL=1

rm -rf output/v23_smoke
run "D 四块端到端冒烟" "$PY" backtest_runner.py --stage all --start 2015-05-04 --end 2015-06-26 \
    --block-days 10 --pad-days 40 --ic-step-min 5 --limit-stocks 400 --workers 4 \
    --out output/v23_smoke || FAIL=1

run "D1 断点回滚 A/B" "$PY" test_resume_consistency.py || FAIL=1

# ---- 防呆门 ----
rm -rf output/v23_g
"$PY" backtest_runner.py --stage run --start 2015-05-04 --end 2015-06-12 --block-days 10 \
    --limit-stocks 60 --workers 2 --out output/v23_g > /tmp/g_pre.log 2>&1
echo "" >> "$LOG"; echo "########## E1 非 resume 拒绝启动 ##########" >> "$LOG"
"$PY" backtest_runner.py --stage run --start 2015-05-04 --end 2015-06-12 --block-days 10 \
    --limit-stocks 60 --workers 2 --out output/v23_g >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 3)" >> "$LOG"; echo "[E1 非resume] EXIT=$rc"; [ "$rc" -ne 3 ] && FAIL=1

echo "" >> "$LOG"; echo "########## E2 指纹不匹配拒绝续跑 ##########" >> "$LOG"
"$PY" backtest_runner.py --stage run --start 2015-05-04 --end 2015-06-12 --block-days 5 \
    --limit-stocks 60 --workers 2 --resume --out output/v23_g >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 3)" >> "$LOG"; echo "[E2 指纹] EXIT=$rc"; [ "$rc" -ne 3 ] && FAIL=1

echo "" >> "$LOG"; echo "########## E3 截断不 finalize ##########" >> "$LOG"
rm -rf output/v23_maxb
"$PY" backtest_runner.py --stage all --start 2015-05-04 --end 2015-06-12 --block-days 10 \
    --limit-stocks 60 --workers 2 --max-blocks 1 --out output/v23_maxb >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc" >> "$LOG"; echo "[E3 截断] EXIT=$rc"
[ -d output/v23_maxb/final ] && { echo "  ❌ final/ 不应存在" >> "$LOG"; FAIL=1; } || echo "  final/ 不存在 ✓" >> "$LOG"

echo "" >> "$LOG"; echo "########## E4 缺块拒绝 finalize ##########" >> "$LOG"
rm -rf output/v23_integ && cp -r output/v23_smoke output/v23_integ
rm -f output/v23_integ/blocks/ts_stats/block_00001.parquet
"$PY" backtest_runner.py --stage finalize --start 2015-05-04 --end 2015-06-26 --block-days 10 \
    --limit-stocks 400 --out output/v23_integ >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 1)" >> "$LOG"; echo "[E4 缺块] EXIT=$rc"; [ "$rc" -ne 1 ] && FAIL=1

echo "" >> "$LOG"; echo "########## E5 多余旧文件拒绝 ##########" >> "$LOG"
rm -rf output/v23_integ2 && cp -r output/v23_smoke output/v23_integ2
cp output/v23_integ2/blocks/ts_stats/block_00000.parquet output/v23_integ2/blocks/ts_stats/block_00099.parquet
"$PY" backtest_runner.py --stage finalize --start 2015-05-04 --end 2015-06-26 --block-days 10 \
    --limit-stocks 400 --out output/v23_integ2 >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 1)" >> "$LOG"; echo "[E5 多余] EXIT=$rc"; [ "$rc" -ne 1 ] && FAIL=1

echo "" >> "$LOG"
echo "==================== 汇总 ====================" >> "$LOG"
[ "$FAIL" -eq 0 ] && echo "ALL SUITES PASS" >> "$LOG" || echo "SOME SUITES FAILED" >> "$LOG"
echo "OVERALL FAIL=$FAIL"
exit $FAIL
