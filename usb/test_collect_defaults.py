"""Offline regression tests for GF model collection and public labels."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from auto_search import parse_args
from gf_jobs import Queue, execute
from gf_plan import collection_plan, parse


class Defaults(TestCase):
    def test_automatic(self):
        self.assertEqual(parse("两年以内的奥迪A6L")["city"],"全国")
        self.assertEqual(parse("杭州奥迪A6L，2年内")["city"],"杭州")
        self.assertEqual(parse("全国宝马5系")["ranges"],{"车龄":("0","7")})
        self.assertEqual(parse("杭州宝马5系，价格26到28万")["ranges"],
                         {"车龄":("0","7"),"价格":("26","28")})
        self.assertNotIn("ranges",parse("全国新到"))

    def test_explicit(self):
        for text,age in [("2年内",("0","2")),("车龄8到10年",("8","10")),("十年内",("0","10"))]:
            self.assertEqual(parse("杭州奥迪A6L，"+text)["ranges"],{"车龄":age})
        self.assertEqual(parse("全国宝马5系，2014至2016年上牌")["ranges"],{"上牌年份":("2014","2016")})
        self.assertEqual(parse("全国宝马5系 2015款")["ranges"],{})
        for suffix in ("不限车龄","车龄不限"):
            p=parse("全国宝马5系，"+suffix)
            self.assertTrue(p["all_ages"])
            self.assertEqual(collection_plan(p)["ranges"],{})
        with self.assertRaises(ValueError):
            parse("宝马5系，2年内，不限车龄")

    def test_queue_and_device(self):
        with TemporaryDirectory() as temp:
            path=Path(temp)/"history.sqlite3"
            queue=Queue(path)
            preview=queue.handle(dict(action="preview",text="全国宝马5系"))
            self.assertEqual(preview["plan"]["ranges"],{"车龄":("0","7")})
            queue.add("test",dict(kind="search",query="宝马5系",city="全国"),60)
            plan=queue.claim()[2]
            self.assertEqual(plan,preview["plan"])
            with patch("gf_jobs.phone_session"),patch("gf_jobs.Device"),patch("gf_jobs.Form") as form:
                form.return_value.apply.return_value=(["宝马5系","0-7年"],0)
                execute("test",plan,None,None,path)
                form.return_value.apply.assert_called_once_with("宝马5系",{"车龄":("0","7")},{})

    def test_providers(self):
        for provider in ("terra","deepseek"):
            with patch("gf_cloud.secret",return_value="offline"),patch("gf_cloud.transmit"),patch(
                    "gf_cloud.decode",return_value=({"kind":"search","query":"宝马5系"},())):
                self.assertEqual(parse("宝马5系",provider)["ranges"],{"车龄":("0","7")})
                self.assertEqual(parse("宝马5系，不限车龄",provider)["ranges"],{})

    def test_cli(self):
        for extra,expected in [([],{"车龄":("0","7")}),(["--all-ages"],{}),
                               (["--age","8","12"],{"车龄":("8","12")}),
                               (["--year","2012","2015"],{"上牌年份":("2012","2015")})]:
            with patch("sys.argv",["auto_search.py","--query","宝马5系",*extra]):
                self.assertEqual(parse_args()[1],expected)

    def test_public_labels(self):
        root=Path(__file__).parent
        self.assertIn("车龄 7 年以内",(root/"collector.html").read_text(encoding="utf-8"))
        for pattern in ("*.md","*.html","*.js","*.bat","*.py","reader/*.java"):
            for file in root.glob(pattern):
                self.assertNotIn("\u91d1\u9c7c",file.read_text(encoding="utf-8"),file.name)
