"""Offline integration tests. No device, network, production queue or credentials."""
from contextlib import closing
from dataclasses import replace
from datetime import datetime
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch, Mock
import time

from gf_alerts import notify
from gf_finder import inventory,search
from gf_jobs import Queue,execute
from gf_output import Run
from gf_plan import parse
from gf_sync import ARRIVAL_WINDOW,Boundary,choose,preview
from test_identity import pair


class Refresh(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"history.sqlite3"
        self.q=Queue(self.path)
        self.plan=parse("全国宝马5系")
        self.page=replace(pair(),filters=("全国","最新发布","品牌","价格","筛选","宝马5系","重置"))
        self.cars=[replace(self.page.cars[0],km=1000+i,timestamp=f"2026-12-21 09:01:{i:02d}",
                          info=f"2026-12-21 09:01:{i:02d}") for i in range(12)]

    def save(self,cars,base=None,total=None,age=0):
        run=Run(self.path.parent)
        run.started-=int(age*1e9)
        run.plan=self.plan
        run.expected=len(cars) if total is None else total
        run.delta_base=base
        run.record(replace(self.page,cars=cars),1,0,0)
        run.finish("增量完成" if base else "已到底")
        return run.id

    def test_scope_and_clock(self):
        self.assertEqual(preview(self.path,self.plan,4)["mode"],"full")
        base=self.save(self.cars[:10])
        with closing(sqlite3.connect(self.path)) as db:
            stamp=db.execute("SELECT started_ns FROM gf_refresh_start WHERE run=?",(base,)).fetchone()[0]/1e9
        self.assertEqual(choose(self.path,self.plan,4,stamp+ARRIVAL_WINDOW-.1).mode,"arrivals")
        self.assertEqual(choose(self.path,self.plan,4,stamp+ARRIVAL_WINDOW).mode,"delta")
        self.assertEqual(choose(self.path,self.plan,4,stamp+86400).cars,self.cars[9:1:-1])
        self.save(self.cars[9:],base)
        self.assertEqual(choose(self.path,self.plan,4,stamp+86400).cars,self.cars[11:3:-1])
        for query in ("杭州宝马5系","全国宝马5系，1年内","全国宝马5系 2025款","全国奔驰C级"):
            self.assertEqual(preview(self.path,parse(query),4)["mode"],"full")
        self.assertFalse(choose(self.path,self.plan,0)[1])
        self.assertFalse(choose(self.path,self.plan,4,stamp+4*86400)[1])
        self.assertTrue(choose(self.path,self.plan,4,stamp+4*86400-1)[1])

    def test_partial_and_small_batches(self):
        self.save(self.cars[:3],total=7)
        self.assertFalse(choose(self.path,self.plan,4)[1])
        self.save(self.cars[:3],age=86400)
        self.assertEqual(len(choose(self.path,self.plan,4)[1]),3)

    def test_tagged_result_and_zero_never_replace_full(self):
        base=self.save(self.cars[:10])
        with patch("gf_jobs.phone_session"),patch("gf_jobs.Form") as form,patch("gf_jobs.Device") as device:
            chips=("全国","排序","品牌","价格","筛选","宝马5系","新到","重置")
            form.return_value.apply.return_value=(["宝马5系","新到"],2)
            device.return_value.read.return_value=replace(self.page,cars=self.cars[11:9:-1],filters=chips)
            msg=execute("A",self.plan,Event(),Mock(),self.path)
            self.assertIn("新到标签",msg)
            form.return_value.sort_by.assert_called_once_with("排序")
            self.assertTrue(form.return_value.apply.call_args.kwargs["arrivals"])
            form.return_value.apply.return_value=(["宝马5系","新到"],0)
            with patch("gf_jobs.stock.zero") as zero:
                self.assertIn("未累计缺失",execute("A",self.plan,Event(),Mock(),self.path))
                zero.assert_not_called()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT max(misses) FROM gf_stock").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT base FROM gf_refresh WHERE mode='delta'").fetchone()[0],base)
        self.assertEqual(choose(self.path,self.plan,4).base,base)

    def test_bad_tag_count_and_default_sort(self):
        latest=self.page
        self.page=replace(latest,filters=tuple("排序" if k=="最新发布" else k for k in latest.filters))
        self.save(self.cars[:10])
        self.assertEqual(choose(self.path,self.plan,4).mode,"full")
        self.page=latest
        self.save(self.cars[:10])
        with patch("gf_jobs.phone_session"),patch("gf_jobs.Form") as form,patch("gf_jobs.Device") as device:
            chips=("全国","排序","品牌","价格","筛选","宝马5系","新到","重置")
            form.return_value.apply.return_value=(["宝马5系","新到"],3)
            device.return_value.read.return_value=replace(self.page,cars=self.cars[11:9:-1],filters=chips)
            with self.assertRaisesRegex(RuntimeError,"数量不一致"):
                execute("A",self.plan,Event(),Mock(),self.path)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertFalse(db.execute("SELECT 1 FROM gf_refresh WHERE mode='delta'").fetchone())

    def test_national_supersedes_only_same_regional_scope(self):
        latest=self.page
        national,self.plan=self.plan,None
        self.page=replace(latest,filters=("杭州","排序","品牌","价格","筛选","宝马5系","重置"))
        old=self.save([replace(self.cars[0],timestamp="2026-12-21 10:00:00")])
        self.page=replace(latest,filters=("杭州","排序","品牌","价格","筛选","宝马5系","0-1年","重置"))
        narrow=self.save([self.cars[2]])
        self.page=latest
        self.plan=national
        new=self.save([self.cars[0]])
        self.assertEqual({x["run"] for x in inventory(self.path)[1]},{narrow,new})
        self.assertIn(old,{x["run"] for x in inventory(self.path,"history")[1]})

    def test_exact(self):
        c=self.cars[0]
        for props in (dict(title=c.title+"改"),dict(year=2024),dict(city="南京"),dict(km=1982),
                      dict(price=18),dict(timestamp=self.cars[1].timestamp),dict(tags="置顶"),dict(tags="推荐")):
            self.assertFalse(Boundary([c]).check(replace(self.page,cars=[replace(c,**props)]),0))
        self.assertFalse(Boundary([replace(c,code="111")]).check(replace(self.page,cars=[replace(c,code="112")]),0))
        self.assertFalse(Boundary([c]).check(replace(self.page,cars=self.cars[:3]),0))
        self.assertTrue(Boundary([c]).check(replace(self.page,cars=self.cars[2::-1]),0))
        with self.assertRaises(RuntimeError):
            Boundary([c]).check(pair(),0)

    def test_real_scan(self):
        base=self.save(self.cars[:10],age=86400)
        with patch("gf_jobs.phone_session"),patch("gf_jobs.Form") as form,patch("gf_jobs.Device") as device:
            form.return_value.apply.return_value=(["宝马5系"],12)
            device.return_value.read.return_value=replace(self.page,cars=self.cars[11:8:-1],bottom=False)
            msg=execute("A",self.plan,Event(),Mock(),self.path)
            self.assertIn("增量完成",msg)
            self.assertIn("未累计缺失",msg)
            device.return_value.swipe.assert_not_called()
            form.return_value.sort_by.assert_called_with("最新发布")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT max(misses) FROM gf_stock").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT base FROM gf_refresh WHERE mode='delta'").fetchone()[0],base)
        with patch("gf_finder.time.time",return_value=time.time()+2*86400):
            self.assertEqual(search(path=self.path)["total"],12)
        self.save(self.cars[:10])
        self.assertEqual(len([r for r in inventory(self.path)[0] if r["misses"]==1]),2)
        self.save(self.cars[:10])
        self.assertEqual(search(path=self.path)["total"],10)

    def test_no_match_full(self):
        base=self.save(self.cars[:2],age=86400)
        with patch("gf_jobs.phone_session"),patch("gf_jobs.Form") as form,patch("gf_jobs.Device") as device:
            form.return_value.apply.return_value=(["宝马5系"],2)
            device.return_value.read.return_value=replace(self.page,cars=self.cars[4:2:-1])
            msg=execute("A",self.plan,Event(),Mock(),self.path)
            self.assertIn("已到底",msg)
            self.assertIn("首次缺失 2",msg)
            self.assertNotEqual(choose(self.path,self.plan,4)[0],base)

    def test_hold_move_restart(self):
        q=self.q
        a,b,c=[q.add("A",parse(model),0,hold=True) for model in ("宝马5系","奔驰C级","奥迪A6L")]
        d=q.add("B",self.plan,0)
        with self.assertRaises(ValueError):
            q.move(d,a,"after")
        self.assertEqual(q.claim()[0],d)
        self.assertIsNone(q.claim())
        q.move(b,a,"before")
        q.handle(dict(action="move",id=a,target=c,side="after"))
        q=Queue(self.path)
        self.assertEqual([r["id"] for r in q.rows() if r["serial"]=="A"],[b,c,a])
        self.assertIsNone(q.claim())
        q.hold("A",False)
        q.runner=lambda *args:"ok"
        for jid in (b,c,a):
            entry=q.claim()
            self.assertEqual(entry[0],jid)
            with self.assertRaises(ValueError):
                q.move(b,c,"after")
            q.work(*entry,Event())

    def test_retry_blocks_only_its_phone_and_notifies_once(self):
        q=self.q
        first=q.add("A",self.plan,60,retry_sec=10,retries=2)
        other=q.add("A",parse("奥迪A6L"),0)
        q.runner=Mock(side_effect=RuntimeError("设备离线"))
        now=time.time()+1
        with patch("gf_jobs.time.time",return_value=now) as clock,patch("gf_alerts.configured",return_value=True),patch("gf_alerts.notify",return_value="邮件已提交") as mail:
            for i in range(3):
                q.work(*q.claim(),Event())
                row=next(j for j in q.rows() if j["id"]==first)
                self.assertEqual(row["failures"],i+1)
                if i<2:
                    self.assertEqual(row["due"],clock.return_value+10)
                    self.assertIsNone(q.claim())
                    mail.assert_not_called()
                    clock.return_value+=10
                else:
                    self.assertEqual(row["state"],"failed")
                    self.assertEqual(row["alert"],"邮件已提交")
            mail.assert_called_once_with(first,3)
            self.assertEqual(q.claim()[0],other)
            q.change(first,"resume")
            self.assertEqual(next(j for j in q.rows() if j["id"]==first)["failures"],0)

    def test_success_resets_and_stop_does_not_retry(self):
        q=self.q
        q.add("A",self.plan,15,retries=2,retry_sec=5)
        q.runner=Mock(side_effect=[RuntimeError("offline"),"ok"])
        with patch("gf_jobs.time.time",return_value=time.time()+1) as clock:
            q.work(*q.claim(),Event())
            clock.return_value+=5
            q.work(*q.claim(),Event())
            self.assertEqual((q.rows()[0]["state"],q.rows()[0]["failures"]),("waiting",0))
            clock.return_value+=900
            stop=Event()
            stop.set()
            q.work(*q.claim(),stop)
            self.assertEqual(q.rows()[0]["state"],"paused")

    def test_tls_no_secret_in_message(self):
        with patch.dict("os.environ",{"GF_SMTP_HOST":"example.invalid","GF_SMTP_USER":"sender@example.invalid",
                              "GF_SMTP_PASSWORD":"dummy-local","GF_SMTP_TO":"target@example.invalid","GF_SMTP_PORT":"465"}),patch("smtplib.SMTP_SSL") as smtp:
            client=smtp.return_value
            client.send_message.return_value={}
            self.assertEqual(notify(4,3),"邮件已提交")
            self.assertNotIn("dummy-local",str(client.send_message.call_args))
            smtp.side_effect=OSError("private")
            self.assertNotIn("private",notify(4,3))
