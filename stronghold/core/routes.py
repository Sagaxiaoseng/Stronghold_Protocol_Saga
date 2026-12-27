"""关卡坐标转成本方 7×4 局部坐标。飞行沿独立检查点，地面受阻挡物影响。"""
import json
from functools import lru_cache
from stronghold.paths import RULES_DIR

TABLE=json.loads((RULES_DIR/"行进路线.json").read_text("utf-8"))
TILES={k:v["tiles"] for k,v in TABLE["maps"].items()}


@lru_cache(None)
def flight(wave, route, lane):
    ref=TABLE["routes"].get(wave,{}).get(str(route))
    nodes=TABLE["flights"].get(ref)
    if not nodes or nodes[0][1]!=(4 if lane=="上" else 1):
        return ()  # 未侦察到具体路线时不虚构检查点
    path=[tuple(nodes[0])]
    for u,v in nodes[1:]:
        x,y=path[-1]
        length=max(abs(u-x),abs(v-y))
        for i in range(1,length+1):
            path.append((round(x+(u-x)*i/length),round(y+(v-y)*i/length)))
    return tuple(path)


def contacts(paths, at, blocking, tanks):
    """逐路取实际会接敌的第一格，后方近战不能掩盖前置后排。"""
    result={}
    for g,path in paths.items():
        for j,p in enumerate(path[1:-1],1):
            uid=at.get(p)
            if uid in blocking:
                result[g]=(uid, path[j-1], uid in tanks, j)
                break
    return result
