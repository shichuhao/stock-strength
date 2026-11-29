#!/usr/bin/env bash
# V2.6 防呆门 E1–E12（历史版本；V2.6 起以 test_v26_negative.py 为准）
set -u
PY="C:/Users/hh/AppData/Local/Python/pythoncore-3.14-64/python.exe"
cd "$(dirname "$0")"
LOG="v25_guards.log"
: > "$LOG"
FAIL=0
note() { echo "" >> "$LOG"; echo "########## $1 ##########" >> "$LOG"; }
R="$PY backtest_runner.py"
B="--start 2015-05-04 --end 2015-06-12 --block-days 10 --limit-stocks 60 --workers 2"

rm -rf output/v25_g
$R --stage run $B --out output/v25_g > /tmp/g_pre.log 2>&1
echo "预制基础运行完成：$(wc -l < output/v25_g/checkpoint.jsonl) 块"

note "E1 非 resume 拒绝启动（期望 3）"
$R --stage run $B --out output/v25_g >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 3)" >> "$LOG"; echo "[E1] EXIT=$rc"; [ "$rc" -ne 3 ] && FAIL=1

note "E2 指纹不匹配拒绝续跑（期望 3）"
$R --stage run --start 2015-05-04 --end 2015-06-12 --block-days 5 --limit-stocks 60 \
   --workers 2 --resume --out output/v25_g >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 3)" >> "$LOG"; echo "[E2] EXIT=$rc"; [ "$rc" -ne 3 ] && FAIL=1

# 先制造缺口：删掉 block2 的三类产物、checkpoint 截到 2 行
# 这样 start_block=2，续跑才会真正读取 after_block_00001.npz
mk_gap() {
  d="$1"
  rm -f "$d"/blocks/ts_stats/block_00002.parquet         "$d"/blocks/stock_beta/block_00002.parquet         "$d"/blocks/beta_hist/block_00002.npz
  head -2 "$d/checkpoint.jsonl" > /tmp/ck2 && mv /tmp/ck2 "$d/checkpoint.jsonl"
}

note "E2b 快照 meta 不匹配（期望 4）"
rm -rf output/v25_meta && cp -r output/v25_g output/v25_meta
mk_gap output/v25_meta
"$PY" - <<'PYEOF' >> "$LOG" 2>&1
import numpy as np, json
from pathlib import Path
p = Path("output/v25_meta/state/after_block_00001.npz")
with np.load(p) as z:
    b, meta = z["b"], json.loads(str(z["meta"][0]))
meta["run_id"] = "deadbeefcafe"
np.savez_compressed(p, b=b, meta=np.array([json.dumps(meta, ensure_ascii=False, sort_keys=True)]))
print("已篡改快照 meta.run_id -> deadbeefcafe")
PYEOF
$R --stage run $B --resume --out output/v25_meta >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 4)" >> "$LOG"; echo "[E2b] EXIT=$rc"; [ "$rc" -ne 4 ] && FAIL=1

note "E2c 快照缺失（期望 4）"
rm -rf output/v25_nosnap && cp -r output/v25_g output/v25_nosnap
mk_gap output/v25_nosnap
rm -f output/v25_nosnap/state/after_block_00001.npz
$R --stage run $B --resume --out output/v25_nosnap >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 4)" >> "$LOG"; echo "[E2c] EXIT=$rc"; [ "$rc" -ne 4 ] && FAIL=1

note "E3 --max-blocks 截断不 finalize（期望 0 且无 final/）"
rm -rf output/v25_maxb
$R --stage all $B --max-blocks 1 --out output/v25_maxb >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc" >> "$LOG"; echo "[E3] EXIT=$rc"
if [ -d output/v25_maxb/final ]; then echo "  ❌ final/ 不应存在" >> "$LOG"; FAIL=1
else echo "  final/ 不存在 ✓" >> "$LOG"; fi

SM="--start 2015-05-04 --end 2015-06-26 --block-days 10 --limit-stocks 400"

note "E4 缺块拒绝 finalize（期望 1）"
rm -rf output/v25_integ && cp -r output/v25_smoke output/v25_integ
rm -f output/v25_integ/blocks/ts_stats/block_00001.parquet
$R --stage finalize $SM --out output/v25_integ >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 1)" >> "$LOG"; echo "[E4] EXIT=$rc"; [ "$rc" -ne 1 ] && FAIL=1

note "E5 多余旧文件拒绝（期望 1）"
rm -rf output/v25_integ2 && cp -r output/v25_smoke output/v25_integ2
cp output/v25_integ2/blocks/ts_stats/block_00000.parquet \
   output/v25_integ2/blocks/ts_stats/block_00099.parquet
$R --stage finalize $SM --out output/v25_integ2 >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 1)" >> "$LOG"; echo "[E5] EXIT=$rc"; [ "$rc" -ne 1 ] && FAIL=1

