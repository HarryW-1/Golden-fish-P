"""Collect one Android vehicle detail across overlapping views."""
from dataclasses import dataclass
from datetime import date
import re

from gf import CARD_YEAR, MODEL, asking, formatted_title, kilometres
from listings import DISTANCE, PRICE, Listing

DATE = re.compile(r"(?<!\d)(20\d{2})[-./年](\d{1,2})[-./月](\d{1,2})日?(?!\d)")
COLORS = re.compile(r"([\u4e00-\u9fff]{1,7}色)[|/·]([\u4e00-\u9fff]{1,7}色)")
CODE = re.compile(r"车源编号:?(\d{5,12})(?!\d)")
CUT = ("车源推荐", "猜你喜欢", "为你推荐", "车辆归属", "温馨提醒")
LABELS = ("上牌时间", "表显里程", "车身|内饰", "车身/内饰", "车辆颜色", "车身颜色", "内饰颜色", "车辆位置")


@dataclass(frozen=True)
class View:
    boxes: list
    width: int
    height: int
    cars: list
    summary: str

    def lines(self):
        return [(p[0][0]/self.width, (p[0][1]+p[2][1])/2/self.width, text)
                for p, text, _ in self.boxes]

    @property
    def text(self):
        return "".join(t for _, t, _ in self.boxes)

    @property
    def stopped(self):
        return any(t in self.text for t in CUT)

    @property
    def code(self):
        match = CODE.search(self.text)
        return match[1] if match else ""

    @property
    def list_page(self):
        return ("车源详情" not in self.text and "上牌时间" not in self.text
                and "表显里程" not in self.text and not self.stopped
                and (all(t in self.text for t in ("品牌", "价格", "筛选"))
                     or len(MODEL.findall(self.text)) >= 2)
                and bool(CARD_YEAR.search(self.text) and DISTANCE.search(self.text)))


def combined_cards(texts):
    """Some Android views expose one description per card, with no subnodes."""
    for text in texts:
        if len(MODEL.findall(text)) != 1 or len(CARD_YEAR.findall(text)) != 1:
            continue
        year = CARD_YEAR.search(text)
        dist = DISTANCE.search(text)
        if not dist or len(DISTANCE.findall(text)) != 1 or dist.start() < year.end():
            continue
        name = text[:year.start()].strip(",，|/")
        if not MODEL.search(name) or len(name) > 100 or kilometres(dist) > 2_000_000:
            continue
        tail = text[dist.end():].lstrip(",|/¥￥")
        price = PRICE.match(tail)
        if price and len(PRICE.findall(text)) == 1:
            yield Listing(formatted_title(name), int(year[1]), kilometres(dist),
                          asking(price[0]), f"{year[1]}年 / {dist[0]}")


def detail_head(view):
    if view.stopped or "车源详情" not in view.text or len(MODEL.findall(view.text)) != 1:
        return None
    lines = view.lines()
    title = next((row for row in lines if MODEL.search(row[2])), None)
    if not title:
        return None
    x, y, text = title
    amounts = [(a,b,t) for a,b,t in lines if b >= y-.025 and b <= y+.42
               and PRICE.search(t) and asking(t) is not None and "指导价" not in t]
    if len(amounts) != 1:
        return None
    _, price_y, amount = amounts[0]
    if PRICE.search(text):
        name = text[:PRICE.search(text).start()].rstrip("¥￥,|")
    else:
        name = text
        for a,b,t in sorted(lines, key=lambda row: row[1]):
            if y+.025 < b < min(y+.12, price_y-.022) and a < .26 and len(t) < 55:
                if not any(k in t for k in ("详情","底价","分享","收藏","订阅","时间")):
                    name += t
    if not 6 <= len(name) <= 100:
        return None
    return dict(title=formatted_title(name), price=asking(amount), code=view.code)


