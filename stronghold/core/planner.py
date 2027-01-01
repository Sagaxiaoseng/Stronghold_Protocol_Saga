"""卫戍协议敌情推演。只读本地 JSON，纯 Python 3.10+，可由 MaaFramework 任务导入。"""
from __future__ import annotations
from collections import Counter, defaultdict
from decimal import Decimal as D, ROUND_HALF_UP
from functools import lru_cache
from itertools import combinations
import argparse
import json
import re
import struct
import sys
import unicodedata

from stronghold.paths import DATABASE
DB = json.loads(DATABASE.read_bytes())
ENEMY, BOSS, RULE = DB["enemies"], DB["bosses"], DB["spawnRules"]
TYPES, TPL = RULE["types"], RULE["templates"]
COOP, SOLO = "mode_multi_abyss", "mode_single_20"
MODES = {"联机终极": COOP, "联机": COOP, "终极模拟": COOP, "个人20": SOLO,
         "个人": SOLO, "规程等级20": SOLO, "multi": COOP, "solo": SOLO, COOP: COOP, SOLO: SOLO}
LABELS = {**{k:k for k in TYPES}, **{v:k for k,v in TYPES.items()}}
BOSS_BY_KEY = {v["enemy"]: k for k, v in BOSS.items()}


def personal_difficulty(value):
    """实机显示的规程等级，独立于敌情估算采用的个人 20 级模型。"""
    return type(value) is int and 1 <= value <= 99

def tokens(s):
    if not s:
        return []
    if isinstance(s, (list,tuple,set)):
        return list(s)
    for name,k in PUNCTUATED:
        s=s.replace(name,k)
    return [t.strip() for t in re.split(r"[，,、；;|/\n]+", s) if t.strip()]

def norm(s):
    return re.sub(r'[\s“”「」"·，,。:：]+', '', unicodedata.normalize("NFKC",s)).lower()

PUNCTUATED = [(v["name"].strip(),k) for k,v in ENEMY.items() if any(c in v["name"] for c in "，,、；;|/")]
NAMES = defaultdict(list)
for _id, _unit in ENEMY.items():
    NAMES[norm(_unit["name"])].append(_id)

def check_round(r):
    if not isinstance(r,int) or not 1 <= r <= 15:
        raise ValueError("回合必须在 1 到 15 之间。")

def resolve(s, r=None, boss_only=False):
    if s in BOSS:
        s = BOSS[s]["enemy"]
    if s in ENEMY:
        candidates = [s]
    else:
        candidates = NAMES.get(norm(s), [])
        if not candidates and boss_only:
            candidates = [k for k in BOSS_BY_KEY if norm(s) in norm(ENEMY[k]["name"])]
    if boss_only or len(candidates) > 1 and r in (14, 15):
        matches = [k for k in candidates if k in BOSS_BY_KEY and BOSS[BOSS_BY_KEY[k]]["round"] == r]
        if matches or boss_only:
            candidates = matches
    if not candidates:
        raise ValueError(f"未找到{str(r)+'回合领袖' if boss_only else '敌人'}「{s}」。可改用完整名称或 enemy_… 编号。")
    if len(candidates) > 1:
        raise ValueError(f"「{s}」有多个编号，请指定 " + " / ".join(candidates))
    return candidates[0]

def type_key(s):
    key = LABELS.get(s.removeprefix("特训敌人·").upper())
    if not key:
        raise ValueError(f"未知特训类型「{s}」。可选 " + "、".join(TYPES.values()))
    return key

def split_count(t):
    m = re.fullmatch(r"(.+?)\s*[*×xX]\s*(\d+)",t)
    if m:
        if not 1 <= int(m[2]) <= 500:
            raise ValueError("数量超出 1–500。")
        return m[1].strip(),int(m[2])
    return t,None

def rounded(x):
    return int(x.quantize(D('1'), rounding=ROUND_HALF_UP))

def attack_interval(panel):
    """按攻速点估算普攻周期。基础攻速为零时保留特殊机制，避免虚构频率。"""
    if panel.get("baseAspd",panel["aspd"])<=0 or panel["aspd"]<=0 or panel["interval"]<=0:
        return None
    return float(D(str(panel["interval"]))*100/D(str(panel["aspd"])))

