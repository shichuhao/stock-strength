"""iFinD PIT 探测脚本（凭据到位后运行）。

两条通道：
A) QuantAPI（iFinDPy，需订阅）：THS_BD 取 ths_np_atoopc_pit_stock / 变更日期
B) MCP 技能（ifind-finance-data）：自然语言 query，验证是否透出 PIT

输出版本对比：公告前一日 / 公告当日 / 公告后一日 + 更正日前后。
不做任何数据改写，不写库。
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

OUT = Path(__file__).resolve().parent / "output" / "c_pit"
OUT.mkdir(parents=True, exist_ok=True)

# 目标准确值（自建管道已核验）
TRUTH = {("002288", "2013"): 46079587.57, ("002288", "2014"): 6800912.83,
         ("601699", "2015"): 103019497.45}
PROBES = [
    {"code": "600519", "year": "2023"},
    {"code": "600005", "year": "2014"},
    {"code": "000892", "year": "2020"},
    {"code": "002288", "year": "2013"},
    {"code": "601699", "year": "2015"},
]


def try_quantapi():
    try:
        from iFinDPy import THS_BD, THS_iFinDLogin  # noqa: F401
        return "quantapi"
    except Exception:
        return None


def try_mcp():
    cfg = Path.home() / ".workbuddy/skills/ifind-finance-data/config/mcp_config.json"
    if not cfg.exists():
        return None
    tok = json.loads(cfg.read_text(encoding="utf-8")).get("auth_token") or ""
    return "mcp" if tok else None


def main() -> int:
    mode = try_quantapi() or try_mcp()
    print("通道:", mode or "无可用通道")
    if mode is None:
        print("""
无法执行：
  - 未安装 iFinDPy（QuantAPI 需单独订阅）
  - MCP 技能未配置有效 auth_token
请见 research/C_PIT_IFIND_PROBE_PLAN.md 的"需要 Shi 做的两件事"。""")
        (OUT / "ifind_pit_probe_status.json").write_text(
            json.dumps({"channel": None, "reason": "no_quantapi_no_token"},
                       ensure_ascii=False, indent=2), encoding="utf-8")
        return 1

    if mode == "mcp":
        # 通过技能脚本探测一次，验证密钥与 PIT 能力
        skill = Path.home() / ".workbuddy/skills/ifind-finance-data"
        js = skill / "scripts" / "call-node.js"
        probe = ("require('./scripts/call-node.js')"
                 ".listTools('stock').then(r=>console.log(JSON.stringify(r).slice(0,800)))"
                 ".catch(e=>{console.log('ERR',String(e).slice(0,200));process.exit(1)})")
        try:
            r = subprocess.run(["node", "-e", probe], cwd=str(skill),
                               capture_output=True, text=True, timeout=60,
                               encoding="utf-8", errors="replace")
            print("MCP 返回:", (r.stdout or r.stderr)[:500])
        except Exception as e:
            print("MCP 调用失败:", str(e)[:200])
        print("\n注意：MCP 通道即使可用，也不代表支持 ths_np_atoopc_pit_stock，"
              "需在工具清单中确认 PIT 指标。")
        return 0

    # QuantAPI 分支（凭据与订阅就绪后才可达）
    from iFinDPy import THS_BD, THS_iFinDLogin
    user, pwd = os.environ.get("IFIND_USER"), os.environ.get("IFIND_PWD")
    if not user or not pwd:
        print("缺少 IFIND_USER / IFIND_PWD 环境变量（不要在聊天中提供）")
        return 2
    THS_iFinDLogin(user, pwd)
    rows = []
    for p in PROBES:
        r = THS_BD(p["code"], "ths_np_atoopc_pit_stock", p["year"])
        rows.append({"code": p["code"], "year": p["year"],
                     "raw": str(r)[:200],
                     "truth": TRUTH.get((p["code"], p["year"]))})
    json.dump(rows, open(OUT / "ifind_pit_probe.json", "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
