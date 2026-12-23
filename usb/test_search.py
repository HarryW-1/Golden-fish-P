import unittest
from unittest.mock import Mock, patch
from dataclasses import replace

from gf_form import (Form, Field, chip_match, custom_fields, extract, query_text,
                     ranges_for, search_box)
from gf_device import FieldChanged, Device, collapsed_banner, settled
from gf_cards import Page
from auto_search import audit, parse_args
from listings import Listing


def control(text, bounds="[0,20][1080,110]", edit=False, focus=False):
    return Field(bounds,text,edit,focus,True)


class SearchTests(unittest.TestCase):
    def ct6(self,extra="新到"):
        row=[control("全国","[188,140][398,283]"),control("排序"),control("品牌"),control("价格"),control("筛选","[1012,294][1377,426]"),
             control("凯迪拉克CT6","[53,465][318,532]"),control("","[318,469][378,529]"),
             control("重置","[1175,463][1403,534]"),control("新到","[0,720][110,800]")]
        if extra:
            row.extend([replace(control(extra,"[423,465][510,532]"),active=False),
                        control("","[518,469][578,529]")])
        return row

    @patch("gf_form.time.sleep")
    def test_scroll_to_vehicle_tags(self,_):
        f=Form(Mock())
        before=[control("高级筛选")]+[control(t,f"[0,{i*120}][240,{i*120+120}]")
                                   for i,t in enumerate(("车龄","里程","价格"),2)]
        after=[control("高级筛选"),control("车源标签","[0,350][240,480]"),
               control("车源标签","[280,360][490,440]"),control("新到","[280,470][500,560]")]
        f.read=Mock(side_effect=[before,after,after,after,after])
        f.select("车源标签","新到")
        calls=f.device.adb.run.call_args_list
        self.assertEqual(calls[0].args[2:7],("swipe","120","540","120","300"))
        self.assertEqual(calls[-1].args[2:],("tap","390","515"))

    @patch("gf_form.time.sleep")
    def test_inherited_feed_filter(self,_):
        device=Mock()
        f=Form(device)
        f.search=Mock(return_value=("凯迪拉克CT6",self.ct6()))
        f.total=28
        def read():
            if device.adb.run.called:
                f.total=899
                return self.ct6("")
            return self.ct6()
        f.read=read
        self.assertEqual(f.apply("凯迪拉克CT6",{},{}),(["凯迪拉克CT6"],899))
        device.adb.run.assert_called_once_with("shell","input","tap","548","499")
        self.assertEqual(device.expected_chips,("凯迪拉克CT6",))

    def test_no_guess_after_filter_change(self):
        for frames in [[self.ct6("未知条件")],[self.ct6()[:-1]],[self.ct6(),self.ct6("在店")]]:
            device=Mock()
            f=Form(device)
            f.read=Mock(side_effect=frames)
            with self.assertRaises(RuntimeError):
                f.clear_inherited("凯迪拉克CT6")
            device.adb.run.assert_not_called()

    @patch("gf_device.parse_page")
    def test_late_feed_filter(self,parse):
        d=Device.__new__(Device)
        d.proc=d.filters=None
        d.samples=0
        d.adaptive=False
        d.check=Mock()
        d.snapshot=Mock(return_value=b"<hierarchy></hierarchy>")
        d.expected_chips=("凯迪拉克CT6",)
        parse.return_value=Page([], (0,571,1440,2940),
            ("全国","排序","品牌","价格","筛选","凯迪拉克CT6","新到","重置"),False,[],())
        with self.assertRaisesRegex(RuntimeError,"新到"):
            d.read()

    @patch("sys.argv",["auto_search.py"])
    @patch("builtins.input",side_effect=["宝马5系","5","26 28","1","","","","","","A"])
    def test_wizard(self, _):
        query,ranges,choices,preview,limit,city=parse_args()
        self.assertEqual(city,"全国")
        self.assertEqual(query,"宝马5系")
        self.assertEqual(ranges,{"车龄":("0","5"),"价格":("26","28"),"里程":("0","1")})
        self.assertFalse(choices or preview or limit)

    @patch("gf_form.time.sleep")
    def test_exact_suggestion(self,_):
        query="宝马5系"
        mock=Mock()
        form=Form(mock)
        def screen():
            box=control(mock.value,"[400,100][1080,195]",True,True)
            if mock.done:
                return [control(t) for t in ["价格","筛选","排序","品牌",query]]
            if not mock.value:
                return [box,control("历史搜索")]
            return [box,control("宝马5系Gt","[0,200][1080,300]"),
                    control("宝马 5系","[0,300][1080,400]"),
                    control(query,"[0,400][1080,500]")]
        def click(target):
            self.assertEqual(target.text,query)
            mock.done=True
        mock.value=""
        mock.done=False
        mock.write_field.side_effect=lambda bounds,v:setattr(mock,"value",v)
        form.read=screen
        form.tap=click
        form.search(query)
        self.assertEqual([c.args[1] for c in mock.write_field.call_args_list],
                         ["宝","宝马","宝马5","宝马5系"])

    def test_count_banner(self):
        page=Page([], (0,571,1440,2940), ("宝马5系","0-5年"),False,[],())
        old=(page.filters,(0,732,1440,2940))
        self.assertTrue(collapsed_banner(old,page))
        self.assertFalse(collapsed_banner(old,replace(page,filters=("宝马5系","1年以下"))))
        self.assertFalse(collapsed_banner(old,replace(page,area=(0,571,1440,1595))))
        self.assertFalse(collapsed_banner(old,replace(page,area=(0,250,1440,2940))))
        self.assertFalse(settled(page,replace(page,area=old[1]),adaptive=True))

    @patch("gf_device.time.sleep")
    @patch("gf_device.parse_page")
    def test_late_transient_header(self,parse,_):
        d=Device.__new__(Device)
        d.check=Mock()
        d.snapshot=Mock(return_value=b"<hierarchy></hierarchy>")
        d.proc=object()
        d.adaptive=True
        d.samples=0
        p=Page([Listing("A",2026,0,1,"")],(0,400,1080,2200),("宝马5系",),False,[],((450,600),))
        d.filters=(p.filters,p.area)
        changed=replace(p,filters=("不同条件",))
        parse.side_effect=[replace(p,positions=((800-i*65,1100-i*65),)) for i in range(7)]+[changed,p,p]
        self.assertEqual(d.read(),p)
        parse.side_effect=[changed]*8
        with self.assertRaisesRegex(RuntimeError,"筛选条件"):
            d.read()
    def test_ranges(self):
        self.assertEqual(ranges_for({"车龄":["0","5"]}),{"车龄":("0","5")})
        self.assertEqual(ranges_for({"价格":["0.00","26.50"]}),{"价格":("0","26.5")})
        for raw in ({"车龄":["1","0"]},{"价格":["12","10"]},{"排量":["-1","3"]},
                    {"车龄":["1.5","5"]},{"里程":[".","1"]},{"车龄":["0","5"],"上牌年份":["2021","2026"]}):
            with self.assertRaises(ValueError):
                ranges_for(raw)

    def test_hierarchy_gate(self):
        for raw in ('<node package="other"/>',
                    '<node package="com.jytche.app" password="true"/>',
                    '<node package="com.jytche.app" text="电话联系" bounds="[0,0][10,50]"/>'):
            with self.assertRaises(RuntimeError):
                extract(("<hierarchy>"+raw+"</hierarchy>").encode())

    def test_chips(self):
        chips=["0-5年","26-28万","0-1万公里"]
        self.assertEqual(chip_match("车龄",("0","5"),chips),"0-5年")
        self.assertEqual(chip_match("车龄",("0","5"),["5年以下"]),"5年以下")
        self.assertIsNone(chip_match("车龄",("0","5"),["5年以上"]))
        self.assertIsNone(chip_match("价格",("0","1"),chips))
        self.assertEqual(chip_match("里程",("0","1"),chips),"0-1万公里")

    def test_input(self):
        self.assertEqual(query_text("宝马5系"),"宝马5系")
        for bad in ("","宝;马","&","输入验证码","电话联系","a\t| b"):
            with self.assertRaises(ValueError):
                query_text(bad)

    def test_fields_contained(self):
        boxes=[control("高级筛选"),control("车龄\n自定义车龄","[300,180][1080,850]"),
               control("5","[710,720][990,800]",True),control("0","[350,720][600,800]",True),
               control("9","[710,1720][990,1800]",True)]
        self.assertEqual([n.text for n in custom_fields(boxes,"车龄")],["0","5"])
        with self.assertRaises(RuntimeError):
            custom_fields(boxes[1:],"车龄")
        with self.assertRaises(RuntimeError):
            custom_fields(boxes[:3],"车龄")

    @patch("gf_form.time.sleep")
    def test_dynamic_width(self,_):
        d=Mock()
        f=Form(d)
        source=control("宝","[320,82][980,150]",True,True)
        f.read=Mock(side_effect=[[source],[replace(source,bounds="[320,82][880,150]")]])
        d.write_field.side_effect=[FieldChanged(),None]
        f.write(search_box,"宝","宝马")
        d.write_field.assert_called_with("[320,82][880,150]","宝马")
        f.read=Mock(return_value=[replace(source,focus=False)])
        with self.assertRaises(RuntimeError):
            f.write(search_box,"宝","宝马")

    def test_audit(self):
        car=Listing("样例",2026,10000,28,"")
        limits={"价格":("26","28"),"里程":("0","1")}
        self.assertEqual(audit([car],limits),[])
        self.assertEqual(len(audit([replace(car,price=29,km=11000)],limits)),2)


if __name__=="__main__":
    unittest.main()
