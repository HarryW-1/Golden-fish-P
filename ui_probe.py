"""Read Android vehicle listings or collect an individual detail over several screens."""
import hashlib
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

from usb_pages import View, collect, combined_cards
from gf import CARD_YEAR, MODEL, interpret
from listings import BLOCKED, DISTANCE, PRICE, Batch, normalize

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "output" / "usb"
SDK_URL = "https://dl.google.com/android/repository/platform-tools_r36.0.2-win.zip"
SDK_HASH = "b024d4f319d6ad3004de1ba7b96a5c7c5f3512e8b14126308d598b4ab93dcead"
SDK_INFO = "https://developer.android.com/tools/releases/platform-tools"
BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
SUMMARY = "检测结果.txt"


def install_tools(stream, target):
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        archive = Path(tmp) / "tools.zip"
        with archive.open("wb") as out:
            shutil.copyfileobj(stream, out)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != SDK_HASH:
            raise RuntimeError("下载文件校验失败，未安装。请从 Google 官网手动下载。")
        with ZipFile(archive) as z:
            z.extractall(tmp)
        if target.exists():
            raise RuntimeError("已有 platform-tools 文件夹，请确认里面有 adb.exe。")
        (Path(tmp) / "platform-tools").rename(target)


def locate_adb():
    name = "adb.exe" if os.name == "nt" else "adb"
    local = ROOT / "platform-tools" / name
    if local.is_file():
        return str(local)
    found = shutil.which(name)
    if found:
        return found
    print("缺少 Google 官方 Android SDK Platform-Tools。下载页面及许可条款见")
    print(SDK_INFO)
    if os.name != "nt" or input("阅读并同意 Google 许可后，输入 Y 下载到当前目录，其他键退出：").strip().lower() != "y":
        raise RuntimeError("请将官网压缩包中的 platform-tools 文件夹放到检测工具目录。")
    print("正在从 Google 下载并核对文件，约 8 MB…")
    try:
        with urllib.request.urlopen(SDK_URL, timeout=35) as response:
            install_tools(response, local.parent)
    except OSError as exc:
        raise RuntimeError("下载或写入失败，请从 Google 官网手动下载并解压到工具目录。") from exc
    return str(local)


def device_id(output):
    devices = [line.split() for line in output.decode(errors="replace").splitlines()
               if "\t" in line and len(line.split()) >= 2]
    if not devices:
        raise RuntimeError("未检测到手机。请确认 USB 调试已开启，换用数据线或 USB 口，必要时安装手机厂商 USB 驱动。")
    if len(devices) != 1:
        raise RuntimeError("检测到多个设备，请只连接一部手机并关闭模拟器。")
    serial, state = devices[0][:2]
    if state == "unauthorized":
        raise RuntimeError("手机未授权。请解锁手机，核对电脑并允许 USB 调试，再重试。")
    if state != "device":
        raise RuntimeError("手机未就绪，请解锁后重新连接。")
    return serial


