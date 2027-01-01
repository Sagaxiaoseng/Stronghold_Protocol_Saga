"""实战接管。启动后仅截图待命，逐行读取指令，整次任务共用一个 Maa 输入会话。"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time

from stronghold.core.planner import personal_difficulty
from stronghold.live import maa_session as maa
from stronghold.live.roll_runner import RollSession, names
from stronghold.paths import LOCAL


HELP = """look 截图   scan 商店   ocr 全屏文字   state 状态   new 新局
map m10 设置本局地图   layout 重读 state.json 排阵   ready-reviewed 回合数 人工复核后准备
skill 回合数 核对当前回合与两帧指令亮环后点一次，悬赏期间不点击
upgrade 回合 旧等级 费用  核对原店、预览、等级与实际扣款，失败则取消后续操作
x y 点击   x1 y1 x2 y2 [毫秒] 拖动   w秒数 等待   roll 执行本局 plan.json
auto 批量购牌与限额周转   auto place 末店购牌后调位   autoplace [auto] 单独调位
R7～R13 复核后，单笔刷新、普通买牌、指令或升级核实后自动续跑。manual 取消，auto sync 使用核实后的新 state.json
auto fight 末店调位，宽裕且全部核验通过才衔接准备及观战
solo preview 只读本地建议   solo step 单步执行   solo round 运行本轮   solo run 持续到复核或结算
solo status 查看断点   manual 切回原接口   solo sync 核实新 state.json 后交回本地流程（不点击）
fight 回合数 核实准备、确认开战后自动观战   ready-reviewed 回合数 [watch] 人工复核后准备
watch 刚开战的回合数 [秒数] 单独只读等待
hires 回合数 [商店干员总数 额外获取数] 查询或校准本回合招募
sellplan 回合数 uid... 仅核对和出售明确指定的安全整备牌，须先收店
穿戴优先用 equip 或 replace 核对持有者，坐标穿戴后停止本行其余输入并截图。
收起商店后每次一条，坐标 xy 或整备位 b1～b10，装备栏从左至右 1～5
place 地图 起点 落点 朝向 干员 [被换者]   equip 地图 装备栏号 目标格 干员 新装备
replace 地图 装备栏号 目标格 干员 新装备 待销毁装备
confirmgear 干员 新装备 待销毁装备   只处理已打开的替换弹窗
pause 暂停   resume 恢复   probe 测试截图   quit 退出   stop 结束 Maa 会话并退出
输入坐标使用 1152 × 720。多条指令以分号分隔。发送操作前请让游戏回到前台。"""


def emit(data):
    if isinstance(data,dict) and data.get("screen")=="shop":
        note=shop_advice(data)
        if note:
            data=dict(data,shopAdvice=note)
    print(json.dumps(data, ensure_ascii=False, separators=(",", ":")), flush=True)


def shop_advice(obs):
    """手动 scan 和战后首店共用。没有完整名单，只报可见选择，不推断已持有数量。"""
    from stronghold.market.market_guards import INVESTORS, OPS
    cash,r=obs.get("coins"),obs.get("round")
    if (obs.get("screen")!="shop" or obs.get("issues") or type(cash) is not int
            or type(r) is not int or not 5<=r<=13):
        return
    store=names(obs.get("store") or [])
    seen=list(dict.fromkeys(n for n in store if n in INVESTORS))
    hints=[]
    if seen and r<=12:
        cost=sum(OPS[n]["price"] for n in seen)
        offer="、".join(seen)+f"（原价共{cost}金）"
        if cost<=cash:
            hints.append(offer+"，数上场和整备区不同名，比较留牌与兑现仇白、诗怀雅")
        elif len(seen)>1 or (r<=10 and cash<3):
            hints.append(offer+"，核对折扣、可卖散牌或锁店，先保主力")
    if "吉星" in store and cash>=OPS["吉星"]["price"]:
        hints.append("风絮还差两次时可卖吉星拿一本牌，两张都卖通常净花1金")
    if "余" in store:
        other="同店先比较山的投资人收益" if "山" in store else "留钱找输出和叠层"
        hints.append(f"若已有余且不能当场合金，先查整备区三挡，能守就{other}，别卖牌追余")
    return hints


def last_shop_warning(obs, frozen):
    """纯手动坐标没有完整阵容，只提示可见组合，冻结仍需核对。"""
    if obs.get("screen")!="shop" or obs.get("coins")!=0 or frozen is True:
        return None
    from stronghold.strategy.operator_traits import affiliations
    from stronghold.core.board import OPS
    store=names(obs.get("store") or [])
    r=obs.get("round") or 99
    if 5<=r<=8 and obs.get("level") in (3,4) and "锡人" in store and not obs.get("issues"):
        return "末店有锡人。若已有山、缺锡人且要开三投资人，可冻结整店。已有电话先核对给山的候选"
    if r>4 or (obs.get("remaining") or 0)<2:
        return None
    pair=sorted({n for n in store if n in OPS and "灵巧" in affiliations(n)})
    if len(pair)>=2:
        return "末店双灵巧，核对空位和冻结状态，"+"、".join(pair)


def append(path, data):
    with path.open("a", encoding="utf-8") as stream:
        print(json.dumps(data, ensure_ascii=False), file=stream)


@contextmanager
def connection(attach=False):
    """启动窗口拥有自己创建的会话。复用时不恢复暂停，也不代替原窗口关闭。"""
    if attach:
        info = dict(maa.status(), reused=True)
        if info.get("state") not in ("ready", "paused"):
            raise maa.SessionError("没有可接入的 Maa 会话，未申请授权")
    else:
        info = maa.start(panel_pid=os.getpid())
    try:
        yield info
    finally:
        if not info["reused"]:
            current = maa.status()
            if current.get("session") == info["session"] and current.get("state") in ("ready", "paused"):
                maa.command("stop", expected_session=info["session"])


class Pilot:
    def __init__(self, reader, info, root, interactive, *, rejoin=None):
        self.reader = reader
        self.sid = info["session"]
        self.hwnd = reader.hwnd
        self.interactive = interactive
        self.root = root
        if (self.hwnd, info["game"]) != maa._game():
            raise maa.GameClosed("Maa 会话与截图窗口不一致，请检查游戏是否重启")
        self.new_game(rejoin)

    def new_game(self, rejoin=None):
        self.up_receipts={}
        self.pending_watch=None
        # MaaReader 工作时会切换到临时目录。所有持久化路径均在进入前解析。
        prefix = time.strftime("%Y%m%d_%H%M%S_")
        if rejoin:
            self.work = rejoin_folder(self.root, rejoin, self.status()["inputs"])
        else:
            self.work = Path(tempfile.mkdtemp(prefix=prefix, dir=self.root))
        self.records = self.work / "记录"
        if not rejoin:
            self.records.mkdir()
        from stronghold.live.roll_runner import purchase_button
        self.shop = RollSession(self.reader, self.click, self.foreground, self.work,
                                confirm_purchase=purchase_button)
        self.map_profile = {}
        self.layout_hint = None
        self.shop_warning = None
        self.auto_state = None
        self.handoff = None
        self.sync_after = time.time_ns()
        self.gear_review = False
        print("RUN", self.work, flush=True)

    def status(self):
        data = maa.status()
        if data.get("session") != self.sid or data.get("state") not in ("ready", "paused"):
            raise maa.GameClosed("原 Maa 会话已结束，请重新启动接管")
        return data

    def foreground(self):
        return maa.foreground(self.hwnd)

    def before_input(self):
        if self.gear_review:
            raise ValueError("上次坐标穿戴未核实持有者，已取消本行后续输入。请先核对新截图")
        if self.status()["state"] != "ready":
            raise maa.SessionError("输入已暂停，请核对画面后输入 resume")
        if self.interactive and not self.foreground():
            print("请在 5 秒内切回游戏，超时取消本条指令。", flush=True)
            until = time.monotonic() + 5
            while not self.foreground() and time.monotonic() < until:
                time.sleep(.05)
        if not self.foreground():
            raise maa.SessionError("游戏不在前台，未发送输入")

    def click(self, frame, x, y):
        maa.click(frame, x, y, expected_session=self.sid)

    def mark_opening(self, obs, source):
        if obs.get("round")==1 and obs.get("actualDifficulty") and obs.get("life"):
            path=self.records/"first_shop.json"
            if not path.exists():
                path.write_text(json.dumps(dict(time=getattr(self,"command_start",time.time()),
                                                source=source),ensure_ascii=False),encoding="utf8")

    def use_skill(self, frame, x, y, expected=None):
        from stronghold.live.live_vision import Vision
        v=Vision(self.reader)
        header=v.check_skill(frame,expected)
        self.mark_opening(header,"首次确认 R1 协议技能的指令开始")
        time.sleep(.10)
        self.before_input()
        current=self.reader.capture()
        if v.check_skill(current,expected)!=header:
            raise ValueError("指令核对时局面已变化，未点击")
        self.click(current,x,y)
        emit(dict(round=header["round"],protocolSkill="submitted",review="请复读技能状态和余额，勿重复点击"))

    def snapshot(self, cmd, error=None):
        from stronghold.live._cv import cv2
        frame = self.reader.capture()
        stamp = time.strftime("%H%M%S_") + f"{time.time_ns() % 1_000_000_000:09d}"
        def jpeg(width, height):
            small = cv2.resize(frame, (width, height), interpolation=cv2.INTER_AREA)
            ok, data = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 94])
            if not ok:
                raise RuntimeError("截图编码失败")
            return data.tobytes()

        image = jpeg(maa.WIDTH, maa.HEIGHT)
        (self.work / "mini.jpg").write_bytes(jpeg(864, 540))
        (self.work / "current.jpg").write_bytes(image)
        (self.records / (stamp + ".jpg")).write_bytes(image)
        self.gear_review = False
        info = self.status()
        fields = [info["state"], info.get("inputs", 0), self.foreground()]
        append(self.records / "end.jsonl", [time.time(), stamp, cmd, *fields])
        with (self.records / "log.txt").open("a", encoding="utf-8") as log:
            print(stamp, cmd, *fields, error or "", file=log)
        if not error and getattr(self,"completed_watch",None):
            from stronghold.live.prep_report import export
            try:
                last=export(self.work)[-1]
                if last["round"]==self.completed_watch:
                    emit(dict(preparation={k:last[k] for k in ("round","operation","limit","delta")}))
            except (ValueError,OSError,KeyError,IndexError) as exc:
                emit(dict(preparationNote=str(exc)))
        if not getattr(self,"continuing",False):
            print("READY", stamp, *fields, flush=True)

    def roll(self, *, batch=False, place=False, fight=False):
        source = self.work / "plan.json"
        if not source.is_file():
            raise ValueError(f"请先写入本局计划 {source}")
        request = json.loads(source.read_text(encoding="utf-8-sig"))
        if batch and isinstance(request,dict) and request.get("state")=="state.json":
            data=json.loads((self.work/"state.json").read_text(encoding="utf-8-sig"))
            request["state"]=data.get("state",data)
        if not isinstance(request, dict) or not all(isinstance(request.get(k), dict) for k in ("state", "order")):
            raise ValueError("plan.json 需要 state 和 order 两个对象")
        state, order = request["state"], request["order"]
        if "round" in state:
            from stronghold.live.hire_log import tally
            data=tally(self.work,state["round"])
            if state.get("hires") is None and data["hires"] is not None:
                state=dict(state,hires=data["hires"])
            if state.get("hires") is not None and state["hires"]<data["shopBuys"]:
                raise ValueError("招募数低于本轮已确认的商店购买数，请核对 hires 和计划")
        if batch:
            from stronghold.market.midgame import live_order
            order=live_order(state,order)
            if type(order.get("autoPlace",False)) is not bool:
                raise ValueError("autoPlace 需要布尔值")
            place=place or order.get("autoPlace",False)
            if place and order.get("lastShop") is not True:
                raise ValueError("自动衔接调位须明确 lastShop 为 true")
            if self.map_profile and self.map_profile.get("map")!=state.get("map"):
                raise ValueError("计划与本局地图不符")
        elif order.get("batch"):
            raise ValueError("启用批量周转请单独输入 auto")
        self.before_input()
        if "actualDifficulty" not in state:
            # 仅补齐计划缺失的读数。RollSession 仍独立再读两帧并逐项核对。
            _, obs = self.shop.scan()
            if obs.get("screen") != "shop":
                raise ValueError("未能确认商店，请展开商店后重新核对")
            state = dict(state, actualDifficulty=obs.get("actualDifficulty"))
        if not personal_difficulty(state["actualDifficulty"]):
            raise ValueError("规程等级未确认，未执行 D 牌")
        # 在首次可能的输入前领取一次性计划。操作中断也不自动重放。
        saved = self.records / f"plan_{time.time_ns()}.json"
        if (source.resolve() != source or saved.resolve().parent != self.records
                or not self.records.is_relative_to(self.work)):
            raise ValueError("计划文件必须在当前对局目录内")
        source.rename(saved)
        if state.get("map"):
            from stronghold.live.terrain_guard import map_profile
            self.map_profile = map_profile(state)
        self.execute_order(state,order,batch=batch,place=place,fight=fight)

    def execute_order(self,state,order,*,batch=True,place=False,fight=False,reference=None):
        from stronghold.live.review_resume import Review
        self.layout_hint = None
        self.auto_state = None
        self.handoff = None
        self.sync_after=time.time_ns()
        report = (self.shop.run(state,order) if reference is None
                  else self.shop.run(state,order,reference=reference))
        pending=getattr(self.shop,"review",None)
        if batch and report.get("op")=="review" and isinstance(pending,Review):
            self.handoff=pending
            self.sync_after=time.time_ns()
            report["resume"]={"round":state["round"],"rolls":pending.order["rolls"],
                              "maxBuys":pending.order["maxBuys"],"manual":"manual",
                              "note":"单笔处理后自动复读。复杂换人或装备结算后核实 state.json，输入 auto sync"}
        if order.get("adjustments"):
            report["adjustments"]=order["adjustments"]
        if state.get("map"):
            self.layout_hint = report.get("formation")
        if batch and self.shop.latest:
            from stronghold.live.local_turn import atomic
            atomic(self.work/"auto_state.json",self.shop.latest)
            self.auto_state=self.shop.latest
            self.auto_time=time.monotonic()
            report["checkpoint"]="auto_state.json"
        if batch and report.get("formation"):
            # 完整评分和覆盖明细留在 rolls.jsonl，不重复传给上层。
            report["formation"]={k:v for k,v in report["formation"].items()
                                 if k in ("review","units","moves","flags","risk")}
        emit(report)
        if place and self.auto_state is not None:
            # 仅接续同一份有回执的计划。出现复核、三连、装备或余额异常均无快照。
            snapshot=self.auto_state
            result=self.action("autoplace auto")
            if fight:
                from stronghold.live.auto_place import can_start
                if can_start(snapshot,self.layout_hint,result):
                    self.start_battle(snapshot["round"],reviewed=False,observe=True,cmd="auto fight")
                else:
                    emit(dict(op="review",why="保留备战，复核余款、调位结果和战斗风险"))

    def continue_shop(self,action):
        """手动处理与自动续跑分开记账。先消费复核点，再重新编译，绝不重新领取 plan.json。"""
        from stronghold.live.review_resume import read_sync, double_read, advance, refreshed
        from stronghold.live.hire_log import tally
        pending=self.handoff
        if (self.work/"plan.json").exists():
            raise ValueError("已有新计划，请用 auto 领取，旧批次不再接续")
        self.before_input()
        if action==("sync",):
            if (self.work/"state.json").stat().st_mtime_ns<=self.sync_after:
                raise ValueError("请先更新本次处理后的 state.json，不能重复消费旧局面")
            state,order=read_sync(self.work,pending)
            if self.map_profile and self.map_profile.get("map")!=state["map"]:
                raise ValueError("复核地图与本局不符")
            if state["hires"]<tally(self.work,state["round"])["shopBuys"]:
                raise ValueError("复核招募数低于已确认购买数")
            view,occupied=double_read(self.shop,state)
            state,order=refreshed(state,order,view,occupied)
        else:
            view,occupied=double_read(self.shop,pending.state)
            state,order=advance(pending,action,view,occupied,elapsed=time.monotonic()-pending.paused)
            if action[0]=="buy":
                self.record_directed_buy(pending,state)
            if action==("refresh",) and pending.state["coins"]>view["coins"]:
                self.shop.dry_rolls+=1
        self.before_input()
        self.sync_after=time.time_ns()
        if not self.map_profile:
            from stronghold.live.terrain_guard import map_profile
            self.map_profile=map_profile(state)
        receipt=dict(source=pending.source if pending else None,round=state["round"],
                     after=action[0],coins=state["coins"],rolls=order["rolls"],maxBuys=order["maxBuys"])
        append(self.records/"resume.jsonl",dict(receipt,time=time.time()))
        emit(dict(resumed=receipt))
        self.execute_order(state,order,reference=view)

    def record_directed_buy(self,pending,state):
        from stronghold.live.hire_log import tally
        name=state["roster"][-1]["name"]
        if pending.reward:
            tally(self.work,state["round"],reward=name)
        else:
            tally(self.work,state["round"],directed=name)

    def start_battle(self,r,*,reviewed,observe,cmd):
        from stronghold.live.ready import ready
        from stronghold.live.watch import watch
        self.pending_watch=None
        receipt=ready(self,r,reviewed=reviewed)
        emit(dict(ready=receipt))
        if receipt.get("clicks") and (receipt.get("watchPending") or (receipt["screen"]=="battle" and not observe)):
            count=self.status().get("inputs")
            if type(count) is int:
                self.pending_watch=(r,time.time(),count,cmd)
        if receipt["screen"]=="battle" and observe:
            begin=time.time()
            result=watch(self,r,entered=True)
            append(self.records/"watch.jsonl",[begin,time.time(),cmd,result])
            self.completed_watch=r
            emit(result)

    def action(self, token):
        if token in ("", "look"):
            return
        cached=getattr(self,"auto_state",None)
        if token not in ("state","status","scan","ocr","probe","authorize","solo preview","solo status"):
            self.auto_state=None
        if token in ("state", "status", "authorize"):
            # 兼容旧脚本的 authorize 指令，只查询，绝不再次调用 start。
            info = self.status()
            emit(dict(state=info["state"], inputs=info.get("inputs", 0), foreground=self.foreground()))
        elif token in ("pause", "resume", "probe"):
            emit(maa.command(token, expected_session=self.sid))
        elif token.startswith("map "):
            from stronghold.live.terrain_guard import map_profile
            self.map_profile=map_profile({"map":token.split()[1]})
            self.layout_hint=None
            emit(self.map_profile)
        elif token=="layout":
            from stronghold.live.terrain_guard import layout
            emit(layout(self))
        elif token.split()[0]=="upgrade":
            from stronghold.live.upgrade import upgrade
            args=token.split()[1:]
            if len(args)!=3:
                raise ValueError("用法 upgrade 回合 旧等级 本次费用")
            try:
                receipt=upgrade(self,*map(int,args))
            except (ValueError,RuntimeError) as exc:
                append(self.records/"upgrades.jsonl",
                       dict(command=token,verified=False,why=str(exc),time=time.time()))
                raise
            append(self.records/"upgrades.jsonl",dict(receipt,time=time.time()))
            emit(dict(upgrade=receipt))
        elif token.startswith("skill "):
            expected=int(token.split(maxsplit=1)[1])
            self.before_input()
            self.use_skill(self.reader.capture(),1111,189,expected)
            time.sleep(1.4)
        elif token.split()[0] in ("fight","ready-reviewed"):
            args=token.split()
            reviewed=args[0]=="ready-reviewed"
            if len(args)!=2 and not (reviewed and len(args)==3 and args[2]=="watch"):
                raise ValueError("请单独输入 fight 回合数 或 ready-reviewed 回合数 [watch]")
            r=int(args[1])
            Pilot.start_battle(self,r,reviewed=reviewed,observe=not reviewed or len(args)==3,cmd=token)
        elif token == "scan":
            frame, obs = self.shop.scan()
            if obs.get("screen") in ("shop","shopClosed"):
                self.mark_opening(obs,"首次扫描到 R1 商店的指令开始")
            report = {k: obs.get(k) for k in ("screen", "actualDifficulty", "round", "life",
                                              "level", "upgradeTo", "coins", "remaining", "issues", "ms")}
            report["store"] = names(obs.get("store") or [])
            if obs.get("coinSlots") or obs.get("coinValue"):
                from stronghold.market.coin_budget import amounts,budget
                if obs.get("coinValue"):
                    report["coinValue"]=obs["coinValue"]
                    report["coinBudget"]=budget(obs.get("coins"),[obs["coinValue"]])
                else:
                    report["coinSlots"]=obs["coinSlots"]
                    report["coinBudget"]=budget(obs.get("coins"),amounts(obs))
            if obs.get("protocolSkill"):
                report["protocolSkill"]=obs["protocolSkill"]
                if obs["protocolSkill"]=="lit":
                    report["reviewSkill"]=f"指令亮起，请核实是否使用 skill {obs['round']}"
            if obs.get("screen")=="shop":
                report["frozen"]=self.shop.freeze_state(frame)
                note=last_shop_warning(obs,report["frozen"])
                if note:
                    report["reviewFreeze"]=note
                    # 无名单的投资人提示只供参考，不能据此阻断准备或代点冻结。
                    self.shop_warning=(obs["round"],note) if obs["round"]<=4 else None
                elif report["frozen"] is True or not obs.get("issues"):
                    self.shop_warning=None
            emit(report)
        elif token == "ocr":
            from stronghold.live._cv import cv2
            frame = cv2.resize(self.reader.capture(), (1440, 900))
            emit([row[0] for row in self.reader.read(frame, detect=True)])
        elif token.split()[0] in ("place","equip","replace","confirmgear"):
            from stronghold.live.placement import command
            emit(command(self,token))
            if token.split()[0]!="confirmgear" and token.split()[1]!=self.map_profile.get("map"):
                self.map_profile={"map":token.split()[1]}
                self.layout_hint=None
        elif token.split()[0]=="hires":
            from stronghold.live.hire_log import tally
            args=list(map(int,token.split()[1:]))
            if len(args) not in (1,3):
                raise ValueError("hires 回合数 [商店干员总数 额外获取数]")
            emit(tally(self.work,args[0],counts=args[1:] or None))
        elif token.split()[0]=="sellplan":
            from stronghold.live.bench_sale import sell_plan
            args=list(map(int,token.split()[1:]))
            state=json.loads((self.work/"state.json").read_text(encoding="utf-8-sig"))
            state=state.get("state",state)
            if len(args)<2 or args[0]!=state.get("round"):
                raise ValueError("sellplan 需要本轮回合数和指定的干员 uid")
            self.before_input()
            self.layout_hint=None
            emit(sell_plan(self,state,args[1:]))
        elif token.split()[0]=="solo":
            from stronghold.autonomous.pilot_port import command
            result=command(self,token)
            emit(dict(local=result))
            return result
        elif token=="manual":
            self.handoff=None
            emit(dict(resume=False))
        elif token=="auto sync":
            self.continue_shop(("sync",))
        elif token == "roll":
            self.roll()
        elif token in ("auto","auto place","auto fight"):
            self.roll(batch=True,place=token!="auto",fight=token=="auto fight")
        elif token in ("autoplace","autoplace auto"):
            from stronghold.live.auto_place import execute
            if token=="autoplace auto":
                if not cached:
                    raise ValueError("缺少刚完成的 auto 快照，核对 state.json 后用 autoplace")
                state=dict(cached)
                if "remainingSeconds" in state:
                    state["remainingSeconds"]=max(0,int(state["remainingSeconds"]-(time.monotonic()-self.auto_time)))
            else:
                state=json.loads((self.work/"state.json").read_text(encoding="utf-8-sig"))
                state=state.get("state",state)
            result=execute(self,state,from_shop=token=="autoplace auto",repair_turns=True)
            emit(result)
            return result
        elif token.split()[0]=="watch":
            from stronghold.live.watch import watch
            args=token.split()
            if len(args) not in (2,3):
                raise ValueError("watch 刚开战的回合数 [等待秒数]")
            timeout=float(args[2]) if len(args)==3 else 160
            if timeout>300:
                raise ValueError("单次观战不超过 300 秒")
            r=int(args[1])
            pending=getattr(self,"pending_watch",None)
            self.pending_watch=None
            result=watch(self,r,timeout)
            # 只将紧接已点击准备、同一回合且中间零输入的观战补记一次。
            if (isinstance(pending,tuple) and pending[0]==r and isinstance(result,dict)
                    and result.get("watchedRound")==r and result.get("screen") not in (None,"review","timeout","unspent")
                    and self.status().get("inputs")==pending[2]):
                append(self.records/"watch.jsonl",[pending[1],time.time(),pending[3],dict(result,resumed=True)])
                self.completed_watch=r
            emit(result)
        elif token.startswith("w"):
            seconds = float(token[1:])
            if not math.isfinite(seconds) or not 0 <= seconds <= 90:
                raise ValueError("单次等待范围为 0 到 90 秒")
            time.sleep(seconds)
        else:
            values = [int(value) for value in token.split()]
            if len(values) not in (2, 4, 5):
                raise ValueError("点击需两个坐标值，拖动需四个坐标值和可选时长")
            self.before_input()
            if len(values) == 2:
                frame=self.reader.capture()
                from stronghold.live.upgrade import guard_raw
                guard_raw(self,frame,*values)
                if (values[0]-1111)**2+(values[1]-189)**2<=35**2:
                    self.use_skill(frame,*values)
                    time.sleep(.27)
                    return
                if 1018<=values[0]<=1135 and 75<=values[1]<=110:
                    from stronghold.live.terrain_guard import preflight
                    preflight(self,frame)
                    self.before_input()
                self.click(frame, *values)
            else:
                from stronghold.live.placement import align_gear_drag
                frame=self.reader.capture()
                adjusted=align_gear_drag(self,frame,values)
                if adjusted is not values:
                    emit(dict(gearDrop=adjusted[2:4],review="坐标拖动仅校准落点，核对持有者请用 equip"))
                    self.before_input()
                maa.swipe(frame, *adjusted, expected_session=self.sid)
                if adjusted is not values:
                    self.gear_review=True
                    time.sleep(.75)
            time.sleep(.27)

    def process(self,cmd,*,resume=None):
        from stronghold.live.review_resume import classify,split_refresh,advance,double_read,Review,sync_requested
        self.command_start=time.time()
        self.completed_watch=None
        append(self.records / "start.jsonl", [self.command_start,cmd])
        error=None
        next_step=None
        ticket=getattr(self,"handoff",None)
        parts=[x.strip() for x in cmd.split(";") if x.strip()]
        try:
            if resume:
                self.continue_shop(resume)
            elif cmd!="new":
                kinds={t.split()[0] for t in parts}
                if ";" in cmd and kinds & {"ready-reviewed","fight","sellplan","auto","autoplace","watch","manual","solo"}:
                    raise ValueError("人工复核准备、自动批次与观战必须分别单独输入")
                if kinds & {"auto","autoplace","watch","fight","ready-reviewed","roll","map","pause","resume","manual"} and cmd!="auto sync":
                    self.handoff=None
                    self.sync_after=time.time_ns()
                changing=any(k.isdigit() or k in {"skill","upgrade","place","equip","replace","confirmgear","sellplan"}
                             for k in kinds)
                if (changing or kinds & {"manual","auto","roll","autoplace","map","ready-reviewed","fight"}) and hasattr(self,"work"):
                    from stronghold.autonomous.pilot_port import mark_manual
                    mark_manual(self)
                supplied=(changing and hasattr(self,"work") and not (self.work/"plan.json").exists()
                          and sync_requested(self.work,getattr(self,"sync_after",0)))
                split,first=None,None
                if (ticket and ticket is self.handoff and not ticket.invalid and cmd!="auto sync"
                        and not supplied and not (self.work/"plan.json").exists()):
                    split,first=split_refresh(parts,len(ticket.shop["store"]))
                for idx,token in enumerate(parts):
                    if idx==split:
                        view,bench=double_read(self.shop,ticket.state)
                        state,order=advance(ticket,first,view,bench,elapsed=time.monotonic()-ticket.paused)
                        if first[0]=="buy":
                            self.record_directed_buy(ticket,state)
                        ticket=self.handoff=Review(state,order,view,{},ticket.source,time.monotonic())
                    self.action(token)
                if changing and ticket is getattr(self,"handoff",None) and (ticket or supplied):
                    step=classify(cmd if split is None else ";".join(parts[split:]),
                                  len(ticket.shop["store"]) if ticket else 6)
                    if ticket and (supplied or ticket.invalid or step==("sync",)):
                        # 复杂指令里人工刷掉的次数也从本批上限中扣除，无法核实的刷新不返还。
                        used=sum(classify(t,len(ticket.shop["store"]))==("refresh",) for t in parts)
                        ticket.order["rolls"]=max(0,ticket.order["rolls"]-used)
                    if supplied and not self.gear_review:
                        next_step=("sync",)
                    elif ticket and (step==("sync",) or ticket.invalid or self.gear_review):
                        ticket.invalid=True
                        self.sync_after=time.time_ns()
                        emit(dict(resume="需核对换人或装备后的 state.json，再用 auto sync"))
                    elif ticket and step and not (self.work/"plan.json").exists():
                        next_step=step
        except maa.GameClosed:
            raise
        except (ValueError,KeyError,TypeError,IndexError,OSError,RuntimeError) as exc:
            error=str(exc)
            self.sync_after=time.time_ns()
            if ticket is not None:
                ticket.invalid=True
            emit({"error":error})
        self.continuing=bool(next_step)
        self.snapshot(cmd,error)
        if next_step:
            self.process("autocontinue",resume=next_step)

    def run(self, stream, *, rejoin=False):
        print(HELP, flush=True)
        if rejoin:
            self.process("look")
        else:
            self.snapshot("open")
        for line in stream:
            cmd = line.strip().lower() or "state"
            cmd = {"p": "pause", "r": "resume", "q": "quit", "t": "probe"}.get(cmd, cmd)
            if cmd == "quit":
                return
            if cmd == "stop":
                maa.command("stop", expected_session=self.sid)
                return
            if cmd in ("help", "?"):
                print(HELP, flush=True)
                continue
            self.status()
            if cmd == "new":
                self.new_game()
            self.process(cmd)


def rejoin_folder(root, folder, inputs):
    """只接回原地暂停的单人日志。换了会话或中间有输入时应使用 --profile 新建日志。"""
    from stronghold.autonomous.game_state import GameState
    path = (root / folder).resolve()
    if not folder or path.parent != root or path.name != folder or not path.is_dir():
        raise ValueError("只支持当前实战目录下的单个局名")
    game = GameState.restore(path / "solo" / "checkpoint.json")
    if game.phase == "finished" or not game.pause or (path / "plan.json").exists():
        raise ValueError("仅可接续已暂停且无外部计划的本地流程")
    records = path / "记录"
    starts, ends = ((records / f"{key}.jsonl").read_text(encoding="utf-8-sig").splitlines()
                    for key in ("start","end"))
    if (not starts or len(starts)+1 != len(ends) or json.loads(ends[-1])[4] != inputs
            or json.loads(ends[-1])[2] != json.loads(starts[-1])[1]):
        raise ValueError("输入计数或日志不连续，请用 --profile 另存恢复")
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog=HELP,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--attach", action="store_true", help="仅复用已有的 Maa 会话，不发起授权")
    parser.add_argument("--rejoin", help="同一会话更新 Pilot 后，接续已暂停的本地局名。先看图再同步")
    parser.add_argument("--output", type=Path, default=LOCAL / "实战接管", help="每局独立目录的存放位置")
    parser.add_argument("--profile", type=Path, help="本局 BP 配置或实名 state.json。只预载，不自动执行")
    args = parser.parse_args(argv)
    if args.rejoin is not None and (not args.rejoin or not args.attach or args.profile):
        parser.error("--rejoin 需要 --attach 且不能同时使用 --profile")
    root = args.output.resolve()
    try:
        seed = None
        if args.profile:
            from stronghold.autonomous.pilot_port import load_profile
            seed = load_profile(args.profile.resolve())
        maa._game()
        from stronghold.live._cv import cv2
        from stronghold.live.maa_reader import MaaReader
        cv2.setNumThreads(2)
        root.mkdir(parents=True, exist_ok=True)
        print("正在连接明日方舟并加载 Maa 识别资源。", flush=True)
        with MaaReader() as reader:
            # 启动授权前先检查只读截图，避免在窗口/依赖异常时请求 UAC。
            frame = reader.capture()
            h, w = frame.shape[:2]
            if not h or abs(w / h - 1.6) > .006:
                raise ValueError("请将明日方舟 PC 客户端调整为 16:10")
            del frame
            with connection(args.attach) as info:
                print("复用已有 Maa 会话" if info["reused"] else "已启动 Maa 会话",
                      info["state"], flush=True)
                pilot = Pilot(reader, info, root, sys.stdin.isatty(), rejoin=args.rejoin)
                if seed is not None:
                    from stronghold.live.local_turn import atomic
                    if isinstance(seed,dict):
                        atomic(pilot.work/"state.json",seed)
                    else:
                        seed.save(pilot.work/"solo"/"checkpoint.json")
                        emit(dict(resume="已载入旧断点，核实本局并更新新目录的 state.json 后执行 solo sync"))
                pilot.run(sys.stdin, rejoin=bool(args.rejoin))
    except KeyboardInterrupt:
        print("已退出实战接管。", flush=True)
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        print(f"实战接管已停止。{exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
