"""从同一份已核对的逐轮数据生成两种阅读格式。"""
from collections import Counter
from html import escape as esc
from itertools import groupby

ORDER="精准 远见 聚合 卡西米尔 莱塔尼亚".split()
ARROW={"左":"←","右":"→","上":"↑","下":"↓"}
def joined(vals):return "、".join(vals) or "无"
def fmt(d,plus=False):
    keys=ORDER+sorted(set(d)-set(ORDER))
    return joined(f"{n}{' +' if plus else ' '}{d[n]}" for n in keys if d.get(n,0))
def name(u):
    return u["name"]+("★" if u["elite"] else "")+"#"+str(u["uid"])
def position(u):
    return ("("+",".join(map(str,u["pos"]))+") "+ARROW[u["facing"]]) if u["pos"] else "整备区"
def items(u):return "、".join(u["equipment"])
def prettylog(step):
    return step["action"]+("  "+" / ".join(f"{k} {v}" for k,v in zip(step['page'],step['costs'])) if 'page' in step else "")
def count(items):
    return joined(n+" ×"+str(c) for n,c in Counter(items).items())
def waves(row):
    groups=row["groups"]
    return "；".join(k+"路 "+count(o['name'] for o in groups if o['gate']==k for _ in range(o['count'])) for k in ('上','下') if any(o['gate']==k for o in groups))
def ending(row):
    b=row["battle"]
    return "，".join(s for s in [f"击倒 {b['killed']}/{b['total']}",
        "漏过 "+count(x['name'] for x in b["enemies"] if x["state"]=="漏过") if b["leaks"] else "",
        "到时未击倒 "+count(x['name'] for x in b["enemies"] if x["state"]=="到时未击倒") if b["timeout"] else "",
        f"败北时另有 {b['remaining']} 个敌人仍在场或待出现" if b["remaining"] else "",
        f"赏金 {row['reward']} 费计入下轮" if row['reward'] else ""] if s)+"。"
def event(row):
    t=row["event"]
    if not t:return ""
    return "悬赏  "+" / ".join(("✓ " if i==t["pick"] else "")+f"{o['name']}（风险 {o['risk']}，每只 {o['gold']} 费，{o.get('rounds',1)} 轮）" for i,o in enumerate(t["options"],1))
def squad(row):
    return sorted((u for u in row['roster'] if u["pos"]),key=lambda u:(-u["pos"][1],u["pos"][0]))
def changes(row):
    return joined(name(u)+(" · "+items(u) if items(u) else "") for u in row["roster"] if not u["pos"])
def review(row):
    t=row['positionTest']
    if t['originalLoss']!=t['selectedLoss']:
        return f"比较 {t['tested']} 个候选，初排预计损失 {t['originalLoss']} 点生命，选定方案损失 {t['selectedLoss']} 点。"
    return f"比较 {t['tested']} 个候选，初排和选定方案都损失 {t['selectedLoss']} 点生命。"
def numbers(row):
    return f"{row['hpIn']} → {row['hpOut']}"
def active(row):
    return joined(f"{k} {v} 人" for k,v in sorted(row["active"].items()))
def inactive(row):
    return fmt({k:v for k,v in row['total'].items() if k not in row["active"]})
def simple(row):
    return '，'.join(w['action'].replace('买 ','买').replace('卖 ','卖') for w in row['logs'] if w['action'].startswith(('买 ','卖 ','奖励选 ','升至')))
def sources(row):
    for phase,events in groupby(row['gains'],key=lambda g:g["phase"]):
        yield phase, "，".join(v["source"]+"（"+fmt(v["add"],True)+"）" for v in events)