def value_for(lines, label):
    # Require a known label. Publication, insurance and update dates are unrelated.
    for x, y, text in lines:
        if label not in text:
            continue
        inline = text.partition(label)[2].lstrip(":,|")
        if inline:
            yield inline
        for a,b,t in sorted(lines, key=lambda row: row[1]):
            if .015 < b-y < .14 and abs(a-x) < .15:
                yield t
            elif abs(b-y) <= .015 and 0 < a-x < .36 and text == label:
                yield t


def table_values(view):
    lines = view.lines()
    end = min((y for _,y,t in lines if any(stop in t for stop in CUT)), default=float("inf"))
    lines = [(x,y,t) for x,y,t in lines if y < end]
    fields = {}
    for text in value_for(lines, "上牌时间"):
        m = DATE.match(text)
        if m:
            try:
                fields["registered"] = date(*map(int, m.groups())).isoformat()
                break
            except ValueError:
                continue
    for text in value_for(lines, "表显里程"):
        m = DISTANCE.match(text)
        if m and kilometres(m) <= 2_000_000:
            fields["km"] = kilometres(m)
            break
    for label in LABELS[2:4]:
        for text in value_for(lines, label):
            pair = COLORS.match(text)
            if pair:
                fields["body"], fields["interior"] = pair.groups()
                break
    for label,key in (("车辆颜色","body"),("车身颜色","body"),("内饰颜色","interior")):
        for text in value_for(lines, label):
            if re.fullmatch(r"[\u4e00-\u9fff]{1,7}色", text):
                fields.setdefault(key, text)
                break
    for text in value_for(lines, "车辆位置"):
        if re.fullmatch(r"[\u4e00-\u9fff]{2,8}(?:-[\u4e00-\u9fff]{2,10}){1,2}",text):
            fields["city"] = text
            break
    return fields


def collect(probe, window, mode, log):
    view = probe.read_view(window)
    log(view.summary)
    if mode == "1":
        return view.cars
    if mode == "l":
        cars = list(view.cars)
        if not view.list_page:
            log("未确认车源列表，未滑动。请显示多辆车的列表及筛选栏。")
            return cars
        for _ in range(2):
            last = view
            probe.swipe(window, view)
            view = probe.read_view(window)
            log(view.summary)
            if not view.list_page or view.text == last.text:
                log("列表未变化或页面已改变，已停止。")
                break
            cars.extend(view.cars)
        return cars

    head = detail_head(view)
    if not head:
        log("未确认详情页首屏的配置与标价，未滑动。请回到车源详情顶部再试。")
        return view.cars
    fields = {}
    original = view
    for step in range(4):
        if step:
            previous = view
            probe.swipe(window, view)
            view = probe.read_view(window)
            log(view.summary)
            if view.text == previous.text:
                log("文字未变化，已停止。")
                break
        other = detail_head(view)
        if (view.list_page or (head["code"] and view.code and head["code"] != view.code)
                or (other and (head["title"] != other["title"] or head["price"] != other["price"]))):
            raise RuntimeError("车辆信息或页面发生变化，已取消本次合并。")
        if step and not any(t in view.text for t in ("车源详情", "车辆信息", *LABELS)):
            log("未确认车辆信息区域，已停止。")
            break
        values = table_values(view)
        if any(k in fields and fields[k] != v for k,v in values.items()):
            raise RuntimeError("前后两屏的车辆字段不一致，已取消本次合并。")
        fields.update(values)
        required = "registered" in fields and "km" in fields
        if view.stopped or (required and ("interior" in fields or "车辆位置" in view.text)):
            break
    if "registered" not in fields or "km" not in fields:
        log("未读全上牌日期与表显里程，未合并。可检查手机上对应的数据是否可见。")
        return original.cars
    car = Listing(**head, **fields, year=int(fields["registered"][:4]), info="车辆信息", detail=True)
    log(f"详情合并成功 1 条　上牌日期和里程已读到　车身颜色 {int(bool(car.body))}　内饰颜色 {int(bool(car.interior))}")
    return [car]
