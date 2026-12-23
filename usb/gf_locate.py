"""Look up one existing GF row on the phone. No seller actions."""
from contextlib import closing
from decimal import Decimal
import json
import re
import secrets
import sqlite3
import time

from gf_cards import parse_card, parse_page, overlap, YEAR, SORT_NAMES, STAMP
from gf_device import Device, exclusive_phone
from gf_finder import DB, describe, SERIES, compact
from gf_form import Form, ranges_for, query_text, COUNT
from gf_identity import signature, fits, open_card, back, reverse_visit
from gf_sightings import card_candidates, timing, follow_time, connect, publication_order
from dataclasses import replace
from listings import Listing
from ui_probe import hierarchy
from gf_availability import locate_miss


class VerifiedAbsent(RuntimeError):
    """A completed phone search, not a network, navigation or parsing failure."""


def lookup(args,path=DB,*,with_sort=False):
    if (not isinstance(args,dict) or not {"run","id"}<=args.keys()<={"run","id","code","confirm"}
            or not all(isinstance(x,str) for x in args.values())
            or not re.fullmatch(r"\d{8}_\d{6}_\d{6}",args["run"])
            or not re.fullmatch("[a-f0-9]{64}",args["id"])
            or ("confirm" in args and not re.fullmatch("[a-f0-9]{32}",args["confirm"]))
            or ("code" in args and not re.fullmatch("[0-9]{5,12}",args["code"]))):
        raise ValueError("仅支持按已有采集记录定位")
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        row=db.execute("""SELECT o.payload,r.filters FROM observations o JOIN runs r ON r.run=o.run
            WHERE o.run=? AND o.fingerprint=? AND (r.status LIKE '已到底%' OR r.status LIKE '增量完成%')""",
            (args["run"],args["id"])).fetchone()
        if not row:
            raise ValueError("找不到已完成的采集记录")
        record=json.loads(row[0])
        car=Listing(**record)
        code=args.get("code",car.code)
        if code and code!=car.code:
            linked=(db.execute("SELECT 1 FROM sqlite_master WHERE name='phone_candidates'").fetchone()
                    and db.execute("SELECT 1 FROM phone_candidates WHERE run=? AND fingerprint=? AND code=?",
                        (args["run"],args["id"],code)).fetchone())
            if car.code or (not linked and (args["id"],code) not in card_candidates(db)):
                raise ValueError("编号不属于此条记录的手机候选")
        if with_sort:
            ids=[v for k,v in card_candidates(db) if k==args["id"]]
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='phone_candidates'").fetchone():
                ids.extend(v for v, in db.execute("SELECT code FROM phone_candidates WHERE run=? AND fingerprint=?",
                                                 (args["run"],args["id"])))
            code,stamp=follow_time(timing(db),code,ids,car.timestamp)
            if not publication_order(row[1]):
                car=replace(car,timestamp=stamp)
    desc=describe(record,args["run"],0,args["id"],row[1])
    # Prefer the original model chip, including models outside the built-in series.
    chips=row[1].partition("筛选 ")[2].split()
    chip=chips[0] if chips and re.search(r"[a-zA-Z\u3400-\u9fff]",chips[0]) else ""
    family=SERIES.get(desc["series"]) or desc["family"]
    query=chip if chip and compact(chip) in compact(YEAR.sub("",car.title)) else family.replace(" ","")
    if not query or not YEAR.search(car.title):
        raise ValueError("原记录缺少可核实的车型或年款")
    found=car,query_text(query),code
    if with_sort:
        order="最新发布" if publication_order(row[1]) else next((t for t in row[1].split() if t in SORT_NAMES),None)
        if not order:
            raise ValueError("原采集排序不明，无法核对列表时间")
        return *found,order
    return found


def mileage(km):
    center=Decimal(km)/10000
    lo=max(0,int(center*100)-1)
    hi=int(center*100)+2 if km%100 else int(center*100)+1
    return ranges_for({"里程":(Decimal(lo)/100,Decimal(hi)/100)})


def similar(a,b):
    return signature(a)[:4] == signature(b)[:4]


