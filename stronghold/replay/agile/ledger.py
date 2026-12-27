"""只读本局数据.json，生成 79989099 的逐回合收支与叠层报告，不启动模拟。"""
from collections import Counter, defaultdict
from html import escape
import re

from stronghold.replay.agile.replay import files, read


def main():
    BASE = files.prepare()
    data=read("本局数据.json")
    rounds=data["rounds"]
    assert data["seed"]==79989099 and len(rounds)==15
    bonds="灵巧 精准 奥术 奇迹 远见 炎 谢拉格 坚守".split()
    types=["干员","刷新","上本","装备道具"]
    ops={v["action"][3:].split("#")[0].rstrip("★") for r in rounds for v in r["logs"] if v["action"].startswith("入队 ")}
    ops|={u["name"] for r in rounds for u in r["roster"]}
    explain=[
    "私募基金摇出 3 费。首店跳过，第一次刷新同时拿到镜匠和卡达，幽灵鲨补阻挡。",
    "用最后 2 费买霜叶，和卡达点亮灵巧。霜叶给 2 层，镜匠和卡达各给 1 层。",
    "选独轮车玩具悬赏。升二本后卖幽灵鲨补齐云迹的钱，奖励 2 费下轮到账。",
    "拜松守上路，双云迹各开一次技能。再收一轮悬赏，2 费留到 R5 结算。",
    "升三本再买第三张云迹，合金奖励选霍尔海雅。隐匿波漏 4 个，超时 2 个，损失 6 点生命。",
    "留三本补三精准。复奏在整备区点亮奇迹，金云迹开两次技能，灵巧、奇迹各贡献 12 层。",
    "奥术法阵给截云，呼吸器给镜匠。第 4 刷拿到空弦。灵巧累计 53 层，覆盖扩展到对角格。",
    "先拿第二张空弦，再上四本。存折兑回 3 费，扣掉 R6 的成本净赚 1 费。新买的余这轮留在整备区。",
    "休整开始时两张空弦先叠 12 精准，再合金拿莫菲丝。渡桥点亮远见，风絮和余分别给炎 10 层和 7 层。",
    "已有三精准、灵巧和远见，先升五本，再买店里两张霍尔海雅合金，奖励选新约能天使。16 费刚好花完。",
    "补给选拟态物质，补镜匠合金拿烛煌。卖伊桑获得灰喉，再卖灰喉。华法琳对准金霍尔海雅，精准、奥术各加 7。",
    "博士投影给艾雅法拉，下一轮升金。圣聆初雪、霍尔海雅和卡达凑三奥术破隐，Mon3tr 与镜匠开协防。",
    "艾雅法拉升金，卖余和莫菲丝上六本。竞技旗给金羊。金云迹只开一次技能，华法琳对金空弦叠精准和远见。",
    "给金羊汲取者之喙，给金霍尔海雅精准狙击镜。卖烛煌补装备钱，最后再卖四人买人事部文档，开九人上双羊。",
    "逻各斯触发远见跨 50 层回款。手套给普通艾雅法拉，承曦格雷伊送的手套给圣聆初雪，推荐信给金霍尔海雅。"
    ]

    def text(xs):
        return "、".join(xs) or "无"

    def layers(values,plus=True):
        return text(k+(" +" if plus else " ")+str(values[k]) for k in bonds if values.get(k))

    def money_items(c):
        return "，".join(f"{k} {v}" for k,v in c.items()) or "无"

    def plain(s):
        return re.sub(r"#\d+","",s)

    def money_summary(r):
        income=Counter()
        cost=Counter()
        buys=Counter()
        quantity=Counter()
        sold=[]
        paid=free=balance=unused=0
        entries=[]
        for log in r["logs"]:
            a=log["action"];v=log["delta"];balance+=v
            assert balance==log["balance"] and balance>=0
            if a=="未用资金清零":
                unused=-v
                if unused:entries.append(("余款清零",v,balance))
                continue
            if a.startswith("卖 "):
                sold.append(plain(a[2:]))
                income["卖牌"]+=v
            elif v>0:
                income[{"上回合奖励":"上轮结算","远见跨十层":"远见","战术临时资金（估算）":"战术资金（估）","兑付定期存折":"存折兑付"}.get(a,a)]+=v
            elif a.startswith("买 "):
                name=a[2:];buys[name]-=v;quantity[name]+=1
                cost["干员" if name in ops else "装备道具"]-=v
            elif a.startswith("升至"):
                cost["上本"]-=v
            elif re.fullmatch(r"D\d+",a):
                cost["刷新"]-=v
                assert v in (-1,0)
                paid+=int(v<0);free+=int(v==0)
                a=f"第 {a[1:]} 刷"+("（免费）" if not v else "")
            elif a.startswith(("使用","奖励选","合成","博士投影","伊桑售出奖励","悬赏选","装备补给选","战术决策选")):
                pass
            elif a=="入包 灵巧涡轮手套" and "承曦格雷伊" in buys:
                a="承曦格雷伊赠送手套"
            else:
                assert not v,a
                continue
            entries.append((a,v,balance))
        assert sum(income.values())==r["moneyIn"]==sum(cost.values())+unused
        assert balance==0 and r["unused"]==unused and paid+free==r['rolls']
        action=[]
        if cost['上本']:action.append(f"升{r['level']}本 {cost['上本']}")
        if r["rolls"]:action.append(f"刷新 {paid}"+(f"（另免 {free} 次）" if free else ""))
        action.extend(k+(f"×{quantity[k]}" if quantity[k]>1 else "")+f" {v}" for k,v in buys.items())
        return dict(cost=cost,income=income,sold=sold,free=free,paid=paid,entries=entries,buy="，".join(action))

    summary=[];allcost=Counter();allin=Counter();running=Counter();by=defaultdict(Counter)
    prior=0;last_active=set()
    for i,r in enumerate(rounds,1):
        assert i==r["round"] and running==Counter(r["before"])
        z=money_summary(r)
        allcost.update(z["cost"]);allin.update(z["income"])
        add=Counter()
        for a in r["gains"]:
            add.update(a["add"])
            who=plain(a["source"]).split("→")[0].split("·")[0].rstrip("★")
            by[who].update(a["add"])
        assert add==Counter(r["delta"]) and not (set(add)-set(bonds))
        running.update(add)
        assert running==Counter(r["total"]) and sum(running[k] for k in r["active"])==r["effective"]
        now=set(r["active"])
        details=[]
        for k in bonds:
            if k in now and k not in last_active and r['before'].get(k,0):
                details.append(f"{k}点亮，之前的 {r['before'][k]} 层恢复计入")
            if k not in now and k in last_active and r["before"].get(k,0):
                details.append(f"{k}熄灭，已有 {r['before'][k]} 层暂不计入")
            if k not in now and add[k]:
                details.append(f"{k}新增 {add[k]} 层暂不计入")
        z.update(gross=sum(add.values()),change=r['effective']-prior,details='。'.join(details),r=r,note=explain[i-1])
        summary.append(z);prior=r['effective'];last_active=now

    total=sum(allcost.values());unused=sum(r["unused"] for r in rounds)
    allfree=sum(z["free"] for z in summary)
    assert (sum(allin.values()),total,unused,allfree)==(193,191,2,19)
    assert sum(by.values(),Counter())==running and sum(running.values())==784
    assert list(allcost[k] for k in types)==[91,38,37,25]
    assert rounds[-1]["effective"]==750 and rounds[-1]["hpOut"]==8
    assert [r["unused"] for r in rounds if r["round"] in (12,15)]==[1,1]

    def pct(x):return f"{x/total:.1%}"
    def signed(x):return f"{x:+}" if x else "0"
    def e(s):return escape(str(s))
    def row_text(z):
        sale=("售牌回款 "+str(z["income"]["卖牌"])+" 费（"+text(z["sold"])+"）。") if z["sold"] else ""
        return z["note"]+sale

    def mt(head,rows):
        return "\n".join(["| "+" | ".join(head)+" |","|"+"---|"*len(head)]+["| "+" | ".join(map(str,row))+" |" for row in rows])+"\n"

    def ht(head,rows,cls=""):
        return '<div class="scroll"><table class="'+cls+'"><thead><tr>'+''.join('<th>'+e(h)+'</th>' for h in head)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+e(x)+'</td>' for x in row)+'</tr>' for row in rows)+'</tbody></table></div>'

    def stackrow(z):
        r=z['r'];out=[]
        for k in bonds:
            t=r['total'].get(k,0)
            out.append(str(t)+('＊' if k not in r["active"] else '') if t else '—')
        return [f'R{r["round"]}',*out,r['effective']]

    def srchead(z):
        return [[v["phase"],v["source"],layers(v['add'])] for v in z['r']['gains']]

    def ledger(z):
        return [[a,signed(v) if v else '—',b] for a,v,b in z['entries']]

    title="逐回合收支与叠层"
    meta="个人 20 级 · 小贾斯汀 · 地图 m03 · 种子 79989099 · 灵巧可用"
    intro="按既有离线模拟记录结算。R15 通过隐秘核心，剩余 8 点生命。"
    cashdesc="入账包含售牌、兑付与上轮结算。R9 战术资金按 3 费估算。刷新 57 次，其中 19 次免费。R12、R15 各剩 1 费，回合结束清零。"
    layerdesc="累计叠了 784 层。最终生效 750 层，另有炎 28、谢拉格 4、坚守 2 保留在未激活盟约中。"
    points=[
    "R6 点亮奇迹后，金云迹当轮开两次技能，给灵巧和奇迹各加 12 层。全局两种品质的云迹合计贡献灵巧 129、奇迹 114。",
    "R9 新增 76 层，炎点亮后又计入此前攒的 5 层，有效层从 185 升至 266。R10 上五本买两张霍尔海雅，无需刷新，有效层再增 93。",
    "R11 新增 103 层，为全局最高。炎不再激活，28 层暂不计入，有效层净增 75。R14 花费最高，21 费中 7 费刷新、6 费买人、8 费买装备和道具。"]
    srcs=[[k,sum(c.values()),layers(c,False)] for k,c in sorted(by.items(),key=lambda t:-sum(t[1].values()))]
    srcexplain="同名干员的普通和精锐合并统计，联动收益记在触发者名下。例如华法琳给霍尔海雅的层数计入华法琳，避免重复。"
    assert by["云迹"]==Counter({"灵巧":129,"奇迹":114})
    heads=["回合","本","到账","实花","上本、刷新与购买（费）","本轮新增","有效层末值"]
    stackhead=["回合",*bonds,"有效层"]
    ghead=["阶段","叠层来源","增加"]
    lhead=["操作","收支","余额"]
    shead=["来源","层数","分盟约贡献"]
    quick=[[f'R{r["round"]}',r["level"],r["moneyIn"],sum(z["cost"].values()),z["buy"],layers(r['delta']),r['effective']] for z in summary for r in [z['r']]]
    md=["# "+title,meta,intro,
        "## 全局收支",
        "**到账 193 费，实际花费 191 费，未用 2 费。**",
        mt(["支出","金额","占比"],[[k,allcost[k],pct(allcost[k])] for k in types]),
        "资金来源为"+money_items(allin)+"。"+cashdesc,
        layerdesc,
        "## 15 回合速查",
        "物品名后的金额为小计。刷新只记实际支出，免费次数另列。赠送、晋升和卖牌见下方逐轮明细。",
        mt(heads,quick),
        "## 各盟约回合末累计",
        "＊ 表示已累积、当前未激活，暂不计入有效层。",
        mt(stackhead,[stackrow(z) for z in summary]),
        "## 三个转折",*["- "+s for s in points],"## 每轮操作和叠层来源"]
    for z in summary:
        r=z["r"];i=r["round"]
        md.extend([f'### R{i}　{r["level"]} 本　{r["kind"]}　生命 {r["hpIn"]} → {r["hpOut"]}',
                   f'- 到账 {r["moneyIn"]} 费（{money_items(z["income"])}）。',
                   f'- 支出 {sum(z["cost"].values())} 费（{z["buy"]}）。剩余 {r["unused"]} 费。',
                   "- "+row_text(z),
                   f'- 新增 {z["gross"]} 层（{layers(r["delta"])}）。有效层变化 {signed(z["change"])}，回合末 {r["effective"]} 层。'+(z["details"]+"。" if z["details"] else ""),
                   "- 层数来源　"+("　".join(v["source"]+" "+layers(v["add"]) for v in r["gains"]) or "本轮未叠层")+"。"])
    md.extend(["## 谁贡献了层数",srcexplain,mt(shead,srcs),
               "原始记录见[本局数据](本局数据.json)。查看[可展开的收支明细](逐回合收支与叠层.html)或[完整战斗复盘](单局复盘.html)。"])
    (BASE/(title+".md")).write_text("\n\n".join(md).replace("。\n\n- ","。\n- ")+"\n",encoding="utf-8")

    css="""
    :root{color-scheme:light;--ink:#192f3b;--muted:#526975;--line:#d6e0df;--green:#08665a;--paper:#fff;--bg:#f0f4f3}
    *{box-sizing:border-box}
    body{background:var(--bg);color:var(--ink);font:15px/1.65 "Segoe UI","Microsoft YaHei",sans-serif;margin:0;font-variant-numeric:tabular-nums}
    main{max-width:1170px;margin:auto;padding:28px 22px 45px}
    header{background:#153643;border-radius:17px;color:#fff;padding:26px 30px 30px}
    h1,h2,h3,p{margin:0}h1{font-size:clamp(26px,4vw,38px);letter-spacing:.02em;line-height:1.4;margin:6px 0}
    h2{margin:30px 0 10px;font-size:22px}h3{font-size:16px;margin:0 0 6px}p{margin:7px 0}
    header p{margin:2px 0 0;color:#cee4e4}small,.sub{color:var(--muted);font-size:13px}
    header small{color:#98d7c9;letter-spacing:1.5px}
    nav{display:flex;gap:10px;flex-wrap:wrap;margin:16px 0}
    a{color:var(--green);text-underline-offset:4px}nav a,button{font:inherit;color:var(--green);text-decoration:none;font-size:14px;background:white;border-radius:7px;border:1px solid var(--line);padding:6px 11px;cursor:pointer}
    .fast td:nth-child(3){min-width:260px;max-width:370px;white-space:normal;line-height:1.5}
    .fast td:nth-child(9){max-width:138px;white-space:normal}
    .fast td:nth-child(2){font-weight:600}.fast td,.fast th{font-size:13px;padding:7px 9px}
    nav a:hover,button:hover{background:#e2f2ef}a:focus-visible,summary:focus-visible,button:focus-visible{outline:3px solid #d98202;outline-offset:2px}
    .metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-top:21px}
    .metrics div{background:#214652;border-radius:9px;padding:13px 16px;color:#bcdad6;font-size:14px}
    .metrics b{display:block;color:white;font-size:26px}
    .split,.sides{display:grid;grid-template-columns:1fr 1fr;gap:14px}
    .box,article,.rollup{background:var(--paper);border:1px solid var(--line);border-radius:13px;padding:18px 20px;min-width:0}
    .box p,.box li{font-size:14px}.box ul{padding:0 0 0 16px;margin:4px 0}.box li+li{margin-top:8px}
    .strip{display:flex;height:15px;margin:12px 0;border-radius:7px;overflow:hidden}
    .key{display:grid;grid-template-columns:repeat(4,1fr);font-size:14px;gap:6px;margin:6px 0 14px}
    .key i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:5px}
    .key strong{display:block;font-size:19px}
    .scroll{overflow:auto;max-width:100%}table{width:100%;font-size:14px;border-collapse:collapse}
    th,td{text-align:left;padding:8px 10px;border-bottom:1px solid #e6ebea;vertical-align:top}
    th{color:#34515c;background:#e6efed;white-space:nowrap}tbody tr:nth-child(even){background:#f7f9f9}
    tbody tr:last-child td{border:0}tbody tr:hover{background:#e9f4f1}
    .rollup{padding:0}.rollup td{white-space:nowrap}.rollup td:first-child{font-weight:650}
    .rollup td:last-child{color:var(--green);font-weight:700}
    .row{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
    article{margin:13px 0;scroll-margin-top:10px}
    article .row{padding-bottom:10px;border-bottom:1px solid #e3ebea;gap:6px}
    article h3{font-size:18px;margin:0}article h3 b{color:var(--green);margin-right:10px}
    .hp{font-size:14px;color:var(--muted)}.lost{color:#a3431d}
    .sides{grid-template-columns:1.1fr 1fr;margin:12px 0;gap:20px}
    .sides>div{min-width:0}.sides p{margin:2px 0 5px}
    .foot{background:#f2f6f5;margin:8px 0;padding:9px 12px;font-size:14px;border-radius:7px}
    .chips{display:flex;gap:5px;flex-wrap:wrap;margin:5px 0 8px}
    .chips span{border-radius:6px;padding:2px 8px;background:#dff2ec;color:#095c52;font-size:14px}
    .chips .off{background:#edf0f3;color:#53646f}
    em{font-style:normal;color:#945026;font-size:14px}
    details{margin-top:10px}summary{color:var(--green);font-size:14px;font-weight:600;cursor:pointer}
    details .sides{grid-template-columns:1fr 1fr}
    details td+td{white-space:nowrap}details table{font-size:13px}
    details th,details td{padding:6px}
    details .sources td:nth-child(2),details .sources td:nth-child(3){white-space:normal}
    .contribution td:last-child{white-space:normal;color:var(--ink);font-weight:400}
    footer{margin:20px 0 0;font-size:14px}
    @media(max-width:780px){
     main{padding:14px 10px}header{padding:18px}.metrics{grid-template-columns:1fr 1fr;gap:7px}.metrics div{padding:9px 12px}.metrics b{font-size:22px}
     .split,.sides,details .sides{grid-template-columns:1fr;gap:9px}
     .box,article{padding:13px}.key{grid-template-columns:1fr 1fr}
     .rollup th:first-child,.rollup td:first-child{position:sticky;left:0;background:#f3f7f6}
     .rollup th,.rollup td{padding:7px}.contribution td:nth-child(3){min-width:210px}
    }
    @media print{
     nav,button,summary,footer{display:none}body{background:white;font-size:10pt}main{padding:0}article,header,.box,tr{break-inside:avoid}header,.metrics div{color:#142c36;background:#eef4f2}
     header small,header p,.metrics b{color:#142c36}.scroll{overflow:visible}th,td{font-size:9pt;padding:4px}
     .sides,.split{grid-template-columns:1fr 1fr}.rollup td{white-space:normal}
    }
    """

    fast=[]
    for z in summary:
        r=z['r'];f=r["delta"]
        fast.append([f'R{r["round"]}',sum(z['cost'].values()),z["buy"],*(f'+{f[k]}' if f.get(k) else '·' for k in bonds[:5]),layers({k:f[k] for k in bonds[5:] if k in f}) if any(k in f for k in bonds[5:]) else "·",r["effective"]])
    scan=ht(["回合","实花","用途及金额",*bonds[:5],"其他新增","有效层"],fast,"fast")
    scan=re.sub(r"<td>(R\d+)</td>",r'<td><a href="#\1">\1</a></td>',scan)
    colors=["#086e5e","#37749b","#d3923a","#8072ac"]
    h=['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
       f'<title>{title} · N20 灵巧局</title><style>{css}</style></head><body><main id="top"><header><small>卫戍协议　／　离线复盘</small>',
       f'<h1>{title}</h1><p>{meta}</p><p>{intro}</p><div class="metrics">']
    for k,v in [("总到账 / 实花","193 / 191 费"),("刷新总数 / 免费","57 / 19 次"),("累计新增","784 层"),("最终生效","750 层")]:
        h.append(f'<div>{k}<b>{v}</b></div>')
    h.extend(['</div></header><nav><a href="#cash">资金去向</a><a href="#scan">15 轮速查</a><a href="#list">逐回合操作</a><a href="#stack">累计层数</a><a href="#src">干员贡献</a><a href="单局复盘.html">战斗与站位 ↗</a></nav>',
              '<div class="split" id="cash"><section class="box"><h3>191 费花在哪里</h3><div class="strip">'])
    for col,k in zip(colors,types):h.append(f'<div style="flex:{allcost[k]};background:{col}"></div>')
    h.append('</div><div class="key">')
    for col,k in zip(colors,types):
        h.append(f'<div><i style="background:{col}"></i>{k}<strong>{allcost[k]} 费</strong><small>{pct(allcost[k])}</small></div>')
    h.extend(['</div><p>资金来源为'+money_items(allin)+'。</p><p class="sub">'+cashdesc+'</p></section>',
              '<section class="box"><h3>三个转折</h3><ul>'+''.join('<li>'+s+'</li>' for s in points)+'</ul></section></div>',
              '<h2 id="scan">15 轮速查</h2><p class="sub">数字为实际费用，含 + 号的数值为本轮新增层数。最右列为回合末已激活的层数合计。点回合号查看操作明细。</p><div class="rollup">'+scan+'</div>',
              '<div class="row" id="list"><h2>每轮买了什么，叠了什么</h2><button id="toggle" type="button" hidden>展开全部流水</button></div>',
              '<p class="sub">操作按用途归类，数字是实付费用。每轮可展开查看原始顺序、逐笔余额和叠层来源。★ 代表精锐，# 后为本局编号。</p>',
              '<nav>'+''.join(f'<a href="#R{i}">R{i}</a>' for i in range(1,16))+'</nav>'])
    for z in summary:
        r=z["r"];i=r["round"];paid=sum(z["cost"].values());lost=r["hpIn"]>r["hpOut"]
        cl="hp lost" if lost else "hp"
        balance=f' · 清零 {r["unused"]} 费' if r["unused"] else ""
        h.append(f'<article id="R{i}"><div class="row"><h3><b>R{i:02d}</b>{r["level"]} 本　{r["kind"]}</h3><span class="{cl}">生命 {r["hpIn"]} → {r["hpOut"]}</span></div>')
        h.append(f'<div class="sides"><div><strong>实花 {paid} 费 / 到账 {r["moneyIn"]} 费{balance}</strong><p>{e(z["buy"])}</p><div class="sub">到账　{e(money_items(z["income"]))}</div>')
        if z["sold"]:h.append('<div class="sub">出售　'+e(text(z["sold"]))+'</div>')
        h.append(f'</div><div><strong>新增 {z["gross"]} 层</strong>　有效层 {r["effective"]-z["change"]} → {r["effective"]}<div class="chips">')
        for k in bonds:
            if k not in r["delta"]:continue
            cl=' class="off"' if k not in r["active"] else ""
            h.append(f'<span{cl}>{k} +{r["delta"][k]}</span>')
        if not r["delta"]:h.append('<small>尚无叠层</small>')
        h.append('</div>')
        if z["details"]:h.append('<em>'+z["details"]+'。</em>')
        h.append(f'</div></div><div class="foot">{e(z["note"])}</div><details><summary>逐笔收支与叠层来源</summary><div class="sides">')
        h.append('<div><h3>资金流水</h3>'+ht(lhead,ledger(z))+'</div>')
        h.append('<div><h3>层数来源</h3>'+(ht(ghead,srchead(z),"sources") if r["gains"] else '<p>本轮没有叠层。</p>'))
        h.append('<p class="sub">累计　'+layers(r['total'],False)+'</p><p class="sub">生效盟约　'+text(r["active"])+'</p></div></div></details></article>')
    h.extend(['<h2 id="stack">每轮结束时的累计层数</h2><p>'+layerdesc+'</p><p class="sub">＊ 表示当前未激活。表中仍显示此前累积的层数。</p>',
              '<div class="rollup">'+ht(stackhead,[stackrow(z) for z in summary])+'</div>',
              '<h2 id="src">叠层来源排名</h2><p class="sub">'+srcexplain+'</p><div class="rollup">'+ht(shead,srcs,'contribution')+'</div>',
              '<footer><a href="#top">返回顶部 ↑</a>　<a href="逐回合收支与叠层.md">文字版</a>　<a href="本局数据.json">原始数据</a></footer></main>',
              """<script>
    const btn=document.getElementById("toggle");
    const parts=[...document.querySelectorAll("details")];
    btn.hidden=false;
    function sync(){btn.textContent=parts.every(x=>x.open)?"收起全部流水":"展开全部流水"}
    btn.onclick=()=>{const next=!parts.every(x=>x.open);parts.forEach(x=>x.open=next);sync()};
    parts.forEach(x=>x.addEventListener("toggle",sync));
    </script></body></html>"""])
    (BASE/(title+".html")).write_text("\n".join(h),encoding="utf-8")
    print("账目核对通过",allin,allcost,allfree,unused)
    print("叠层核对通过",running,srcs[:4])


if __name__ == "__main__":
    main()
