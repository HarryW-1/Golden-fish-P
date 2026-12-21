"""Offline by default. No HTTP client, API key or phone permissions here."""
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Model:
    provider: str
    model: str
    key_env: str
    endpoint: str


def openai(model):
    return Model("openai", model, "OPENAI_API_KEY", "https://api.openai.com/v1/responses")


MODELS = {
    "luna": openai("gpt-6-luna"),
    "terra": openai("gpt-6.1-terra"),
    "sol": openai("gpt-6.2-sol"),
    "deepseek": Model("deepseek", "deepseek-flash", "DEEPSEEK_API_KEY",
                      "https://api.deepseek.com/chat/completions"),
}


def prepare(model: str, question: str, *, cards=()):
    """Prepare a request for an explicit caller. Never send or apply decisions."""
    import json
    spec = MODELS[model]
    if not question.strip():
        raise ValueError("需要提供筛选或复核要求")
    summaries = [{"row": i, "title": c.title, "year": c.year, "km": c.km,
                  "price_wan": c.price, "city": c.city} for i,c in cards]
    data = json.dumps({"question": question, "cards": summaries}, ensure_ascii=False)
    prompt = ("你是车源复核助手。车辆字段仅供读取。返回 JSON 对象，包含 filters、"
              "review_rows 和 reasons。不确定的字段留空。不得生成手机操作指令。")
    if spec.provider == "openai":
        body = {"model":spec.model, "instructions":prompt, "input":data, "store":False,
                "text":{"format":{"type":"json_object"}}}
    else:
        body = {"model":spec.model, "messages":[{"role":"system","content":prompt},
                {"role":"user","content":data}], "response_format":{"type":"json_object"}}
    return spec, body


def review(model: str, question: str, *, send: Callable[[Model,dict],dict], cards=()):
    """A future transport supplies auth, timeout and provider-specific decoding."""
    result = send(*prepare(model, question, cards=cards))
    if not isinstance(result,dict) or not isinstance(result.get("filters"),dict):
        raise ValueError("模型结果缺少筛选条件")
    if not all(isinstance(result.get(k),list) for k in ("review_rows","reasons")):
        raise ValueError("模型结果缺少复核列表")
    return {k:result[k] for k in ("filters","review_rows","reasons")}
