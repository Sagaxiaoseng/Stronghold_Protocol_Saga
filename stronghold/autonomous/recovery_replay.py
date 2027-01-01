"""从旧版 Pilot 留档提取补读证据。禁止从下一次操作或后续商店倒推当前卡面。"""
from copy import deepcopy
from pathlib import Path
import re
from types import SimpleNamespace

from stronghold.autonomous.game_state import Conflict,require
from stronghold.autonomous.recovery import consensus
from stronghold.live.review_resume import clean,same_view


def _decode(path):
    import numpy as np
    from stronghold.live._cv import cv2
    image=cv2.imdecode(np.frombuffer(path.read_bytes(),dtype=np.uint8),cv2.IMREAD_COLOR)
    require(image is not None,"截图无法解码")
    return image


def _image(root,row):
    require(re.fullmatch(r"\d{6}_\d+",row[1]),"无效截图名")
    return _decode(root/"记录"/(row[1]+".jpg"))


def _aliases(a,b):
    from stronghold.live.live_vision import shop_operator_alias
    changed=[]
    for x,y in zip(a.get("store",[]),b.get("store",[])):
        if (x.get("kind")==y.get("kind")=="operator" and not x.get("name") and not y.get("name")
                and x.get("slot")==y.get("slot")):
            name=shop_operator_alias(x.get("raw",""),x.get("score",0),y.get("raw",""),y.get("score",0))
            if name:
                for obs,c in ((a,x),(b,y)):
                    c["name"]=name
                    issue=f"商店第 {c['slot']} 格未确认"
                    obs["issues"]=[t for t in obs.get("issues",[]) if t!=issue]
                changed.append(f"两次同名，对照唯一干员形态确认{name}")
    return changed


def _matches(scene,other):
    from stronghold.market.roll_policy import names
    return (all(scene.get(k)==other.get(k) for k in ("round","level","life","actualDifficulty","remaining"))
            and names(scene["store"])==names(other["store"]))


def _uncharged(prev,frames,view,cash):
    """还原旧日志把待确认扣款提前记账的情况。必须覆盖原店、过渡帧和最后一张独立留图。"""
    from stronghold.live.roll_runner import refresh_receipt
    if not prev or prev["decision"].get("op")!="roll" or prev["decision"].get("cost")!=1:
        return False
    a,b=prev["first"],prev["obs"]
    if not (clean(a) and clean(b) and same_view(a,b) and b["coins"]==cash+1 and len(frames)>=4):
        return False
    if (view.get("refreshPrice")!=1 or not clean(view) or not same_view(b,view)
            or refresh_receipt(b,frames[-2:],cash)!="unchanged"):
        return False
    for f in frames:
        if (f.get("issues") or not same_view(b,f)
                or any(c.get("kind")!="empty" and c.get("score",0)<.73 for c in f["store"])):
            return False
    return True


