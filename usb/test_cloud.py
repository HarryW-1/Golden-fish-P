"""Offline provider contracts. No credentials, calls or local history required."""
import http.client
import json
import threading
import unittest
from unittest.mock import patch

import finder
import gf_cloud as cloud
import test_finder


def envelope(spec, value):
    answer=json.dumps(value,ensure_ascii=False)
    if spec.provider=="openai":
        details={"reasoning_tokens":15} if spec.model=="gpt-6.2-sol" else {}
        return dict(status="completed",usage=dict(input_tokens=100,output_tokens=40,output_tokens_details=details),
                    output=[dict(type="message",content=[dict(type="output_text",text=answer)])])
    return dict(choices=[dict(finish_reason="stop",message=dict(content=answer))],
                usage=dict(prompt_tokens=100,completion_tokens=40,
                           completion_tokens_details=dict(reasoning_tokens=12)))


def simulated(intent, calls):
    def send(spec,body,key):
        assert key=="test-only"
        calls.append(body)
        if spec.provider=="openai":
            assert not body["store"] and body["text"]["format"]["type"]=="json_object"
            sol=spec.model=="gpt-6.2-sol"
            assert body["reasoning"]["effort"]==("low" if sol else "none")
            assert body["max_output_tokens"]==(4096 if sol else 768)
            prefix, raw=body["input"].split("\n",1)
            assert "json" in prefix.lower()
        else:
            assert body["response_format"]["type"]=="json_object"
            assert body["thinking"]=={"type":"enabled"} and body["reasoning_effort"]=="high"
            assert body["max_tokens"]==8192
            raw=body["messages"][1]["content"]
        obj=json.loads(raw)
        if "question" in obj:
            assert set(obj)=={"question"}
            return envelope(spec,intent)
        assert 0<len(obj["candidates"])<=3
        assert set(obj)=={"偏好","candidates"}
        for card in obj["candidates"]:
            assert set(card)=={"slot","low_price","facts"} and card["facts"]
        return envelope(spec,dict(reasons=[
            dict(slot=r["slot"],text="标价偏低，需核实报价。" if r["low_price"] else "可结合里程和标价比较。")
            for r in obj["candidates"]]))
    return send