def comparison(target,c):
    old,live=Decimal(str(target.price)),Decimal(str(c.price))
    delta=int((live-old)*10000)
    change=("可能降价" if delta<0 else "可能涨价")+f" {abs(delta):,} 元" if delta else "价格未变"
    return dict(price=c.price,old_price=target.price,delta_yuan=delta,time=c.timestamp,
                old_time=target.timestamp,summary=f"原价 {old:f} 万元，现价 {live:f} 万元，{change}。")


def success(code,c,expected,target):
    known=bool(expected and expected==code)
    if known:
        message="车源编号一致，已停在手机详情页。"
    elif expected:
        message="与原编号不同，可能是重新发布或另一条车源，已打开候选详情。"
    else:
        message="旧记录没有编号，已打开候选详情，请人工核实。"
    return dict(status="matched" if known else "candidate",code=code,
                message=message,**comparison(target,c))


def try_known(device,page,target,code):
    for i,c in enumerate(page.cars):
        if (similar(c,target) and target.timestamp and c.timestamp==target.timestamp
                and fits(page,i) and (page.other_start is None or i<page.other_start)):
            actual=open_card(device,page,i)
            if actual==code:
                return success(actual,c,code,target)
            page=back(device,page,i,actual)
    return None


def covered(fragment,cars):
    # A split title can leave just the mileage, time, price and city at an
    # edge. Only disregard this fragment if all fields match a complete row.
    try:
        partial=parse_card(fragment,["边缘遮挡"])
    except ValueError:
        return False
    return partial.title=="边缘遮挡" and any(
        signature(c)[1:]==signature(partial)[1:] and c.timestamp==partial.timestamp for c in cars)


def walk(device,target,code,verified,total,limit=60,*,approved=None):
    page=device.read()
    if any(label not in page.filters for label in verified):
        raise RuntimeError("城市、排序、车型或里程筛选已变化")
    cars=[]
    fragments=set()
    common=0
    for num in range(limit):
        fragments.update(page.rejected)
        if code and approved is None:
            hit=try_known(device,page,target,code)
            if hit:
                return hit
        cars.extend(page.cars[common:])
        if page.other_start is not None or page.bottom:
            break
        device.swipe(page)
        new=device.read()
        common=overlap(page.keys,new.keys)
        if not common:
            raise RuntimeError("候选列表出现跳屏，已停止")
        page=new
    else:
        raise RuntimeError("已达定位屏数上限，未完整核实")
    if page.other_start is None and total is not None and total!=len(cars):
        raise RuntimeError(f"候选数量变化，平台 {total} 条，读取 {len(cars)} 条，未确认")
    if any(not covered(fragment,cars) for fragment in fragments):
        raise RuntimeError("候选列表有无法识别的车源，请人工核对")
    end=len(cars) if page.other_start is None else len(cars)-len(page.cars)+page.other_start
    matches=[i for i,c in enumerate(cars[:end]) if similar(c,target)]
    if not matches:
        if (approved is None and total is not None and total==end and not fragments
                and not any(signature(c)[:2]==signature(target)[:2] and c.city==target.city
                            for c in cars[:end])):
            raise VerifiedAbsent("已核对城市、车型和里程，完整列表中未找到目标车源")
        raise RuntimeError("当前范围未找到同配置、年份、城市和里程的车源，不能据此判断已下架")
    if not STAMP.fullmatch(target.timestamp):
        raise RuntimeError("原列表时间缺失，无法自动判断是否重新发布")
    same=[i for i in matches if cars[i].timestamp==target.timestamp]
    later=[i for i in matches if cars[i].timestamp>target.timestamp]
    if approved is not None:
        # Bind approval to a single live row, never a screen coordinate.
        indices=[i for i in later if cars[i].key()==approved]
        if len(indices)!=1:
            raise RuntimeError("候选已变动或不唯一，未打开，请重新查找并确认")
    elif same and not code:
        exact=[i for i in same if cars[i].price==target.price]
        indices=exact or same
    elif later:
        if len(later)>12:
            raise RuntimeError("匹配的更新记录超过 12 条，请人工核实")
        options=[]
        for i in sorted(later,key=lambda j:cars[j].timestamp,reverse=True):
            c=cars[i]
            if sum(cars[j].key()==c.key() for j in later)>1:
                raise RuntimeError("更新的候选中有完全相同的记录，无法安全指定一条，未点击")
            options.append(dict(key=c.key(),**comparison(target,c)))
        return dict(status="confirm",options=options,
                    message="车型、城市、年份和里程一致，但列表时间更晚。可能重新发布，也可能是另一条车源。是否打开详情？")
    elif code:
        raise RuntimeError("未核实目标编号，也未发现时间更晚的匹配项，未用相似车替代")
    else:
        raise RuntimeError("只有时间更早的同参数记录，未打开，无法判断是否重新发布")
    if len(indices)>12:
        raise RuntimeError("相同条件候选超过 12 条，请人工核实")
    seen={}
    for pos,live_code in reverse_visit(device,page,cars,indices,limit*3):
        c=cars[pos]
        seen[live_code]=dict(code=live_code,**comparison(target,c))
        if len(indices)==1:
            return success(live_code,c,code,target)
    return dict(status="choose",choices=list(seen.values()),
                message="旧记录无法唯一对应。已返回列表，请按手机候选编号选择要打开的详情。")


