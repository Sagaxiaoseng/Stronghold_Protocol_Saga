"""本地单步评分与可恢复的对局记录。只读输入，不发出游戏指令。"""
import argparse
import json
import os
from pathlib import Path
import re
import statistics
import sys
from tempfile import NamedTemporaryFile
from time import perf_counter

from stronghold.core.board import RULES
from stronghold.core.planner import personal_difficulty
from stronghold.paths import LOCAL, LOCAL_HISTORY
from stronghold.demo import decide
from stronghold.market.coin_budget import amounts,budget
from stronghold.market.economy import evaluate
from stronghold.market.market_plan import compact
from stronghold.strategy.ratings import counts, activated


def pack(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(",",":"),allow_nan=False)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def atomic(path,data):
    # 先在同一目录写完新文件，进程意外退出时旧断点仍可读。
    path.parent.mkdir(exist_ok=True,parents=True)
    encoded=pack(data)
    with NamedTemporaryFile("w",encoding="utf-8",dir=path.parent,delete=False) as f:
        f.write(encoded)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name,path)


def session_path(name):
    if not re.fullmatch(r"[\w-]{1,64}",name):
        raise ValueError("局名只用汉字、字母、数字、下划线或短横线")
    current=LOCAL/"决策记录"/name
    archived=LOCAL_HISTORY/"决策记录"/name
    return archived if archived.is_dir() and not current.exists() else current


def thin(out):
    """模型只看要执行的一步与最多两项候选，其余信息在本地按需查。"""
    nxt=out["next"]
    op=nxt["op"]
    action={k:nxt[k] for k in ("op","name","slot","cost","target","level","orbs") if k in nxt}
    if nxt.get("yanInvestor"):
        action["why"]=nxt["yanInvestor"]["why"]
    if (nxt.get("recruit") or {}).get("investor"):
        action["why"]=nxt["recruit"]["why"]
    if out.get("fundPlan") or (not nxt.get("name") and op not in ("roll","upgrade")):
        action["why"]=nxt["text"][:56]
    if op in ("roll","upgrade"):
        routes=out.get("routes",[])
        if routes:
            lv=nxt.get("planLevel",nxt.get("level",routes[0]["level"]))
            route=next((r for r in routes if r["level"]==lv),routes[0])
            seek=nxt.get("seek") or out.get("openingPicks") or route["goals"]
            if lv==4:
                keep=[p for p in (out.get("courtyard"),out.get("foundation")) if p and p["preferFour"]]
                needs=[n for p in keep for n in p.get("needs",p.get("need",()))]
                seek=list(dict.fromkeys(needs)) or seek
            action["seek"]=seek[:2]
    offer=next((a for a in out.get("offers",[]) if a["name"]==nxt.get("name")
                and ("slot" not in nxt or a["slot"]==nxt["slot"])),None)
    if offer:
        action["score"]=out.get("fundPlan",{}).get("pickScore",offer["score"])
        if offer.get("hireTrade") and op=="check":
            action["hireTrade"]=offer["hireTrade"]
        for k in ("use","replace","target"):
            if offer.get(k):
                action[k]=offer[k]
    return action,offer


