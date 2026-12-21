"""Continuous, local-only list collection from the current scroll position."""
import argparse
import time

from gf_cards import overlap
from gf_device import Device
from gf_output import Run
from ui_probe import ROOT


def same_view(previous, page):
    # A fling at the boundary can leave a few pixels of elastic overscroll.
    if previous.keys != page.keys or previous.area != page.area:
        return False
    tolerance = min(36, (page.area[3]-page.area[1])*.016)
    return all(abs(a-b)<=tolerance for old,new in zip(previous.positions,page.positions)
               for a,b in zip(old,new))


def scan(device, run, start, limit, expect, resume=None):
    page = device.read()
    if any(v not in page.filters for v in expect):
        raise RuntimeError("列表与指定筛选条件不一致")
    initial_overlap = run.resume(resume,page) if resume else 0
    stalls = repairs = 0
    previous = None
    for number in range(1, limit+1):
        common = initial_overlap
        if previous:
            common = overlap(previous.keys,page.keys)
            # A fling can skip rows. Move back within the list, never accept a gap.
            if not common:
                device.adaptive = False
                for _ in range(2):
                    device.swipe(page,-.20,480)
                    repairs += 1
                    page = device.read()
                    common = overlap(previous.keys,page.keys)
                    if common:
                        break
                if not common:
                    raise RuntimeError("相邻屏没有重合，回查失败，无法保证连续")
            stalls = stalls+1 if same_view(previous,page) else 0
        run.record(page,number,common,time.monotonic()-start)
        if page.bottom and previous and previous.bottom and stalls:
            return f"已到底，回查 {repairs} 次"
        if stalls >= 2:
            raise RuntimeError("连续滑动无变化，未检测到底部提示")
        if number == limit:
            raise RuntimeError("达到设定屏数上限")
        if stalls:
            time.sleep(.8)
        previous = page
        if page.bottom:
            device.swipe(page,.18,400)
        else:
            device.swipe(page)
        page = device.read()


def main():
    parser = argparse.ArgumentParser(description="GF 从当前列表向下采集，不点击、不联网")
    parser.add_argument("--native", action="store_true", help="仅用系统 UI Automator")
    parser.add_argument("--adaptive", action="store_true", help="短滑加速，遇到跳屏回退到常规速度")
    parser.add_argument("--resume",nargs="?",const="latest",metavar="ID",
                        help="从最近一个未完成的断点或指定的批次 ID 继续")
    parser.add_argument("--limit", type=int, default=300, help="屏数上限")
    parser.add_argument("--expect", nargs="+", default=[], help="界面须包含的筛选标签")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("屏数上限至少为 1")
    start = time.monotonic()
    device = Device(adaptive=args.adaptive and not args.native)
    run = Run(ROOT/"output"/"runs")
    print("输出目录",run.directory)
    status = "未完成"
    ok = False
    try:
        with device.reader(not args.native):
            result = scan(device,run,start,args.limit,args.expect,args.resume)
        status = result
        ok = not run.rejected
    except KeyboardInterrupt:
        status = "用户中断，已保存部分数据"
    except (RuntimeError,OSError) as exc:
        status = "未完成，"+str(exc)
    finally:
        elapsed = time.monotonic()-start
        message = (f"{status}  共 {len(run.items)} 条，未解析片段 {len(run.rejected)} 个，"
                   f"滑动 {device.swipes} 次，读取 {device.samples} 次，"
                   f"待复核 {sum(bool(c.review) for c in run.items.values())} 条，耗时 {elapsed:.2f} 秒")
        run.finish(message)
        print(message)
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError,OSError) as e:
        print("采集未启动", e)
        raise SystemExit(1)
