"""战斗测试与快速推演共用的技能参数、狂躁损伤和护甲结算。"""
from stronghold.paths import CALIBRATION as CALIBRATION_DIR
import json
from math import ceil, floor

from stronghold.strategy.operator_traits import DATA

PARAMS = json.loads((CALIBRATION_DIR/"战斗技能参数.json").read_bytes())


def burst_damage(seconds):
    """仅计满秒，目标为敌人，15 秒总计 18000 点。"""
    t = min(15,max(0,floor(seconds+1e-7)))
    return 160*t+65*t*(t+1)


def leader(enemy):
    return bool(enemy.get("boss") or enemy.get("rank") in ("BOSS","LEADER"))


def frenzy(raw,rate,elite=False,boss=False,seconds=45,bonus=0):
    """有效阻挡后持续攻击同一敌人，从部署开始计时，假设技力满自动开技能。"""
    i=int(elite)
    sk=DATA["镜匠"]["unit"]["skill"]
    effect=PARAMS["镜匠"][i]
    start=sk["cd"][i]-sk["initSp"][i]
    per=raw*(1+bonus+effect["atk"])*effect["attack@ep_damage_ratio"]
    threshold = 2000 if boss else 1000
    hits=ceil(threshold/per)
    first=start+hits/rate
    usable=min(sk["duration"][i],max(0,seconds-start))
    return dict(firstSkill=start,perHit=round(per,2),hits=hits,threshold=threshold,
                firstBurst=round(first,2),firstDamage=burst_damage(seconds-first) if usable*rate>=hits else 0)


def hurt(raw,kind,e,pen=0):
    if kind=="true":
        return raw
    if kind=="arts":
        return raw*max(.05,1-max(0,e["res"]-pen)/100)*e.get("magicRate",1)
    return max(raw*.05,raw-e["def"])*e.get("physRate",1)
