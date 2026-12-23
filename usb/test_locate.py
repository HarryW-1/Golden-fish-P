"""Offline regressions for city selection, comparison and gated detail opens."""
from dataclasses import replace
from unittest.mock import Mock, patch
import unittest

from gf_finder import filter_summary
from gf_form import Field, city_button, city_box, national_button
from gf_locate import walk,issue,consume,comparison
from test_identity import pair


class CityTests(unittest.TestCase):
    def test_home_region_picker(self):
        title=Field("[592,163][848,260]","地区选择",False,False,False)
        box=Field("[60,317][1118,459]","",True,False,True)
        recent=Field("[94,1687][356,1867]","全国",False,False,True)
        group=Field("[0,1867][1440,2940]","全国",False,False,False)
        item=replace(recent,bounds="[77,2055][283,2235]")
        self.assertEqual(national_button([title,box,recent,group,item]),item)
        with self.assertRaises(RuntimeError):
            national_button([title,box,recent,item])

    def test_chips(self):
        self.assertEqual(filter_summary("杭州 排序 品牌 价格 筛选 奥迪A6L 0-2年 重置"),
                         "杭州 · 排序 · 品牌 · 奥迪A6L · 0-2年")
        self.assertIn("26-28万",filter_summary("杭州 排序 品牌 价格 筛选 宝马5系 26-28万 重置"))

    def test_city_guard(self):
        def label(t,b="[0,294][360,448]"):
            return Field(b,t,False,False,True)
        header=[label(t) for t in ("品牌","价格","筛选","最新发布")]
        a=header+[label("郑州","[188,140][398,283]"),label("外地","[0,610][500,810]"),
                  label("车型","[1160,305][1440,440]")]
        self.assertEqual(city_button(a).text,"郑州")
        with self.assertRaises(RuntimeError):
            city_button(a+[label("默认排序")])
        box=Field("[0,294][1440,482]","",True,True,True)
        with self.assertRaises(RuntimeError):
            city_box(a+[box])
        self.assertIs(city_box([box,label("地区选择")]),box)


class LocateTests(unittest.TestCase):
    def setUp(self):
        self.p=pair()
        self.target=self.p.cars[0]
        self.phone=Mock()
        self.live=self.changed("2026-12-22 13:45:57",27.76)
        self.args=dict(run="one",id="test")

    def changed(self,t,p):
        return replace(self.target,timestamp=t,info=t,price=p)

    def run_case(self,*cars,code="",approved=None):
        self.phone.read.return_value=replace(self.p,cars=list(cars),positions=self.p.positions[:len(cars)])
        return walk(self.phone,self.target,code,[],len(cars),approved=approved)

    def test_price_exact(self):
        self.assertEqual(comparison(self.target,self.live)["delta_yuan"],-5000)
        self.assertEqual(comparison(self.target,replace(self.live,price=28.2601))["delta_yuan"],1)
        self.assertEqual(comparison(self.target,self.target)["delta_yuan"],0)

    @patch("gf_identity.open_card",return_value="77665544")
    def test_same_stamp_change_auto_opens(self,op):
        for amount,diff in [(27.76,-5000),(28.76,5000)]:
            r=self.run_case(self.live,replace(self.target,price=amount))
            self.assertEqual((r["status"],r["delta_yuan"]),("candidate",diff))
            self.assertEqual(op.call_args.args[2],1)

    @patch("gf_locate.open_card")
    @patch("gf_identity.open_card",return_value="77665544")
    def test_ask_before_any_open(self,op,known):
        for code in ("","12345678"):
            r=self.run_case(self.live,code=code)
            self.assertEqual(r["status"],"confirm")
            self.assertEqual(r["options"][0]["delta_yuan"],-5000)
        known.assert_not_called()
        op.assert_not_called()
        issue(self.args,r)
        args=dict(self.args,confirm=r["options"][0]["confirm"])
        key=consume(args)
        with self.assertRaises(ValueError):
            consume(args)
        with self.assertRaisesRegex(RuntimeError,"已变动"):
            self.run_case(replace(self.live,price=29),approved=key)
        op.assert_not_called()
        result=self.run_case(self.live,approved=key)
        self.assertEqual(result["code"],"77665544")
        op.assert_called_once()

    def test_wrong_or_expired(self):
        result=self.run_case(self.live)
        issue(self.args,result)
        token=result["options"][0]["confirm"]
        with self.assertRaises(ValueError):
            consume(dict(self.args,id="other",confirm=token))
        result=self.run_case(self.live)
        issue(self.args,result)
        with patch("gf_locate.time.monotonic",return_value=10**14),self.assertRaises(ValueError):
            consume(dict(self.args,confirm=result["options"][0]["confirm"]))

    @patch("gf_identity.open_card")
    def test_older_and_other_city_never_open(self,op):
        with self.assertRaisesRegex(RuntimeError,"更早"):
            self.run_case(self.changed("2026-12-01 18:12:01",27))
        with self.assertRaisesRegex(RuntimeError,"未找到"):
            self.run_case(replace(self.live,city="广州"))
        op.assert_not_called()

    def test_city_boundary(self):
        self.phone.read.return_value=replace(self.p,other_start=1,bottom=False,
                                             cars=[self.live,self.target])
        result=walk(self.phone,self.target,"",[],14)
        self.assertEqual(result["status"],"confirm")
        self.phone.swipe.assert_not_called()
