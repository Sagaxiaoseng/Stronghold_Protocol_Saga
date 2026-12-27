"""火陈三技能单体输出预算。按攻击事件计算，不代替整场战斗和生存模拟。"""
import argparse
from dataclasses import dataclass
from functools import lru_cache
import json

from stronghold.combat.combat_rules import PARAMS, hurt
from stronghold.core.planner import Planner, BOSS, DB, COOP, SOLO
from stronghold.strategy.finishers import CHEN
from stronghold.strategy.operator_traits import DATA


@dataclass(frozen=True)
class Setup:
    boss: str
    elite: bool = True
    seconds: float = 150
    players: int = 0  # 0 代表个人20，1~4 为联机终极存活人数
    scope: int = 0  # 0/1/2 缺少/基础/进阶
    second_scope: int = 0
    distance: float = 1
    basics: bool = True  # 实测普攻是否也能触及受击框，不能由中心距离直接推出
    uptime: float = 1  # 等效命中比例，按均匀丢伤近似
    accelerator: bool = False
    module: bool = False  # 五本精锐模组一级，+30攻，未阻挡+8攻速
    blocking: bool = False
    owner_bonus: float = 0
    kjerag: int | None = None  # 已转谢且谢实际激活，0 表示零层
    cold_share: float = 0  # 实际命中寒冷/冻结目标的比例
    swords: int = 1  # 每次剑气穿过目标的次数

    def __post_init__(self):
        if self.boss not in BOSS or self.players not in range(5) or any(k not in (0,1,2) for k in (self.scope,self.second_scope)):
            raise ValueError("检查首领编号、存活人数与狙击镜阶数")
        if self.second_scope and (not self.scope or self.accelerator):
            raise ValueError("双镜占两个装备位，不能再叠动能加速器")
        if not (0<self.uptime<=1 and 0<=self.cold_share<=1 and self.seconds>0
                and self.distance>=0 and self.swords>=0 and self.owner_bonus in (0,.05,.1)):
            raise ValueError("时间、命中比例、距离、穿过次数或自持加成越界")
        if self.kjerag is None and self.cold_share:
            raise ValueError("未转谢拉格或未激活时不计寒冷倍率")
        if self.kjerag is not None and self.kjerag<0:
            raise ValueError("谢拉格层数不能为负")


@lru_cache(None)
def enemy(boss,players):
    b=BOSS[boss]
    plan=Planner("联机终极",players=players) if players else Planner("个人20")
    e=plan.stats(b["enemy"],b["round"])
    return e,e.get("estimatedTeamHP",e["hp"])


@lru_cache(512)
def timeline(elite,agility,seconds,basics,accelerator,module_speed,swords):
    """火陈本人在灵巧覆盖内。连续时间近似，技能开关不额外重置普攻。"""
    unit=DATA[CHEN]["unit"]
    panel=unit["elite" if elite else "normal"]
    skill=unit["skill"]
    i=int(elite)
    cd,sp,duration=(skill[k][i] for k in ("cd","initSp","duration"))
    init=cd-sp
    cycle=cd+duration
    speed=panel["attackSpeed"]+13+10+agility+module_speed
    events=[]
    start=init
    while start<seconds:
        events.extend((start,"剑气") for _ in range(swords))
        start+=cycle
    time=0
    attacks=0
    while time<seconds:
        # 动能加速器每次攻击叠一次，不按三段计三次。
        aspd=min(600,speed+(2*min(60,attacks) if accelerator else 0))
        time+=panel["baseAttackTime"]*100/aspd
        if time>seconds+1e-8:
            break
        on=time>=init and (time-init)%cycle<duration
        if on or basics:
            attacks+=1
            events.append((time,"技能" if on else "普攻"))
    return tuple(sorted(events))


