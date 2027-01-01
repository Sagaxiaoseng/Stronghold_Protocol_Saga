"""在过去的人工操作上测试接续。静态图只能验证候选动作，不能证明实机会通过双帧门槛。"""
from __future__ import annotations
import argparse
from functools import lru_cache
import json
from pathlib import Path
import re
from statistics import median

from .loop_report import rounds
from .midgame_replay import lines,load,latency,click_list
from .prep_report import first_time
from .replay_session import replay,brief
from .review_resume import advance,checkpoint,classify,clean,geometry,refreshed,same_view
from .roll_runner import RollSession,refine
from .session_stats import _source
from .trade_receipt import open_slots,slots
from stronghold.market.promotion import reward_choice
from stronghold.market.roll_policy import decide,names,prepare


def match(item,cmd,delta,obs,post,opened,after,price,reward):
    """核对真实指令及其结果。连买带刷只记前两次，明确排除第二个决策。"""
    clicks=click_list(cmd)
    if (len(clicks)!=delta or not delta or _source(cmd,delta)!="directed"
            or post.get("issues") or post.get("screen")!="shop"
            or any(obs[k]!=post.get(k) for k in ("round","life","remaining","level","actualDifficulty"))
            or item["op"] not in ("roll","buy") or item.get("cost")!=price
            or item.get("spaceSale") or item.get("cycle")):
        return 0
    cards=names(obs["store"])
    cost=obs["coins"]-post["coins"]
    size=len(cards)
    if item["op"]=="roll":
        return int(classify(cmd,size)==("refresh",) and cost==price and opened==after
                   and names(post["store"])!=cards and not reward and clean(post))
    if (len(clicks) not in (2,3) or classify(";".join(clicks[:2]),size)!=("buy",item["slot"])
            or cards[item["slot"]-1]!=item["name"] or item["kind"]!="unit"):
        return 0
    if item.get("promotion"):
        choices=names(post["store"])
        return 2 if (delta==2 and reward and price==cost and after<=opened
                     and len(opened-after)==item["promotion"]["freed"]
                     and choices[:-3]==["-"]*(size-3) and all(n not in ("-","?") for n in choices[-3:])) else 0
    if reward or not clean(post) or item.get("merge") or not opened<after or len(after-opened)!=1:
        return 0
    cards[item["slot"]-1]="-"
    if delta==2:
        return 2 if cost==price and cards==names(post["store"]) else 0
    return 2 if (classify(clicks[-1],size)==("refresh",) and cost==price+1
                 and cards!=names(post["store"])) else 0


