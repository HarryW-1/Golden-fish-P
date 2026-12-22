"""Parse native 金鱼塘 accessibility cards without OCR or title dictionaries."""
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from listings import BLOCKED, DISTANCE, Listing, normalize

PACKAGE = "com.jytche.app"
RECT = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
STAMP = re.compile(r"20\d\d-\d\d-\d\d \d\d:\d\d:\d\d")
YEAR = re.compile(r"((?:19|20)\d{2})款")
LABEL = re.compile(r"^(?:检测|在店|降价|新到|已检|置顶|急售|推荐)$")
MILEAGE = re.compile(r"((?:19|20)\d{2})年\s*[/|丨]\s*([\d.]+万?(?:公里|千米|km))", re.I)
BOTTOM = re.compile("已经到底|已到底|没有更多|到底了|全部加载完")
SORT_NAMES = ("排序","最新发布","价格最低","价格最高","年限最近","最近降价","里程最高","里程最低")


@dataclass
class Page:
    cars: list[Listing]
    area: tuple
    filters: tuple
    bottom: bool
    rejected: list[str]
    positions: tuple
    static: bool = False
    other_start: int | None = None

    @property
    def keys(self):
        return tuple(c.key() for c in self.cars)


def nodes(root):
    for n in root.iter("node"):
        if n.get("package") != PACKAGE or n.get("visible-to-user") == "false":
            continue
        if n.get("password") == "true" or n.get("class", "").endswith("EditText"):
            continue
        m = RECT.fullmatch(n.get("bounds", ""))
        if not m:
            continue
        rect = tuple(map(int, m.groups()))
        if rect[2] <= rect[0] or rect[3] <= rect[1]:
            continue
        t = (n.get("content-desc", "").strip() or n.get("text", "").strip())
        t = unicodedata.normalize("NFC", t)
        if BLOCKED.search(t) or re.search("验证码|登录后|滑块验证|请完成验证|安全校验", t):
            raise RuntimeError("需要登录或验证，停止采集")
        if len(t) > 800 or re.search(r"://|sign=|user_id=|(?<!\d)1[3-9]\d{9}(?!\d)", t):
            t = ""
        yield rect, t, n.get("scrollable") == "true"


def parse_card(text, titles):
    lines = [" ".join(x.split()) for x in text.splitlines() if x.strip()]
    idx, = [i for i, x in enumerate(lines) if MILEAGE.fullmatch(x)]
    year, raw_km = MILEAGE.fullmatch(lines[idx]).groups()
    dist = DISTANCE.fullmatch(raw_km)
    if not dist:
        raise ValueError("里程")
    km = Decimal(dist[1]) * (10000 if dist[2] else 1)
    if not 0 <= km <= 2_000_000 or km != int(km):
        raise ValueError("里程")
    amount, stamp, city = lines[idx+1:idx+4]
    price = re.fullmatch(r"[￥¥]?(\d+(?:\.\d{1,4})?)万(?:元)?", amount)
    if not price or not 0 < Decimal(price[1]) < 10000:
        raise ValueError("价格")
    if not STAMP.fullmatch(stamp) or not re.fullmatch(r"[\u3400-\u9fff·]{2,15}", city):
        raise ValueError("日期或城市")
    datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
    tags = [x for x in lines[:idx] if LABEL.fullmatch(x)]
    title = " ".join(x for x in lines[:idx] if not LABEL.fullmatch(x))
    if not title and len(titles) == 1:
        title = titles[0]
    if len(title) < 4 or len(YEAR.findall(title)) > 1 or title.endswith(("…", "...")):
        raise ValueError("配置名")
    review = []
    if not km:
        review.append("列表显示0公里")
    model = YEAR.search(title)
    if not model:
        review.append("缺年款")
    elif abs(int(model[1])-int(year)) >= 3:
        review.append(f"年款与年份相差{abs(int(model[1])-int(year))}年")
    return Listing(title, int(year), int(km), float(price[1]), stamp, city=city,
                   review="；".join(review), timestamp=stamp, tags="、".join(tags),
                   note=" ".join(lines[idx+4:]))


def parse_page(root):
    values = list(nodes(root))
    texts = {t for _, t, _ in values}
    if any(s in t for t in texts for s in ("车源详情", "电话联系", "定金保障", "复制链接", "分享文案")):
        return None
    areas = [r for r, _, scroll in values if scroll and r[3]-r[1] > .55*(r[2]-r[0])]
    static = not areas
    if static:
        # Short, filtered Flutter results have neither a scroll flag nor footer.
        if not {"品牌","价格","筛选","重置"}.issubset(texts) or texts.isdisjoint(SORT_NAMES):
            return None
        end = max(r[3] for r,t,_ in values if t=="重置")
        rows = [r for r,t,_ in values if STAMP.search(t) and MILEAGE.search(t)]
        areas = [r for r,t,_ in values if not t and r[0]==0 and end<=r[1]<=end+100
                 and rows and r[3]-r[1]>r[2] and all(r[1]<=y and b<r[3]-.03*r[2]
                 and x==0 and w==r[2] for x,y,w,b in rows)]
        if not areas:
            return None
    area = max(areas, key=lambda r: (r[2]-r[0])*(r[3]-r[1]))
    left, top, right, bottom = area
    header = tuple(t for r,t,_ in values if t and r[3] <= top)
    if not {"品牌", "价格", "筛选"}.issubset(header):
        return None
    cards, rejected, positions = [], [], []
    visited = set()
    for rect, t, _ in sorted(values, key=lambda n: n[0][1]):
        x, y, x2, y2 = rect
        if not t or y2 <= top or y >= bottom or (rect,t) in visited:
            continue
        if "拍卖车源" in t or "起拍价" in t:
            continue
        # The two-column promotion carousel can include a range such as
        # "110公里" in its model title. It isn't a regular listing card.
        if (x2-x<.65*(right-left) and not STAMP.search(t)
                and re.match(r"^[￥¥]?\d+(?:\.\d+)?万\s*\n",t) and YEAR.search(t)):
            continue
        if not (DISTANCE.search(normalize(t)) or STAMP.search(t) or
                (YEAR.search(t) and x2-x > .8*(right-left))):
            continue
        visited.add((rect,t))
        titles = [s for (a,b,c,d),s,_ in values if x <= a < c <= x2 and y <= b < d <= y2
                  and s != t and YEAR.search(s) and not DISTANCE.search(s)]
        try:
            car = parse_card(t, titles)
        except ValueError:
            rejected.append(t)
            continue
        cards.append(car)
        positions.append((y,y2))
    # Flutter can keep the footer in the accessibility tree at the very top
    # after a complete scroll. A clipped last card rules out a visible footer.
    footer = bool(positions and bottom-positions[-1][1] >= .02*(bottom-top)
                  and any(BOTTOM.search(t) for t in texts))
    divider=next((r[1] for r,t,_ in values if t=="以下为其他城市的车源"
                  and top<=r[1]<bottom and r[2]-r[0]>.8*(right-left)),None)
    boundary=None if divider is None else sum(y<divider for y,b in positions)
    return Page(cards, area, header, footer or static, rejected, tuple(positions), static, boundary)


def overlap(before, after):
    return next((n for n in range(min(len(before),len(after)),0,-1)
                 if before[-n:] == after[:n]), 0)