def timing(panel):
    seconds=attack_interval(panel)
    return f"{seconds:.3f}".rstrip("0").rstrip(".") if seconds is not None else "特殊"

def speed_summary(g):
    return f"攻速 +{g.get('aspdAdd',0)}   移速 +{g.get('speedMul',1)-1:.0%}"

def f32(x):
    return struct.unpack("f",struct.pack("f",x))[0]

@lru_cache(None)
def power(k):
    u = ENEMY[k]
    p = {**u["base"], **u.get("countBase",{})}
    return f32(sum(p[name]*v for name,v in zip(("hp","atk","def","res"),RULE["weights"])))

@lru_cache(None)
def count_for(template, new, original):
    """按每条部署指令算数量。数量计算使用敌人原表，战斗面板使用活动修正。"""
    low,high = RULE["limits"]
    total = f32(f32(original*power(template))/f32(ENEMY[template]["factor"]))
    each = f32(power(new)/f32(ENEMY[new]["factor"]))
    return max(low,min(high,round(f32(total/each)))) if each>0 else low

def instantiate(wave, group):
    """只展开主波。每个元组为 ID、数量、开始、间隔、路线、入口行列和来源。"""
    mapping = dict(zip("NES",group[3:]))
    for k,n,t,dt,route,row,col in DB["waves"][wave]["actions"]:
        slot = TPL.get(k)
        if slot:
            key = mapping[slot[0]]
            if ENEMY[key]["fly"] != slot.endswith("F"):
                continue
            amount = count_for(k,key,n)
            step = max(n*dt/amount,0.05*n*dt)
        else:
            key,amount,step = k,n,dt
        yield (key,amount,t,step if amount>1 else 0,route,row,col,slot or "fixed")

def constraint(items,r):
    types,counts = set(),{}
    for term in tokens(items):
        raw,num = split_count(term)
        if raw.upper() in LABELS or raw.startswith('特训敌人·'):
            if num is not None:
                raise ValueError("只给具体敌人填数量，特训类型无需数量。")
            types.add(type_key(raw))
        else:
            key = resolve(raw,r)
            if key in counts:
                raise ValueError(f"{ENEMY[key]['name']} 重复，请合成一项。")
            counts[key]=num
    if len(types)>1:
        raise ValueError(f"同一回合只有一个特训类型。请检查第 {r} 回合。")
    return types,counts

def histogram(actions):
    h=Counter()
    for key,n,*_ in actions:
        h[key]+=n
    return h

def as_actions(extra,r):
    result=[]
    for t in tokens(extra):
        name,n=split_count(t)
        if name in DB["rewardActions"]:
            k,qty,*_=DB["rewardActions"][name]
        else:
            k,qty=resolve(name,r),1
        if k in BOSS_BY_KEY:
            raise ValueError("请在领袖选项指定领袖。")
        result.append((k,n or qty,None,None,None,None,None,"extra"))
    return result

def from_state(state):
    """R15 的旧快照可能将当轮已识别的隐秘核心编号写入 boss。"""
    boss,hidden=state.get("boss",""),state.get("hidden","")
    key=BOSS_BY_KEY.get(boss,boss)
    if state.get("round")==15 and BOSS.get(key,{}).get("round")==15:
        if hidden and resolve(hidden,15,True)!=BOSS[key]["enemy"]:
            raise ValueError("隐秘核心与当前首领编号冲突，请核对预览")
        boss,hidden="",key
    return Planner(state.get("mode","个人20"),types=state.get("types",[]),
                   boss=boss,hidden=hidden,players=state.get("players"))