def remember(path,args,result):
    if result["status"] in ("matched","confirm"):
        return
    choices=result.get("choices") or [result]
    with closing(connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS phone_candidates(
            run TEXT, fingerprint TEXT, code TEXT, price REAL, checked_at TEXT,
            PRIMARY KEY(run,fingerprint,code))""")
        db.executemany("""INSERT OR REPLACE INTO phone_candidates VALUES (?,?,?,?,datetime('now'))""",
                       [(args["run"],args["id"],c["code"],c["price"]) for c in choices])


_pending={}


def issue(args,result):
    if result["status"]!="confirm":
        return
    now=time.monotonic()
    for key,(expiry,_,_) in list(_pending.items()):
        if expiry<=now:
            del _pending[key]
    for choice in result["options"]:
        token=secrets.token_hex(16)
        _pending[token]=(now+180,args.copy(),choice.pop("key"))
        choice["confirm"]=token


def consume(args):
    if "confirm" not in args:
        return None
    entry=_pending.pop(args["confirm"],None)
    if (not entry or entry[0]<=time.monotonic()
            or entry[1]!={k:v for k,v in args.items() if k!="confirm"}):
        raise ValueError("本次确认已失效，请重新查找候选")
    return entry[2]


@exclusive_phone
def locate(args,path=DB):
    started=time.time_ns()
    target,query,code,order=lookup(args,path,with_sort=True)
    device=Device(adaptive=True)
    request={**args,"serial":device.adb.command[-1]}
    approved=consume(request)
    device.history_path=path
    device.read_source="locate"
    with device.reader(True,form=True):
        form=Form(device)
        form.city(target.city)
        form.expected_city=target.city
        form.sort_by(order)
        if code and approved is None:
            current=parse_page(hierarchy(device.snapshot()))
            if (current and target.city in current.filters and order in current.filters and
                    any(similar(c,target) and c.timestamp==target.timestamp and fits(current,i)
                        for i,c in enumerate(current.cars))):
                hit=try_known(device,device.read(),target,code)
                if hit:
                    return hit
                device.filters=None
        verified,total=form.apply(query,mileage(target.km),{})
        form.sort_by(order)
        try:
            if total==0:
                raise VerifiedAbsent("平台明确显示当前城市、车型及里程范围有 0 条")
            form.wait(lambda s:not any(COUNT.fullmatch(n.text) for n in s),
                      "结果数量提示尚未消失，未点击车源",timeout=6)
            time.sleep(.35)
            result=walk(device,target,code,[target.city,order,*verified],total,approved=approved)
        except VerifiedAbsent as exc:
            device.check()
            if approved is not None or not target.km or not STAMP.fullmatch(target.timestamp):
                raise RuntimeError("候选有变化或原记录信息不足，未累计缺失") from None
            note=locate_miss(path,args,started,str(exc))
            return dict(status="absent",message=str(exc)+"。"+note)
    issue(request,result)
    remember(path,args,result)
    return result
