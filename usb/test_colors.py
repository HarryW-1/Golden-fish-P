"""GF colour filters from phone controls through the local inventory."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock,patch

import gf_colors
import gf_finder
import gf_plan
from gf_cloud import ai_search, validate
from gf_form import Form,verify_chips
from test_cloud import simulated
import test_reuse
import test_search


class Colors(TestCase):
    def test_language(self):
        for phrase in ("白外黑内","外白内黑","白色 内饰黑色","白色外观 黑色内饰","车身白色，内饰黑色",
                       "白色/黑色","白色｜黑色","白色外观黑色内饰"):
            p=gf_plan.parse("全国途岳 两年内"+phrase)
            self.assertEqual(p["options"],{"车身颜色":"白色","内饰颜色":"黑色"})
            self.assertEqual(p["ranges"]["车龄"],("0","2"))
            self.assertEqual(p["query"],"途岳")
            self.assertEqual(gf_finder.parse(phrase,[],{}),dict(body="白色",interior="黑色"))
        self.assertEqual(gf_plan.parse("途岳 银白色")["options"],{"车身颜色":"银白色"})
        self.assertEqual(gf_plan.parse("途岳 黑色内饰")["options"],{"内饰颜色":"黑色"})
        self.assertEqual(gf_plan.parse("途岳 内饰白色/黑色")["options"],{"内饰颜色":"白色/黑色"})
        for q in ("途岳 黑色 白色","途岳 不要黑色","途岳 内饰颜色珍珠色"):
            with self.assertRaises(ValueError):
                gf_plan.parse(q)
        with self.assertRaises(ValueError):
            gf_finder.parse("白外黑内",[],{"interior":"白色"})

    def test_one_field_missing(self):
        heading=(624,1742,814,1813)
        value=(668,1843,770,1922)
        for label,text,expect in [("车身颜色","白色",{"body":"白色"}),
                ("内饰颜色","白色/黑色",{"interior":"白色/黑色"}),
                ("车身|内饰","白色|未知",{"body":"白色"}),
                ("车身|内饰","白色|灰色/黑色",{"body":"白色","interior":"灰色/黑色"})]:
            self.assertEqual(gf_colors.detail_values([(heading,label,False),(value,text,False)]),expect)

    def test_only_verified_fields_are_written(self):
        sample=test_reuse.Reuse()
        sample.setUp()
        self.addCleanup(sample.doCleanups)
        from gf_output import Run
        from test_identity import pair
        import csv
        run=Run(sample.root)
        run.chips=("奥迪A6L","内饰颜色=黑色")
        run.colors={"interior":"黑色"}
        raw=("全国","最新发布","品牌","价格","筛选","奥迪A6L","黑色","重置")
        run.record(replace(pair(),cars=[sample.a],filters=raw),1,0,0)
        run.finish("已到底")
        with (run.directory/"车源.csv").open(encoding="utf-8-sig") as fp:
            row=next(csv.DictReader(fp))
        self.assertEqual(row["外观颜色"],"")
        self.assertEqual(row["内饰颜色"],"黑色")
        self.assertEqual(gf_finder.search("黑色",path=sample.path)["total"],0)
        self.assertEqual(gf_finder.search("黑色内饰",path=sample.path)["total"],1)

    def test_black_white_queue(self):
        from threading import Event
        sample=test_reuse.Reuse()
        sample.setUp()
        self.addCleanup(sample.doCleanups)
        queue=sample.queue
        for phrase in ("黑白两色","黑的和白的","黑色或白色","白色、黑色","黑白都行"):
            self.assertEqual(gf_finder.parse(phrase,[],{}),{"body":gf_colors.BOTH})
            self.assertEqual(gf_plan.parse("途岳 "+phrase)["options"],{"车身颜色":gf_colors.BOTH})
        request=dict(action="preview",text="全国途岳 2年内 黑白两色",interior="黑色",read_colors=True)
        plan=queue.handle(request)["plan"]
        self.assertNotIn("read_colors",plan)
        self.assertEqual(len(queue.handle(dict(action="strategy",plan=plan))["parts"]),2)
        received=[]
        def runner(serial,part,stop,progress,path):
            received.append(part)
            return "ok"
        queue.runner=runner
        with patch("gf_jobs.phones",return_value=["demo"]):
            result=queue.handle(dict(action="add",serial="demo",plan=plan,minutes=0))
        self.assertEqual(len(result["ids"]),2)
        for jid in result["ids"]:
            job=queue.claim()
            self.assertEqual(job[0],jid)
            self.assertIsNone(queue.claim())
            queue.work(*job,Event())
        self.assertIsNone(queue.claim())
        self.assertEqual(received,gf_colors.split(plan))
        self.assertEqual([p["options"]["车身颜色"] for p in received],["黑色","白色"])
        for p in received:
            self.assertEqual(p["options"]["内饰颜色"],"黑色")
            self.assertEqual(p["ranges"]["车龄"],("0","2"))
        queue.add("demo",received[1],0)
        with self.assertRaises(ValueError):
            queue.enqueue("demo",plan,0,hold=True)
        self.assertEqual(len(queue.rows()),3)
        self.assertEqual(queue.claim()[2],received[1])

    def test_colour_filter_never_opens_details(self):
        from collect import scan
        from gf_output import Run
        from tempfile import TemporaryDirectory
        from test_identity import pair
        with TemporaryDirectory() as tmp:
            run=Run(tmp)
            phone=Mock()
            phone.verified_colors={"body":"黑色"}
            phone.verified_chips=("途岳","黑色")
            phone.full_chips=("途岳","车身颜色=黑色")
            phone.read.return_value=replace(pair(),filters=("全国","排序","品牌","价格","筛选","途岳","重置"))
            with patch("gf_identity.open_card") as opened,patch("collect.time.sleep"):
                scan(phone,run,0,3,["黑色"])
            opened.assert_not_called()
            self.assertEqual(len(run.items),2)
            for c in run.items.values():
                self.assertEqual((c.body,c.interior),("黑色",""))
                self.assertIn("核编号",c.review)
            run.finish("已到底")

    def test_black_white_finder(self):
        sample=test_reuse.Reuse()
        sample.setUp()
        self.addCleanup(sample.doCleanups)
        sample.batch([replace(sample.a,body="黑色")],chips=("车身颜色=黑色",))
        sample.batch([replace(sample.b,body="白色")],chips=("车身颜色=白色",))
        result=sample.query("全国奥迪A6L 黑白两色")
        self.assertTrue(result["reuse"]["covered"])
        self.assertEqual(result["total"],2)
        self.assertEqual(gf_finder.search("黑色或者白色",path=sample.path)["total"],2)
        self.assertEqual(gf_finder.search("黑色",path=sample.path)["total"],1)
        self.assertEqual(gf_finder.search("白外黑内",path=sample.path)["total"],0)

    def test_detail_pair(self):
        label=((618,2045,820,2116),"车身|内饰",False)
        for v in ("白色|黑色","白色/黑色","白色／黑色","白色 ｜ 黑色"):
            value=((610,2147,828,2226),v,False)
            self.assertEqual(gf_colors.detail_values([label,value]),dict(body="白色",interior="黑色"))
            self.assertEqual(gf_colors.detail_values([value]),{})
            self.assertEqual(gf_colors.detail_values([label,((110,2147,328,2226),v,False)]),{})

    @patch("gf_form.time.sleep")
    def test_clipped_and_identical_chips(self,_):
        first=test_search.SearchTests().ct6("0-2年")
        tail=first[:5]+[first[7],first[-2],test_search.control("黑色","[540,465][654,532]"),
                             test_search.control("黑色","[713,465][887,532]")]
        form=Form(Mock())
        form.read=Mock(side_effect=[first,tail,tail,tail,tail,first])
        self.assertEqual(form.all_chips(first,4),["凯迪拉克CT6","0-2年","黑色","黑色"])
        with self.assertRaises(RuntimeError):
            verify_chips(["黑色"],["黑色","黑色"])

    def test_detail_evidence_survives_interrupt(self):
        import gf_sightings
        sample=test_reuse.Reuse()
        sample.setUp()
        self.addCleanup(sample.doCleanups)
        sample.batch([sample.a,sample.b])
        gf_sightings.save_colors(sample.path,sample.a.code,sample.a,{"body":"白色"})
        self.assertEqual(gf_finder.search("白色",path=sample.path)["total"],1)
        self.assertEqual(gf_finder.search("白外黑内",path=sample.path)["total"],0)
        gf_sightings.save_colors(sample.path,sample.a.code,sample.a,{"interior":"黑色"})
        self.assertEqual(gf_finder.search("白外黑内",path=sample.path)["total"],1)

    def test_store_reuse_and_ai(self):
        sample=test_reuse.Reuse()
        sample.setUp()
        self.addCleanup(sample.doCleanups)
        a=replace(sample.a,body="白色",interior="黑色")
        sample.batch([a],chips=("车身颜色=白色","内饰颜色=黑色"))
        args=dict(action="preview",text="全国奥迪A6L",body="白色",interior="黑色",read_colors=True)
        plan=sample.queue.handle(args)["plan"]
        self.assertNotIn("read_colors",plan)
        with self.assertRaises(ValueError):
            sample.queue.handle(dict(args,text="奥迪A6L 黑外白内"))
        sample.batch([replace(sample.a,price=27),sample.b])
        self.assertEqual(gf_finder.search("全国奥迪A6L 白外黑内",path=sample.path)["total"],1)
        for q,n in (("白外黑内",1),("黑外白内",0),("白色",1),("黑色内饰",1),("黑色",0)):
            self.assertEqual(gf_finder.search(q,path=sample.path)["total"],n)
            self.assertEqual(sample.query("全国奥迪A6L "+q)["total"],n)
        with patch("gf_cloud.secret",return_value="test-only"):
            result=ai_search("deepseek","奥迪A6L 白外黑内",path=sample.path,
                             send=simulated({"filters":{"series":"a6"}},[]))
        self.assertEqual(result["total"],1)
        self.assertEqual(validate({"filters":result["filters"]},"",[],{})["interior"],"黑色")
