"""ADB transport. Only the host can request gestures, never the temporary reader."""
import hashlib
from contextvars import ContextVar
from functools import wraps
import queue
import secrets
import subprocess
import threading
import time
from contextlib import contextmanager

from gf_cards import PACKAGE, parse_page
from gf_sightings import DEFAULT_DB
from ui_probe import ROOT, Probe, hierarchy, connected

JAR = ROOT/"reader"/"GfReader.jar"
SHA256 = "1f6648e614266b2331dd5be427163e256f5f187170bf72eb4b93f814efd37db0"


ADB = ROOT/"platform-tools"/"adb.exe"
_serial=ContextVar("gf_serial",default=None)
_cancel=ContextVar("gf_cancel",default=None)


def phones():
    return connected(ADB)


@contextmanager
def phone_session(serial=None,cancel=None):
    """One Windows byte-range lock per ADB serial, shared by CLI and web workers."""
    import msvcrt
    serial=serial or Probe(str(ADB)).command[-1]
    if serial not in phones():
        raise RuntimeError("指定手机离线或未授权")
    key=hashlib.sha256(serial.encode()).hexdigest()
    path=ROOT/"output"/"locks"/(key+".lock")
    path.parent.mkdir(exist_ok=True,parents=True)
    with path.open("a+b") as f:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            raise RuntimeError("该手机已有 GF 操作，请稍后重试") from None
        s=_serial.set(serial)
        c=_cancel.set(cancel)
        try:
            yield
        finally:
            _cancel.reset(c)
            _serial.reset(s)
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)


def exclusive_phone(fn):
    @wraps(fn)
    def guarded(*args,**kwargs):
        with phone_session(kwargs.pop("serial",None)):
            return fn(*args,**kwargs)
    return guarded


class FieldChanged(RuntimeError):
    pass


def settled(page, previous, *, adaptive):
    """Two coherent reads are required, even when motion is already slow."""
    if previous is None or previous.area != page.area or previous.other_start!=page.other_start or (page.keys, page.rejected, page.bottom) != (
            previous.keys, previous.rejected, previous.bottom):
        return False
    height = page.area[3] - page.area[1]
    # Allow a small amount of deceleration only for ordinary, complete rows.
    tolerance = min(72, height*.03) if adaptive else 32
    if page.bottom or page.rejected:
        tolerance = 5
    return all(abs(a-b) <= tolerance for pair, old in zip(page.positions, previous.positions)
               for a, b in zip(pair, old))


def collapsed_banner(signature, page):
    """The temporary match count occupies a row above the list, then disappears."""
    filters, (left, top, right, bottom) = signature
    l,t,r,b = page.area
    return (filters == page.filters and (l,r,b)==(left,right,bottom)
            and 0 < top-t <= (right-left)*.13 and t >= (right-left)*.23)


