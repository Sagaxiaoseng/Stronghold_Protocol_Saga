"""开局按 BP 选择自编干员。只在有禁用信息时推定候选，不改动已确认的名单。"""
from stronghold.core.board import shop
from stronghold.strategy.operator_traits import BONDS, REFERENCE, affiliations, estimate


RULES = (
    ("维什戴尔",6,(("精准","灵巧","奥术"),("精准","灵巧","谢拉格"))),
    ("莫菲丝",5,(("维多利亚",),)),
    ("赤刃明霄陈",5,(("炎",),)),
)
SKIP = {"能天使","新约能天使"}


def recommend(s):
    """先看禁用，再看预设池能否凑足不同成员，以及是否有实际的叠层来源。"""
    if s.get("bans") is None:
        return dict(op="check",review=["缺少本局禁用盟约，确认没有禁用时传 bans=[]"])
    banned={shop.resolve(n) for n in shop.parts(s.get("banned"))}
    pool=shop.Shop("个人20",6,banned_bonds=s["bans"],banned=banned & shop.PRESET.keys())
    available=[n for n,c in pool.cards.items() if c.remaining]
    checks={}
    for bond in dict.fromkeys(b for _,_,groups in RULES for group in groups for b in group):
        need=BONDS[bond]["activeCount"]
        members=[n for n in available if bond in affiliations(n)]
        sources=[]
        for n in members:
            g=estimate(n,False,{bond:need},REFERENCE,[],reference=True)
            if g["acquire"].get(bond) or g["gain"].get(bond):
                sources.append(n)
        checks[bond]=dict(usable=bond not in pool.bonds and len(members)>=need and bool(sources),
                          banned=bond in pool.bonds,members=len(members),need=need,sources=sources)
    custom={}
    routes={}
    for n,tier,groups in RULES:
        matches=["+".join(group) for group in groups if all(checks[b]["usable"] for b in group)]
        if matches and n not in banned:
            custom[n]=tier
            routes[n]=matches
    return dict(op="custom",custom=custom,routes=routes,checks=checks)


def with_opening(s):
    """允许开局前的推演使用推荐名单。显式传入 custom（包括空字典）表示已确认。"""
    if "custom" in s or s.get("bans") is None:
        return s
    selection=recommend(s)
    # 禁用的自编干员没有进入本局卡池，不能再按预设干员交给 Shop。
    banned=[n for n in shop.parts(s.get("banned")) if shop.resolve(n) in shop.PRESET]
    return dict(s,custom=selection["custom"],banned=banned,customInferred=True)
