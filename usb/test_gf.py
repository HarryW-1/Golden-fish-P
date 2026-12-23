"""Run with runtime/python.exe -X utf8 -m unittest test_gf."""
import csv
import sqlite3
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import Mock, patch

from gf_ai import MODELS, prepare, review
from gf_cards import PACKAGE, overlap, parse_page
from gf_output import Run, columns
from gf_device import Device, settled
from dataclasses import replace
from collect import scan, same_view
from ui_probe import analyze

TITLE = "宝马 5系 2026款 530Li 48V 2.0T 领先型 M运动套装"
BODY = "2026年 / 0.01万公里 \n28.26万\n2026-12-21 11:08:47 \n杭州"


def fixture(card, title="", header="筛选"):
    tree = ET.Element("hierarchy")
    def node(text, bounds, scroll=False):
        ET.SubElement(tree,"node",package=PACKAGE,bounds=bounds,scrollable=str(scroll).lower(),
                      **{"content-desc":text})
    for t in ["品牌", "价格",header]:
        node(t,"[0,20][200,70]")
    node("","[0,100][1080,2400]",True)
    node("拍卖车源\n"+TITLE+"\n"+BODY,"[0,110][1080,500]")
    node(card,"[0,500][1080,900]")
    if title:
        node(title,"[300,520][999,650]")
    return tree


