"""给已授权的前台 Maa 会话使用。无命令行入口，不发起提权。"""
import json
import re
import time
from functools import cached_property
from pathlib import Path

from stronghold.market.roll_policy import HIGH,names,_matched,_legacy_shop,prepare,replan_purchase,freeze_target
from stronghold.market.auto_purchase import resolve, after_sale
from stronghold.market.roll_targets import changes
from stronghold.market.recruit_gear import brief_offer
from stronghold.market.coin_budget import amounts,budget


def center(count,slot):
    if count not in (4,5,6) or not 1<=slot<=count:
        raise ValueError("槽位不合法")
    return 935-132*(count-slot)


def repeat_ready(plan, item):
    """重复买入须有实际排阵收益，或重算后仍有招募收益并可留低费对子。"""
    name=item["name"]
    order=plan["orders"]
    card=plan["table"].get(name,{})
    if item.get("retainHire"):
        h=item.get("hireTrade") or {}
        return bool(name in plan.get("pairCandidates",()) and h.get("pair") and h.get("hold")
                    and h.get("gain") and not item.get("merge") and not item.get("cycle")
                    and card.get("model")!=0 and not card.get("reason") and not card.get("reviewOnly"))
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
    """局部复读缺字和低分卡名。多个裁剪必须指向同一张卡，冲突一律不覆盖。"""
    from stronghold.live.live_vision import OPERATORS, EQUIPMENT, crop, norm, normalized

    store=obs.get("store") or []
    if len(store) not in (4,5,6):
        return
    for i,item in enumerate(store):
        prior=item.get("name")
        if (prior and item.get("score",0)>=.80) or item.get("kind") not in ("operator","equipment"):
            continue
        lookup=OPERATORS if item["kind"]=="operator" else EQUIPMENT
        expanded=(len(store)>4 and i==1 and store[0].get("kind")=="empty")
        x={4:430,5:299,6:168}[len(store)]+76+131*i
        good=[]
        for dx,y,x2,y2 in ((-7,671,96,699),(-7,670,96,700),(-8,671,100,698),(5,672,85,698),(0,674,87,695)):
            label,score=reader.line(crop(frame,x+dx,y,x+x2,y2))
            name=lookup.get(norm(label))
            if expanded and not name and norm(label) not in OPERATORS:
                name=EQUIPMENT.get(norm(label))
            if name and score>=.80:
                good.append((name,score))
        if item["kind"]=="operator" and norm(prior or item.get("raw",""))=="w" and len(good)<2:
            small=normalized(frame)
            # 单字母需要缩小留白，两个裁剪都与原始字符一致才采信。
            retry=[reader.line(crop(small,x+dx,y,x+x2,698)) for dx,y,x2 in ((5,672,85),(5,671,86))]
            if all(norm(label)=="w" and score>=.80 for label,score in retry):
                good.extend(("W",score) for label,score in retry)
        if (not prior and not good and item["kind"]=="operator" and norm(item.get("raw",""))=="青积"
                and "青积" not in OPERATORS and "青枳" in OPERATORS):
            # 冻结特效遮挡下延用已有的形近字规则，另取两个短框，任一分歧保留未知。
            small=normalized(frame)
            retry=[reader.line(crop(small,x+dx,y,x+56,695)) for dx,y in ((-1,671),(3,675))]
            if all(norm(label)=="青积" and score>=.90 for label,score in retry):
                good.extend((OPERATORS["青枳"],score) for label,score in retry)
        if (not good and not prior and obs.get("screen")=="shop" and item.get("slot")==i+1
                and item["kind"]=="operator" and item.get("score",0)>=.90):
            from stronghold.live.reward_vision import covered_shop_name
            verified=covered_shop_name(reader,frame,item,x,obs.get("level"))
            if verified:
                item.update(name=verified[0],score=verified[1],reread=True,bondVerified=True)
                issue=f"商店第 {i+1} 格未确认"
                obs["issues"]=[v for v in obs.get("issues",[]) if v!=issue]
        if good and len(set(n for n,_ in good))==1:
            name=good[0][0]
            if prior and (name!=prior or len(good)<2):
                continue
            if len(good)>=2 or (name=="W" and norm(item.get("raw",""))=="w"):
                if prior:
                    item["rawScore"]=item["score"]
                item.update(name=name,score=max(s for _,s in good),reread=True)
                if expanded and norm(name) in EQUIPMENT and norm(name) not in OPERATORS:
                    item["kind"]="equipment"
                issue=f"商店第 {i+1} 格未确认"
                obs["issues"]=[v for v in obs.get("issues",[]) if v!=issue]


def purchase_button(reader, frame, x):
    """只有目标槽实际弹出购买确认时才能发送第二击。"""
    from stronghold.live.live_vision import crop, norm
    title,confidence=reader.line(crop(frame,x-50,665,x+49,694))
    return confidence>=.90 and norm(title)=="确认购买"


def refresh_receipt(previous, observations, expected):
    """区分未收到点击、扣过钱但卡面相同、免费刷新，以及同店过渡帧。"""
    a,b=observations
    keys=("round","level","life","actualDifficulty","remaining")
    valid=all(o.get("screen")=="shop" and not o.get("issues")
              and all(o.get(k)==previous.get(k) for k in keys) for o in (a,b))
    before=names(previous["store"])
    cards=names(b.get("store") or [])
    if (not valid or len(cards)!=len(before) or "?" in cards or not any(c!="-" for c in cards)
            or cards!=names(a.get("store") or []) or a.get("coins")!=b.get("coins")):
        return "uncertain"
    if b.get("coins")==expected and before!=cards:
        return "verified"
    if previous["coins"]!=expected and cards==before:
        if b.get("coins")==previous["coins"]:
            return "unchanged"
        if b.get("coins")==expected:
            return "charged"
    return "uncertain"