def rules(doc):
    return [
        f"单人规程 20 级，小贾斯汀，初始 {doc['startLife']} 生命。地图 {doc['stage']}，特训为{joined(doc['training'])}。坐标从左下角 (1,1) 到右上角 (7,4)，上、下红门在 (8,4) 和 (8,1)，蓝门在 (0,1)。",
        "禁用核心盟约为"+joined(doc["coreBans"])+"。禁用附加盟约为"+joined(doc["extraBans"])+"。",
        "自编干员为"+joined(f"{i} 阶 {n}" for n,i in doc["custom"].items())+"。计划前期用三精准覆盖远程，中期借空弦和渡桥叠远见，五本找迷迭香开助力。",
        f"种子 {doc['seed']}。同一份 BP、商店随机流和波次，只记录实际选定的一条路线。刷新按当时剩余副本加权，同店不放回，精锐按合成张数占池。休整余款清零。基金按 1 至 6 等概率抽取，所得数等于冷却回合。",
        "累计层包括已获得但目前未激活的层。有效层只统计当轮已激活盟约。空弦按上一轮站位在休整初结算。夏栎和星源在整备区也能叠层。镜匠按在场副本分别结算。阵容中带有被禁用盟约的干员仍按本局卡池规则判定是否可抽。",
        f"本局共比较 {doc['nBoards']} 个站位或替补候选。先保生命，再看叠层、治疗与收益。第 10、11 回合也比较了替补组合。已知当轮的敌人配置和入场时间，因此会比实际操作掌握更多信息。候选损失只比较同一轮，不能把各轮的差额直接相加。",
        "商店、敌人属性和波次来自桌面仓库。战斗按 0.25 秒步长近似移动、阻挡、技能、狂躁损伤、治疗和复活。地图按最短路径，时限取旧单局配置。按漏过或到时未击倒一名扣 1 点生命，每轮最多扣 10 点。特殊伤害、敌人机制、召唤、索敌与技能细节有简化，战斗时长、漏怪、击杀和层数均为模拟值。",
        "战败时停止计数，未触发的夜莺战后收益不计入。第 12 至 15 回合未进入。没有调用 Maa、截图或操作游戏。"]
def lessons():
    return [
        "R7 的关键是把两名镜匠分别放在 (5,1) 和 (4,1)。两路汇合后还能再挡一次，预计只漏一台投石机。空弦面前是渡桥，下一轮优先叠远见。",
        "R8 夜莺与瑰盐激活聚合，与镜匠激活协防。两名医疗都能覆盖前排，本轮没有漏怪，但 85 秒结束时仍有两只马特奥的近卫，扣了 2 点生命。",
        "R10 金镜匠只占一个格子。初排只留一名前排，预计损失 7 点。补回泡泡和锏后只漏一只灼藤，代价是第二张霍尔海雅和逻各斯没上场。",
        "R11 留五本刷了 8 次。全局没有刷到迷迭香，最终上场名单也没点亮助力。双承曦按同一个名字计数，配空弦只算两精准。五套候选阵容都耗尽剩余 6 点生命。",
        "最终有精准 72、远见 37、聚合 33，共 142 层有效。卡西米尔 11 和莱塔尼亚 8 均未激活。此时离 351 层还有 209 层，后面即使守住也需要加速叠层。"]