def analyze(root):
    from ._cv import cv2
    from .live_vision import Vision
    from .maa_reader import MaaReader
    from .reward_vision import reward_state
    import numpy as np

    root=Path(root).resolve()
    rec=root/"记录"
    ends=lines(rec/"end.jsonl")
    starts=lines(rec/"start.jsonl")
    if (len(ends)!=len(starts)+1 or ends[0][2]!="open"
            or any(a[1]!=b[2] for a,b in zip(starts,ends[1:]))):
        raise ValueError("指令和截图未配对")
    stamps={row[1]:i for i,row in enumerate(ends)}
    evidence=load(root/"续跑复核点.json")
    original=rounds(root,first_time(root)[0])
    events=lines(root/"rolls.jsonl")
    costs=latency(events)
    dwell=[(e["first"]["ms"]+e["obs"]["ms"])/1000 for e in events if "decision" in e]
    setup=median(dwell)+median(next(e["elapsed"] for e in events if e["id"]==key and "decision" in e)
                                for key in sorted({e["id"] for e in events if "decision" in e}))
    tickets={}
    def record(event,s,p,new):
        if (event["decision"]["op"]=="review" and new["op"]=="review" and event["n"]==0
                and all(clean(event[k]) for k in ("first","obs")) and same_view(event["first"],event["obs"])):
            tickets[event["id"]]=checkpoint(event["id"],s,p,event["obs"],0,0)
    check=replay(root,live=True,observer=record)
    if check["skipped"]:
        raise ValueError("旧批次有缺失的回执")
    rows=[]
    seen=set()
    with MaaReader(live=False) as reader:
        vision=Vision(reader)
        # 只调用读图方法。没有传入可用的点击函数，也不会运行交易。
        session=RollSession(reader,None,lambda:False,root)
        @lru_cache(maxsize=4)
        def scan(j):
            stamp=ends[j][1]
            if not re.fullmatch(r"\d+_\d+",stamp):
                raise ValueError("文件名异常")
            im=cv2.imdecode(np.frombuffer((rec/(stamp+".jpg")).read_bytes(),np.uint8),cv2.IMREAD_COLOR)
            o=vision.scan(im,shop_only=True)
            refine(reader,im,o)
            o["frozen"]=session.freeze_state(im)
            return im,o

        for example in evidence:
            j=stamps[example["stamp"]]
            im,obs=scan(j)
            ticket=tickets[example["source"]] if "source" in example else None
            if ticket and not any(t<=next(e["time"] for e in events if e["id"]==ticket.source and "decision" in e)
                                  <=ends[k+1][0] for k,(t,c) in enumerate(starts[:j]) if c=="auto"):
                raise ValueError("复核点时间未落在本局自动批次内")
            dry=0
            if "state" in example:
                s=example["state"]
                o=dict(ticket.order) if ticket else dict(round=s["round"],autoWeights=True)
                o["rolls"]=o.get("rolls",3)-example.get("used",0)
                s,o=refreshed(s,o,obs,geometry(im,s))
            else:
                if not ticket or not same_view(scan(j-1)[1],ticket.shop):
                    raise ValueError("原复核店与前一张截图不符")
                step=classify(ends[j][2],len(ticket.shop["store"]))
                s,o=advance(ticket,step,obs,geometry(im,ticket.state))
                dry=int(step==("refresh",) and ticket.state["coins"]>s["coins"])
            p=prepare(s,o)
            for n in range(example.get("limit",1)):
                image,obs=scan(j)
                opened=geometry(image,s)
                if opened!=slots(s) or not clean(obs):
                    raise ValueError("重读商店或整备区不一致")
                # 仅单帧评分，绝不将同一张图片作为两次独立观测。
                p.update(dryRolls=dry,paidRolls=n)
                decision=decide(p,obs,n)
                frame2,post=scan(j+1)
                reward=reward_state(frame2)=="reward"
                price=(session.price(image,decision,len(obs["store"]))
                       if decision["op"] in ("roll","buy") else None)
                after=open_slots(frame2,s["round"])
                t,cmd=starts[j]
                delta=ends[j+1][4]-ends[j][4]
                taken=match(decision,cmd,delta,obs,post,opened,after,price,reward)
                row=dict(round=s["round"],stamp=ends[j][1],next=ends[j+1][1],note=example["note"],
                         origin="sync" if "state" in example else "resume",decision=brief(decision),
                         coins=obs["coins"],after=post.get("coins"),price=price,shop=names(obs["store"]),
                         historicalInputs=delta,matched=taken,gap=round(t-ends[j][0],3),
                         duration=round(ends[j+1][0]-t,3),added=sorted(after-opened))
                if taken and j in seen:
                    raise ValueError("接续区间重复")
                if taken:
                    seen.add(j)
                if taken and decision.get("promotion"):
                    row["reward"]=reward_choice(p,decision,names(post["store"])[-3:])
                rows.append(row)
                if not taken or decision["op"]!="roll":
                    break
                p["coins"]=post["coins"]
                dry+=int(price>0)
                j+=1

    def project(all_starts):
        choices=[r for r in rows if r["matched"] and (all_starts or r["origin"]=="resume")]
        added=sum(x["matched"] for x in choices)
        # 合并指令和三选一还有后续人工操作，不给这两种操作计提速。
        singles=[x for x in choices if x["historicalInputs"]==x["matched"] and x["decision"]["op"]=="roll"]
        cost=costs["roll"]["seconds"]
        span=None
        if singles and cost is not None:
            span=[round(sum(x["gap"]*ratio+x["duration"]-cost-setup for x in singles),2) for ratio in (.5,1)]
        def portion(items):
            base=sum(v["auto"] for v in items)
            total=sum(v["inputs"] for v in items)
            return dict(inputs=total,auto=base,added=added,pct=round(100*(base+added)/total,2))
        return dict(total=portion(original),middle=portion([x for x in original if 8<=x["round"]<=13]),
                    seconds=span)
    return dict(original=original,matched=project(False),withSync=project(True),latency=costs,
                setup=round(setup,3),samples=check["samples"],decisions=check["stats"],rows=rows,
                note="固定历史人工操作，只测接续增量。旧自动店另按双帧重判。人工操作后仅存单帧，无法验证连续读数和实际点击。")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    result=analyze(args.directory)
    if args.out:
        args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps({k:v for k,v in result.items() if k not in ("original","rows")},ensure_ascii=False))