def same_shop(before, obs, selected=None):
    """补点前的强校验。确认购买会覆盖目标卡名，仅允许这一格出现已知的确认字样。"""
    keys=("round","life","actualDifficulty","remaining","level","coins")
    if (obs.get("screen")!="shop" or any(type(obs.get(k)) is not int or
            obs[k]!=before.get(k) for k in keys) or obs.get("coinSlots")!=before.get("coinSlots")
            or obs.get("protocolSkill") in ("lit","blocked")):
        return False
    cards=obs.get("store") or []
    original=before.get("store") or []
    if len(cards) not in (4,5,6) or len(cards)!=len(original):
        return False
    if selected is None:
        if obs.get("issues"):
            return False
    elif not 1<=selected<=len(cards) or any(
            e!=f"商店第 {selected} 格未确认" for e in obs.get("issues",())):
        return False
    for idx,(new,old) in enumerate(zip(cards,original),1):
        if (not isinstance(new,dict) or not isinstance(old,dict) or new.get("slot")!=idx
                or old.get("slot")!=idx or new.get("kind")!=old.get("kind")):
            return False
        if selected==idx:
            if ((new.get("raw") or "").strip()!="确认购买" or new.get("score",0)<.90
                    or new.get("name") or new["kind"]!="operator"):
                return False
        elif new.get("kind")!="empty" and (not new.get("name") or new.get("score",0)<.80
                or new["name"]!=old.get("name")):
            return False
    return True


def _same_target(previous, target):
    """下一步只可买下原槽干员，或执行原先唯一预演过的剩余筹资步骤。"""
    expected=previous["spaceSale"].get("remainingSales",[])
    sale=target.get("spaceSale")
    actual=[sale["uid"],*sale.get("remainingSales",[])] if sale else []
    upgrade=bool(previous.get("promotion") and previous["spaceSale"].get("recheckSolo"))
    if upgrade:
        if not target.get("merge") or not target.get("promotion"):
            return False
        # 腾位改变 room/after，不得改变合成对象、在场人数或奖励档位。
        if any(previous["promotion"].get(k)!=target["promotion"].get(k) for k in ("ids","field","tier")):
            return False
    return (target["op"]=="buy" and not target.get("cycle") and bool(target.get("merge"))==upgrade
            and all(target.get(k)==previous[k] for k in ("name","slot","cost","kind"))
            and actual==expected)


def _dry_key(state):
    return (state["round"],state["level"],state.get("hires"),
            tuple(sorted((u["name"],bool(u.get("elite"))) for u in state["roster"])))


def free_badge(reader, frame):
    """付费刷新小框只会读到 FREE 的 EE。要求两个完整裁区同数，不能见到绿色就当免费。"""
    from stronghold.live.live_vision import crop, norm
    counts=[]
    for box in ((1052,478,1117,496),(1050,477,1119,496),(1048,476,1122,497)):
        label,score=reader.line(crop(frame,*box))
        match=re.fullmatch(r"free[x×]([1-9][0-9]?)",norm(label))
        if not match or score<.92:
            continue
        n=int(match[1])
        if counts and n!=counts[0]:
            return None
        counts.append(n)
    return counts[0] if len(counts)>=2 else None


