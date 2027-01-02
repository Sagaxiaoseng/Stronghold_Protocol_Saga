"""洛洛维候选阵容的穿装、休整末结算和直接共享。未开技的共享仅作站位潜力。"""
from stronghold.core.board import DIRECTIONS
from stronghold.strategy.operator_traits import equipment_names
from stronghold.strategy.victoria import VI, AG, GUARD, J, M, W, S, STAINLESS, KNIFE, SPEED, TONIC, worn


def adjacent(a,b,diagonal=True):
    x,y=abs(a[0]-b[0]),abs(a[1]-b[1])
    return (max(x,y) if diagonal else x+y)==1


class Formation:
    def __init__(self,s,units,bonds,rank):
        self.r=s["round"]
        self.layers=s["layers"]
        self.bonds=bonds
        self.rank=rank
        self.kits={i:worn(u.get("equipment")) for i,u in units.items()}
        self.equipped={i for i,n in self.kits.items() if n}
        self.victorians={i for i,b in bonds.items() if VI in b}
        self.names={i:u["name"] for i,u in units.items()}
        self.morphis={i for i,n in self.names.items() if n==M}
        self.jessica={i for i,n in self.names.items() if n==J}
        self.saria={i for i,n in self.names.items() if n==S}
        self.white={i for i,n in self.names.items() if n==STAINLESS}
        self.forge=bool(set(equipment_names(s.get("inventory")))&{KNIFE,SPEED,TONIC})
        self.turrets={tuple(p) for p in s.get("ironTurrets",[]) if isinstance(p,(list,tuple)) and len(p)==2}

    def terminal(self,ids):
        return max(self.morphis.intersection(ids),
                   key=lambda i:(self.rank[i],self.kits[i].count(KNIFE),len(self.kits[i]),-i),default=None)

    def team_score(self,ids,have):
        """粗筛只奖励已穿装和可激活的效果。站位可行性留给 Layout。"""
        equipped=len(ids&self.equipped)
        home=have[VI]>=3
        guard=have[GUARD]>=2
        score=potential=0
        for i in ids&self.jessica:
            amount=2*self.rank[i]*equipped
            score+=amount*(1.35*home+.7*guard)*(1 if self.r<15 else .6)
            if home or guard:
                score+=12
                if ids&self.saria:
                    potential=max(potential,amount*(home+.6*guard))
        if self.r<15 and ids&self.white:
            score+=8+15*self.forge
        main=self.terminal(ids)
        if main is not None:
            score+=12+7*self.kits[main].count(KNIFE)+12*home
            if have[AG]>=2:
                score+=15
            if have[VI]>=6:
                potential+=6*len((ids&self.victorians&self.equipped)-{main})
        return score,potential


def prefer_copy(verified, current, team):
    """只在同一组人、相同风险档里微调。高危质量差不得超过五个百分点。"""
    risk, score, old, members, path, report = current
    def copied(a):
        return sum(sum(x["gain"].values()) for x in a["copyLayers"] if x["target"] in team.jessica)
    ids = {u["uid"] for u in members}
    base = copied(old)
    best = current
    for row in verified:
        severity, value, trial, roster, steps, forecast = row
        if (severity>risk+.05 or forecast["verdict"]!=report["verdict"] or value<=score
                or len(steps)>len(path) or {u["uid"] for u in roster}!=ids or copied(trial)<=base):
            continue
        support = trial.get("laneSupport") or {}
        if (trial["unblocked"] or trial["backlineFirst"] or trial["uncoveredStops"]
                or trial["terrain"]["unsafe"] or trial["routeRisks"]
                or (support.get("ground") or {}).get("unhealedFront")
                or ((old.get("laneSupport") or {}).get("air") or {}).get("end") and not (support.get("air") or {}).get("end")
                or any(not x["block"] for x in trial["sariaDefense"])
                or not trial["victoria"]["hit"] or not trial["victoria"]["agile"]):
            continue
        if value - 100*max(0,severity-risk) > best[1] - 100*max(0,best[0]-risk):
            best = row
    return best


