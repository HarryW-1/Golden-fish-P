"""Persistent local collection queue. One running job per device, short SQLite writes."""
import json
import sqlite3
import threading
import time
import uuid
import gf_availability as stock
from contextlib import closing
from pathlib import Path

from gf_device import Device, phones, phone_session
from gf_form import Form
from gf_output import Run
from gf_plan import collection_plan, parse, year_label
from gf_sightings import DEFAULT_DB,connect
from gf_feed import collect_prefix
from collect import scan


def execute(serial,plan,stop,update,db_path):
    plan=collection_plan(plan)
    started=time.time_ns()
    start=time.monotonic()
    with phone_session(serial,stop):
        device=Device(adaptive=True)
        device.history_path=db_path
        device.read_source="collect"
        feed=plan["kind"]=="feed"
        total=None
        if not feed:
            with device.reader(True,form=True):
                form=Form(device)
                if plan["city"]:
                    form.city(plan["city"])
                    form.expected_city=plan["city"]
                form.sort_by("排序")
                verified,total=form.apply(plan["query"],plan["ranges"],plan["options"])
                if not plan["city"]:
                    plan["city"]=form.result_city
                if plan["city"]:
                    verified.append(plan["city"])
            if total==0:
                device.check()
                return "平台明确返回 0 条，未替换旧批次。"+stock.zero(db_path,plan,started)
        run=Run(db_path.parent)
        run.plan,run.expected,run.started=plan,total,started
        status="增量未完成" if feed else "未完成"
        bounds=plan.get("model_year")
        screens=0
        def progress(count,n):
            nonlocal screens
            screens=n
            update(run.id,count,n)
        try:
            progress(0,0)
            with device.reader(True,form=feed):
                if feed:
                    result=collect_prefix(device,run,start,plan["count"],progress)
                else:
                    result=scan(device,run,start,max(300,(total or 0)+10),verified,progress=progress,model_year=bounds)
                    from auto_search import audit
                    if audit(run.items.values(),plan["ranges"]):
                        raise RuntimeError("发现范围外数据，请核对筛选")
                    if total is not None and len(run.items)+run.merged!=total:
                        raise RuntimeError("数量不一致，保留部分结果供核对")
            if bounds:
                scanned=len(run.items)+run.merged
                run.keep_model_year(bounds)
                progress(len(run.items),screens)
                result+=f"，全车系读取 {scanned} 条，{year_label(bounds)}匹配 {len(run.items)} 条，缺年款待复核 {len(run.unrated)} 条"
            device.check()
            status=result+f"，共 {len(run.items)} 条，未解析片段 {len(run.rejected)} 个，耗时 {time.monotonic()-start:.1f} 秒"
        finally:
            if bounds and run.year_range is None:
                run.keep_model_year(bounds)
            status=run.finish(status)
        return status