def small(s,out,issues=(),difficulty=None):
    info=dict(r=s["round"],hp=s["life"],lv=s["level"],gold=s["coins"])
    wallet=budget(s["coins"],amounts(s),s.get("upgradeReserve",0))
    if wallet:
        info["coinBudget"]=wallet
    if difficulty is not None:
        info["actual"]=difficulty
    if s.get("customInferred"):
        info["assumedCustom"]=s["custom"]
    if issues or not out or "next" not in out:
        return dict(info,review=list(issues)[:2] or ["缺少完整决策"],op="check")
    plan=out.get("routePlan") or {}
    line=(out.get("latePlan") or {}).get("line") or s.get("route")
    if (not line or line=="自动") and plan.get("picks"):
        line=plan["picks"][0]["name"]
    if line:
        info["line"]=line
    if out.get("courtPlan"):
        info["courtPlan"]=out["courtPlan"]
    ready=(out.get("latePlan") or {}).get("readyTransfer")
    if ready:
        info["readyTransfer"]={k:ready[k] for k in ("target","uid","bond","material","reason")}
    choice,offer=thin(out)
    info.update(risk=out["risk"],**choice)
    if (info["op"]=="upgrade" and type(info.get("cost")) is int
            and info.get("level")==s["level"]+1 and 0<=info["cost"]<=s["coins"]):
        info["command"]=f"upgrade {s['round']} {s['level']} {info['cost']}"
    ready=(out.get("fundPlan") or {}).get("bounty")
    if ready:
        info["r3Bounty"]={k:ready[k] for k in ("score","front","ready","tier") if k in ready}
    vision=out.get("vision",{})
    if vision.get("message"):
        info["vision"]=vision["message"]
    six=next((v for v in out.get("routes",[]) if v.get("sixPenalty")),None)
    if six:
        info["sixPenalty"]=six["sixPenalty"]
    if out.get("recruitGear"):
        info["recruitGear"]=out["recruitGear"]
    if out.get("salePlan"):
        info["salePlan"]=out["salePlan"]
    if out["next"].get("freezeAfter"):
        info["freezeAfter"]=out["next"]["freezeAfter"]
    if out["next"].get("pendingHire"):
        info["pendingHire"]=out["next"]["pendingHire"]
    if (offer or {}).get("recruit"):
        info["recruit"]=offer["recruit"]
    five=out.get("fivePlan")
    if five:
        info["support"]=five["support"]
        if five["ifMerged"]:
            inv=five["investors"]
            info["merge"]=dict(pairs=five["pairs"],need=inv["need"],orbs=inv["orbs"],
                               next=five.get("sequence") or five["seek"][:2])
    stacking=out.get("stackPlan",{})
    if stacking.get("core"):
        info["core"]=stacking["core"]
        info["aim"]=[[a["pos"],a["facing"],a["target"]] for a in stacking["aims"]]
    pair=(offer or {}).get("pairPlan") or stacking.get("archers")
    if pair:
        info["archers"]=pair
    if out.get("pivot"):
        info["pivot"]=out["pivot"]
    if (out.get("foundation") or {}).get("preferFour") or (out.get("fiveTiming") or {}).get("preferFour"):
        info["holdFour"]=True
        if (out.get("fiveTiming") or {}).get("seek")==["风絮"]:
            info["seekFour"]=["风絮"]
    via=(out.get("fiveTiming") or {}).get("yanFour")
    if via:
        info["yanFour"]={k:via[k] for k in ("pairs","visible","targets","complete","ifMerged","viaPair","direct")}
        if info.get("holdFour") and "seekFour" not in info:
            info["seekFour"]=via["pairs"]
    if out.get("windBudget"):
        info["windBudget"]=out["windBudget"]
    if (out.get("latePlan") or {}).get("currentCarry"):
        info["currentCarry"]=out["latePlan"]["currentCarry"]
    reasons=[]
    if s["round"]>=14:
        reasons.append("首领站位")
        if "agilityWarning" in out:
            info["agilityWarning"]=out["agilityWarning"]
        pos=out.get("bossPosition",{})
        if out.get("supportCheck"):
            info["supportCheck"]=out["supportCheck"]
        if pos:
            info["miss"]=pos["miss"]
            info["unhealed"]=pos["uncovered"]
            info["stun"]=[k for k in pos.get("priority",[])+pos.get("lowPriority",[]) if k in pos.get("coStun",[])]
    if s["life"]<=3 or out["risk"]=="高危":
        reasons.append("保命")
    if plan.get("pivot") and plan.get("applied"):
        reasons.append("转型")
    if (s.get("bounties") or s.get("eliteChoices") or s.get("gearChoices") or
            s.get("sellPlan") or out.get("precisionPace")):
        reasons.append("特殊选择")
    if info["op"] not in ("buy","roll","upgrade","hold"):
        reasons.append("需核对操作")
    if offer and (offer.get("swapPlan") or offer.get("replace") or offer.get("transfer",{}).get("target")):
        reasons.append("换人或转职")
    if out.get("closeChoices") and info["op"] in ("buy","upgrade"):
        reasons.append("收益接近")
    if s.get("endTurn") or s.get("setupPending") or s.get("postMoveVerified") or (info["op"] in ("hold","stop") and not s.get("free")):
        from stronghold.strategy.end_turn import closing
        info["formation"]=closing(s)
        check=(info["formation"] or {}).get("verification")
        if check and not check["ready"]:
            reasons.extend(check["issues"][:3])
            if info["op"] in ("hold","stop"):
                info["op"]="check"
        reasons.append("收尾站位")
    if reasons:
        info["review"]=reasons
    return info


