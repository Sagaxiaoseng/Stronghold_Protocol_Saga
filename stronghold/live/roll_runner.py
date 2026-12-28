"""给已授权的前台 Maa 会话使用。无命令行入口，不发起提权。"""
import json
import time
from functools import cached_property
from pathlib import Path

from stronghold.market.roll_policy import HIGH,names,confirmed,prepare,replan_purchase,freeze_target
from stronghold.market.roll_targets import changes
from stronghold.market.recruit_gear import brief_offer
from stronghold.market.coin_budget import amounts,budget


def center(count,slot):
    if count not in (4,5,6) or not 1<=slot<=count:
        raise ValueError("槽位不合法")
    return 935-132*(count-slot)


def repeat_ready(plan, item):
    """同批第二次买同名时只认最新排阵收益。普通对子和高名单分本身不能放行。"""
    name=item["name"]
    order=plan["orders"]
    card=plan["table"].get(name,{})
    fit=card.get("stackFit") or {}
    high=order.get("high",HIGH)
    return bool(item.get("kind")=="unit" and order.get("dynamicTargets",True)
                and order["weights"].get(name,0)>0 and (card.get("model") or 0)>0
                and card.get("score",0)>=high and item.get("score",0)>=high
                and not card.get("reviewOnly") and not card.get("reason")
                and not card.get("excluded") and not item.get("reviewOnly")
                and fit.get("bodies",0)>=2 and fit.get("value",0)>=70
                and fit.get("gain") and any(x>0 for x in fit["gain"].values())
                and not fit.get("requiresSwap") and not fit.get("waiting"))


def refine(reader,frame,obs):
    """只复读未识别的干员名，已核实的格子和空格不动。"""
    from stronghold.live.live_vision import OPERATORS, crop, norm, normalized

    store=obs.get("store") or []
    if len(store) not in (4,5,6):
        return
    for i,item in enumerate(store):
        if item.get("name") or item.get("kind")!="operator":
            continue
        x={4:430,5:299,6:168}[len(store)]+76+131*i
        good=[]
        for dx,y,x2,y2 in ((-7,671,96,699),(-7,670,96,700),(-8,671,100,698),(5,672,85,698)):
            label,score=reader.line(crop(frame,x+dx,y,x+x2,y2))
            name=OPERATORS.get(norm(label))
            if name and score>=.80:
                good.append((name,score))
        if norm(item.get("raw",""))=="w" and not good:
            small=normalized(frame)
            # 单字母需要缩小留白，两个裁剪都与原始字符一致才采信。
            retry=[reader.line(crop(small,x+dx,y,x+x2,698)) for dx,y,x2 in ((5,672,85),(5,671,86))]
            if all(norm(label)=="w" and score>=.80 for label,score in retry):
                good=[("W",score) for label,score in retry]
        if good and len(set(n for n,_ in good))==1:
            name=good[0][0]
            if len(good)>=2 or (name=="W" and norm(item.get("raw",""))=="w"):
                item.update(name=name,score=max(s for _,s in good),reread=True)
                issue=f"商店第 {i+1} 格未确认"
                obs["issues"]=[v for v in obs.get("issues",[]) if v!=issue]