class Queue:
    def __init__(self,path=DEFAULT_DB,runner=execute):
        self.path=Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.runner=runner
        self.owner=uuid.uuid4().hex
        self.guard=threading.RLock()
        self.active={}
        self.exit=threading.Event()
        with closing(connect(self.path)) as db,db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS collection_jobs(
                id INTEGER PRIMARY KEY, serial TEXT NOT NULL, plan TEXT NOT NULL,
                interval_min INTEGER NOT NULL, state TEXT NOT NULL, due REAL,
                message TEXT DEFAULT '', run TEXT DEFAULT '', count INTEGER DEFAULT 0,
                screens INTEGER DEFAULT 0, owner TEXT, heartbeat REAL, started REAL, ended REAL);
              CREATE UNIQUE INDEX IF NOT EXISTS one_job_per_phone ON collection_jobs(serial)
                WHERE state IN ('running','stopping');
              CREATE INDEX IF NOT EXISTS jobs_due ON collection_jobs(state,due);
            """)
            db.execute("BEGIN IMMEDIATE")
            stock.setup(db)

    def rows(self):
        with closing(connect(self.path)) as db:
            db.row_factory=sqlite3.Row
            rows=[dict(r) for r in db.execute("""SELECT id,serial,plan,interval_min,state,due,message,run,
                  count,screens,started,ended FROM collection_jobs
                  ORDER BY state IN ('running','stopping') DESC, state IN ('waiting','queued','paused') DESC,id DESC""")]
            checkpoints=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='checkpoints'").fetchone()
            for r in rows:
                r["plan"]=json.loads(r["plan"])
                if r["state"] in ("queued","waiting","retry","running"):
                    r["plan"]=collection_plan(r["plan"])
                if checkpoints and r["run"] and r["plan"]["kind"]=="search":
                    saved=db.execute("SELECT filters FROM checkpoints WHERE run=?",(r["run"],)).fetchone()
                    if saved:
                        header=json.loads(saved[0])
                        if "筛选" in header and "重置" in header:
                            r["phone_chips"]=header[header.index("筛选")+1:header.index("重置")]
        return rows

    def add(self,serial,plan,minutes):
        plan=collection_plan(plan)
        if type(minutes)!=int or minutes not in (0,15,30,60,120,240,720,1440):
            raise ValueError("请选择采集间隔")
        with closing(connect(self.path)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            raw=json.dumps(plan,ensure_ascii=False,sort_keys=True)
            if db.execute("""SELECT 1 FROM collection_jobs WHERE serial=? AND plan=? AND
                interval_min=? AND state IN ('queued','running','waiting','stopping')""",
                (serial,raw,minutes)).fetchone():
                raise ValueError("这部手机已存在相同任务")
            return db.execute("""INSERT INTO collection_jobs(serial,plan,interval_min,state,due)
                VALUES(?,?,?,'queued',?)""",(serial,raw,minutes,time.time())).lastrowid

    def change(self,jid,action):
        if type(jid)!=int or action not in ("stop","resume","dismiss"):
            raise ValueError("任务操作无效")
        with self.guard,closing(connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT state FROM collection_jobs WHERE id=?",(jid,)).fetchone()
            if not row:
                raise ValueError("任务不存在")
            state=row[0]
            if action=="dismiss" and state in ("done","failed","paused"):
                db.execute("DELETE FROM collection_jobs WHERE id=?",(jid,))
            elif action=="resume" and state in ("paused","done","failed"):
                db.execute("UPDATE collection_jobs SET state='queued',due=?,message='' WHERE id=?",(time.time(),jid))
            elif action=="stop" and state in ("queued","waiting","running"):
                if jid in self.active:
                    self.active[jid].set()
                db.execute("UPDATE collection_jobs SET state=?,due=NULL WHERE id=?",
                           ("stopping" if state=="running" else "paused",jid))
            else:
                raise ValueError("任务状态已变化，请刷新")

    def claim(self):
        now=time.time()
        with closing(connect(self.path)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""UPDATE collection_jobs SET state='paused',message='上次进程中断，需手动恢复',due=NULL
                WHERE state IN ('running','stopping') AND heartbeat<?""",(now-90,))
            row=db.execute("""SELECT id,serial,plan FROM collection_jobs j
                WHERE state IN ('queued','waiting') AND due<=? AND NOT EXISTS(
                SELECT 1 FROM collection_jobs k WHERE k.serial=j.serial AND k.state IN ('running','stopping'))
                ORDER BY due,id LIMIT 1""",(now,)).fetchone()
            if not row:
                return
            db.execute("""UPDATE collection_jobs SET state='running',started=?,ended=NULL,heartbeat=?,
                owner=?,count=0,screens=0,run='',message='正在核对手机',due=NULL WHERE id=?""",
                (now,now,self.owner,row[0]))
            return row[0],row[1],collection_plan(json.loads(row[2]))

    def work(self,jid,serial,plan,stop):
        def progress(run,count,n):
            with closing(connect(self.path)) as db,db:
                db.execute("""UPDATE collection_jobs SET run=?,count=?,screens=?,message='采集中'
                     WHERE id=? AND owner=?""",(run,count,n,jid,self.owner))
        failed=True
        try:
            msg=self.runner(serial,plan,stop,progress,self.path)
            failed=False
        except (ValueError,RuntimeError) as exc:
            msg=str(exc)[:200]
        except Exception as exc:
            msg="采集异常，请检查数据库、设备和输出目录（"+type(exc).__name__+"）"
        with self.guard:
            try:
                with closing(connect(self.path)) as db,db:
                    db.execute("BEGIN IMMEDIATE")
                    row=db.execute("SELECT interval_min,state FROM collection_jobs WHERE id=? AND owner=?",
                                   (jid,self.owner)).fetchone()
                    if not row or row[1] not in ("running","stopping"):
                        return
                    minutes,state=row
                    now=time.time()
                    if stop.is_set() or state=="stopping":
                        end="paused"
                        msg="已停止，保留已采集记录"
                    elif minutes:
                        end="waiting"
                        if failed:
                            msg="本轮未完成，下次按计划重试。"+msg
                    else:
                        end="failed" if failed else "done"
                    db.execute("""UPDATE collection_jobs SET state=?,message=?,ended=?,due=?,owner=NULL
                        WHERE id=?""",(end,msg,now,now+minutes*60 if end=="waiting" else None,jid))
            finally:
                self.active.pop(jid,None)

    def tick(self):
        with self.guard:
            if self.active:
                with closing(connect(self.path)) as db,db:
                    db.execute("UPDATE collection_jobs SET heartbeat=? WHERE owner=?",(time.time(),self.owner))
                    for jid,stop in self.active.items():
                        if not db.execute("SELECT 1 FROM collection_jobs WHERE id=? AND owner=? AND state='running'",
                                          (jid,self.owner)).fetchone():
                            stop.set()
            while not self.exit.is_set() and len(self.active)<8:
                row=self.claim()
                if not row:
                    break
                stop=self.active[row[0]]=threading.Event()
                threading.Thread(target=self.work,args=(*row,stop),daemon=False).start()

    def start(self):
        def loop():
            while not self.exit.is_set():
                try:
                    self.tick()
                except sqlite3.Error:
                    print("任务队列暂时忙，将重试",flush=True)
                self.exit.wait(2)
        self.thread=threading.Thread(target=loop,daemon=True)
        self.thread.start()

    def shutdown(self):
        self.exit.set()
        with self.guard:
            for stop in self.active.values():
                stop.set()

    def handle(self,args):
        if not isinstance(args,dict):
            raise ValueError("需要任务参数")
        action=args.get("action")
        if action=="preview":
            notices=[]
            plan=parse(args.get("text"),args.get("model",""),notices=notices)
            return {"plan":plan,"notice":"".join(notices),"policy":stock.policy(plan)}
        if action=="add":
            serial=args.get("serial")
            if serial not in phones():
                raise ValueError("请选择在线且已授权的手机")
            return {"id":self.add(serial,args.get("plan"),args.get("minutes"))}
        self.change(args.get("id"),action)
        return {"ok":True}
