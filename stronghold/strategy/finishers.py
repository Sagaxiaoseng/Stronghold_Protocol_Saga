"""按可用终端选择主线。这里只给路线意向，不把未部署的成员算进实际战力。"""
from stronghold.strategy.operator_traits import member_bonds


CHEN = "赤刃明霄陈"
BLAZE = "烛煌"
QIU = "仇白"
# 同等覆盖条件下的站位优先级估值。不改面板或伤害模拟。
QIU_RATIO = .5
SWIFT_TARGET = 200
MAGE = "精灵奥"
TRIO = ("精准", "灵巧", "奥术")
BRANCHES = {
    "谢拉格": ("圣聆初雪", ("凛御银灰", "雪猎", "灵知")),
    "莱塔尼亚": ("艾雅法拉", ("薇薇安娜", "折光", "纯烬艾雅法拉")),
}
MAGE_LINES = {MAGE, *(MAGE+b for b in BRANCHES)}
COURTYARD = MAGE_LINES | {"四合院"}
FIRE_LINES = {"炎灵巧", "炎迅捷", "炎"}
ALIASES = {"精灵奥谢": MAGE+"谢拉格", "精灵奥莱": MAGE+"莱塔尼亚",
           "精灵奥莱塔": MAGE+"莱塔尼亚", "炎灵": "炎灵巧", "烛煌": "炎迅捷"}


def main_plan(routes):
    if routes and routes.get("applied") and routes.get("picks"):
        return routes["picks"][0]
    return {}


def courtyard_terminals(q):
    """能在本局利用叠层的终端，按实际持牌筛选。整备区预留不算上场。"""
    if not getattr(q, "court", None) or q.s["round"] < 8:
        return {}
    available = [u for u in q.roster if not (u.get("benchOnly") or u.get("unavailable"))]
    def count(bond):
        return len({u["name"] for u in available if bond in member_bonds(u)})
    precision = count("精准") >= 3 or q.active.get("精准", 0) >= 3
    agile = count("灵巧") >= 2
    arcane = count("奥术") >= 2
    names = {u["name"] for u in available}
    result = {}
    if "维什戴尔" in names and (precision or agile or count("协防干员") >= 2):
        result["维什戴尔"] = "四合院远程终端，保留三精准或灵巧覆盖及协防选择"
    for home, (name, _) in BRANCHES.items():
        if name in names and (arcane or count(home) >= 3):
            result[name] = f"保留可用奥术或{home}叠层的首领终端"
    if "莫菲丝" in names and count("维多利亚") >= 3:
        result["莫菲丝"] = "保留能用维多利亚叠层的终端"
    return result


def qiu_fallback(q):
    """是否应该保住仇白作为当前终端。整备区能上场的火陈也要参与比较。"""
    line=main_plan(q.routes).get("name") or q.s.get("route")
    return (line in ("炎灵巧","炎","炎灵") and not any(
            u["name"]==CHEN and not (u.get("unavailable") or u.get("benchOnly")) for u in q.roster))


def mage_plan(s, route, previous, available, seen, usable):
    """三条附加盟约共享叠层班底，只选择一个有终端承接的三人阵营。"""
    roster = [u for u in s["roster"] if not u.get("benchOnly") and not u.get("unavailable")]
    owned = {u["name"] for u in roster}
    active = s["active"]
    options = []
    for bond, (carry, helpers) in BRANCHES.items():
        if carry not in available:
            continue
        members = {u["name"] for u in roster if bond in member_bonds(u)}
        present = carry in owned
        # 小羊四本、圣聆初雪五本。持有终端、现有挂件和本人上场优于仅凭 BP 选家。
        progress = (12*present + 5*any(u["name"]==carry and u.get("elite") for u in roster)
                    + 6*(carry in seen and not present) + 3*len(members.intersection(helpers))
                    + 3*(previous==MAGE+bond))
        possible = usable(bond) and s.get("maxBoard",8)>=3
        score = progress + (3 if bond=="莱塔尼亚" and s["level"]<=4 else 0)
        if possible:
            score += (2 + sum(n in available for n in helpers) + 6*(bond in active)
                      + min(6, s["layers"].get(bond,0)*.07) + 2*min(3,len(members)))
        options.append((score, bond, carry, possible, progress, members))
    if not options:
        return None
    options.sort(key=lambda x:-x[0])
    requested = [x for x in options if x[3] and route==MAGE+x[1]]
    score, bond, carry, possible, progress, members = (requested or options)[0]
    # 开局先保留四合院的选牌空间，拿到挂件或终端再分支。单有夕不会把主线切到炎。
    commit = (route in MAGE_LINES or progress or bond in active or len(members)>=2
              or (s["level"]>=4 and len(set(TRIO)&active.keys())>=2))
    line = MAGE if commit else "四合院"
    if commit and possible:
        line += bond
    names = [carry] + [x[2] for x in options if x[2]!=carry]
    seek = []
    if commit:
        seek = [carry] if carry not in owned else []
        if possible and len(members)<3 and bond not in active:
            # 只预选兼具叠层或输出作用的搭档，最后一人按实有阵容和空位另算。
            seek += [n for n in BRANCHES[bond][1] if n in available-owned and n in ("凛御银灰","薇薇安娜")]
    return dict(name=line, finishers=names, seek=seek, branch=bond if commit and possible else None,
                bonus=min(16,score*.68) if commit else 0)


def swift_plan(s, available, owned, seen, live, previous):
    """200 是选线门槛，并非必定回技。允许烛煌本人补足炎和迅捷最后一人。"""
    if BLAZE not in available:
        return None, "本局无烛煌"
    layers=s["layers"].get("迅捷",0)
    if layers<SWIFT_TARGET:
        return None, f"迅捷 {layers}/{SWIFT_TARGET}，暂不追六本烛煌"
    bodies={}
    for u in s["roster"]:
        if not u.get("unavailable") and not u.get("benchOnly"):
            bodies.setdefault(u["name"],set()).update(member_bonds(u))
    for bond,threshold in (("炎",3),("迅捷",2)):
        others=sum(bond in bonds for n,bonds in bodies.items() if n!=BLAZE)
        if not (s["active"].get(bond,0)>=threshold or others>=threshold-1):
            return None,"烛煌入场仍缺"+bond+"成员"
    if BLAZE not in owned|seen and s["level"]<5:
        return None,"尚无六阶奖励或直接购买机会"
    # 迅捷已达标后仍按实有输出选择，未见烛煌不因层数主动冲六。
    have=[n for n in (BLAZE,"风絮","仇白","W","夕") if n in owned]
    fit=(8*len(have)+16*(BLAZE in owned)+10*(BLAZE in seen)+4*(previous=="炎迅捷")
         + 6*sum(b in s["active"] for b in ("炎","迅捷"))+min(12,s["layers"].get("炎",0)*.09))
    return dict(name="炎迅捷",score=round(43+fit,1),bp=43,finishers=[BLAZE],
                goals={"炎":None,"迅捷":SWIFT_TARGET},held=have,depth=len(have)+2,
                seen=[BLAZE] if BLAZE in live&seen else [],
                seek=[BLAZE] if BLAZE in live-owned else []),None