class Layout:
    """在同一组人内预计算不随朝向变化的量，避免排阵内循环逐次查询装备和特质。"""
    def __init__(self,team,ids,active,copies):
        self.team=team
        self.main=team.terminal(ids)
        self.active=active
        self.worn=len(ids&team.equipped)
        self.sources=sorted((team.victorians&ids)-{self.main})
        self.agile=sorted(i for i in ids if AG in team.bonds[i])
        self.gains={}
        for j in sorted(ids&team.jessica):
            gains={b:2*team.rank[j]*self.worn for b in (VI,GUARD) if b in active and self.worn}
            self.gains[j]=gains
            for i in team.saria&ids:
                if gains:
                    copies[i,j]=gains
        self.sharing=active.get(VI,0)>=6 and self.main is not None
        self.weight={}
        for i in self.sources:
            gear=team.kits[i]
            self.weight[i]=min(32,7*len(gear)+sum(7 for n in gear if n in (KNIFE,SPEED,TONIC)
                or n.endswith("维式重锤") and n!="维式重锤"))
        self.late=team.r>=14

    def paired(self,m,legal,pinned,place_pair,quality):
        """联动搜索。操作者与被复制人同时移动，仍由整队的阻挡、治疗和射程决定是否采用。"""
        best=m
        for i in sorted(self.team.saria & m.keys()):
            if not self.gains or not any(self.gains.values()):
                continue
            for j in self.gains:
                options=((((x-dx,y-dy),face),((x,y),direction))
                         for x,y in legal[j] for face,(dx,dy) in DIRECTIONS.items()
                         if (x-dx,y-dy) in legal[i] for direction in DIRECTIONS)
                best=max([best,*place_pair(best,i,j,options,legal,pinned)],key=quality)
        return best

    def relay(self, poses, legal, pinned, fronts, guards, place_pair, quality):
        """复制者与杰西卡各守一路时，再试一名挡位接防，让两人靠在一起。"""
        if not guards or not self.worn or self.late:
            return
        best, top = None, quality(poses)
        for i in sorted(self.team.saria & poses.keys()):
            for j, gains in self.gains.items():
                if not gains or {i,j} & pinned:
                    continue
                (x,y), face = poses[i]
                dx,dy = DIRECTIONS[face]
                if (x+dx,y+dy) == poses[j][0]:
                    continue
                for anchor, moving in ((i,j), (j,i)):
                    pos, direction = poses[moving]
                    (ax,ay), old_face = poses[anchor]
                    if pos not in guards or (ax,ay) not in guards:
                        continue
                    for k in sorted(fronts - pinned - {i,j}):
                        if pos not in legal[k] or poses[k][0] not in legal[moving]:
                            continue
                        trial = poses.copy()
                        trial[moving] = (poses[k][0], direction)
                        trial[k] = (pos, direction)
                        for d,(dx,dy) in DIRECTIONS.items():
                            pair = (((ax,ay),d), ((ax+dx,ay+dy),direction)) if anchor==i else (
                                ((ax-dx,ay-dy),d), ((ax,ay),old_face))
                            for linked in place_pair(trial,i,j,[pair],legal,pinned):
                                # 第四名被挪动的干员若延续旧朝向，可能丢掉整条射线。
                                displaced = next((a for a in linked if a not in (i,j,k)
                                                  and linked[a][0] != poses[a][0]), None)
                                variants = [linked]
                                if displaced is not None:
                                    dest = linked[displaced][0]
                                    variants.extend({**linked, displaced:(dest,d)} for d in DIRECTIONS
                                                    if d != linked[displaced][1])
                                for candidate in variants:
                                    score = quality(candidate)
                                    if score > top:
                                        best, top = candidate, score
        return best

    def score(self,m,area,reached,ground,all_tiles,air_dps,explain=False):
        team=self.team
        main=self.main
        score=0
        close=[]
        ready=[]
        aura=False
        if main is not None:
            pos=m[main][0]
            aura=AG in self.active and any(i==main or adjacent(pos,m[i][0],team.layers.get(AG,0)>=40)
                                            for i in self.agile)
            if AG in self.active and team.layers.get(AG,0):
                score+=14 if aura else -21
            if main not in reached and (ground or all_tiles):
                score-=108 if self.late else 35
            if self.sharing:
                for i in self.sources:
                    if not adjacent(pos,m[i][0]):
                        continue
                    close.append(i)
                    # 攻回干员和依赖目标的技能需要有可打的目标。已确认的铁钳号也可用。
                    targets=all_tiles if i in air_dps else ground
                    hits=bool(area[i]&targets or area[i]&team.turrets)
                    if self.weight[i] and hits:
                        ready.append(i)
                    gain=self.weight[i]
                    if team.names[i]==W and team.rank[i]==2 and "独行" in self.active:
                        gain*=1.2
                    if team.names[i] in ("慕斯",W) and not hits:
                        gain=0
                    score+=2+gain*(1 if hits else .4)
                score*=1 if self.late else .7
        if not explain:
            return score,None
        return score,dict(main=main,hit=main in reached,agile=aura,wearers=self.worn,
                          jessica=[dict(uid=i,gain=g) for i,g in self.gains.items()],
                          sharing=self.sharing,neighbors=close,armedInRange=ready,
                          duration=min(200,30+.1*team.layers.get(VI,0)) if self.sharing else 0,
                          knives=team.kits[main].count(KNIFE) if main is not None else 0)
