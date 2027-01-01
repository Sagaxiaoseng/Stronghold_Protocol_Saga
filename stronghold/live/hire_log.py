"""每局按回合统计已确认的商店干员和额外获取，坐标点击不能自动推算成购买。"""
import json
from pathlib import Path


def tally(root, round_no, *, bought=None, counts=None, reward=None, directed=None):
    """counts 是人工核对的绝对值，以后只累计该时间点之后的脚本成交。"""
    if type(round_no) is not int or not 1<=round_no<=15:
        raise ValueError("回合数须为 1 到 15")
    path=Path(root)/"hires.jsonl"
    paid=auto=0
    extra=None
    if path.exists():
        with path.open(encoding="utf8") as f:
            for line in f:
                row=json.loads(line)
                if row["round"]==round_no:
                    paid,extra,auto=row["shopBuys"],row["extra"],row["scriptBuys"]
    if counts is not None:
        if (len(counts)!=2 or bought is not None or
                any(type(n) is not int or n<0 for n in counts)):
            raise ValueError("需填写非负整数，分别表示商店总购买数和额外获得数")
        paid,extra=counts
        if paid<auto:
            raise ValueError("总购买数低于本轮已有的脚本成交数，先核对成交记录")
    if directed and (bought or counts is not None or reward):
        raise ValueError("人工成交不能与其他招募重复记账")
    if bought or directed:
        auto+=int(bool(bought))
        paid+=1
    if reward and extra is not None:
        extra+=1
    row=dict(round=round_no,shopBuys=paid,scriptBuys=auto,extra=extra,
             hires=paid+extra if extra is not None else None)
    if bought or counts is not None or reward or directed:
        with path.open("a",encoding="utf8") as f:
            print(json.dumps(dict(row,bought=bought,**({"reward":reward} if reward else {}),
                                  **({"directed":directed} if directed else {})),ensure_ascii=False),file=f)
    return row
