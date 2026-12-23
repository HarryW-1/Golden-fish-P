"""Read-only collection previews against the same inventory and ranking as the finder."""
from collections import Counter
from datetime import date
from decimal import Decimal
import re
import gf_colors

from gf_cards import YEAR
from gf_finder import DB, compact, inventory, parse, select
from gf_form import UNITS
from gf_plan import extract_year, validate, year_label


def describe_plan(p):
    ranges=[f"{k} {lo}–{hi}{UNITS[k]}" for k,(lo,hi) in p["ranges"].items()]
    return " · ".join([p["city"] or "本地不限城市",p["query"],
                      *([year_label(p["model_year"])] if "model_year" in p else []),
                      *ranges,*[k+" "+v for k,v in p["options"].items()]])


def source_info(run):
    header=run["header"]
    source=dict(city=header[0] if header else "",query="",ranges={},chips=set(),colors={},
                eligible=False,year=run["run"][:4])
    if (run["incremental"] and not run.get("model_delta")) or "筛选" not in header or "重置" not in header:
        return source
    chips=header[header.index("筛选")+1:header.index("重置")]
    if not chips or ("新到" in chips and not run.get("model_delta")):
        source["mixed"]=True
        return source
    source["query"]=compact(chips[0])
    source["eligible"]=not (run["incremental"] or run["warning"] or run["older"] or run["uncertain"])
    tail=run["raw_filters"].rpartition("重置")[2].strip()
    if tail:
        try:
            rest,bounds=extract_year(tail.replace("–","-"))
            if rest or not bounds:
                source["eligible"]=False
            else:
                source["ranges"]["年款"]=(bounds[0] or 1900,bounds[1] or 2100)
        except ValueError:
            source["eligible"]=False
    for label in chips[1:]:
        if label=="新到" and run.get("model_delta"):
            continue
        key,sep,value=label.partition("=")
        if sep and key in gf_colors.OPTIONS and value in gf_colors.OPTIONS[key]:
            source["colors"][key]=value
            continue
        label=compact(label)
        m=re.fullmatch(r"(?:(\d+(?:\.\d+)?)[-~至–])?(\d+(?:\.\d+)?)(万公里|万元?|年|t/l|t|l)(以下|以内)?",label)
        if not m or not (m[1] or m[4]):
            source["chips"].add(label)
            continue
        lo,hi=Decimal(m[1] or 0),Decimal(m[2])
        unit=m[3]
        kind=("里程" if unit=="万公里" else "价格" if unit.startswith("万") else
              ("上牌年份" if hi>=1900 else "车龄") if unit=="年" else "排量")
        source["ranges"][kind]=(lo,hi)
    return source


def inside(inner,outer):
    return outer[0]<=inner[0] and inner[1]<=outer[1]


def covers(source,p,bounds):
    if (not source["eligible"] or source["query"]!=compact(p["query"]) or
            not p["city"] or source["city"] not in ("全国",p["city"]) or source["chips"]):
        return False
    if source["colors"]!=p["options"]:
        return False
    if "车龄" in bounds and source["year"]!=str(date.today().year):
        return False
    return all(k in bounds and inside(bounds[k],limits) for k,limits in source["ranges"].items())


def is_model(row,source,query):
    if source["query"]:
        return query==source["query"]
    # National arrivals don't have a model chip. Require a whole model token.
    title=YEAR.sub(" ",row["title"]).strip().split()
    return any(compact("".join(title[:i]))==query for i in range(1,min(4,len(title))+1))


def match(row,source,p,bounds):
    if source.get("mixed") or not is_model(row,source,compact(p["query"])):
        return False
    if p["city"] and p["city"]!="全国" and p["city"]!=row["city"]:
        return False
    if any(not gf_colors.matches(row,k,v) for k,v in gf_colors.fields(p["options"]).items()):
        return False
    for kind,limits in bounds.items():
        if kind=="车龄":
            # Use the actual phone filter when it proves the requested range.
            actual=source["ranges"].get(kind)
            if actual and source["year"]==str(date.today().year) and inside(actual,limits):
                continue
            age=date.today().year-row["year"]
            if not inside((max(0,age-1),age),limits) or age>=limits[1] or age<0:
                return False
        elif kind=="排量":
            actual=source["ranges"].get(kind)
            if actual and inside(actual,limits):
                continue
            m=re.fullmatch(r"(\d+(?:\.\d+)?)[TL]",row["engine"],re.I)
            if not m or not limits[0]<=Decimal(m[1])<=limits[1]:
                return False
        else:
            v={"价格":Decimal(str(row["price"])),"里程":Decimal(row["km"])/10000,
               "上牌年份":row["year"],"年款":row["model_year"]}[kind]
            if not limits[0]<=v<=limits[1]:
                return False
    return True


def reuse(plan,*,path=DB,sort="rank",q="",**params):
    p=validate(plan)
    if p["kind"]!="search":
        raise ValueError("全国新到需要实时采集")
    bounds={k:tuple(map(Decimal,v)) for k,v in p["ranges"].items()}
    if "model_year" in p:
        lo,hi=p["model_year"]
        bounds["年款"]=(lo or 1900,hi or 2100)
    rows,runs=inventory(path,include_headers=True)
    sources={r["run"]:source_info(r) for r in runs}
    # Legacy cards have no reliable body/interior colour or vehicle category.
    # Never silently drop a condition that cannot be verified.
    blocked=bool(p["options"].keys()-gf_colors.OPTIONS.keys())
    parts=gf_colors.split(p)
    coverage=[next((r for r in runs if not blocked and covers(sources[r["run"]],part,bounds)),None)
              for part in parts]
    covering=min(coverage,key=lambda r:r["run"]) if all(coverage) else None
    candidates=[] if blocked else [r for r in rows if match(r,sources[r["run"]],p,bounds)]
    used={r["run"] for r in candidates}
    evidence=[{k:r[k] for k in ("run","filters","warning","incremental")}
              for r in runs if r["run"] in used or r in coverage]
    cities=sorted({r["city"] for r in candidates if r["city"]})
    result=select(candidates,evidence,cities,parse(q,cities,params),sort)
    levels=Counter(r["age_level"] for r in result["rows"])
    if blocked:
        notice="本地无法可靠核实"+"、".join(p["options"])+"，请用手机按原条件采集。"
    elif not p["city"]:
        notice="未指定城市，本地列出各地匹配记录。手机采集默认全国。"
    elif not covering:
        notice="没有覆盖全部条件的批次，仅列出库内可核实的记录。"
    else:
        notice="已有同范围或更广的历史批次，实际在售情况可能变化。"
    if not blocked and not candidates:
        notice+=" 库内无匹配，不能据此判断平台无车。"
    result["reuse"]=dict(label=describe_plan(p),covered=bool(covering),notice=notice,
        source=" + ".join(r["filters"] for r in coverage) if covering else "",batch=covering["run"] if covering else "",
        latest=max((r["verified_at"] for r in result["rows"]),default=""),
        total=result["total"],recent=levels["recent"],old=levels["old"],review=result["review"])
    return result