class Device:
    expected_chips = None

    def __init__(self, *, adaptive=False):
        self.adb = Probe(str(ADB),_serial.get())
        self.window = self.adb.focus()
        if self.window.split()[-1].split("/")[0] != PACKAGE:
            raise RuntimeError("请将车源应用的列表置于前台")
        self.filters = None
        self.history_path = DEFAULT_DB
        self.read_source = "detail"
        self.proc = None
        self.adaptive = adaptive
        self.samples = 0
        self.swipes = 0

    def check(self):
        if _cancel.get() is not None and _cancel.get().is_set():
            raise RuntimeError("用户已停止任务")
        if self.adb.focus() != self.window:
            raise RuntimeError("前台窗口已改变，已停止")

    @contextmanager
    def reader(self, fast, *, form=False):
        if not fast:
            yield
            return
        if hashlib.sha256(JAR.read_bytes()).hexdigest() != SHA256:
            raise RuntimeError("读取器校验失败，请检查文件或使用 --native")
        remote = "/data/local/tmp/gf-" + secrets.token_hex(12) + ".jar"
        self.check()
        try:
            self.adb.run("push",str(JAR),remote)
            self.adb.run("shell","chmod","444",remote)
            mode = " form" if form else ""
            cmd = [*self.adb.command,"shell","-T", f"CLASSPATH={remote} app_process / GfReader{mode}"]
            proc = self.proc = subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                                stderr=subprocess.STDOUT)
            self.lines = queue.Queue()
            def receive():
                try:
                    for line in proc.stdout:
                        if line.startswith((b"<hierarchy>", b"<hierarchy written=")):
                            self.lines.put(line)
                finally:
                    self.lines.put(None)
            thread = threading.Thread(target=receive,daemon=True)
            thread.start()
            try:
                yield
            finally:
                try:
                    proc.stdin.close()
                except BrokenPipeError:
                    pass
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                thread.join(timeout=1)
                proc.stdout.close()
                self.proc = None
        finally:
            try:
                self.adb.run("shell","rm","-f",remote)
                print("已清理本轮临时读取器。")
            except RuntimeError:
                print("未能确认清理，请重连后检查",remote)
                raise

    def snapshot(self):
        if not self.proc:
            return self.adb.run("exec-out","uiautomator","dump","/dev/tty")
        return self._request("read")

    def write_field(self,bounds,value):
        if not self.proc or any(c in bounds+value for c in "\r\n\t"):
            raise RuntimeError("输入参数无效")
        self.check()
        raw = self._request(f"set\t{bounds}\t{value}")
        if hierarchy(raw).get("written") != "true":
            raise FieldChanged("输入框已改变或不允许写入，已停止")

    def _request(self,command):
        try:
            self.proc.stdin.write((command+"\n").encode("utf-8"))
            self.proc.stdin.flush()
            data = self.lines.get(timeout=5)
        except (queue.Empty, BrokenPipeError):
            data = None
        if data is None:
            raise RuntimeError("临时读取器未响应，可使用 --native 模式")
        return data

    def read(self):
        # The fast reader itself returns only visible nodes from the target app.
        # Between gestures, reserve the costly dumpsys check for swipe(), where
        # it must always run, and for the beginning/end of the scan.
        guarded = self.adaptive and self.proc is not None
        if not guarded or self.filters is None:
            self.check()
        previous = None
        changed = 0
        for attempt in range(50 if self.proc else 2):
            raw = self.snapshot()
            self.samples += 1
            if b"</hierarchy>" not in raw:
                if self.proc:
                    raise RuntimeError("界面结构不完整")
                continue
            page = parse_page(hierarchy(raw))
            if not page:
                changed += 1
                # A short colour-filtered list may lack a scroll area while its
                # result count banner is visible. Wait without sending gestures.
                retries=12 if self.filters is None and getattr(self,"verified_colors",None) else 3
                if changed <= retries and self.proc:
                    self.check()
                    time.sleep(.15)
                    previous = None
                    continue
                raise RuntimeError("未确认车源应用的列表，已停止")
            if self.expected_chips is not None and self.filters is None:
                from gf_form import verify_chips
                try:
                    start=page.filters.index("筛选")+1
                    end=page.filters.index("重置",start)
                except ValueError:
                    raise RuntimeError("采集前未找到完整的车型筛选栏") from None
                verify_chips(page.filters[start:end],self.expected_chips)
            signature = page.filters, page.area
            if self.filters is None:
                self.filters = signature
                print("当前列表", " ".join(page.filters))
            collapsed = bool(self.proc and collapsed_banner(self.filters,page))
            if self.filters != signature and not collapsed:
                changed += 1
                if changed <= 5 and self.proc:
                    self.check()
                    time.sleep(.15)
                    previous = None
                    continue
                raise RuntimeError("筛选条件或页面布局已改变")
            changed = 0
            if page.cars and (not self.proc or settled(page,previous,adaptive=self.adaptive)):
                if not guarded or page.bottom or collapsed:
                    self.check()
                if collapsed:
                    self.filters = signature
                return page
            previous = page
            time.sleep((.035 if self.adaptive else .06) if self.proc else .3)
        raise RuntimeError(f"列表未稳定，末屏识别 {len(page.cars)} 条，未解析 {len(page.rejected)} 条" if previous else "未获得界面结构")

    def swipe(self, page, distance=None, duration=None):
        if not page.cars or (page.filters,page.area) != self.filters:
            raise RuntimeError("无法确认滑动区域")
        if distance is None:
            distance,duration = (.42,475) if self.adaptive and self.proc else (.54,710)
        self.check()
        left, top, right, bottom = page.area
        height = bottom-top
        if not .05 <= abs(distance) <= .65 or height < 500:
            raise RuntimeError("滑动范围异常")
        x = int(left + (right-left)*.48)
        start = int(top + height*(.81 if distance>0 else .30))
        end = int(start-height*distance)
        self.adb.run("shell","input","swipe",str(x),str(start),str(x),str(end),str(duration))
        self.swipes += 1
        if self.proc:
            time.sleep(.06 if self.adaptive else .12)
