"""GF number checks. Keep the scrolling cursor independent of reconciled IDs."""
from collections import Counter, defaultdict
import json
import re
import time

import gf_identity as identity
from gf_availability import exists
from gf_cards import STAMP, overlap
from gf_form import Form, COUNT, listing
from gf_output import model_year_match


def cached_number(db, car):
    """One exact, witnessed listing only. A candidate or the same mileage is insufficient."""
    if (car.occurrence or not car.city or not car.year or not car.price
            or not STAMP.fullmatch(car.timestamp) or not exists(db,"listing_sightings")):
        return None
    key=identity.raw_key(car)
    records=db.execute("""SELECT code, list_time, checked_utc FROM listing_sightings
                          WHERE card_key=? ORDER BY event DESC""",(key,)).fetchall()
    if not records or len({r[0] for r in records})!=1:
        return None
    code,stamp,checked=records[0]
    if not checked or stamp!=car.timestamp or not re.fullmatch("[0-9]{5,12}",code):
        return None
    latest=db.execute("""SELECT card_key FROM listing_sightings WHERE code=?
                         AND card_key IS NOT NULL ORDER BY event DESC LIMIT 1""",(code,)).fetchone()
    if latest[0]!=key:
        return None
    if exists(db,"gf_stock"):
        stock=db.execute("SELECT misses,listed FROM gf_stock WHERE code=?",(code,)).fetchone()
        if stock and (stock[0] or stock[1]!=car.timestamp):
            return None
    return code


def visit(device,page,i):
    code=identity.open_card(device,page,i)
    restored=identity.back(device,page,i,code)
    if restored.keys!=page.keys or restored.filters!=page.filters:
        raise RuntimeError("核号返回后列表已变化，未继续采集")
    return code,restored


def settle_for_detail(device,page):
    # Visible edge rows can enter or leave during the last few pixels of a fling.
    # Establish a new stable page before calculating overlap and target indices.
    for _ in range(9):
        time.sleep(.32)
        fresh=device.read()
        if identity.unchanged(page,fresh):
            return fresh
        page=fresh
    raise identity.CardMoved("补查列表未停稳，未点击")


def targeted(device,query,targets,*,limit=12):
    """Search one city and mileage interval. Only return exact, unique card matches."""
    from gf_locate import mileage
    first=next(iter(targets.values()))
    ranges=mileage(first.km)
    if any(c.city!=first.city or mileage(c.km)!=ranges for c in targets.values()):
        raise ValueError("定向补查的城市或里程范围不一致")
    by_key={identity.raw_key(c):pos for pos,c in targets.items()}
    if len(by_key)!=len(targets):
        raise ValueError("定向补查无法区分完全相同的列表记录")
    device.filters=device.expected_chips=None
    form=Form(device)
    form.city(first.city)
    form.expected_city=first.city
    verified,total=form.apply(query,ranges,{})
    if total==0:
        return {}
    form.sort_by("最新发布")
    # The short-lived result count can cover the title of a first-screen match.
    form.wait(lambda fields:listing(fields) and any(STAMP.search(f.text) for f in fields)
              and not any(COUNT.fullmatch(f.text) for f in fields),
              "定向筛选结果尚未加载或提示未消失，未点击",timeout=10)
    time.sleep(.35)
    seen=Counter()
    found={}
    previous=None
    for _ in range(limit):
        page=device.read()
        if previous and any(k in by_key for k in page.keys):
            try:
                page=settle_for_detail(device,page)
            except identity.CardMoved:
                break
        if any(v not in page.filters for v in [first.city,"最新发布",*verified]):
            raise RuntimeError("定向补查条件已变化")
        common=overlap(previous.keys,page.keys) if previous else 0
        if previous and not common:
            break
        end=page.other_start if page.other_start is not None else len(page.cars)
        seen.update(page.keys[common:end])
        for i,key in enumerate(page.keys[:end]):
            if key not in by_key or seen[key]!=1 or not identity.fits(page,i):
                continue
            pos=by_key[key]
            if pos in found or page.cars[i].timestamp!=targets[pos].timestamp:
                continue
            try:
                found[pos],page=visit(device,page,i)
            except identity.CardMoved:
                break
        if (page.other_start is not None or page.bottom or len(found)==len(targets)
                or (previous and previous.keys==page.keys)):
            break
        previous=page
        # A short gesture keeps clipped candidates in view even with the
        # first-page promotion above them. This never slows the main scan.
        device.swipe(page,.24,610)
    return {i:code for i,code in found.items() if seen[identity.raw_key(targets[i])]==1}


