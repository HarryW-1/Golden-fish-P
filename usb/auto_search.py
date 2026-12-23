"""GF automated search. Independent from the original manual collection entry."""
import argparse
from decimal import Decimal
import json
import time

from collect import scan
import gf_availability as stock
from gf_device import Device, exclusive_phone
from gf_form import CATEGORIES, Form, UNITS, query_text, ranges_for
from gf_output import Run
from gf_numbers import finish_numbers
from gf_plan import DEFAULT_AGE
from ui_probe import ROOT

RANGES = {"age":"车龄","price":"价格","km":"里程","year":"上牌年份","engine":"排量"}
CHOICES = {"color":"车身颜色","interior":"内饰颜色","type":"车辆类型","tag":"热门筛选"}


def parse_args():
    parser=argparse.ArgumentParser(description="GF 中文车型搜索与高级筛选。默认全国，按最新发布排序。")
    parser.add_argument("--city",default="全国",help="车源地区，默认全国")
    parser.add_argument("--query",help="精确车型，例如 宝马5系")
    for arg,k in RANGES.items():
        parser.add_argument("--"+arg,nargs=2,metavar=("下限","上限"),help=k+"（"+UNITS[k]+"）")
    for arg,k in CHOICES.items():
        parser.add_argument("--"+arg,choices=CATEGORIES[k],help=k)
    parser.add_argument("--all-ages",action="store_true",help="不限车龄，未指定车龄或上牌年份时默认 0–7 年")
    parser.add_argument("--preview",action="store_true",help="只搜索并应用条件，不采集")
    parser.add_argument("--limit",type=int,help="采集屏数上限，默认根据匹配数计算")
    args=parser.parse_args()
    raw={k:getattr(args,a) for a,k in RANGES.items() if getattr(args,a)}
    choices={k:getattr(args,a) for a,k in CHOICES.items() if getattr(args,a)}
    if args.limit is not None and args.limit<1:
        parser.error("屏数上限至少为 1")
    interactive=args.query is None
    if interactive:
        if raw or choices:
            parser.error("命令行指定筛选条件时请同时指定 --query")
        print("\n  GF  /  自动搜索\n")
        print("请将手机停在找车首页或搜索结果列表。")
        print(f"将切换到{args.city}、最新发布，替换当前列表筛选。留空跳过可选项。")
        print("采集遇同参数记录会打开普通车源详情核号，再返回。不会点击联系或交易。")
        args.query=query_text(input("\n车型关键词（如 宝马5系）  "))
        print("\n数字用空格分隔，例如 0 5 表示最小 0、最大 5。")
        print("车龄、价格、里程和排量也可以只输入上限，下限自动填 0。")
        print("车龄留空默认 0–7 年，输入「不限」可取消。指定上牌年份时不添加默认车龄。")
        for k in UNITS:
            if k=="上牌年份" and "车龄" in raw:
                continue
            text=input(f"  {k}（{UNITS[k]}）  ").strip()
            if k=="车龄" and text in ("不限","不限车龄","车龄不限"):
                args.all_ages=True
                continue
            if text:
                pair=text.replace("，"," ").replace(","," ").split()
                if k!="上牌年份" and len(pair)==1:
                    pair.insert(0,"0")
                raw[k]=pair
                ranges_for(raw)
        print()
        for k,values in CATEGORIES.items():
            answer=input(f"  {k}（{'、'.join(values)}）  ").strip()
            if answer:
                if answer not in values:
                    raise ValueError(f"{k}不在可选范围")
                choices[k]=answer
    if args.all_ages and "车龄" in raw:
        parser.error("不限车龄与指定车龄不能同时使用")
    if not args.all_ages and not {"车龄","上牌年份"}.intersection(raw):
        raw["车龄"]=DEFAULT_AGE
    if interactive:
        print("\n  "+args.query+"  "+"  ".join(f"{k} {a}–{b}{UNITS[k]}" for k,(a,b) in raw.items()))
        print("  "+"  ".join(f"{k} {v}" for k,v in choices.items()))
        action=input("\nA 搜索并采集    P 仅应用筛选    其他键退出  ").strip().upper()
        if action not in ("A","P"):
            raise SystemExit(0)
        args.preview=action=="P"
    return query_text(args.query),ranges_for(raw),choices,args.preview,args.limit,args.city


def audit(cars,ranges):
    exceptions=[]
    for idx,car in enumerate(cars,1):
        values={"价格":Decimal(str(car.price)), "里程":Decimal(car.km)/10000,
                "上牌年份":Decimal(car.year)}
        for key,value in values.items():
            if key in ranges:
                lo,hi=map(Decimal,ranges[key])
                if not lo<=value<=hi:
                    exceptions.append({"序号":idx,"字段":key,"列表值":str(value)})
    return exceptions


@exclusive_phone
def execute(query,ranges,choices,preview,limit,city="全国"):
    started=time.time_ns()
    start=time.monotonic()
    device=Device(adaptive=True)
    print("即将替换当前列表条件，搜索",query,flush=True)
    with device.reader(True,form=True):
        form=Form(device)
        form.city(city)
        form.expected_city=city
        verified,total=form.apply(query,ranges,choices)
        if total!=0:
            form.sort_by("最新发布")
            verified.append("最新发布")
        plan=dict(kind="search",query=query,ranges=ranges,options=choices,city=form.result_city)
        verified.append(form.result_city)
    elapsed=time.monotonic()-start
    print(f"已完成搜索和条件核对，用时 {elapsed:.2f} 秒")
    if preview:
        return 0
    if total==0:
        device.check()
        print(stock.zero(ROOT/"output"/"runs"/"history.sqlite3",plan,started))
        return 0
    if limit is None:
        limit=max(300,(total or 0)+10)
    run=Run(ROOT/"output"/"runs")
    run.plan,run.expected,run.started=plan,total,started
    print("输出目录",run.directory)
    metadata={"关键词":query,"自定义范围":ranges,"选项":choices,"回读标签":verified,
              "页面显示数量":total,"搜索耗时秒":round(elapsed,2)}
    summary=run.directory/"筛选核对.json"
    def save():
        summary.write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding="utf-8")
    save()
    ok=False
    result="未完成"
    try:
        # Switch back to a separate, read-only session before scrolling.
        with device.reader(True):
            result=scan(device,run,start,limit,verified)
        result+=finish_numbers(device,run)
        ok=not run.rejected
    except KeyboardInterrupt:
        result="用户中断，已保存已读数据"
    except (RuntimeError,OSError) as exc:
        result="未完成，"+str(exc)
    finally:
        count=len(run.items)
        issues=audit(run.items.values(),ranges)
        duration=time.monotonic()-start
        observed=count+run.merged
        metadata.update({"去重记录数":count,"核号前记录数":observed,"同号合并":run.merged,
                         "数量一致":observed==total if total is not None else None,
                         "数值越界":issues,"总耗时秒":round(duration,2)})
        if total is not None and total!=observed:
            result+=f"，数量不一致，页面 {total} 条"
            ok=False
        if issues:
            result+="，发现范围外数据，请查看筛选核对.json"
            ok=False
        message=(f"{result}  共 {count} 条，未解析片段 {len(run.rejected)} 个，"
                 f"待复核 {sum(bool(c.review) for c in run.items.values())} 条，总用时 {duration:.2f} 秒")
        message=run.finish(message)
        save()
        print(message)
    return 0 if ok else 1


if __name__=="__main__":
    try:
        raise SystemExit(execute(*parse_args()))
    except (RuntimeError,OSError,ValueError,KeyboardInterrupt,EOFError) as exc:
        print("已停止",exc)
        raise SystemExit(1)
