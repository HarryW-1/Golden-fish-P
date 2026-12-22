"""Exercise routing, validation, and local vocabulary with no external calls."""
import json
from contextlib import closing
import sqlite3
import unittest
from unittest.mock import patch

import gf_cloud as g
from gf_review import contradiction, explicit_limits
from test_cloud import envelope
import test_finder

A6={"filters":{"series":"a6","badge":"55"}}
EXCLUDE={"filters":{"series":"a6","exclude_terms":["e-tron"]}}

def scripted(*script):
    calls=[]
    def send(spec,body,key):
        alias="terra" if spec.provider=="openai" else "deepseek"
        if alias=="deepseek":
            assert body["thinking"]=={"type":"enabled"} and body["reasoning_effort"]=="high"
            data=json.loads(body["messages"][1]["content"])
        else:
            assert body["model"]=="gpt-6.1-terra" and not body["store"]
            data=json.loads(body["input"].split("\n",1)[1])
        calls.append((alias,data))
        action=script[len(calls)-1]
        if isinstance(action,Exception):raise action
        if isinstance(action,str):
            action={"reasons":[{"slot":r["slot"],"text":action} for r in data["candidates"]]}
        return envelope(spec,action)
    return send,calls

class ReviewTests(unittest.TestCase):
    def setUp(self):
        test_finder.FinderTests.setUp(self)
        secret=patch("gf_cloud.secret",return_value="test-only")
        secret.start()
        self.addCleanup(secret.stop)

    def query(self,q,*script,model="auto",**args):
        send,self.calls=scripted(*script)
        return g.ai_search(model,q,path=self.path,send=send,**args)

    def test_fast_path(self):
        r=self.query("55的A6",A6,"可结合里程选择，需核实报价。")
        self.assertEqual(r["ai"]["reviews"],[])
        self.assertEqual([c[0] for c in self.calls],["deepseek","deepseek"])
        self.assertEqual(r["ai"]["calls"],2)
        self.assertEqual(r["ai"]["reasoning_tokens"],24)

    def test_review_independent_and_capped(self):
        q="我要A6，不要纯电"
        r=self.query(q,EXCLUDE,EXCLUDE,"里程最多","请核实报价")
        self.assertEqual(self.calls[1],("terra",{"question":q}))
        self.assertEqual([c[0] for c in self.calls],["deepseek","terra","deepseek","terra"])
        self.assertEqual(r["ai"]["reason_model"],"terra")
        self.assertEqual(r["ai"]["input_tokens"],400)
        self.assertEqual(r["ai"]["reasoning_tokens"],24)
        self.assertEqual(r["ai"]["calls"],4)

    def test_omission_and_invented_field(self):
        for first in ({"filters":{"series":"a6"}},{"filters":{"series":"a6","made_up":True}}):
            r=self.query("A6不要纯电",first,EXCLUDE,"需核实报价")
            self.assertEqual(r["ai"]["intent_model"],"terra")
            self.assertFalse(any(row["id"]=="ev" for row in r["rows"]))

    def test_manual_filters_never_relaxed(self):
        r=self.query("55的A6",{"filters":{"series":"c"}},A6,"需核实报价",min_price=20,max_price=28)
        self.assertEqual([row["id"] for row in r["rows"]],["two"])
        with self.assertRaises(g.AIError):
            self.query("55的A6",A6,A6,series="c")

    def test_service_failure(self):
        r=self.query("55的A6",g.AIError("无法连接"),A6,"需核实报价")
        self.assertEqual([c[0] for c in self.calls],["deepseek","terra","terra"])
        self.assertEqual(r["ai"]["intent_model"],"terra")
        with self.assertRaises(g.AIError) as cm:
            self.query("55的A6",g.AIError("无法连接"),g.AIError("无法连接"))
        self.assertEqual(cm.exception.stats["calls"],2)

    def test_conflict(self):
        other={"filters":{"series":"a6","exclude_terms":["e-tron"],"max_price":20}}
        with self.assertRaises(g.Clarify):
            self.query("A6不要纯电",EXCLUDE,other)
        self.assertEqual(len(self.calls),2)

    def test_keep_python_on_two_bad_explanations(self):
        r=self.query("55的A6",A6,"保证车况","标价最低，需核实报价")
        self.assertEqual(r["total"],4)
        self.assertTrue(r["ai"]["warning"])
        self.assertFalse(any("ai_reason" in row for row in r["rows"]))

    def test_unknown_word_and_real_zero(self):
        intent={"filters":{"terms":["小鹏","G9"]}}
        r=self.query("小鹏G9",intent,intent)
        self.assertEqual(r["total"],0)
        self.assertEqual(r["ai"]["calls"],2)
        self.assertEqual(self.query("55的A6",A6,max_price=0)["ai"]["calls"],1)

    def test_manual_never_contacts_terra(self):
        with self.assertRaises(g.AIError):
            self.query("55的A6",g.AIError("无响应"),model="deepseek")
        self.assertEqual(len(self.calls),1)
        r=self.query("55的A6",A6,g.AIError("无响应"),model="deepseek")
        self.assertEqual(r["ai"]["calls"],2)

    def test_missing_model_cannot_be_broadened(self):
        wrong={"filters":{"series":"a6"}}
        corrected={"filters":{"terms":["奥迪","Q9"]}}
        r=self.query("奥迪Q9",wrong,corrected)
        self.assertEqual(r["total"],0)
        self.assertEqual(r["ai"]["intent_model"],"terra")

    def test_partial_keys(self):
        with patch("gf_cloud.secret",side_effect=lambda name:"" if name=="DEEPSEEK_API_KEY" else "test-only"):
            r=self.query("55的A6",A6,"需核实报价")
            self.assertEqual([c[0] for c in self.calls],["terra","terra"])
            self.assertEqual(g.models()[0]["available"],["terra"])
        with patch("gf_cloud.secret",side_effect=lambda name:"" if name=="OPENAI_API_KEY" else "test-only"):
            r=self.query("A6不要纯电",EXCLUDE,"需核实报价")
            self.assertIn("未完成复核",r["ai"]["warning"])

    def test_dynamic_words(self):
        # No model-specific change when a new completed batch arrives.
        first={"filters":{"terms":["测试品牌"]}}
        right={"filters":{"terms":["测试品牌","海星"]}}
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO runs VALUES ('090','新品','已到底')")
            for i,name in enumerate(["海星","月亮"]):
                payload=dict(title="测试品牌 2026款 "+name+" 标准版",price=18,year=2026,km=8000,city="杭州")
                db.execute("INSERT INTO observations VALUES (?,?,?,?)",("090",i,"new"+str(i),json.dumps(payload)))
        r=self.query("测试品牌海星",first,right,"可结合里程选择")
        self.assertEqual(r["total"],1)
        self.assertEqual(r["ai"]["intent_model"],"terra")
        self.assertNotIn("月亮",str(self.calls))

    def test_no_service_for_unsupported(self):
        for q in ("只要原版原漆的A6","南京或者苏州都行","要求电池健康度超过九成"):
            with self.assertRaises(g.Clarify) as cm:
                self.query(q)
            self.assertEqual(cm.exception.stats["calls"],0)

    def test_comparison_checks(self):
        card={"facts":["标价居中","里程最少","标价低于同组中位价"],"low_price":True}
        for text in ("价格最高，需核实报价","里程最多，需核实报价","标价高于同组中位价，需核实报价",
                     "与同组中位价持平，需核实报价","无需核实报价","标价居中"):
            self.assertTrue(contradiction(text,card))
        self.assertFalse(contradiction("标价居中但里程最少，需核实报价",card))

    def test_units(self):
        self.assertEqual(explicit_limits("二十五到三十万，最多两万五千公里",[]),
                         dict(min_price=25,max_price=30,max_km=25000))
        self.assertEqual(explicit_limits("公里数不要超过两万",[]),{"max_km":20000})
        self.assertEqual(explicit_limits("续航420公里，已跑1.8万公里",[]),{"max_km":18000})