class RollSession:
    def __init__(self,reader,click,foreground,directory):
        self.reader=reader
        self.action=click
        self.foreground=foreground
        self.folder=Path(directory).resolve()/"计划"
        self.folder.mkdir(parents=True,exist_ok=True)
        self.events=self.folder.parent/"rolls.jsonl"

    @cached_property
    def vision(self):
        # 纯决策、回放和模拟操作无需加载本机图像依赖。
        from stronghold.live.live_vision import Vision
        return Vision(self.reader)

    def click(self,frame,x,y):
        if not self.foreground():
            raise ValueError("游戏不在前台")
        self.action(frame,x,y)

    def scan(self):
        t=time.perf_counter()
        frame=self.reader.capture()
        o=self.vision.scan(frame,shop_only=True)
        refine(self.reader,frame,o)
        o["ms"]=round((time.perf_counter()-t)*1000,1)
        return frame,o

    def log(self,**d):
        with self.events.open("a",encoding="utf8") as f:
            print(json.dumps(dict(id=self.key,time=time.time(),**d),ensure_ascii=False),file=f)

    def price(self,frame,d,count):
        from stronghold.live.live_vision import crop, normalized, numeric

        if d["op"]=="roll":
            title,conf=self.reader.line(crop(frame,1082,496,1123,523))
            if title.strip()!="刷新" or conf<.8:
                return None
            return numeric(self.reader.line(crop(frame,1077,478,1096,496)),0,1,.75)
        x=center(count,d["slot"])
        value=numeric(self.reader.line(crop(frame,x+24,554,x+50,578)),0,9,.55)
        if value is None:
            # 圆圈数字容易连同边框一起识别，缩小框后交叉核对原图和标准尺寸。
            fallback=[numeric(self.reader.line(crop(f,x+29,555,x+48,576)),0,9,.90)
                      for f in (frame,normalized(frame))]
            if fallback[0]==fallback[1]:
                value=fallback[0]
        return value

    def freeze_state(self,frame):
        from stronghold.live.live_vision import crop, norm

        label,conf=self.reader.line(crop(frame,954,496,1004,522))
        if conf<.88:
            return None
        label=norm(label)
        if label=="冻结":
            return False
        return True if label in ("解冻","取消冻结","已冻结","解除冻结") else None

    def freeze(self,first,frame,obs,item):
        # 冻结为开关。前两帧都显示「冻结」时只点一次，读不准不重试。
        flags=[self.freeze_state(f) for f in (first,frame)]
        if flags==[True,True]:
            return dict(item,verified=True,why="本店已经冻结")
        if flags!=[False,False]:
            return dict(item,op="review",verified=False,why="冻结开关未确认，未点击")
        self.click(frame,955,508)
        time.sleep(.34)
        checked=[]
        for _ in range(2):
            view,post=self.scan()
            ok=(post.get("screen")=="shop" and self.freeze_state(view) is True
                and names(post.get("store",[]))==names(obs["store"])
                and all(post.get(k)==obs.get(k) for k in ("round","level","life","coins","actualDifficulty","remaining")))
            checked.append(ok)
        self.log(freeze=item["name"],verified=all(checked),checks=checked)
        if all(checked):
            return dict(item,verified=True)
        return dict(item,op="review",verified=False,why="已点冻结，未确认锁定状态，禁止重试")

    def run(self,state,order):
        # 普通买入经余额与售空复核后才更新阵容，装备、合成和不确定状态结束批次。
        started=time.perf_counter()
        p=prepare(state,order)
        order=p["orders"]
        self.key=f"R{p['round']:02d}_"+str(time.time_ns())
        (self.folder/(self.key+".json")).write_text(
            json.dumps(dict(state=state,plan=p),ensure_ascii=False,indent=1),encoding="utf8")
        n=0
        purchased=[]
        updates=[]
        previous=None
        sold_slots=set()
        receipts_ok=True
        t=started
        while True:
            first,a=self.scan()
            frame,b=self.scan()
            d=confirmed(p,a,b,n)
            if previous is not None and d.get("why") in ("两帧不一致","二次核对不一致"):
                # 刷新动画可能跨过第一帧。只补读，不补点。新的一对画面仍须独立通过全部检查。
                self.log(n=n,transient=[a,b],elapsed=round(time.perf_counter()-t,3))
                time.sleep(.16)
                first,a=self.scan()
                frame,b=self.scan()
                d=confirmed(p,a,b,n)
            cards=names(b.get("store") or [])
            if cards==previous:
                d=dict(op="review",why="刷新后未确认新牌")
            if d["op"]=="buy" and d["name"] in purchased:
                # 已售槽在同一店必须保持售空。刷新后由双帧和上一店比对确认新店。
                if not (receipts_ok and len(updates)==len(purchased)
                        and all(cards[i]=="-" for i in sold_slots)
                        and len(purchased)<order.get("maxBuys",1)
                        and p["coins"]-d["cost"]>=order.get("reserve",0)
                        and repeat_ready(p,d)):
                    d=dict(d,op="review",why="本批次已买同名干员，需核对回执、可用站位和重复叠层收益")
            if d["op"] in ("buy","roll"):
                prices=[self.price(f,d,len(cards)) for f in (first,frame)]
                if prices!=[d["cost"]]*2:
                    d=dict(d,op="review",why="费用未核实 "+str(prices))
            self.log(n=n,first=a,obs=b,decision=d,elapsed=round(time.perf_counter()-t,3))
            report=dict(r=b.get("round"),c=b.get("coins"),refresh=n,risk=p['combat']['verdict'],free=p['free'],
                        updates=updates,pending=p["pending"],
                        shop=[x+":"+str(p["table"][x]["score"]) if x in p["table"] else x for x in cards])
            if a.get("coinSlots")==b.get("coinSlots") and a.get("coins")==b.get("coins"):
                values=amounts(b) if "coinSlots" in b else p.get("coinAmounts")
                wallet=budget(b.get("coins"),values,order.get("reserve",0))
                if wallet:
                    report["coinBudget"]=wallet
            if d.get("possibleBundle"):
                report["possibleBundle"]=d["possibleBundle"]
            # 只附当前店面的用途，完整分解留在本地。禁买项只提示，不能私自恢复权重。
            roles={x:p["table"][x]["lineup"]["role"] for x in cards
                   if p["table"].get(x,{}).get("lineup",{}).get("role")}
            if roles:
                report["roles"]=roles
            if p.get("disabledTargets"):
                report["disabledTargets"]=p["disabledTargets"]
            if "agilityWarning" in p["combat"]:
                report["agilityWarning"]=p["combat"]["agilityWarning"]
            if p["vision"]["message"]:
                report["vision"]=p["vision"]["message"]
            if d["op"]=="freeze":
                d=self.freeze(first,frame,b,d)
                report.update(frozen=d["verified"],lockTarget=d["name"])
            if p.get("recruitGear"):
                report["recruitGear"]=[brief_offer(item) for item in p["recruitGear"]]
            if d.get("recruit"):
                report["recruit"]=brief_offer(d["recruit"])
            if d.get("salePlan"):
                report["salePlan"]=d["salePlan"]
            if d.get("hireTrade"):
                report["hireTrade"]=d["hireTrade"]
            if d.get("yanInvestor"):
                report["yanInvestor"]=d["yanInvestor"]
            if d.get("pendingHire"):
                report["pendingHire"]=d["pendingHire"]
            if d["op"]=="roll":
                self.click(frame,1096,508)
                n+=1
                previous=cards
                sold_slots.clear()
                if d["cost"]:
                    p["coins"]-=d["cost"]
                else:
                    p["free"]-=1
                time.sleep(.78)
                continue
            if d["op"]=="buy":
                x=center(len(cards),d["slot"])
                self.click(frame,x,610)
                time.sleep(.2)
                self.click(self.reader.capture(),x,675)
                time.sleep(.89)
                _,post=self.scan()
                sold=names(post.get("store") or [])
                if (post.get("screen")=="shop" and post.get("coins")==p["coins"] and
                        len(sold)==len(cards) and sold[d["slot"]-1]=="-" and not d["merge"]):
                    # 售空可能比扣款先显示，只再读一次余额。
                    self.log(delayedReceipt=post,elapsed=round(time.perf_counter()-t,3))
                    time.sleep(.32)
                    _,post=self.scan()
                    sold=names(post.get("store") or [])
                ok=(post.get("screen")=="shop" and post.get("coins")==p["coins"]-d["cost"]
                    and len(sold)==len(cards) and sold[d["slot"]-1]=="-"
                    and all(post.get(k)==b.get(k) for k in ("round","level","life","actualDifficulty")))
                self.log(bought=d["name"],post=post,verified=ok,elapsed=round(time.perf_counter()-t,3))
                report.update(attempted=d["name"],verified=ok,c=post.get("coins"))
                report.pop("coinBudget",None)
                if ok and post.get("coinSlots"):
                    report["coinBudget"]=budget(post["coins"],amounts(post),order.get("reserve",0))
                if not ok:
                    d=dict(d,op="review",why="购买后状态待核对，禁止自动重试")
                else:
                    purchased.append(d["name"])
                    if d["kind"]=="unit" and not d["merge"]:
                        start=time.perf_counter()
                        old=p
                        state,p=replan_purchase(state,old,d,post)
                        sold_slots.add(d["slot"]-1)
                        expected=cards.copy()
                        expected[d["slot"]-1]="-"
                        receipts_ok=bool(receipts_ok and sold==expected and p["coins"]==post["coins"]
                                         and post.get("remaining")==b.get("remaining"))
                        diff=changes(old,p)
                        timing=round(1000*(time.perf_counter()-start),1)
                        updates.append(dict(bought=d["name"],ms=timing,changed=diff[:4]))
                        self.log(updated=p,after=purchased,scoreChanges=diff,rerankMs=timing)
                        report.update(pending=p["pending"],shop=[x+":"+str(p["table"][x]["score"])
                                      if x in p["table"] else x for x in sold])
                        if p.get("pendingFreeze"):
                            previous=None
                            continue
                        if len(purchased)<order.get("maxBuys",1) and post["coins"]>order.get("reserve",0):
                            previous=None
                            continue
                        if freeze_target(p,post,n,ending=True):
                            p["lockOnly"]=True
                            previous=None
                            continue
            if (d["op"] in ("stop","freeze") or (d["op"]=="buy" and d["kind"]=="unit"
                    and not d["merge"] and (p["coins"]<=order.get("reserve",0) or order.get("lastShop")))):
                from stronghold.strategy.end_turn import closing
                latest=post if d["op"]=="buy" else b
                report["formation"]=closing(dict(state,coins=p["coins"],free=p["free"],
                    store=latest.get("store"),frozen=report.get("frozen",latest.get("frozen")),
                    autoFreeze=order.get("autoFreeze",True) and order["weights"].get("塞雷娅")!=0,
                    confirmedSurplus=order.get("risk")=="宽裕" or state.get("confirmedSurplus") is True,
                    postMoveVerified=False))
                self.log(formation=report["formation"])
            return dict(report,purchases=purchased,op=d["op"],target=d.get("name"),why=d.get("why",""),
                        ms=round(1000*(time.perf_counter()-t)))