def score(s,combat=None):
    """实机默认重新快判。历史中已人工标注的波次风险可直接驱动同一套经济评分。"""
    from stronghold.strategy.opening_roster import with_opening
    s=dict(with_opening(s),brief=True)
    if s.get("life",0)<=0:
        raise ValueError("本局已结束")
    if not 1<=s["round"]<=15 or not 1<=s["level"]<=6 or s["coins"]<0:
        raise ValueError("回合、等级或余额不合法")
    if "active" not in s:
        s["active"]=activated(counts(s["roster"]))
    if personal_difficulty(s.get("actualDifficulty")):
        s["mode"]="个人20"
    if combat is None:
        decision=decide(s,0)
    else:
        if combat.get("verdict") not in ("宽裕","临界","高危"):
            raise ValueError("不能确认战斗风险")
        decision=dict(combat,round=s["round"],life=s["life"],flags=combat.get("flags",[]),action="")
        decision.setdefault("mass",{})
        decision["economy"]=evaluate(s,decision)
    return s,compact(decision)


def after_roll(prev,obs):
    """只接受上一步建议刷新且调用方确认只刷了一次的同回合观察。"""
    state=prev.get("state") or {}
    last=prev.get("reply",{})
    if last.get("op")!="roll" or last.get("review"):
        raise ValueError("没有可沿用的刷新前局面")
    if obs.get("screen")!="shop" or any(obs.get(k)!=state.get(k) for k in ("round","life","level")):
        raise ValueError("不在同一回合或等级、生命已变")
    if obs.get("actualDifficulty")!=state.get("actualDifficulty") or not personal_difficulty(obs.get("actualDifficulty")):
        raise ValueError("当前规程等级与记录不符")
    if obs.get("coins")!=state["coins"]-last.get("cost",1):
        raise ValueError("余额变化与单次刷新不符")
    before=state["roster"]
    if obs.get("remaining")!=state.get("maxBoard",RULES["maxBoard"])-sum(bool(u.get("pos")) for u in before):
        raise ValueError("部署数量变化")
    known={tuple(u["pos"]):u["name"] for u in before if u.get("pos")}
    for u in obs.get("board") or []:
        if u.get("name") and known.get(tuple(u.get("pos") or []))!=u["name"]:
            raise ValueError("识别到场上干员变化")
    names={u["name"] for u in before if not u.get("pos")}
    if any(u.get("name") and u["name"] not in names for u in obs.get("bench") or []):
        raise ValueError("识别到整备区变化")
    cards=obs.get("store") or []
    old=state["store"]
    def name(c):
        return c if isinstance(c,str) else c.get("name")
    if (not cards or len(cards)!=len(old) or any(not name(c) for c in cards)
            or list(map(name,old))==list(map(name,cards))):
        raise ValueError("未读全一间变化后的商店")
    if any(not (err.startswith("board ") or err.startswith("bench ")) for err in obs.get("issues",[])):
        raise ValueError("当前观测存在阵容校准之外的问题")
    if "奇迹" in state.get("active",{}) and "free" not in obs:
        raise ValueError("奇迹可能返刷，需要核对免费次数")
    if "free" in obs and (type(obs["free"]) is not int or obs["free"]<0):
        raise ValueError("刷新免费次数无法核实")
    events=dict(state.get("events") or {})
    events["rolls"]=events.get("rolls",0)+1
    events["spent"]=events.get("spent",0)+state["coins"]-obs["coins"]
    result=dict(state,store=cards,coins=obs["coins"],events=events,
                free=obs.get("free",max(0,state.get("free",0)-1)))
    result.pop("postMoveVerified",None)
    result.pop("expectedFormation",None)
    result.pop("remainingSeconds",None)
    if "remainingSeconds" in obs:
        result["remainingSeconds"]=obs["remainingSeconds"]
    if "coinSlots" in obs:
        result["coinSlots"]=obs["coinSlots"]
    return result