class TestCloud(unittest.TestCase):
    def setUp(self):
        test_finder.FinderTests.setUp(self)
        patcher=patch("gf_cloud.secret",return_value="test-only")
        self.addCleanup(patcher.stop)
        patcher.start()
        self.calls=[]
        self.intent={"filters":{"series":"a6","badge":"55"}}

    def query(self,model="luna", q="我要55的A6", **params):
        return cloud.ai_search(model,q,path=self.path,send=simulated(self.intent,self.calls),**params)

    def test_providers(self):
        for model in cloud.LABELS:
            with self.subTest(model=model):
                s=self.query(model)
                self.assertEqual(s["total"],4)
                self.assertEqual(s["recommendations"],["one","two","three"])
                self.assertEqual(sum("ai_reason" in r for r in s["rows"]),3)
                self.assertEqual((s["ai"]["calls"],s["ai"]["input_tokens"],s["ai"]["output_tokens"]),(2,200,80))
                self.assertEqual(s["ai"]["reasoning_tokens"],{"sol":30,"deepseek":24}.get(model,0))
                self.assertEqual(self.calls[-1]["model"],cloud.MODELS[model].model)

    def test_sol_registration_and_partial_usage(self):
        with patch("gf_cloud.secret",side_effect=lambda key:"test-only" if key=="OPENAI_API_KEY" else ""):
            cfg={m["id"]:m for m in cloud.models()}
            self.assertEqual(cfg["sol"]["model"],"gpt-6.2-sol")
            self.assertTrue(cfg["sol"]["ready"])
            self.assertFalse(cfg["deepseek"]["ready"])
            self.assertEqual(self.query("sol",max_price=0)["ai"]["reasoning_tokens"],15)

    def test_prompt_contract(self):
        for model in cloud.LABELS:
            self.query(model)
            for req,prompt in zip(self.calls[-2:],(cloud.INTENT,cloud.EXPLAIN)):
                actual=req.get("instructions") or req["messages"][0]["content"]
                self.assertEqual(actual,prompt)
        for term in ("year","model_year","terms","exclude_terms","badge","clarify","max_km"):
            self.assertIn(term,cloud.INTENT)

    def test_specific_filters(self):
        for filters in (dict(series="a6",model_year=2024,year=2025),
                        dict(series="5",terms=["525li","豪华套装"]),
                        dict(series="c",terms=["c260l","运动版"],exclude_terms=["皓夜"])):
            self.assertEqual(cloud.validate({"filters":filters},"",[],{}),filters)
        with self.assertRaises(ValueError):
            cloud.validate({"filters":{"year":[2026]}},"",[],{})

    def test_home_vocabulary(self):
        self.assertIn("普拉多",cloud.intent_prompt("丰田霸道"))
        self.assertNotIn("普拉多",cloud.intent_prompt("比亚迪海豚"))
        variants=[
            ("丰田霸道，2.7排量",["丰田","霸道","2.7L"],["丰田","普拉多","2.7"]),
            ("奥迪Q7要55的",["奥迪","Q7","55"],["奥迪","q7","55tfsi"]),
            ("奥迪Q7不超过55万",["奥迪","Q7"],["奥迪","q7"]),
        ]
        for q,terms,expected in variants:
            self.assertEqual(cloud.validate({"filters":{"terms":terms}},q,[],{})["terms"],expected)
        with self.assertRaises(cloud.AIError):
            cloud.validate({"filters":{"terms":["GT版","Pro版"]}},"GT版或者Pro版",[],{})

    def test_range_not_odometer(self):
        f={"terms":["小米","SU7","830km"]}
        c=cloud.validate({"filters":f},"小米SU7续航830公里，已跑2万公里以内",[],{})
        self.assertEqual(c["max_km"],20000)
        self.assertNotIn("max_km",cloud.validate({"filters":f},"小米SU7 830公里续航",[],{}))

    def test_comparisons_use_exact_shortlist_and_peer_group(self):
        picks=[dict(price=p,km=k,model_year=y,saving=d,caution=c) for p,k,y,d,c in (
            (29,25000,2025,0,""),(28,26000,2025,1,"核实"),(29,27500,2024,-1,""))]
        cards=cloud.comparison_facts(picks)
        self.assertEqual(cards[0]["facts"],["标价并列最高","里程最少","年款并列最新","标价等于同组中位价"])
        self.assertEqual(cards[1]["facts"],["标价最低","里程居中","年款并列最新","标价低于同组中位价"])
        self.assertTrue(cards[1]["low_price"])
        self.assertIn("标价高于同组中位价",cards[2]["facts"])
        solo=dict(picks[0],saving=None,model_year=0)
        self.assertEqual(cloud.comparison_facts([solo])[0]["facts"],["同组样本不足，无法比价"])
        self.assertEqual(cloud.comparison_facts([solo,picks[0]])[0]["facts"],
                         ["标价相同","里程相同","同组样本不足，无法比价"])

    def test_manual_intersection(self):
        self.intent["filters"].update(max_price=32,priority="km")
        s=self.query(max_price=28, min_price=20)
        self.assertEqual([r["id"] for r in s["rows"]],["two"])
        self.assertEqual(s["filters"]["max_price"],28)

    def test_ai_preferences_and_exclusions(self):
        self.intent["filters"]={"series":"a6","priority":"km","exclude_terms":["e-tron"]}
        s=self.query(q="只看A6，不要电车，越少公里越好")
        self.assertEqual(s["total"],6)
        self.assertEqual(s["recommendations"],["one","plain","two"])

    def test_clarification_and_bad_output(self):
        for intent in [{"clarify":True},{"filters":{"sql":"SELECT"}},{"filters":{"age":-1}},
                       {"filters":{"series":"c"}},{"filters":{"badge":"45"}},{"filters":{"terms":[None]}}]:
            self.intent=intent
            with self.assertRaises((cloud.AIError,ValueError)):
                self.query()

    def test_no_results_one_request(self):
        s=self.query(max_price=0)
        self.assertEqual((s["total"],len(self.calls)),(0,1))

    def test_no_key_or_private_input(self):
        with patch("gf_cloud.secret",return_value=""), self.assertRaises(cloud.AIError):
            self.query()
        with self.assertRaises(ValueError):
            self.query(q="联系 13800000000")
        self.assertEqual(self.calls,[])

    def test_invalid_explanation_preserves_python(self):
        spec=cloud.MODELS["terra"]
        with patch("gf_cloud.reasons",side_effect=cloud.AIError("编号错误")):
            s=self.query("terra")
            self.assertEqual(s["total"],4)
            self.assertIn("编号错误",s["ai"]["warning"])
            self.assertFalse(any("ai_reason" in r for r in s["rows"]))
        for item in [dict(slot=2,text="推荐"),dict(slot=1,text="标价只需1万"),dict(slot=1,text="保证无事故"),
                     dict(slot=1,text="价格与车况较均衡"),dict(slot=1,text="车况较新的选择")]:
            with self.assertRaises(cloud.AIError):
                cloud.reasons({"reasons":[item]},1)
        with self.assertRaises(cloud.AIError):
            cloud.decode(spec,{"status":"incomplete"})

    def test_http_controls(self):
        with patch("finder.ai_search",side_effect=lambda **params:self.query(**params)), finder.ThreadingHTTPServer(
                ("127.0.0.1",0),finder.Handler) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                def post(headers,**extra):
                    c=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=3)
                    try:
                        c.request("POST","/api/ai-search",json.dumps(dict(model="luna",q="55的A6",**extra)),headers)
                        response=c.getresponse()
                        return response.status,json.loads(response.read())
                    finally:
                        c.close()
                headers={"Content-Type":"application/json","X-GF-Action":"search"}
                self.assertEqual(post({})[0],403)
                self.assertEqual(post(dict(headers,Origin="https://example.com"))[0],403)
                self.assertEqual(post(headers,send="x")[0],400)
                self.assertEqual(post(headers,path="x")[0],400)
                self.assertEqual(len(self.calls),0)
                status,data=post(headers)
                self.assertEqual((status,data["total"]),(200,4))
                self.assertNotIn("test-only",json.dumps(data))
            finally:
                server.shutdown()
                thread.join()


if __name__=="__main__":
    unittest.main()
