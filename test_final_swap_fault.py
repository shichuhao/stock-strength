"""final 目录切换的故障注入测试（P0：证明切换失败时旧 final 仍可用）.

三个阶段：
  1. 正常生成一次 final/，记录每个文件的 SHA256。
  2. 用 --fault-inject final_swap 在「旧目录已移走、新目录未就位」之间抛异常：
     要求退出非 0，且 final/ **仍然存在且内容与阶段 1 完全一致**。
  3. 模拟硬崩溃残留（把 final 改名成 _final_prev，留下 _final_tmp），
     再正常跑 finalize：要求 recover_final 自动恢复，并最终生成完整 final/。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = sys.executable
D = ROOT / "output" / "v25_fault"
BASE = ["--start", "2015-05-04", "--end", "2015-05-15", "--block-days", "10",
        "--limit-stocks", "80", "--workers", "2"]


def run(stage: str, extra=()) -> int:
    r = subprocess.run([PY, str(ROOT / "backtest_runner.py"), "--stage", stage, *BASE,
                        "--out", str(D), *extra],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    tail = [ln for ln in r.stdout.strip().splitlines() if ln.strip()]
    print("   " + (tail[-1] if tail else f"(no stdout) rc={r.returncode}"))
    return r.returncode


def shas(d: Path) -> dict:
    out = {}
    for p in sorted(d.glob("*")):
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for c in iter(lambda: f.read(1 << 20), b""):
                h.update(c)
        out[p.name] = h.hexdigest()[:16]
    return out


def main() -> int:
    if D.exists():
        shutil.rmtree(D)
    ok = True

    print("=== 阶段 1：正常生成 final/ ===")
    if run("all") != 0:
        return 1
    fin = D / "final"
    if not fin.exists():
        print("  ❌ 未生成 final/")
        return 1
    before = shas(fin)
    print(f"   final/ {len(before)} 个文件，SHA256 已记录")

    print("=== 阶段 2：故障注入（旧目录已移走、新目录未就位）===")
    rc = run("finalize", ["--fault-inject", "final_swap"])
    print(f"   finalize exit={rc}（期望非 0）")
    ok &= (rc != 0)
    exists = fin.exists()
    after = shas(fin) if exists else {}
    same = (after == before)
    print(f"  {'✅' if exists else '❌'} final/ 仍然存在")
    print(f"  {'✅' if same else '❌'} final/ 内容与切换前一致"
          + ("" if same else f"（前 {list(before.items())[:3]} / 后 {list(after.items())[:3]}）"))
    ok &= exists and same
    leftover = [p.name for p in (D / "_final_prev", D / "_final_tmp") if p.exists()]
    print(f"   残留目录：{leftover or '无'}")

    print("=== 阶段 3：模拟硬崩溃残留，验证自动恢复 ===")
    prev = D / "_final_prev"
    tmp = D / "_final_tmp"
    tmp.mkdir(exist_ok=True)
    (tmp / "半成品占位.txt").write_text("half", encoding="utf-8")
    if prev.exists():          # Windows: os.replace 不能把目录覆盖到已存在的目录上
        shutil.rmtree(prev)
    # 真正的崩溃残留：final 不见了，旧内容在 _final_prev
    os.replace(fin, prev)
    print(f"   已构造：final/ 不存在，旧结果在 _final_prev/（{len(list(prev.iterdir()))} 项）")
    rc = run("finalize")
    print(f"   finalize exit={rc}（期望 0）")
    ok &= (rc == 0)
    fin2 = D / "final"
    recovered = fin2.exists()
    same2 = recovered and shas(fin2) == before
    print(f"  {'✅' if recovered else '❌'} final/ 已重新生成")
    print(f"  {'✅' if same2 else '❌'} 内容与阶段 1 一致")
    ok &= recovered and same2
    print(f"   _final_prev 是否已清理：{'是' if not prev.exists() else '否'}")

    print(f"\nRESULT: {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1



if __name__ == "__main__":
    raise SystemExit(main())
