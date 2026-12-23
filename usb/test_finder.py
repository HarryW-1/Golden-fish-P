"""Synthetic snapshots only. Never read a user's car data for unit tests."""
import http.client
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

import finder
from gf_finder import search, matches, parse


class HomeNamesTests(unittest.TestCase):
    def test_ev_and_hybrid(self):
        for spec in ("纯电","EV","BEV","e-tron","HEV","PHEV","DM-i","增程"):
            row={"title":"品牌 2024款 PLUS "+spec+" 420KM"}
            for term in ("纯电","EV"):
                self.assertEqual(matches(row,{"terms":[term]}),spec in ("纯电","EV","BEV","e-tron"))
            self.assertEqual(matches(row,{"terms":["插混"]}),spec in ("PHEV","DM-i"))

    def test_exact_unit_and_version(self):
        row={"title":"示例 2025款 ABC5 175kWh 17座 1420km Max+版"}
        for word in ("75度电","7座","420公里","max"):
            self.assertFalse(matches(row,{"terms":[word]}))
        self.assertTrue(matches(row,{"terms":["175度电","1420公里","max+"]}))
        self.assertTrue(matches({"title":"ET5 75kWh 六座"},{"terms":["et5","75度","6座"]}))

    def test_drivetrain_and_year_names(self):
        for suffix in ("全轮驱动","quattro","xDrive30i","4MATIC","AWD","四驱"):
            self.assertTrue(matches({"title":"示例 "+suffix},{"drive":"四驱"}))
        for title in ("示例 2020款 ABC 后轮驱动版","示例 ABC 2021款 后驱版"):
            self.assertTrue(matches({"title":title},{"terms":["示例","abc","后驱"]}))
        self.assertFalse(matches({"title":"ET5T Touring"},{"terms":["ET5"],"exclude_terms":["ET5T"]}))


class RangeTests(unittest.TestCase):
    def test_unit_intervals(self):
        expected=dict(min_km=15000,max_km=32000,min_price=10,max_price=13.5)
        for text in ["1.5-3.2wkm，10-13.5w","1.5WKM 至 3.2 WKM 10W–13.5W",
                     "里程1.5万到3.2万公里，预算10万至13.5万元",
                     "15000公里-32000km 10~13.5万","15000-32000公里 10-13.5 W"]:
            self.assertEqual(parse(text,[],{}),expected)
        self.assertEqual(parse("3.2wkm",[],{}),dict(max_km=32000))
        self.assertEqual(parse("2023 年款，2024 年上牌",[],{}),dict(year=2024,model_year=2023))
        self.assertEqual(parse("1-3wkm",[],dict(min_km=20000,max_km=25000)),
                         dict(min_km=20000,max_km=25000))
        for bad in ("4-2wkm","13.5-10w"):
            with self.assertRaises(ValueError):
                parse(bad,[],{})
        with self.assertRaises(ValueError):
            parse("1-3wkm",[],dict(min_km=30001))

    def test_strict_trim_and_gearbox(self):
        from gf_cloud import ai_search,validate
        q="示例L 2023款 330TSI 自动两驱优享版  2024 年上牌，1.5-3.2wkm，10-13.5w"
        f=parse(q,[],{})
        title="示例车 2023款 示例L 2.0TSI 330TSI 两驱优享版"
        car=dict(id="unknown",title=title,km=15000,price=10,year=2024,model_year=2023,
                 family="示例车",variant="示例L",engine="2.0TSI",series="",badge="",review="",city="示例城")
        confirmed=dict(car,id="confirmed",km=32000,price=13.5,title=title.replace("两驱","自动 两驱"))
        self.assertTrue(matches(confirmed,f))
        for change in (dict(km=14999),dict(km=32001),dict(year=2023),dict(model_year=2024),
                       dict(price=9.99),dict(price=13.51),dict(title=title.replace("两驱","手动两驱")),
                       dict(title=title.replace("330","300")),dict(title=title.replace("优享","豪华"))):
            self.assertFalse(matches(dict(car,**change),f))
        self.assertEqual(validate({"filters":f},"",[],{}),f)
        with patch("gf_cloud.inventory",return_value=([car],[])),patch("gf_cloud.secret",side_effect=AssertionError):
            for mode in ("sol","auto","deepseek","terra","luna"):
                result=ai_search(mode,q)
                self.assertEqual((result["total"],result["review"],result["ai"]["calls"]),(1,1,0))
                self.assertIn("自动挡待核",result["rows"][0]["review"])
                self.assertFalse(result["recommendations"])
                self.assertEqual(result["filters"],f)
        self.assertEqual(car["review"],"")
        from gf_finder import select
        self.assertEqual(select([car,confirmed],[],[],f)["recommendations"],["confirmed"])


class FinderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"history.sqlite3"
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE runs(run TEXT, filters TEXT, status TEXT);
            CREATE TABLE observations(run TEXT,position INTEGER,fingerprint TEXT,payload TEXT);
        """)
        records = [
            ("one", "奥迪 2025款 A6L 48V 3.0TFSI 55TFSI Quattro 尊享型", 19, 12000, ""),
            ("two", "奥迪 2025款 A6L 48V 3.0TFSI 55TFSI Quattro 尊享型", 28, 28000, ""),
            ("three", "奥迪 2024款 A6L 3.0TFSI 55 TFSI Quattro 旗舰型", 32, 31000, ""),
            ("other", "奥迪 2025款 A6L 2.0TFSI 45TFSI 臻选型", 25.55, 55000, ""),
            ("ev", "奥迪 2026款 A6L e-tron 首发版", 29, 8000, ""),
            ("suspect", "奥迪 2025款 A6L 3.0TFSI 55TFSI 尊享型", 1, 0, "待复核"),
            ("plain", "奥迪 A6L 2026款3.0T旗舰型", 30, 22000, ""),
        ]
        for run, filt, status, items in [
            ("001","奥迪A6L 0-2年","已到底",[("old", *records[0][1:])]),
            ("002","奥迪A6L 0-2年","已到底",records),
            ("003","奥迪A6L 1年以下","已到底",records[0:1]),
            ("004","奥迪A6L 0-2年","未完成",[("partial", *records[0][1:])]),
            ("005","奔驰C级 0-2年","已到底",[("benz","奔驰 C级 2025款 C 260 L 48V 1.5T 运动版", 23, 8000, "")]),
        ]:
            db.execute("INSERT INTO runs VALUES (?,?,?)", (run,filt,status))
            for i,(key,title,price,km,review) in enumerate(items,1):
                payload = dict(title=title,year=2025,km=km,price=price,
                               city="南京" if key=="two" else "北京", review=review)
                db.execute("INSERT INTO observations VALUES(?,?,?,?)",(run,i,key,json.dumps(payload)))
        db.commit()

    def find(self, q="", **params):
        return search(q, path=self.path, **params)

    def test_badge_not_price_or_displacement(self):
        for text in ["我要55的a6","奥迪 A6L 55 TFSI","５５ 的 Ａ６","帮我找一辆55的A6"]:
            s = self.find(text)
            self.assertEqual({r["id"] for r in s["rows"]}, {"one","two","three","suspect"})
            self.assertEqual(s["series_counts"]["a6"], 7)
        self.assertEqual(self.find("55万以内的A6")["total"],7)
        self.assertEqual(self.find("预算55的A6")["total"],7)
        self.assertEqual(self.find("A6 纯电")["rows"][0]["id"], "ev")
        self.assertEqual(self.find("奔驰 C260L")["total"],1)

    def test_scope_and_sources(self):
        self.assertEqual(self.find("全部 A6L")["total"],7)
        self.assertEqual(self.find("A6",scope="history")["total"],8)
        self.assertEqual(self.find("1年内的A6")["total"],1)
        self.assertEqual(self.find("A6 两年内")["total"],7)
        self.assertEqual(self.find("南京的A6")["rows"][0]["row"],2)
        self.assertEqual(self.find("A6",max_price=0)["total"],0)
        self.assertEqual(search(path=self.path.parent/"none")["rows"],[])

    def test_bounds(self):
        s = self.find("55的a6 预算30万 3万公里以内", min_price=19, max_km=28000)
        self.assertEqual([r["id"] for r in s["rows"]], ["one","two"])
        self.assertEqual(self.find("A6 28-32万 2024款 四驱")["total"],1)
        self.assertEqual(self.find("55的A6 2025年")["total"],4)
        self.assertEqual(self.find(series="a6",badge="55",city="南京")["total"],1)

    def test_rank(self):
        s = self.find("55的A6")
        self.assertEqual(s["review"],1)
        self.assertEqual(s["recommendations"],["one","two","three"])
        self.assertEqual(s["rows"][0]["median"],28)
        self.assertTrue(s["rows"][0]["caution"])
        self.assertEqual(self.find("55的A6",sort="price")["recommendations"],s["recommendations"])
        self.assertNotIn("suspect",s["recommendations"])
        self.assertIsNone(self.find("南京 55的A6")["rows"][0]["median"])

    def test_invalid(self):
        for params in [dict(max_km=-1),dict(min_price=28,max_price=12),
                       dict(sort="unknown"),dict(q="A6 55 或者 45"),dict(q="不要四驱")]:
            with self.assertRaises(ValueError):
                self.find(**params)

    def test_http(self):
        with patch.object(finder,"search",self.find), patch.object(finder,"models",return_value=[]), finder.ThreadingHTTPServer(
                ("127.0.0.1",0),finder.Handler) as server:
            thread = threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                self.assertTrue(finder.same_app(server.server_port))
                def get(url, **headers):
                    client = http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=3)
                    try:
                        client.request("GET",url,headers=headers)
                        res = client.getresponse()
                        return res.status,json.loads(res.read())
                    finally:
                        client.close()
                status,d = get("/api/search?"+urlencode({"q":"55的A6"}))
                self.assertEqual((status,d["total"]),(200,4))
                self.assertEqual(get("/api/search?path=other")[0],400)
                self.assertEqual(get("/api/search?q=a&q=b")[0],400)
                self.assertEqual(get("/api/search",Host="example.com")[0],403)
                self.assertEqual(get("/api/search",Origin="https://example.com")[0],403)
                self.assertEqual(get("/output/runs/history.sqlite3")[0],404)
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
