"""Operate only the verified GF home feed and save a bounded prefix separately."""
from dataclasses import replace
import time
from gf_cards import nodes, STAMP, overlap
from gf_form import Form, labels, listing, only
from gf_identity import duplicates,reverse_visit
from ui_probe import hierarchy

TABS=("默认","新到","新能源","检测报告","降价")


def home(fields):
    return (listing(fields) and any(n.text.startswith("搜索品牌、车型、发车人") for n in fields)
            and any("找车" in n.text and "第 1 个标签" in n.text for n in fields)
            and "重置" not in labels(fields) and "默认排序" not in labels(fields))


def feed_tab(fields,name):
    if not home(fields):
        raise RuntimeError("请将手机停在车源应用找车首页")
    items=[only((n for n in fields if n.active and n.text==t),"首页"+t) for t in TABS]
    if any(a.rect[1]!=b.rect[1] or abs(a.rect[2]-b.rect[0])>2
           for a,b in zip(items,items[1:])) or items[0].rect[0]!=0:
        raise RuntimeError("新到标签栏位置未核实")
    return items[TABS.index(name)]


def move_home(device,form,to_tabs=True):
    """Find tab strip from the top banner or from a previous collection position."""
    for _ in range(85):
        device.check()
        fields=form.read()
        if not home(fields):
            raise RuntimeError("新到任务仅在车源应用找车首页执行，请返回首页")
        values=list(nodes(hierarchy(device.snapshot())))
        areas=[r for r,_,scroll in values if scroll and r[0]==0 and r[3]-r[1]>r[2]]
        if not areas:
            raise RuntimeError("无法确认首页滑动区域")
        _,t,w,b=max(areas,key=lambda r:r[3]-r[1])
        visible=all(s in labels(fields) for s in TABS)
        if visible:
            if not set(TABS)<={n.text for n in fields if n.active}:
                time.sleep(.35)
                fields=form.read()
                visible=set(TABS)<={n.text for n in fields if n.active}
        if visible:
            tab=feed_tab(fields,"新到")
            if t<=tab.rect[1] and tab.rect[3]<=b and tab.rect[3]-tab.rect[1]>.07*w:
                if to_tabs or (tab.rect[3]<b-.38*w and any(STAMP.search(x) for _,x,_ in values)):
                    return fields
        cards=any(STAMP.search(x) for _,x,_ in values)
        # A negative distance scrolls back toward the top of the list.
        step=.26 if not cards or (visible and tab.rect[1]>b-.45*w) else -.42
        y=int(t+(b-t)*(.76 if step>0 else .27))
        if not home(form.read()):
            raise RuntimeError("首页已变化，未滑动")
        device.check()
        device.adb.run("shell","input","swipe",str(w//2),str(y),str(w//2),
                       str(int(y-(b-t)*step)), "610")
        device.swipes+=1
        time.sleep(.68)
    raise RuntimeError("未找到首页新到标签，请回到首页顶部")


def enter(device):
    form=Form(device)
    fields=form.read()
    if not home(fields) and listing(fields) and "重置" in labels(fields) and "默认排序" not in labels(fields):
        if not any(n.edit for n in fields):
            raise RuntimeError("无法确认首页入口，请手动返回找车首页")
        device.check()
        device.adb.run("shell","input","keyevent","KEYCODE_BACK")
        time.sleep(.8)
    if not home(form.read()):
        raise RuntimeError("请打开车源应用找车首页，关闭浮层")
    form.city("全国")
    a=move_home(device,form)
    # Re-select even on a phone left on 新到 by the preceding job.
    for label in ("默认","新到"):
        form.tap(feed_tab(a,label))
        time.sleep(.65)
        a=move_home(device,form,label=="默认")
    p=device.read()
    if not p.filters or p.filters[0]!="全国":
        raise RuntimeError("首页未显示全国，停止新到采集")
    return p


def collect_prefix(device,run,start,count,progress):
    first=enter(device)
    last=None
    page=first
    for n in range(1,count*2+8):
        common=overlap(last.keys,page.keys) if last else 0
        if last and not common:
            raise RuntimeError("新到相邻屏没有重合，未将不完整结果发布到找车库")
        if any("新到" not in c.tags for c in page.cars):
            raise RuntimeError("无法确认新到车源标签，未混入默认推荐")
        # The app sometimes pins an older promoted car first. Read a buffer,
        # then keep the newest list times, not necessarily the first N rows.
        selected=replace(page,filters=(*page.filters,"新到"))
        run.record(selected,n,common,time.monotonic()-start,preserve=True)
        progress(min(len(run.items),count),n)
        if len(run.items)>=count+4 or page.bottom:
            cars=list(run.items.values())
            targets=duplicates(cars)
            if targets:
                found={}
                try:
                    for idx,code in reverse_visit(device,page,cars,targets,n*3):
                        found[idx]=code
                finally:
                    run.reconcile(targets,found)
            run.keep_latest(count)
            progress(len(run.items),n)
            return "增量完成"
        if last and last.keys==page.keys and last.positions==page.positions:
            raise RuntimeError("新到列表未继续滚动")
        device.swipe(page,.39,590)
        last=page
        page=device.read()
    raise RuntimeError("达到新到采集屏数上限")
