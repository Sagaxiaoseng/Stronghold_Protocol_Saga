"""从 Pilot 成对的起止记录审计实际输入，坐标类别只用于复盘，不驱动游戏。"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re

from stronghold.live.session_stats import _json_lines, _source, summarize


LABELS = {
    "card": "商店选牌和确认（含零费奖励）",
    "position": "部署、调位、撤回和选向",
    "sale": "整备区选人和卖出按钮",
    "tab": "收起与展开商店",
    "refresh": "手动刷新",
    "ready": "准备",
    "unspent": "余款弹窗取消区域",
    "gear": "装备拖动和使用尝试",
    "opening": "开局与 BP",
    "upgrade": "调度中心升级",
    "decision": "悬赏或机密商店选择",
    "skill": "策略指令",
    "freeze": "冻结和解冻",
    "inspect": "预览、点开详情及返回",
    "other": "未细分或混合命令",
    "blocked": "未发出输入的指定批次",
}


def _kind(token, following, phase):
    """以 1152×720 为基准。选人后紧接售出才把两次输入归入出售。"""
    if phase == 0:
        return "opening"
    name = token.split()[0]
    if not name.isdigit():
        return {"skill": "skill", "ready-reviewed": "ready", "fight":"ready", "sellplan":"sale", "place": "position",
                "equip": "gear", "replace": "gear", "confirmgear": "gear"}.get(name, "other")
    x, y, *tail = map(int, token.split())
    if tail:
        return "gear" if 470 <= y <= 510 and 470 <= x <= 875 else "position"
    if (token == "575 286" or
            (190 <= x <= 960 and 550 <= y <= 590 and following == "575 286")):
        return "sale"
    if 1030 <= x <= 1100 and y >= 664:
        return "tab"
    if 1018 <= x <= 1135 and 75 <= y <= 110:
        return "ready"
    if 270 <= x <= 290 and 450 <= y <= 465:
        return "unspent"
    if 1080 <= x <= 1110 and 490 <= y <= 523:
        return "refresh"
    if 935 <= x <= 975 and 490 <= y <= 523:
        return "freeze"
    if y in range(655, 674) and min(abs(x-k) for k in (168, 300, 428)) <= 12:
        return "upgrade"
    if (min(abs(x-k) for k in (277, 410, 541, 673, 803, 935)) <= 12
            and (596 <= y <= 623 or 664 <= y <= 687)):
        return "card"
    if (abs(y-358) <= 9 or abs(y-460) <= 9) and min(abs(x-k) for k in (305, 576, 876)) <= 14:
        return "decision"
    if ((800 <= x <= 850 and y < 40) or (190 <= x <= 960 and 550 <= y <= 590)
            or (800 <= x <= 944 and 284 <= y <= 510) or (1030 <= x <= 1080 and 150 <= y <= 225)
            or (650 <= x <= 680 and 483 <= y <= 510)):
        return "inspect"
    return "other"


def _split(cmd, delta, phase):
    if not delta:
        return {"blocked": 0}
    actions = [t.strip() for t in cmd.split(";") if t.strip() and _source(t.strip(), 1) == "directed"]
    # 坐标命令逐条发送，中途取消时后缀不得计入。具名指令内部可能有多次核验点击。
    if any(not a.split()[0].isdigit() for a in actions):
        if len(actions) == 1:
            return {_kind(actions[0], "", phase): delta}
        if any(a.split()[0] not in ("skill", "ready-reviewed") and not a.split()[0].isdigit()
               for a in actions) or delta != len(actions):
            return {"other": delta}
    if delta > len(actions):
        return {"other": delta}
    actual = actions[:delta]
    return Counter(_kind(a, b, phase) for a, b in zip(actual, actual[1:]+[""]))


def audit(directory):
    """按实际输入差额拆分。有逐批时长，混合批次的分类秒数仅为估算。"""
    root = Path(directory)
    records = root/"记录" if (root/"记录").is_dir() else root
    session = records.parent
    stats = summarize(records)
    starts = list(_json_lines(records/"start.jsonl"))
    ends = list(_json_lines(records/"end.jsonl"))
    prev = ends.pop(0)[4] if ends[0][2] == "open" else None
    marker = session/"round_markers.json"
    marks = json.loads(marker.read_text(encoding="utf-8-sig")) if marker.is_file() else []
    categories, rounds, watch, automatic = {}, {}, [], {}
    ready_rows=list(_json_lines(records/"ready.jsonl")) if (records/"ready.jsonl").exists() else []
    waits=list(_json_lines(records/"watch.jsonl")) if (records/"watch.jsonl").exists() else []
    for (start, cmd), (stop, stamp, _, _, count, _) in zip(starts, ends):
        phase = max([r for r, t in marks if start >= t] or [0]) if marks else -1
        delta = count-prev if prev is not None else 0
        prev = count
        seconds = stop-start
        source = _source(cmd, delta)
        r = rounds.setdefault(phase, dict(inputs=0, auto=0, directed=0, detail=Counter()))
        r["inputs"] += delta
        if cmd=="auto fight" or cmd.split()[0] in ("fight","ready-reviewed"):
            for t0,t1,token,_ in waits:
                if token==cmd and start<=t0<=t1<=stop:
                    seconds-=t1-t0
                    watch.append(dict(cmd=cmd,stamp=stamp,seconds=round(t1-t0,3)))
            if source=="directed" and delta==2 and any(
                    start<=row["time"]<=stop and row["clicks"]==2 for row in ready_rows):
                r["auto"]+=1
                delta-=1
        if source == "autonomous":
            r["auto"] += delta
            entry = automatic.setdefault(cmd, dict(batches=0, inputs=0, noInput=0))
            entry["batches"] += 1
            entry["inputs"] += delta
            entry["noInput"] += int(not delta)
        if re.fullmatch(r"watch \d+(?: [\d.]+)?", cmd.strip()):
            watch.append(dict(cmd=cmd, stamp=stamp, seconds=round(seconds, 3)))
        if source != "directed":
            continue
        r["directed"] += delta
        parts = _split(cmd, delta, phase)
        r["detail"].update(parts)
        for key, n in parts.items():
            entry = categories.setdefault(key, dict(inputs=0, batches=0, seconds=0., exactSeconds=0.))
            entry["inputs"] += n
            entry["batches"] += 1
            entry["seconds"] += seconds*(n/delta if delta else 1)
            if len(parts) == 1:
                entry["exactSeconds"] += seconds
    if sum(v["inputs"] for v in categories.values()) != stats["bySource"]["directed"]["inputs"]:
        raise ValueError("细分输入与总表不符")
    for row in categories.values():
        for key in ("seconds","exactSeconds"):
            row[key] = round(row[key], 3)
    reviews = Counter()
    if (session/"rolls.jsonl").is_file():
        last = {e["id"]: e["decision"] for e in _json_lines(session/"rolls.jsonl") if e.get("decision")}
        reviews.update(d["op"] for d in last.values())
    orders = []
    for path in sorted((session/"计划").glob("R*_*.json")):
        order = json.loads(path.read_text(encoding="utf-8-sig")).get("plan", {}).get("orders")
        if order:
            orders.append(dict(round=order.get("round"), maxTrades=order.get("maxTrades")))
    return dict(session=session.name, totals=stats, categories=categories, rounds=rounds, watch=watch,
                automatic=automatic, lastDecisions=reviews, orders=orders)


def markdown(data):
    stats = data["totals"]
    total = stats["inputs"]
    direct = stats["bySource"]["directed"]
    auto = stats["bySource"]["autonomous"]
    lines = ["# 实战自动化输入审计", "",
             f"对局 `{data['session']}` 记录 {total} 次 Maa 输入。脚本自主 {auto['inputs']} 次，"
             f"模型指定 {direct['inputs']} 次。脚本自主批次耗时 {auto['seconds']:.2f} 秒，"
             f"指定操作批次耗时 {direct['seconds']:.2f} 秒。", "",
             "## 指定操作拆分", "",
             "| 操作区域 | 输入 | 占指定输入 | 涉及批次 | 分类秒数（估算） |",
             "|---|---:|---:|---:|---:|"]
    for key, info in sorted(data["categories"].items(), key=lambda x: -x[1]["inputs"]):
        count = info["inputs"]
        pct = f"{count/direct['inputs']:.2%}" if direct["inputs"] else "—"
        lines.append(f"| {LABELS[key]} | {count} | {pct} | {info['batches']} | {info['seconds']:.2f} |")
    lines += ["", "输入取 Maa 计数器差值。坐标按 1152×720 界面归类，代表操作意图，不代表一定生效。"
              "中断的坐标批次只计已发出的前缀。混合批次按实际输入次数分摊整批耗时，含批内等待。"
              "同一批可涉及多类，批次数不可相加。命令间空档无法分离出模型思考时间。", "",
              "## 脚本执行情况", "",
              "| 命令 | 批次 | 其中零输入 | 实际输入 |", "|---|---:|---:|---:|"]
    for key, entry in data["automatic"].items():
        lines.append(f"| `{key}` | {entry['batches']} | {entry['noInput']} | {entry['inputs']} |")
    orders = data["orders"]
    if orders:
        zero = sum(o["maxTrades"] == 0 for o in orders)
        lines += ["", f"归档 {len(orders)} 份订单，其中 {zero} 份明确把周转次数上限设为 0。"]
    if data["lastDecisions"]:
        tally = "、".join(f"`{k}` {v} 批" for k,v in data["lastDecisions"].items())
        lines += ["", f"各商店批次最后一条决策为 {tally}。决策仍需和成交回执区分。"]
    if -1 not in data["rounds"]:
        lines += ["", "## 按回合归因", "",
                  "| 回合 | 自主 | 指定 | 选牌确认 | 售出 | 店面开关 | 刷新锁定 | 调位选向 | 其余指定 |",
                  "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for phase, r in data["rounds"].items():
            d = r["detail"]
            n = [d["card"], d["sale"], d["tab"], d["refresh"]+d["freeze"], d["position"]]
            row = [f"R{phase}" if phase else "开局", r["auto"], r["directed"], *n, r["directed"]-sum(n)]
            lines.append("| " + " | ".join(map(str, row)) + " |")
        lines += ["", "按命令开始时间匹配本局 round_markers.json。缺少边界文件时不拆分回合。"]
    return "\n".join(lines)+"\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="单局目录或其中的记录子目录")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    data = audit(args.directory)
    print(json.dumps(data, ensure_ascii=False, indent=2) if args.json else markdown(data))


if __name__ == "__main__":
    main()
