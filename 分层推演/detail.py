"""旧战斗模型的单分支适配器。输入来自 demo，独立进程可被超时终止。"""
from pathlib import Path
from importlib.util import spec_from_file_location, module_from_spec
from collections import Counter, defaultdict
import json
import sys
from estimate import equipped_name


def run(s, wave, actions):
    folder = Path(__file__).resolve().parents[1]/"个人20_阿米娅_20261223"
    spec = spec_from_file_location("amiya_battle",folder/"复算本局.py")
    game = module_from_spec(spec)
    spec.loader.exec_module(game)
    # 清空原局各轮的波次。只注入调用方选出的一个分支，随机流也按轮独立。
    game.init()
    r = game.r = s["round"]
    game.lp = s["life"]
    game.level = s.get("level",1)
    game.banned = list(s.get("bans",[]))
    game.lay = Counter(s["layers"])
    game.br = game.rng("estimate/"+str(r))
    game.plan = game.pl.Planner("个人20")
    game.waves = {r:(wave,None,None,[tuple(a) for a in actions])}
    # 悬赏已在动作表里。结算奖励记零，避免原 spawn 按 extra 再加一遍。
    game.extra = defaultdict(lambda: (None,0,0))
    for u in s["roster"]:
        name,elite = u["name"],bool(u.get("elite"))
        xy = u.get("pos")
        if not xy:
            continue
        if name not in game.inp["skills"] or name not in game.ops:
            return {"skip":"原细算模型缺少该干员技能"}
        skill = equipped_name(u)
        if skill != game.recorded_skills.get(name):
            return {"skip":f"{name}的携带技能与旧局模型不符，保留快判"}
        gear = [dict(item=e.rstrip("★"),plus=e.endswith("★")) for e in u.get("equipment",[])]
        game.army.append(dict(id=u["uid"], name=name, xy=tuple(xy), elite=elite, gear=gear,
                              skill=skill, copies=u.get("copies",1), tier=u.get("tier",1)))
    if not game.army:
        return {"skip":"无上场干员"}
    result = game.battle(s["active"],s.get("share",.75))
    return dict(loss=result["loss"], seconds=result["seconds"], count=result["planned"],
                hp=s["life"]-result["loss"], bossWin=result["bossWin"] if r>=14 else None,
                effective=sum(game.lay[b] for b in s["active"]))


if __name__ == "__main__":
    print(json.dumps(run(**json.load(sys.stdin)),ensure_ascii=False))
