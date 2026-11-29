#!/usr/bin/env bash
# V2.4 防呆门 E1–E7（与内存测压分开跑，便于单独复现）
set -u
PY="C:/Users/hh/AppData/Local/Python/pythoncore-3.14-64/python.exe"
cd "$(dirname "$0")"
LOG="v24_guards.log"
: > "$LOG"
FAIL=0
note() { echo "" >> "$LOG"; echo "########## $1 ##########" >> "$LOG"; }
R="$PY backtest_runner.py"
B="--start 2015-05-04 --end 2015-06-12 --block-days 10 --limit-stocks 60 --workers 2"

rm -rf output/v24_g
$R --stage run $B --out output/v24_g > /tmp/g_pre.log 2>&1
echo "预制基础运行完成：$(wc -l < output/v24_g/checkpoint.jsonl) 块"

note "E1 非 resume 拒绝启动（期望 3）"
$R --stage run $B --out output/v24_g >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 3)" >> "$LOG"; echo "[E1] EXIT=$rc"; [ "$rc" -ne 3 ] && FAIL=1

note "E2 指纹不匹配拒绝续跑（期望 3）"
$R --stage run --start 2015-05-04 --end 2015-06-12 --block-days 5 --limit-stocks 60 \
   --workers 2 --resume --out output/v24_g >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 3)" >> "$LOG"; echo "[E2] EXIT=$rc"; [ "$rc" -ne 3 ] && FAIL=1

# 先制造缺口：删掉 block2 的三类产物、checkpoint 截到 2 行
# 这样 start_block=2，续跑才会真正读取 after_block_00001.npz
mk_gap() {
  d="$1"
  rm -f "$d"/blocks/ts_stats/block_00002.parquet         "$d"/blocks/stock_beta/block_00002.parquet         "$d"/blocks/beta_hist/block_00002.npz
  head -2 "$d/checkpoint.jsonl" > /tmp/ck2 && mv /tmp/ck2 "$d/checkpoint.jsonl"
}

note "E2b 快照 meta 不匹配（期望 4）"
rm -rf output/v24_meta && cp -r output/v24_g output/v24_meta
mk_gap output/v24_meta
"$PY" - <<'PYEOF' >> "$LOG" 2>&1
import numpy as np, json
from pathlib import Path
p = Path("output/v24_meta/state/after_block_00001.npz")
with np.load(p) as z:
    b, meta = z["b"], json.loads(str(z["meta"][0]))
meta["run_id"] = "deadbeefcafe"
np.savez_compressed(p, b=b, meta=np.array([json.dumps(meta, ensure_ascii=False, sort_keys=True)]))
print("已篡改快照 meta.run_id -> deadbeefcafe")
PYEOF
$R --stage run $B --resume --out output/v24_meta >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 4)" >> "$LOG"; echo "[E2b] EXIT=$rc"; [ "$rc" -ne 4 ] && FAIL=1

note "E2c 快照缺失（期望 4）"
rm -rf output/v24_nosnap && cp -r output/v24_g output/v24_nosnap
mk_gap output/v24_nosnap
rm -f output/v24_nosnap/state/after_block_00001.npz
$R --stage run $B --resume --out output/v24_nosnap >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 4)" >> "$LOG"; echo "[E2c] EXIT=$rc"; [ "$rc" -ne 4 ] && FAIL=1

note "E3 --max-blocks 截断不 finalize（期望 0 且无 final/）"
rm -rf output/v24_maxb
$R --stage all $B --max-blocks 1 --out output/v24_maxb >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc" >> "$LOG"; echo "[E3] EXIT=$rc"
if [ -d output/v24_maxb/final ]; then echo "  ❌ final/ 不应存在" >> "$LOG"; FAIL=1
else echo "  final/ 不存在 ✓" >> "$LOG"; fi

SM="--start 2015-05-04 --end 2015-06-26 --block-days 10 --limit-stocks 400"

note "E4 缺块拒绝 finalize（期望 1）"
rm -rf output/v24_integ && cp -r output/v24_smoke output/v24_integ
rm -f output/v24_integ/blocks/ts_stats/block_00001.parquet
$R --stage finalize $SM --out output/v24_integ >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 1)" >> "$LOG"; echo "[E4] EXIT=$rc"; [ "$rc" -ne 1 ] && FAIL=1

note "E5 多余旧文件拒绝（期望 1）"
rm -rf output/v24_integ2 && cp -r output/v24_smoke output/v24_integ2
cp output/v24_integ2/blocks/ts_stats/block_00000.parquet \
   output/v24_integ2/blocks/ts_stats/block_00099.parquet
$R --stage finalize $SM --out output/v24_integ2 >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 1)" >> "$LOG"; echo "[E5] EXIT=$rc"; [ "$rc" -ne 1 ] && FAIL=1

note "E6 ts_stats 截断但全日期仍在（期望 1）"
rm -rf output/v24_trunc && cp -r output/v24_smoke output/v24_trunc
"$PY" - <<'PYEOF' >> "$LOG" 2>&1
import pandas as pd
from pathlib import Path
p = Path("output/v24_trunc/blocks/ts_stats/block_00001.parquet")
df = pd.read_parquet(p)
small = df[df["minute_slot"] < 2].copy()
small.to_parquet(p, index=False)
print(f"ts_stats: {len(df)} -> {len(small)} 行（日期仍全覆盖、slot 仅 0/1）")
PYEOF
$R --stage finalize $SM --out output/v24_trunc >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 1)" >> "$LOG"; echo "[E6] EXIT=$rc"; [ "$rc" -ne 1 ] && FAIL=1

note "E7 stock_beta 重复 sidx（期望 1）"
rm -rf output/v24_dup && cp -r output/v24_smoke output/v24_dup
"$PY" - <<'PYEOF' >> "$LOG" 2>&1
import pandas as pd
from pathlib import Path
p = Path("output/v24_dup/blocks/stock_beta/block_00002.parquet")
df = pd.read_parquet(p)
pd.concat([df, df.head(3)], ignore_index=True).to_parquet(p, index=False)
print("stock_beta 加入 3 行重复 sidx")
PYEOF
$R --stage finalize $SM --out output/v24_dup >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 1)" >> "$LOG"; echo "[E7] EXIT=$rc"; [ "$rc" -ne 1 ] && FAIL=1

note "E8 beta_hist run_id 不匹配（期望 1）"
rm -rf output/v24_bh && cp -r output/v24_smoke output/v24_bh
"$PY" - <<'PYEOF' >> "$LOG" 2>&1
import numpy as np
from pathlib import Path
p = Path("output/v24_bh/blocks/beta_hist/block_00001.npz")
with np.load(p) as z:
    d = {k: z[k] for k in z.files}
d["run_id"] = np.array(["deadbeefcafe"])
np.savez_compressed(p, **d)
print("beta_hist run_id 篡改为 deadbeefcafe")
PYEOF
$R --stage finalize $SM --out output/v24_bh >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 1)" >> "$LOG"; echo "[E8] EXIT=$rc"; [ "$rc" -ne 1 ] && FAIL=1

echo "" >> "$LOG"
[ "$FAIL" -eq 0 ] && echo "ALL GUARDS PASS" >> "$LOG" || echo "SOME GUARDS FAILED" >> "$LOG"
echo "OVERALL FAIL=$FAIL"
exit $FAIL