class Archive:
    def __init__(self,root,reader):
        from stronghold.autonomous.replay import _lines
        self.root=Path(root).resolve()
        self.reader=reader
        self.ends=list(_lines(self.root/"记录"/"end.jsonl"))
        self.events={}
        self.restored={}
        for event in _lines(self.root/"rolls.jsonl"):
            self.events.setdefault(event["id"],[]).append(event)

    def _terminal(self,event):
        """只许使用同一条 auto 命令的停止留图。后面的 scan、人工点击或隔轮截图均不参与。"""
        group=self.events[event["id"]]
        stamp=event["time"]
        require(group[-1].get("time")==stamp and event["decision"]["op"]=="review",
                "没有停在该店的同批次截图")
        return self._end(group),group

    def _end(self,group):
        stamp=group[-1]["time"]
        j=next((i for i,row in enumerate(self.ends) if row[0]>=stamp),None)
        require(j is not None,"没有同批次结束记录")
        row=self.ends[j]
        require(len(row)>=6 and row[2]=="auto" and row[3]=="ready" and row[5] is True
                and 0<=row[0]-stamp<=.8 and (j==0 or self.ends[j-1][0]<group[0]["time"]),
                "留图不属于同一条停止命令")
        return j

    def _read(self,frame):
        from stronghold.live.live_vision import Vision,crop,numeric,normalized
        from stronghold.live.roll_runner import refine,RollSession
        reader=self.reader
        v=Vision(reader).scan(frame,shop_only=True)
        refine(reader,frame,v)
        require(v.get("screen")=="shop","末帧没有普通商店")
        probe=SimpleNamespace(reader=reader)
        v["frozen"]=RollSession.freeze_state(probe,frame)
        v["refreshPrice"]=RollSession.price(probe,frame,dict(op="roll"),len(v.get("store") or []))
        small=normalized(frame)
        amounts=[numeric(reader.line(crop(small,*box)),min_score=.90)
                 for box in ((1074,554,1105,576),(1073,555,1103,575))]
        v["amountChecked"]=v.get("coins") is not None and amounts==[v["coins"]]*2
        return v

    def _geometry(self,s,img,v,index):
        from stronghold.live.review_resume import geometry,missing_summon
        from stronghold.live.live_vision import Vision
        from stronghold.live.trade_receipt import slots
        try:
            require(geometry(img,s)==slots(s),"整备槽与历史局面不符")
            return None
        except ValueError:
            candidate=missing_summon(img,s,v)
            require(candidate,"无法确认多余占格或重构体归属")
        # 老数据没有保存每次观察的像素。只允许同轮、更早的原图佐证场上角标，
        # 因为中间可能购牌，整备区始终以当前末帧和当前账本核对。
        for prior in reversed(self.ends[max(0,index-4):index]):
            if self.ends[index][0]-prior[0]>100:
                break
            image=_image(self.root,prior)
            old=Vision(self.reader).scan(image,shop_only=True)
            if any(old.get(k)!=s.get(k) for k in ("actualDifficulty","round","life","level")):
                continue
            if missing_summon(image,s,old,board_only=True)==candidate:
                require(geometry(img,dict(s,reconstructions=candidate))==slots(s),"多余占格仍未解释")
                return candidate,prior[1]
        raise Conflict("缺少同轮第二份重构体角标证据")

    def recover(self,game,event):
        from stronghold.autonomous.controller import choose
        from stronghold.autonomous.decision import shop_view
        trial=deepcopy(game)
        a,b=deepcopy(event["first"]),deepcopy(event["obs"])
        audit=dict(reasons=[],verified=False)
        notes=audit["reasons"]
        try:
            index,group=self._terminal(event)
            entry=self.ends[index]
            img=_image(self.root,entry)
            audit["image"]=entry[1]+".jpg"
            v=self._read(img)
            require(clean(v),"复读的最后画面仍有未确认项")
            notes.extend(_aliases(a,b))
            require(_matches(a,v) and _matches(b,v),"留图的回合、占用或店面与决策不符")
            summon=self._geometry(trial.data,img,v,index)
            if summon:
                trial.data["reconstructions"],audit["summonEvidence"]=summon
                notes.append("同轮两图确认 Mon3tr 范围内额外五阶角标，按重构体单列")
            prior=[q for q in group[:-1] if "decision" in q]
            prev=prior[-1] if prior else None
            mid=[q for q in group[:-1] if not prev or q["time"]>prev["time"]]
            transient=[f for q in mid for f in q.get("transient",[])]
            if (_uncharged(prev,[*transient,a,b],v,trial.data["coins"]) and
                    not any(k in q for q in mid for k in ("bought","checkpoint","spaceSale","refreshReceipt","retry"))):
                require(trial.turn["rolls"]>=1 and trial.turn["dry"]>=1,"无待核实刷新")
                trial.data["coins"]=v["coins"]
                trial.turn["rolls"]-=1
                trial.turn["dry"]-=1
                audit["uncharged"]=True
                notes.append("提前记账的刷新未扣款，退回一次空刷计数，实际补点仍需现场检查")
            (left,right),extra=consensus([a,b,v],expected=trial.data["coins"])
            notes.extend(extra or ["同一输入结束图与另一份商店观察吻合"])
            shop_view(trial.data,left,right)
            result=choose(trial,(left,right))
            require(result.action.get("category")!="recognition",result.action.get("why","商店复核失败"))
            audit.update(verified=True,observedCoins=v["coins"],shop=[c.get("name") for c in v["store"]])
            if not audit.get("uncharged"):
                self.restored[event["id"],event["time"]]=(left,right,audit["image"])
            return result,audit
        except (ValueError,KeyError,TypeError,IndexError,OSError) as exc:
            audit["why"]=str(exc)
            return None,audit

    def supplement(self,game,event,action,tail,following):
        """事后单独补验，不改原始回执、评分样本或下一次决策。"""
        from stronghold.autonomous.decision import shop_view
        from stronghold.autonomous.receipt_audit import _receipt
        from stronghold.live.review_resume import geometry
        from stronghold.live.roll_runner import same_shop,refresh_receipt
        from stronghold.live.trade_receipt import slots,new_slot,uncertain_balance
        g=deepcopy(game)
        g.data=shop_view(g.data,event["first"],event["obs"])
        op=action["op"]
        if op=="roll" and following:
            key=(event["id"],following["time"])
            require(key in self.restored and following["id"]==event["id"],"缺同一批新店证据")
            a,b,image=self.restored[key]
            require(refresh_receipt(event["obs"],(a,b),g.data["coins"]-action["cost"])=="verified",
                    "未验证刷新后的扣费与新店")
            g.issue(dict(action,revision=g.revision))
            receipt=_receipt(g,action,tail,dict(following,first=a,obs=b))
            g.commit(dict(receipt,op=op,revision=g.revision))
            return dict(image=image,committed=True,why="新店经独立复读，扣费、店面和免费次数通过状态校验")
        group=self.events[event["id"]]
        require(op in ("freeze","buy") and len(tail)==1 and group[-1]==tail[0]
                and group[-2]==event and not following,"缺少独立的交易结束图")
        row=self.ends[self._end(group)]
        img=_image(self.root,row)
        v=self._read(img)
        before=event["obs"]
        occupied=geometry(img,g.data)
        old=slots(g.data)
        last=tail[0]
        if op=="freeze":
            require(last.get("freeze")==action["name"] and last.get("checks",[])[-1:]==[True]
                    and v.get("frozen") is True and same_shop(before,v) and occupied==old,
                    "缺少冻结且原店不变的证据")
            note="原末次检查已锁，结束图显示解冻，商品、余额与占格均和原店一致"
        else:
            require(action.get("kind")=="unit" and not any(action.get(k) for k in
                    ("promotion","cycle","spaceSale")) and last.get("bought")==action["name"]
                    and uncertain_balance(before,last["post"],action),"非普通购买的金额缺字")
            expected=deepcopy(before)
            expected["coins"]-=action["cost"]
            i=action["slot"]
            require(expected["store"][i-1]["name"]==action["name"],"目标与原槽不符")
            expected["store"][i-1]=dict(kind="empty",slot=i)
            require(clean(v) and v.get("amountChecked") and same_shop(expected,v),"商店与扣款未确认")
            slot=new_slot(old,occupied)
            note=f"结束图余额 {v['coins']} 金，原槽售空，新增整备槽 {slot}，缺成交后的实名断点"
        return dict(image=row[1]+".jpg",committed=False,why=note)


