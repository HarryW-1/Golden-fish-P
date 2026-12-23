"""GF local accident flags. Only use temporary synthetic records."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from gf_availability import set_accident
from gf_cloud import ai_search
from gf_finder import search
from gf_output import Run
from gf_plan import parse
from gf_reuse import reuse
from test_cloud import simulated
from test_identity import pair


class Accident(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/"history.sqlite3"
        base=replace(pair().cars[0],title="奥迪 2025款 A6L 48V 3.0TFSI 55TFSI Quattro 尊享动感型",
                     city="成都",year=2025,km=25000,price=29.59,code="",review="")
        self.cars=[replace(base,price=base.price+i,km=base.km+i*1000) for i in range(4)]
        self.batch(self.cars)

    def batch(self,cars):
        run=Run(self.path.parent)
        run.plan=parse("全国奥迪A6L 2年内")
        run.expected=len(cars)
        run.record(replace(pair(),cars=cars,filters=("全国","最新发布","品牌","价格","筛选","奥迪A6L","0-2年","重置")),1,0,0)
        run.finish("已到底")
        self.run=run.id

    def mark(self,car,marked=True):
        return set_accident(dict(run=self.run,id=car.key(),marked=marked),self.path)

    def test_mark_refresh_and_undo(self):
        car=self.cars[0]
        self.assertIn(car.key(),search(path=self.path)["recommendations"])
        self.mark(car)
        self.mark(car)
        for result in (search(path=self.path),search(path=self.path,scope="history"),
                       reuse(parse("全国奥迪A6L 2年内"),path=self.path)):
            self.assertEqual(result["total"],4)
            self.assertEqual(result["median"],self.cars[2].price)
            self.assertEqual(len(result["recommendations"]),3)
            self.assertNotIn(car.key(),result["recommendations"])
            self.assertTrue(result["rows"][-1]["accident"])
            self.assertEqual(result["rows"][0]["peers"],3)
        updated=replace(car,price=27)
        self.batch([updated,*self.cars[1:]])
        self.assertNotIn(updated.key(),search(path=self.path)["recommendations"])
        self.mark(updated,False)
        self.assertIn(updated.key(),search(path=self.path)["recommendations"])
        self.assertFalse(any(r["accident"] for r in search(path=self.path,scope="history")["rows"]))

    def test_independent_codes(self):
        a,b=[replace(self.cars[0],code=code) for code in ("123450","123451")]
        self.batch([a,b])
        self.mark(a)
        self.assertEqual(search(path=self.path)["recommendations"],[b.key()])
        changed=replace(a,price=12,timestamp="2026-12-22 11:30:00",km=25500)
        self.batch([changed,b])
        self.assertEqual(search(path=self.path)["recommendations"],[b.key()])

    @patch("gf_cloud.secret",return_value="test-only")
    def test_ai_priority(self,_):
        self.mark(self.cars[0])
        for priority in ("price","km","year","rank"):
            intent={"filters":{"series":"a6","badge":"55","priority":priority}}
            result=ai_search("terra","我要55的A6",path=self.path,send=simulated(intent,[]))
            self.assertNotIn(self.cars[0].key(),result["recommendations"])
            self.assertFalse(any("ai_reason" in r for r in result["rows"] if r["accident"]))

    def test_bad_request(self):
        data=dict(run=self.run,id=self.cars[0].key(),marked=True)
        for change in (dict(id="f"*64),dict(run=""),dict(marked="false"),dict(stock=4)):
            with self.assertRaises(ValueError):
                set_accident({**data,**change},self.path)
