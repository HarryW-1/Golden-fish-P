"""Run checkpoints, historical observations and Excel-compatible CSV."""
import csv
import json
import re
import sqlite3
import time
import gf_availability as stock
from collections import Counter
from dataclasses import asdict, replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from gf_cards import YEAR, overlap
from gf_sightings import connect
from gf_plan import year_label
from listings import Batch, Listing


def model_year_match(car,bounds):
    years=YEAR.findall(car.title)
    if len(years)!=1:
        return None
    lo,hi=bounds
    return (lo or 1900)<=int(years[0])<=(hi or 2100)


def columns(title):
    m = YEAR.search(title)
    if not m:
        return "", "", "", "", ""
    family = title[:m.start()].strip().removeprefix("宝马 ").strip()
    rest = title[m.end():].strip()
    # Audi lists the series after the year and the model badge after the engine.
    if family == "奥迪 A6L" or (family == "奥迪" and rest.startswith("A6L ")):
        family = "奥迪 A6L"
        spec = rest.removeprefix("A6L ").strip()
        if spec == "e-tron" or spec.startswith("e-tron "):
            return family + " e-tron", m[1], "A6L e-tron", spec[6:].strip(), "e-tron"
        parts = re.fullmatch(
            r"((?:48V )?\d+\.\d+T(?:FSI)?)(?: (\d{2}TFSI))?"
            r"( Quattro)?(?:\s+|(?=[\u3400-\u9fff（(])|$)(.*)", spec, re.I)
        if parts:
            engine, badge, drive, trim = parts.groups("")
            return family, m[1], (badge or engine) + drive, trim, engine
        return family, m[1], "", spec, ""
    # A model can span several words (C 350 e L). A trim may be absent
    # or start with a revision in parentheses immediately after the engine.
    variant = re.fullmatch(
        r"(.+?)\s+((?:48V )?\d+(?:\.\d+)?[TL])(?=$|\s|[（(])\s*(.*)", rest)
    if not variant:
        return family, m[1], "", rest, ""
    return family, m[1], variant[1], variant[3], variant[2]


