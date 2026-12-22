import csv
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock,patch
import xml.etree.ElementTree as ET

from test_gf import fixture,TITLE,BODY
from gf_cards import PACKAGE,parse_page
from gf_finder import inventory
from gf_identity import detail_code,title_point,duplicates,reverse_visit
from gf_locate import lookup, remember, walk, mileage, covered
from gf_output import Run
from collect import scan


def node(root,text,bounds):
    return ET.SubElement(root,"node",package=PACKAGE,text=text,bounds=bounds)


def pair():
    root=fixture(TITLE+"\n"+BODY)
    node(root,TITLE+"\n"+BODY,"[0,900][1080,1300]")
    return replace(parse_page(root),bottom=True)


class Identity(unittest.TestCase):
    def test_detail_only(self):
        car=pair().cars[0]
        root=ET.Element("hierarchy")
        node(root,"车源详情","[20,10][300,80]")
        node(root,"车源编号：01234567","[20,240][300,320]")
        node(root,"在店\n"+TITLE+" 自动挡","[20,350][970,480]")
        node(root,"￥28.26万","[20,510][300,580]")
        self.assertEqual(detail_code(root,car),"01234567")
        self.assertEqual(detail_code(root,replace(car,price=20)),"")
        self.assertEqual(detail_code(root,replace(car,title=TITLE+" 其他")),"")
        node(root,"车源编号：88888999","[20,220][300,280]")
        self.assertEqual(detail_code(root,car),"")
        node(root,"滑动验证","[20,20][300,80]")
        with self.assertRaises(RuntimeError):
            detail_code(root,car)

    def test_click_guards(self):
        root=fixture(TITLE+"\n"+BODY)
        page=parse_page(root)
        self.assertEqual(title_point(root,page,0),(594,572))
        with self.assertRaises(RuntimeError):
            title_point(root,replace(page,positions=((600,1000),)),0)
        node(root,"联系车商","[400,540][800,670]")
        with self.assertRaises(RuntimeError):
            title_point(root,page,0)

    def test_short_static_list(self):
        root=fixture(TITLE+"\n"+BODY)
        root[3].set("scrollable","false")
        self.assertIsNone(parse_page(root))
        node(root,"排序","[0,10][70,50]")
        node(root,"重置","[800,70][1080,91]")
        page=parse_page(root)
        self.assertTrue(page.static and page.bottom)
        self.assertEqual(len(page.cars),1)

    def test_scan_same_and_different_numbers(self):
        for codes,count in [(["100001","100002"],2),(["100001","100001"],1)]:
            with tempfile.TemporaryDirectory() as tmp:
                run=Run(tmp)
                phone=Mock()
                phone.read.return_value=pair()
                with patch("gf_identity.open_card",side_effect=codes) as opened,patch(
                        "gf_identity.back",return_value=pair()),patch("collect.time.sleep"):
                    scan(phone,run,0,3,[])
                self.assertEqual(opened.call_count,2)
                self.assertEqual(len(run.items),count)
                run.finish("已到底")
                with (run.directory/"车源.csv").open(encoding="utf-8-sig") as f:
                    self.assertEqual({x["车源编号"] for x in csv.DictReader(f)},set(codes))
                rows,_=inventory(Path(tmp)/"history.sqlite3")
                self.assertEqual({r["code"] for r in rows},set(codes))

    def test_no_click_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            run=Run(tmp)
            phone=Mock()
            phone.read.return_value=pair()
            with patch("gf_identity.open_card") as opened,patch("collect.time.sleep"):
                scan(phone,run,0,3,[],verify=False)
            opened.assert_not_called()
            self.assertEqual(len(run.items),2)
            self.assertTrue(all("核编号" in c.review for c in run.items.values()))
            run.finish("已到底")

    def test_reverse_order_and_drift(self):
        p=pair()
        a=p.cars[0]
        b=replace(a,city="广州")
        c=replace(a,timestamp="2026-12-21 11:05:00",info="2026-12-21 11:05:00")
        self.assertEqual(duplicates([a,b,c]),{0,2})
        last=replace(p,cars=[b,c])
        first=replace(p,cars=[a,b])
        phone=Mock()
        phone.read.return_value=first
        with patch("gf_identity.open_card",side_effect=["10002","10001"]),patch(
                "gf_identity.back",side_effect=lambda _,page,*args:page):
            self.assertEqual(dict(reverse_visit(phone,last,[a,b,c],{0,2},4)),{2:"10002",0:"10001"})
        with self.assertRaises(RuntimeError):
            list(reverse_visit(phone,first,[a,b,c],{0,2},4))

    def test_old_ambiguous(self):
        p=pair()
        phone=Mock()
        phone.read.return_value=p
        with patch("gf_identity.open_card",side_effect=["10001","10002"]),patch("gf_identity.back",return_value=p):
            result=walk(phone,p.cars[0],"",[],2)
        self.assertEqual(result["status"],"choose")
        self.assertEqual(len(result["choices"]),2)

    def test_known_id_price_change(self):
        p=pair()
        phone=Mock()
        phone.read.return_value=p
        with patch("gf_locate.open_card",side_effect=["10001","10002"]),patch(
                "gf_locate.back",return_value=p) as back:
            result=walk(phone,replace(p.cars[0],price=29),"10002",[],2)
            self.assertEqual(result["status"],"matched")
            self.assertEqual(result["price"],28.26)
            back.assert_called_once()
        with patch("gf_locate.open_card",return_value="10001"),patch("gf_locate.back",return_value=p):
            with self.assertRaisesRegex(RuntimeError,"未核实目标编号"):
                walk(phone,p.cars[0],"10002",[],2)

    def test_bounds_and_fragments(self):
        self.assertEqual(mileage(0),{"里程":("0","0.01")})
        self.assertEqual(mileage(13000),{"里程":("1.29","1.31")})
        self.assertTrue(covered(BODY,pair().cars))
        self.assertFalse(covered(BODY.replace("杭州","南京"),pair().cars))

    def test_candidate_is_not_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            run=Run(tmp)
            run.record(pair(),1,0,0)
            run.finish("已到底")
            path=Path(tmp)/"history.sqlite3"
            args=dict(run=run.id,id=next(iter(run.items)))
            with self.assertRaises(ValueError):
                lookup(dict(args,code="12345678"),path)
            with self.assertRaises(ValueError):
                lookup(dict(args,query="随意输入"),path)
            remember(path,args,dict(status="candidate",code="12345678",price=28.26))
            row=inventory(path)[0][0]
            self.assertEqual((row["code"],row["candidates"]),("",["12345678"]))
            self.assertEqual(lookup(dict(args,code="12345678"),path)[2],"12345678")
