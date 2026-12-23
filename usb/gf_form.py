"""GF search and custom filters. Only the dedicated automatic entry uses this."""
from dataclasses import dataclass
from decimal import Decimal
import re
import time
from collections import Counter

from gf_colors import OPTIONS as COLORS, fields as color_fields
from gf_cards import overlap, PACKAGE, RECT, SORT_NAMES
from gf_device import FieldChanged
from listings import BLOCKED, normalize
from ui_probe import hierarchy

# UI units. Keep both bounds explicit, in particular a zero lower bound.
UNITS = {"车龄":"年", "价格":"万", "里程":"万公里", "排量":"T/L", "上牌年份":"年"}
CATEGORIES = {
    **COLORS,
    "车辆类型": ("轿车","越野车/SUV","商务车/MPV","跑车","皮卡","面包车","客车","货车","房车","敞篷","轿跑车","新能源","旅行车","掀背"),
    "热门筛选": ("降价","检测报告","在店","寄售车","保障金车源"),
}
COUNT = re.compile(r"已为您找到\s*([\d,]+)\s*辆车")
DENIED = re.compile("验证码|滑块验证|登录后|安全校验|电话联系|车源详情|打意向金|聊价格|确认付款|立即支付|复制链接|分享文案")


def query_text(text):
    value = " ".join(text.split())
    if not re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9][\u3400-\u9fffA-Za-z0-9 .()（）+\-]{0,47}",value):
        raise ValueError("请输入 1–48 个有效的车型字符")
    if DENIED.search(value) or BLOCKED.search(value) or re.search(r"\d{10,}",value):
        raise ValueError("只支持搜索车型，不接受操作指令或电话号码")
    return value


def number(text):
    return format(Decimal(text),"f").rstrip("0").rstrip(".") if "." in text else str(int(text))


def ranges_for(raw):
    ranges = {}
    for key,pair in raw.items():
        if key not in UNITS or len(pair)!=2:
            raise ValueError("范围需要上下限")
        low,high = (str(v).strip() for v in pair)
        pattern = r"\d{1,5}" if key in ("车龄","上牌年份") else r"\d{1,5}(?:\.\d{1,2})?"
        if not all(re.fullmatch(pattern,v) for v in (low,high)):
            raise ValueError(f"{key}范围需要填写两个非负数字")
        if Decimal(low)>Decimal(high) or Decimal(high)==0:
            raise ValueError(f"{key}上下限顺序不正确")
        if key=="上牌年份" and not all(1900<=int(v)<=2100 for v in (low,high)):
            raise ValueError("上牌年份请填写四位公历年份")
        ranges[key]=(number(low),number(high))
    if "车龄" in ranges and "上牌年份" in ranges:
        raise ValueError("车龄与上牌年份请二选一，以免条件互相覆盖")
    return ranges


@dataclass(frozen=True)
class Field:
    bounds: str
    text: str
    edit: bool
    focus: bool
    active: bool

    @property
    def rect(self):
        return tuple(map(int,RECT.fullmatch(self.bounds).groups()))


def extract(raw):
    fields=[]
    for n in hierarchy(raw).iter("node"):
        if n.get("package")!=PACKAGE or n.get("password")=="true":
            raise RuntimeError("页面包含其他应用或密码框")
        bounds=n.get("bounds","")
        if not RECT.fullmatch(bounds):
            continue
        edit=n.get("class","").endswith("EditText")
        text=(n.get("text") or "") if edit else (n.get("text") or n.get("content-desc") or "").strip()
        if BLOCKED.search(text) or DENIED.search(text):
            raise RuntimeError("检测到非筛选页面或验证提示，已停止")
        field=Field(bounds,text,edit,
                    n.get("focused")=="true",n.get("enabled")=="true" and n.get("clickable")=="true")
        l,t,r,b=field.rect
        if r>l>=0 and b>t>=0:
            fields.append(field)
    return fields


def only(items, what):
    found=list(items)
    if len(found)!=1:
        raise RuntimeError(f"未能唯一定位{what}（匹配 {len(found)} 个），已停止")
    return found[0]


def labels(fields):
    return {f.text for f in fields if f.text and not f.edit}


def listing(fields):
    return listing_header(fields) and "价格" in labels(fields) and "高级筛选" not in labels(fields)