def simulate(setup,yan,agility):
    """按每段防抗更有利者结算。剑气用最低倍率法伤，不把共享血池乘 6%。"""
    if min(yan,agility)<0:
        raise ValueError("层数不能为负")
    e,hp=enemy(setup.boss,setup.players)
    module=setup.module and setup.elite
    base=DATA[CHEN]["unit"]["elite" if setup.elite else "normal"]["atk"]
    atk=(base+30*module)*(1+.13+.23+.009*yan+setup.owner_bonus)
    f=PARAMS[CHEN][int(setup.elite)]
    def weak(raw):
        return max(hurt(raw,"arts",e),hurt(raw,"physical",e))
    hit={"普攻":weak(atk), "技能":weak(atk*f["attack@atk_scale"]),
         "剑气":hurt(atk*f["projectile_min_atk_scale"],"arts",e)}
    scope=(1,1.30,1.50)
    mult=scope[setup.scope]*scope[setup.second_scope] if setup.distance>3 else 1
    if setup.kjerag is not None:
        mult*=1.25*(1+setup.cold_share*(.35+.01*setup.kjerag))
    events=timeline(setup.elite,agility,setup.seconds,setup.basics,setup.accelerator,
                    8 if module and not setup.blocking else 0,setup.swords)
    talent=e.get("talent",{})
    # 只实现血量触发的确定性减伤。械默认避开冲击之械方向，鳍默认已阻挡。
    threshold,scale=0,1
    if setup.boss=="boss_7":
        threshold,scale=.5,1-talent["Madness.damage_resistance"]
    elif setup.boss in ("boss_1","boss_8"):
        threshold,scale=talent["1.hp_ratio"],talent["1.damage_scale"]
    dealt=0.
    kill=None
    detail=dict.fromkeys(hit,0.)
    discarded=0
    for time,kind in events:
        for _ in range(3 if kind=="技能" else 1):
            raw=hit[kind]*mult*(scale if hp-dealt<threshold*hp else 1)
            if raw>300000:
                discarded+=1
                continue
            damage=min(hp-dealt,raw*setup.uptime)
            dealt+=damage
            detail[kind]+=damage
            if dealt>=hp:
                kill=round(time,2)
                break
        if kill is not None:
            break
    return dict(boss=e["name"],hp=hp,damage=round(dealt),share=round(dealt/hp,5),
                missing=round(hp-dealt),kill=kill,discarded=discarded,
                damageByType={k:round(v) for k,v in detail.items()})


def required_yan(setup,agility,share=1,ceiling=3000):
    """反求主输出需要独立打掉的血量。只在首段未触发30万作废前二分。"""
    if not 0<share<=1 or ceiling<0:
        raise ValueError("目标比例应在 0~1 之间，搜索上限非负")
    lo,hi=0,ceiling
    def reaches(y):
        result=simulate(setup,y,agility)
        return result["kill"] is not None if share==1 else result["damage"]>=share*result["hp"]
    # 极高谢拉格层数时单次作废会破坏单调性，按层遍历以免返回假门槛。
    if simulate(setup,ceiling,agility)["discarded"]:
        return next((y for y in range(ceiling+1) if reaches(y)),None)
    if not reaches(hi):
        return None
    while lo<hi:
        mid=(lo+hi)//2
        if reaches(mid):
            hi=mid
        else:
            lo=mid+1
    return lo


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boss",default="boss_10",choices=BOSS)
    parser.add_argument("--yan",default=301,type=int)
    parser.add_argument("--agility",default=69,type=int)
    parser.add_argument("--share",default=1.,type=float)
    parser.add_argument("--players",default=0,type=int)
    parser.add_argument("--seconds",type=float)
    parser.add_argument("--scope",default=0,type=int,choices=(0,1,2))
    parser.add_argument("--second-scope",default=0,type=int,choices=(0,1,2))
    parser.add_argument("--distance",default=1,type=float)
    parser.add_argument("--uptime",default=1,type=float)
    parser.add_argument("--swords",default=1,type=int)
    parser.add_argument("--kjerag",type=int)
    parser.add_argument("--cold-share",default=0,type=float)
    parser.add_argument("--owner-bonus",default=0,type=float)
    for arg in ("normal","skill-only","accelerator","module","blocking"):
        parser.add_argument("--"+arg,action="store_true")
    p=vars(parser.parse_args())
    p["elite"]=not p.pop("normal")
    p["basics"]=not p.pop("skill_only")
    if p["seconds"] is None:
        p["seconds"]=DB["modes"][COOP if p["players"] else SOLO]["bossDrainAt"]
    yan,agility,share=(p.pop(k) for k in ("yan","agility","share"))
    setup=Setup(**p)
    print(json.dumps(dict(setup=p,yan=yan,agility=agility,goal=share,
                          result=simulate(setup,yan,agility),
                          minYan=required_yan(setup,agility,share)),ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
