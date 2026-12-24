"""分层推演命令行。默认只做快判，--budget-ms 为每轮总决策软预算。"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter

from board import ROOT, planner
from estimate import plan, MID, SAFE, RISK, LIMIT

SAMPLE = ROOT/"个人20_阿米娅_20261223"/"本局数据.json"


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
        s.get("closed") or "阿米娅" not in s.get("protocol","") or s.get("scale",1.1)!=1.1 or
        s.get("limit",LIMIT[s["round"]])!=LIMIT[s["round"]]):
        return {"skip":"原细算模型仅适用于个人20、阿米娅、原始 m04 与默认面板和时限"}
    if s["round"]>=14 and wave not in ("h07_06_s","h08_02_s"):
        return {"skip":"未适配该领袖"}
    if any(a[2] is None or a[3] is None or a[5] is None for a in actions):
        return {"skip":"额外怪时序未知"}
    roster = [dict(u,pos=out["positions"].get(f"{u['name']}#{u['uid']}")) for u in s["roster"]]
    data = json.dumps(dict(s=dict(s,roster=roster),wave=wave,actions=actions))
    try:
        proc = subprocess.run([sys.executable,"-B","-X","utf8",str(Path(__file__).with_name("detail.py"))],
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
    text.append(f"{o['cases']} 个候选波次，分支权重为宽裕 {m[SAFE]:.1%} / 临界 {m[MID]:.1%} / 高危 {m[RISK]:.1%}。")
    if o["flags"]:
        text.append("需留意 " + "、".join(o["flags"]))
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
    source.add_argument("--example",action="store_const",const=Path(__file__).with_name("示例输入.json"),
                        dest="state",help="读取同目录的示例输入")
    p.add_argument("--budget-ms",type=int,default=0,help="每轮软预算，默认不启用细算")
    p.add_argument("--scout",help="预测目标轮的侦察信息，例如 致命 或 雪怪小队")
    p.add_argument("--extra",help="额外敌人，按原推演器语法填写，例如 深池方阵步兵")
    p.add_argument("--target",help="D 牌目标干员")
    p.add_argument("--coins",type=int,help="当前可用货币")
    p.add_argument("--json",action="store_true",help="只打印紧凑决策")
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
    if args.json:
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
