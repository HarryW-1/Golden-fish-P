"""Local checks for automatic review. Never transmit the local name index."""
import re
from gf_finder import compact, title_text, title_contains, parse, LIMITS

UNSUPPORTED=re.compile(r"原版原漆|原厂漆|无事故|没有事故|保证车况|电池健康|零事故|无泡水|无火烧|或(?:者|是)?(?=\s*[\w])|二选一")
EXCLUDE=re.compile(r"不要(?!超过|高于|大于|多于)|别给我|排除|不含|不看|去掉|非改款")
DIGITS=dict(zip("零一二三四五六七八九",range(10)),两=2)
def numeric(m):
    s=m[0]
    if not any(k in s for k in "十百千万"):
        return "".join(str(DIGITS[x]) for x in s)
    total=value=0
    for c in s:
        if c in DIGITS:
            value=DIGITS[c]
        else:
            unit={"十":10,"百":100,"千":1000,"万":10000}[c]
            if unit==10000:
                total=(total+value)*unit
            else:
                total+=(value or 1)*unit
            value=0
    return str(total+value)

def explicit_limits(q,cities):
    """Check unambiguous Chinese numeric limits even inside exclusion queries."""
    text=re.sub(r"(里程|公里数|已跑|跑了)(不超过|不要超过|最多|不高于|上限|为)?([零一二两三四五六七八九十百千\d.]+万)(?![公千米\d])",r"\1\2\3公里",q)
    text=re.sub(r"[零一二两三四五六七八九十百千][零一二两三四五六七八九十百千万]*(?=公里|千米)",numeric,text)
    text=re.sub(r"[零一二两三四五六七八九十百千]+(?=万(?:元)?(?!公里|千米)|年内|年以下|(?:到|至)[一二两三四五六七八九十]+万)",numeric,text)
    text=re.sub(r"不要超过|不要高于|别超过","不超过",text)
    text=EXCLUDE.sub(" ",text)
    try:
        fields=parse(text,cities,{})
    except ValueError:
        return {}
    return {k:v for k,v in fields.items() if k in set(LIMITS)|{"year","model_year","age","badge","series","city","drive","transmission"}}

def known_words(question, data):
    """Rebuild from this search's completed batches, including new model years."""
    text=compact(question)
    # Also catch an explicit model code dropped in full, even if the requested
    # model has never been collected. A missing X9 cannot turn into all BMWs.
    terms=set(re.findall(r"(?<![a-z0-9])(?:[a-z]{1,5}\d{1,4}(?:li|l|i|t)?|\d{3}li)(?![a-z0-9])",text))
    terms.update(re.findall(r"运动经典版|运动版|豪华套装|尊享型|豪华型|领先型|max\+|pro\+",text))
    for title in {row["title"] for row in data}:
        parts=re.split(r"(?:19|20)\d\d款",title,maxsplit=1)
        if len(parts)!=2:
            continue
        left,right=parts
        tokens=left.split()+right.split()[:1]
        for token in tokens:
            word=compact(token).removesuffix("(进口)")
            if len(word)<2 or word.isdigit() or word not in text:
                continue
            if re.fullmatch(r"[\w+-]{2,24}",word) and not re.fullmatch(r"\d+(?:km|kwh|座|年|款)",word):
                terms.add(word)
    return terms

def issues(q, raw, criteria, result, data, cities):
    """Return a blocking problem and an optional independent-check reason."""
    explicit=explicit_limits(q,cities)
    for k,v in explicit.items():
        if k=="drive" and v=="四驱" and criteria.get(k) in ("quattro","4matic","xdrive"):
            continue
        if k=="drive" and any(v in w for w in criteria.get("terms",[])):
            continue
        supplied=criteria.get(k)
        if supplied==v or (k in LIMITS and supplied is not None and
                           (supplied<=v if k.startswith("max") else supplied>=v)):
            continue
        return "明确条件有遗漏或冲突（"+k+"）",""
    if EXCLUDE.search(q) and not criteria.get("exclude_terms"):
        return "未识别排除条件",""
    if "四驱" in q and not EXCLUDE.search(q) and not criteria.get("drive") and not any(
            v in " ".join(criteria.get("terms",[])) for v in ("quattro","xdrive","4matic","四驱","awd")):
        return "未识别驱动要求",""
    if re.search("少跑|里程(?:越少|最少|从低到高|少的优先)|优先里程少|公里数越少",q) and criteria.get("priority")!="km":
        return "未识别低里程偏好",""
    if re.search("能省就省|价格从低到高|便宜的排前|优先便宜|越便宜",q) and criteria.get("priority")!="price":
        return "未识别低价偏好",""
    if re.search("年款越新|新年款优先",q) and criteria.get("priority")!="year":
        return "未识别年款偏好",""
    if not result["rows"] and (criteria.get("terms") or criteria.get("exclude_terms")):
        return "","标题条件没有匹配结果"
    excluded=criteria.get("exclude_terms",[])
    for w in known_words(q,data):
        if any(w in x or x in w for x in excluded):
            continue
        if any(not title_contains(title_text(row["title"]),w,row["title"]) for row in result["rows"]):
            return "结果缺少原话中的在库车型词",""
    if any(k not in raw for k in explicit if k!="drive"):
        return "","Python 补全了原话中的明确条件"
    if EXCLUDE.search(q) or ("year" in criteria and "model_year" in criteria) or len(criteria)>=6:
        return "","含排除、双年份或多项组合条件"
    return "",""

def contradiction(text,card):
    """Check explicit ranking claims, median direction and mandatory price warning."""
    if card["low_price"] and ("核实" not in text or re.search("无需|不用|不必|不需",text)):
        return "缺少低价核实提醒"
    facts=card["facts"]
    for phrase in re.split(r"[，；。！？、,;]",text):
        for label,ranks in (("标价","最低|最高|居中|相同"),("里程","最少|最多|最低|最高|居中|相同"),
                            ("年款","最新|最早|居中|相同")):
            part=phrase.replace("价格","标价").replace("公里数","里程")
            claim=re.search(label+r"(?:为|是|在|候选中|本次|均|都|并列|的|中|最为)*("+ranks+")",part)
            if not claim:continue
            rank=claim[1]
            if label=="里程":
                rank={"最低":"最少","最高":"最多"}.get(rank,rank)
            if not any(s.startswith(label) and rank in s for s in facts):
                return "推荐理由与候选排序不符"
        comparison=re.search(r"(低于|高于|等于|持平)(?:同组)?中位价",phrase)
        relation=comparison[1].replace("持平","等于") if comparison else None
        if re.search(r"中位价(?:相同|持平|一致)",phrase):
            relation="等于"
        if relation and not any(relation+"同组中位价" in s for s in facts):
            return "推荐理由与中位价不符"
    return ""
