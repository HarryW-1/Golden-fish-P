"""Local listing availability. Positive sightings and qualified, independent misses only."""
from collections import Counter
from contextlib import closing
from dataclasses import replace
from datetime import datetime
import json
import re
import time
import uuid

from gf_cards import YEAR, STAMP
from listings import Listing, normalize


def exists(db, table="gf_stock"):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone() is not None


def stamp():
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")


def set_accident(args,path):
    """Resolve a displayed snapshot to its persistent listing, never by title alone."""
    from gf_sightings import connect
    if (not isinstance(args,dict) or set(args)!={"run","id","marked"}
            or type(args["marked"]) is not bool
            or not isinstance(args["run"],str) or not re.fullmatch(r"\d{8}_\d{6}_\d{6}",args["run"])
            or not isinstance(args["id"],str) or not re.fullmatch("[a-f0-9]{64}",args["id"])):
        raise ValueError("车源标记参数无效")
    with closing(connect(path)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        setup(db)
        match=db.execute("""SELECT l.stock FROM gf_stock_links l JOIN runs r ON r.run=l.run
            WHERE l.run=? AND l.fingerprint=? AND (r.status LIKE '已到底%' OR r.status LIKE '增量完成%')""",
            (args["run"],args["id"])).fetchone()
        if not match:
            raise ValueError("找不到对应车源，请刷新后重试")
        db.execute("""CREATE TABLE IF NOT EXISTS gf_accidents(
            stock INTEGER PRIMARY KEY REFERENCES gf_stock(id), marked_at TEXT NOT NULL)""")
        if args["marked"]:
            db.execute("INSERT OR IGNORE INTO gf_accidents VALUES(?,?)",(match[0],stamp()))
        else:
            db.execute("DELETE FROM gf_accidents WHERE stock=?",match)
        return {"marked":args["marked"]}


def series(text):
    return normalize(text).casefold()


def signature(car):
    # Price can change without a new listing. Time is compared separately.
    return json.dumps([series(car.title),car.city,car.year,car.km],ensure_ascii=False)


def header_query(header):
    chips=(header or "").partition("筛选 ")[2].partition(" 重置")[0].split()
    return series(chips[0]) if chips and chips[0] not in ("新到","新能源","降价","检测报告") else ""


def setup(db):
    # Caller owns BEGIN IMMEDIATE, including the initial migration.
    if exists(db):
        return
    db.execute("""CREATE TABLE gf_stock(
        id INTEGER PRIMARY KEY, code TEXT UNIQUE, sig TEXT NOT NULL, listed TEXT,
        model TEXT NOT NULL, last_run TEXT, last_key TEXT, misses INTEGER DEFAULT 0,
        barrier INTEGER DEFAULT 0, first_miss TEXT, second_miss TEXT, reopened INTEGER DEFAULT 0)""")
    db.execute("CREATE INDEX gf_stock_sig ON gf_stock(sig,listed)")
    db.execute("CREATE INDEX gf_stock_model ON gf_stock(model,misses)")
    db.execute("""CREATE TABLE gf_stock_links(
        run TEXT, fingerprint TEXT, stock INTEGER REFERENCES gf_stock(id),
        PRIMARY KEY(run,fingerprint))""")
    db.execute("""CREATE TABLE gf_stock_events(
        stock INTEGER REFERENCES gf_stock(id), ref TEXT, checked TEXT, action TEXT, reason TEXT,
        PRIMARY KEY(stock,ref))""")
    db.execute("CREATE TABLE gf_stock_runs(run TEXT PRIMARY KEY, summary TEXT)")
    if not exists(db,"observations") or not exists(db,"runs"):
        return
    # Old snapshots are evidence of presence only. Never infer historical misses.
    from gf_sightings import card_candidates
    known={}
    for key,code in card_candidates(db):
        known[key]=code if key not in known else None
    for run,header in db.execute("""SELECT run,filters FROM runs WHERE status LIKE '已到底%'
            OR status LIKE '增量完成%' ORDER BY run"""):
        query=header_query(header)
        for key,payload in db.execute("SELECT fingerprint,payload FROM observations WHERE run=?",(run,)):
            car=Listing(**json.loads(payload))
            if not car.code and known.get(key) and not car.occurrence:
                car=replace(car,code=known[key])
            observe(db,run,key,car,query,0)


def resolve(db,car,code,allow_link=True):
    if code:
        row=db.execute("SELECT id FROM gf_stock WHERE code=?",(code,)).fetchone()
        if row:
            return row[0]
    if not allow_link or not car.timestamp:
        return None
    rows=db.execute("SELECT id,code FROM gf_stock WHERE sig=? AND listed=? LIMIT 2",
                    (signature(car),car.timestamp)).fetchall()
    if len(rows)==1 and (not code or not rows[0][1]):
        return rows[0][0]


def restore(db,sid,ref,now,reason):
    before=db.execute("SELECT misses FROM gf_stock WHERE id=?",(sid,)).fetchone()[0]
    db.execute("""UPDATE gf_stock SET misses=0,barrier=max(barrier,?),first_miss=NULL,
                second_miss=NULL WHERE id=?""",(now,sid))
    if before:
        db.execute("INSERT OR IGNORE INTO gf_stock_events VALUES (?,?,?,?,?)",
                   (sid,ref,stamp(),"重新出现",reason))
    return before


def remember_colors(db,sid,car,run):
    if not (car.body or car.interior):
        return
    db.execute("""CREATE TABLE IF NOT EXISTS gf_stock_colors(
        stock INTEGER PRIMARY KEY REFERENCES gf_stock(id), body TEXT, interior TEXT,
        body_run TEXT, interior_run TEXT)""")
    db.execute("""INSERT INTO gf_stock_colors VALUES (?,?,?,?,?)
        ON CONFLICT(stock) DO UPDATE SET
        body=CASE WHEN excluded.body_run>body_run THEN excluded.body ELSE body END,
        interior=CASE WHEN excluded.interior_run>interior_run THEN excluded.interior ELSE interior END,
        body_run=max(body_run,excluded.body_run), interior_run=max(interior_run,excluded.interior_run)""",
        (sid,car.body,car.interior,run if car.body else "",run if car.interior else ""))


def observe(db,run,key,car,query,now,unique=True):
    sig=signature(car)
    sid=resolve(db,car,car.code,unique and not car.occurrence)
    before=0
    if not sid:
        sid=db.execute("""INSERT INTO gf_stock(code,sig,listed,model,last_run,last_key,barrier)
                        VALUES (?,?,?,?,?,?,?)""",
                       (car.code or None,sig,car.timestamp,query,run,key,now)).lastrowid
    else:
        before=restore(db,sid,run,now,"列表再次出现")
        db.execute("""UPDATE gf_stock SET code=coalesce(code,?), sig=?,listed=?,
                   model=coalesce(nullif(?,''),model),last_run=?,last_key=?,reopened=0
                   WHERE id=? AND last_run<=?""",
                   (car.code or None,sig,car.timestamp,query,run,key,sid,run))
    remember_colors(db,sid,car,run)
    db.execute("INSERT INTO gf_stock_links VALUES (?,?,?)",(run,key,sid))
    return sid,before


def detail(db,code,car):
    # A bare detail number without a verified live card is not evidence of a sale or relisting.
    if not car or not exists(db):
        return
    sid=resolve(db,car,code,not car.occurrence)
    if sid:
        db.execute("UPDATE gf_stock SET code=? WHERE id=?",(code,sid))
        if restore(db,sid,"detail-"+uuid.uuid4().hex,time.time_ns(),"手机详情编号核实"):
            db.execute("UPDATE gf_stock SET reopened=1 WHERE id=?",(sid,))


def miss(db,sid,ref,started,now,reason):
    row=db.execute("SELECT misses,barrier FROM gf_stock WHERE id=?",(sid,)).fetchone()
    if not row or row[0]>=2 or started<=row[1]:
        return 0
    n=row[0]+1
    when=stamp()
    saved=db.execute("INSERT OR IGNORE INTO gf_stock_events VALUES(?,?,?,?,?)",
                     (sid,ref,when,"待核" if n==1 else "推定下架",reason))
    if not saved.rowcount:
        return 0
    field="first_miss" if n==1 else "second_miss"
    db.execute(f"UPDATE gf_stock SET misses=?,barrier=?,{field}=?,reopened=0 WHERE id=?",(n,now,when,sid))
    return n


def policy(plan):
    if not plan or plan["kind"]!="search":
        return "本轮只记录出现，不累计缺失"
    if not stable(plan):
        return "筛选可能随车源变化，本轮只记录出现，不累计缺失"
    return "完整读到底且数量核对一致后，仅对覆盖范围内的车源计缺失。首次待核，连续两次推定下架"


def covers(plan,sig,listed,year):
    title,city,registered,km=json.loads(sig)
    if not city or not registered or not km or not STAMP.fullmatch(listed or ""):
        return False
    if plan["city"] not in ("全国",city):
        return False
    bounds=plan.get("model_year")
    if bounds:
        years=YEAR.findall(title)
        if len(years)!=1 or not (bounds[0] or 1900)<=int(years[0])<=(bounds[1] or 2100):
            return False
    ranges=plan.get("ranges",{})
    if "上牌年份" in ranges:
        lo,hi=map(int,ranges["上牌年份"])
        if not lo<=registered<=hi:
            return False
    if "车龄" in ranges:
        # Only year is known. Do not count cars that may have aged out this month.
        lo,hi=map(int,ranges["车龄"])
        if not lo<=year-registered<hi or (lo and year-registered==lo):
            return False
    return True


def stable(plan):
    return not plan.get("options") and not set(plan.get("ranges",{}))-{"上牌年份","车龄"}


def verified_scan(plan,total,count,run,result):
    if not plan or plan["kind"]!="search" or result.startswith("增量") or getattr(run,"delta_base",None):
        return "增量或手动列表"
    if not stable(plan):
        return "筛选可能变化"
    if run.parent or run.rejected or run.unrated or "数量不一致" in result or "范围外" in result:
        return "采集存在不确定项"
    if total is None or total!=count:
        return "平台总数未核实"
    if not plan.get("city"):
        return "城市未核实"
    return ""


def zero(path,plan,started):
    from gf_sightings import connect
    path.parent.mkdir(parents=True,exist_ok=True)
    with closing(connect(path)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        return complete(db,stamp(),{},plan,started,True)


def complete(db,run,items,plan,started,verified,reason=""):
    """Run once, atomically with successful batch publication."""
    setup(db)
    previous=db.execute("SELECT summary FROM gf_stock_runs WHERE run=?",(run,)).fetchone()
    if previous:
        return previous[0]
    now=time.time_ns()
    query=series(plan["query"]) if plan and plan["kind"]=="search" else ""
    if not plan:
        header=db.execute("SELECT filters FROM runs WHERE run=?",(run,)).fetchone()
        if header:
            query=header_query(header[0])
    counts=Counter()
    found=set()
    ambiguous=set()
    frequency=Counter((signature(c),c.timestamp) for c in items.values())
    signatures={sig for sig,_ in frequency}
    edited={(c.city,c.year,c.timestamp) for c in items.values()}
    edited_unknown={(c.city,c.year,c.timestamp) for c in items.values() if not c.code}
    for key,car in items.items():
        sig=signature(car)
        unique=frequency[sig,car.timestamp]==1
        sid,before=observe(db,run,key,car,query,now,unique)
        found.add(sid)
        if before:
            counts["复现"]+=1
        if not car.code:
            ambiguous.add(sig)
    if verified and query and plan and plan.get("city") and stable(plan):
        year=int(run[:4])
        for sid,sig,listed,code in db.execute(
                "SELECT id,sig,listed,code FROM gf_stock WHERE model=? AND misses<2",(query,)).fetchall():
            if sid in found or not covers(plan,sig,listed,year):
                continue
            # A different timestamp can mean a refreshed ad. Don't assign its number to an old row.
            _,city,registered,_=json.loads(sig)
            same_time=(city,registered,listed)
            if (sig in ambiguous or same_time in edited_unknown
                    or (not code and (sig in signatures or same_time in edited))):
                counts["存疑"]+=1
                continue
            n=miss(db,sid,run,started,now,"完整采集 "+plan["city"]+" "+plan["query"])
            counts[n]+=1
        summary=f"首次缺失 {counts[1]}，推定下架 {counts[2]}，同参数存疑 {counts['存疑']}"
    else:
        summary="未累计缺失"+("（"+reason+"）" if reason else "")
    summary+=f"，重新出现 {counts['复现']}"
    db.execute("INSERT INTO gf_stock_runs VALUES (?,?)",(run,summary))
    return summary


def locate_miss(path,args,started,reason):
    from gf_sightings import connect
    with closing(connect(path)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        setup(db)
        row=db.execute("""SELECT s.id,s.code,s.misses,s.last_run,s.last_key FROM gf_stock_links l
                JOIN gf_stock s ON l.stock=s.id WHERE l.run=? AND l.fingerprint=?""",
                (args["run"],args["id"])).fetchone()
        if not row or (args.get("code") and row[1]!=args["code"]) or tuple(row[3:])!=(args["run"],args["id"]):
            return "记录有更新或编号尚未确认，未累计缺失"
        if row[2]==2:
            return "已推定下架，历史记录已保留"
        n=miss(db,row[0],"locate-"+uuid.uuid4().hex,started,time.time_ns(),reason)
        return ["与其他核查重叠，未重复计数","首次未找到，待核（1/2）","连续两次未找到，已推定下架（2/2）"][n]