note "E6 ts_stats 截断但全日期仍在（期望 1）"
rm -rf output/v25_trunc && cp -r output/v25_smoke output/v25_trunc
"$PY" - <<'PYEOF' >> "$LOG" 2>&1
import pandas as pd
from pathlib import Path
p = Path("output/v25_trunc/blocks/ts_stats/block_00001.parquet")
df = pd.read_parquet(p)
small = df[df["minute_slot"] < 2].copy()
small.to_parquet(p, index=False)
print(f"ts_stats: {len(df)} -> {len(small)} 行（日期仍全覆盖、slot 仅 0/1）")
PYEOF
$R --stage finalize $SM --out output/v25_trunc >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 1)" >> "$LOG"; echo "[E6] EXIT=$rc"; [ "$rc" -ne 1 ] && FAIL=1

note "E7 stock_beta 重复 sidx（期望 1）"
rm -rf output/v25_dup && cp -r output/v25_smoke output/v25_dup
"$PY" - <<'PYEOF' >> "$LOG" 2>&1
import pandas as pd
from pathlib import Path
p = Path("output/v25_dup/blocks/stock_beta/block_00002.parquet")
df = pd.read_parquet(p)
pd.concat([df, df.head(3)], ignore_index=True).to_parquet(p, index=False)
print("stock_beta 加入 3 行重复 sidx")
PYEOF
$R --stage finalize $SM --out output/v25_dup >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 1)" >> "$LOG"; echo "[E7] EXIT=$rc"; [ "$rc" -ne 1 ] && FAIL=1

note "E8 beta_hist run_id 不匹配（期望 1）"
rm -rf output/v25_bh && cp -r output/v25_smoke output/v25_bh
"$PY" - <<'PYEOF' >> "$LOG" 2>&1
import numpy as np
from pathlib import Path
p = Path("output/v25_bh/blocks/beta_hist/block_00001.npz")
with np.load(p) as z:
    d = {k: z[k] for k in z.files}
d["run_id"] = np.array(["deadbeefcafe"])
np.savez_compressed(p, **d)
print("beta_hist run_id 篡改为 deadbeefcafe")
PYEOF
$R --stage finalize $SM --out output/v25_bh >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 1)" >> "$LOG"; echo "[E8] EXIT=$rc"; [ "$rc" -ne 1 ] && FAIL=1

note "E9 全量运行缺 worker RSS 实测 -> 拒绝（fail-closed，期望 1）"
rm -rf output/v25_rss
$R --stage run $B --allow-full-run --out output/v25_rss >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 1)" >> "$LOG"; echo "[E9 缺实测] EXIT=$rc"; [ "$rc" -ne 1 ] && FAIL=1

note "E10 memtest 实测后同配置放行（期望 0）"
$PY backtest_runner.py --stage memtest --block-days 10 --ic-step-min 5 --workers 2     --limit-stocks 60 --out output/v25_rss >> "$LOG" 2>&1
echo "memtest EXIT=$?" >> "$LOG"
$PY -c "
import json
d=json.load(open('output/v25_rss/state/worker_rss.json'))
print('实测 workers=%d, per_worker=%.0f MB' % (d['workers'], d['per_worker_rss']/1e6))
" >> "$LOG" 2>&1
$R --stage run $B --allow-full-run --resume --out output/v25_rss >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 0)" >> "$LOG"; echo "[E10 已实测] EXIT=$rc"; [ "$rc" -ne 0 ] && FAIL=1

note "E11 worker RSS 与本次 workers 不匹配 -> 拒绝（期望 1）"
rm -rf output/v25_rss2 && cp -r output/v25_rss output/v25_rss2
"$PY" -c "
import json
from pathlib import Path
p = Path('output/v25_rss2/state/worker_rss.json')
d = json.loads(p.read_text(encoding='utf-8')); d['workers'] = 9
p.write_text(json.dumps(d), encoding='utf-8')
print('已把实测 workers 改为 9（本次运行 2）')
" >> "$LOG" 2>&1
$R --stage run $B --allow-full-run --resume --out output/v25_rss2 >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 1)" >> "$LOG"; echo "[E11 workers不符] EXIT=$rc"; [ "$rc" -ne 1 ] && FAIL=1

note "E12 worker RSS 实测过期 -> 拒绝（期望 1）"
rm -rf output/v25_rss3 && cp -r output/v25_rss output/v25_rss3
"$PY" -c "
import os, time
from pathlib import Path
p = Path('output/v25_rss3/state/worker_rss.json')
old = time.time() - 30*86400
os.utime(p, (old, old))
print('已把 worker_rss.json 的 mtime 改为 30 天前')
" >> "$LOG" 2>&1
$R --stage run $B --allow-full-run --resume --out output/v25_rss3 >> "$LOG" 2>&1
rc=$?; echo "EXIT=$rc (期望 1)" >> "$LOG"; echo "[E12 过期] EXIT=$rc"; [ "$rc" -ne 1 ] && FAIL=1

echo "" >> "$LOG"
[ "$FAIL" -eq 0 ] && echo "ALL GUARDS PASS" >> "$LOG" || echo "SOME GUARDS FAILED" >> "$LOG"
echo "OVERALL FAIL=$FAIL"
exit $FAIL