class RollSession:
    def __init__(self,reader,click,foreground,directory,*,confirm_purchase=None):
        self.reader=reader
        self.action=click
        self.foreground=foreground
        self.confirm_purchase=confirm_purchase
        self.folder=Path(directory).resolve()/"计划"
        self.folder.mkdir(parents=True,exist_ok=True)
        self.events=self.folder.parent/"rolls.jsonl"
        self.dry_key=None
        self.dry_rolls=0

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

    def reward_screen(self,frame,obs):
        from stronghold.live.reward_vision import reward_state,refine_reward
        screen=reward_state(frame)
        if screen=="reward":
            refine_reward(self.reader,frame,obs)
        return screen

    def selected_target(self,frame,name):
        return self.confirm_purchase is not None and self.vision.detail_name(frame)==name

    def log(self,**d):
        with self.events.open("a",encoding="utf8") as f:
            print(json.dumps(dict(id=self.key,time=time.time(),**d),ensure_ascii=False),file=f)

    def refresh_quote(self,frame):
        """返回 (单次扣款，当前免费次数)。无法确认时不允许按 1 金盲刷。"""
        from stronghold.live.live_vision import crop, numeric
        title,conf=self.reader.line(crop(frame,1082,496,1123,523))
        if title.strip()!="刷新" or conf<.8:
            title,conf=self.reader.line(crop(frame,1086,498,1127,520))
            if title.strip()!="刷新" or conf<.88:
                return None,None
        cost=numeric(self.reader.line(crop(frame,1077,478,1096,496)),0,1,.75)
        if cost==1:
            return 1,0
        free=free_badge(self.reader,frame)
        if free:
            return 0,free
        return (0,1) if cost==0 else (None,None)

    def price(self,frame,d,count):
        from stronghold.live.live_vision import crop, normalized, numeric

        if d["op"]=="roll":
            return self.refresh_quote(frame)[0]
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

    def select_purchase(self,x):
        for delay in (.20,.18,.30):
            time.sleep(delay)
            frame=self.reader.capture()
            if self.confirm_purchase is None or self.confirm_purchase(self.reader,frame,x):
                return frame
        return None

    def retry_ready(self,state,item,original,observed,*,selected=False):
        """只有原店、所有过渡帧、最终两帧完全一致才允许补点，任何扣款痕迹都否决。"""
        from stronghold.live.trade_receipt import open_slots,slots
        free_roll=(item.get("op")=="roll" and item.get("cost")==0 and state.get("free",0)>0)
        if (not self.confirm_purchase or len(observed)<2 or len(original)!=2
                or item.get("merge") or (item.get("cost",0)<=0 and not free_roll) or not self.foreground()):
            return False
        if item["op"]=="buy" and item.get("kind")!="unit":
            return False
        before=original[-1][1]
        target=item.get("slot") if selected else None
        if selected and (not target or item["op"]!="buy"):
            return False
        try:
            expected=slots(state)
            for checked,slot in ((original,None),(observed,target)):
                for frame,obs in checked:
                    # 免费刷新不扣钱。原店、每个过渡画面都必须仍显示同一个正数免费次数。
                    if free_roll and self.refresh_quote(frame)!=(0,state["free"]):
                        return False
                    if (not same_shop(before,obs,slot) or open_slots(frame,before["round"])!=expected
                            or (obs["frozen"] if "frozen" in obs else self.freeze_state(frame)) is not False):
                        return False
            if item["op"]=="buy" and before["store"][item["slot"]-1]["name"]!=item["name"]:
                return False
            for frame,_ in observed[-2:]:
                if self.price(frame,item,len(before["store"]))!=item["cost"]:
                    return False
                if selected and (not self.confirm_purchase(self.reader,frame,center(len(before["store"]),target))
                        or self.vision.detail_name(frame)!=item["name"]):
                    return False
        except (KeyError,ValueError):
            return False
        # 单人休整一般无倒计时，显式给出剩余时间时需覆盖补点和完整回执。
        now=time.perf_counter()
        left=state.get("remainingSeconds")
        enough=(state.get("mode")=="个人20" if left is None else
                left-(now-self.batch_started)>=(7 if item.get("cycle") else 3))
        return enough and now-self.action_started<6 and self.foreground()

    def retry_input(self,op,frame,x,y):
        """仅在首次点击确未改变商店时使用。补点仍经同一个前台、Maa 会话和画面变化检查。"""
        self.log(recovery=op,stage="retry",x=x,y=y)
        self.click(frame,x,y)

    def retry_result(self,op,verified):
        self.log(recovery=op,stage="receipt",verified=verified)
        self.recoveries.append(dict(action=op,verified=verified))

    def freeze(self,first,frame,obs,item,*,settle=False):
        # 冻结为开关。前两帧都显示「冻结」时只点一次，读不准不重试。
        flags=[self.freeze_state(f) for f in (first,frame)]
        if flags==[True,True]:
            return dict(item,verified=True,why="本店已经冻结")
        if flags!=[False,False]:
            return dict(item,op="review",verified=False,why="冻结开关未确认，未点击")
        self.click(frame,955,508)
        time.sleep(.34)
        checked=[]
        for i in range(4 if settle else 2):
            if i>=2:
                time.sleep(.20)
            view,post=self.scan()
            same=(post.get("screen")=="shop" and not post.get("issues")
                and names(post.get("store") or [])==names(obs["store"])
                and all(post.get(k)==obs.get(k) for k in ("round","level","life","coins","actualDifficulty","remaining")))
            checked.append(self.freeze_state(view) if same else None)
            if checked[-2:]==[True,True]:
                break
        ok=checked[-2:]==[True,True]
        self.log(freeze=item["name"],verified=ok,checks=checked)
        if ok:
            return dict(item,verified=True)
        return dict(item,op="review",verified=False,why="已点冻结，未确认锁定状态，禁止重试")

    def reference_frames(self,state,reference,frames,*,recover):
        """一笔操作的最终核验只能使用新采集的两帧。多读不等于允许多点。"""
        from stronghold.live.review_resume import clean,same_view,geometry
        from stronghold.live.trade_receipt import slots
        from stronghold.autonomous.recovery import stable_pair
        history=[]
        def mismatch(reason, views):
            if not getattr(self,"key",None):
                return
            keys=("screen","round","actualDifficulty","life","coins","level","remaining","protocolSkill",
                  "frozen","coinSlots","issues")
            def snapshot(v):
                return dict({k:v.get(k) for k in keys}, cards=[(c.get("name"),c.get("kind"),c.get("score"))
                            for c in (v.get("store") or []) if isinstance(c,dict)])
            self.log(referenceMismatch=reason,attempt=attempt,expected=snapshot(reference),
                     observed=[snapshot(v) for v in views])
        for attempt in range(3 if recover else 1):
            if attempt:
                if (not self.foreground() or (self.folder.parent/"solo"/"PAUSE").exists()
                        or (self.folder.parent/"plan.json").exists()):
                    return
                time.sleep(.16)
                frames=[self.scan(),self.scan()]
                for frame,v in frames:
                    v["frozen"]=self.freeze_state(frame)
            a,b=(x[1] for x in frames)
            if (any(v.get("screen")!="shop" or v.get("protocolSkill") or v.get("frozen") is True
                    or any(v.get(k) not in (None,reference.get(k)) for k in ("actualDifficulty","round","life"))
                    for v in (a,b))):
                mismatch("界面、指令或回合变化",(a,b))
                return
            if clean(a) and clean(b) and same_view(a,b) and not same_view(reference,b):
                # 新店、实际余额或其他状态已变化，不能把先前认可的动作挪到这里执行。
                mismatch("两帧确认新店，取消原动作",(a,b))
                return
            try:
                actual=[geometry(f,state) for f,v in frames]
                if any(seen!=slots(state) for seen in actual):
                    history.clear()
                    mismatch(f"整备槽变化 {list(map(sorted,actual))}",(a,b))
                    continue
                if all(clean(v) and same_view(reference,v) for _,v in frames):
                    if attempt:
                        self.log(referenceRecovered=attempt)
                    return frames
                history.extend((a,b))
                solved=stable_pair(history,expected=reference["coins"]) if recover else None
                if solved:
                    pair,evidence=solved
                    # 只补强当前两帧的同名低分，不能把上一轮图片当作本次的价格/坐标签收。
                    if (pair[1] is b and all(same_view(reference,v) for v in (a,b,*pair))
                            and all(clean(v) for v in pair) and not a.get("issues")
                            and any(c.get("confirmedBy")=="sameShop3" for c in pair[0]["store"])):
                        self.log(referenceRecovered=attempt,evidence=evidence)
                        return [(f,v) for (f,_),v in zip(frames,pair)]
                mismatch("双帧店面或置信度不符",(a,b))
            except ValueError as exc:
                history.clear()
                mismatch(str(exc),(a,b))

    def confirmed_roll(self,state,before,frames,expected):
        """已见扣款和新店后只读。卡名、占位或币槽未稳定时不把半张店面写进断点。"""
        from stronghold.autonomous.recovery import stable_pair
        from stronghold.live.review_resume import geometry,clean
        from stronghold.live.trade_receipt import slots
        history=[]
        for attempt in range(3):
            if attempt:
                if (not self.foreground() or (self.folder.parent/"solo"/"PAUSE").exists()
                        or (self.folder.parent/"plan.json").exists()):
                    return
                time.sleep(.16)
                frames=[self.scan(),self.scan()]
                for picture,view in frames:
                    view["frozen"]=self.freeze_state(picture)
            for picture,view in frames:
                if (view.get("screen")!="shop" or view.get("protocolSkill") or view.get("frozen") is True
                        or any(view.get(k)!=before[k] for k in ("actualDifficulty","round","life","level","remaining"))):
                    return
                try:
                    if geometry(picture,state)!=slots(state):
                        history.clear()
                        continue
                except ValueError:
                    history.clear()
                    continue
                history.append(view)
            if not history or history[-1] is not frames[-1][1]:
                continue
            solved=stable_pair(history,expected=expected)
            if solved:
                pair,evidence=solved
                if not all(clean(v) for v in pair) or refresh_receipt(before,pair,expected)!="verified":
                    return
                if attempt or evidence:
                    self.log(rollRecovered=attempt,evidence=evidence)
                return pair[-1]

    def run(self,state,order,*,reference=None,single=None):
        # 每笔必须有扣款与售空回执。三连和装备只有能唯一还原状态时才续跑。
        started=time.perf_counter()
        self.batch_started=started
        self.recoveries=[]
        self.latest=None
        self.review=None
        if order.get("batch"):
            from stronghold.market.batch import batch_order
            order=batch_order(state,order)
        p=prepare(state,order)
        if single is not None:
            if not order.get("batch") or reference is None or self.confirm_purchase is None:
                raise ValueError("自主单步需要已核实的商店和购买确认识别")
            p["soldUid"]=single.max_uid
        # 同一轮重发批次不能清空空刷记录。外部购牌、合成、升级后才开启新一段。
        dry_key=_dry_key(state)
        if self.dry_key!=dry_key:
            self.dry_key=dry_key
            self.dry_rolls=0
        order=p["orders"]
        batch=order.get("batch",False)
        verify_refresh=batch or self.confirm_purchase is not None
        if batch:
            from stronghold.live.batch_resume import rebuild,can_track_gear
            from stronghold.live.trade_receipt import slots,open_slots,new_slot,sell_fresh,sell_existing
            from stronghold.live.trade_receipt import awaiting_debit,paid_but_unclear,reread_paid,uncertain_balance
            slots(state)
        self.key=f"R{p['round']:02d}_"+str(time.time_ns())
        (self.folder/(self.key+".json")).write_text(
            json.dumps(dict(state=state,plan=p),ensure_ascii=False,indent=1),encoding="utf8")
        n=0
        purchased=[]
        space_sales=[]
        pending_buy=None
        updates=[]
        cycled=[]
        previous=None
        previous_view=None
        previous_frames=None
        receipts=[]
        paid_rolls=0
        sold_slots=set()
        receipts_ok=True
        t=started
        while True:
            p["paidRolls"]=paid_rolls
            # 仅预估本次待核对的扣款。动画重读和补点不会增加计数。
            p["dryRolls"]=self.dry_rolls+int(previous_view is not None and previous_view["coins"]>p["coins"])
            first,a=self.scan()
            frame,b=self.scan()
            seen=[(first,a),(frame,b)]
            if batch:
                a["frozen"],b["frozen"]=self.freeze_state(first),self.freeze_state(frame)
            if reference is not None:
                checked=self.reference_frames(state,reference,seen,recover=single is not None)
                if not checked:
                    return dict(op="review",verified=False,why="重新评分后商店或占格已变，未执行")
                (first,a),(frame,b)=checked
                reference=None
            d=_matched(p,a,b,n)
            if previous is not None and (d.get("why") in ("两帧不一致","二次核对不一致")
                    or verify_refresh and (names(b.get("store") or [])==previous or
                                   b.get("coins")!=p["coins"] or a.get("issues") or b.get("issues"))):
                # 刷新动画可能跨过第一帧。保留过渡读数，稍后只在从未扣款、从未切店时允许补点。
                self.log(n=n,transient=[a,b],elapsed=round(time.perf_counter()-t,3))
                time.sleep(.16)
                first,a=self.scan()
                frame,b=self.scan()
                seen.extend([(first,a),(frame,b)])
                if batch:
                    a["frozen"],b["frozen"]=self.freeze_state(first),self.freeze_state(frame)
                d=_matched(p,a,b,n)
            cards=names(b.get("store") or [])
            if verify_refresh and previous_view is not None:
                status=refresh_receipt(previous_view,(a,b),p["coins"])
                if status in ("uncertain","unchanged"):
                    time.sleep(.28)
                    first,a=self.scan()
                    frame,b=self.scan()
                    seen.extend([(first,a),(frame,b)])
                    if batch:
                        a["frozen"],b["frozen"]=self.freeze_state(first),self.freeze_state(frame)
                    status=refresh_receipt(previous_view,(a,b),p["coins"])
                    free_retry=(status=="uncertain" and single is not None and
                                previous_view["coins"]==p["coins"] and state.get("free",0)==p["free"]+1)
                    if ((status=="unchanged" or free_retry) and self.retry_ready(
                            state,dict(op="roll",cost=0 if free_retry else 1),previous_frames,seen)):
                        self.retry_input("roll",frame,1096,508)
                        for delay in (.52,.32):
                            time.sleep(delay)
                            first,a=self.scan()
                            frame,b=self.scan()
                            if batch:
                                a["frozen"],b["frozen"]=self.freeze_state(first),self.freeze_state(frame)
                            status=refresh_receipt(previous_view,(a,b),p["coins"])
                            if status in ("verified","charged"):
                                break
                        self.retry_result("roll",status=="verified")
                    cards=names(b.get("store") or [])
                    d=_matched(p,a,b,n)
                if status=="verified" and single is not None:
                    final=self.confirmed_roll(state,previous_view,[(first,a),(frame,b)],p["coins"])
                    if final is None:
                        status="uncertain"
                    else:
                        b=final
                self.log(n=n,refreshReceipt=status,before=previous_view["coins"],
                         expected=p["coins"],observed=b.get("coins"))
                receipts.append(status)
                previous_view=None
                if status=="verified":
                    self.dry_rolls=p["dryRolls"]
                    if single is not None:
                        # 已经核对实际扣款和新店。回到统一决策层重算，不在这里继续刷新。
                        self.latest=self.final_snapshot(dict(state,coins=b["coins"],free=p["free"],
                            store=b["store"],frozen=b.get("frozen"),coinSlots=b.get("coinSlots",[])),started)
                        return dict(op="roll",verified=True,refresh=n,verifiedRefresh=1)
                if status!="verified":
                    why={"unchanged":"余额和商品均未变化，疑似刷新漏点",
                         "charged":"已扣款但商品未变化","uncertain":"刷新后状态不明确"}[status]
                    d=dict(op="review",why=why+"，请复核，停止补点")
            elif cards==previous:
                d=dict(op="review",why="刷新后未确认新牌")
            elif previous_view is not None:
                if b.get("coins")==p["coins"]:
                    self.dry_rolls=p["dryRolls"]
                previous_view=None
            selected = single is not None and pending_buy is None and previous is None
            rescore = bool(single is not None and pending_buy and pending_buy["spaceSale"].get("recheckSolo"))
            if selected:
                # reference 已在输入前核过两帧和实名占位。这里仍需检查本次标价、时限和成交回执。
                d=single.verify(p,a,b)
                if d["op"] not in ("roll","buy","freeze"):
                    return dict(op="review",why="自主决策已变化，未提交",verified=False)
            elif rescore:
                d=single.after_space(p,a,b)
            if batch and (d["op"] in ("roll","buy","freeze") or d.get("compareBuy") or d.get("salePlan")):
                if b.get("frozen") is not False:
                    d=dict(op="review",why="已锁店或无法确认冻结状态")
                elif any(open_slots(f,p["round"])!=slots(state) for f in (first,frame)):
                    # 只重读，不用未知槽位猜姓名。必须在同一商店连续两帧恢复整份名单。
                    expected=slots(state)
                    time.sleep(.18)
                    retry_views=[self.scan(),self.scan()]
                    actual=[open_slots(f,p["round"]) for f,_ in retry_views]
                    recovered=all(occ==expected and same_shop(b,v) and self.freeze_state(f) is False
                                  for (f,v),occ in zip(retry_views,actual))
                    self.log(benchExpected=sorted(expected),benchSeen=[sorted(v) for v in actual],
                             benchRecovered=recovered)
                    if recovered and single is None:
                        (first,a),(frame,b)=retry_views
                        a["frozen"]=b["frozen"]=False
                        d=_matched(p,a,b,n)
                    else:
                        d=dict(op="review",why=f"整备区与名单不符，预期{sorted(expected)}，实见{sorted(actual[-1])}")
                if (d["op"]!="review" or d.get("compareBuy") or d.get("salePlan")) and any(not isinstance(card,dict) or (card.get("kind")!="empty" and card.get("score",0)<.80)
                         for o in (a,b) for card in o["store"]):
                    d=dict(op="review",why="卡名置信度不足")
            if d["op"]=="roll":
                prices=[self.price(f,d,len(cards)) for f in (first,frame)]
                if (d["cost"]==1 and prices==[0,0] and p.get("rebate") and receipts and receipts[-1]=="verified"):
                    p["free"]=1
                    d=dict(d,cost=0)
                    self.log(freeRefresh=True,n=n)
                elif prices!=[d["cost"]]*2:
                    d=dict(d,op="review",why="费用未核实 "+str(prices))
            if not selected and not rescore:
                d=resolve(p,_legacy_shop(b),n,d)
            if pending_buy:
                if cards!=pending_buy["store"] or not _same_target(pending_buy,d):
                    d=dict(op="review",why="腾位后原店或目标变化，停止执行，禁止再次卖牌")
                pending_buy=None
            if batch and d["op"]=="buy" and d.get("merge") and not d.get("promotion"):
                d=dict(d,op="review",why="三连前核对奖励、投资人和剩余位置")
            if d["op"]=="buy" and d.get("promotion") and (
                    self.confirm_purchase is None or any(self.reward_screen(f,o)!="shop" for f,o in ((first,a),(frame,b)))):
                d=dict(op="review",why="三连前未确认普通商店或购买校验不可用")
            if batch and d["op"] in ("roll","buy","freeze"):
                needed=10 if d.get("spaceSale") or d.get("promotion") else 7 if d.get("cycle") else 3
                if "remainingSeconds" in state and state["remainingSeconds"]-(time.perf_counter()-started)<needed:
                    d=dict(op="review",why="剩余时间不足以完成操作和回执核验")
            if d["op"]=="buy" and d["name"] in purchased:
                # 已售槽在同一店必须保持售空。刷新后由双帧和上一店比对确认新店。
                if not (receipts_ok and len(updates)==len(purchased)
                        and all(cards[i]=="-" for i in sold_slots)
                        and len(purchased)<order.get("maxBuys",1)
                        and p["coins"]-d["cost"]>=order.get("reserve",0)
                        and (repeat_ready(p,d) or (d.get("cycle") and d["name"] in cycled))):
                    d=dict(d,op="review",why="本批次已买同名干员，需核对回执、可用站位和重复叠层收益")
            if d["op"]=="buy":
                prices=[self.price(f,d,len(cards)) for f in (first,frame)]
                if prices!=[d["cost"]]*2:
                    d=dict(d,op="review",why="费用未核实 "+str(prices))
            if d["op"]=="buy" and d.get("spaceSale"):
                sale=d["spaceSale"]
                try:
                    # 先在内存里移除旧牌，只有同一商品在新阵容下仍能自动买入才真的出售。
                    projected,updated=after_sale(p,sale,b["store"])
                    future=dict(b,coins=projected["coins"])
                    if sale.get("recheckSolo"):
                        if single is None:
                            raise ValueError("腾位计划缺少自主预演")
                        target=single.after_space(updated,future,dict(future))
                    else:
                        target=resolve(updated,future,n,_matched(updated,future,future,n))
                    if not _same_target(d,target):
                        raise ValueError("试算腾位后不再优先买入原目标")
                    if target.get("spaceSale"):
                        funded,final=after_sale(updated,target["spaceSale"],b["store"])
                        ready=dict(b,coins=funded["coins"])
                        end=resolve(final,ready,n,_matched(final,ready,ready,n))
                        if not _same_target(target,end):
                            raise ValueError("整组筹资后原目标已非优先，未出售")
                    required=17 if target.get("spaceSale") else 10
                    if "remainingSeconds" in state and state["remainingSeconds"]-(time.perf_counter()-started)<required:
                        raise ValueError("腾位及购牌核验时间不足")
                    receipt=sell_existing(self,dict(state,coins=p["coins"]),d,frame,b)
                    if receipt.get("coins")!=projected["coins"] or names(receipt["store"])!=cards:
                        raise ValueError("腾位回执或余额不符")
                except ValueError as exc:
                    self.log(spaceFailed=sale,why=str(exc))
                    d=dict(op="review",why=f"{exc}，核对槽位，不重试出售")
                else:
                    state,p=projected,updated
                    self.dry_key=_dry_key(state)
                    space_sales.append(sale)
                    pending_buy=dict(d,store=cards)
                    self.log(checkpoint=state,spaceSale=sale,after=purchased)
                    previous=None
                    continue
            self.log(n=n,first=a,obs=b,decision=d,elapsed=round(time.perf_counter()-t,3))
            if (single is None and batch and d["op"]=="review" and receipts_ok and not pending_buy
                    and all(x=="verified" for x in receipts) and not d.get("spaceSale")
                    and not d.get("salePlan") and not d.get("promotion") and self.confirm_purchase is not None):
                from stronghold.live.review_resume import checkpoint,clean,same_view
                if (clean(a,skill=True) and clean(b,skill=True) and same_view(a,b)
                        and all(b[k]==p[k] for k in ("round","life","level","actualDifficulty","coins"))
                        and b["remaining"]==p["maxBoard"]-p["occupied"]):
                    ticket=checkpoint(self.key,self.final_snapshot(state,started),p,b,n,len(purchased))
                    if ticket:
                        from stronghold.live.review_resume import geometry
                        try:
                            if all(geometry(f,state)==slots(state) for f in (first,frame)):
                                self.review=ticket
                        except ValueError as exc:
                            self.log(resumeBlocked=str(exc))
            report=dict(r=b.get("round"),c=b.get("coins"),refresh=n,risk=p['combat']['verdict'],free=p['free'],cycled=cycled,
                        updates=updates,pending=p["pending"],
                        shop=[x+":"+str(p["table"][x]["score"]) if x in p["table"] else x for x in cards])
            report["hires"]=state.get("hires")
            if space_sales:
                report["spaceSales"]=space_sales
            if d.get("economyCheck"):
                report["economyCheck"]=d["economyCheck"]
            if p.get("hireProgress"):
                report["hireProgress"]=p["hireProgress"]
            if self.recoveries:
                report["recoveries"]=self.recoveries
            if verify_refresh:
                report.update(refreshReceipts=receipts,verifiedRefresh=receipts.count("verified"))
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
                conflict=[n for n in p["disabledTargets"] if n in cards]
                if conflict:
                    report["weightWarning"]="本店有主线或低费重复牌被零权重禁买，本批不抓："+ "、".join(conflict)
            if "agilityWarning" in p["combat"]:
                report["agilityWarning"]=p["combat"]["agilityWarning"]
            if p["vision"]["message"]:
                report["vision"]=p["vision"]["message"]
            if d["op"]=="freeze":
                d=self.freeze(first,frame,b,d,settle=batch)
                report.update(frozen=True if d["verified"] else None if batch else False,
                              verified=d["verified"],lockTarget=d["name"])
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
                self.action_started=time.perf_counter()
                self.click(frame,1096,508)
                n+=1
                previous=cards
                previous_view=b
                previous_frames=((first,a),(frame,b))
                sold_slots.clear()
                if d["cost"]:
                    paid_rolls+=1
                    p["coins"]-=d["cost"]
                else:
                    p["free"]-=1
                time.sleep(.34 if batch else .78)
                continue
            if d["op"]=="buy":
                x=center(len(cards),d["slot"])
                self.action_started=time.perf_counter()
                original=((first,a),(frame,b))
                retry=None
                self.click(frame,x,610)
                selection=self.select_purchase(x)
                if selection is None and self.confirm_purchase is not None:
                    check=[self.scan(),self.scan()]
                    if self.retry_ready(state,d,original,check,selected=True):
                        # 确认按钮迟到，仍只发首次确认。
                        selection=check[-1][0]
                    elif self.retry_ready(state,d,original,check):
                        retry="select"
                        self.retry_input(retry,check[-1][0],x,610)
                        time.sleep(.36)
                        pending=[self.scan(),self.scan()]
                        if self.retry_ready(state,d,original,pending,selected=True):
                            selection=pending[-1][0]
                if selection is None:
                    if retry:
                        self.retry_result(retry,False)
                        report["recoveries"]=self.recoveries
                    self.log(selectionFailed=d["name"],slot=d["slot"])
                    return dict(report,purchases=purchased,op="review",verified=False,target=d["name"],
                                why="未读到目标槽的确认购买按钮，已停止，未发送第二次点击")
                if d.get("promotion") and not self.selected_target(selection,d["name"]):
                    return dict(report,purchases=purchased,op="review",verified=False,
                                why="三连购买详情与目标不符，未确认")
                self.click(selection,x,675)
                if d.get("promotion"):
                    from stronghold.live.promotion_receipt import collect
                    result=collect(self,p,d,cards,state,report,purchased)
                    choice=result.pop("awaitChoice",None)
                    if choice and batch and d["promotion"]["field"]<=1:
                        from stronghold.live.review_resume import checkpoint
                        self.review=checkpoint(self.key,self.final_snapshot(state,started),p,b,n,len(purchased)+1)
                        if self.review:
                            self.review.reward=dict(choice,card=d)
                        from stronghold.live.hire_log import tally
                        result["recruits"]=tally(self.folder.parent,p["round"],bought=d["name"])
                    if not result.get("verified") or not batch:
                        return result
                    from stronghold.live.hire_log import tally
                    post=result.pop("post")
                    reward=dict(name=result["reward"]["name"],slot=result["rewardSlot"],
                                before=result.pop("beforeReward"))
                    if result.get("mergeProof"):
                        reward["mergeProof"]=result["mergeProof"]
                    result["recruits"]=tally(self.folder.parent,p["round"],bought=d["name"],reward=reward["name"])
                    resumed=rebuild(state,p,d,post,reward=reward,standalone=single is not None)
                    if not resumed:
                        return result
                    state,p=resumed
                    purchased.append(d["name"])
                    sold_slots.add(d["slot"]-1)
                    updates.append(dict(bought=d["name"],reward=reward["name"]))
                    self.log(checkpoint=state,after=list(purchased),reward=reward["name"],
                             mergeProof=reward.get("mergeProof"))
                    self.log(updated=p,after=list(purchased),resumed="promotion")
                    self.dry_key=_dry_key(state)
                    if single is not None:
                        self.latest=self.final_snapshot(state,started)
                        return dict(result,op="buy",hires=state["hires"],rewardName=reward["name"])
                    previous=None
                    if len(purchased)<order["maxBuys"] and p["coins"]>order.get("reserve",0):
                        continue
                    if freeze_target(p,post,n,ending=True):
                        p["lockOnly"]=True
                        continue
                    self.latest=self.final_snapshot(state,started)
                    return dict(result,hires=state["hires"],reread=False,why="三连及奖励已核实，达到本批预算或张数上限")
                time.sleep(.58 if batch else .89)
                receipt,post=self.scan()
                sold=names(post.get("store") or [])
                if batch and (paid_but_unclear(b,post,d) or awaiting_debit(b,post,d) or uncertain_balance(b,post,d)):
                    self.log(delayedReceipt=post,elapsed=round(time.perf_counter()-t,3))
                    receipt,post=reread_paid(self,state,b,d,receipt,post)
                    sold=names(post.get("store") or [])
                elif ((post.get("screen")=="shop" and post.get("coins")==p["coins"] and
                        len(sold)==len(cards) and sold[d["slot"]-1]=="-" and not d["merge"])
                        or verify_refresh and (sold==cards or post.get("issues") or post.get("screen")!="shop")):
                    # 售空可能比扣款先显示。只有原槽仍在等确认且余额、价格、详情名都没变才补确认。
                    initial=(receipt,post)
                    self.log(delayedReceipt=post,elapsed=round(time.perf_counter()-t,3))
                    time.sleep(.32)
                    receipt,post=self.scan()
                    if not retry and self.retry_ready(state,d,original,[initial,(receipt,post)],selected=True):
                        retry="confirm"
                        self.retry_input(retry,receipt,x,675)
                        time.sleep(.72)
                        receipt,post=self.scan()
                        if post.get("issues") or post.get("coins")==p["coins"]:
                            time.sleep(.32)
                            receipt,post=self.scan()
                    if batch and (paid_but_unclear(b,post,d) or awaiting_debit(b,post,d) or uncertain_balance(b,post,d)):
                        receipt,post=reread_paid(self,state,b,d,receipt,post)
                    sold=names(post.get("store") or [])
                ok=(post.get("screen")=="shop" and post.get("coins")==p["coins"]-d["cost"]
                    and len(sold)==len(cards) and sold[d["slot"]-1]=="-"
                    and all(post.get(k)==b.get(k) for k in ("round","level","life","actualDifficulty")))
                slot=None
                expected=cards.copy()
                expected[d["slot"]-1]="-"
                if batch or retry:
                    from stronghold.live.trade_receipt import slots,open_slots,new_slot
                    ok=bool(ok and sold==expected and not post.get("issues")
                            and post.get("remaining")==b.get("remaining"))
                    if ok and d["kind"]=="unit":
                        try:
                            slot=new_slot(slots(state),open_slots(receipt,p["round"]))
                        except ValueError:
                            ok=False
                if retry:
                    self.retry_result(retry,ok)
                    report["recoveries"]=self.recoveries
                self.log(bought=d["name"],kind=d["kind"],round=p["round"],post=post,
                         verified=ok,slot=slot,elapsed=round(time.perf_counter()-t,3))
                report.update(attempted=d["name"],verified=ok,c=post.get("coins"))
                report.pop("coinBudget",None)
                if ok and post.get("coinSlots"):
                    report["coinBudget"]=budget(post["coins"],amounts(post),order.get("reserve",0))
                if not ok:
                    self.latest=None
                    d=dict(d,op="review",why="购买后状态待核对，禁止自动重试")
                else:
                    self.dry_rolls=0
                    purchased.append(d["name"])
                    if batch and can_track_gear(state,p,d):
                        # 已经扣款，不重发。双帧必须同店、无新弹窗、所有干员位不变。
                        frame2,second=self.scan()
                        if (not same_shop(post,second) or any(self.freeze_state(f) is not False
                                or open_slots(f,p["round"])!=slots(state) for f in (receipt,frame2))):
                            return dict(report,purchases=purchased,op="review",verified=False,
                                        why="装备已扣款，商店或整备区待核对，不重买")
                        state,p=rebuild(state,p,d,second)
                        sold_slots.add(d["slot"]-1)
                        updates.append(dict(bought=d["name"],inventory=state["inventory"]))
                        self.log(checkpoint=state,after=list(purchased))
                        self.log(updated=p,after=list(purchased),resumed="gear")
                        self.dry_key=_dry_key(state)
                        if single is not None:
                            self.latest=self.final_snapshot(state,started)
                            return dict(report,purchases=purchased,op="buy",target=d["name"])
                        previous=None
                        if len(purchased)<order["maxBuys"] and p["coins"]>order.get("reserve",0):
                            continue
                        if freeze_target(p,second,n,ending=True):
                            p["lockOnly"]=True
                            continue
                        self.latest=self.final_snapshot(state,started)
                        return dict(report,purchases=purchased,op="buy",target=d["name"],why="装备入库，批次结束")
                    if d["kind"]=="unit":
                        from stronghold.live.hire_log import tally
                        report["recruits"]=tally(self.folder.parent,p["round"],bought=d["name"])
                        report.pop("hireProgress",None)
                        if type(state.get("hires")) is int:
                            report["hires"]=state["hires"]+1
                    if d["kind"]=="unit" and not d["merge"]:
                        start=time.perf_counter()
                        old=p
                        if d.get("cycle"):
                            self.latest=None
                            try:
                                post=sell_fresh(self,dict(state,coins=p["coins"]),d,slot,receipt,post)
                            except ValueError as exc:
                                self.log(saleFailed=d["name"],why=str(exc))
                                return dict(report,purchases=purchased,op="review",verified=False,
                                            why=f"{exc}。核对余额和刚买的{d['name']}，不重试")
                            cycled.append(d["name"])
                            report["c"]=post["coins"]
                        state,p=replan_purchase(state,old,d,post,slot=slot,cycled=bool(d.get("cycle")))
                        self.dry_key=_dry_key(state)
                        if p.get("hireProgress"):
                            report["hireProgress"]=p["hireProgress"]
                        sold_slots.add(d["slot"]-1)
                        receipts_ok=bool(receipts_ok and sold==expected and p["coins"]==post["coins"]
                                         and post.get("remaining")==b.get("remaining"))
                        if not receipts_ok:
                            return dict(report,purchases=purchased,op="review",verified=False,
                                        why="其他槽位或部署余量发生变化，禁止继续操作")
                        if batch:
                            # 即使下一步停在复核，也可还原本批次已经成交的卡与层数。
                            self.log(checkpoint=state,after=purchased,cycled=cycled)
                        diff=changes(old,p)
                        timing=round(1000*(time.perf_counter()-start),1)
                        updates.append(dict(bought=d["name"],ms=timing,changed=diff[:4]))
                        self.log(updated=p,after=purchased,scoreChanges=diff,rerankMs=timing)
                        report.update(pending=p["pending"],shop=[x+":"+str(p["table"][x]["score"])
                                      if x in p["table"] else x for x in sold])
                        if single is not None:
                            self.latest=self.final_snapshot(state,started)
                            return dict(report,purchases=purchased,op="buy",target=d["name"],
                                        pendingFreeze=p.get("pendingFreeze"))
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
            if single is None and (d["op"] in ("stop","freeze") or (d["op"]=="buy" and d["kind"]=="unit"
                    and not d["merge"] and (p["coins"]<=order.get("reserve",0) or order.get("lastShop")))):
                from stronghold.strategy.end_turn import closing
                latest=post if d["op"]=="buy" else b
                report["formation"]=closing(dict(state,coins=p["coins"],free=p["free"],
                    store=latest.get("store"),frozen=report.get("frozen",latest.get("frozen")),
                    autoFreeze=order.get("autoFreeze",True) and order["weights"].get("塞雷娅")!=0,
                    confirmedSurplus=order.get("risk")=="宽裕" or state.get("confirmedSurplus") is True,
                    postMoveVerified=False))
                self.log(formation=report["formation"])
            if (batch and d["op"] in ("buy","stop","freeze") and report.get("verified",True)
                    and (d["op"]!="buy" or d["kind"]=="unit")):
                snapshot=post if d["op"]=="buy" else b
                self.latest=self.final_snapshot(dict(state,coins=p["coins"],free=p["free"],store=snapshot.get("store"),
                                 frozen=report.get("frozen",snapshot.get("frozen",False))),started)
            return dict(report,purchases=purchased,op=d["op"],target=d.get("name"),why=d.get("why",""),
                        ms=round(1000*(time.perf_counter()-t)))

    @staticmethod
    def final_snapshot(state,started):
        if "remainingSeconds" not in state:
            return dict(state)
        return dict(state,remainingSeconds=max(0,int(state["remainingSeconds"]-(time.perf_counter()-started))))
