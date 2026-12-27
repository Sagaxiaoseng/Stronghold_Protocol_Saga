"""分层推演命令行。默认只做快判，--budget-ms 为每轮总决策软预算。"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter

from stronghold.core.board import planner
from stronghold.paths import AMIYA_RECORD, EXAMPLES, ROOT
from stronghold.combat.estimate import plan, MID, SAFE, RISK, LIMIT

SAMPLE = AMIYA_RECORD


def state(q, r, preview=False):
    """预测 R 时只读取 R-1 及以前的轮次。战前检查只额外读取 R 的准备快照和波次。"""
    if not 1 <= r <= 15 or (preview and r<2):
        raise ValueError("预测需要上一回合的结算")
    z = q["rounds"][r-2 if preview else r-1]
    if preview and r==15 and not z["qualify"]:
        raise ValueError("尚未取得进入隐秘核心的资格")
    prev = q["rounds"][r-2]["effective"] if r>1 else 0
    s = dict(round=r, mode="个人20", protocol=q["protocol"], map=q["selectedMap"],
             types=q["types"], life=z["hpOut" if preview else "hpIn"], level=z["level"],
             roster=z["roster"], active=z["active"], layers=z["layers" if preview else "startLayers"],
             previous=prev, custom=q["additional"], bans=q["coreBans"]+q["auxBans"])
    if preview:
        s.update(seen={a["round"]:a["kind"] for a in q["rounds"][:r-1]},
                 coins=q["inputs"]["economy"]["income"][r])
    else:
        s.update(groups=z["battle"]["groups"], wave=z["wave"], kind=z["kind"])
    return s


def detail(s, out, branch, deadline):
    if out["verdict"]!=MID:
        return {"skip":"快判已足够"}
    if deadline-perf_counter() < .25:
        return {"skip":"预算不足"}
    prob,_,_,_,_,(kind,wave,actions) = branch
    if (planner.MODES[s.get("mode","个人20")]!=planner.SOLO or s["map"]!="m04" or
        s.get("closed") or s.get("opened") or "阿米娅" not in s.get("protocol","") or s.get("scale",1.1)!=1.1 or
        s.get("limit",LIMIT[s["round"]])!=LIMIT[s["round"]]):
        return {"skip":"原细算模型仅适用于个人20、阿米娅、原始 m04 与默认面板和时限"}
    if s["round"]>=14 and wave not in ("h07_06_s","h08_02_s"):
        return {"skip":"未适配该领袖"}
    if any(a[2] is None or a[3] is None or a[5] is None for a in actions):
        return {"skip":"额外怪时序未知"}
    roster = [dict(u,pos=out["positions"].get(f"{u['name']}#{u['uid']}")) for u in s["roster"]]
    data = json.dumps(dict(s=dict(s,roster=roster),wave=wave,actions=actions))
    try:
        proc = subprocess.run([sys.executable,"-B","-X","utf8","-m","stronghold.combat.detail"],cwd=ROOT,
                              input=data,capture_output=True,text=True,encoding="utf-8",
                              timeout=max(.001,deadline-perf_counter()-.05))
    except subprocess.TimeoutExpired:
        return {"skip":"细算超时，保留快判"}
    if proc.returncode:
        return {"skip":"细算失败，保留快判", "error":proc.stderr.strip().splitlines()[-1][:120]}
    result = json.loads(proc.stdout)
    return dict(kind=kind,wave=wave,weight=round(prob,6),**result)


def decide(s, budget_ms=0):
    start = perf_counter()
    out,branch = plan(s)
    out["quickMs"] = round((perf_counter()-start)*1000,2)
    if not budget_ms and out["verdict"]==MID:
        info = {"skip":"未启用细算"}
    else:
        info = detail(s,out,branch,start+budget_ms/1000)
    out["detail"] = info
    if out["cases"]==1 and "loss" in info:
        if s["round"]==14:
            info["qualify"] = bool(info["bossWin"] and info["hp"]>1 and info["effective"]>350)
            out["action"] = ("本次细算满足隐秘核心条件" if info["qualify"] else
                             "本次细算未满足隐秘核心条件，核对领袖、剩余生命和有效层数")
        elif info["bossWin"] is False:
            out["action"]="细算未击倒领袖，检查输出位和破盾手段"
        elif info["loss"]:
            out["action"]="细算提示扣血，优先补战力和检查站位"
        elif info["seconds"] >= .9*s.get("limit",LIMIT[s["round"]]):
            out["action"]="细算接近时限，保留主力并避免追加压力"
        elif s["round"]<14:
            out["action"]="单次细算未漏，优先检查叠层进度"
        else:
            out["action"]="本次细算通过隐秘核心"
        if "miracle" in out:
            route = out["miracle"]
            if info["loss"] or info["bossWin"] is False or info.get("qualify") is False:
                route["next"] = dict(op="defend", text=out["action"])
            else:
                out["action"] = route["next"]["text"] + "。" + out["action"]
    return out


def span(pair):
    return f"{pair[0]}–{pair[1]}" if pair[0]!=pair[1] else str(pair[0])


def point(p):
    return f"({p[0]},{p[1]})"


def render(o):
    m,t = o["mass"],o["target"]
    text = [f"R{o['round']}  {o['verdict']}  ·  {o['action']}",
            f"当前生命 {o['life']}，有效层数 {o['effective']}"]
    if t:
        text.append(f"本轮累计目标 {span(t['end'])} 层，相对上轮需新增 {span(t['gain'])} 层，当前还需 {span(t['need'])} 层。")
    if "miracleSkip" in o:
        text.append(o["miracleSkip"])
    if "miracle" in o:
        a = o["miracle"]
        opening = a["opening"]
        line = f"开局策略为{opening['name']}「{opening['skill']}」"
        if opening["state"] == "changed":
            line += f"，当前指令已换为{opening['current']}"
        elif opening["state"] == "cooldown":
            line += f"，冷却剩余 {opening['remaining']} 回合"
        elif opening["state"] == "spent":
            line += "，本局已使用"
        text.append(line + "。")
        text.append(f"{a['phase']}，本轮末目标 " + "，".join(
            f"{'调度等级' if k=='level' else k} {span(x)}（当前 {a['current'][k]}）"
            for k,x in a["targets"].items()))
        text.append(f"返刷率 {a['freeRate']:.2%}，投资人获得效果 ×{a['investorMultiplier']}，助力每个已激活盟约 +{a['assist']}。")
        if a["reference"]:
            ref = a["reference"]
            text.append(f"同 BP {ref['n']} 局模拟的本轮末均值为奇迹 {ref['mean']['奇迹']:.1f}、"
                        f"投资人 {ref['mean']['投资人']:.1f}，中间一半的奇迹为 {span(ref['middle50'])} 层。")
        if a["cloud"] and o["round"] < 15 and a["current"]["奇迹"] < 328:
            text.append("云迹预计开技能 " + "、".join(str(x["casts"])+" 次" for x in a["cloud"]) +
                        f"，合计基础奇迹 +{sum(x['baseLayers'] for x in a['cloud'])}。能稳守时再留怪等第二次技能。")
        if a["chase"]:
            text.append("重点留钱追 " + "、".join(a["chase"]))
        checkpoint = next((v for v in a["milestones"] if v["gap"]), None)
        if checkpoint:
            line = f"距 {checkpoint['at']} 奇迹还差 {checkpoint['gap']} 层"
            text.append(line + ("，已晚于实战节点。" if checkpoint["overdue"] else
                        f"，到 R{checkpoint['by']} 末平均每轮至少需 {checkpoint['perRound']} 层。"))
        if a["closure"]:
            c = a["closure"]
            line = f"可露希尔每获得一名干员加 {c['perHire']} 投资人，本轮上限 {c['cap']}"
            if c["pending"] is not None:
                line += f"，休整结束待结算 {c['pending']} 层"
            text.append(line + "。")
        if a.get("quote"):
            q = a["quote"]
            text.append(f"{q['name']}单店 {q['single']:.1%}，只看资金限制时能刷到并买下的概率 {q['buy']:.1%}。")
        text.extend([a["placement"], *a["formation"], *a["warnings"]])
    text.append(f"{o['cases']} 个候选波次，分支权重为宽裕 {m[SAFE]:.1%} / 临界 {m[MID]:.1%} / 高危 {m[RISK]:.1%}。")
    if o["flags"]:
        text.append("需留意 " + "、".join(o["flags"]))
    if "bounty" in o:
        b = o["bounty"]
        text.append("悬赏风险 " + "、".join(f"{a['name']} {a['risk']}分（{a['tier']}）"
                    for a in b["choices"]) + "。" + b["text"])
        text.extend(b["unknown"])
    if "economy" in o:
        eco = o["economy"]
        routes = eco.get("routePlan")
        if routes:
            for i,line in enumerate(routes["picks"]):
                label = "主线" if not i else "备选"
                text.append(f"{label} {line['name']} {line['score']}分，已拿{'、'.join(line['held']) or '暂无'}，"
                            f"找{'、'.join(line['seek']) or '关键牌已齐'}")
                if line.get("fourth"):
                    fourth=line["fourth"]
                    text.append(f"第四家 {fourth['name']}，{fourth['status']} "+'、'.join(fourth["missing"]))
            if routes["pivot"]:
                text.append("当前可考虑从"+routes["previous"]+"转到"+routes["picks"][0]["name"])
        for goal in eco["focus"]:
            end = goal["goal"] if goal["goal"] is not None else "持续叠层"
            text.append(f"目标 {goal['name']} {goal['current']} / {end}，当前{goal['members']}人，"
                        + ("已激活" if goal["active"] else "未激活"))
        for g in [x["gear"] for x in eco["offers"] if "gear" in x] + eco.get("gearChoices",[]):
            text.append(f"装备 {g['name']} {g['buyScore']}分，{g['reason']}"
                        + (f"（{g['target']}）" if g["target"] else ""))
        offers = {a["name"]:a for a in eco["offers"] if "rating" in a}
        candidates = {name:a["rating"] for name,a in offers.items()}
        candidates.update({a["name"]:a for a in eco.get("ratings",[])})
        if candidates:
            text.append("战力 / 叠层 / 羁绊权重 " + " / ".join(str(x)+"%" for x in eco["weights"]))
        for v in sorted(candidates.values(),key=lambda x:-x["buyScore"]):
            why = "，".join(v["reasons"])
            name = v["name"]
            label = f"店内 {offers[name]['cost']}金" if name in offers else "另查"
            if v.get("bench",{}).get("unlocks"):
                why += "，留在整备区也能点亮"+"、".join(v["bench"]["unlocks"])
            text.append(f"[{label}] {name}  基础 {v['base']}，本局 {v['combat']} / {v['stack']} / {v['bond']}，"
                        f"综合 {v['score']}，购买 {v['buyScore']}，{v['use']}"
                        + (f"（换下{v['replace']}）" if v["replace"] else "") + ("，"+why if why else ""))
        text.append("刷新目标 " + ("、".join(eco["targets"]) or "暂无"))
        for item in eco.get("comparison",[]):
            top = "、".join(x["name"] for x in item["cards"])
            ev = f"{item['net']:+g}" if item["net"] is not None else "不足一次刷新"
            adjust=item.get("levelDelta",0)
            tag=(f"（含找牌与上本修正 {adjust:+g}）" if adjust else "")+("，暂缓" if item.get("defer") else "")
            text.append(f"{item['level']}本最多刷三次，净期望 {ev}{tag}，优先 {top or '暂无可负担的目标'}")
        stacking=eco.get("stackPlan") or {}
        for aim in stacking.get("aims",[]):
            grade="精锐" if aim["elite"] else "普通"
            text.append(f"叠层核心 {grade}华法琳放在{aim['pos']}朝{aim['facing']}，对准{aim['target']}。")
        if stacking.get("note"):
            text.append(stacking["note"])
        if stacking.get("archers"):
            a=stacking["archers"]
            moves="、".join(f"{u['pos']}朝{u['facing']}" for u in a["units"])
            gain="、".join(f"{b}+{v}" for b,v in a["nextRest"].items())
            text.append(f"双空弦建议对向摆放在{moves}。下次休整预计合计{gain}。")
        text.extend(eco["notes"])
        for a in eco["routes"]:
            text.append(f"{a['level']}本，上本花{a['upgrade']}金，可动用{a['wallet']}金，"
                        f"刷新后买到任一目标 {a['buy']:.1%}，补齐现有对子 {a['complete']:.1%}，"
                        f"买到六阶或碰出六阶 {a['sixAccess']:.1%}。")
        if "withoutReserve" in eco:
            text.append("若不预留补强费，刷新后买到六阶或碰出六阶的概率为" +
                        "、".join(f"{a['level']}本 {a['sixAccess']:.1%}" for a in eco["withoutReserve"]))
    if "coverage" in o:
        cover = o["coverage"]
        if cover["unguarded"]:
            text.append("缺少前排的路线 " + "、".join(cover["unguarded"]))
        for a in cover["turns"]:
            text.append(f"{a['name']}{point(a['pos'])}可朝{a['facing']}，额外覆盖"
                        + "、".join(a["added"]) + "路接敌点，需复核技能范围。")
    if o.get("alternative"):
        a = o["alternative"]
        changes = "、".join(f"{k} {point(o['positions'][k])} → {point(v)}" for k,v in a["moves"].items())
        text.append(f"备选换位 {changes}，换位后快判为{a['verdict']}。")
    if o.get("shop"):
        b = o["shop"]
        text.append(f"{b['name']} 余 {b['poolLeft']} 张，本轮预留升级费 {b['upgrade']}、购入费 {b['price']}，"
                    f"最多付费 D {b['paidCap']} 次，刷到且买得起的估计概率 {b['buy']:.1%}。{b['reason']}")
    text.append("上场位置 " + "  ".join(k+point(p) for k,p in o["positions"].items()))
    d = o["detail"]
    if "skip" in d:
        text.append(f"{d['skip']}。"+d.get("error",""))
    else:
        text.append(f"原站位单分支细算，{d['kind']} {d['wave']}，权重 {d['weight']:.1%}，"
                    f"{d['seconds']} 秒，估计扣 {d['loss']} 点生命，结算 {d['effective']} 层。")
    return "\n".join(text)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group()
    source.add_argument("--round",type=int,choices=range(1,16),help="旧记录指定轮，假设已知出怪")
    source.add_argument("--after",type=int,choices=range(1,15),help="只用该轮结束及之前的信息预测下一轮")
    source.add_argument("--state",type=Path,help="读取自定义战前 JSON")
    source.add_argument("--example",action="store_const",const=EXAMPLES/"示例输入.json",
                        dest="state",help="读取同目录的示例输入")
    p.add_argument("--budget-ms",type=int,default=0,help="每轮软预算，默认不启用细算")
    p.add_argument("--scout",help="预测目标轮的侦察信息，例如 致命 或 雪怪小队")
    p.add_argument("--extra",help="额外敌人，按原推演器语法填写，例如 深池方阵步兵")
    p.add_argument("--target",help="D 牌目标干员")
    p.add_argument("--strategy", choices=["自动","奇迹","通用"], help="自动发现云迹或奇迹，亦可手动指定路线")
    p.add_argument("--protocol", help="开局策略，如小贾斯汀、缪尔赛思、夕")
    p.add_argument("--coins",type=int,help="当前可用货币")
    p.add_argument("--json",action="store_true",help="只打印紧凑决策")
    p.add_argument("--bond",action="append",help="目标盟约，如 炎=100 或 炎，可重复指定，也可填 自动")
    p.add_argument("--route",help="自动、关闭，或一条优先考虑的路线")
    p.add_argument("--previous-route",help="上一轮主线，用于评估转型")
    p.add_argument("--brief",action="store_true",help="只打印供 LLM 比较本店、刷新和上本的摘要 JSON")
    args = p.parse_args()
    if args.budget_ms < 0:
        p.error("预算不能为负")
    if args.state:
        data = [json.loads(args.state.read_text(encoding="utf-8-sig"))]
    else:
        q = json.loads(SAMPLE.read_bytes())
        if args.after:
            data = [state(q,args.after+1,True)]
        else:
            data = [state(q,r) for r in ([args.round] if args.round else range(1,16))]
    results = []
    for s in data:
        if args.route:
            s["route"]=args.route
        if args.previous_route:
            s["previousRoute"]=args.previous_route
        if args.bond:
            from stronghold.strategy.bond_goals import parse_goals
            s["bondGoals"] = parse_goals(args.bond)
        if args.brief:
            s["brief"] = True
        if args.strategy:
            s["strategy"] = args.strategy
        if args.protocol:
            s["openingProtocol"] = s["protocol"] = args.protocol
            for key in ("currentCommand","commandUsed","commandReady","commandCooldown"):
                s.pop(key, None)
        if args.scout or args.extra:
            if "groups" in s:
                p.error("该模式已给出完整出怪，请使用 --after 或未提供 groups 的 --state")
            if args.scout:
                s.setdefault("seen",{})[str(s["round"])]=args.scout
            if args.extra:
                s.setdefault("extras",{})[str(s["round"])]=args.extra
        if args.target:
            s["target"]=args.target
        if args.coins is not None:
            s["coins"]=args.coins
        if s.get("target") and "coins" not in s:
            p.error("指定目标后需要 --coins，或使用带基础收入的 --after")
        results.append(decide(s,args.budget_ms))
    if args.brief:
        from stronghold.market.market_plan import compact
        results = [compact(o) for o in results]
    if args.json or args.brief:
        print(json.dumps(results[0] if len(results)==1 else results,ensure_ascii=False,separators=(",",":")))
    elif len(results)==1:
        print(render(results[0]))
    else:
        print("个人20 · 阿米娅  |  战前已知出怪，最后一列仅在快判结束后对照")
        print("回合   累计目标    尚需新增    快判     细算扣血    原模拟扣血")
        for o,z in zip(results,q["rounds"]):
            t = o["target"]
            print(f"R{o['round']:02d}    {span(t['end']) if t else '-':10} {span(t['need']) if t else '-':10} "
                  f"{o['verdict']}       {o['detail'].get('loss','-')}           {z['battle']['loss']}")


if __name__=="__main__":
    try:
        main()
    except (KeyError,ValueError,OSError) as exc:
        sys.exit(f"无法推演，请核对输入。{exc}")
