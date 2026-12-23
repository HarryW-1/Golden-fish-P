"""GF exterior and interior filters. The list displays both as unlabelled chips."""
import re

SINGLE = ("黑色","白色","银白色","红色","蓝色","银色","橙色","紫色","金色","灰色",
          "棕色","绿色","黄色","咖啡色","香槟色","粉色","米色","多色")
DUAL = tuple(c+"色/黑色" for c in ("米","红","灰","棕","白","紫"))
OPTIONS = {"车身颜色": SINGLE+("其他",), "内饰颜色": SINGLE+DUAL+("其他",)}
BOTH="黑色或白色"
BODY_COLORS=("黑色","白色")
# A slash separates exterior and interior. Only explicit colour alternatives
# and the compact 黑白 phrasing are expanded into two body filters.
_BOTH=re.compile(r"(?<!银)(?:外观(?:颜色)?|车身(?:颜色)?)?\s*"
    r"(?:黑(?:色|的)?\s*(?:和|或者?|与|及|、|,|，|加|\+)\s*白(?:色|的)?"
    r"|白(?:色|的)?\s*(?:和|或者?|与|及|、|,|，|加|\+)\s*黑(?:色|的)?"
    r"|黑白|白黑|黑色白色|白色黑色)(?:两种颜色|两色|色)?(?:都可以|都行|均可|任选)?"
    r"(?:外观|车身)?")
FIELDS = {"车身颜色":"body", "内饰颜色":"interior"}
_side = r"外观(?:颜色)?|车身(?:颜色)?|外色|内饰(?:颜色)?|内色|外|(?<![年万里以])内(?!年|的车)"
_shade = "|".join((*DUAL,"其他",*(v[:-1]+"色?" for v in sorted(SINGLE,key=len,reverse=True))))
_single="|".join((*sorted(SINGLE,key=len,reverse=True),"其他"))
_pair=re.compile(rf"(?P<body>{_single})\s*[/／|｜]\s*(?P<interior>{_single})")
_pattern = re.compile(
    rf"(?P<prefix>{_side})\s*[:：为]?\s*(?P<after>{_shade})"
    rf"|(?P<before>{_shade})\s*(?P<suffix>{_side})"
    rf"|(?P<pair>{_pair.pattern})"
    rf"|(?P<plain>{'|'.join(sorted(SINGLE,key=len,reverse=True))})")


def extract(text):
    """Remove colour phrases before either local or model-based interpretation."""
    colors={}
    def both(m):
        if re.search(r"(?:内饰(?:颜色)?|内色|不要|排除|非|除了|不选|不含)\s*[:：]?\s*$",text[:m.start()]):
            raise ValueError("黑白分两次采集仅适用于外观，请单独指定内饰颜色")
        if re.match(r"\s*内饰(?![颜色:： ]*(?:"+_shade+"))",text[m.end():]):
            raise ValueError("请分开指定外观和内饰颜色")
        colors["车身颜色"]=BOTH
        return " "
    text=_BOTH.sub(both,text)

    def put(key,value):
        if value not in OPTIONS[key] or colors.get(key,value)!=value:
            raise ValueError(key+"不支持该组合，请只选一种颜色")
        colors[key]=value

    def take(m):
        if re.search(r"(?:不要|排除|非|除了|不选|不含)\s*$",text[:m.start()]):
            raise ValueError("颜色暂不支持排除，请直接指定外观和内饰颜色")
        if m["pair"]:
            put("车身颜色",m["body"])
            put("内饰颜色",m["interior"])
            return " "
        side=m["prefix"] or m["suffix"] or ""
        value=m["after"] or m["before"] or m["plain"]
        if not value.endswith("色") and value!="其他":
            value+="色"
        key="内饰颜色" if side.startswith("内") else "车身颜色"
        put(key,value)
        return " "
    # A space before a fully labelled second field starts that field.
    text=re.sub(rf"({_single})\s+(?=(?:内饰|车身|外观)(?:颜色)?\s*[:：为]?\s*(?:{_shade}))",lambda m:m[1]+"\u200b",text)
    rest=_pattern.sub(take,text).replace("\u200b"," ")
    if re.search(r"外观颜色|车身颜色|内饰|外色|内色",rest):
        raise ValueError("未识别颜色，请分别指定外观颜色和内饰颜色")
    return rest.strip(), colors


def fields(options):
    return {name:options[k] for k,name in FIELDS.items() if k in options}


def detail_values(values):
    """Use the heading and the aligned value below it, never the seller description."""
    found={name:set() for name in FIELDS.values()}
    for (l,t,r,b),label,_ in values:
        label=re.sub(r"\s","",label)
        single={"车身颜色":"车身颜色","外观颜色":"车身颜色","内饰颜色":"内饰颜色"}.get(label)
        if not single and not re.fullmatch(r"(?:车身|外观)(?:颜色)?[/／|｜丨]内饰(?:颜色)?",label):
            continue
        h=b-t
        for (x,y,z,_),raw,_ in values:
            if not (b<=y<=b+h and abs((x+z)-(l+r))<=h):
                continue
            text=re.sub(r"\s","",raw).replace("／","/").replace("｜","|").replace("丨","|")
            if single:
                parts={single:text}
            else:
                pieces=text.split("|") if "|" in text else text.split("/",1)
                if len(pieces)!=2:
                    continue
                parts={"车身颜色":pieces[0],"内饰颜色":pieces[1]}
            for key,value in parts.items():
                if value in OPTIONS[key]:
                    found[FIELDS[key]].add(value)
    return {name:next(iter(v)) for name,v in found.items() if len(v)==1}


def matches(row,field,wanted):
    if field=="body" and wanted==BOTH:
        return row.get(field) in BODY_COLORS
    return row.get(field)==wanted


def split(plan):
    options=plan.get("options",{})
    if options.get("车身颜色")!=BOTH:
        return [plan]
    return [dict(plan,options={**options,"车身颜色":color}) for color in BODY_COLORS]