class Session:
    def __init__(self,root):
        self.root=Path(root)
        self.pointer=self.root/"latest.json"
        self.last=read(self.pointer) if self.pointer.exists() else {}

    def resume(self):
        if not self.last:
            raise ValueError("这个局名没有断点")
        data=self.last
        last=data["reply"]
        s=data.get("state") or {}
        def key(u):
            n=u["name"]+("*" if u.get("elite") else "")
            if u.get("pos"):
                n+="@"+",".join(map(str,u["pos"]))+u.get("facing","")
            return n
        return dict(step=data["step"],last=last,model=s.get("mode","个人20"),
                    lastGood=data.get("previousValid",data["step"] if s else None),stateRound=s.get("round"),
                    map=s.get("map"),protocol=s.get("protocol"),goals=s.get("bondGoals"),
                    layers=s.get("layers",{}),roster=[key(u) for u in s.get("roster",[])],
                    instruction="上次建议仅供参考，先重读画面，禁止自动重放")

    def save(self,entry):
        # 断点去重只比较对决策有影响的字段，排除耗时和 OCR 置信度抖动。
        def clean(obj):
            if isinstance(obj,dict):
                return {k:clean(v) for k,v in obj.items() if k not in ("score","marker","raw")}
            if isinstance(obj,list):
                return [clean(v) for v in obj]
            return obj
        if self.last:
            old=self.last["reply"]
            new=entry["reply"]
            prev=old.get("r") or (self.last.get("state") or {}).get("round")
            if prev and new.get("r") and prev>new["r"]:
                raise ValueError("回合倒退，保留原断点。新对局请改用新局名")
            if (old.get("actual") and new.get("actual") and old["actual"]!=new["actual"]):
                raise ValueError("难度与断点不同，保留原断点")
            if (old==new and clean(entry.get("state"))==clean(self.last.get("state"))
                    and entry.get("combat")==self.last.get("combat")):
                return None
        step=self.last.get("step",0)+1
        file=f"{step:05d}.json"
        entry["step"]=step
        atomic(self.root/"steps"/file,entry)
        pointer={k:entry[k] for k in ("step","reply","state","combat") if k in entry}
        if entry.get("issues") and self.last.get("state"):
            pointer["state"]=self.last["state"]
            pointer["previousValid"]=self.last.get("previousValid",self.last["step"])
        atomic(self.pointer,pointer)
        self.last=pointer
        return dict(step=step,**entry["reply"])

    def review(self,obs,issues):
        info=dict(op="check",review=[str(x)[:60] for x in issues[:2]])
        if obs.get("screen")=="shop" and obs.get("store"):
            # 保留已确认的字段，商店槽位一一对应。省去模型为补一个名字重读整个画面。
            info["shop"]=[c.get("name") or ("-" if c.get("kind")=="empty" else "?")
                          for c in obs["store"]]
            board=obs.get("board")
            if board is not None:
                missing=[u.get("pos") for u in board if not u.get("name")]
                if missing:
                    info["unknownBoard"]=missing
            else:
                info["boardCheck"]=True
            missing=[u.get("slot") for u in obs.get("bench") or [] if not u.get("name")]
            if missing:
                info["unknownBench"]=missing
        if obs.get("screen")=="preview" and obs.get("previews"):
            info["enemies"]=obs["previews"][-1].get("seen",[])
        for k,alias in (("round","r"),("life","hp"),("actualDifficulty","actual"),("level","lv"),("coins","gold")):
            if obs.get(k) is not None:
                info[alias]=obs[k]
        wallet=budget(obs.get("coins"),[obs["coinValue"]] if obs.get("coinValue") else amounts(obs))
        if wallet:
            info["coinBudget"]=wallet
        return self.save(dict(reply=info,observation=obs,issues=issues))

    def accept(self,obj):
        # 可输入 live.py 的观测结果、完整局面，或包含 state 和 combat 的历史评分快照。
        obs=obj.get("observation",{})
        bp=obs if obs.get("screen")=="bp" else obj
        if bp.get("screen")=="bp":
            from stronghold.strategy.opening_roster import recommend
            if bp.get("issues"):
                return self.review(bp,bp["issues"])
            return self.save(dict(reply=recommend(bp),observation=bp))
        if obj.get("onlyRoll"):
            if obj.get("onlyRoll") is not True:
                raise ValueError("仅能用布尔真值确认只刷新了一次")
            s=after_roll(self.last,obs)
            combat=self.last.get("combat")
            s,out=score(s,combat)
        elif "analysis" in obj:
            a=obj["analysis"]
            issues=list(dict.fromkeys([*obs.get("issues",[]),*a.get("issues",[])]))
            if issues or not a.get("state") or not a.get("decision"):
                return self.review(obs,issues or ["识别不完整，核对当前画面"])
            s=dict(a["state"],actualDifficulty=obs.get("actualDifficulty"))
            personal = personal_difficulty(obs.get("actualDifficulty"))
            if personal:
                s["mode"]="个人20"
            combat=None
            if personal and a["state"].get("mode")!="个人20":
                s,out=score(s)
            else:
                out=compact(a["decision"])
        else:
            combat=obj.get("combat")
            raw=obj.get("state",obj)
            if not isinstance(raw,dict) or not all(k in raw for k in ("round","life","level","coins","roster","layers","map")):
                raise ValueError("输入缺少关键局面字段")
            if any(not u.get("name") for u in raw["roster"]):
                return self.review(raw,["有干员未识别"])
            s,out=score(raw,combat)
        if s.get("postMoveVerified") is True and not s.get("expectedFormation"):
            old=(self.last.get("reply",{}).get("formation") or {}).get("expectedFormation")
            if old and old.get("round")==s["round"] and old.get("map")==s["map"]:
                s=dict(s,expectedFormation=old,endTurn=True)
        reply=small(s,out,difficulty=s.get("actualDifficulty"))
        entry=dict(reply=reply,state=s,brief=out,combat=combat)
        if "analysis" in obj and not obj.get("onlyRoll"):
            entry["analysis"]=obj["analysis"]
        if obs:
            entry["observation"]=obs
        if obj.get("onlyRoll"):
            if obj.get("onlyRoll") is not True:
                raise ValueError("仅能用布尔真值确认只刷新了一次")
            entry["onlyRoll"]=True
        return self.save(entry)