def _project(frame,state):
    from stronghold.live.live_vision import markers,marker_layout,normalized
    from stronghold.live.identity import position
    from stronghold.live.placement import marker
    from stronghold.core.board import Board
    image=normalized(frame)
    opened={position(u):(x,y) for x,y,_,u in markers(image,marker_layout(state))}
    board=Board(state["map"],state.get("closed",()),state.get("opened",()))
    closed={}
    for p in (*board.grid,*range(1,11)):
        xy=marker(image,board,p)
        if xy:
            dx,dy=(27,48) if type(p) is int else (24,43)
            closed[p]=(xy[0]-dx,xy[1]-dy)
    opened_shop=len(opened)>len(closed)
    return image,opened if opened_shop else closed,opened_shop


def _tones(image,xy,scale):
    """模型中央暗部的亮度与暖色变化，只做画面对照，不能作为拖动授权。"""
    import numpy as np
    x,y=xy
    area=image[y+int(14*scale):y+int(47*scale),x+int(10*scale):x+int(37*scale)].astype(np.int16)
    require(area.size>0,"模型被裁切")
    b,g,r=area.transpose(2,0,1)
    return [round(float(np.percentile(ch,15)),2) for ch in (area.max(axis=2),(r+g)/2-b)]


def _compare(frame,state,name):
    """要求两项特征独立分组且组别相同，再与名单对照。不会用名单位置挑颜色。"""
    from stronghold.live.identity import position
    image,points,opened=_project(frame,state)
    rows=[u for u in state["roster"] if u["name"]==name]
    total=sum(u["elite"] for u in rows)
    require(0<total<len(rows),"同档位需依靠详情装备判定")
    locations={position(u) for u in rows}
    require(locations<=points.keys(),"缺少相关起点角标")
    measurements={p:_tones(image,points[p],(1 if opened else 1.17)*(1.1 if type(p) is int else 1))
                  for p in locations}
    assigned=[]
    for index,margin in enumerate((16,9)):
        order=sorted(locations,key=lambda p:measurements[p][index],reverse=True)
        delta=measurements[order[total-1]][index]-measurements[order[total]][index]
        require(delta>=margin,"亮度或色差不足，不能分组")
        assigned.append(set(order[:total]))
    require(assigned[0]==assigned[1],"两种视觉特征分组冲突")
    return dict(opened=opened, matches=assigned[0]=={position(u) for u in rows if u["elite"]},
                gold=sorted(map(str,assigned[0])), tones={str(k):v for k,v in measurements.items()},
                complete=set(points)=={position(u) for u in state["roster"]})


def check_copies(root,layouts):
    from stronghold.autonomous.replay import _lines
    from stronghold.live.local_turn import read
    if not layouts:
        return
    states=read(root/"逐轮阵容.json")
    stops=list(_lines(root/"记录"/"end.jsonl"))
    for row in layouts:
        r=row["round"]
        for name in row["action"].get("checkCopies",[]):
            item=dict(name=name,detailVerified=False,frames=[],consistent=False)
            row.setdefault("identity",[]).append(item)
            idx=next((i for i,a in enumerate(stops) if a[2] in (
                f"ready-reviewed {r} watch",f"fight {r}",f"watch {r}")),None)
            if idx is None or idx<2:
                item["why"]="缺少战前留图"
                continue
            try:
                require(stops[idx-2][1]!=stops[idx-1][1] and stops[idx-2][0]<stops[idx-1][0],
                        "战前留图重复，不能当作两帧")
                for stamp in stops[idx-2:idx]:
                    result=_compare(_image(root,stamp),states[str(r)],name)
                    item["frames"].append(dict(image=stamp[1]+".jpg",**result))
                item["consistent"]=all(f["matches"] for f in item["frames"])
            except (ValueError,KeyError,OSError,IndexError) as exc:
                item["why"]=str(exc)
