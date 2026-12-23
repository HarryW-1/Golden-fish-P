"""Repeat searches within an exact, verified scope. Never advance a full scan on a prefix."""
from collections import Counter
from contextlib import closing
from datetime import datetime
from dataclasses import replace
import json
import re
import sqlite3
import time

from gf_availability import exists, series
from gf_cards import STAMP
from gf_form import chip_match
from gf_identity import signature
from gf_plan import year_label
from listings import Listing
from gf_sightings import timing, follow_time


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS gf_refresh(
        run TEXT PRIMARY KEY, scope TEXT NOT NULL, mode TEXT NOT NULL, base TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS refresh_scope ON gf_refresh(scope,mode,run)")


def check_days(days):
    if type(days)!=int or days not in (0,1,2,3,4,5,6,7):
        raise ValueError("请选择 1–7 天或始终全量")


def scope(plan):
    return json.dumps(dict(plan,query=series(plan["query"])),ensure_ascii=False,sort_keys=True)


def publish(db,run,result,count):
    if not run.plan or run.plan["kind"]!="search":
        return
    setup(db)
    mode="partial"
    if run.delta_base and result.startswith("增量完成"):
        mode="delta"
    elif (result.startswith("已到底") and run.plan.get("city") and not run.parent and
          not run.rejected and not run.unrated and run.expected==count and
          not any(t in result for t in ("范围外","数量不一致"))):
        mode="full"
    db.execute("INSERT OR IGNORE INTO gf_refresh VALUES(?,?,?,?)",
               (run.id,scope(run.plan),mode,run.delta_base))


def legacy(header,tail,plan):
    # Historical runs have no serialized plan. Only trust an exact chip-for-chip match.
    if (not header or header[0]!=plan["city"] or "筛选" not in header or "重置" not in header
            or tail!=(year_label(plan["model_year"]) if "model_year" in plan else "")):
        return False
    chips=header[header.index("筛选")+1:header.index("重置")]
    if not chips or series(chips.pop(0))!=series(plan["query"]) or "新到" in chips:
        return False
    for name,pair in plan["ranges"].items():
        match=chip_match(name,tuple(pair),chips)
        if not match:
            return False
        chips.remove(match)
    return Counter(chips)==Counter(plan["options"].values())


def baseline(db,plan):
    key=scope(plan)
    row=db.execute("SELECT max(run) FROM gf_refresh WHERE scope=? AND mode='full'",(key,)).fetchone()
    if row[0]:
        return row[0]
    if not exists(db,"checkpoints"):
        return None
    for run,header,filters,status in db.execute("""SELECT r.run,c.filters,r.filters,r.status
        FROM runs r JOIN checkpoints c ON c.run=r.run LEFT JOIN gf_refresh g ON r.run=g.run
        WHERE g.run IS NULL AND c.parent IS NULL AND r.status LIKE '已到底%' ORDER BY r.run DESC"""):
        if re.search(r"未解析片段 [1-9]|缺年款待复核 [1-9]|范围外|不一致|未核实|不确定项|续采",status):
            continue
        if not legacy(json.loads(header),filters.rpartition("重置")[2].strip(),plan):
            continue
        count=re.search(r"共\s*(\d+)\s*条",status)
        if count and int(count[1])==db.execute("SELECT count(*) FROM observations WHERE run=?",(run,)).fetchone()[0]:
            return run


def identity(car):
    return (*signature(car),car.timestamp)


def anchors(db,base,plan):
    # A short incremental page may contain fewer than eight cars. Keep the rest from this cycle.
    data={}
    clocks=timing(db)
    for run, in db.execute("""SELECT run FROM gf_refresh WHERE scope=? AND base=? AND mode='delta'
                             ORDER BY run DESC""",(scope(plan),base)).fetchall()+[(base,)]:
        seen=set()
        for payload,code in db.execute("""SELECT o.payload,s.code FROM observations o
                LEFT JOIN gf_stock_links l ON o.run=l.run AND o.fingerprint=l.fingerprint
                LEFT JOIN gf_stock s ON l.stock=s.id WHERE o.run=? AND
                (s.id IS NULL OR (s.misses=0 AND s.last_key=o.fingerprint))""",(run,)):
            car=Listing(**json.loads(payload))
            if code:
                _,stamp=follow_time(clocks,code,[],car.timestamp)
                car=replace(car,code=code,timestamp=stamp)
            if not car.city or not car.year or not car.price or not STAMP.fullmatch(car.timestamp):
                continue
            key=identity(car)
            if key in seen:
                data[key]=None
            elif key not in data:
                data[key]=car if not car.occurrence and "同参数待核" not in car.review else None
            seen.add(key)
    return sorted((c for c in data.values() if c),key=lambda c:c.timestamp,reverse=True)[:8]


def choose(path,plan,days,now=None):
    check_days(days)
    if plan["kind"]!="search":
        raise ValueError("仅车型任务支持全量周期")
    if not days:
        return None,[],"已指定每次全量"
    if not plan["city"]:
        return None,[],"执行时先回读手机城市，再按同范围历史决定"
    if not path.exists():
        return None,[],"首次采集此范围"
    now=time.time() if now is None else now
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        db.execute("BEGIN")
        if not exists(db,"gf_refresh") or not exists(db,"runs"):
            return None,[],"首次采集此范围"
        base=baseline(db,plan)
        if not base:
            return None,[],"没有同范围的可靠全量记录"
        stamp=datetime.strptime(base,"%Y%m%d_%H%M%S_%f")
        age=now-stamp.timestamp()
        if age<0 or age>=days*86400 or ("车龄" in plan["ranges"] and stamp.year!=datetime.fromtimestamp(now).year):
            return base,[],"上次全量已到期或车龄年份已变化"
        cars=anchors(db,base,plan)
        if not cars:
            return base,[],"没有可安全比对的历史车源"
        return base,cars,f"按最新发布比对最近 {len(cars)} 台，命中任一完全重复车源后停止"


def preview(path,plan,days):
    base,cars,reason=choose(path,plan,days)
    pending=bool(days and not plan.get("city"))
    return dict(mode="pending" if pending else "delta" if cars else "full",base=base,
                count=len(cars),reason=reason,days=days)


class Boundary:
    def __init__(self,cars):
        self.keys={identity(c):c.code for c in cars}
        self.last=None
        self.ordered=True
        self.hit=False

    def check(self,page,common):
        if "最新发布" not in page.filters:
            raise RuntimeError("无法确认最新发布排序，停止增量采集")
        if page.rejected:
            raise RuntimeError("增量存在未解析车源，未发布本次结果")
        matched=False
        multiplicity=Counter(identity(c) for c in page.cars)
        for car in page.cars[common:]:
            if "置顶" in car.tags or "推荐" in car.tags:
                continue
            if self.last and car.timestamp>self.last:
                self.ordered=False
            self.last=car.timestamp
            code=self.keys.get(identity(car))
            if code is not None and multiplicity[identity(car)]==1 and not (code and car.code and code!=car.code):
                matched=True
        self.hit=self.ordered and matched
        return self.hit
