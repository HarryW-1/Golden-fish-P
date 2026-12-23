"""Offline coverage for the three GF number resolution paths."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock,patch
import json

from collect import scan
from gf_numbers import NumberReview,cached_number,finish_numbers,targeted
from gf_output import Run
from gf_plan import parse
from gf_sightings import save
from test_identity import pair


class NumberTests(TestCase):
    def setUp(self):
        directory=TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path=Path(directory.name)/"history.sqlite3"
        self.run=Run(self.path.parent)
        self.addCleanup(self.run.db.close)
        self.addCleanup(self.run.log.close)
        self.run.plan=parse("全国宝马5系 2年内")
        self.a=pair().cars[0]
        self.b=replace(self.a,info="2026-12-21 11:08:12",timestamp="2026-12-21 11:08:12")
        self.page=replace(pair(),cars=[self.a,self.b],filters=(self.a.city,"最新发布","宝马5系","0-1万公里"))
        self.device=Mock()
        self.device.read.return_value=self.page

    def read_code(self,code,car):
        save(self.path,code,car,"collect",(car.timestamp,car.timestamp))

    def test_exact_cache_only(self):
        self.read_code("100001",self.a)
        self.assertEqual(cached_number(self.run.db,self.a),"100001")
        for change in (dict(price=31),dict(km=400),dict(city="南京"),dict(year=2020),
                       dict(timestamp=self.b.timestamp),dict(occurrence="2")):
            self.assertIsNone(cached_number(self.run.db,replace(self.a,**change)))
        self.read_code("100002",self.a)
        self.assertIsNone(cached_number(self.run.db,self.a))

    def test_newer_code_observation_and_delisting(self):
        self.read_code("100001",self.a)
        self.read_code("100001",self.b)
        self.assertIsNone(cached_number(self.run.db,self.a))
        from gf_availability import setup
        with self.run.db as db:
            setup(db)
            db.execute("INSERT INTO gf_stock(code,listed,misses,sig,model) VALUES(?,?,2,'[]','宝马5系')",
                       ("100001",self.b.timestamp))
        self.assertIsNone(cached_number(self.run.db,self.b))

    def test_warm_cache_no_phone_visits(self):
        self.read_code("100001",self.a)
        self.read_code("100002",self.b)
        with patch("gf_numbers.visit") as visit:
            scan(self.device,self.run,0,3,[])
            self.assertIn("历史复用 2",finish_numbers(self.device,self.run))
            visit.assert_not_called()
            self.device.reader.assert_not_called()
        self.assertEqual([c.code for c in self.run.items.values()],["100001","100002"])
        self.assertEqual(self.run.db.execute("SELECT count(*) FROM listing_sightings").fetchone()[0],2)

    def test_identical_keys_do_not_borrow_an_id(self):
        self.read_code("100001",self.a)
        self.device.read.return_value=pair()
        with patch("gf_numbers.visit",side_effect=[("100002",pair()),("100001",pair())]):
            scan(self.device,self.run,0,3,[])
            self.assertIn("同屏实读 2",finish_numbers(self.device,self.run))
        self.assertEqual(len(self.run.items),2)

    def test_late_collision_invalidates_cache(self):
        self.read_code("100001",self.a)
        check=NumberReview(self.run,None)
        check.add([self.a,self.b])
        self.assertEqual(check.found,{0:"100001"})
        check.add([self.a])
        self.assertEqual(check.found,{})
        self.assertEqual(list(check.groups_to_check()),[{1:self.b}])

    def test_offscreen_only_after_list(self):
        other=replace(self.a,city="广州")
        first=replace(self.page,cars=[self.a,other],bottom=False)
        last=replace(self.page,cars=[other,self.b])
        self.device.read.side_effect=[first,last,last]
        self.device.reader.return_value=Mock(__enter__=Mock(),__exit__=Mock(return_value=False))
        with patch("gf_numbers.visit",return_value=("100002",last)),patch(
                "gf_numbers.targeted",return_value={0:"100001"}) as lookup:
            scan(self.device,self.run,0,5,[])
            lookup.assert_not_called()
            finish_numbers(self.device,self.run)
            lookup.assert_called_once_with(self.device,"宝马5系",{0:self.a})
        log=json.loads((self.run.directory/"编号核对.json").read_text(encoding="utf8"))
        self.assertEqual([row["method"] for row in log],["定向实读","同屏实读"])

    def test_targeted_filters_and_exact_card(self):
        with patch("gf_numbers.Form") as form,patch("gf_numbers.visit",return_value=("100002",self.page)) as visit:
            form.return_value.apply.return_value=(["宝马5系","0-1万公里"],2)
            result=targeted(self.device,"宝马5系",{8:self.b})
            self.assertEqual(result,{8:"100002"})
            form.return_value.city.assert_called_once_with(self.a.city)
            form.return_value.sort_by.assert_called_once_with("最新发布")
            visit.assert_called_once_with(self.device,self.page,1)
            self.assertEqual(targeted(self.device,"宝马5系",{8:replace(self.b,price=33)}),{})
            self.device.read.return_value=replace(self.page,other_start=1)
            self.assertEqual(targeted(self.device,"宝马5系",{8:self.b}),{})
            visit.assert_called_once()

    def test_ambiguous_lookup_and_return_drift(self):
        with self.assertRaises(ValueError):
            targeted(self.device,"宝马5系",{0:self.a,1:self.a})
        with patch("gf_identity.open_card",return_value="100003"),patch(
                "gf_identity.back",return_value=replace(self.page,cars=[self.a])):
            with self.assertRaisesRegex(RuntimeError,"列表已变化"):
                scan(self.device,self.run,0,3,[])

    @patch("gf_numbers.time.sleep")
    def test_targeted_waits_for_edge_drift_before_indexing(self,_):
        other=replace(self.a,km=800)
        start=replace(self.page,cars=[other,self.a],bottom=False)
        drift=replace(self.page,cars=[other,self.a,self.b],bottom=False,
                      positions=((0,20),(20,400),(400,680)))
        self.device.read.side_effect=[start,drift,self.page,self.page]
        with patch("gf_numbers.Form") as form,patch("gf_numbers.visit",return_value=("100002",self.page)) as visit:
            form.return_value.apply.return_value=(["宝马5系","0-1万公里"],3)
            self.assertEqual(targeted(self.device,"宝马5系",{7:self.b}),{7:"100002"})
            visit.assert_called_once_with(self.device,self.page,1)
            self.device.swipe.assert_called_once_with(start,.24,610)
