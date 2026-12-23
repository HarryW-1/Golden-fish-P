"""Persistent local collection queue. One running job per device, short SQLite writes."""
import json
import sqlite3
import threading
import time
import uuid
import gf_colors
import gf_alerts
import gf_sync
import gf_availability as stock
from contextlib import closing
from pathlib import Path

from gf_device import Device, phones, phone_session
from gf_form import Form
from gf_output import Run
from gf_plan import collection_plan, parse, year_label
from gf_sightings import DEFAULT_DB,connect
from gf_feed import collect_prefix
from gf_numbers import finish_numbers
from collect import scan


def execute(serial,plan,stop,update,db_path,*,full_days=4,set_mode=None):
    plan=collection_plan(plan)
    started=time.time_ns()
    start=time.monotonic()
    with phone_session(serial,stop):
        device=Device(adaptive=True)
        device.history_path=db_path
        device.read_source="collect"
        feed=plan["kind"]=="feed"
        total=None
        boundary=None
        arrivals=False
        if not feed:
            decision=gf_sync.choose(db_path,plan,full_days)
            arrivals=decision.mode=="arrivals"
            with device.reader(True,form=True):
                form=Form(device)
                form.city(plan["city"])
                form.expected_city=plan["city"]
                args=(plan["query"],plan["ranges"],plan["options"])
                if arrivals:
                    # Remove any inherited sorting. The tag supplies its own order.
                    form.sort_by("排序")
                    verified,total=form.apply(*args,arrivals=True)
                    if "新到" not in verified:
                        raise RuntimeError("未核实新到标签，已停止增量采集")
                else:
                    verified,total=form.apply(*args)
                verified.append(plan["city"])
                if total!=0 and not arrivals:
                    form.sort_by("最新发布")
                    verified.append("最新发布")
                if decision.cars and total!=0:
                    boundary=gf_sync.Boundary(decision.cars)
            if total==0:
                device.check()
                if arrivals:
                    return "新到增量 0 条，保留上次可靠采集时间，未累计缺失"
                return "平台明确返回 0 条，未替换旧批次。"+stock.zero(db_path,plan,started)
        run=Run(db_path.parent)
        run.plan,run.expected,run.started=plan,total,started
        status="增量未完成" if feed or boundary or arrivals else "未完成"
        bounds=plan.get("model_year")
        screens=0
        def progress(count,n):
            nonlocal screens
            screens=n
            update(run.id,count,n)
        try:
            if set_mode:
                set_mode("全国新到" if feed else "新到增量" if arrivals else
                         f"增量比对 · 最近 {len(boundary.keys)} 台" if boundary else "全量采集")
            progress(0,0)
            with device.reader(True,form=feed):
                if feed:
                    result=collect_prefix(device,run,start,plan["count"],progress)
                else:
                    result=scan(device,run,start,max(300,(total or 0)+10),verified,progress=progress,
                                model_year=bounds,boundary=boundary)
                    if boundary and boundary.hit:
                        run.delta_base=decision.base
                    from auto_search import audit
                    if audit(run.items.values(),plan["ranges"]):
                        raise RuntimeError("发现范围外数据，请核对筛选")
                    if not run.delta_base and total is not None and len(run.items)+run.merged!=total:
                        raise RuntimeError("数量不一致，保留部分结果供核对")
                    if arrivals:
                        if total is None or run.rejected:
                            raise RuntimeError("新到增量未通过数量或解析核验，保留上次采集时间")
                        run.delta_base=decision.base
                        result="增量完成，新到标签"+result
            if not feed:
                result+=finish_numbers(device,run)
            if bounds:
                scanned=len(run.items)+run.merged
                run.keep_model_year(bounds)
                progress(len(run.items),screens)
                result+=f"，列表读取 {scanned} 条，{year_label(bounds)}匹配 {len(run.items)} 条，缺年款待复核 {len(run.unrated)} 条"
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
            gf_sync.setup(db)
            db.execute("CREATE TABLE IF NOT EXISTS queue_hold(serial TEXT PRIMARY KEY)")
            columns={r[1] for r in db.execute("PRAGMA table_info(collection_jobs)")}
            for key,spec in (("priority","INTEGER"),("failures","INTEGER DEFAULT 0"),
                             ("retry_sec","INTEGER DEFAULT 30"),("retries","INTEGER DEFAULT 2"),
                             ("full_days","INTEGER DEFAULT 0"),("alert","TEXT DEFAULT ''")):
                if key not in columns:
                    db.execute(f"ALTER TABLE collection_jobs ADD COLUMN {key} {spec}")
            db.execute("UPDATE collection_jobs SET priority=id WHERE priority IS NULL")

    def dashboard(self):
        with closing(connect(self.path)) as db:
            held=[r[0] for r in db.execute("SELECT serial FROM queue_hold")]
        return dict(jobs=self.rows(),held=held,mail=gf_alerts.configured())

    def hold(self,serial,value):
        with closing(connect(self.path)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            if not isinstance(serial,str) or not db.execute(
                    "SELECT 1 FROM collection_jobs WHERE serial=?",(serial,)).fetchone():
                raise ValueError("未知设备")
            if value:
                db.execute("INSERT OR IGNORE INTO queue_hold VALUES(?)",(serial,))
            else:
                db.execute("DELETE FROM queue_hold WHERE serial=?",(serial,))

    def move(self,jid,target,side):
        if type(jid)!=int or type(target)!=int or jid==target or side not in ("before","after"):
            raise ValueError("排序参数无效")
        with closing(connect(self.path)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            ids=[r[0] for r in db.execute("""SELECT id FROM collection_jobs WHERE state='queued'
                AND serial=(SELECT serial FROM collection_jobs WHERE id=?) ORDER BY priority,id""",(jid,))]
            if jid not in ids or target not in ids:
                raise ValueError("只能调整同一手机尚未开始的任务，请刷新队列")
            ids.remove(jid)
            ids.insert(ids.index(target)+(side=="after"),jid)
            db.executemany("UPDATE collection_jobs SET priority=? WHERE id=?",enumerate(ids,1))

    @staticmethod
    def tail(db):
        return db.execute("SELECT coalesce(max(priority),0)+1 FROM collection_jobs").fetchone()[0]

    def rows(self):
        with closing(connect(self.path)) as db:
            db.row_factory=sqlite3.Row
            rows=[dict(r) for r in db.execute("""SELECT id,serial,plan,interval_min,state,due,message,run,
                  count,screens,started,ended,failures,retries,retry_sec,full_days,alert FROM collection_jobs
                  ORDER BY serial,CASE state WHEN 'running' THEN 0 WHEN 'stopping' THEN 0
                  WHEN 'retry' THEN 1 WHEN 'queued' THEN 2 WHEN 'waiting' THEN 3
                  WHEN 'failed' THEN 4 WHEN 'paused' THEN 5 ELSE 6 END,
                  CASE WHEN state='queued' THEN priority WHEN state='waiting' THEN due ELSE -id END,id""")]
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
                            if "新到" in r["phone_chips"]:
                                r["tagged_delta"]=r["message"]=="新到增量" or bool(db.execute(
                                    "SELECT 1 FROM gf_refresh WHERE run=? AND mode='delta'",(r["run"],)).fetchone())
        return rows

    def add(self,serial,plan,minutes,**settings):
        return self.enqueue(serial,plan,minutes,**settings)[0]

    def enqueue(self,serial,plan,minutes,*,full_days=4,retry_sec=30,retries=2,hold=False):
        if (type(retry_sec)!=int or not 1<=retry_sec<=86400 or type(retries)!=int
                or not 0<=retries<=20 or type(hold)!=bool):
            raise ValueError("重试间隔应为 1–86400 秒，重试次数应为 0–20 次")
        gf_sync.check_days(full_days)
        plan=collection_plan(plan)
        if type(minutes)!=int or minutes not in (0,15,30,60,120,240,720,1440):
            raise ValueError("请选择采集间隔")
        with closing(connect(self.path)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            if hold:
                db.execute("INSERT OR IGNORE INTO queue_hold VALUES(?)",(serial,))
            ids=[]
            due=time.time()
            for part in gf_colors.split(plan):
                raw=json.dumps(part,ensure_ascii=False,sort_keys=True)
                if db.execute("""SELECT 1 FROM collection_jobs WHERE serial=? AND plan=? AND
                    interval_min=? AND state IN ('queued','running','waiting','retry','stopping')""",
                    (serial,raw,minutes)).fetchone():
                    raise ValueError("这部手机已存在相同任务，本次未加入新任务")
                ids.append(db.execute("""INSERT INTO collection_jobs(serial,plan,interval_min,state,due,priority,
                    full_days,retry_sec,retries) VALUES(?,?,?,'queued',?,?,?,?,?)""",
                    (serial,raw,minutes,due,self.tail(db),full_days,retry_sec,retries)).lastrowid)
            return ids

    def change(self,jid,action):
        if type(jid)!=int or action not in ("stop","resume","dismiss"):
            raise ValueError("任务操作无效")
        with self.guard,closing(connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT state,serial FROM collection_jobs WHERE id=?",(jid,)).fetchone()
            if not row:
                raise ValueError("任务不存在")
            state=row[0]
            if action=="dismiss" and state in ("done","failed","paused"):
                db.execute("DELETE FROM collection_jobs WHERE id=?",(jid,))
                db.execute("""DELETE FROM queue_hold WHERE serial=? AND NOT EXISTS
                              (SELECT 1 FROM collection_jobs WHERE serial=?)""",(row[1],row[1]))
            elif action=="resume" and state in ("paused","done","failed"):
                if db.execute("""SELECT 1 FROM collection_jobs a JOIN collection_jobs b
                        ON a.serial=b.serial AND a.plan=b.plan AND a.interval_min=b.interval_min
                        WHERE a.id=? AND b.state IN ('queued','running','waiting','retry','stopping')""",(jid,)).fetchone():
                    raise ValueError("这部手机已存在相同任务")
                db.execute("""UPDATE collection_jobs SET state='queued',due=?,message='',priority=?,
                    failures=0,alert='',run='',count=0,screens=0 WHERE id=?""",(time.time(),self.tail(db),jid))
            elif action=="stop" and state in ("queued","waiting","running","retry"):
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
            due=db.execute("SELECT id FROM collection_jobs WHERE state='waiting' AND due<=? ORDER BY due,id",(now,)).fetchall()
            if due:
                tail=self.tail(db)
                db.executemany("UPDATE collection_jobs SET state='queued',priority=? WHERE id=?",
                               ((tail+i,r[0]) for i,r in enumerate(due)))
            row=db.execute("""SELECT id,serial,plan FROM collection_jobs j
                WHERE state IN ('queued','retry') AND due<=? AND serial NOT IN (SELECT serial FROM queue_hold)
                AND NOT EXISTS(SELECT 1 FROM collection_jobs k WHERE k.serial=j.serial AND
                  (k.state IN ('running','stopping') OR (k.state='retry' AND k.id!=j.id)))
                ORDER BY priority,id LIMIT 1""",(now,)).fetchone()
            if not row:
                return
            db.execute("""UPDATE collection_jobs SET state='running',started=?,ended=NULL,heartbeat=?,
                owner=?,count=0,screens=0,run='',message='正在核对手机',due=NULL WHERE id=?""",
                (now,now,self.owner,row[0]))
            return row[0],row[1],collection_plan(json.loads(row[2]))

    def work(self,jid,serial,plan,stop):
        label="采集中"
        def set_mode(value):
            nonlocal label
            label=value
        def progress(run,count,n):
            with closing(connect(self.path)) as db,db:
                db.execute("""UPDATE collection_jobs SET run=?,count=?,screens=?,message=?
                     WHERE id=? AND owner=?""",(run,count,n,label,jid,self.owner))
        failed=True
        try:
            if self.runner is execute:
                with closing(connect(self.path)) as db:
                    days=db.execute("SELECT full_days FROM collection_jobs WHERE id=?",(jid,)).fetchone()[0]
                msg=execute(serial,plan,stop,progress,self.path,full_days=days,set_mode=set_mode)
            else:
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
                    row=db.execute("SELECT interval_min,state,failures,retries,retry_sec FROM collection_jobs WHERE id=? AND owner=?",
                                   (jid,self.owner)).fetchone()
                    if not row or row[1] not in ("running","stopping"):
                        return
                    minutes,state,failures,retries,delay=row
                    now=time.time()
                    due=None
                    alert=""
                    if stop.is_set() or state=="stopping":
                        end="paused"
                        msg="已停止，保留已采集记录"
                    elif failed:
                        failures+=1
                        if failures<=retries:
                            end="retry"
                            due=now+delay
                        else:
                            end="failed"
                            alert="准备发送邮件" if gf_alerts.configured() else "仅本机提醒"
                    else:
                        failures=0
                        end="waiting" if minutes else "done"
                        if minutes:
                            due=now+minutes*60
                    db.execute("""UPDATE collection_jobs SET state=?,message=?,ended=?,due=?,owner=NULL,
                               failures=?,alert=? WHERE id=?""",(end,msg,now,due,failures,alert,jid))
            finally:
                self.active.pop(jid,None)
        if alert=="准备发送邮件":
            result=gf_alerts.notify(jid,failures)
            with closing(connect(self.path)) as db,db:
                db.execute("UPDATE collection_jobs SET alert=? WHERE id=? AND state='failed' AND ended=?",
                           (result,jid,now))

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
                self.exit.wait(1)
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
        if action=="move":
            self.move(args.get("id"),args.get("target"),args.get("side"))
            return {"ok":True}
        if action in ("hold","release"):
            self.hold(args.get("serial"),action=="hold")
            return {"ok":True}
        if action=="strategy":
            parts=gf_colors.split(collection_plan(args.get("plan")))
            previews=[gf_sync.preview(self.path,p,args.get("full_days",4)) for p in parts]
            return previews[0] if len(parts)==1 else {"parts":previews}
        if action=="reuse":
            from gf_reuse import reuse
            return reuse(args.get("plan"),path=self.path)["reuse"]
        if action=="preview":
            notices=[]
            plan=parse(args.get("text"),args.get("model",""),notices=notices)
            if plan["kind"]=="search":
                from gf_colors import FIELDS
                for k,name in FIELDS.items():
                    v=args.get(name,"")
                    if v:
                        if plan["options"].get(k,v)!=v:
                            raise ValueError(k+"与采集指令冲突，请核对")
                        plan["options"][k]=v
                plan=collection_plan(plan)
            return {"plan":plan,"notice":"".join(notices),"policy":stock.policy(plan)}
        if action=="add":
            serial=args.get("serial")
            if serial not in phones():
                raise ValueError("请选择在线且已授权的手机")
            ids=self.enqueue(serial,args.get("plan"),args.get("minutes"),
                         retry_sec=args.get("retry_sec",30),retries=args.get("retries",2),
                         full_days=args.get("full_days",4),hold=args.get("hold",False))
            return {"id":ids[0],"ids":ids}
        self.change(args.get("id"),action)
        return {"ok":True}