class TestGF(unittest.TestCase):
    def test_audi_columns(self):
        for spec, expected in [
            ("2.0TFSI 45TFSI Quattro 臻选动感型(改款)", ("45TFSI Quattro", "臻选动感型(改款)", "2.0TFSI")),
            ("48V 3.0TFSI 55TFSI Quattro 尊享动感型", ("55TFSI Quattro", "尊享动感型", "48V 3.0TFSI")),
            ("2.0T 尊享致雅型", ("2.0T", "尊享致雅型", "2.0T")),
            ("3.0T Quattro 旗舰动感型", ("3.0T Quattro", "旗舰动感型", "3.0T")),
            ("其他版本", ("", "其他版本", "")),
        ]:
            with self.subTest(spec=spec):
                self.assertEqual(columns("奥迪 2026款 A6L " + spec), ("奥迪 A6L", "2026", *expected))
        self.assertEqual(columns("奥迪 2026款 A6L e-tron 首发乾崑智驾版"),
                         ("奥迪 A6L e-tron", "2026", "A6L e-tron", "首发乾崑智驾版", "e-tron"))
        self.assertEqual(columns("奥迪 A6L 2026款2.0T尊享型"),
                         ("奥迪 A6L", "2026", "2.0T", "尊享型", "2.0T"))

    def test_variant_columns(self):
        self.assertEqual(columns(TITLE), ("5系", "2026", "530Li", "领先型 M运动套装", "48V 2.0T"))
        for suffix, expected in [
            ("C 260 L 48V 1.5T 运动版", ("C 260 L", "运动版", "48V 1.5T")),
            ("C 350 e L 2.0T(改款二)", ("C 350 e L", "(改款二)", "2.0T")),
            ("C 260 L 48V 2.0T", ("C 260 L", "", "48V 2.0T")),
            ("C 200 L 运动版", ("", "C 200 L 运动版", "")),
        ]:
            with self.subTest(suffix=suffix):
                self.assertEqual(columns("奔驰 C级 2025款 " + suffix), ("奔驰 C级", "2025", *expected))

    def test_elastic_bottom(self):
        p=parse_page(fixture(BODY,TITLE))
        self.assertTrue(same_view(p,replace(p,positions=((510,910),))))
        self.assertFalse(same_view(p,replace(p,positions=((300,700),))))
        self.assertFalse(same_view(p,parse_page(fixture(BODY.replace("杭州","南京"),TITLE))))

    def test_swipe_checks_actual_window(self):
        p = parse_page(fixture(BODY,TITLE))
        phone = Device.__new__(Device)
        phone.filters = (p.filters,p.area)
        phone.adaptive = True
        phone.proc = object()
        phone.adb = Mock()
        phone.window = "original"
        phone.adb.focus.return_value = "other"
        with self.assertRaisesRegex(RuntimeError,"前台"):
            phone.swipe(p)
        phone.adb.run.assert_not_called()

    def test_settled(self):
        p = parse_page(fixture(BODY,TITLE))
        near = replace(p,positions=((550,950),))
        self.assertTrue(settled(near,p,adaptive=True))
        self.assertFalse(settled(near,p,adaptive=False))
        self.assertFalse(settled(replace(near,bottom=True),p,adaptive=True))
        self.assertFalse(settled(replace(near,rejected=["不完整"]),p,adaptive=True))
        first = replace(p,bottom=True)
        self.assertFalse(settled(replace(near,bottom=True),first,adaptive=True))

    def test_resume(self):
        p = parse_page(fixture(BODY,TITLE))
        next_car = replace(p.cars[0],city="上海")
        with tempfile.TemporaryDirectory() as tmp:
            a = Run(tmp)
            a.record(p,1,0,.5)
            a.finish("未完成")
            before = (a.directory/"车源.csv").read_bytes()
            b = Run(tmp)
            with self.assertRaisesRegex(RuntimeError,"筛选"):
                b.resume("latest",replace(p,filters=("其他",)))
            with self.assertRaisesRegex(RuntimeError,"连续重合"):
                b.resume(a.id,replace(p,cars=[next_car]))
            self.assertEqual(len(b.items),0)
            page = replace(p,cars=[*p.cars,next_car])
            self.assertEqual(b.resume("latest",page),1)
            b.record(page,1,1,.9)
            b.finish("已到底")
            self.assertEqual(len(b.items),2)
            self.assertEqual((a.directory/"车源.csv").read_bytes(),before)
            c = Run(tmp)
            with self.assertRaisesRegex(RuntimeError,"没有可续采"):
                c.resume("latest",p)
            c.finish("没有匹配")

    def test_combined(self):
        tree=fixture("新到\n"+TITLE+"\n"+BODY)
        p=parse_page(tree)
        self.assertEqual(len(p.cars),1)
        c=p.cars[0]
        self.assertEqual((c.title,c.year,c.km,c.price,c.tags,c.city),(TITLE,2026,100,28.26,"新到","杭州"))
        self.assertEqual(p.cars,analyze(ET.tostring(tree,encoding="utf8"),PACKAGE)[0])

    def test_split(self):
        p=parse_page(fixture(BODY+"\n卖方已先缴纳3000元保障金", TITLE))
        self.assertEqual(p.cars[0].title,TITLE)
        self.assertEqual(p.cars[0].price,28.26)
        self.assertTrue(parse_page(fixture(BODY)).rejected)

    def test_generic(self):
        t="比亚迪 秦PLUS 2025款 EV 领先型"
        p=parse_page(fixture(t+"\n"+BODY.replace("0.01万公里","1200公里")))
        self.assertEqual(p.cars[0].km,1200)
        self.assertTrue(parse_page(fixture(t+"\n"+BODY.replace("28.26万","首付3万"))).rejected)

    def test_stop(self):
        for header in ["车源详情","登录", "其他页面"]:
            self.assertIsNone(parse_page(fixture(BODY,TITLE,header)))
        with self.assertRaises(RuntimeError):
            parse_page(fixture(BODY,TITLE,"滑动验证"))

    def test_continuity(self):
        self.assertEqual(overlap([1,2,3],[2,3,4]),2)
        self.assertEqual(overlap([1,2,3],[4,5]),0)
        p=parse_page(fixture(BODY,TITLE))
        other=parse_page(fixture(BODY.replace("11:08:47","11:08:48"),TITLE))
        phone=Mock()
        phone.read.side_effect=[p,other,other,other]
        with self.assertRaisesRegex(RuntimeError,"回查失败"):
            scan(phone,Mock(),0,5,[])

    @patch("collect.time.sleep")
    def test_slow_pagination(self,_):
        p=replace(parse_page(fixture(BODY,TITLE)),bottom=False)
        tail=replace(p,bottom=True)
        phone=Mock()
        phone.read.side_effect=[p]*6+[tail,tail]
        self.assertIn("已到底",scan(phone,Mock(),0,10,[]))
        phone.read.side_effect=None
        phone.read.return_value=p
        with self.assertRaisesRegex(RuntimeError,"未检测到底部"):
            scan(phone,Mock(),0,10,[])

    def test_bottom(self):
        p=parse_page(fixture(BODY,TITLE))
        p.bottom=True
        phone=Mock()
        phone.read.return_value=p
        self.assertIn("已到底",scan(phone,Mock(),0,5,[]))
        phone.swipe.assert_called_once_with(p,.18,400)

    def test_persistent_footer(self):
        root = fixture(TITLE+"\n"+BODY)
        ET.SubElement(root,"node",package=PACKAGE,bounds="[0,70][1080,2400]",
                      text="~~已经到底啦~~")
        self.assertTrue(parse_page(root).bottom)
        root[5].set("bounds","[0,2050][1080,2400]")
        self.assertFalse(parse_page(root).bottom)

    def test_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            run=Run(tmp)
            for i,stamp in enumerate(["11:08:47","11:08:47","11:08:48"],1):
                run.record(parse_page(fixture(BODY.replace("11:08:47",stamp),TITLE)),i,0,1)
            run.finish("test")
            with (run.directory/"车源.csv").open(encoding="utf-8-sig") as f:
                rows=list(csv.DictReader(f))
            self.assertEqual(len(rows),2)
            self.assertEqual(rows[0]["同参数组"],"G01")
            self.assertEqual(rows[0]["价格(元)"],"282600")
            self.assertEqual(rows[0]["车型"],"530Li")
            db=sqlite3.connect(Path(tmp)/"history.sqlite3")
            self.assertEqual(db.execute("SELECT count(*) FROM observations").fetchone()[0],2)
            db.close()

    def test_offline_adapter(self):
        for name in MODELS:
            model,body=prepare(name,"筛选")
            self.assertEqual(body["model"],model.model)
            answer=dict(filters={},review_rows=[],reasons=[])
            self.assertEqual(review(name,"筛选",send=lambda *_:answer),answer)
            with self.assertRaises(ValueError):
                review(name,"筛选",send=lambda *_:{})
