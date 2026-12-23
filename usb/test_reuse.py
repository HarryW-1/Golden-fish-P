"""Local reuse cannot touch ADB, credentials, collection or missing counters."""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from gf_jobs import Queue
from gf_output import Run
from gf_plan import parse
from gf_reuse import reuse
from test_identity import pair


class Reuse(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.path=self.root/"history.sqlite3"
        self.queue=Queue(self.path)
        self.a=replace(pair().cars[0],title="奥迪 2025款 A6L 3.0TFSI 55TFSI Quattro",
                       year=2026,km=12000,price=28,city="杭州",code="110001")
        self.b=replace(self.a,city="南京",km=22000,price=32,code="110002",
                       title="奥迪 2024款 A6L 2.0TFSI 45TFSI",year=2025)

    def batch(self,cars,city="全国",chips=(),bounds=None,status="已到底",plan=None):
        run=Run(self.root)
        run.expected=len(cars)
        run.plan=plan
        header=(city,"排序","品牌","价格","筛选","奥迪A6L",*chips,"重置")
        run.record(replace(pair(),cars=cars,filters=header),1,0,0)
        if bounds:
            run.keep_model_year(bounds)
        run.finish(status)
        return run.id

    def query(self,text,**kw):
        return reuse(parse(text),path=self.path,**kw)

    def test_no_side_effects(self):
        p=parse("全国奥迪A6L")
        with patch("gf_jobs.phones",side_effect=AssertionError),patch("gf_cloud.transmit",side_effect=AssertionError):
            self.assertEqual(self.queue.handle(dict(action="reuse",plan=p))["total"],0)
            self.batch([self.a,self.b])
            with closing(sqlite3.connect(self.path)) as db:
                before=list(db.iterdump())
                for i in range(2):
                    result=self.queue.handle(dict(action="reuse",plan=p))
                    self.assertEqual(result["total"],2)
                    self.assertTrue(result["covered"])
                self.assertEqual(list(db.iterdump()),before)
        self.assertEqual(self.queue.rows(),[])

    def test_subset_local_sort_and_year(self):
        self.batch([self.a,self.b])
        for q in ("全国奥迪A6L 25款及以后","全国奥迪A6L，30万以内","杭州奥迪A6L","全国奥迪A6L，2万公里以内"):
            r=self.query(q)
            self.assertTrue(r["reuse"]["covered"])
            self.assertEqual([v["code"] for v in r["rows"]],[self.a.code])
        self.assertEqual(self.query("全国奥迪A6L",q="55的A6")["total"],1)
        self.assertEqual(self.query("全国奥迪A6L 25款之后")["total"],0)
        self.assertEqual(self.query("全国奥迪A6L",sort="price")["rows"][0]["price"],28)

    def test_city_and_coverage(self):
        self.batch([self.a,self.b],"杭州",("0-2年",))
        for city,n,covered in (("杭州",1,True),("全国",2,False),("南京",1,False),("",2,False)):
            r=self.query(city+"奥迪A6L 2年内")
            self.assertEqual((r["total"],r["reuse"]["covered"]),(n,covered))
        self.assertFalse(self.query("杭州奥迪A6L")["reuse"]["covered"])

    def test_narrow_scope_and_unverifiable_options(self):
        self.batch([self.a],chips=("26-28万","0-2万公里"),bounds=[2025,None])
        for query in ("全国奥迪A6L","全国奥迪A6L 25款","全国奥迪A6L 25款及以后，26到28万，3万公里内"):
            self.assertFalse(self.query(query)["reuse"]["covered"])
        self.assertTrue(self.query("全国奥迪A6L 25款，27到28万，2万公里以内")["reuse"]["covered"])
        self.assertEqual(self.query("全国奥迪A6L 黑色")["total"],0)
        with self.assertRaises(ValueError):
            self.query("全国新到")
        self.assertEqual(self.query("全国奔驰C级")["total"],0)

    def test_incomplete_warning_and_incremental_never_prove_coverage(self):
        self.batch([self.a],status="未完成")
        self.batch([self.a],chips=("新到",))
        self.assertEqual(self.query("全国奥迪A6L")["total"],0)
        self.batch([self.a],status="增量完成")
        r=self.query("全国奥迪A6L")
        self.assertEqual(r["total"],1)
        self.assertFalse(r["reuse"]["covered"])
        self.batch([self.b],status="已到底，数量不一致")
        self.assertFalse(self.query("全国奥迪A6L")["reuse"]["covered"])

    def test_no_duplicate_old_price_or_delisted_recommendation(self):
        plan=parse("全国奥迪A6L")
        for cars in ([self.a,self.b],[replace(self.a,price=24),self.b]):
            self.batch(cars,plan=plan)
        r=self.query("全国奥迪A6L")
        self.assertEqual(r["total"],2)
        self.assertEqual(min(row["price"] for row in r["rows"]),24)
        self.batch([self.b],plan=plan)
        pending=self.query("全国奥迪A6L")
        self.assertEqual(pending["reuse"]["review"],1)
        self.assertEqual(pending["recommendations"],[self.b.key()])
        self.batch([self.b],plan=plan)
        self.assertEqual(self.query("全国奥迪A6L")["total"],1)
