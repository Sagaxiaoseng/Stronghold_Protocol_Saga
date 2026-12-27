"""从本地游戏表导出实测携带技能的战斗参数，不导出未携带技能和说明原文。"""
from stronghold.paths import CALIBRATION
import argparse
import json
from pathlib import Path

from stronghold.strategy.operator_traits import DATA

KEYS = {"atk","def","max_hp","attack_speed","base_attack_time","block_cnt","magic_resist_penetrate_fixed",
        "atk_scale","attack@atk_scale","attack@atk_scale_s3","attack@ep_damage_ratio","damage_resistance",
        "attack@max_target","max_target","attack@heal_scale","damage_per_second","attack@cnt",
        "attack@trigger_time","projectile_min_atk_scale"}


def extract(folder):
    chars = json.loads((folder/"character_table.json").read_bytes())
    skills = json.loads((folder/"skill_table.json").read_bytes())
    rows = {}
    for name,item in DATA.items():
        u = item["unit"]
        skill = u.get("skill")
        if not skill:
            continue
        ids = [a["skillId"] for a in (chars.get(u["id"]) or {}).get("skills",[])]
        if name=="阿米娅（医疗）":
            ids = ["skchr_amiya3_2"]
        table = next(skills[k]["levels"] for k in ids if k and skills[k]["levels"][0]["name"]==skill["name"])
        levels = []
        for i,index in enumerate((3,6)):
            row = table[index]
            if skill.get("cd") or skill.get("spCost"):
                cost = (skill.get("cd") or skill.get("spCost"))[i]
                if row["spData"]["spCost"]!=cost:
                    raise ValueError(f"{name}技力不一致")
            flags = {k:v for k,v in (
                ("arts","伤害类型变为法术" in row["description"]),
                ("true","伤害类型变为真实" in row["description"]),
                ("hits",3 if "3连射" in row["description"] else 2 if "2连击" in row["description"] else 0))
                     if v}
            levels.append({**{a["key"]:round(a["value"],5) for a in row["blackboard"]
                               if a["key"] in KEYS and a["value"] is not None},**flags})
        rows[name] = levels
    return rows


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder",type=Path)
    data=extract(p.parse_args().folder)
    lines=[json.dumps(n,ensure_ascii=False)+":"+json.dumps(v,ensure_ascii=False,separators=(",",":"))
           for n,v in data.items()]
    (CALIBRATION/"战斗技能参数.json").write_text("{\n"+",\n".join(lines)+"\n}\n",encoding="utf8")
    print(len(data))