def markdown(doc):
    rows=doc["rounds"]
    out=["# 卫戍协议 · 单人 20 级离线模拟","",
         "**第 11 回合止步。** 通过 10 轮，主动刷新 23 次。累计获得 161 层，终局有效 142 层。","",
         "## 回合速查","","| 回合 | 本 | D | 生命 | 主要操作 | 新增层数 | 有效层 |","|---:|---:|---:|---|---|---|---:|"]
    for z in rows:
        out.append(f"| {z['round']} | {z['level']} | {z['rolls']} | {numbers(z)} | {simple(z)} | {fmt(z['delta'],True)} | {z['effective']} |")
    out.extend(["","## 关键决定和失利原因","",*["- "+s for s in lessons()],"","## 本局设置与计算口径","",*["- "+s for s in rules(doc)],"",
                "下文中的 ★ 表示精锐，# 后为本局编号。同名普通干员分别计入库存，同一盟约按不同干员名激活。收入包含出售、奖励和道具返还。"])
    for z in rows:
        b=z['battle']
        out+=["",f"## R{z['round']:02d} · {z['kind']} · {z['level']} 本 · 生命 {numbers(z)}","",z["note"],"",
              f"- 总入账 {z['moneyIn']} 费，刷新 {z['rolls']} 次，剩余 {z['unused']} 费。",f"- {waves(z)}。",f"- 快判为{z['verdict']}。{review(z)}",
              f"- 模拟作战 {b['seconds']:g} 秒。{ending(z)}",f"- 激活盟约为 {active(z)}。",f"- **本轮新增 {fmt(z['delta'],True)}。当前有效 {z['effective']} 层。**",
              f"- 累计 {fmt(z['total'])}。其中未激活的有 {inactive(z)}。"]
        if z["event"]:out+=["- "+event(z)]
        out+=["","### 逐项叠层",""]
        out += (["- "+a+"　"+d for a,d in sources(z)] or ["本轮没有新增层数。"])
        out+=["","### 上场和整备","","| 坐标与朝向 | 干员 | 装备 | 施放次数 |","|---|---|---|---:|"]
        for u in squad(z):
            a=b['individual'][str(u['uid'])]
            out.append(f"| {position(u)} | {name(u)} | {items(u) or '—'} | {a['casts']} |")
        out+=["","整备区　"+changes(z),"","### 操作流水","","商店里最后一格为装备，数字为本次展示时的价格。布阵流水的两位数字依次为横坐标和纵坐标。","","| 操作 | 费用变化 | 余额 |","|---|---:|---:|"]
        for x in z["logs"]:
            out.append(f"| {prettylog(x)} | {x['delta']:+} | {x['balance']} |")
    out+=["","## 复算","","在仓库根目录用 Python 3.10 或以上版本运行。","","```powershell","py -3 -B -X utf8 -m stronghold.replay.fund.replay","py -3 -B -X utf8 -m stronghold.replay.fund.positions","```","","第一条复算选定路线并重新生成记录，第二条另行检查站位候选。"]
    return "\n".join(out)+"\n"

STYLE="""
*{box-sizing:border-box}body{margin:0;background:#f3f5f4;color:#203441;font:15px/1.65 "Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main,nav>div,header>div{max-width:1150px;padding:0 24px;margin:auto}header{background:#112937;color:white;padding:30px 0 22px;border-top:5px solid #41c6af}
h1,h2,h3,p{margin:0 0 12px}h1{letter-spacing:.02em;font-size:clamp(26px,4vw,38px)}h2{font-size:22px}h3{font-size:16px;margin-top:13px}
.kicker{color:#72dac6;font:600 13px/1.7 Consolas,monospace;letter-spacing:.1em}header p{color:#d1e1e6}
nav{position:sticky;top:0;z-index:2;background:#fff;border-bottom:1px solid #d3dfe0}
nav>div{display:flex;gap:4px;overflow:auto;padding-top:10px;padding-bottom:10px}a{text-decoration:none;color:#096e68}
nav a{padding:5px 13px;border-radius:5px;white-space:nowrap;font-weight:600}nav a:hover,nav a.on{background:#10756e;color:white}
section{margin:20px 0;background:white;padding:24px 28px;border:1px solid #dce7e6;border-radius:10px;scroll-margin-top:74px}
.flex{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}.wrap{overflow:auto}
table{border-collapse:collapse;width:100%;font-size:14px;text-align:left}td,th{padding:8px 9px;border-bottom:1px solid #e6eded}td{vertical-align:top}th{color:#466470;background:#f0f5f5;font-size:13px;white-space:nowrap}
tr:last-child td{border-bottom:0}tbody tr:hover{background:#f6faf9}
td:nth-child(1),.num{white-space:nowrap}
summary{cursor:pointer;font-weight:600;padding:10px 0;color:#166f6a}
details{border-top:1px solid #dee7e7;margin-top:10px}
li{margin-bottom:7px}
.tag{font-weight:600;color:#11675e;background:#e3f4ed;padding:4px 10px;border-radius:4px}
.red{color:#b4462e;font-weight:600}
.split{display:grid;grid-template-columns:minmax(0,1.4fr) minmax(290px,1fr);align-items:start;gap:22px}
.map{display:grid;grid-template-columns:repeat(7,1fr);gap:3px;padding:6px;background:#213743;border-radius:5px}
.box{min-height:62px;display:flex;flex-direction:column;justify-content:center;text-align:center;border-radius:3px;font-size:13px;line-height:1.32;padding:3px;color:#d6e5e8;background:#3e5965;overflow-wrap:anywhere}
.box small{font:11px Consolas,monospace;opacity:.87}.void{background:#192c39;color:#6f8893}.placed{background:#a4ebd7;color:#133835;font-weight:bold}
.gold{background:#f4d188;color:#513611}.quiet{color:#576f7c;font-size:13px}.result{padding:12px 14px;background:#f0f6f6;border-left:3px solid #13a493;margin:12px 0}
.row{display:grid;grid-template-columns:75px 1fr;gap:9px;margin:8px 0}.row strong{color:#187166}
.meter{display:flex;gap:9px;align-items:center}.meter i{display:block;width:115px;background:#e8eff0;height:8px;border-radius:3px;overflow:hidden}.meter b{display:block;height:100%;background:#138779}
@media(max-width:780px){.split{grid-template-columns:1fr;gap:3px}main,header>div,nav>div{padding-left:10px;padding-right:10px}section{padding:15px 12px}.box{font-size:11px;padding:2px;min-height:56px}nav a{padding:4px 9px}td,th{padding:6px}.row{grid-template-columns:62px 1fr}.meter i{display:none}}
@media print{nav{display:none}section{break-before:page;border:none;padding:0}section:first-child{break-before:auto}body{background:white}.split{grid-template-columns:1fr 1fr}.box{border:1px solid #9ab;color:black}}
"""
def table(headers,entries):
    return '<div class="wrap"><table><thead><tr>'+''.join(f'<th>{x}</th>' for x in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join(f'<td>{v}</td>' for v in data)+'</tr>' for data in entries)+'</tbody></table></div>'
