"""Read the visible Android accessibility tree once per user request."""
import hashlib
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

from gf_layout import CARD_YEAR, MODEL, interpret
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


def connected(adb):
    p=Probe.__new__(Probe)
    p.command=[str(adb)]
    rows=p.run("devices").decode(errors="replace").splitlines()
    return [r.split()[0] for r in rows if "\t" in r and len(r.split())>=2 and
            r.split()[1]=="device" and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}",r.split()[0])]


class Probe:
    def __init__(self, adb, serial=None):
        self.command = [adb]
        if serial is not None and serial not in connected(adb):
            raise RuntimeError("指定手机离线或尚未授权，未改用其他手机")
        self.command.extend(["-s", serial or device_id(self.run("devices"))])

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
        raise RuntimeError("未确认前台窗口。请解锁并打开车源应用，关闭分屏或弹窗。")

    def read(self, window):
        if self.focus() != window:
            raise RuntimeError("前台窗口已改变，请回到车源应用重试。")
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
        result=analyze(raw, package)
        if package=="com.jytche.app":
            from gf_sightings import DEFAULT_DB
            record_manual_detail(raw,DEFAULT_DB)
        return result


def record_manual_detail(raw,path):
    """A single-screen probe has no preceding card to bind to the observed number."""
    from gf_sightings import save
    boxes,_,_=visible_nodes(raw,"com.jytche.app")
    texts={t for _,t,_ in boxes}
    if "车源详情" not in texts or not texts.isdisjoint({"品牌","筛选","搜索"}):
        return
    numbers=[m[1] for t in texts if (m:=re.fullmatch(r"车源编号:?([0-9]{5,12})",t))]
    if len(numbers)==1:
        from gf_identity import detail_times
        save(path,numbers[0],None,"probe",detail_times(hierarchy(raw)))


def hierarchy(raw):
    start, end = raw.find(b"<hierarchy"), raw.rfind(b"</hierarchy>")
    if start < 0 or end < start or b"<!DOCTYPE" in raw:
        raise RuntimeError("未能获得界面结构，请等动画结束后重试。")
    try:
        root = ET.fromstring(raw[start:end + len(b"</hierarchy>")])
    except ET.ParseError as exc:
        raise RuntimeError("手机返回的界面结构不完整，请重试。") from exc
    return root


def visible_nodes(raw, package):
    root = hierarchy(raw)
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
    if not detail and package == "com.jytche.app":
        from gf_cards import parse_page
        page = parse_page(hierarchy(raw))
        if page:
            cars = page.cars
    if not cars and models and distances:
        screen = interpret(boxes, width, height)
        if screen.kind in ("list", "detail"):
            cars = screen.cars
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
    return cars, summary


def main():
    print("\nGF · USB 单屏文字检测\n只读取当前界面，不截图、不翻页、不点击。不会上传数据。")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    batch = Batch(OUTPUT)
    summary = OUTPUT / SUMMARY
    adb = locate_adb()
    while True:
        try:
            print("\n请解锁手机，打开车源应用的列表或详情，等页面加载完成。")
            phone = Probe(adb)
            window = phone.focus()
            print("当前应用", window.split()[-1].split("/")[0])
            if input("确认是车源应用后按回车检测，输入 Q 退出：").strip().lower() == "q":
                return
            print("正在读取一屏，通常需要几秒…")
            cars, message = phone.read(window)
            if cars:
                batch.add(cars, "安卓文字检测")
                batch.save()
                print("本次会话清单已更新，可在 output\\usb 下打开 车源.html。")
            else:
                print("本屏没有生成新清单。")
        except RuntimeError as exc:
            message = f"检测结果　{exc}"
        summary.write_text(message + "\n", encoding="utf-8-sig")
        print("\n" + message)
        print("可分享的统计结果已保存到 output\\usb\\检测结果.txt")
        if input("\n切换页面或排查后按回车再试，输入 Q 结束：").strip().lower() == "q":
            return


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\n已结束。")
    except (RuntimeError, OSError) as exc:
        print("检测未完成。", exc)
        sys.exit(1)