class Planner:
    def __init__(self,mode="联机终极",types="",boss="",hidden="",single_field=False,players=None):
        if mode not in MODES:
            raise ValueError("仅支持联机终极或个人20。")
        self.mode=MODES[mode]
        self.cfg=DB["modes"][self.mode]
        self.types=frozenset(type_key(s)for s in tokens(types))-{"SPECIAL"}
        if len(self.types)>self.cfg["drawTypes"]:
            raise ValueError(f"该模式最多选 {self.cfg['drawTypes']} 个随机特训类型。特异自动计入。")
        self.leaders={r:BOSS_BY_KEY[resolve(text,r,True)]for r,text in ((14,boss),(15,hidden)) if text}
        if players is not None and not (1<=players<=4 and (self.mode==COOP or players==1)):
            raise ValueError("联机在场人数为 1–4，个人只能填 1。")
        self.players=players
        self.field=SOLO if single_field or players==1 else self.mode
        self.anchors={}

    def calibrate(self,r,enemy,hp=None,atk=None):
        """可选校准。只接受可核对的普通单位完整面板，作用于当前及之后各轮。"""
        check_round(r)
        key=resolve(enemy,r)
        if key in BOSS_BY_KEY or any(key in row for row in DB["exclude"].values()):
            raise ValueError("领袖和排除名单单位不能用作普通成长校准。")
        if hp is None and atk is None:
            raise ValueError("请提供满生命或攻击力。")
        base=ENEMY[key]["base"]
        if r>=14:
            patches=[w for w,_,_ in self.waves(r) if key in DB["waves"][w].get("overrides",{})]
            if patches:
                if r not in self.leaders:
                    raise ValueError("校准关卡修正过的敌人时请先指定领袖。")
                base=DB["waves"][patches[0]]["overrides"][key].get("base",base)
        pairs={}
        for stat,num in (("hp",hp),("atk",atk)):
            if num is None:
                continue
            value=D(str(num))
            if not value.is_finite() or value<=0 or base[stat]<=0:
                raise ValueError("校准需要大于零的读数与基础值。")
            pairs[stat]=value/D(str(base[stat]))
        self.anchors.setdefault(r,{}).update(pairs)
        return {k:float(v) for k,v in pairs.items()}

    def _modifiers(self,r,key=None):
        check_round(r)
        hp=atk=speed=D(1)
        aspd=0
        for i,step in enumerate(self.cfg["steps"][:r],1):
            for change in (DB["effects"][step]["changes"] if step else []):
                if key is not None and key in DB["exclude"][change["exclude"]]:
                    continue
                hp*=D(str(change.get("max_hp",1)))
                atk*=D(str(change.get("atk",1)))
                aspd+=change.get("attack_speed",0)
                if "move_speed" in change:
                    speed*=1+D(str(change["move_speed"]))
            if i in self.anchors and key not in BOSS_BY_KEY and not any(key in row for row in DB['exclude'].values()):
                hp=self.anchors[i].get("hp",hp)
                atk=self.anchors[i].get("atk",atk)
        return (D(1) if key in BOSS_BY_KEY else hp),atk,aspd,speed

    def multipliers(self,r,key=None):
        """保持旧的生命、攻击二元组接口。"""
        return self._modifiers(r,key)[:2]

    def growth(self):
        rows=[]
        for i,step in enumerate(self.cfg["steps"],1):
            hp,atk,aspd,speed=self._modifiers(i)
            row=dict(round=i,effect=DB["effects"][step]["name"] if step else "无新增",
                     hp=float(hp),atk=float(atk),seconds=self.cfg["seconds"][i-1])
            # 无速度词条的个人模式维持原复盘的字段集合。
            if self.mode==COOP:
                row.update(aspdAdd=aspd,speedMul=float(speed))
            rows.append(row)
        return rows

    def stats(self,enemy,r,wave=None):
        check_round(r)
        k=resolve(enemy,r)
        u=ENEMY[k]
        leader=BOSS.get(BOSS_BY_KEY.get(k))
        if not wave and r>=14:
            b=leader if leader and leader["round"]==r else BOSS.get(self.leaders.get(r))
            if b:
                wave=b["wave"][self.field]
            else:
                choices=[v["wave"][self.field]for v in BOSS.values() if v["round"]==r]
                unique=[s for s in choices if k in DB['waves'][s].get('overrides',{})]
                if len(unique)==1:
                    wave=unique[0]
        patch=DB["waves"][wave].get("overrides",{}).get(k,{}) if wave else {}
        u={**u,**patch}
        base=u["base"]
        hp,atk,aspd,speed=self._modifiers(r,k)
        rawhp=D(str(leader["hp"][self.mode] if leader else base["hp"]))*hp
        rawatk=D(str(base["atk"]))*atk
        result=dict(base,id=k,name=u["name"],hp=rounded(rawhp),atk=rounded(rawatk),
                    hpExact=float(rawhp),atkExact=float(rawatk),hpMul=float(hp),atkMul=float(atk),
                    fly=u["fly"],rank=u["rank"],boss=bool(leader),damage=u.get("damage",[]),
                    immune=u.get("immune",[]),overridden=bool(patch))
        if self.mode==COOP:
            result.update(baseSpeed=base["speed"],baseAspd=base["aspd"],
                          aspdAdd=aspd,aspd=base["aspd"]+aspd,
                          speedMul=float(speed),speed=float(D(str(base["speed"]))*speed))
            result["effectiveInterval"]=attack_interval(result)
        if leader:
            result["bossRound"]=leader["round"]
            result["hpScope"]="个人血池" if self.mode==SOLO else "联机配置基数"
            if self.mode==COOP and self.players:
                # PRTS 记录的额外 1% 按一个配置基数的 1% 处理，单独给出估计。
                result["unadjustedTeamHP"]=result["hp"]*self.players
                result["estimatedTeamHP"]=rounded(rawhp*(D(self.players)+D("0.01")))
        for key in ("talent","skills","sp","extra"):
            if key in u:
                result[key]=u[key]
        return result

    def waves(self,r):
        if r<=13:
            yield RULE["normalMaps"][r-1],1,None
            return
        options={k:v for k,v in BOSS.items()if v["round"]==r and (r not in self.leaders or self.leaders[r]==k)}
        total=sum(v["weight"] for v in options.values())
        for key,b in options.items():
            yield b['wave'][self.field],b["weight"]/total,key

    def candidates(self,r,observation="",extra=""):
        """每种特训类型条件下的配置分布。保留没归一化的观测似然。"""
        types,counts=constraint(observation,r)
        extras=as_actions(extra,r)
        half=1 if r<=RULE['firstHalfEnd']else 2
        pool=[g for g in DB['groups'] if g[1]==half and g[2]>0 and (not types or g[0] in types)]
        sums=Counter()
        for typ,_,weight,*_ in pool:
            sums[typ]+=weight
        for wave,bp,bid in self.waves(r):
            for g in pool:
                typ=g[0]
                actions=tuple(instantiate(wave,g))+tuple(extras)
                hist=histogram(actions)
                if all(k in hist and (n is None or hist[k]==n)for k,n in counts.items()):
                    yield typ, bp*g[2]/sums[typ], wave,bid,actions

    def prior(self,r,seen,extras):
        # 对所有可能的简报等权。只为有观测的轮次扣名额，未知轮次按可交换性边缘化。
        n=self.cfg["drawTypes"]
        k=self.cfg["perType"]
        names=list(TYPES)
        states={}
        for selected in combinations([s for s in names if s!='SPECIAL'],n):
            if self.types.issubset(selected):
                counts=tuple((15-n*k) if s=='SPECIAL' else (k if s in selected else 0) for s in names)
                states[counts]=1.0
        for i,obs in sorted(seen.items()):
            if i>=r or not obs:
                continue
            likelihood=Counter()
            for typ,p,*_ in self.candidates(i,obs,extras.get(i)):
                likelihood[typ]+=p
            updated=defaultdict(float)
            for slots,prior in states.items():
                for j,num in enumerate(slots):
                    if num and likelihood[names[j]]:
                        key=slots[:j]+(num-1,)+slots[j+1:]
                        updated[key]+=prior*num*likelihood[names[j]]
            total=sum(updated.values())
            if not total:
                raise ValueError(f"第 {i} 回合与简报、波次或剩余名额冲突。请检查是否混入悬赏或召唤物。")
            states={s:p/total for s,p in updated.items()}
        weights={name:sum(s[j]*p for s,p in states.items())for j,name in enumerate(names)}
        total=sum(weights.values())
        return {t:p/total for t,p in weights.items()if p>0}

    def forecast(self,r,seen=None,extras=None,full=True):
        """按当前已知线索算指定轮次。seen 的键为回合号，值为类型或预览中已知的主波敌人。"""
        check_round(r)
        seen={int(k):v for k,v in (seen or {}).items()}
        extras={int(k):v for k,v in (extras or {}).items()}
        for i in set(seen)|set(extras):
            check_round(i)
        prior=self.prior(r,seen,extras)
        probs=defaultdict(float)
        for typ,p,wave,bid,actions in self.candidates(r,seen.get(r),extras.get(r)):
            if typ in prior:
                probs[typ,wave,bid,actions]+=prior[typ]*p
        total=sum(probs.values())
        if not total:
            raise ValueError(f"第 {r} 回合无法匹配。请核对前后半场、敌人数量、领袖和特训类型。")
        stats_cache={}
        def profile(key,wave):
            if (key,wave)not in stats_cache:
                stats_cache[key,wave]=self.stats(key,r,wave)
            return stats_cache[key,wave]
        cases=[]
        type_prob=Counter()
        enemy_prob=Counter()
        for (typ,wave,bid,acts),w in probs.items():
            p=w/total
            type_prob[TYPES[typ]]+=p
            hist=histogram(acts)
            panel=[]
            for key,num in hist.items():
                enemy_prob[key]+=p
                panel.append(dict(profile(key,wave),count=num))
            metrics=dict(count=sum(hist.values()),air=sum(v['count']for v in panel if v['fly']),
                         mobHP=sum(v["hp"]*v["count"]for v in panel if not v["boss"]),
                         bossHP=sum(v["hp"]for v in panel if v["boss"]),
                         maxAtk=max(v["atk"]for v in panel),maxDef=max(v["def"]for v in panel),
                         maxRes=max(v['res']for v in panel))
            obj=dict(type=TYPES[typ],p=p,wave=wave,boss=bid,metrics=metrics,units=panel)
            if full:
                obj["timeline"]=sorted([dict(id=k,name=ENEMY[k]["name"],count=n,
                    start=t,interval=round(dt,5)if dt is not None else None,
                    last=round(t+(n-1)*dt,5) if t is not None else None,
                    route=route,entry=[row,col] if row is not None else None,source=slot)
                    for k,n,t,dt,route,row,col,slot in acts],key=lambda a:a["start"]if a["start"]is not None else 10000)
                obj["conditional"]=DB["waves"][wave].get("conditional",{})
            cases.append(obj)
        cases.sort(key=lambda obj:(-obj["p"],obj["type"],obj["wave"]))
        metrics={}
        for key in cases[0]['metrics']:
            vals=[o["metrics"][key]for o in cases]
            metrics[key]=dict(min=min(vals),max=max(vals),mean=round(sum(v*o['p']for v,o in zip(vals,cases)),3))
        return dict(round=r,mode=self.cfg['name'],conditional=r==15,seconds=self.cfg['seconds'][r-1],
                    field="个人战场" if r<14 else "单人场" if self.field==SOLO else "双人场",
                    calibrated=any(i<=r for i in self.anchors),
                    growth=self.growth()[r-1],types=dict(type_prob.most_common()),metrics=metrics,
                    presence=dict(enemy_prob.most_common()),cases=cases)

    def simulate(self,r,seen=None,extras=None,allow_hidden=True,full=True):
        current=self.forecast(r,seen,extras,full)
        nxt=None
        if r<14 or (r==14 and allow_hidden):
            nxt=self.forecast(r+1,seen,extras,full)
        return {"current":current,"next":nxt}