def safe(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'"+value
    return value


def export_csv(path, cars):
    def signature(c):
        return c.title, c.year, c.price, c.km, c.city
    counts = Counter(map(signature, cars))
    groups = {}
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow("序号,车辆配置名,价格(万元),年份,里程(公里),城市,列表时间,车系,年款,车型,配置版本,动力,标签,价格(元),里程(万公里),同参数组,复核提示,列表备注,车源编号,外观颜色,内饰颜色".split(","))
        for i, c in enumerate(cars, 1):
            key = signature(c)
            group = groups.setdefault(key, f"G{len(groups)+1:02}") if counts[key]>1 else ""
            row = [i, c.title, format(c.price, ".10g"), c.year, c.km, c.city, c.timestamp, *columns(c.title), c.tags,
                   int(Decimal(str(c.price))*10000), format(Decimal(c.km)/10000, "f"), group, c.review, c.note, c.code, c.body, c.interior]
            writer.writerow(map(safe, row))
    temp.replace(path)


class Run:
    def __init__(self, root):
        self.started=time.time_ns()
        self.colors={}
        self.detail_colors={}
        self.chips=()
        self.plan=self.expected=self.raw_count=None
        self.delta_base=None
        self.stock_summary=""
        self.id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        self.directory = Path(root)/self.id
        while True:
            try:
                self.directory.mkdir(parents=True)
                break
            except FileExistsError:
                self.id=datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                self.directory=Path(root)/self.id
        self.items = {}
        self.merged = 0
        self.unrated=[]
        self.year_range=None
        self.rejected = {}
        self.batch = Batch(self.directory)
        self.db = connect(self.directory.parent/"history.sqlite3")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS observations (
                run TEXT, position INTEGER, fingerprint TEXT, payload TEXT,
                PRIMARY KEY(run, fingerprint));
            CREATE INDEX IF NOT EXISTS by_fingerprint ON observations(fingerprint);
            CREATE TABLE IF NOT EXISTS runs (
                run TEXT PRIMARY KEY, status TEXT, filters TEXT, screens INTEGER);
            CREATE TABLE IF NOT EXISTS checkpoints (
                run TEXT PRIMARY KEY, filters TEXT, tail TEXT, rejected TEXT, parent TEXT);
        """)
        self.db.execute("INSERT INTO runs VALUES (?, '未完成', '', 0)", (self.id,))
        self.db.commit()
        self.log = (self.directory/"进度.jsonl").open("w", encoding="utf-8")
        self.parent = None

    def resume(self, source, page):
        """Create a new run. Never append to, or replace, the original files."""
        sql = """SELECT c.run,c.filters,c.tail,c.rejected
                 FROM checkpoints c JOIN runs r ON c.run=r.run
                 WHERE r.status NOT LIKE '已到底%' AND r.status NOT LIKE '增量%'
                 AND r.filters NOT LIKE '% 新到' AND c.run<>?"""
        args = [self.id]
        if source == "latest":
            sql += " AND NOT EXISTS (SELECT 1 FROM checkpoints child WHERE child.parent=c.run)"
            sql += """ AND NOT EXISTS (SELECT 1 FROM runs later WHERE later.run>c.run
                AND later.filters=r.filters AND later.status LIKE '已到底%')"""
        else:
            sql += " AND c.run=?"
            args.append(source)
        row = self.db.execute(sql+" ORDER BY c.run DESC LIMIT 1",args).fetchone()
        if not row:
            raise RuntimeError("没有可续采的断点，请从顶部开始新批次")
        parent, filters, tail, rejected = row
        if tuple(json.loads(filters)) != page.filters:
            raise RuntimeError("当前筛选条件和断点不一致，没有合并")
        common = overlap(tuple(json.loads(tail)),page.keys)
        if not common:
            raise RuntimeError("当前列表与断点末屏没有连续重合，请先回到上次停留的位置")
        records = self.db.execute("""SELECT fingerprint,payload FROM observations
            WHERE run=? ORDER BY position""",(parent,)).fetchall()
        if not records:
            raise RuntimeError("断点没有车源记录")
        self.items = {k:Listing(**json.loads(payload)) for k,payload in records}
        self.rejected = json.loads(rejected)
        self.parent = parent
        self.batch.seen.update(self.items)
        with self.db:
            self.db.execute("""INSERT INTO observations
                SELECT ?,position,fingerprint,payload FROM observations WHERE run=?""",
                            (self.id,parent))
        print(f"从 {parent} 续采，已恢复 {len(self.items)} 条，重合 {common} 条")
        return common

    def record(self, page, num, overlap, seconds, *, preserve=False):
        old = len(self.items)
        rejected = dict(self.rejected)
        for text in page.rejected:
            rejected.setdefault(text,num)
        pending = {}
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            for offset,car in enumerate(page.cars[overlap:]):
                if self.colors:
                    car=replace(car,**self.colors)
                k = car.key()
                if preserve and not car.code and (k in self.items or k in pending):
                    car = replace(car, occurrence=f"{self.id}-{num}-{offset}")
                    k = car.key()
                if k in self.items or k in pending:
                    continue
                pending[k] = car
                if self.db.execute("SELECT 1 FROM observations WHERE fingerprint=? LIMIT 1",(k,)).fetchone():
                    self.batch.seen.add(k)
                self.db.execute("INSERT INTO observations VALUES (?,?,?,?)",
                                (self.id, old+len(pending), k, json.dumps(asdict(car), ensure_ascii=False)))
            header=page.filters
            if self.chips:
                header=header[:header.index("筛选")+1]+self.chips+header[header.index("重置"):]
            self.db.execute("UPDATE runs SET filters=?,screens=? WHERE run=?",
                            (" ".join(header),num,self.id))
            self.db.execute("INSERT OR REPLACE INTO checkpoints VALUES (?,?,?,?,?)",
                            (self.id,json.dumps(header),json.dumps(page.keys),
                             json.dumps(rejected,ensure_ascii=False),self.parent))
        self.items.update(pending)
        self.rejected = rejected
        stats = dict(screen=num, overlap=overlap, read=len(page.cars), added=len(self.items)-old,
                     total=len(self.items), rejected=len(page.rejected), elapsed=round(seconds,3),
                     resumed_from=self.parent)
        print(json.dumps(stats,ensure_ascii=False),file=self.log,flush=True)
        print(f"第 {num} 屏  新增 {stats['added']}  累计 {stats['total']}  重合 {overlap}  {seconds:.1f} 秒",flush=True)

    def reconcile(self, targets, found):
        # Rewrite only this new batch after verification. Keep raw checkpoint keys.
        result = {}
        for pos,car in enumerate(self.items.values()):
            if pos in found:
                colors=self.detail_colors.get(found[pos],{})
                if any(self.colors.get(k,v)!=v for k,v in colors.items()):
                    raise RuntimeError("车源详情颜色与筛选条件冲突，已停止，未作为完整批次入库")
                car = replace(car,code=found[pos],occurrence="",**colors)
            elif pos in targets:
                note = "同参数待核编号"
                if note not in car.review:
                    car = replace(car,review="；".join(filter(None,(car.review,note))))
            result.setdefault(car.key(),car)
        self.merged=len(self.items)-len(result)
        self.replace_rows(result)

    def keep_latest(self,count):
        selected=sorted(self.items.items(),key=lambda pair:pair[1].timestamp,reverse=True)[:count]
        self.replace_rows(dict(selected))

    def keep_model_year(self,bounds):
        self.raw_count=len(self.items)+self.merged
        selected={}
        for key,car in self.items.items():
            matched=model_year_match(car,bounds)
            if matched:
                selected[key]=car
            elif matched is None:
                self.unrated.append({"reason":"车源标题无明确年款，未纳入结果","listing":asdict(car)})
        self.replace_rows(selected,year_label(bounds))
        self.year_range=bounds

    def replace_rows(self,result,condition=None):
        with self.db:
            if condition:
                self.db.execute("UPDATE runs SET filters=filters||' '||? WHERE run=?",(condition,self.id))
            self.db.execute("DELETE FROM observations WHERE run=?",(self.id,))
            for i,(key,car) in enumerate(result.items(),1):
                if self.db.execute("SELECT 1 FROM observations WHERE fingerprint=? LIMIT 1",(key,)).fetchone():
                    self.batch.seen.add(key)
                self.db.execute("INSERT INTO observations VALUES (?,?,?,?)",
                                (self.id,i,key,json.dumps(asdict(car),ensure_ascii=False)))
        self.items=result

    def finish(self, result):
        self.log.close()
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                if result.startswith(("已到底","增量完成")):
                    count=self.raw_count if self.raw_count is not None else len(self.items)+self.merged
                    reason=stock.verified_scan(self.plan,self.expected,count,self,result)
                    import gf_sync
                    gf_sync.publish(self.db,self,result,count)
                    self.stock_summary=stock.complete(self.db,self.id,self.items,self.plan,
                                                      self.started,not reason,reason)
                    result+="；"+self.stock_summary
                self.db.execute("UPDATE runs SET status=? WHERE run=?", (result,self.id))
        finally:
            self.db.close()
        (self.directory/"采集结果.txt").write_text(result+"\n", encoding="utf-8-sig")
        if self.items or self.year_range:
            export_csv(self.directory/"车源.csv", list(self.items.values()))
        if self.items:
            self.batch.add(self.items.values(), "GF USB 列表")
            self.batch.save()
        review = [{"screen":n, "text":t} for t,n in self.rejected.items()]
        review.extend(self.unrated)
        review += [{"row":i,"reason":car.review,"listing":asdict(car)}
                   for i,car in enumerate(self.items.values(),1) if car.review]
        (self.directory/"待复核.json").write_text(json.dumps(review,ensure_ascii=False,indent=2),encoding="utf-8")
        return result