def panel(fields):
    return "高级筛选" in labels(fields) and not listing_header(fields)


def listing_header(fields):
    names=labels(fields)
    return {"品牌","筛选"}.issubset(names) and not names.isdisjoint(SORT_NAMES)


def city_button(fields):
    if not listing(fields) or "默认排序" in labels(fields):
        raise RuntimeError("请将车源应用停在找车首页或列表，关闭浮层")
    top=only((n for n in fields if n.text=="筛选" and n.active),"筛选入口").rect[1]
    width=max(n.rect[2] for n in fields)
    return only((n for n in fields if n.active and not n.edit and n.rect[3]<=top
                 and n.rect[2]<width*.42 and re.fullmatch(r"[\u3400-\u9fff·]{2,15}",n.text)),"顶部城市")


def city_box(fields):
    if "地区选择" not in labels(fields) or listing_header(fields):
        raise RuntimeError("已离开地区选择")
    width=max(n.rect[2] for n in fields)
    return only((n for n in fields if n.active and n.edit and n.rect[0]<=.08*width
                 and n.rect[1]<.45*width and n.rect[2]-n.rect[0]>.5*width),"城市搜索框")


def national_button(fields):
    box=city_box(fields)
    items=[f for f in fields if f.text=="全国" and f.active and not f.edit
           and f.rect[1]>=box.rect[3]]
    if len(items)>1:
        # The home picker can show both a recent region and the 全国 section.
        groups=[f.rect for f in fields if f.text=="全国" and not f.active and not f.edit]
        items=[f for f in items if any(l<=f.rect[0] and t<=f.rect[1] and
               f.rect[2]<=r and f.rect[3]<=b for l,t,r,b in groups)]
    return only(items,"全国入口")


def search_box(fields):
    width=max((f.rect[2] for f in fields),default=0)
    return only((f for f in fields if f.edit and f.active and f.rect[1]<.24*width
                 and f.rect[2]-f.rect[0]>.32*width),"搜索框")


def custom_fields(fields,key):
    if not panel(fields):
        raise RuntimeError("已离开高级筛选")
    group=only((n for n in fields if n.text.startswith(key+"\n自定义")),key+"分区")
    l,t,r,b=group.rect
    boxes=sorted((n for n in fields if n.edit and n.active and l<=n.rect[0] and n.rect[2]<=r
                  and t<=n.rect[1] and n.rect[3]<=b),key=lambda n:n.rect[0])
    if len(boxes)!=2 or boxes[0].rect[2]>boxes[1].rect[0]:
        raise RuntimeError(f"{key}的上下限输入框不完整")
    return boxes


def chip_match(key,pair,chips):
    lo,hi=pair
    suffix = {"价格":r"万元?", "里程":r"万公里", "车龄":"年",
              "上牌年份":"年", "排量":r"(?:T/L|L|T)"}[key]
    for chip in chips:
        m=re.fullmatch(r"(\d+(?:\.\d+)?)[-~至](\d+(?:\.\d+)?)"+suffix,normalize(chip))
        if m and (number(m[1]),number(m[2]))==pair:
            return chip
        m=re.fullmatch(r"(\d+(?:\.\d+)?)"+suffix+"以下",normalize(chip))
        if m and lo=="0" and number(m[1])==hi:
            return chip
    return None


def filter_row(fields):
    """Only the strip aligned with 重置, never card badges or home tabs."""
    if not listing(fields) or "默认排序" in labels(fields):
        raise RuntimeError("未确认车型筛选栏")
    header=only((f for f in fields if f.text=="筛选" and f.active),"结果页筛选按钮")
    reset=only((f for f in fields if f.text=="重置" and f.active and
                header.rect[3]<=f.rect[1]<header.rect[3]+2*(header.rect[3]-header.rect[1])),"筛选栏重置")
    x,t,_,b=reset.rect
    return [f for f in fields if not f.edit and f.rect[2]<=x and
            t<=(f.rect[1]+f.rect[3])/2<=b and f.rect[3]-f.rect[1]<=2*(b-t)]