def parse_history(entries):
    result={}
    for item in entries or []:
        pair=re.split(r"[:：=]",item,maxsplit=1)
        if len(pair)!=2 or not pair[0].strip().isdigit():
            raise ValueError("观测格式示例  1=飞行  或  2=妖怪*3")
        r=int(pair[0]);check_round(r)
        result[r]=tokens(result.get(r))+tokens(pair[1])
    return result

def fmt_panel(v):
    extra=f"  {v['hpScope']}"if v.get("hpScope")else ""
    if "estimatedTeamHP" in v:
        extra+=f"  全队血池估算 {v['estimatedTeamHP']:,}"
    return f"{v['name']} ×{v.get('count',1)}   生命 {v['hp']:,}  攻 {v['atk']}  防 {v['def']}  法抗 {v['res']}  攻速 {v['aspd']}  移速 {v['speed']:g}  基础间隔 {v['interval']}  估算间隔 {timing(v)}  {'空中'if v['fly']else '地面'}"+extra

def describe(x,limit):
    if x is None:
        print("已到最后一回合。")
        return
    g=x["growth"];m=x["metrics"]
    print(f"\n第 {x['round']} 回合" + ("（仅进入隐秘核心时）" if x["conditional"] else ""),
          x["mode"],x["field"],f"限时 {x['seconds']} 秒")
    print(f"普通敌人  生命 ×{g['hp']:.6f}  攻击 ×{g['atk']:.6f}  {speed_summary(g)}  |  {g['effect']}")
    print("类型概率  "+"  ".join(f"{k} {v:.1%}"for k,v in x['types'].items()))
    print(f"共 {len(x['cases'])} 种候选  总数 {m['count']['min']}–{m['count']['max']}  非领袖总生命 {m['mobHP']['min']:,}–{m['mobHP']['max']:,}")
    for o in x['cases'][:limit]:
        print(f"  {o['p']:.2%}  {o['type']}  {o['wave']}")
        for u in o["units"]:
            print("    "+fmt_panel(u))

