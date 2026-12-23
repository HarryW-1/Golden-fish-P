"""No ADB, network or persistent database required."""
import sqlite3
import tempfile
import threading
import time
import unittest
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from gf_jobs import Queue
from gf_feed import enter
from gf_plan import parse,validate
from gf_finder import inventory
from gf_identity import detail_times
from gf_locate import lookup
from gf_output import Run
from gf_sightings import save
from test_identity import pair,node


class Cases(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder=Path(temp.name)
        self.db=self.folder/"history.sqlite3"

    def test_plan(self):
        p=parse("帮我采集南京两年内的奔驰C级，里程3万公里以内")
        self.assertEqual((p["query"],p["city"],p["ranges"]),("奔驰C级","南京",{"里程":("0","3"),"车龄":("0","2")}))
        self.assertEqual(parse("采集5年以内的宝马5系，价格26到28万")["ranges"]["价格"],("26","28"))
        for bad in ("三年内的奥迪A6L和宝马5系","付款","全国新到200条"):
            with self.assertRaises(ValueError):
                parse(bad)
        with self.assertRaises(ValueError):
            validate(dict(kind="feed",tap=[0,0]))

    def test_queue_shows_actual_phone_filters_separately(self):
        q=Queue(self.db)
        plan=parse("全国凯迪拉克CT6 25款及之后的款")
        def old_run(serial,task,stop,progress,path):
            run=Run(path.parent)
            run.record(replace(pair(),filters=("全国","排序","品牌","价格","筛选","凯迪拉克CT6","新到","重置")),1,0,0)
            run.finish("已到底")
            progress(run.id,2,1)
            return "已到底"
        q.runner=old_run
        q.add("A",plan,0)
        q.work(*q.claim(),threading.Event())
        row=q.rows()[0]
        self.assertEqual(row["phone_chips"],["凯迪拉克CT6","新到"])
        self.assertEqual(row["plan"],plan)

    def test_carousel_range_is_not_mileage(self):
        from gf_cards import parse_page
        from test_gf import fixture,TITLE,BODY
        tree=fixture(TITLE+"\n"+BODY)
        node(tree,"6.88万\n比亚迪 宋Pro新能源 2022款 DM-i 110公里","[0,140][492,460]")
        self.assertEqual(parse_page(tree).rejected,[])
        self.assertEqual(len(parse_page(tree).cars),1)

    def test_per_serial_lock(self):
        import gf_device as d
        with patch.object(d,"ROOT",self.folder),patch.object(d,"phones",return_value=["A","B"]):
            with d.phone_session("A"):
                with self.assertRaisesRegex(RuntimeError,"已有"):
                    with d.phone_session("A"):
                        pass
                with d.phone_session("B"):
                    self.assertEqual(d._serial.get(),"B")
                self.assertEqual(d._serial.get(),"A")
            with self.assertRaisesRegex(RuntimeError,"离线"):
                with d.phone_session("C"):
                    pass

    def test_schedule_survives_restart(self):
        q=Queue(self.db,lambda *a:"ok")
        jid=q.add("A",parse("全国新到30条"),60)
        q.work(*q.claim(),threading.Event())
        due=q.rows()[0]["due"]
        restored=Queue(self.db)
        self.assertIsNone(restored.claim())
        with patch("gf_jobs.time.time",return_value=due+1):
            self.assertEqual(restored.claim()[0],jid)
            self.assertIsNone(restored.claim())

    def test_national(self):
        self.assertEqual(parse("新到页面最新车源"),dict(kind="feed",count=30,city="全国"))
        self.assertEqual(validate(dict(kind="feed",city="南京"))["city"],"全国")
        with patch("gf_feed.Form") as form,patch("gf_feed.home",return_value=True), \
             patch("gf_feed.move_home"),patch("gf_feed.feed_tab"),patch("gf_feed.time.sleep"):
            from unittest.mock import Mock
            d=Mock()
            d.read.return_value.filters=("杭州","排序")
            with self.assertRaisesRegex(RuntimeError,"全国"):
                enter(d)
            form.return_value.city.assert_called_once_with("全国")

    def test_detail_clock(self):
        tree=ET.Element("hierarchy")
        c=pair().cars[0]
        original=c.timestamp
        future="2026-12-23 10:30:42"
        node(tree,"发布时间:\n"+original,"[101,1742][720,1862]")
        node(tree,"更新时间：\n"+future,"[720,1742][1339,1862]")
        self.assertEqual(detail_times(tree),(original,future))
        run=Run(self.folder)
        run.record(replace(pair(),filters=("杭州","排序","品牌","价格","筛选","宝马5系","重置")),1,0,0)
        run.finish("已到底")
        save(self.db,"12345678",c,"locate",detail_times(tree))
        row=inventory(self.db)[0][0]
        self.assertEqual((row["published_at"],row["time"]),(original,future))
        args=dict(id=row["id"],run=row["run"])
        target,_,code,_=lookup(args,self.db,with_sort=True)
        self.assertEqual((target.timestamp,code),(future,"12345678"))
        self.assertEqual(lookup(args,self.db)[0].timestamp,original)
        save(self.db,"99999999",c,"locate",(original,future))
        self.assertEqual(inventory(self.db)[0][0]["time"],original)

    def test_publication_time_for_lookup(self):
        c=replace(pair().cars[0],code="12345678")
        later="2026-12-23 10:30:42"
        for order,extra in (("最新发布",()),("排序",("新到",))):
            run=Run(self.folder)
            header=("全国",order,"品牌","价格","筛选","宝马5系",*extra,"重置")
            run.record(replace(pair(),cars=[c],filters=header),1,0,0)
            run.finish("增量完成" if extra else "已到底")
            save(self.db,c.code,c,"collect",(c.timestamp,later))
            row=inventory(self.db)[0][0]
            self.assertEqual((row["time"],row["updated_at"]),(c.timestamp,later))
            target,_,_,sort=lookup(dict(id=row["id"],run=row["run"]),self.db,with_sort=True)
            self.assertEqual((target.timestamp,sort),(c.timestamp,"最新发布"))

    def test_two_phones(self):
        barrier=threading.Barrier(2,timeout=6)
        release=threading.Event()
        self.addCleanup(release.set)
        started=threading.Event()
        def simulate(serial,plan,stop,update,db):
            barrier.wait()
            started.set()
            release.wait(6)
            update("job-"+serial,30,10)
            return "ok"
        q=Queue(self.db,simulate)
        p=parse("新到30条")
        q.add("A",p,60)
        same=q.add("A",parse("宝马5系"),0)
        q.add("B",p,0)
        q.tick()
        self.assertTrue(started.wait(7))
        self.assertEqual(sorted(r["state"] for r in q.rows()),["queued","running","running"])
        q.change(same,"stop")
        release.set()
        for _ in range(100):
            if not q.active:break
            time.sleep(.025)
        self.assertEqual(sorted(r["state"] for r in q.rows()),["done","paused","waiting"])
        j=next(r for r in q.rows() if r["state"]=="waiting")
        self.assertEqual(j["due"]-j["ended"],3600)
        q.change(j["id"],"stop")
        self.assertIsNone(q.claim())
        q.change(same,"resume")
        self.assertEqual(q.claim()[0],same)
        self.assertIsNone(q.claim())

    def test_concurrent_writes(self):
        q=Queue(self.db)
        def record(i):
            run=Run(self.folder)
            p=pair()
            run.record(p,1,0,0)
            for n in range(8):
                save(self.db,str(100000+i),p.cars[0],"collect")
            run.finish("已到底")
            return run.id
        with ThreadPoolExecutor(max_workers=6) as workers:
            ids=list(workers.map(record,range(6)))
        self.assertEqual(len(set(ids)),6)
        with closing(sqlite3.connect(self.db)) as db:
            for table,n in [("runs",6),("observations",6),("listing_sightings",48),("listing_numbers",6)]:
                self.assertEqual(db.execute("SELECT count(*) FROM "+table).fetchone()[0],n)
            self.assertEqual(db.execute("pragma integrity_check").fetchone()[0],"ok")
            self.assertEqual(db.execute("pragma journal_mode").fetchone()[0],"wal")

    def test_national_increment(self):
        for i in range(2):
            run=Run(self.folder)
            p=pair()
            p.cars[0]=replace(p.cars[0],city="南京" if i else "杭州")
            run.record(p,1,0,0)
            run.keep_latest(1)
            run.finish("增量完成")
        self.assertEqual(len(inventory(self.db)[0]),2)
        with closing(sqlite3.connect(self.db)) as db,db:
            for table in ("observations","runs"):
                db.execute("UPDATE "+table+" SET run='20010101_000000_000000' WHERE run=?",(run.id,))
        self.assertEqual(len(inventory(self.db)[0]),1)
        self.assertEqual(len(inventory(self.db,"history")[0]),2)
