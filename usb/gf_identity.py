"""Guarded GF card -> detail -> card. No arbitrary coordinates or seller actions."""
from collections import Counter
from decimal import Decimal
import re
import time
from datetime import datetime

from gf_cards import nodes, parse_page, overlap, STAMP, MILEAGE, YEAR
from gf_sightings import save,save_colors
from gf_colors import detail_values
from listings import normalize
from ui_probe import hierarchy


class CardMoved(RuntimeError):
    """Only raised before any tap, so the caller can safely defer the row."""


def signature(c):
    return normalize(c.title).casefold(), c.year, c.km, c.city, c.price


def raw_key(c):
    from dataclasses import replace
    return replace(c, occurrence="", code="").key()


def detail_times(root):
    fields={"发布时间":set(),"更新时间":set()}
    for _,text,_ in nodes(root):
        m=re.fullmatch(r"(发布时间|更新时间)\s*[:：]?\s*(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)",text)
        if m:
            try:
                datetime.strptime(m[2],"%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue
            fields[m[1]].add(m[2])
    return tuple(next(iter(s)) if len(s)==1 else None for s in fields.values())


def detail_code(root, car):
    values = list(nodes(root))
    if not any(t == "车源详情" for _, t, _ in values):
        return ""
    if any(t in ("筛选", "品牌", "搜索") for _, t, _ in values):
        return ""
    codes, titles, prices = [], [], []
    expected = normalize(car.title).casefold()
    for (_, y, _, b), t, _ in values:
        text = normalize(t).casefold()
        code = re.fullmatch(r"车源编号:?([0-9]{5,12})", text)
        if code:
            codes.append((b, code[1]))
        title = re.sub(r"^(?:寄售车|在店|降价|新到|已检|置顶|急售|推荐|检测)*", "", text)
        if title and (title == expected or title in (expected+"自动挡", expected+"手动挡")):
            titles.append((y,b))
        amount = re.fullmatch(r"[¥￥]?(\d+(?:\.\d{1,4})?)万元?", text)
        if amount and Decimal(amount[1]) == Decimal(str(car.price)):
            prices.append(y)
    if (len(codes) == len(titles) == 1 and codes[0][0] <= titles[0][0]
            and any(y >= titles[0][1] for y in prices)):
        return codes[0][1]
    return ""


def fits(page, i):
    l,t,r,b = page.area
    y,bottom = page.positions[i]
    width = r-l
    return (t <= y < bottom <= b and .30*width <= bottom-y <= .56*width
            and (y > t or bottom-y >= .312*width))


def unchanged(a,b):
    return (b and a.keys == b.keys and a.filters == b.filters and a.area == b.area
            and len(a.positions)==len(b.positions)
            and all(abs(y-z)<=4 for p,q in zip(a.positions,b.positions) for y,z in zip(p,q)))


def title_point(root, page, i):
    fresh = parse_page(root)
    if not unchanged(page,fresh) or not fits(fresh,i):
        raise CardMoved("车源位置变化或卡片被截断，未点击")
    car = fresh.cars[i]
    left,top,right,bottom = fresh.area
    y, end = fresh.positions[i]
    x = round(left + .55*(right-left))
    cy = round(y + .067*(right-left))
    cards = 0
    for (l,t,r,b),text,_ in nodes(root):
        if not (l<=x<r and t<=cy<b):
            continue
        if text=="~~已经到底啦~~" and t<top and b==bottom:
            continue  # Flutter keeps this full-list background after reaching the end.
        if re.search("拍卖|联系|付款|订金|定金|意向金|聊天|拨打|电话|询价|分享|复制|发消息|立即购买",text):
            raise RuntimeError("车源标题区域存在其他操作，未点击")
        if (t,b)==(y,end) and r-l>.85*(right-left) and STAMP.search(text) and MILEAGE.search(text):
            cards += 1
        elif text and normalize(text) != normalize(car.title):
            raise RuntimeError("车源标题被其他控件遮挡，未点击")
    if cards != 1 or not YEAR.search(car.title) or not top < cy < bottom:
        raise RuntimeError("无法唯一确认普通车源标题，未点击")
    return x,cy


def read_detail_colors(device,root,car,code):
    values=list(nodes(root))
    colors=detail_values(values)
    if colors:
        return colors
    width=max(r[2] for r,_,_ in values)
    bottom=max(r[3] for r,_,_ in values)
    if bottom<1.65*width or detail_code(root,car)!=code:
        return {}
    def scroll(start,end):
        device.check()
        x=str(round(width*.44))
        device.adb.run("shell","input","swipe",x,str(round(bottom*start)),
                       x,str(round(bottom*end)),"560")
        time.sleep(.65)
        device.check()
        current=hierarchy(device.snapshot())
        if not any(t=="车源详情" for _,t,_ in nodes(current)):
            raise RuntimeError("详情页已改变，已停止读取颜色")
        return current
    current=scroll(.69,.34)
    colors=detail_values(list(nodes(current)))
    if detail_code(current,car)!=code:
        current=scroll(.29,.81)
    if detail_code(current,car)!=code:
        raise RuntimeError("未能再次核实车源编号，未绑定颜色")
    return colors


def open_card(device,page,i):
    # Fast scrolling admits small residual motion. Wait until the same rows
    # are stationary using a stricter threshold before any title tap.
    for attempt in range(4):
        if device.proc:
            time.sleep(.30)
            stationary=device.read()
            if stationary.keys != page.keys or stationary.filters != page.filters:
                raise CardMoved("车源顺序改变，未点击")
            page=stationary
        device.check()
        root=hierarchy(device.snapshot())
        if not device.proc or unchanged(page,parse_page(root)):
            break
    else:
        raise CardMoved("车源位置持续变化，未点击")
    x,y = title_point(root,page,i)
    device.adb.run("shell","input","tap",str(x),str(y))
    time.sleep(.45)
    car=page.cars[i]
    last = ""
    for _ in range(24 if device.proc else 2):
        device.check()
        root=hierarchy(device.snapshot())
        code=detail_code(root,car)
        if code and last == code:
            times=detail_times(root)
            if device.read_source=="collect" and "最新发布" in page.filters and times[0] and times[0]!=car.timestamp:
                raise RuntimeError("详情发布时间与目标卡片不符，未绑定编号")
            save(device.history_path,code,car,device.read_source,times)
            if getattr(device,"read_colors",False) is True:
                colors=read_detail_colors(device,root,car,code)
                if colors:
                    save_colors(device.history_path,code,car,colors)
                    device.detail_colors[code]=colors
            return code
        last = code
        time.sleep(.15)
    raise RuntimeError("详情编号、标题或标价未能连续核实，已停止，请人工查看手机")


def back(device,page,i,code):
    device.check()
    if not code or detail_code(hierarchy(device.snapshot()),page.cars[i]) != code:
        raise RuntimeError("详情页已改变，未执行返回")
    device.adb.run("shell","input","keyevent","KEYCODE_BACK")
    time.sleep(.55)
    restored=device.read()
    if restored.keys != page.keys or restored.filters != page.filters:
        raise RuntimeError("返回后车源顺序或筛选发生变化，已停止")
    return restored


def duplicates(cars):
    counts = Counter(map(signature,cars))
    return {i for i,c in enumerate(cars) if counts[signature(c)]>1 and not c.code}


def reverse_visit(device, page, cars, indices, limit):
    """Walk a known sequence backwards; only inspect complete, anchored target rows."""
    keys = tuple(map(raw_key,cars))
    start = len(keys)-len(page.cars)
    pending = set(indices)
    for _ in range(limit):
        if start<0 or keys[start:start+len(page.cars)] != page.keys:
            raise RuntimeError("回查时车源顺序发生变化，未绑定编号")
        for i in reversed(range(len(page.cars))):
            pos=start+i
            if pos in pending and fits(page,i):
                code = open_card(device,page,i)
                yield pos,code
                page = back(device,page,i,code)
                pending.remove(pos)
        if not pending:
            return
        if start == 0 or max(pending) >= start+len(page.cars):
            break
        device.swipe(page,-.40,610)
        new = device.read()
        if device.proc and any(keys[i] in new.keys for i in pending):
            # A clipped edge row can disappear when the fling finishes. Recompute
            # overlap from the settled view before assigning indices or tapping.
            for _settle in range(6):
                time.sleep(.4)
                previous,new=new,device.read()
                if unchanged(previous,new):
                    break
            else:
                raise RuntimeError("回查时列表没有停稳，未点击")
        common = overlap(new.keys,page.keys)
        if not common:
            raise RuntimeError("回查时列表不连续，未绑定编号")
        start -= len(new.cars)-common
        page = new
    raise RuntimeError("未能安全显示所有待核对的车源标题")