def replay(session,directory,actual=None):
    files=sorted(f for f in Path(directory).glob("R*.json") if re.fullmatch(r"R\d{2}_\d{6}",f.stem))
    if not files or session.last:
        raise ValueError("回放需要原始评分快照和一个新局名")
    elapsed=[]
    sizes=[0,0]
    reviews=0
    rounds=set()
    records=[]
    for f in files:
        data=read(f)
        if actual is not None:
            data["state"]["actualDifficulty"]=actual
        start=perf_counter()
        reply=session.accept(data)
        dt=(perf_counter()-start)*1000
        if not reply:
            continue
        elapsed.append(dt)
        rounds.add(reply["r"])
        reviews+=int(bool(reply.get("review")))
        prev=read(session.root/"steps"/f"{reply['step']:05d}.json")
        sizes[0]+=len(pack(prev["brief"]).encode())
        sizes[1]+=len(pack(reply).encode())
        records.append(dict(source=f.name,ms=round(dt,2),reply=reply))
    summary=dict(rounds=len(rounds),snapshots=len(files),decisions=len(elapsed),
                 review=reviews,local=len(elapsed)-reviews,meanMs=round(statistics.mean(elapsed),2),
                 medianMs=round(statistics.median(elapsed),2),briefBytes=sizes[0],shortBytes=sizes[1],
                 savedPercent=round((1-sizes[1]/sizes[0])*100,1))
    atomic(session.root/"replay.json",dict(summary=summary,records=records))
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session",required=True,help="本局唯一短名，沿用时自动续接")
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--state",type=Path,help="完整局面、历史评分快照或实机识别 JSON")
    group.add_argument("--resume",action="store_true")
    group.add_argument("--stream",action="store_true",help="标准输入每行一个 JSON，复用进程")
    group.add_argument("--replay",type=Path,help="离线重算目录中的 Rxx_HHMMSS.json")
    parser.add_argument("--actual",type=int,choices=range(1,100),metavar="N",help="历史快照的实机规程等级")
    parser.add_argument("--review-only",action="store_true",help="流模式仅发送待复核项，普通决策保存到本地")
    args=parser.parse_args()
    session=Session(session_path(args.session))
    if args.resume:
        print(pack(session.resume()))
    elif args.replay:
        print(pack(replay(session,args.replay,args.actual)))
    elif args.state:
        data=read(args.state)
        if args.actual and "analysis" not in data:
            data.get("state",data)["actualDifficulty"]=args.actual
        print(pack(session.accept(data) or {"unchanged":True}))
    else:
        for line in sys.stdin:
            try:
                item=json.loads(line)
                if not isinstance(item,dict):
                    raise ValueError("输入必须为 JSON 对象")
                reply=session.accept(item)
                if reply and (not args.review_only or reply.get("review")):
                    print(pack(reply),flush=True)
            except (KeyError,ValueError,IndexError,TypeError,AttributeError) as exc:
                print(pack(dict(op="check",review=[str(exc)[:80]])),flush=True)


if __name__=="__main__":
    try:
        main()
    except (KeyError,ValueError,OSError,IndexError,TypeError,AttributeError) as exc:
        sys.exit("局面未更新，"+str(exc))