def chip_close(fields,target,name):
    row=filter_row(fields)
    only((f for f in row if f.text==target),"目标车型标签")
    chip=only((f for f in row if f.text==name),name+"标签")
    _,t,x,b=chip.rect
    h=b-t
    return only((f for f in row if f.active and not f.text and
                 0<=f.rect[0]-x<=h*.35 and abs(f.rect[1]+f.rect[3]-t-b)<h*.3 and
                 .55*h<=f.rect[2]-f.rect[0]<=1.3*h and .55*h<=f.rect[3]-f.rect[1]<=1.3*h),
                name+"标签关闭按钮")


def verify_chips(actual,expected):
    extra=Counter(actual)-Counter(expected)
    if extra:
        raise RuntimeError("手机存在额外筛选条件："+"、".join(sorted(extra))+"，已停止采集")
    if Counter(expected)-Counter(actual):
        raise RuntimeError("手机筛选标签不完整，已停止采集")


class Form:
    def __init__(self,device):
        self.device=device
        self.total=None

    def read(self):
        fields=extract(self.device.snapshot())
        if listing(fields):
            for f in fields:
                m=COUNT.fullmatch(f.text)
                if m:
                    self.total=int(m[1].replace(",",""))
        return fields

    def wait(self,condition,reason,timeout=4):
        end=time.monotonic()+timeout
        while True:
            fields=self.read()
            if condition(fields):
                return fields
            if time.monotonic()>=end:
                raise RuntimeError(reason)
            time.sleep(.10)

    def tap(self,field,ratio=.5,*,guard=None):
        if not field.active:
            raise RuntimeError("目标控件不可操作")
        self.device.check()
        current=self.read()
        if (guard and guard(current)!=field) or not any(
                f.bounds==field.bounds and f.text==field.text and f.active and f.edit==field.edit for f in current):
            raise RuntimeError("目标控件已移动，未执行点击")
        l,t,r,b=field.rect
        self.device.adb.run("shell","input","tap",str(int(l+(r-l)*ratio)),str((t+b)//2))
        time.sleep(.40)

    def write(self,locate,previous,value):
        for attempt in range(3):
            field=locate(self.read())
            if not field.focus or field.text not in (previous,value):
                raise RuntimeError("输入框焦点或内容已变化")
            try:
                self.device.write_field(field.bounds,value)
                return
            except FieldChanged:
                if attempt==2:
                    raise
                time.sleep(.25)

    def city(self,name):
        if not re.fullmatch(r"[\u3400-\u9fff·]{2,15}",name):
            raise ValueError("缺少有效的车源城市")
        a=self.read()
        if "地区选择" not in labels(a):
            current=city_button(a)
            if current.text==name:
                return
            self.tap(current)
            a=self.wait(lambda s:"地区选择" in labels(s),"未进入地区选择")
        if name=="全国":
            time.sleep(.45)
            a=self.read()
            self.tap(national_button(a),guard=national_button)
            self.wait(lambda s:listing(s) and city_button(s).text=="全国","未确认全国，已停止")
            time.sleep(.65)
            return
        box=city_box(a)
        if box.text:
            raise RuntimeError("城市框已有内容，未覆盖")
        # Flutter can expose the field before the page entrance animation ends.
        time.sleep(.35)
        for _ in range(3):
            box=city_box(self.read())
            if box.text:
                raise RuntimeError("城市框已有内容，未覆盖")
            if box.focus:
                break
            self.tap(box,.36)
            time.sleep(.25)
        self.wait(lambda s:city_box(s).focus,"城市输入框未聚焦")
        for i in range(len(name)):
            self.write(city_box,name[:i],name[:i+1])
            self.wait(lambda s:city_box(s).text==name[:i+1],"城市文字回读错误")
        a=self.wait(lambda s:"搜索" in labels(s),"没有城市搜索按钮")
        box=city_box(a)
        self.tap(only((n for n in a if n.text=="搜索" and n.active and not n.edit
                       and box.rect[1]<=n.rect[1]<n.rect[3]<=box.rect[3]),"城市搜索按钮"))
        def candidates(s):
            field=city_box(s)
            if field.text!=name:
                raise RuntimeError("城市搜索内容已变化")
            return [n for n in s if n.active and not n.edit and n.text==name and n.rect[0]==0
                    and n.rect[1]>=field.rect[3] and n.rect[2]>=.85*field.rect[2]]
        a=self.wait(candidates,"未找到精确城市，未选择其他地区")
        self.tap(only(candidates(a),"目标城市"))
        self.wait(lambda s:listing(s) and city_button(s).text==name,"城市切换未通过回读")
        time.sleep(.45)
        print("已核对城市",name)

    def sort_by(self,name):
        if name not in SORT_NAMES:
            raise ValueError("未知的采集排序")
        a=self.read()
        city_button(a)
        current=only((n for n in a if n.active and n.text in SORT_NAMES
                      and n.rect[0]<max(f.rect[2] for f in a)*.20),"排序入口")
        if current.text==name:
            return
        self.tap(current)
        a=self.wait(lambda s:{"默认排序","价格最低","最新发布"}<=labels(s),"未打开排序菜单")
        choice="默认排序" if name=="排序" else name
        self.tap(only((n for n in a if n.active and n.text==choice
                       and n.rect[1]>=current.rect[3]),"原采集排序"))
        self.wait(lambda s:listing(s) and "默认排序" not in labels(s) and name in labels(s),"排序未核实")
        time.sleep(.5)

    def search(self,query):
        query=query_text(query)
        a=self.read()
        if listing(a):
            header=only((f for f in a if f.text=="筛选" and f.active),"筛选入口")
            reset=[f for f in a if f.text=="重置" and f.active and
                   header.rect[3]<=f.rect[1]<header.rect[3]+(header.rect[3]-header.rect[1])*2]
            if reset:
                self.tap(only(reset,"当前条件重置"))
                a=self.wait(lambda s:listing(s) and "重置" not in labels(s),"未能清除旧筛选")
            home=[f for f in a if f.active and f.text.startswith("搜索品牌、车型、发车人")]
            if home:
                self.tap(only(home,"首页搜索入口"))
            else:
                box=search_box(a)
                if box.text:
                    raise RuntimeError("请先清空当前搜索框")
                self.tap(box)
        elif (panel(a) or not any(f.edit and f.focus and f.text in ("",query) for f in a)
              or ("历史搜索" not in labels(a) and not any(f.edit and f.text==query for f in a))):
            raise RuntimeError("请从车源应用的首页或车源列表开始")
        a=self.wait(lambda s:any(f.edit and f.focus for f in s) and not listing(s),
                    "搜索框未获得焦点")
        if search_box(a).text==query:
            self.write(search_box,query,"")
            time.sleep(.35)
            a=self.read()
        if search_box(a).text:
            raise RuntimeError("搜索框有未提交内容，未覆盖")
        for index in range(1,len(query)+1):
            # The clear icon appears after the first character, shrinking the field.
            field=search_box(self.read())
            if not field.focus or field.text!=query[:index-1]:
                raise RuntimeError("搜索框焦点或输入发生变化")
            self.write(search_box,field.text,query[:index])
            a=self.wait(lambda s:any(n.edit and n.focus and n.text==query[:index] for n in s),
                        "输入回读不匹配")
            time.sleep(.18 if index==1 else .08)
        print(f"已逐字输入并核对「{query}」")
        def matches(s):
            if listing(s) or "历史搜索" in labels(s) or panel(s):
                return []
            field=search_box(s)
            if not field.focus or field.text!=query:
                return []
            candidates=[f for f in s if f.active and not f.edit and f.rect[1]>=field.rect[3]
                        and f.rect[0]==0 and normalize(f.text).casefold()==normalize(query).casefold()]
            return [f for f in candidates if f.text==query] or candidates
        # Suggestions are asynchronously replaced after a debounce. A prefix
        # query can have the right label in a different row for a few frames.
        time.sleep(.65)
        def suggestions(s):
            return [(f.bounds,f.text) for f in s if f.active and not f.edit
                    and f.rect[0]==0 and len(f.text)<65]
        s=self.wait(matches,"没有精确匹配的车型联想，未选择相似车型。请更换关键词")
        for _ in range(6):
            time.sleep(.25)
            fresh=self.read()
            if matches(fresh) and suggestions(fresh)==suggestions(s):
                s=fresh
                break
            s=fresh
        else:
            raise RuntimeError("联想结果未稳定，未点击")
        target=only(matches(s),"搜索联想")
        self.total=None
        self.tap(target)
        s=self.wait(lambda a:listing(a) and target.text in labels(a),"结果页未显示目标车型")
        print("已选择搜索联想",target.text)
        return target.text,s

    def section(self,key):
        s=self.read()
        for attempt in range(5):
            if not panel(s):
                raise RuntimeError("未找到高级筛选")
            if key!="车源标签" or any(f.text==key and f.active and f.rect[0]==0 for f in s):
                break
            if attempt==4:
                raise RuntimeError("左侧菜单未找到车源标签，未提交筛选")
            # Restrict the gesture to the visible left-hand category buttons.
            width=max(f.rect[2] for f in s)
            menu=sorted((f.rect for f in s if f.active and not f.edit and f.text
                         and f.rect[0]==0 and .12*width<f.rect[2]<.42*width
                         and f.text not in ("重置","确定","返回")),key=lambda r:r[1])
            if len(menu)<3 or len({r[2] for r in menu})!=1:
                raise RuntimeError("筛选左侧菜单位置未核实")
            x=str(menu[0][2]//2)
            start=(menu[-1][1]+menu[-1][3])//2
            end=(menu[0][1]+menu[0][3])//2
            self.device.check()
            self.device.adb.run("shell","input","swipe",x,str(start),x,str(end),"410")
            time.sleep(.58)
            s=self.read()
        item=only((f for f in s if f.text==key and f.active and f.rect[0]==0),key)
        self.tap(item)
        return self.wait(lambda a:panel(a) and any(f.rect[0]>0 and
                         (f.text.startswith(key+"\n自定义") or f.text==key) for f in a),
                         f"未找到{key}选项")

    def fill(self,key,pair):
        s=self.section(key)
        for i,value in enumerate(pair):
            field=custom_fields(s,key)[i]
            self.tap(field)
            s=self.wait(lambda a:any(f.edit and f.focus for f in a),"数字输入框未聚焦")
            active=custom_fields(s,key)[i]
            if not active.focus:
                raise RuntimeError(f"{key}焦点不在目标输入框内")
            self.write(lambda a:custom_fields(a,key)[i],active.text,value)
            time.sleep(.15)
            s=self.read()
            if custom_fields(s,key)[i].text!=value:
                raise RuntimeError(f"{key}输入回读不一致")
        if "确定" not in labels(s) and panel(s) and any(f.edit and f.focus for f in s):
            self.device.check()
            self.device.adb.run("shell","input","keyevent","KEYCODE_BACK")
            time.sleep(.4)
        s=self.wait(lambda a:panel(a) and "确定" in labels(a),"数字键盘未收起")
        if tuple(f.text for f in custom_fields(s,key))!=pair:
            raise RuntimeError(f"{key}上下限与请求不符")
        print(f"已核对{key} {pair[0]}–{pair[1]} {UNITS[key]}")

    def select(self,key,choice):
        if (key,choice)!=("车源标签","新到") and choice not in CATEGORIES[key]:
            raise ValueError("非预设筛选项")
        s=self.section(key)
        if key in COLORS:
            # Both sections use identical labels. Wait for the right column to settle.
            time.sleep(.48)
            s=self.read()
            if not panel(s):
                raise RuntimeError("未确认颜色筛选分区")
        title=only((n for n in s if n.text==key and n.rect[0]>0),key+"标题")
        next_top=min((n.rect[1] for n in s if n.rect[0]>0 and n.rect[1]>title.rect[3]
                     and (n.text.split("\n")[0] in CATEGORIES or "\n自定义" in n.text
                          or n.text=="确定")),default=10**5)
        self.tap(only((n for n in s if n.text==choice and n.active and n.rect[0]>0
                       and title.rect[3]<=n.rect[1]<next_top),choice))

    def clear_inherited(self,target):
        fields=self.wait(lambda a:listing(a) and "重置" in labels(a) and target in labels(a),
                         "未找到车型筛选栏")
        # A search launched from a home tab can silently inherit its filter.
        for name in ("新到","新能源","检测报告","降价"):
            if name==target or name not in labels(filter_row(fields)):
                continue
            close=chip_close(fields,target,name)
            self.tap(close,guard=lambda s:chip_close(s,target,name))
            self.total=None
            fields=self.wait(lambda a:listing(a) and target in labels(a) and "重置" in labels(a)
                             and name not in labels(filter_row(a)),f"未能清除继承的{name}条件")
            print("已移除首页附带条件",name)
        verify_chips([f.text for f in filter_row(fields) if f.text],[target])
        return fields

    def all_chips(self,s,needed):
        """Read the scrollable strip in overlapping windows, then restore its left edge."""
        first=[f.text for f in filter_row(s) if f.text]
        if len(first)>=needed:
            return first
        def slide(reverse):
            current=self.read()
            strip=filter_row(current)
            reset=only((f for f in current if f.text=="重置" and f.active),"筛选栏")
            end=reset.rect[0]
            if not strip or end<max(f.rect[2] for f in current)*.55:
                raise RuntimeError("筛选栏位置不确定，未滑动")
            y=str((reset.rect[1]+reset.rect[3])//2)
            a,b=str(int(end*.90)),str(int(end*(.08 if reverse else .47)))
            self.device.check()
            self.device.adb.run("shell","input","swipe",b if reverse else a,y,a if reverse else b,y,"535")
            time.sleep(.51)
            return [f.text for f in filter_row(self.read()) if f.text]
        full=first[:]
        for _ in range(7):
            part=slide(False)
            n=overlap(full,part)
            if not n:
                raise RuntimeError("横向筛选标签不连续，停止采集")
            if n==len(part):
                break
            full.extend(part[n:])
        for _ in range(7):
            if slide(True)==first:
                return full
        raise RuntimeError("筛选栏未恢复至车型位置")

    def apply(self,query,ranges,options,*,arrivals=False):
        ranges=ranges_for(ranges)
        for key,value in options.items():
            if key not in CATEGORIES or value not in CATEGORIES[key]:
                raise ValueError("未知选项 "+key)
        if arrivals:
            options={**options,"车源标签":"新到"}
        target,s=self.search(query)
        s=self.clear_inherited(target)
        if ranges or options:
            self.tap(only((n for n in s if n.text=="筛选" and n.active),"筛选按钮"),.72)
            self.wait(panel,"未打开高级筛选")
            for key,pair in ranges.items():
                self.fill(key,pair)
            for key,value in options.items():
                self.select(key,value)
            s=self.read()
            if not panel(s):
                raise RuntimeError("未在高级筛选内，停止提交")
            button=only((n for n in s if n.text=="确定" and n.active),"筛选确认")
            self.total=None
            self.tap(button)
            s=self.wait(lambda a:listing(a) and target in labels(a),"未返回目标车型列表")
        # The count is a short-lived message. Keep it separate from the header.
        stop=time.monotonic()+1.5
        while time.monotonic()<stop and self.total is None:
            time.sleep(.10)
            s=self.read()
        if not listing(s):
            raise RuntimeError("结果不在列表页")
        visible=[f.text for f in filter_row(s) if f.text]
        actual=self.all_chips(s,1+len(ranges)+len(options))
        chips=Counter(actual)
        if target not in chips:
            raise RuntimeError("车型标签未确认")
        verified=[target]
        for key,pair in ranges.items():
            match=chip_match(key,pair,chips)
            if not match:
                raise RuntimeError(f"{key}标签未核实，当前标签 {sorted(chips)}")
            verified.append(match)
        for key,value in options.items():
            chip=only((c for c in chips if chips[c] and (c==value or c==key+value or
                       c==value+"("+key+")" or c==key+"："+value)),key+"标签")
            chips[chip]-=1
            verified.append(chip)
        verify_chips(actual,verified)
        self.result_city=city_button(s).text
        if getattr(self,"expected_city",None) and self.expected_city!=self.result_city:
            raise RuntimeError("结果页城市与计划不一致，已停止")
        # Freeze the phone chips before callers append city/sort to verified.
        self.device.expected_chips=tuple(visible)
        self.device.verified_colors=color_fields(options)
        # Keep the physical phone order for unrelated conditions and group names.
        header=actual[:]
        for (key,value),chip in zip(options.items(),verified[1+len(ranges):]):
            if key in COLORS:
                header[header.index(chip)]=key+"="+value
        self.device.full_chips=tuple(header)
        self.device.verified_chips=tuple(verified)
        self.device.check()
        print("筛选结果", " / ".join(header), "总数",self.total if self.total is not None else "未显示")
        return verified,self.total
