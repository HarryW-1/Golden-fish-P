"""Layout-aware reader for goldenfish. Coordinates are expressed in screen widths."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import re

from listings import BLOCKED, DISTANCE, EXCLUDE, Listing, PRICE, normalize, parse_rows, read_rows

MODEL = re.compile(r"(?:19|20)\d{2}款")
CARD_YEAR = re.compile(r"((?:19|20)\d{2})年[/|]?")
DATE = re.compile(r"20\d{2}-\d{2}-\d{2}")


@dataclass(frozen=True)
class Block:
    x: float
    y: float
    text: str
    confidence: float


@dataclass(frozen=True)
class Screen:
    cars: list[Listing]
    kind: str
    # Only reliable cards in the middle of a confirmed list get tap targets.
    targets: tuple = ()


def blocks_from(boxes, width):
    for corners, text, confidence in boxes or []:
        yield Block(min(p[0] for p in corners)/width,
                    sum(p[1] for p in corners)/len(corners)/width,
                    normalize(text), float(confidence))


def join(blocks):
    return "".join(b.text for b in sorted(blocks, key=lambda b: b.x))


def formatted_title(text):
    text = re.sub(r"^(?:在店|检测|新到|降价)+", "", text)
    text = re.sub(r"(?=20\d\d款)|(?<=款)|(?=48V|\d\.\dT|领先型|M运动套装|自动挡|手动挡|xDrive|雷霆版)", " ", text)
    return re.sub(r"^宝马(?=\S)", "宝马 ", text.strip()).strip()


def kilometres(distance):
    return int(Decimal(distance[1]) * (10000 if distance[2] else 1))


def asking(text):
    amounts = PRICE.findall(text)
    if len(amounts) != 1 or EXCLUDE.search(text) or "微信分享" in text:
        return None
    price = float(amounts[0])
    return price if 0 < price < 10000 else None


def parse_cards(blocks, aspect, confirmed):
    cars, targets = [], []
    # The grey registration year and distance sit to the left of the red price.
    right = [b for b in blocks if b.x >= .38]
    for anchor in right:
        if not DISTANCE.search(anchor.text):
            continue
        y = anchor.y
        band = [b for b in right if abs(b.y-y) < .031]
        line = join(band)
        year, distance = CARD_YEAR.search(line), DISTANCE.search(line)
        if not year or not distance or len(DISTANCE.findall(line)) != 1:
            continue
        km = kilometres(distance)
        if km > 2_000_000:
            continue
        above = [b for b in right if .033 < y-b.y < .177 and "重置" not in b.text]
        first = [b for b in above if MODEL.search(b.text)]
        if not first:
            # A filter chip or the last line of a clipped card is not a title.
            continue
        top = min(b.y for b in first)
        parts = sorted((b for b in above if b.y >= top-.019),
                       key=lambda b: (round((b.y-top)/.057), b.x))
        raw = "".join(b.text for b in parts)
        if len(MODEL.findall(raw)) != 1:
            continue
        notes = []
        if "微信分享" in raw or raw.endswith(("...", "…")) or any(b.x > .73 and "分享" in b.text for b in above):
            notes.append("配置被遮挡")
        title = formatted_title(raw.replace("微信分享", "…"))
        price = asking(line[distance.end():])
        if price is None:
            notes.append("价格待核对")
        if min(b.confidence for b in parts + band) < .85:
            notes.append("文字识别待核对")
        lower = [b for b in right if .032 < b.y-y < .092]
        city = join(b for b in lower if b.x > .73 and re.fullmatch(r"[\u4e00-\u9fff]{2,8}", b.text)
                    and "微信" not in b.text)
        timestamp = next((b.text[:10]+" "+b.text[10:] for b in lower if DATE.match(b.text)), "")
        info = f"{year[1]}年 / {distance[0]} {timestamp}".strip()
        item = Listing(title, int(year[1]), km, price, info, city=city, review="，".join(notes))
        cars.append(item)
        if confirmed and .19*aspect < top and y < .86*aspect and not notes:
            targets.append((item, y-.035))
    return Screen(cars, "list", tuple(targets))


def parse_detail(blocks):
    def find(label):
        return next((b for b in blocks if label in b.text), None)

    def value(label):
        if not label:
            return ""
        return join(b for b in blocks if .033 < b.y-label.y < .125 and abs(b.x-label.x) < .15)

    reg, mileage = find("上牌时间"), find("表显里程")
    empty = Screen([], "detail")
    if not reg or not mileage:
        return empty
    dt = DATE.fullmatch(value(reg))
    dist = DISTANCE.fullmatch(value(mileage))
    if not dist or kilometres(dist) > 2_000_000:
        return empty
    registered = ""
    if dt:
        try:
            registered = date.fromisoformat(dt[0]).isoformat()
        except ValueError:
            pass
    # Limit price and title to the summary above vehicle information.
    prices = [b for b in blocks if b.x < .2 and b.y < reg.y and PRICE.search(b.text)]
    for price in sorted(prices, key=lambda b: b.y):
        parts = [b for b in blocks if .04 < price.y-b.y < .31]
        head = next((b for b in parts if MODEL.search(b.text)), None)
        if head:
            break
    else:
        return empty
    parts = sorted((b for b in parts if b.y >= head.y-.02),
                   key=lambda b: (round((b.y-head.y)/.064), b.x))
    title = formatted_title("".join(b.text for b in parts))
    amount = asking(price.text)
    colors = value(find("内饰") or find("车身"))
    match = re.fullmatch(r"([\u4e00-\u9fff]{1,8}色)[|/I1]?([\u4e00-\u9fff]{1,8}色)", colors)
    body, interior = match.groups() if match else ("", "")
    code = re.search(r"车源编号:?(\d{5,12})(?!\d)", "".join(b.text for b in blocks if b.y < head.y))
    location = value(find("车辆位置"))
    notes = []
    if not registered:
        notes.append("上牌时间待核对")
    if amount is None:
        notes.append("价格待核对")
    if min(b.confidence for b in parts+[price]) < .85:
        notes.append("文字识别待核对")
    return Screen([Listing(title, int(registered[:4]) if registered else None,
                           kilometres(dist), amount, "车辆信息", registered, body,
                           interior, location, code[1] if code else "", "，".join(notes), True)], "detail")


def interpret(boxes, width, height):
    blocks = list(blocks_from(boxes, width))
    text = "".join(b.text for b in blocks)
    if BLOCKED.search(text):
        raise RuntimeError("遇到登录、验证或访问限制，已停止。")
    if "车源详情" in text or "表显里程" in text or "上牌时间" in text:
        return parse_detail(blocks)
    if "分享文案" in text or "复制链接" in text:
        return Screen([], "share")
    header = "".join(b.text for b in blocks if b.y < .42)
    confirmed = all(s in header for s in ("品牌", "价格", "筛选"))
    if confirmed or (MODEL.search(text) and CARD_YEAR.search(text) and DISTANCE.search(text)
                     and any(b.x >= .38 and DISTANCE.search(b.text) for b in blocks)):
        return parse_cards(blocks, height/width, confirmed)
    return Screen(list(parse_rows(list(read_rows(boxes)))), "generic")