class Probe:
    def __init__(self, adb):
        self.command = [adb]
        self.command.extend(["-s", device_id(self.run("devices"))])

    def run(self, *args):
        try:
            result = subprocess.run([*self.command, *args], capture_output=True, timeout=25)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("读取超时。请保持手机亮屏，等页面停止加载后重试。") from exc
        except OSError as exc:
            raise RuntimeError("ADB 启动失败。请检查 platform-tools 是否已完整解压。") from exc
        if result.returncode and args == ("exec-out", "uiautomator", "dump", "/dev/stdout"):
            return b""
        if result.returncode:
            raise RuntimeError("ADB 读取失败。请检查数据线和调试授权，确认手机已解锁。")
        return result.stdout

    def focus(self):
        for section in ("displays", "windows"):
            data = self.run("shell", "dumpsys", "window", section).decode(errors="replace")
            m = re.search(r"mCurrentFocus=Window\{([^}\n]+)\}", data)
            if m and "/" in m[1]:
                return m[1]
        raise RuntimeError("未确认前台窗口。请解锁并打开 GF，关闭分屏或弹窗。")

    def swipe(self, window, view):
        if self.focus() != window:
            raise RuntimeError("前台窗口改变，停止滑动。")
        w, h = view.width, view.height
        if w < 300 or not 1.35 < h/w < 3.3:
            raise RuntimeError("请使用竖屏全屏显示 GF。")
        print("正在向上滑动，读取下方信息…", flush=True)
        self.run("shell", "input", "swipe", str(w//2), str(int(h*.73)),
                 str(w//2), str(int(h*.40)), "750")
        time.sleep(1.4)

    def read(self, window):
        view = self.read_view(window)
        return view.cars, view.summary

    def read_view(self, window):
        if self.focus() != window:
            raise RuntimeError("前台窗口已改变，请回到 GF 重试。")
        raw = self.run("exec-out", "uiautomator", "dump", "/dev/stdout")
        if b"</hierarchy>" not in raw:
            # Some phones cannot write through /dev/stdout. Use a private,
            # uniquely named shell file, never a shared photo/download folder.
            name = "/data/local/tmp/fish-" + secrets.token_hex(12) + ".xml"
            try:
                self.run("shell", "uiautomator", "dump", name)
                raw = self.run("exec-out", "cat", name)
            finally:
                self.run("shell", "rm", "-f", name)
        if self.focus() != window:
            raise RuntimeError("读取过程中窗口改变，已丢弃此次结果。")
        package = window.split()[-1].split("/")[0]
        return make_view(raw, package)


def visible_nodes(raw, package):
    start, end = raw.find(b"<hierarchy"), raw.rfind(b"</hierarchy>")
    if start < 0 or end < start or b"<!DOCTYPE" in raw:
        raise RuntimeError("未能获得界面结构，请等动画结束后重试。")
    try:
        root = ET.fromstring(raw[start:end + len(b"</hierarchy>")])
    except ET.ParseError as exc:
        raise RuntimeError("手机返回的界面结构不完整，请重试。") from exc
    width = height = 0
    boxes, seen = [], set()
    for node in root.iter("node"):
        if node.get("package") != package or node.get("password") == "true" or node.get("visible-to-user") == "false":
            continue
        if node.get("class", "").endswith("EditText"):
            continue
        rect = BOUNDS.fullmatch(node.get("bounds", ""))
        if not rect:
            continue
        x, y, right, bottom = map(int, rect.groups())
        if right <= x or bottom <= y or right <= 0 or bottom <= 0:
            continue
        width, height = max(width, right), max(height, bottom)
        text = (node.get("text", "").strip() or node.get("content-desc", "").strip())
        text = normalize(text)
        if (not text or len(text) > 350 or "://" in text or "[电话]" in text
                or any(part in text for part in ("sign=", "user_id=", "验证码", "复制链接"))):
            if BLOCKED.search(text):
                raise RuntimeError("页面出现验证或登录提示，已停止。")
            continue
        key = (x, y, text)
        if key not in seen:
            seen.add(key)
            boxes.append(([[x,y],[right,y],[right,bottom],[x,bottom]], text, 1.0))
    return boxes, width, height


def analyze(raw, package):
    view = make_view(raw, package)
    return view.cars, view.summary


def make_view(raw, package):
    boxes, width, height = visible_nodes(raw, package)
    texts = [text for _, text, _ in boxes]
    text = "".join(texts)
    if BLOCKED.search(text):
        raise RuntimeError("页面出现验证或登录提示，已停止。")
    models = sum(len(MODEL.findall(t)) for t in texts)
    prices = sum(len(PRICE.findall(t)) for t in texts)
    distances = sum(len(DISTANCE.findall(t)) for t in texts)
    years = sum(len(CARD_YEAR.findall(t)) for t in texts)
    detail = any(t in text for t in ("上牌时间", "表显里程", "车源详情"))
    cars = []
    if models and distances:
        screen = interpret(boxes, width, height)
        if screen.kind in ("list", "detail"):
            cars = screen.cars
        if not cars and not detail and screen.kind != "share":
            cars = list(combined_cards(texts))
    if cars:
        status = "已提取车源，请与手机核对"
    elif models or prices or distances:
        status = "能读到部分车源文字，尚未拼成完整车源"
    else:
        status = "本屏未读到车源字段，可换一屏重试或使用截图识别"
    summary = (f"检测结果　{status}\n"
               f"页面线索　{'详情' if detail else '列表或其他页面'}\n"
               f"文字节点 {len(boxes)}　年款 {models}　金额 {prices}　里程 {distances}　年份 {years}\n"
               f"上牌时间标签 {int('上牌时间' in text)}　颜色标签 {int('内饰' in text or '车辆颜色' in text)}\n"
               f"本屏解析 {len(cars)} 条　其中有标价 {sum(c.price is not None for c in cars)} 条")
    return View(boxes, width, height, cars, summary)


def main():
    version_file = ROOT / "VERSION"
    release = version_file.read_text(encoding="ascii").strip() if version_file.exists() else "2"
    print(f"\ngoldenfish · USB 文字检测 V{release}  |  无截图、无点击、不上传数据")
    print("回车  读取一辆车的详情（从顶部开始，最多上滑 3 次）")
    print("L     读取多辆车的列表（最多 3 屏）")
    print("1     只读当前一屏，不滑动")
    print("Q     退出。运行中可按 Ctrl+C 停止。")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    batch = Batch(OUTPUT)
    summary = OUTPUT / SUMMARY
    messages = []
    adb = locate_adb()

    def log(message):
        print(message, flush=True)
        messages.append(message)
        summary.write_text("\n".join(messages) + "\n", encoding="utf-8-sig")

    while True:
        try:
            print("\n请打开 GF 详情顶部或车源列表，保持手机亮屏。")
            phone = Probe(adb)
            window = phone.focus()
            print("当前应用", window.split()[-1].split("/")[0])
            mode = input("确认是 GF 后选择 [回车 详情 / L 列表 / 1 单屏 / Q 退出]：").strip().lower()
            if mode == "q":
                return
            if mode not in ("", "l", "1"):
                continue
            name = {"": "详情", "l": "列表", "1": "单屏"}[mode]
            log(f"\n—— V2 · {name} ——")
            print("正在读取，运行期间请勿触碰手机…", flush=True)
            cars = collect(phone, window, mode, log)
            if cars:
                batch.add(cars, "安卓文字检测 · " + name)
                batch.save()
                log(f"本次会话已整理 {len(batch.records())} 条车源")
                print(r"可在 output\usb 下打开 车源.html。")
            else:
                print("本次未生成新清单。")
        except RuntimeError as exc:
            log(f"检测结果　{exc}")
        print(r"本次运行的统计已写入 output\usb\检测结果.txt")
        if input("切换页面或排查后按回车继续，输入 Q 退出：").strip().lower() == "q":
            return


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\n已结束。")
    except (RuntimeError, OSError) as exc:
        print("检测未完成。", exc)
        sys.exit(1)
