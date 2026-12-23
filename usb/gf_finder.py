"""Read-only search over GF snapshots. No phone, network or model required."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import re
import gf_colors
import sqlite3
import time
from statistics import median
import unicodedata

from gf_output import columns
from gf_sightings import card_candidates, timing, follow_time, publication_order
from gf_availability import exists


DB = Path(__file__).resolve().parent / "output/runs/history.sqlite3"
SERIES = {"a6": "奥迪 A6L", "c": "奔驰 C级", "5": "宝马 5系"}
SERIES_RE = {
    "a6": r"(?:奥迪\s*)?a6l?(?![a-z])",
    "c": r"(?:奔驰\s*)?c\s*级",
    "5": r"(?:宝马\s*)?5\s*系",
}
SORTS = ("rank", "price", "km", "year", "time")
LIMITS = {"min_price": "最低价", "max_price": "最高价", "min_km": "最小公里数", "max_km": "最大公里数",
          "min_year": "最早年份", "max_year": "最晚年份"}


def compact(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value).lower())


_SEATS = dict(zip("二三四五六七八九","23456789"))
_RANGE = re.compile(r"续航(?:里程)?\s*(\d+(?:\.\d+)?)\s*(?:公里|千米|km)|(\d+(?:\.\d+)?)\s*(?:公里|千米|km)\s*续航",re.I)


def title_text(value):
    """Normalize equivalent platform spellings without stripping trim suffixes."""
    # Preserve the boundary in e.g. “ET5 75kWh” and “009 六座”.
    text=unicodedata.normalize("NFKC",value).lower()
    text=re.sub(r"[二三四五六七八九](?=座)",lambda m:_SEATS[m[0]],text)
    text=re.sub(r"(?<=\d)\s+(?=\d)","|",text)
    text=compact(text)
    text=re.sub(r"(?<=\d)(?:度电?|千瓦时)","kwh",text)
    text=re.sub(r"(?<=\d)(?:公里|千米)","km",text)
    return (text.replace("dm-i","dmi").replace("插电混动","phev").replace("插混","phev")
            .replace("后轮驱动","后驱").replace("前轮驱动","前驱")
            .replace("全轮驱动","四驱").replace("e-tron","etron"))


def title_contains(title, word, raw=""):
    term=title_text(word)
    if term in {"ev","纯电","纯电动"}:
        # Check EV before removing spaces: "PLUS EV" is distinct from HEV/PHEV.
        return ("纯电" in title or "etron" in title or
                bool(re.search(r"(?<![a-z])(?:bev|ev)(?![a-z])",unicodedata.normalize("NFKC",raw).lower())))
    if term in ("max","pro","ultra"):
        return bool(re.search(re.escape(term)+r"(?!\+)",title))
    if term=="phev":
        return "phev" in title or "dmi" in title or "dmp" in title
    if re.fullmatch(r"\d+(?:\.\d+)?(?:座|km|kwh|tfsi|tsi)",term):
        return bool(re.search(r"(?<![\d.])"+re.escape(term),title))
    return term in title


def describe(record, run, pos, fingerprint, filters):
    family, model_year, variant, trim, engine = columns(record["title"])
    title = unicodedata.normalize("NFKC", record["title"]).lower()
    series = next((k for k, p in SERIES_RE.items() if re.search(p, title)), "")
    # Only title tokens qualify. The number in a price, year or mileage is never a badge.
    badge = re.search(r"(?<![\d.])(\d{2})\s*tfsi\b", record["title"], re.I)
    badge = badge[1] if badge and series == "a6" else ""
    age = re.search(r"(?:^|\s)(?:0-)?(\d+)年(?:以下|以内|内)?(?:\s|$)", filters)
    return dict(id=fingerprint, run=run, row=pos, title=record["title"],
                body=record.get("body",""),interior=record.get("interior",""),
                code=record.get("code",""), candidates=[],
                year=record["year"], model_year=int(model_year or 0), km=record["km"],
                price=record["price"], city=record["city"], time=record.get("timestamp", ""),
                review=record.get("review", ""), tags=record.get("tags", ""),
                family=family, variant=variant, trim=trim, engine=engine, series=series,
                badge=badge, max_age=int(age[1]) if age else None)


def filter_summary(raw):
    """Present only labels intended for display. Raw headers still anchor scans."""
    parts=raw.replace("搜索品牌、车型、发车人", "").split()
    return " · ".join(p for p in parts if p not in {"搜索","筛选","重置","价格"}) or "未记录条件"


def checked_quotes(db):
    """Only verified cards. A different quote or an unlinked number cannot refresh an old price."""
    if not exists(db,"listing_sightings"):
        return {}
    checked={}
    for code,price,stamp in db.execute("""SELECT code,price_yuan,max(checked_utc)
            FROM listing_sightings WHERE card_key IS NOT NULL AND price_yuan IS NOT NULL
            AND checked_utc IS NOT NULL GROUP BY code,price_yuan"""):
        try:
            checked[code,price]=datetime.strptime(stamp,"%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
    return checked


def run_time(run):
    try:
        return datetime.strptime(run,"%Y%m%d_%H%M%S_%f").timestamp()
    except (ValueError,OverflowError,OSError):
        return 0


def freshness(checked,now):
    # Keep this separate from review, which controls ranking and peer comparisons.
    if not checked or checked>now:
        return dict(verified_at="",age_days=None,age_level="unknown",age_note="核实时间待确认")
    age=now-checked
    days=int(age//86400)
    level="old" if age>7*86400 else "notice" if age>3*86400 else "recent"
    note="" if level=="recent" else f"{days} 天前核实"
    if level=="old":
        note=("核实已超过 7 天" if days==7 else note)+"，请复核"
    return dict(verified_at=datetime.fromtimestamp(checked).strftime("%Y-%m-%d %H:%M:%S"),
                age_days=days,age_level=level,age_note=note)


def inventory(path=DB, scope="latest", *, include_headers=False):
    """Union of the newest completed run for each filter, or all completed runs."""
    if scope not in ("latest","history","pending","delisted"):
        raise ValueError("未知数据范围")
    path = Path(path)
    if not path.is_file():
        return [], []
    selected, rows, seen = [], [], set()
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        if not exists(db,"runs") or not exists(db,"observations"):
            return [],[]
        have_headers=include_headers and exists(db,"checkpoints")
        observed=defaultdict(list)
        times=timing(db)
        for key,code in card_candidates(db):
            observed[key].append(code)
        links=defaultdict(list)
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='phone_candidates'").fetchone():
            for run,key,code in db.execute("SELECT run,fingerprint,code FROM phone_candidates ORDER BY checked_at DESC"):
                links[run,key].append(code)
        tracked=exists(db,"gf_stock_links")
        accidents={r[0] for r in db.execute("SELECT stock FROM gf_accidents")} if exists(db,"gf_accidents") else set()
        detail_colors={code:(body,interior) for code,body,interior in db.execute(
            "SELECT code,body,interior FROM gf_detail_colors")} if exists(db,"gf_detail_colors") else {}
        known_colors={sid:(body,interior) for sid,body,interior in db.execute(
            "SELECT stock,body,interior FROM gf_stock_colors")} if exists(db,"gf_stock_colors") else {}
        checks=checked_quotes(db)
        now=time.time()
        batch_times={}
        wanted={"pending":1,"delisted":2}.get(scope)
        revisit=set()
        if tracked and scope!="history":
            revisit={r[0] for r in db.execute("SELECT DISTINCT last_run FROM gf_stock WHERE misses=? OR reopened=1",(wanted or 1,))}
        sql="""SELECT o.position,o.fingerprint,o.payload,NULL,NULL,NULL,NULL,NULL,0,NULL,NULL FROM observations o"""
        if tracked:
            sql="""SELECT o.position,o.fingerprint,o.payload,s.misses,s.first_miss,s.second_miss,s.last_run,s.last_key,s.reopened,s.code,s.id
                   FROM observations o LEFT JOIN gf_stock_links l ON l.run=o.run AND l.fingerprint=o.fingerprint
                   LEFT JOIN gf_stock s ON s.id=l.stock"""
        deltas={}
        national=set()
        verified_full=set()
        if exists(db,"gf_refresh"):
            verified_full={r[0] for r in db.execute("SELECT run FROM gf_refresh WHERE mode='full'")}
            deltas=dict(db.execute("""SELECT g.run,EXISTS(SELECT 1 FROM gf_refresh f
                WHERE f.scope=g.scope AND f.mode='full' AND f.run>g.base)
                FROM gf_refresh g WHERE g.mode='delta'"""))
        runs = db.execute("""SELECT run,filters,status FROM runs WHERE status LIKE '已到底%'
          OR status LIKE '增量完成%' ORDER BY run DESC""")
        cutoff=time.strftime("%Y%m%d_%H%M%S",time.localtime(now-86400))
        for run, filters, status in runs:
            inc=status.startswith("增量完成")
            if inc and scope=="latest" and run not in deltas and run<cutoff:
                continue
            # A repeat search sorted by publish time covers the same list as default order.
            group=filters.replace(" 最新发布 "," 排序 ",1)
            # A verified national scan supersedes older regional snapshots of
            # exactly the same filters. Never infer a delisting from this view.
            region,_,conditions=group.partition(" ")
            if inc and run in deltas:
                conditions=conditions.replace(" 新到 重置"," 重置")
            older=scope=="latest" and (conditions in national or
                   (bool(deltas.get(run)) if inc else group in seen))
            if region=="全国" and run in verified_full and " 最新发布 " in filters:
                national.add(conditions)
            if (older or wanted) and run not in revisit:
                continue
            if not inc:
                seen.add(group)
            warning = "数量不一致" in status or bool(re.search(r"未解析片段 [1-9]|范围外数据", status))
            selected.append(dict(run=run, filters=filter_summary(filters), warning=warning,incremental=inc))
            if include_headers:
                saved=db.execute("SELECT filters FROM checkpoints WHERE run=?",(run,)).fetchone() if have_headers else None
                selected[-1].update(model_delta=run in deltas,header=json.loads(saved[0]) if saved else filters.split(),
                                    raw_filters=filters,older=older,
                                    uncertain=bool(re.search(r"缺年款待复核 [1-9]|续采|未核实|不确定项",status)))
            for pos,key,payload,misses,first,second,last,latest_key,reopened,stock_code,stock_id in db.execute(
                    sql+" WHERE o.run=? ORDER BY o.position",(run,)):
                misses=misses or 0
                if wanted and (misses!=wanted or last!=run or latest_key!=key):
                    continue
                if scope=="latest" and (misses==2 or (older and (not (misses==1 or reopened) or last!=run))
                        or (latest_key and key!=latest_key)):
                    continue
                item=describe(json.loads(payload), run, pos, key, filters)
                if stock_id in known_colors:
                    body,interior=known_colors[stock_id]
                    item["body"]=item["body"] or body
                    item["interior"]=item["interior"] or interior
                if (item["code"] or stock_code) in detail_colors:
                    body,interior=detail_colors[item["code"] or stock_code]
                    item["body"]=body or item["body"]
                    item["interior"]=interior or item["interior"]
                item["accident"]=stock_id in accidents
                label=["有采集记录","首次缺失 · 待核","连续两次缺失 · 推定下架"][misses]
                if reopened:
                    label="已在手机重新核实"
                stale=bool(latest_key and key!=latest_key)
                # A miss, publication time or later price must never make data look newer.
                batch=last if last and not stale else run
                if batch not in batch_times:
                    batch_times[batch]=run_time(batch)
                price=int(Decimal(str(item["price"]))*10000)
                detail=checks.get((item["code"] or stock_code,price),0) if not stale else 0
                item.update(freshness(max(batch_times[batch],detail),now))
                item.update(misses=misses,availability=label,first_miss=first,second_miss=second,stale=stale)
                if misses or stale:
                    item["review"]="；".join(filter(None,[label if misses else "", "已有更新记录" if stale else "",item["review"]]))
                if not item["code"]:
                    item["candidates"]=list(dict.fromkeys(links.get((run,key),[])+observed.get(key,[])))
                _,effective=follow_time(times,item["code"],item["candidates"],item["time"])
                if effective!=item["time"] and publication_order(filters):
                    item["updated_at"]=effective
                elif effective!=item["time"]:
                    item["published_at"]=item["time"]
                    item["time"]=effective
                rows.append(item)
    return rows, selected


def number(name, value):
    if not re.fullmatch(r"\d{1,7}(?:\.\d{1,4})?", str(value)):
        raise ValueError(f"{LIMITS[name]}格式不正确")
    n = Decimal(str(value))
    if name.endswith("year") and not (1900 <= n <= 2100):
        raise ValueError("年份请写四位数")
    if not name.endswith("price") and n != int(n):
        raise ValueError(f"{LIMITS[name]}需要整数")
    return float(n) if name.endswith("price") else int(n)


def parse(q, cities, params):
    if len(q) > 120:
        raise ValueError("请将需求缩短到 120 字以内")
    text = unicodedata.normalize("NFKC", q).lower().strip()
    text,colors=gf_colors.extract(text)
    text = re.sub(r"[,，、。!！?？]", " ", text)
    if re.search(r"不要|排除|除了|不含|或者|以上|至少|起步|大于|左右|附近|[<>]", text):
        raise ValueError("暂不支持排除、近似或多选条件。请用下方筛选栏设置范围。")
    text=text.replace("全国"," ")
    filters, terms = gf_colors.fields(colors), []

    def put(key, val):
        if key in filters and filters[key] != val:
            raise ValueError("条件有冲突，请只保留一个取值")
        filters[key] = val
        return " "

    def limit(key, val):
        val = number(key, val)
        if key in filters:
            val = (min if key.startswith("max") else max)(filters[key], val)
        filters[key] = val
        return " "

    for k, pattern in SERIES_RE.items():
        text = re.sub(pattern, lambda _: put("series", k), text)
    # A battery range printed in the trim is not an odometer reading.
    def range_term(m):
        terms.append((m[1] or m[2])+"km")
        return " "
    text=_RANGE.sub(range_term,text)
    # Remove unit-bearing amounts before interpreting standalone Audi badges.
    n = r"(\d+(?:\.\d+)?)"
    suffix = r"(?:以内|以下|之内|内)?"
    # Consume the entire odometer interval before matching w as a price unit.
    # When only the right side has a unit, it applies to both endpoints.
    sep = r"\s*(?:到|至|[-~–—－])\s*"
    km = r"(?:公里|千米|km)"
    start = r"(?<![\d.])"+n
    def distance(value,unit):
        return format(Decimal(value)*(10000 if unit.strip().startswith(("万","w")) else 1),"f")
    def mileage_range(m):
        return (limit("min_km",distance(m[1],m[2] or m[4]))+
                limit("max_km",distance(m[3],m[4])))
    text = re.sub(start+r"\s*((?:万|w)(?:\s*"+km+r")?|"+km+r")?"+sep+
                  n+r"\s*([万w]?\s*"+km+r")"+suffix, mileage_range,text)
    text = re.sub(start+r"\s*([万w]?\s*"+km+r")"+suffix,
                  lambda m:limit("max_km",distance(m[1],m[2])),text)
    price_unit=r"[万w](?!\s*(?:公里|千米|km|kwh))元?"
    text = re.sub(start+r"\s*(?:"+price_unit+r")?"+sep+n+r"\s*"+price_unit+suffix,
                  lambda m: limit("min_price", m[1])+limit("max_price", m[2]), text)
    text = re.sub(start+r"\s*"+price_unit+suffix,lambda m:limit("max_price", m[1]),text)
    text = re.sub(r"预算\s*"+n+suffix, lambda m: limit("max_price", m[1]), text)
    text = re.sub(r"(20\d{2})\s*(?:年\s*)?款", lambda m: put("model_year", int(m[1])), text)
    text = re.sub(r"(?:首次)?(?:上牌年份|上牌时间|上牌|登记年份|注册年份)\s*[:：]?\s*(20\d{2})\s*年?"
                  r"|(20\d{2})\s*年\s*(?:首次)?(?:上牌|登记|注册)?",
                  lambda m:put("year",int(m[1] or m[2])),text)
    text = re.sub(r"自动(?:挡|档)?(?=\s*(?:两驱|前驱|后驱|四驱|2wd|4wd)|\s|$)",
                  lambda _:put("transmission","自动"),text)
    ages = {"一":1, "两":2, "二":2, "三":3, "四":4, "五":5}
    text = re.sub(r"(?:车龄)?([一两二三四五]|\d{1,2})年(?:车龄)?(?:以内|以下|内)",
                  lambda m: put("age", ages[m[1]] if m[1] in ages else int(m[1])), text)
    if filters.get("series") == "a6":
        text = re.sub(r"(?<![\d.])(40|45|50|55)(?:\s*tfsi)?(?![\d.])",
                      lambda m: put("badge", m[1]), text)
    text = re.sub(r"四驱|quattro|xdrive|4matic", lambda m: put("drive", m[0]), text)
    text = re.sub(r"纯电|e[\s-]?tron", lambda _: put("electric", True), text)
    for city in sorted(cities, key=len, reverse=True):
        if city and city in text:
            text = text.replace(city, put("city", city))
    text = re.sub(r"不超过|不高于|帮我|给我|我要|我想|想要|想买|推荐|找找|找|看看|看下|来一台|一辆|一台|"
                  r"全部|所有|车源|预算|价格|里程|公里数|以内|以下|的", " ", text)
    text = re.sub(r"([c])\s+(\d{3})\s*l?", r"\1\2", text)
    terms.extend(text.split())
    if terms:
        filters["terms"] = terms
    for key, value in params.items():
        if value is None or value == "":
            continue
        if key in LIMITS:
            limit(key, value)
        elif key in ("body","interior"):
            if (key,value)!=("body",gf_colors.BOTH) and value not in gf_colors.OPTIONS["车身颜色" if key=="body" else "内饰颜色"]:
                raise ValueError("请选择支持的外观或内饰颜色")
            put(key,value)
        elif key == "city":
            put("city", str(value))
        elif key == "series" and value in SERIES:
            put("series", value)
        elif key == "badge" and str(value) in ("40","45","50","55"):
            put("series", "a6")
            put("badge", str(value))
        else:
            raise ValueError("存在不支持的筛选参数")
    for kind in ("year", "price", "km"):
        if filters.get("min_"+kind, 0) > filters.get("max_"+kind, float("inf")):
            raise ValueError("筛选下限大于上限")
    return filters


def transmission(title):
    """Use explicit drivetrain labels only. A power badge alone proves no gearbox."""
    if re.search(r"手动|(?<![a-z])(?:\d+)?mt(?![a-z])",title,re.I):
        return "手动"
    if re.search(r"自动(?:挡|档|变速|(?=\s|两驱|四驱|前驱|后驱|$))|手自一体|双离合|无级变速|"
                 r"(?<![a-z])(?:\d+)?(?:at|dsg|dct|cvt)(?![a-z])",title,re.I):
        return "自动"
    return ""


def matches(row, f):
    for key in ("series", "badge", "city", "year", "model_year", "body", "interior"):
        if key in f and not gf_colors.matches(row,key,f[key]):
            return False
    for key in LIMITS:
        if key in f:
            bound, field = key.split("_")
            if bound == "max" and row[field] > f[key] or bound == "min" and row[field] < f[key]:
                return False
    if "age" in f and (row["max_age"] is None or row["max_age"] > f["age"]):
        return False
    if "transmission" in f and transmission(row["title"])=="手动":
        return False
    title = title_text(row["title"])
    if f.get("electric") and not title_contains(title,"纯电",row["title"]):
        return False
    if "drive" in f:
        drives = ("quattro","xdrive","4matic","四驱","awd") if f["drive"] == "四驱" else (f["drive"],)
        if not any(t in title for t in drives):
            return False
    return (all(title_contains(title,word,row["title"]) for word in f.get("terms", [])) and
            not any(title_contains(title,word,row["title"]) for word in f.get("exclude_terms", [])))


def peer_key(r):
    # Avoid comparing e-tron, unbadged engines and different badges as one pool.
    return r["family"], r["badge"] or r["variant"] or r["engine"] or r["title"]


def rank(rows):
    """Midrank percentiles within each model, lower is better. Keep flagged rows visible."""
    groups = defaultdict(list)
    for r in rows:
        groups[peer_key(r)].append(r)
    for pool in groups.values():
        good = [r for r in pool if not r["review"] and not r.get("accident")]
        fields = [("price", .60), ("km", .25), ("model_year", -.15)]
        metrics = {k:sorted(r[k] for r in good) for k, _ in fields}
        mid = median(metrics["price"]) if len(good) >= 3 else None
        for r in pool:
            if r.get("accident"):
                r.update(peers=0,median=None,saving=None,caution="",score=None)
                continue
            cost = 0
            for k, weight in fields:
                ordered = metrics[k]
                pct = (bisect_left(ordered,r[k])+bisect_right(ordered,r[k]))/(2*max(1,len(good)))
                cost += abs(weight)*(pct if weight>0 else 1-pct)
            delta = round(mid-r["price"], 4) if mid is not None else None
            r.update(peers=len(good), median=mid, saving=delta,
                     caution="标价低于同组中位价 20% 以上，请核实" if mid and r["price"] < mid*.8 else "",
                     score=round(100*(1-cost), 3) if not r["review"] else None)
    rows.sort(key=lambda r: (r["score"] is None, -(r["score"] or 0), r["price"], r["km"], r["id"]))
    return [r for r in rows if r["score"] is not None][:3]


def search(q="", *, path=DB, scope="latest", sort="rank", **params):
    if sort not in SORTS:
        raise ValueError("未知排序方式")
    data, runs = inventory(path, scope)
    cities = sorted({r["city"] for r in data if r["city"]})
    filters = parse(q, cities, params)
    return select(data, runs, cities, filters, sort)


def select(data, runs, cities, filters, sort="rank"):
    """The same Python engine applies validated local or AI criteria."""
    if sort not in SORTS:
        raise ValueError("未知排序方式")
    unique = {}
    found = {}
    for r in data:
        unique.setdefault(r["id"], r)
        if matches(r, filters):
            if "transmission" in filters and not transmission(r["title"]):
                r=dict(r,review="；".join(filter(None,[r.get("review"),"标题未注明变速箱，自动挡待核"])))
            found.setdefault(r["id"], r)
    rows = list(found.values())
    picks = rank(rows)
    priority = filters.get("priority", "rank")
    if priority != "rank":
        keys = {"km":"km", "price":"price", "year":"model_year"}
        eligible = [r for r in rows if r["score"] is not None]
        eligible.sort(key=lambda r:r[keys[priority]], reverse=priority=="year")
        picks = eligible[:3]
        rows = eligible + [r for r in rows if r["score"] is None]
    if sort != "rank":
        rows.sort(key=lambda r:r[sort], reverse=sort in ("year","time"))
    family = filters.get("series")
    counts = {s:sum(r["series"]==s for r in unique.values()) for s in SERIES}
    prices = [r["price"] for r in rows if not r.get("misses") and not r.get("stale") and not r.get("accident")]
    return dict(filters=filters, total=len(rows), inventory=len(unique), runs=runs,
                series_counts=counts, series_name=SERIES.get(family), cities=cities,
                review=sum(bool(r["review"]) for r in rows),
                median=median(prices) if prices else None,
                recommendations=[r["id"] for r in picks], rows=rows)
