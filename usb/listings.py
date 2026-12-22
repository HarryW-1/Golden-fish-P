"""Parse one-column vehicle lists, then build a standalone review page."""
import hashlib
import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path


@dataclass(frozen=True)
class Listing:
    title: str
    year: int | None
    km: int
    price: float | None
    info: str
    registered: str = ""
    body: str = ""
    interior: str = ""
    city: str = ""
    code: str = ""
    review: str = ""
    detail: bool = False
    timestamp: str = ""
    tags: str = ""
    note: str = ""
    occurrence: str = ""

    def key(self):
        # A price change is a new observation, including for a known car ID.
        fields = (["id", self.code, self.price] if self.code
                  else [self.title, self.year, self.km, self.price, self.info, self.city, self.registered])
        if self.occurrence and not self.code:
            fields.append(self.occurrence)
        value = json.dumps(fields, ensure_ascii=False).casefold()
        return hashlib.sha256(value.encode()).hexdigest()


def normalize(text):
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\s+", "", text.replace("丨", "|").replace("｜", "|"))
    return re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)", "[电话]", text)


def read_rows(boxes):
    """Join OCR fragments on the same baseline, from left to right."""
    pieces = []
    for corners, text, _ in boxes or []:
        ys = [p[1] for p in corners]
        pieces.append(((min(ys) + max(ys)) / 2, min(p[0] for p in corners),
                       max(ys) - min(ys), text))
    line = []
    for y, x, height, text in sorted(pieces):
        if line and y - center > 0.55 * max(height, first_height):
            yield normalize("".join(t for _, t in sorted(line)))
            line = []
        if not line:
            center, first_height = y, height
        line.append((x, text))
    if line:
        yield normalize("".join(t for _, t in sorted(line)))


DISTANCE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)(万)?(?:公里|千米|km)", re.I)
YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d|款)")
PRICE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)万(?!公里|千米|km|里)", re.I)
EXCLUDE = re.compile("首付|月供|指导价|新车价|原价|降价|已降|补贴|优惠|起拍|估价|[~至-]")
BLOCKED = re.compile("请输入验证码|滑动验证|完成验证|安全验证|重新登录|请先登录|访问频繁|操作频繁|登录已过期")


def parse_rows(rows):
    """Only accept a title, mileage row and unambiguous asking price in order."""
    rows = [normalize(row) for row in rows if row.strip()]
    for i, info in enumerate(rows):
        distance = DISTANCE.search(info)
        if not distance or not i or len(DISTANCE.findall(info)) != 1:
            continue
        title = rows[i - 1]
        if len(title) < 3 or DISTANCE.search(title) or PRICE.search(title):
            continue
        year = YEAR.search(info)
        km = Decimal(distance[1]) * (10000 if distance[2] else 1)
        if km > 2_000_000:
            continue
        for row in rows[i + 1:i + 3]:
            if DISTANCE.search(row):
                break
            amounts = PRICE.findall(row)
            if not amounts:
                continue
            if len(amounts) == 1 and not EXCLUDE.search(row) and 0 < float(amounts[0]) < 10000:
                yield Listing(title, int(year[1]) if year else None, int(km),
                              float(amounts[0]), info)
            break


class Batch:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.history = self.directory / "seen.txt"
        self.seen = set(self.history.read_text().splitlines()) if self.history.exists() else set()
        self.items = {}

    def add(self, listings, source):
        before = len(self.items)
        for item in listings:
            key = item.key()
            if key not in self.items:
                self.items[key] = dict(asdict(item), source=source, fresh=key not in self.seen)
        return len(self.items) - before

    def records(self):
        # Reconcile only an unambiguous list/detail pair. Never merge two IDs.
        groups = {}
        rows = list(self.items.values())
        for row in rows:
            if row["price"] is None or row["review"]:
                continue
            title = re.sub(r"(自动挡|手动挡)$", "", normalize(row["title"])).casefold()
            groups.setdefault((title, row["year"], row["km"], row["price"]), []).append(row)
        skip = set()
        for group in groups.values():
            if len(group) != 2 or group[0]["detail"] == group[1]["detail"]:
                continue
            card, detail = sorted(group, key=lambda r: r["detail"])
            if card["city"] and detail["city"] and card["city"] not in detail["city"]:
                continue
            skip.add(id(card))
        return [r for r in rows if id(r) not in skip]

    def save(self):
        if not self.items:
            return None
        self.directory.mkdir(parents=True, exist_ok=True)
        template = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
        payload = json.dumps(self.records(), ensure_ascii=False).replace("<", "\\u003c")
        report = self.directory / "车源.html"
        report.write_text(template.replace("__LISTINGS__", payload), encoding="utf-8")
        pending = self.history.with_suffix(".tmp")
        pending.write_text("\n".join(sorted(self.seen.union(self.items))), encoding="ascii")
        pending.replace(self.history)
        return report
