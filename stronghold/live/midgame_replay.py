"""对照真实商店双帧、批次后的截图和坐标输入。只读实战数据，不连接 Maa。"""
import argparse
from bisect import bisect_left
from collections import Counter
import csv
import json
from pathlib import Path
import re
from statistics import median

from stronghold.live.replay_session import replay, action_inputs
from stronghold.market.midgame import live_order
from stronghold.market.roll_policy import confirmed, names, prepare, replan_purchase


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def lines(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8-sig").splitlines() if x.strip()]


def same_action(a,b):
    return all(a.get(k)==b.get(k) for k in ("op","slot","name","cost","cycle","spaceSale","promotion"))


def click_list(command):
    return [x.strip() for x in command.split(";") if x.strip() and x.strip().split()[0].isdigit()]


def click_prefix(item,size):
    if item.get("op")!="buy" or any(item.get(k) for k in ("spaceSale","promotion","cycle","merge")):
        return []
    from stronghold.live.roll_runner import center
    x=center(size,item["slot"])
    return [f"{x} 610",f"{x} 675"]


def frame_matches(frame,obs):
    """回放原图把部分已售空槽写成问号，只在两个原始读数均为空时接受。"""
    cards=names(obs["store"])
    return (frame.get("screen")=="shop" and len(frame.get("store") or [])==len(cards)
            and all(frame.get(k)==obs.get(k) for k in ("round","coins","life","level","remaining"))
            and all(x==y or x=="?" and y=="-" for x,y in zip(frame["store"],cards)))


def transaction(plan,obs,clicks,after,added):
    """只接受逐张选卡、确认、末尾可选一次刷新。按店内价格核对整行现金差和新增槽数。"""
    from stronghold.live.roll_runner import center
    if (after.get("screen")!="shop" or after.get("issues") or
            any(after.get(k)!=obs.get(k) for k in ("round","level","remaining","life"))):
        return False
    store=names(obs["store"])
    wallet=obs["coins"]
    if clicks[-1:]==["1085 507"]:
        if plan["free"] or after.get("store")==store:
            return False
        clicks=clicks[:-1]
        wallet-=1
    if len(clicks)!=added*2:
        return False
    used=set()
    for j in range(0,len(clicks),2):
        spot=next((i for i in range(1,len(store)+1) if clicks[j:j+2]==
                   [f"{center(len(store),i)} 610",f"{center(len(store),i)} 675"]),None)
        if spot is None or spot in used:
            return False
        card=plan["table"].get(store[spot-1])
        if not card or card["kind"]!="unit" or card.get("merge"):
            return False
        wallet-=card["cost"]
        used.add(spot)
    return wallet==after["coins"]


def latency(events):
    """以同一批连续两次决策的时间差代表一次购买或刷新，含读屏、确认和重新评分。"""
    times={"buy":[],"roll":[]}
    prev=None
    for e in events:
        if "decision" not in e:
            continue
        if prev and prev["id"]==e["id"]:
            item=prev["decision"]
            if item["op"] in times and not any(item.get(k) for k in ("cycle","spaceSale","promotion")):
                dt=e["time"]-prev["time"]
                if dt>0:
                    times[item["op"]].append(dt)
        prev=e
    return {k:dict(samples=len(v),seconds=round(median(v),3) if v else None) for k,v in times.items()}


def analyze(folder):
    from stronghold.live.trade_receipt import open_slots, slots
    from stronghold.live._cv import cv2
    import numpy as np
    root=Path(folder)
    log=root/"记录"
    starts,ends=lines(log/"start.jsonl"),lines(log/"end.jsonl")
    if ends and ends[0][2]=="open":
        ends=ends[1:]
    if len(ends)!=len(starts) or any(a[1]!=b[2] for a,b in zip(starts,ends)):
        raise ValueError("缺少成对的指令，不能统计接管量")
    stamps=[v[0] for v in ends]
    frames={v["stamp"]:v for v in load(root/"本局商店复核.json")}
    def frame(i):
        return frames.get(ends[i][1],{})
    events=lines(root/"rolls.jsonl")
    costs=latency(events)
    def bench(i,r):
        stamp=ends[i][1]
        if not re.fullmatch(r"\d+_\d+",stamp):
            return None
        f=log/(stamp+".jpg")
        if not f.exists():
            return None
        frame=cv2.imdecode(np.frombuffer(f.read_bytes(),np.uint8),cv2.IMREAD_COLOR)
        return open_slots(frame,r) if frame is not None else None

    starts_at={}
    for file in sorted(log.glob("plan_*.json")):
        t=int(file.stem.split("_")[-1])/1e9
        j=bisect_left(stamps,t)
        if j<len(ends) and t>=starts[j][0]:
            starts_at[j]=load(file)
    errors={}
    for j,raw in starts_at.items():
        try:
            live_order(raw["state"],raw["order"])
        except ValueError as exc:
            errors[j]=str(exc)

    def measure(event,s,p,new):
        i=bisect_left(stamps,event["time"])
        if i>=len(ends) or starts[i][0]>event["time"]:
            raise ValueError("批次时间无法与实战指令对应")
        entries.append((i,event,s,dict(p),new))

    entries=[]
    result=replay(root,live=True,observer=measure)
    if result["skipped"]:
        raise ValueError("有不完整的成交快照，无法推算整局")
    actual=[r for r in csv.DictReader((root/"逐回合用时与决策.csv").read_text(encoding="utf-8-sig").splitlines())]
    middle=[r for r in actual if r["阶段"] in {f"R{i}" for i in range(7,13)}]
    def stats(rows):
        return {"inputs":sum(int(x["总输入"]) for x in rows),"auto":sum(int(x["自主输入"]) for x in rows),
                "seconds":round(sum(float(x["非观战秒"]) for x in rows),2)}
    total,mid=stats(actual),stats(middle)
    if total["inputs"]!=ends[-1][4]-ends[0][4]:
        raise ValueError("回合统计与实际输入计数不一致")
    # 错误计划无双帧时，仅在下一条指令同阵容、同画面、同动作时估算可合并的空档。
    fixes=[]
    for i,event,s,p,new in entries:
        j=i-1
        if (j not in starts_at or i not in starts_at or j in errors or ends[j][4]!=ends[j-1][4]
                or starts[j][1]!=starts[i][1] or event["n"]!=0 or starts_at[j]["state"]!=s):
            continue
        corrected=live_order(s,starts_at[j]["order"])
        if not corrected.get("adjustments") or not action_inputs(new):
            continue
        old_frame=bench(j,s["round"])
        if old_frame!=slots(s) or not all(frame_matches(frame(j),event[k]) for k in ("first","obs")):
            continue
        check=confirmed(prepare(s,corrected),event["first"],event["obs"],0)
        if same_action(check,new):
            fixes.append(dict(round=s["round"],index=j,adjustments=corrected["adjustments"],
                              seconds=round(starts[i][0]-starts[j][0],3)))
    # 只对首店测试轻量名单。保持原来的预算、零分和锁店目标，不把两种方式的收益相加。
    lightweight=[]
    checked=set()
    for i,event,s,p,new in entries:
        if (event["id"] in checked or not 7<=s["round"]<=13 or not p["orders"].get("batch")
                or not p["orders"].get("dynamicTargets",True)):
            continue
        checked.add(event["id"])
        o=p["orders"]
        veto={k:v for k,v in o["weights"].items() if v==0}
        light=prepare(s,live_order(s,dict(o,autoWeights=True,weights=veto)))
        act=confirmed(light,event["first"],event["obs"],event["n"])
        lightweight.append(dict(round=s["round"],index=i,weights=len(o["weights"]),veto=len(veto),
                                match=same_action(new,act),action=act["op"],name=act.get("name")))
    taken=[]
    repeats=[]
    branches=[]
    lost=[]
    seen={}
    diverged=set()
    for i,event,s,p,new in entries:
        old=event["decision"]
        if event["id"] in diverged or same_action(old,new):
            continue
        diverged.add(event["id"])
        r=s["round"]
        if action_inputs(old):
            lost.append(dict(index=i,round=r,count=action_inputs(old)))
            continue
        a=event["obs"]
        prefix=click_prefix(new,len(a["store"]))
        if (not prefix or i+1>=len(ends) or bench(i,r)!=slots(s)
                or not all(frame_matches(frame(i),event[k]) for k in ("first","obs"))):
            continue
        key=(r,a["coins"],tuple(names(a["store"])),json.dumps(s["roster"],sort_keys=True),new["slot"])
        info=dict(round=r,index=i,name=new["name"])
        if key in seen:
            earlier=seen[key]
            if earlier+1==i and ends[i][4]==ends[earlier][4]:
                repeats.append(dict(info,seconds=round(ends[i][0]-ends[earlier][0],3)))
        seen[key]=i
        clicks=click_list(starts[i+1][1])
        delta=ends[i+1][4]-ends[i][4]
        if clicks[:2]!=prefix or delta!=len(clicks):
            if delta:
                branches.append(info)
            continue
        # 只计有同槽点击、唯一新增整备位和一致扣款支持的普通买牌。
        before,after=slots(s),bench(i+1,r)
        if after is None or not before<after or not transaction(p,a,clicks,frame(i+1),len(after-before)):
            continue
        row=dict(info,matched=2,follow=0,seconds=0.0)
        if (clicks==prefix+["1085 507"] and len(after-before)==1
                and not p.get("free") and event["n"]<p["orders"]["rolls"]
                and new["cost"]<=a["coins"] and p["orders"]["maxBuys"]>len(
                    [e for e in events if e["id"]==event["id"] and e.get("bought") and e.get("verified")])):
            # 扣款后的中间双帧未保留，按原交易重建，单独报告有条件的后续刷新。
            cards=list(a["store"])
            cards[new["slot"]-1]=dict(kind="empty",slot=new["slot"])
            receipt=dict(a,store=cards,coins=a["coins"]-new["cost"])
            _,updated=replan_purchase(s,p,new,receipt,slot=next(iter(after-before)))
            follow=confirmed(updated,receipt,receipt,event["n"])
            if follow["op"]=="roll" and follow.get("cost")==1:
                row["follow"]=1
                if all(v["samples"] for v in costs.values()):
                    row["seconds"]=round(ends[i+1][0]-ends[i][0]-sum(v["seconds"] for v in costs.values()),3)
        taken.append(row)

    def project(source,span):
        def within(r):
            return not span or 7<=r["round"]<=12
        first=sum(r["matched"] for r in taken if within(r))-sum(r["count"] for r in lost if within(r))
        more=sum(r["follow"] for r in taken if within(r))
        avoidance=sum(r["seconds"] for r in fixes+repeats if within(r))
        saved=avoidance+sum(r["seconds"] for r in taken if within(r))
        def share(n):
            return round(n*100/source["inputs"],2) if source["inputs"] else None
        return dict(source,originalPct=share(source["auto"]),matched=first,
                    matchedPct=share(source["auto"]+first),extra=more,projectedPct=share(source["auto"]+first+more),
                    retrySeconds=round(avoidance,2),projectedSeconds=round(saved,2))
    def ratings(items):
        return {"samples":len(items),**{f:{k:v for k,v in Counter(e[f]["op"] for e in items).items()}
                for f in ("old","new")}}
    rows=result["rows"]
    return dict(total=project(total,False),middle=project(mid,True),latency=costs,preflight=fixes,unresolved=errors,
                matches=taken,duplicates=repeats,diverged=branches,lost=lost,decisions=ratings(rows),
                lightweight=lightweight,
                middleDecisions=ratings([e for e in rows if 7<=e["round"]<=12]),
                scope="逐店按历史双帧独立重判。只计到每个批次首次分歧，同店去重。后续刷新依赖未存档的回执。节时按重发间隔与买刷耗时中位数推算。")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    report=analyze(args.directory)
    text=json.dumps(report,ensure_ascii=False,indent=2)
    if args.out:
        args.out.write_text(text+"\n",encoding="utf-8")
    print(text)


if __name__=="__main__":
    main()
