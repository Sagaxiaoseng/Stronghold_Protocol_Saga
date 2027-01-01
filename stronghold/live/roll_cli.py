"""离线预览分档。仅 --execute 使用已经就绪的 Maa 会话。"""
from stronghold.paths import LOCAL
from stronghold.core.planner import personal_difficulty
import argparse
import json
from pathlib import Path
from stronghold.market.roll_policy import prepare,decide,names
from stronghold.market.coin_budget import budget


def summary(state,order):
    p=prepare(state,order)
    obs=dict(state,screen="shop")
    action=decide(p,obs,preview=True)
    report=dict(round=p["round"],mode=p["mode"],coins=p["coins"],risk=p["combat"]["verdict"],
                shop=[p["table"].get(n,n) for n in names(state.get("store") or [])],next=action)
    if order.get("batch"):
        report["adjustments"]=order.get("adjustments",[])
        report["localWeights"]={n:v["localWeight"] for n,v in p["table"].items() if "localWeight" in v}
    if p["coinAmounts"]:
        report["coinBudget"]=budget(p["coins"],p["coinAmounts"],p["orders"].get("reserve",0))
    if "agilityWarning" in p["combat"]:
        report["agilityWarning"]=p["combat"]["agilityWarning"]
    if p["vision"]["message"]:
        report["vision"]=p["vision"]["message"]
    if p["gaps"] or p["pending"]:
        report.update(gaps=p["gaps"],pending=p["pending"])
    if p["recruitGear"]:
        report["recruitGear"]=p["recruitGear"]
    if action["op"] in ("stop","freeze"):
        from stronghold.strategy.end_turn import closing
        report["formation"]=closing(state)
    return report


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("state",type=Path)
    cli.add_argument("order",type=Path)
    cli.add_argument("--execute",action="store_true",help="通过已有 Maa 会话执行本批次")
    cli.add_argument("--auto",action="store_true",help="使用与 pilot auto 相同的批次预检和中期策略")
    cli.add_argument("--log",type=Path,default=LOCAL/"分档D牌")
    args=cli.parse_args()
    state,order=[json.loads(p.read_text(encoding="utf-8-sig")) for p in (args.state,args.order)]
    if args.auto:
        from stronghold.market.midgame import live_order
        order=live_order(state,order)
    if args.execute:
        if not personal_difficulty(state.get("actualDifficulty")) or state.get("life",0)<=0:
            cli.error("实机状态需明确填入当前规程等级 actualDifficulty 和生命值")
        from stronghold.live import maa_session as session
        from stronghold.live.roll_runner import RollSession
        from stronghold.live.maa_reader import MaaReader
        if session.status()["state"]!="ready":
            cli.error("没有已就绪的 Maa 会话，未申请新授权")
        game,_=session._game()
        def foreground():
            return session.foreground(game)
        folder=args.log.resolve()
        with MaaReader() as reader:
            from stronghold.live.roll_runner import purchase_button
            out=RollSession(reader,session.click,foreground,folder,confirm_purchase=purchase_button).run(state,order)
    else:
        out=summary(state,order)
    print(json.dumps(out,ensure_ascii=False,separators=(",",":")))


if __name__=="__main__":
    main()
