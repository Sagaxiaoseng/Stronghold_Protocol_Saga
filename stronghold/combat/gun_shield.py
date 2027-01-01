"""隐秘铳的 SP14 元素盾。仅为六炎排阵筛选，不改写本体或其他分身的减伤。"""
from collections import Counter
from functools import lru_cache
from math import ceil, dist, floor

from stronghold.combat.estimate import fighter
from stronghold.core.board import planner, role

SHARD = "enemy_9019_actrpb"
ELEMENTS = 5       # 随机池分布未知，按最多五种独立元素条估算
THRESHOLD = 1000   # SP14 是精英
HIT_SHARE = .5     # 给转火、杂兵和攻击前摇留余量，非游戏参数

# h08_02_s 的原始巡逻节点（列、行），和离线回放共用。
PATROL = {
    "enemy_9017_achunt_2": [(7,1),(1,1)],
    "enemy_9018_actrpa": [(7,1),(7,4),(1,1)],
    SHARD: [(7,4),(1,1),(7,1)],
    "enemy_9020_actrpc": [(1,1),(7,1),(7,4)],
}


def patrol_cell(key, start, travel):
    nodes = PATROL[key]
    i = 0
    while True:
        end = nodes[i % len(nodes)]
        step = dist(start, end)
        if step and travel <= step:
            return tuple(round(a+(b-a)*travel/step) for a,b in zip(start,end))
        travel -= step
        start = end
        i += 1


def shield_window(s, p, options, leader):
    """所有可能波次均确认隐秘铳和元素盾才试排。首轮末日布道后不外推。"""
    gun = planner.BOSS["boss_9"]
    protocol = s.get("protocol") or ""
    if (s["round"] != gun["round"] or not leader or leader["key"] != gun["enemy"]
            or s.get("uncertain") or protocol.startswith("望") or "黑白相易" in protocol):
        return None
    spawns = set()
    for _,_,wave,actions in options:
        if wave not in gun["wave"].values() or not any(a[0]==gun["enemy"] and a[1] for a in actions):
            return None
        shard = [a for a in actions if a[0]==SHARD and a[1]]
        if len(shard)!=1 or shard[0][1]!=1 or shard[0][4:7]!=(2,3,8):
            return None
        spawns.add((wave, shard[0][2]))
    if len(spawns)!=1:
        return None
    wave, spawn = spawns.pop()
    stats = p.stats(SHARD, s["round"], wave)
    skills = p.stats(gun["enemy"], s["round"], wave)["skills"]
    recall = next((k["initCooldown"] for k in skills if k["prefabKey"]=="2"), 0)
    if recall <= spawn or stats["rank"]!="ELITE":
        return None
    cells = Counter(patrol_cell(SHARD, (8,3), (tick+.5)*.25*stats["speed"])
                    for tick in range(floor((recall-spawn)*4)))
    return dict(seconds={pt:n*.25 for pt,n in cells.items()}, recall=recall,
                duration=stats["talent"]["1.regenerate_duration"])


def yan_projection(window, s, board, units, active, attackers, boxes):
    """缓存每个朝向的常态普攻。调和只凑人数，不把非炎干员算作元素来源。"""
    state = dict(s, active=active)
    sources = [i for i in sorted(attackers) if role(units[i])["branch"] not in
               ("解放者","阵法术师","吟游者")]

    @lru_cache(None)
    def attacks(i, pose):
        seconds = sum(window["seconds"].get(pt, 0) for pt in boxes[i,pose])
        if not seconds:
            return 0, 0
        u = dict(units[i], pos=pose[0], facing=pose[1])
        stats = fighter(u, state, board, [u])  # 只计自身可保证的灵巧，不预支相邻加速或技能
        hits = floor(seconds * stats["rate"] * HIT_SHARE)
        return hits, floor(u.get("currentAtk",stats["atk"]) * .2)

    def evaluate(poses, explain=False):
        total = peak = 0
        details = []
        for i in sources:
            hits, ep = attacks(i, poses[i])
            if hits and ep:
                total += hits * ep
                peak = max(peak, ep)
                if explain:
                    details.append(dict(uid=i, hits=hits, epPerHit=ep))
        # 同一击只落一条。即使五种均摊，至少有一条达到总量的 1/5。
        lower = max(peak, ceil(total / ELEMENTS))
        if explain:
            return dict(target="SP14", canBreak=lower>=THRESHOLD, threshold=THRESHOLD,
                        projectedBar=lower, hits=details, beforeSec=window["recall"],
                        disabledSec=window["duration"])
        return 20 if lower>=THRESHOLD else -120+80*lower/THRESHOLD

    return evaluate