def main():
    if hasattr(sys.stdout,"reconfigure") and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mode",default="联机终极",help="联机终极 或 个人20")
    p.add_argument("--round",type=int,default=1,help="当前回合")
    p.add_argument("--types",default="",help="简报上的随机类型，以逗号分隔")
    p.add_argument("--seen",action="append",help="可重复填入 1=飞行 或 2=妖怪*3")
    p.add_argument("--preview",help="下一回合已知敌人，支持部分名单")
    p.add_argument("--extra",action="append",help="追加的悬赏等，如 3=源石虫*2")
    p.add_argument("--boss",default="",help="第14回合领袖")
    p.add_argument("--hidden",default="",help="第15回合领袖")
    p.add_argument("--end14",action="store_true",help="不进入隐秘核心")
    p.add_argument("--single-field",action="store_true",help="联机落单使用单人场模板")
    p.add_argument("--players",type=int,help="按在场人数另给联机血池估计")
    p.add_argument("--enemy",help="只计算指定敌人面板，支持中文或 ID")
    p.add_argument("--growth",action="store_true",help="运行时计算 15 轮成长表")
    p.add_argument("--json",action="store_true",help="打印完整机器可读结果")
    p.add_argument("--top",type=int,default=3,help="文本中显示几种候选")
    a=p.parse_args()
    try:
        plan=Planner(a.mode,a.types,a.boss,a.hidden,a.single_field,a.players)
        check_round(a.round)
        if a.growth:
            obj=plan.growth()
            if not a.json:
                for v in obj:
                    print(f"{v['round']:2}  生命 ×{v['hp']:.8f}  攻击 ×{v['atk']:.8f}  {speed_summary(v)}  {v['effect']}")
                return
        elif a.enemy:
            obj=plan.stats(a.enemy,a.round)
            if not a.json:
                print(fmt_panel(obj))
                return
        else:
            seen=parse_history(a.seen)
            if any(i>a.round+1 for i in seen):
                raise ValueError("观测最多填到下一回合。")
            if a.preview:
                seen[a.round+1]=tokens(seen.get(a.round+1))+tokens(a.preview)
            obj=plan.simulate(a.round,seen,parse_history(a.extra),not a.end14)
            if not a.json:
                print("候选概率按剩余类型名额推算。时间线仅含主波与手填增援。")
                describe(obj["current"],max(1,a.top))
                describe(obj["next"],max(1,a.top))
                return
        print(json.dumps(obj,ensure_ascii=False,separators=(",",":")))
    except ValueError as exc:
        p.error(str(exc))

if __name__=="__main__":
    main()
