import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock,patch

from gf_output import Run
from gf_finder import inventory
from gf_locate import lookup,try_known
from gf_sightings import save
from test_identity import pair
from ui_probe import record_manual_detail


class Sightings(unittest.TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path=Path(root.name)/"history.sqlite3"
        self.car=pair().cars[0]

    def rows(self,sql):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(sql).fetchall()

    def test_keep_history(self):
        save(self.path,"01234567",self.car,"locate")
        save(self.path,"01234567",replace(self.car,price=27.9),"collect")
        save(self.path,"01234567",None,"probe")
        self.assertEqual(self.rows("select code,recorded_checks,latest_price_yuan from listing_numbers"),
                         [("01234567",3,279000)])
        self.assertEqual(self.rows("select price_yuan from listing_sightings order by event"),
                         [(282600,),(279000,),(None,)])

    def test_exact_only(self):
        run=Run(self.path.parent)
        run.record(pair(),1,0,0)
        run.finish("已到底")
        save(self.path,"12345678",replace(self.car,price=27.9),"locate")
        save(self.path,"01234567",self.car,"locate")
        row=inventory(self.path)[0][0]
        self.assertEqual((row["code"],row["candidates"]),("",["01234567"]))
        args=dict(run=run.id,id=row["id"])
        with self.assertRaises(ValueError):
            lookup(dict(args,code="12345678"),self.path)
        self.assertEqual(lookup(dict(args,code="01234567"),self.path)[2],"01234567")

    def test_unmatched_saved_before_back_error(self):
        device=Mock(proc=None,history_path=self.path,read_source="locate")
        device.snapshot.return_value=b"<hierarchy></hierarchy>"
        with patch("gf_identity.time.sleep"),patch("gf_identity.title_point",return_value=(1,2)), \
            patch("gf_identity.detail_code",return_value="12345678"), \
            patch("gf_locate.back",side_effect=RuntimeError("模拟返回失败")):
            with self.assertRaisesRegex(RuntimeError,"模拟返回失败"):
                try_known(device,pair(),self.car,"98765432")
        self.assertEqual(self.rows("select code,price_yuan from listing_sightings"),[("12345678",282600)])

    def test_single_screen(self):
        def raw(*texts):
            return ("<hierarchy>"+"".join('<node package="com.jytche.app" bounds="[1,2][90,45]" text="'+t+'"/>'
                                         for t in texts)+"</hierarchy>").encode()
        record_manual_detail(raw("车源编号：12345678"),self.path)
        record_manual_detail(raw("车源详情","车源编号：12345678","车源编号：12345679"),self.path)
        self.assertFalse(self.path.exists())
        record_manual_detail(raw("车源详情","车源编号：12345678"),self.path)
        self.assertEqual(self.rows("select code,card_key,price_yuan from listing_sightings"),
                         [("12345678",None,None)])

    def test_write_failure(self):
        self.path.touch()
        with self.assertRaisesRegex(RuntimeError,"写入失败"):
            save(self.path/"invalid","12345678",self.car,"collect")
