"""读取实战日志，逐轮对照联机终极模拟的准备时限。不会连接游戏。"""
import argparse
import csv
import json
import math
from pathlib import Path

from stronghold.live.loop_report import rounds
from stronghold.live.session_stats import _json_lines


def first_time(directory):
    rec=Path(directory)/"记录"
    marker=rec/"first_shop.json"
    if marker.is_file():
        data=json.loads(marker.read_text(encoding="utf8"))
        return data["time"],data["source"]
    for t,cmd in _json_lines(rec/"start.jsonl"):
        if cmd.split(";")[0].split()==["skill","1"]:
            return t,"估算，首条 R1 协议指令"
    raise ValueError("缺少首轮开店时间，请用 --first-shop 传入首轮准备开始的 Unix 时间戳")


def compare(rows, ready=()):
    from stronghold.core.planner import DB
    limits=DB["modes"]["mode_multi_abyss"]["seconds"]
    timings={e["round"]:e for e in ready if e.get("screen")=="battle"}
    result=[]
    for n,row in enumerate(rows,1):
        r=row["round"]
        if r!=n or n>len(limits) or row["screen"] in ("review","timeout","unspent"):
            raise ValueError(f"R{r} 之前缺少完整观战区间，不能把战斗时间算进准备期")
        delta=round(row["operation"]-limits[r-1],3)
        confirmation=timings.get(r,{})
        result.append(dict(row,limit=limits[r-1],delta=delta,overtime=delta>0,
                           readySeconds=confirmation.get("seconds"),readyClicks=confirmation.get("clicks")))
    return result


def export(directory,first_shop=None):
    root=Path(directory)
    start,source=first_time(root) if first_shop is None else (first_shop,"手动指定")
    if not math.isfinite(start) or start<0:
        raise ValueError("准备开始时间无效")
    ready=root/"记录"/"ready.jsonl"
    rows=compare(rounds(root,start),_json_lines(ready) if ready.exists() else ())
    if not rows:
        raise ValueError("没有完整的开战与观战记录")
    path=root/"逐回合准备时间.csv"
    with path.open("w",encoding="utf-8-sig",newline="") as stream:
        out=csv.writer(stream)
        out.writerow(["回合","准备秒","联机终极模拟秒","超出秒（负数为余量）","超时",
                      "其中开战确认秒","准备点击","战斗观测秒","脚本输入","准备输入","脚本执行秒",
                      "准备起点依据","观战结束画面"])
        for row in rows:
            out.writerow([row["round"],row["operation"],row["limit"],row["delta"],
                          "是" if row["overtime"] else "否",row["readySeconds"],row["readyClicks"],
                          row["battle"],row["auto"],row["inputs"],row["script"],
                          source if row["round"]==1 else "上轮观战结束",row["screen"]])
    return rows


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    parser.add_argument("--first-shop",type=float)
    args=parser.parse_args()
    data=export(args.directory,args.first_shop)
    print(args.directory/"逐回合准备时间.csv")
    print(f"准备 {sum(r['operation'] for r in data):.1f} 秒，超时 {sum(r['overtime'] for r in data)}/{len(data)} 回合")
