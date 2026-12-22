"""Opt-in live end-to-end comparison. Uses the same code path as the website."""
import argparse
import json
import sqlite3
from pathlib import Path
from datetime import datetime

from gf_cloud import ai_search, AIError, MODES, models
from gf_finder import DB, search

QUESTION = "我要55的A6，预算三十万以内，最多跑三万公里，想先看里程少的。"


def main():
    parser=argparse.ArgumentParser(description="手动模型最多两次，指定 auto 时最多四次请求")
    parser.add_argument("--model",choices=tuple(MODES),action="append")
    parser.add_argument("--live",action="store_true",help="允许发送请求到已配置的官方服务")
    args=parser.parse_args()
    reference=search(series="a6",badge="55",max_price=30,max_km=30000)
    expected={r["id"] for r in reference["rows"]}
    print(QUESTION)
    print("本地基准匹配",len(expected),"条")
    if not expected:
        print("没有符合测试条件的车源，不发起请求。")
        return 1
    summary={"question":QUESTION,"expected":len(expected),"results":[]}
    for cfg in models():
        model=cfg["id"]
        if model=="auto" and not args.model:
            continue
        if args.model and model not in args.model:
            continue
        print(cfg["name"],end="  ",flush=True)
        item=dict(model=cfg["model"],passed=False)
        summary["results"].append(item)
        if not cfg["ready"] or not args.live:
            item["status"]="未配置密钥，跳过" if not cfg["ready"] else "密钥已配置，添加 --live 可实测"
        else:
            try:
                result=ai_search(model,QUESTION)
                rows={r["id"]:r for r in result["rows"]}
                picks=[rows[k] for k in result["recommendations"]]
                wanted=sorted(r["km"] for r in reference["rows"] if not r["review"])[:3]
                ok=(set(rows)==expected and result["filters"].get("priority")=="km" and
                    [r["km"] for r in picks]==wanted and bool(picks) and all(r.get("ai_reason") for r in picks))
                item.update(passed=ok,status="通过" if ok else "待核对",filters=result["filters"],
                            stats=result["ai"],matched=len(rows),picks=[{k:r.get(k) for k in
                            ("run","row","price","km","ai_reason")} for r in picks])
            except (AIError,ValueError) as exc:
                item["status"]=str(exc)
        print(json.dumps(item,ensure_ascii=False))
    if args.live and any(c["ready"] and (not args.model or c["id"] in args.model) for c in models()):
        out=DB.parent.parent/"ai-check"
        out.mkdir(parents=True,exist_ok=True)
        path=out/(datetime.now().strftime("%Y%m%d_%H%M%S_%f")+".json")
        path.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
        print("已保存本机报告",path)
    return int(args.live and not all(t["passed"] for t in summary["results"]))


if __name__=="__main__":
    try:
        raise SystemExit(main())
    except (sqlite3.Error,OSError) as exc:
        raise SystemExit("请检查本地采集数据库和写入权限。") from exc
