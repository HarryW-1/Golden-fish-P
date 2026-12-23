"""Repeat searches within an exact, verified scope. Never advance a full scan on a prefix."""
from collections import Counter, namedtuple
from contextlib import closing
from datetime import datetime
from dataclasses import replace
import json
import sqlite3
import time

from gf_availability import exists, series
from gf_cards import STAMP
from gf_identity import signature
from listings import Listing

ARRIVAL_WINDOW=23*3600+1800
Decision=namedtuple("Decision","base cars reason mode",defaults=["full"])


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS gf_refresh(
        run TEXT PRIMARY KEY, scope TEXT NOT NULL, mode TEXT NOT NULL, base TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS refresh_scope ON gf_refresh(scope,mode,run)")
    db.execute("CREATE TABLE IF NOT EXISTS gf_refresh_start(run TEXT PRIMARY KEY, started_ns INTEGER NOT NULL)")


def check_days(days):
    if type(days)!=int or days not in (0,1,2,3,4,5,6,7):
        raise ValueError("请选择 1–7 天或始终全量")


def scope(plan):
    return json.dumps(dict(plan,query=series(plan["query"]),order="published-v1"),ensure_ascii=False,sort_keys=True)


def publish(db,run,result,count):
    if not run.plan or run.plan["kind"]!="search":
        return
    setup(db)
    mode="partial"
    header=db.execute("SELECT filters FROM checkpoints WHERE run=?",(run.id,)).fetchone()
    chips=json.loads(header[0]) if header else []
    tagged="新到" in chips
    ordered="最新发布" in chips and not tagged
    if (run.delta_base and result.startswith("增量完成") and not run.rejected and not run.unrated
            and (ordered or (tagged and run.expected==count))):
        mode="delta"
    elif (ordered and result.startswith("已到底") and run.plan.get("city") and not run.parent and
          not run.rejected and not run.unrated and run.expected==count and
          not any(t in result for t in ("范围外","数量不一致"))):
        mode="full"
    db.execute("INSERT OR IGNORE INTO gf_refresh VALUES(?,?,?,?)",
               (run.id,scope(run.plan),mode,run.delta_base))
    db.execute("INSERT OR IGNORE INTO gf_refresh_start VALUES(?,?)",(run.id,run.started))


def baseline(db,plan):
    # Only verified publication-order runs have the versioned scope. Older
    # default-sort observations remain searchable but cannot define a boundary.
    return db.execute("SELECT max(run) FROM gf_refresh WHERE scope=? AND mode='full'",
                      (scope(plan),)).fetchone()[0]


def identity(car):
    return (*signature(car),car.timestamp)


def anchors(db,base,plan):
    # A short incremental page may contain fewer than eight cars. Keep the rest from this cycle.
    data={}
    for run, in db.execute("""SELECT run FROM gf_refresh WHERE scope=? AND base=? AND mode='delta'
                             ORDER BY run DESC""",(scope(plan),base)).fetchall()+[(base,)]:
        seen=set()
        for payload,code in db.execute("""SELECT o.payload,s.code FROM observations o
                LEFT JOIN gf_stock_links l ON o.run=l.run AND o.fingerprint=l.fingerprint
                LEFT JOIN gf_stock s ON l.stock=s.id WHERE o.run=? AND
                (s.id IS NULL OR (s.misses=0 AND s.last_key=o.fingerprint))""",(run,)):
            car=Listing(**json.loads(payload))
            if code:
                car=replace(car,code=code)  # never substitute the detail update time
            if ("置顶" in car.tags or "推荐" in car.tags or not car.city or not car.year
                    or not car.price or not STAMP.fullmatch(car.timestamp)):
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
        return Decision(None,[],"已指定每次全量")
    if not plan["city"] or not path.exists():
        return Decision(None,[],"首次采集此范围")
    now=time.time() if now is None else now
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        db.execute("BEGIN")
        if not exists(db,"gf_refresh_start") or not exists(db,"gf_refresh"):
            return Decision(None,[],"首次按最新发布采集此范围")
        base=baseline(db,plan)
        if not base:
            return Decision(None,[],"没有同范围的最新发布全量记录")
        first,last=db.execute("""SELECT min(CASE WHEN g.run=? THEN started_ns END),max(started_ns)
            FROM gf_refresh g JOIN gf_refresh_start t USING(run)
            WHERE scope=? AND (g.run=? OR (g.mode='delta' AND g.base=?))""",
            (base,scope(plan),base,base)).fetchone()
        if not first or now<last/1e9 or now-first/1e9>=days*86400 or (
                "车龄" in plan["ranges"] and
                datetime.fromtimestamp(first/1e9).year!=datetime.fromtimestamp(now).year):
            return Decision(base,[],"上次全量到期、时钟异常或车龄年份变化")
        if now-last/1e9<ARRIVAL_WINDOW:
            return Decision(base,[],"上轮可靠采集开始距今不足 23.5 小时，读完车源标签「新到」列表","arrivals")
        if plan["city"]!="全国":
            return Decision(base,[],"指定城市可能优先展示本地车，按最新发布读到底")
        cars=anchors(db,base,plan)
        if not cars:
            return Decision(base,[],"没有可安全比对的历史车源")
        return Decision(base,cars,f"按最新发布比对最近 {len(cars)} 台，命中任一完全重复车源后停止","delta")


def preview(path,plan,days):
    d=choose(path,plan,days)
    return dict(mode=d.mode,base=d.base,count=len(d.cars),reason=d.reason,days=days)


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