def more(title,inner):
    return '<details><summary>'+esc(title)+'</summary>'+inner+'</details>'
def card_list(vals):
    return "<ul>"+"".join("<li>"+esc(x)+"</li>" for x in vals)+"</ul>"
def grid(doc,z):
    tiles=doc["tiles"].split()
    at={tuple(u["pos"]):u for u in squad(z)}
    t=['<div class="map">']
    for y in range(4,0,-1):
        for x in range(1,8):
            u=at.get((x,y))
            tile=tiles[4-y][x-1]
            kind=('gold' if u["elite"] else 'placed') if u else "void" if tile in "#_" else ""
            main=esc(u["name"])+ARROW[u["facing"]] if u else {"#":"×","_":"通道","m":"沼","^":"高台","=":"工事",".":"·"}[tile]
            t.append(f'<div class="box {kind}"><small>{x},{y}</small>{main}</div>')
    return ''.join(t)+'</div>'
def web(doc):
    rows=doc["rounds"]
    title="卫戍协议 · N20 单局复盘"
    html=['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
          '<title>'+title+'</title><style>'+STYLE+'</style><body><header><div>',
          '<div class="kicker">OFFLINE &nbsp; / &nbsp; M06 &nbsp; / &nbsp; SEED 20261226</div>',
          '<h1>'+title+'</h1><p>小贾斯汀　·　元素 / 致命　·　通过 10 回合，R11 生命耗尽</p>',
          '<b>主动刷新 23 次　 /　累计 161 层　 /　有效 142 层</b></div></header>',
          '<nav><div><a href="#topline">总览</a>']
    for z in rows:
        html.append('<a href="#r{0}">R{0:02d}</a>'.format(z['round']))
    html+=['</div></nav><main><section id="topline"><h2>逐轮看叠层</h2><p>精准最早在第 1 回合获得，第 4 回合才激活。最后 142 层来自精准 72、远见 37 和聚合 33。卡西米尔和莱塔尼亚共 19 层留在账上，未激活。</p>']
    entries=[]
    for z in rows:
        eff=z['effective']
        entries.append((f'<a href="#r{z["round"]}"><b>R{z["round"]:02d}</b></a>',z["level"],z['rolls'],numbers(z),fmt(z['delta'],True),
                        f'<div class="meter"><i><b style="width:{eff*100/142:g}%"></b></i>{eff}</div>'))
    html+=[table(['回合','本','D','生命','本轮新增','有效层'],entries),'<h3>关键决定</h3>',card_list(lessons()),more("BP、地图与模拟假设",card_list(rules(doc))),'</section>']
    for z in rows:
        b=z['battle'];i=z['round']
        html += [f'<section id="r{i}"><div class="flex"><h2>R{i:02d}　{z["kind"]}　<span class="red">生命 {numbers(z)}</span></h2><span class="tag">{z["level"]} 本　刷新 {z["rolls"]} 次　入账 {z["moneyIn"]} 费</span></div>',
                 '<p>'+esc(z["note"])+'</p>','<p class="quiet">'+esc(simple(z))+'</p>',
                 '<div class="split"><div><h3>开战站位</h3>'+grid(doc,z),
                 '<p class="quiet">左下角为 (1,1)。黄色为精锐，箭头指向攻击或治疗方向。</p>',
                 '<p><b>整备区</b>　'+esc(changes(z))+'</p></div><div>',
                 '<h3>本轮叠层　·　有效 '+str(z["effective"])+' 层</h3>',
                 table(["盟约","新增","累计","状态"],[(k,"+"+str(z["delta"].get(k,0)),z["total"][k],'<b style="color:#0e766b">激活</b>' if k in z["active"] else "未激活")for k in ORDER if k in z['total']]),
                 '<p class="quiet">在场与整备区激活情况　'+esc(active(z))+'</p></div></div>']
        for a,d in sources(z):
            html.append('<div class="row"><strong>'+esc(a)+'</strong><span>'+esc(d)+'</span></div>')
        if not z['gains']:html.append('<p>本轮没有新增层数。</p>')
        html+=['<div class="result"><b>'+f'快判{z["verdict"]}　·　战斗约 {b["seconds"]:g} 秒</b><br>'+esc(ending(z))+'<br>'+esc(review(z))+'</div>']
        if z["event"]:html.append("<p>"+esc(event(z))+"</p>")
        html+=['<p>'+esc(waves(z))+'</p>',
               more('商店、买卖和操作流水', '<p class="quiet">商店最后一格是装备。每张牌后面标注当时的价格，入账包含出售、基金与道具回款。</p>'+table(["序号","操作与发牌","收支","余额"],[(j,esc(prettylog(a)),f'{a["delta"]:+}',a['balance'])for j,a in enumerate(z['logs'],1)])),
               more('阵容、携带装备与战斗估算',table(['坐标','干员','装备','技能次数','估算伤害','估算治疗'],[(position(u),esc(name(u)),esc(items(u)) or "—",*["{:,}".format(b["individual"][str(u["uid"])][k]) for k in ('casts','damage','heal')]) for u in squad(z)])),
               more('出怪时间与敌人面板',table(['路线','敌人','数量','首发秒','生命','攻击','防御','法抗'],[(g['gate'],esc(g['name']),g['count'],f"{g['first']:g}",f"{g['hp']:,}",g['atk'],g['defense'],g['res'])for g in z['groups']])),
               '</section>']
    html+=['</main><script>const ss=[...document.querySelectorAll("section")],links=[...document.querySelectorAll("nav a")];function mark(){let i=ss.filter(s=>s.getBoundingClientRect().top<110).length-1;if(window.innerHeight+window.scrollY>=document.body.scrollHeight-2)i=ss.length-1;links.forEach((l,j)=>l.classList.toggle("on",j===Math.max(0,i)))}window.addEventListener("scroll",mark,{passive:true});mark()</script></body></html>']
    return "\n".join(html)
def write_reports(path,doc):
    (path/'模拟记录.md').write_text(markdown(doc),encoding='utf8')
    (path/'单局复盘.html').write_text(web(doc),encoding='utf8')
