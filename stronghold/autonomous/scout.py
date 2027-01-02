"""单人备战的可选 W 预览。只有本局明确开启 autoScout 才允许操作。"""
from copy import deepcopy
import time

from stronghold.autonomous.game_state import require, Conflict
from stronghold.core import planner
from stronghold.live.review_resume import clean, same_view


def apply_preview(state, names):
    """只加入可被本局波次解释的实见名称，不从敌人列表推测数量。"""
    from stronghold.combat.estimate import cases
    r=state["round"]
    require(isinstance(names,list) and all(isinstance(x,str) for x in names),"敌情回执错误")
    after=deepcopy(state)
    after["scouted"]="unresolved"
    if not names:
        return after
    try:
        ids=list(dict.fromkeys(planner.resolve(n,r) for n in names))
    except ValueError:
        return after
    if r>=14:
        leads={planner.BOSS_BY_KEY[k] for k in ids if k in planner.BOSS_BY_KEY
               and planner.BOSS[planner.BOSS_BY_KEY[k]]["round"]==r}
        require(len(leads)<=1, "预览中有多个可能的首领")
        if leads:
            key=next(iter(leads))
            require(planner.from_state(after).leaders.get(r,key)==key, "预览与已知首领矛盾")
            after["hidden" if r==15 else "boss"]=key
    candidate=dict(after,seen={**after.get("seen",{}),str(r):ids})
    try:
        if not next(iter(cases(candidate,planner.from_state(candidate))),None):
            return after
    except ValueError:
        return after
    candidate["scouted"]="confirmed"
    return candidate


def available(frame):
    from stronghold.live.live_vision import crop
    import numpy as np
    b,g,r=crop(frame,794,11,852,45).astype(np.int16).transpose(2,0,1)
    return .07 < np.mean((r>135)&(g>110)&(r-b>55)) < .43


def _shop_visible(vision,frame,state):
    """预览切换期间的空读不能当作漏点。始终可见本轮休整和原商店才可复核。"""
    from stronghold.live.live_vision import normalized
    from stronghold.live.placement import read_label
    img=normalized(frame)
    header=vision.header(frame)
    return (all(header.get(k)==state[k] for k in ("actualDifficulty","round","life"))
            and read_label(vision.reader,img,(1027,78,1130,107))=="准备就绪"
            and read_label(vision.reader,img,(1051,664,1094,692))=="收起"
            and not vision.decision_overlay(img))


def _wait_preview(pilot,vision,state,guard):
    """返回双帧预览。仅在全程停在休整页时返回 None，任何切换迹象均禁止补点。"""
    last=None
    unchanged=True
    for delay in (.71,.16,.22,.26,.35,.44,.52,.68):
        time.sleep(delay)
        guard()
        frame=pilot.reader.capture()
        if not available(frame):
            last=None
            unchanged=False
            continue
        try:
            shift=vision.preview_offset(frame)
        except ValueError:
            last=None
            unchanged=unchanged and _shop_visible(vision,frame,state)
            continue
        unchanged=False
        header=vision.header(frame)
        require(all(header[k]==state[k] for k in ("actualDifficulty","round","life")),"预览页回合或生命不符")
        try:
            sample=(shift,vision.read_preview(frame)["seen"])
        except ValueError:
            sample=(shift,[])
        if last==sample:
            return frame,sample
        last=sample
    require(unchanged,"未连续确认 W 面板，未重复切换")
    return None


def observe_preview(pilot,state,reference):
    """直接点击前复核同一店，确认面板再收起。失败时绝不盲按第二下。"""
    from stronghold.live.live_vision import Vision
    from stronghold.live.review_resume import geometry
    from stronghold.live.trade_receipt import slots
    vision=Vision(pilot.reader)
    r=state["round"]
    def guard():
        pilot.before_input()
        require(not (pilot.work/"solo"/"PAUSE").exists() and not (pilot.work/"plan.json").exists(),
                "预览途中已要求暂停或接管")
    def shop():
        guard()
        frame,obs=pilot.shop.scan()
        obs=dict(obs,frozen=pilot.shop.freeze_state(frame))
        if not clean(obs) or not same_view(reference,obs):
            return frame,False
        return frame,geometry(frame,state)==slots(state)
    frame,ok=shop()
    require(ok,"预览前商店、整备栏或回合已变化")
    if not available(frame):
        return dict(verified=True,seen=[],round=r,note="未定位 W，保留原预测")
    guard()
    pilot.click(frame,823,28)
    result=_wait_preview(pilot,vision,state,guard)
    retried=result is None
    if retried:
        # R5 纯漏点。额外核实两次卡面、钱、冻结状态、场上和整备区后才重开一次。
        for delay in (.18,.21):
            time.sleep(delay)
            frame,ok=shop()
            require(ok and available(frame) and _shop_visible(vision,frame,state),
                    "原商店或预览入口变化，取消补点")
        guard()
        pilot.click(frame,823,28)
        result=_wait_preview(pilot,vision,state,guard)
        require(result is not None,"补点一次仍未打开预览，已停止")
    frame,sample=result
    guard()
    pilot.click(frame,823,28)
    for attempt in range(2):
        last=ever=False
        for delay in (.69,.12,.22,.32,.4,.5,.64):
            time.sleep(delay)
            _,ok=shop()
            if last and ok:
                note="双帧可见敌人名称，不含数量" if sample[1] else "未确认敌人名称"
                return dict(verified=True,seen=sample[1],round=r,openRetried=retried,
                            note=("确认仍在原店，补开一次预览。" if retried else "")+note)
            ever=ever or ok
            last=ok
        if attempt or ever or not sample[1]:
            break
        # 网络延迟时第一次收起可能丢失。只有全程未见原店，且原预览的标题、敌人、回合均在，
        # 才允许再按一次。任一帧处在过渡中都不能补按，否则会把已经关闭的面板重新打开。
        for delay in (.18,.21):
            time.sleep(delay)
            guard()
            frame=pilot.reader.capture()
            if not unchanged_panel(vision,frame,state,sample):
                raise Conflict("预览未稳定保留，取消收起补点")
        guard()
        pilot.click(frame,823,28)
    raise Conflict("预览收起后未确认原店，未继续购买")


def unchanged_panel(vision,frame,state,sample):
    if not sample[1] or not available(frame):
        return False
    try:
        header=vision.header(frame)
        return (all(header.get(k)==state[k] for k in ("actualDifficulty","round","life"))
                and vision.preview_offset(frame)==sample[0]
                and vision.read_preview(frame)["seen"]==sample[1])
    except (ValueError,KeyError):
        return False
