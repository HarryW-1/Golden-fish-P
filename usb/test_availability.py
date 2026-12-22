"""No production database, no phone, no network calls."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace,asdict
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import Mock,patch

import gf_availability as stock
from gf_finder import search, freshness, run_time
from gf_jobs import Queue,execute
from gf_locate import walk,VerifiedAbsent,locate
from gf_output import Run
from gf_plan import parse
from gf_sightings import save,connect
from test_identity import pair


class Availability(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.db=self.root/"history.sqlite3"
        self.a=replace(pair().cars[0],code="90123456",km=8900)
        self.b=replace(self.a,km=7000,code="91234567",price=34.5)
        self.plan=parse("全国宝马5系")
        self.first=self.batch([self.a,self.b])
        self.args=dict(run=self.first.id,id=self.a.key())

    def batch(self,cars,plan=None,status="已到底",expected="auto",rejected=False,started=None):
        run=Run(self.root)
        if started:
            run.started=started
        run.plan=plan or self.plan
        run.expected=len(cars) if expected=="auto" else expected
        page=replace(pair(),cars=cars,filters=("全国","排序","品牌","价格","筛选","宝马5系","重置"),
                     rejected=["未知"] if rejected else [])
        run.record(page,1,0,0,preserve=True)
        if run.plan.get("model_year"):
            run.keep_model_year(run.plan["model_year"])
        run.finish(status)
        return run

    def find(self,scope="latest"):
        return search(path=self.db,scope=scope)

    def test_age_boundaries_and_no_ranking_penalty(self):
        t=run_time(self.first.id)
        for hours,seconds,level in [(24,0,"recent"),(72,0,"recent"),(72,1,"notice"),
                                    (168,0,"notice"),(168,1,"old"),(240,0,"old")]:
            info=freshness(t,t+hours*3600+seconds)
            self.assertEqual(info["age_level"],level)
            self.assertEqual(bool(info["age_note"]),level!="recent")
        self.assertEqual(freshness(0,t)["age_level"],"unknown")
        original=self.find()
        with patch("gf_finder.time.time",return_value=t+9*86400):
            older=self.find()
        self.assertEqual(older["recommendations"],original["recommendations"])
        self.assertEqual(older["median"],original["median"])
        self.assertTrue(all("9 天前" in r["age_note"] and not r["review"] for r in older["rows"]))

    def test_only_matching_quote_refreshes_age(self):
        t=run_time(self.first.id)
        self.batch([self.b])
        save(self.db,self.a.code,replace(self.a,price=19),"locate")
        with closing(connect(self.db)) as db,db:
            db.execute("UPDATE listing_sightings SET checked_utc=datetime(?, 'unixepoch')",(t+9*86400,))
        def level():
            with patch("gf_finder.time.time",return_value=t+10*86400):
                return next(r["age_level"] for r in self.find("history")["rows"] if r["id"]==self.a.key())
        self.assertEqual(level(),"old")
        save(self.db,self.a.code,self.a,"locate")
        with closing(connect(self.db)) as db,db:
            db.execute("UPDATE listing_sightings SET checked_utc=datetime(?, 'unixepoch')",(t+9*86400,))
        self.assertEqual(level(),"recent")

    def test_two_independent_and_recovery(self):
        self.batch([self.b])
        pending=self.find("pending")
        self.assertEqual(pending["rows"][0]["misses"],1)
        self.assertEqual(pending["recommendations"],[])
        self.assertIsNone(pending["median"])
        self.assertEqual(self.find()["total"],2)
        self.assertEqual(self.find()["recommendations"],[self.b.key()])
        self.batch([self.b])
        self.assertEqual(self.find()["total"],1)
        self.assertEqual(self.find("history")["total"],2)
        self.assertEqual(self.find("history")["recommendations"],[self.b.key()])
        gone=self.find("delisted")
        self.assertEqual(gone["rows"][0]["code"],self.a.code)
        self.assertTrue(gone["rows"][0]["second_miss"])
        self.assertFalse(gone["recommendations"])
        self.assertTrue((self.first.directory/"车源.csv").is_file())
        changed=replace(self.a,price=19.8,km=9200,timestamp="2026-12-22 09:01:01")
        current=self.batch([changed],parse("全国新到"),"增量完成")
        self.assertIn("重新出现 1",current.stock_summary)
        self.assertEqual(self.find("delisted")["total"],0)
        self.assertIn(changed.key(),self.find()["recommendations"])
        self.assertNotIn(self.a.key(),self.find("history")["recommendations"])

    def test_unrelated_and_incomplete_never_count(self):
        self.batch([self.b],status="未完成")
        self.batch([self.b],status="已到底，数量不一致")
        self.batch([self.b],expected=None)
        self.batch([self.b],rejected=True)
        self.batch([self.b],plan=parse("全国宝马5系 2024款"))
        for q in ("北京宝马5系","全国宝马5系，价格20到30万","全国宝马5系，1万公里内",
                  "全国宝马5系，黑色","全国新到"):
            self.batch([self.b],parse(q),"增量完成" if q=="全国新到" else "已到底")
        self.assertFalse(self.find("pending")["total"] or self.find("delisted")["total"])
        self.batch([self.b],parse("杭州宝马5系"))
        self.batch([self.b],parse("全国新到"),"增量完成")
        self.assertEqual(self.find("pending")["total"],1)
        self.batch([self.b])
        self.assertEqual(self.find("delisted")["total"],1)

    def test_missing_reset_and_wrong_code_not_restored(self):
        self.batch([self.b])
        self.batch([self.a,self.b])
        self.batch([self.b])
        self.assertEqual(self.find("pending")["total"],1)
        self.batch([self.b,replace(self.a,code="22233344")])
        self.assertEqual(self.find("delisted")["total"],1)
        save(self.db,"22233344",self.a,"locate")
        self.assertEqual(self.find("delisted")["total"],1)
        save(self.db,self.a.code,self.a,"locate")
        self.assertEqual(self.find("delisted")["total"],0)
        self.assertIn(self.a.key(),self.find()["recommendations"])

    def test_anonymous_price_change_and_ambiguous_repost(self):
        car=replace(self.a,km=2340,code="")
        self.batch([self.a,self.b,car])
        self.batch([self.a,self.b])
        self.batch([self.a,self.b,replace(car,price=23.2)])
        self.assertEqual(self.find("pending")["total"],0)
        self.assertFalse(self.find("delisted")["total"])
        later=replace(car,price=22,timestamp="2026-12-23 09:01:01")
        run=self.batch([self.a,self.b,later])
        self.assertIn("存疑 1",run.stock_summary)
        self.assertEqual(self.find("pending")["total"],0)

    def test_parallel_and_replay(self):
        t=time.time_ns()
        with ThreadPoolExecutor(max_workers=2) as pool:
            runs=list(pool.map(lambda i:self.batch([self.b],started=t),range(2)))
        self.assertEqual(self.find("pending")["total"],1)
        with closing(connect(self.db)) as db,db:
            for run in runs:
                got=stock.complete(db,run.id,run.items,self.plan,time.time_ns(),True)
                self.assertEqual(got,run.stock_summary)
            self.assertEqual(db.execute("SELECT count(*) FROM gf_stock_events").fetchone()[0],1)
        self.batch([self.b])
        self.assertEqual(self.find("delisted")["total"],1)

    def test_manual_and_age_boundary(self):
        a=replace(self.a,year=2024)
        p=parse("全国宝马5系 2年内")
        self.assertFalse(stock.covers(p,stock.signature(a),a.timestamp,2026))
        self.assertTrue(stock.covers(p,stock.signature(replace(a,year=2025)),a.timestamp,2026))
        r=Run(self.root)
        r.record(replace(pair(),cars=[self.b]),1,0,0)
        r.finish("已到底")
        self.assertEqual(self.find("pending")["total"],0)

    def test_zero_results_and_uncertain_year(self):
        unknown=replace(self.b,title="宝马 5系 运动版")
        self.batch([unknown],parse("全国宝马5系 26款"))
        self.assertFalse(self.find("pending")["total"])
        stock.zero(self.db,parse("全国宝马5系 26款"),time.time_ns())
        self.assertEqual(self.find("pending")["total"],2)
        stock.zero(self.db,parse("全国宝马5系 26款"),time.time_ns())
        self.assertEqual(self.find("delisted")["total"],2)

    def test_locate_absent_vs_indeterminate(self):
        mock=Mock()
        mock.read.return_value=replace(pair(),cars=[replace(self.b,title="其他 2024款")])
        with self.assertRaises(VerifiedAbsent):
            walk(mock,self.a,"",[],1)
        for total in (None,2):
            with self.assertRaises(RuntimeError) as ctx:
                walk(mock,self.a,"",[],total)
            self.assertNotIsInstance(ctx.exception,VerifiedAbsent)
        with patch("gf_device.phone_session"),patch("gf_locate.Device"),patch("gf_locate.Form") as form:
            form.return_value.apply.return_value=(["宝马5系"],0)
            with patch("gf_locate.parse_page",return_value=None),patch("gf_locate.hierarchy"):
                for step in (1,2):
                    result=locate(self.args,self.db)
                    self.assertEqual(result["status"],"absent")
                    self.assertIn(str(step)+"/2",result["message"])
        self.assertEqual(self.find("delisted")["total"],1)

    def test_queue_policy_and_job(self):
        q=Queue(self.db)
        for text,fragment in [("全国宝马5系","连续两次"),("全国宝马5系，1万公里内","不累计")]:
            self.assertIn(fragment,q.handle(dict(action="preview",text=text))["policy"])
        with patch("gf_jobs.phone_session"),patch("gf_jobs.Device"),patch("gf_jobs.Form") as form:
            form.return_value.apply.return_value=(["宝马5系"],0)
            result=execute("phone",self.plan,None,None,self.db)
            self.assertIn("首次缺失 2",result)
        self.assertEqual(self.find("pending")["total"],2)

    def test_migration_no_historical_penalty(self):
        old=self.root/"old.db"
        with closing(connect(old)) as db,db:
            db.execute("CREATE TABLE runs(run TEXT,filters TEXT,status TEXT)")
            db.execute("CREATE TABLE observations(run TEXT,fingerprint TEXT,payload TEXT)")
            for i in range(3):
                db.execute("INSERT INTO runs VALUES(?,?,?)",(str(i),"全国 排序 品牌 价格 筛选 宝马5系 重置","已到底"))
            db.execute("INSERT INTO observations VALUES(?,?,?)",("0",self.a.key(),json.dumps(asdict(self.a))))
        Queue(old)
        Queue(old)
        with closing(connect(old)) as db:
            self.assertEqual(db.execute("SELECT code,misses FROM gf_stock").fetchall(),[(self.a.code,0)])
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
