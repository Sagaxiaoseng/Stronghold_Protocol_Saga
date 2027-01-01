"""准备指令有独立的回执期限。观战本身始终只读。"""
import json
import time

from stronghold.live.watch import _battle, _transition
from stronghold.live.terrain_guard import preflight


def _key(pilot, frame, obs, r):
    """重试需要相同的休整状态、前排占格和商店，不接受单独一张按钮截图。"""
    from stronghold.live.live_vision import Vision, markers, marker_layout, normalized, norm, skill_lit
    from stronghold.live.placement import marker, in_detail
    from stronghold.core.board import Board
    from stronghold.market.roll_policy import names

    if (obs.get("round")!=r or not obs.get("actualDifficulty") or not obs.get("life")
            or obs.get("screen") not in ("shop","shopClosed") or obs.get("coins")!=0):
        return
    v=Vision(pilot.reader)
    img=normalized(frame)
    if in_detail(img) or v.decision_overlay(img):
        return
    title,score=v.text(frame,(1027,78,1130,107))
    if score<.9 or norm(title)!="准备就绪":
        return
    cards=names(obs.get("store") or [])
    profile=pilot.map_profile
    if not profile.get("map"):
        raise ValueError("请先登记本局地图，再核验准备前的占格")
    board=Board(profile["map"],profile.get("closed",()),profile.get("opened",()))
    if obs["screen"]=="shop":
        points=markers(img,marker_layout(profile))
        field=sorted(tuple(item["pos"]) for _,_,where,item in points if where=="board")
        bench=sorted(item["slot"] for _,_,where,item in points if where=="bench")
    else:
        field=sorted(p for p,t in board.grid.items() if t not in "#_X" and marker(img,board,p))
        bench=[i for i in range(1,11) if marker(img,board,i)]
    if not field:
        return
    return (obs["actualDifficulty"],r,obs["life"],obs["screen"],obs["coins"],obs.get("level"),
            obs.get("remaining"),cards,field,bench,skill_lit(img),obs.get("coinSlots"))


def _same_rest(pilot, frame, obs, r):
    sig=_key(pilot,frame,obs,r)
    if sig is None or obs.get("issues"):
        return
    if obs["screen"]=="shop":
        from stronghold.market.roll_policy import names
        cards=names(obs.get("store") or [])
        if not cards or "?" in cards or not obs.get("level"):
            return
    return sig


def _submit(pilot, r, reviewed, data):
    # 两个读数加最终战前检查。变更场景后不使用旧坐标，手动复核也不代点余款弹窗。
    pilot.before_input()
    frame=pilot.reader.capture()
    preflight(pilot,frame,r if reviewed else None)
    base=None
    for _ in range(4):
        frame,obs=pilot.shop.scan()
        if obs.get("round")!=r and obs.get("round") is not None:
            return "review","当前回合与准备指令不一致"
        if obs.get("coins",0):
            return "funds","仍有资金，先处理购买和最后一店"
        now=_key(pilot,frame,obs,r)
        if now is not None and now==base:
            break
        base=now
        time.sleep(.16)
    else:
        return "review","未核实连续两帧同回合零余额备战，未点击"
    retry_key=_same_rest(pilot,frame,obs,r)
    for attempt in range(2):
        pilot.before_input()
        preflight(pilot,frame,r if reviewed else None)
        if not pilot.foreground():
            return "review","失去游戏前台，不发送准备"
        pilot.click(frame,1073,94)
        data["clicks"]+=1
        start=time.monotonic()
        streak=0
        old=None
        # 容许网络延迟和淡出动画。出现任何无法证实的变化后一律不重发。
        can_retry=retry_key is not None and not attempt
        # 隐秘核心有额外过场。错过五秒窗口后仅延长只读检查，绝不延长重发窗口。
        deadline = 8 if r == 15 else 5
        while time.monotonic()-start<deadline:
            time.sleep(.35)
            if not pilot.foreground():
                return "review","失去游戏前台，停止准备核验"
            frame,obs=pilot.shop.scan()
            data["scans"]+=1
            if _battle(pilot.reader,frame,obs,r):
                return "battle","开战已确认"
            candidate=_transition(pilot,frame,obs,r)
            if candidate:
                can_retry=False
                if old==candidate["screen"]:
                    data["transition"]=candidate
                    return old,candidate.get("why","已到达下一界面")
                old=candidate["screen"]
                continue
            old=None
            key=_same_rest(pilot,frame,obs,r)
            # 淡出时占格和按钮可能先后消失。继续只读核验，永不补点。
            if key is None or key!=base:
                can_retry=False
                streak=0
            else:
                streak+=1
            if time.monotonic()-start>=5:
                can_retry=False
            if streak>=3 and time.monotonic()-start>=3:
                if not can_retry:
                    if attempt:
                        return "review","仍停留在原回合，禁止再次补点"
                    continue
                # 上一张读数到实际输入间再过一帧，杜绝刚切进战斗后的点击。
                frame,obs=pilot.shop.scan()
                data["scans"]+=1
                if _battle(pilot.reader,frame,obs,r):
                    return "battle","开战已确认"
                if _same_rest(pilot,frame,obs,r)!=retry_key or not pilot.foreground():
                    return "review","补点前画面变更，取消补点"
                break
        else:
            data["watchPending"]=True
            return "review",f"{deadline} 秒内未确认战斗或原店，不进入长等待"
    return "review","准备回执不明"


def ready(pilot, r, *, reviewed=False):
    if type(r) is not int or not 1<=r<=15:
        raise ValueError("准备回合应为 1 至 15")
    start=time.monotonic()
    data=dict(round=r,clicks=0,scans=0,reviewed=reviewed)
    try:
        data["screen"],data["why"]=_submit(pilot,r,reviewed,data)
        return data
    finally:
        data.update(seconds=round(time.monotonic()-start,3),
                    recovered=data["clicks"]==2 and data.get("screen")=="battle")
        if getattr(pilot,"records",None) is not None:
            with (pilot.records/"ready.jsonl").open("a",encoding="utf8") as fp:
                print(json.dumps(dict(data,time=time.time()),ensure_ascii=False),file=fp)