class NumberReview:
    def __init__(self,run,bounds):
        self.run=run
        self.read_colors=bool(getattr(run,"read_colors",False))
        self.visited=set()
        self.bounds=bounds
        self.groups=defaultdict(list)
        self.cars=[]
        self.frequency=Counter()
        self.targets=set()
        self.found={}
        self.method={}
        self.seconds=0.
        self.add(run.items.values())

    def prepare(self,device,page,previous):
        """Let only screens containing an uncached matching pair settle before recording."""
        if self.read_colors:
            if not previous:
                time.sleep(2.55)  # the count banner changes the list area and visible tail
            return settle_for_detail(device,page)
        if device.adaptive is not True:
            return page
        common=overlap(previous.keys,page.keys) if previous else 0
        upcoming=Counter(identity.signature(c) for c in page.cars[common:])
        visible=Counter(page.keys)
        for i,c in enumerate(page.cars):
            sig=identity.signature(c)
            if len(self.groups.get(sig,()))+upcoming[sig]<2 or not identity.fits(page,i):
                continue
            if self.bounds and not model_year_match(c,self.bounds):
                continue
            key=page.keys[i]
            if visible[key]==1 and cached_number(self.run.db,c):
                continue
            if not previous:
                time.sleep(1.5)  # let the initial result count disappear
            try:
                return settle_for_detail(device,page)
            except identity.CardMoved:
                return device.read()  # normal overlap and pre-tap guards still apply
        return page

    def add(self,cards):
        for car in cards:
            pos=len(self.cars)
            self.cars.append(car)
            key=identity.raw_key(car)
            self.frequency[key]+=1
            group=self.groups[identity.signature(car)]
            group.append(pos)
            if len(group)<2:
                continue
            for j in (group if len(group)==2 else [pos]):
                c=self.cars[j]
                if c.code or (self.bounds and not model_year_match(c,self.bounds)):
                    continue
                self.targets.add(j)
                if self.frequency[identity.raw_key(c)]==1:
                    code=cached_number(self.run.db,c)
                    if code:
                        self.found[j]=code
                        self.method[j]="历史复用"
            if self.frequency[key]>1:
                for j in group:
                    if self.method.get(j)=="历史复用" and identity.raw_key(self.cars[j])==key:
                        del self.method[j],self.found[j]

    def on_screen(self,device,page,common):
        self.add(page.cars[common:])
        start=len(self.cars)-len(page.cars)
        if len(self.cars)!=len(self.run.items):
            raise RuntimeError("核号位置与采集记录不一致")
        pending=self.targets-self.found.keys()
        if self.read_colors:
            pending.update(j for j in range(max(0,start),len(self.cars)) if j not in self.visited
                           and (not self.bounds or model_year_match(self.cars[j],self.bounds)))
        if not any(start<=j<len(self.cars) for j in pending):
            return page
        if start<0 or tuple(map(identity.raw_key,self.cars[start:]))!=page.keys:
            raise RuntimeError("同屏核号位置未对齐")
        t=time.monotonic()
        for j in sorted(pending):
            i=j-start
            if i<0 or not identity.fits(page,i):
                continue
            try:
                self.found[j],page=visit(device,page,i)
                self.visited.add(j)
                self.method[j]="同屏实读"
            except identity.CardMoved:
                break
        self.seconds+=time.monotonic()-t
        return page

    def groups_to_check(self):
        groups=defaultdict(dict)
        for i in sorted(self.targets-self.found.keys()):
            car=self.cars[i]
            if (car.city and STAMP.fullmatch(car.timestamp)
                    and self.frequency[identity.raw_key(car)]==1):
                groups[car.city,car.km][i]=car
        return groups.values()

    def finish(self,device,query=None,*,manual_page=None,limit=0):
        if not self.targets and not self.read_colors:
            return ""
        start=time.monotonic()
        groups=self.groups_to_check()
        if manual_page is not None:
            # Preserve the user's hand-picked filters. Never leave a manual list
            # to run a different search or guess a model name from a trim.
            pending=self.targets-self.found.keys()
            if pending:
                for i,code in identity.reverse_visit(device,manual_page,self.cars,pending,limit):
                    self.found[i]=code
                    self.method[i]="原列表补查"
        if query and groups:
            with device.reader(True,form=True):
                for group in groups:
                    print("定向补查",len(group),"条",flush=True)
                    for i,code in targeted(device,query,group).items():
                        self.found[i]=code
                        self.method[i]="定向实读"
        self.seconds+=time.monotonic()-start
        if self.read_colors:
            self.run.detail_colors=device.detail_colors
        self.run.reconcile(self.targets,self.found)
        log=[dict(row=i+1,method=self.method.get(i,"待核"),code=self.found.get(i,""),
                  timestamp=self.cars[i].timestamp) for i in sorted(self.targets)]
        (self.run.directory/"编号核对.json").write_text(json.dumps(log,ensure_ascii=False,indent=2),encoding="utf8")
        counts=Counter(r["method"] for r in log)
        summary=""
        if self.read_colors:
            checked=[device.detail_colors.get(code,{}) for code in self.found.values()]
            body=sum("body" in c for c in checked)
            interior=sum("interior" in c for c in checked)
            summary=f"，详情核实外观 {body}/{len(self.cars)}，内饰 {interior}/{len(self.cars)}"
        if not self.targets:
            return summary
        return (summary+"，同参数核号 "+str(len(log)-counts["待核"])+"/"+str(len(self.targets))+"，"+
                "，".join(k+" "+str(n) for k,n in counts.items())+
                f"，同号合并 {self.run.merged} 条，核号用时 {self.seconds:.1f} 秒")


def finish_numbers(device,run):
    review=getattr(run,"numbers",None)
    if not review:
        return ""
    return review.finish(device,run.plan["query"])
