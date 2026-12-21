"""Local OCR for saved images or a foreground Android list."""
import argparse
import os
import re
import shutil
import subprocess
import time
import webbrowser
from io import BytesIO
from pathlib import Path

from listings import Batch, normalize
from gf import interpret

ROOT = Path(__file__).resolve().parent


class Reader:
    def __init__(self):
        from rapidocr_onnxruntime import RapidOCR
        self.ocr = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)

    def read(self, data):
        from PIL import Image
        with Image.open(BytesIO(data)) as im:
            width, height = im.size
            # Long detail screenshots are often ~7000 px tall. Read the upper
            # section at native resolution, excluding promotions and other cars.
            if height > 3 * width or width < 600:
                im = im.crop((0, 0, width, min(height, 3*width)))
                if width < 600:
                    im = im.resize((810, round(im.height * 810 / width)))
                width, height = im.size
                buf = BytesIO()
                im.save(buf, format="PNG")
                data = buf.getvalue()
        boxes, _ = self.ocr(data, use_cls=False)
        return interpret(boxes, width, height)

    def __call__(self, data):
        return self.read(data).cars


class Phone:
    def __init__(self):
        name = "adb.exe" if os.name == "nt" else "adb"
        local = ROOT / "platform-tools" / name
        self.adb = str(local) if local.is_file() else shutil.which(name)
        if not self.adb:
            raise RuntimeError("未找到 adb，请把官方 platform-tools 文件夹放在程序目录。")
        devices = self.run("devices").decode().splitlines()[1:]
        connected = [d.split() for d in devices if d.strip()]
        if len(connected) != 1 or connected[0][1:] != ["device"]:
            raise RuntimeError("请只连接一部安卓手机，解锁并确认 USB 调试授权。")
        self.serial = connected[0][0]
        self.window = self.focus()

    def run(self, *args):
        device = ["-s", self.serial] if hasattr(self, "serial") else []
        return subprocess.run([self.adb, *device, *args], check=True, timeout=20,
                              stdout=subprocess.PIPE).stdout

    def focus(self):
        for section in ("displays", "windows"):
            data = self.run("shell", "dumpsys", "window", section).decode(errors="replace")
            match = re.search(r"mCurrentFocus=Window\{([^}\n]+)\}", data)
            if match and "/" in match[1]:
                return match[1]
        raise RuntimeError("无法确认前台窗口，请保持手机解锁并打开车源列表。")

    def check(self):
        if self.window != self.focus():
            raise RuntimeError("手机前台窗口改变，已停止。")

    def screen(self, *, detail=False):
        window = self.focus()
        if detail:
            if window.split()[-1].split("/")[0] != self.window.split()[-1].split("/")[0]:
                raise RuntimeError("前台应用改变，已停止。")
        elif window != self.window:
            raise RuntimeError("手机前台窗口改变，已停止。")
        data = self.run("exec-out", "screencap", "-p")
        if window != self.focus():
            raise RuntimeError("截图时窗口改变，已停止。")
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError("未能读取截图，请改用本地图片。")
        return data

    def check_region(self, data, y):
        from PIL import Image, ImageChops, ImageStat
        with Image.open(BytesIO(data)) as old, Image.open(BytesIO(self.screen())) as new:
            w, h = old.size
            if new.size != old.size or not .20*h < y*w < .86*h:
                raise RuntimeError("列表尺寸改变，已停止。")
            bounds = (0, round((y-.10)*w), w, round((y+.08)*w))
            diff = ImageChops.difference(old.crop(bounds).convert("RGB"), new.crop(bounds).convert("RGB"))
            if max(ImageStat.Stat(diff).mean) > 2:
                raise RuntimeError("列表已移动，已取消点击。")
        self.check()
        return w

    def open_photo(self, data, y):
        w = self.check_region(data, y)
        self.run("shell", "input", "tap", str(round(.2*w)), str(round(y*w)))

    def swipe(self, data):
        from PIL import Image
        with Image.open(BytesIO(data)) as img:
            w, h = img.size
        self.check()
        self.run("shell", "input", "swipe", str(w // 2), str(int(h * .74)),
                 str(w // 2), str(int(h * .30)), "650")


def capture_details(phone, reader, batch, screen, data, words, visited, page):
    if screen.kind != "list" or not screen.cars:
        raise RuntimeError("未确认 GF 列表，停止操作。")
    for card, y in screen.targets:
        if card.key() in visited or not all(w in normalize(card.title).casefold() for w in words):
            continue
        visited.add(card.key())
        phone.open_photo(data, y)
        time.sleep(2)
        window = phone.focus()
        detail = reader.read(phone.screen(detail=True))
        if detail.kind != "detail" or len(detail.cars) != 1 or phone.focus() != window:
            raise RuntimeError("详情页未加载完整或窗口变化，请核对手机。")
        item = detail.cars[0]
        if item.price != card.price or item.km != card.km or item.year != card.year or (
            normalize(item.title).casefold().removesuffix("自动挡").removesuffix("手动挡")
            != normalize(card.title).casefold()
        ):
            raise RuntimeError("详情与列表不匹配，已停止，保留列表记录。")
        batch.add([item], f"安卓第 {page} 屏 · 详情")
        print(f"已读取详情 {item.title} {item.registered}", flush=True)
        phone.run("shell", "input", "keyevent", "KEYCODE_BACK")
        time.sleep(1.5)
        phone.check_region(data, y)


def scan(phone, reader, batch, pages, keyword=""):
    words = [normalize(w).casefold() for w in keyword.split()]
    visited = set()
    previous = None
    for page in range(1, pages + 1):
        data = phone.screen()
        screen = reader.read(data)
        cars = screen.cars
        if not cars:
            print("未识别到完整车源，停止翻页。")
            break
        current = [car.key() for car in cars]
        added = batch.add(cars, f"安卓第 {page} 屏")
        print(f"第 {page} 屏识别 {len(cars)} 条，本次新增 {added} 条。", flush=True)
        if current == previous or not added:
            print("车源重复，停止翻页。")
            break
        previous = current
        if words:
            capture_details(phone, reader, batch, screen, data, words, visited, page)
        if screen.kind == "detail":
            break
        if page < pages:
            phone.swipe(data)
            time.sleep(2)


def import_images(directory, reader, batch):
    files = sorted(p for p in directory.iterdir() if p.is_file() and
                   p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"))
    if not files:
        raise RuntimeError(f"请先把车源截图（PNG、JPG 或 WebP）放入 {directory}")
    for i, file in enumerate(files, 1):
        try:
            cars = reader(file.read_bytes())
        except RuntimeError:
            raise
        except Exception as exc:
            print(f"{file.name} 读取失败，跳过该图。{exc}")
            continue
        added = batch.add(cars, file.name)
        print(f"[{i}/{len(files)}] {file.name} 识别 {len(cars)} 条，本次新增 {added} 条。", flush=True)


def main():
    parser = argparse.ArgumentParser(description="goldenfish · 本地车源识别")
    parser.add_argument("mode", nargs="?", choices=("images", "android"))
    parser.add_argument("--details", default="", help="仅点开配置名含所有关键词的完整卡片")
    parser.add_argument("--pages", type=int, default=1, help="安卓读取屏数，1 到 100")
    parser.add_argument("--input", type=Path, default=ROOT / "input")
    parser.add_argument("--output", type=Path, default=ROOT / "output")
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args()
    if not args.mode:
        print("\nGF 车源   1  读取 input 文件夹中的截图    2  安卓只翻列表    3  安卓按关键词点开详情（试验）")
        choice = input("输入 1、2 或 3，回车默认选 1：").strip() or "1"
        if choice not in ("1", "2", "3"):
            parser.error("请选择 1、2 或 3")
        args.mode = "android" if choice != "1" else "images"
        if choice == "3":
            args.details = input("配置关键词（如 530Li 领先型），空格分隔：").strip()
            if not args.details:
                parser.error("详情模式需要配置关键词")
        if args.mode == "android":
            pages = input("读取几屏？回车默认只读一屏。多屏会自动上滑，按 Ctrl+C 停止：").strip() or "1"
            if not pages.isdecimal():
                parser.error("请输入 1 到 100 的整数")
            args.pages = int(pages)
    if not 1 <= args.pages <= 100:
        parser.error("屏数范围为 1 到 100")
    batch = Batch(args.output)
    status = 0
    try:
        if args.mode == "android":
            phone = Phone()
            print("当前窗口", phone.window)
            print(f"将读取 {args.pages} 屏。请保持车源列表在前台，运行期间请勿操作手机。")
            if args.details:
                print(f"试验功能。将点击符合「{args.details}」的车源照片并返回。请全程留意屏幕，Ctrl+C 可停止。")
            if input("确认是目标 App 并开始？输入 y 确认：").strip().lower() != "y":
                return 0
            scan(phone, Reader(), batch, args.pages, args.details)
        else:
            import_images(args.input, Reader(), batch)
    except KeyboardInterrupt:
        print("\n已停止。")
        status = 130
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        print("读取中止。", exc)
        status = 1
    report = batch.save()
    if report:
        print(f"本次共 {len(batch.records())} 条，已保存到 {report.resolve()}")
        if not args.no_open:
            webbrowser.open(report.resolve().as_uri())
    else:
        print("本次没有结果，未生成或更新清单。请检查截图和列表布局。")
        status = status or 1
    return status


if __name__ == "__main__":
    raise SystemExit(main())
