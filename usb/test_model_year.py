import csv
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from gf_cloud import AIError
from gf_finder import inventory
from gf_jobs import execute
from gf_output import Run
from gf_plan import parse,validate
from test_identity import pair

Q="全国凯迪拉克CT6 25款之后的款"
PLAN=dict(kind="search",city="全国",query="凯迪拉克CT6",ranges={},options={},model_year=[2026,None])


class ModelYearTests(unittest.TestCase):
    def test_local_and_queue_roundtrip(self):
        for text in [Q,Q.replace(" ",""),Q.replace("25款","2025年款")]:
            self.assertEqual(parse(text),PLAN)
            self.assertEqual(validate(json.loads(json.dumps(parse(text)))),PLAN)
        self.assertEqual(parse(Q+"，2年内")["ranges"],{"车龄":("0","2")})
        self.assertEqual(parse(Q+"，2年内")["query"],"凯迪拉克CT6")
        self.assertEqual(parse("凯迪拉克CT6 2025款")["model_year"],[2025,2025])
        self.assertEqual(parse("全国凯迪拉克CT6 25款及以后")["model_year"],[2025,None])
        self.assertEqual(parse("全国凯迪拉克CT6 25款及之后的款"),dict(PLAN,model_year=[2025,None]))
        self.assertEqual(parse("奥迪A6L 23至25款")["model_year"],[2023,2025])
        self.assertEqual(parse("宝马5系 25款之前")["model_year"],[None,2024])
        for bad in ([None,None],[2001,1999],[True,2025],"2025"):
            with self.assertRaises(ValueError):
                validate(dict(PLAN,model_year=bad))

    @patch("gf_cloud.secret",return_value="offline")
    @patch("gf_cloud.transmit")
    @patch("gf_cloud.decode")
    def test_providers(self,decode,send,key):
        for provider in ("terra","deepseek"):
            for reply in [dict(clarify=True),dict(kind="search",query="凯迪拉克 CT6",ranges={"上牌年份":[2025,2030]}),
                          dict(kind="search",query="凯迪拉克CT6",city="全国")]:
                decode.return_value=reply,()
                self.assertEqual(parse(Q,provider),PLAN)
        send.side_effect=AIError("连接超时")
        notices=[]
        self.assertEqual(parse(Q,"deepseek",notices=notices),PLAN)
        self.assertTrue(notices)
        with self.assertRaises(AIError):
            parse("CT6或CT5 25款之后","deepseek")

    def test_filter_by_title_not_registration(self):
        a=pair().cars[0]
        cars=[replace(a,title="凯迪拉克 CT6 "+t,year=y) for t,y in
              [("2025款 豪华",2026),("2026款 豪华",2025),("尊贵",2026)]]
        with tempfile.TemporaryDirectory() as directory:
            db=Path(directory)/"history.sqlite3"
            page=replace(pair(),cars=cars,filters=("全国","排序","品牌","价格","筛选","凯迪拉克CT6","重置"))
            earlier=Run(directory)
            earlier.record(page,1,0,0)
            earlier.finish("已到底")
            def scan(device,run,*args,**kwargs):
                run.record(page,1,0,0)
                return "已到底"
            with patch("gf_jobs.phone_session"),patch("gf_jobs.Device"),patch("gf_jobs.Form") as form,patch("gf_jobs.scan",side_effect=scan):
                form.return_value.apply.return_value=(["凯迪拉克CT6"],3)
                msg=execute("fake",PLAN,None,lambda *a:None,db)
                form.return_value.city.assert_called_once_with("全国")
                form.return_value.apply.assert_called_once_with("凯迪拉克CT6",{}, {})
            self.assertIn("匹配 1 条",msg)
            rows,runs=inventory(db)
            self.assertEqual(len(runs),2)
            self.assertIn("2026款及以后",runs[0]["filters"])
            filtered=[r for r in rows if r["run"]==runs[0]["run"]]
            self.assertEqual([(r["model_year"],r["year"]) for r in filtered],[(2026,2025)])
            root=db.parent/runs[0]["run"]
            with (root/"车源.csv").open(encoding="utf-8-sig") as f:
                self.assertEqual(len(list(csv.DictReader(f))),1)
            self.assertEqual(len(json.loads((root/"待复核.json").read_text(encoding="utf-8"))),1)
