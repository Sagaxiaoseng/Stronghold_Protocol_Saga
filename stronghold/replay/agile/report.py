"""生成本局战报。依赖同目录的复算输出，生成的网页可直接离线打开。"""
from html import escape
from collections import Counter

ORDER="灵巧 精准 奥术 奇迹 远见 炎 谢拉格 坚守".split()
ARROW={"上":"↑","下":"↓","左":"←","右":"→"}
def join(a):return "、".join(a) or "—"
def pos(p):return "({},{})".format(*p)
def name(u):return u["name"]+("★" if u["elite"] else "")+"#"+str(u["uid"])
def fmt(kvs,inc=False):
    return join(k+(" +" if inc else " ")+str(kvs[k]) for k in (*ORDER,*sorted(set(kvs)-set(ORDER))) if kvs.get(k))
def num(n):return f"{n:,}"
def free(r):return sum(a['action'].startswith('D') and a['delta']==0 for a in r['logs'])
def E(x):return escape(str(x))
def sec(x):return f"{x:g} 秒"

CSS="""
*{box-sizing:border-box}body{background:#f2f5f4;color:#172935;font-family:"Segoe UI","Microsoft YaHei UI",sans-serif;font-variant-numeric:tabular-nums;margin:0;line-height:1.65}main{max-width:1180px;margin:auto;padding:22px}header{background:#142f3a;color:#fff;border-radius:16px;padding:30px}header small{color:#a3e8d7;letter-spacing:2px}h1,h2,h3,p{margin:0}h1{font-size:clamp(25px,4.1vw,41px);margin:7px 0}h2{font-size:22px;margin:30px 0 13px}h3{font-size:16px;margin:18px 0 7px}p{font-size:15px;margin:9px 0}a{color:#10695d;text-underline-offset:3px}em{color:#a3492c;font-style:normal}nav{display:flex;gap:6px;flex-wrap:wrap;margin:16px 0}nav a{background:#fff;text-decoration:none;font-weight:600;padding:5px 10px;border-radius:6px}.summary{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-top:16px}.metric{padding:12px;background:#244653;border-radius:8px;color:#c9e4e4}.metric strong{display:block;font-size:23px;color:white}.wrap{overflow:auto;border-radius:10px;border:1px solid #dce6e4;margin:10px 0;background:white}table{border-collapse:collapse;width:100%;font-size:14px}th,td{text-align:left;vertical-align:middle;padding:8px 11px;white-space:nowrap;border-bottom:1px solid #e7edec}th{background:#e1eae9;color:#254450}th:first-child,td:first-child{position:sticky;left:0;background:inherit}tr{background:#fff}thead tr{background:#e1eae9}tr:last-child td{border-bottom:none}tbody tr:nth-child(even){background:#f8fbfa}tbody tr:hover{background:#e1f6f1}td.l{min-width:205px;max-width:480px;white-space:normal}.card{background:white;border:1px solid #dbe5e5;border-radius:12px;padding:14px 19px;margin:12px 0}.card h3:first-child{margin-top:1px}.card summary{cursor:pointer;color:#126958;font-weight:650;padding:7px 0}.card details{border-top:1px solid #e0eae8;margin-top:11px}.row{display:flex;gap:12px;flex-wrap:wrap;align-items:center}.row h3{margin:0;font-size:18px}.badge{padding:3px 8px;border-radius:5px;background:#dff3ee;color:#096355;font-size:13px}.bad{background:#fae7dd;color:#96351c}.row a{margin-left:auto;font-size:12px}.hint{color:#506676;font-size:13px}.plus{border-left:3px solid #288c7d;padding-left:10px;color:#095e57}.grid{display:grid;grid-template-columns:24px repeat(10,minmax(21px,1fr));gap:3px}.grid span{border-radius:4px;min-height:26px;display:grid;place-items:center;font-size:13px;background:#f0f3f5;color:#8da2a9}.grid .axis{background:transparent;color:#566a77}.grid .foe{background:#f7cbbb;color:#85270d}.grid .atk{background:#b8e6de;color:#035749}.grid .touch{background:#ffc356;color:#4d2700;font-weight:bold}.compare{display:grid;grid-template-columns:1fr 1fr;gap:15px}.compare section{padding:14px;background:#fff;border-radius:12px}.compare h3{margin:0 0 7px}.board td,.board th{text-align:center;font-size:13px;min-width:62px;padding:7px 4px}.board .set{background:#ddf3ed;color:#155e55;font-weight:bold}.board .edge{color:#8b3922;border:2px solid #eba789}.board .blue{color:#155998}.board .red{color:#952e1c}footer{padding:28px 0;color:#506676}small{font-size:12px}
@media(max-width:760px){main{padding:12px}header{padding:18px}.summary{grid-template-columns:1fr 1fr}.metric strong{font-size:20px}.compare{grid-template-columns:1fr}.card{padding:13px}th,td{padding:7px 9px}h2{font-size:20px}}
@media print{body{background:white}nav,summary,.row a{display:none}.wrap{overflow:visible}main{padding:0}.card{break-inside:avoid}td,th{white-space:normal;font-size:11px}}
"""

def battle_grid(doc,r):
    placed={tuple(u["pos"]):u for u in r["roster"] if u["pos"]}
    tiles=doc["tiles"].split()
    result=['<div class="wrap"><table class="board"><thead><tr><th>y / x</th>'+''.join(f'<th>{i}</th>' for i in range(9))+'</tr></thead><tbody>']
    for y in range(4,0,-1):
        result.append(f'<tr><th>{y}</th>')
        for x in range(9):
            cl=""
            if x==0:label,cl=("蓝门","blue") if y==1 else ("","")
            elif x==8:label,cl=("红门","red") if y in (1,4) else ("","")
            elif (x,y) in placed:
                u=placed[x,y];cl="set"
                label=E(u["name"]+("★" if u["elite"] else ""))+ARROW[u["facing"]]
            else:label={"#":"×","X":"障","_":"路","=":"工事",".":"·"}[tiles[4-y][x-1]]
            if r["round"]==14 and x>=6 and y>=2:cl+=" edge"
            result.append(f'<td class="{cl}">{label}</td>')
        result.append("</tr>")
    return ''.join(result)+'</tbody></table></div>'

def diagram(c):
    from stronghold.core.board import reach
    from stronghold.combat.boss_position import hitbox
    op=c["coverage"]["23"];x,y=op["pos"]
    attack=reach(dict(name="霍尔海雅",elite=True,facing=op["facing"]),(x,y))
    area=hitbox(c["bodyCenter"],c["bossShape"][::-1])
    cells=['<section><h3>'+E(c["case"])+'　'+str(len(attack&area))+' 格相交</h3><div class="grid">']
    for j in range(4,-1,-1):
        for i in range(11):
            p=(i,j)
            if not i or not j:cl,txt="axis",i or j or ""
            elif p in attack and p in area:cl,txt="touch","✓"
            elif p in area:cl,txt="foe","茧" if list(p)==c["bodyCenter"] else ""
            elif p in attack:cl,txt="atk","霍" if p==(x,y) else ""
            else:cl,txt="",""
            cells.append(f'<span class="{cl}">{txt}</span>')
    return ''.join(cells)+f'</div><p class="hint">霍尔海雅 {pos(op["pos"])} 朝{op["facing"]}　对本体伤害 {num(op["bodyDmg"])}</p></section>'

def write_reports(folder,d):
    rows=d["rounds"]; last=rows[-1]; cc=d["bossChecks"]
    assert len(rows)==15 and len(cc)==7
    html=['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>灵巧开局 · N20 离线复盘</title><style>',CSS,'</style></head><body><main id="top">']
    md=['# 卫戍协议 · 个人 20 级 · 灵巧开局\n']
    def para(s,cl=""):
        md.append(s+'\n');html.append(f'<p class="{cl}">{E(s)}</p>')
    def section(s,key):
        md.append("## "+s+"\n");html.append(f'<h2 id="{key}">{E(s)}</h2>')
    def table(head,values,wide=(),jump=False):
        head=head.split();values=list(values)
        md.append('| '+' | '.join(head)+' |')
        md.append('|'+'---|'*len(head))
        html.append('<div class="wrap"><table><thead><tr>'+''.join('<th>'+E(h)+'</th>' for h in head)+'</tr></thead><tbody>')
        for row in values:
            assert len(row)==len(head),(head,row)
            md.append('| '+' | '.join(str(t).replace('|','｜') for t in row)+' |')
            html.append('<tr>')
            for i,x in enumerate(row):
                value=E(x)
                if jump and not i:value=f'<a href="#{value}">{value}</a>'
                tag=' class="l"' if i in wide else ''
                html.append('<td'+tag+'>'+value+'</td>')
            html.append('</tr>')
        html.append('</tbody></table></div>');md.append('')
    def more(title):
        html.append("<details><summary>"+E(title)+"</summary>")
        md.append("<details><summary>"+title+"</summary>\n")
    def close():
        html.append("</details>");md.append("</details>\n")
    rolls=sum(r['rolls'] for r in rows);freebies=sum(map(free,rows))
    title=f'{d["result"]} · 余 {last["hpOut"]} 生命'
    metrics=[('调度中心',str(last['level'])+' 本'),('激活盟约总层数',last["effective"]),('刷新 / 其中免费',f'{rolls} / {freebies}'),('核心战斗',sec(last["battle"]["seconds"]))]
    intro=f'小贾斯汀 · 地图 {d["stage"]} · 种子 {d["seed"]} · 本地离线推演'
    md.append('**'+title+'**　'+intro+'\n')
    md.append('　'.join(k+' '+str(v) for k,v in metrics)+'\n')
    html.append('<header><small>卫戍协议　/　个人 20 级　/　灵巧开局</small><h1>'+E(title)+'</h1><div>'+E(intro)+'</div><div class="summary">'+''.join(f'<div class="metric">{k}<strong>{v}</strong></div>' for k,v in metrics)+'</div></header>')
    html.append('<nav><a href="#box">首领判定</a><a href="#rounds">回合总表</a><a href="#methods">口径</a>'+''.join(f'<a href="#R{i}">R{i}</a>' for i in range(1,16))+'</nav>')
    para("R1 拿到镜匠和卡达，R2 用霜叶开灵巧。R5 云迹合金继续叠层，R6 补齐精准和奇迹，R7 拿空弦。R9 远见开启，R10 再上五本，买两张霍尔海雅合金。最后靠双艾雅法拉和圣聆初雪处理两轮首领。")
    para("最危险的是 R5 隐匿波，一轮掉了 6 点生命。R8 又漏 4 个，买下的余没有进入实选阵容。这两轮合计损失 10 点。R11 后一直保住 8 点生命。")
    para("本局仅模拟一把。商店、敌人和事件按种子生成，买卖由模型参考项目动态评分和试排决定。单局结果不能推算实机通关率。","hint")
    section("为什么只差一格就打不到茧","box")
    para("攻击范围只要碰到受击区域的任意一格就能命中，碰到多个格子也只算一个目标。茧的出生点在 (8,2)，受击中心上移到 (8,3)。横向 5 格覆盖 x=6–10，纵向 3 格覆盖 y=2–4。部署区右侧之外的受击格仍然参与计算。")
    para("旧阵的霍尔海雅在 (3,1) 朝右，最远一列只够到 (6,1)。中心上移后失去唯一交点，云迹也失去第一行的三个交点。旧阵共少了两处输出。其余干员会多打约 20 秒，所以实际缺口小于两人原来的伤害之和。")
    html.append('<div class="compare">'+''.join(diagram(c) for c in cc[:4])+'</div>')
    html.append('<p class="hint">图中绿色为霍尔海雅常态射程，橙红色为茧的受击格，黄色勾号为共同格。横坐标延伸到第 10 列，仅示意判定区域。</p>')
    md.append("可打开[交互战报](单局复盘.html#box)查看射程与首领受击区的重叠示意图。\n")
    table("R14对照 霍尔海雅 共同格 对本体伤害 时间 茧剩余生命 扣血",
          [(c["case"],pos(o["pos"]),join(map(pos,o['cells'])),num(o['bodyDmg']),sec(c['seconds']),num(c['bossLeft']),c['loss'])
           for c in cc[:5] for o in [c["coverage"]["23"]]],(2,))
    para("只对调霍尔海雅和空弦就能通过。最终试排把霍尔海雅放到 (4,3)，普通艾雅法拉站 (4,2)，华法琳在 (3,2) 朝右。表中的单格对照只改判定框，用来检验错把巨型单位当作一个点的影响。")
    para("核心的铳会移动。本局按普通单位近似本体位置，三个碎铳之簧各自判定。下表保持 R15 阵容和操作一致，只改变铳本体的受击尺寸。")
    table("R15对照 时间 直击本体 碎铳传递 本体剩余 扣血",[(c['case'],sec(c['seconds']),num(c['direct']),num(c['transferred']),num(c["bossLeft"]),c["loss"]) for c in cc[5:]])
    share=last["battle"]['transferred']/5382000
    para(f"实选方案中，碎铳传递了 {share:.1%} 的本体失血。优先保证双羊和圣聆初雪覆盖碎铳的移动路径。华法琳在 (5,2) 朝左对准金羊 (4,2)，金羊同时处于灵巧范围内。")
    section("开局与特训","bp")
    para('核心禁用　'+join(d['coreBans'])+'。附加阵容不全　'+join(d['extraBans'])+'。本局灵巧可用。附加组被抽中后，其他来源的可用成员仍可凑出该盟约。')
    para('额外干员　'+join(f"{n}（{v}本）" for n,v in d["custom"].items())+"。")
    para("个人 20 级随机抽到两类特训，另有特异波次填满 15 轮。按出怪类型计共三类。")
    table("类别 来源 次数 出现轮次",[(k,'随机抽取' if k in d["training"] else '其余轮次',v,join('R'+str(r['round']) for r in rows if r['kind']==k)) for k,v in d["allocation"].items()])
    para("本图左下为 (1,1)，向右、向上递增。红门分别在 (8,4) 和 (8,1)，蓝门在 (0,1)。★ 表示精锐，# 后为本局编号。")
    for lane,path in d["paths"].items():para(lane+"路　"+" → ".join(map(pos,path)),"hint")
    section("每轮操作与层数","rounds")
    para("层数列显示回合末累计值。有效层只合计当轮已激活的盟约，未点亮的累计层单独保留。资金包括奖励、卖牌和回款。刷新不含首店，战斗时间为模拟游戏内时间。","hint")
    table("回合 特训 本 资金 刷/免 生命 灵巧 精准 奥术 奇迹 远见 有效层 战斗",
          [(f'R{r["round"]}',r["kind"],r["level"],r["moneyIn"],f'{r["rolls"]}/{free(r)}',f'{r["hpIn"]}→{r["hpOut"]}',*(r["total"].get(k,0) for k in ORDER[:5]),r["effective"],sec(r['battle']['seconds'])) for r in rows],jump=True)
    para("R7 结束灵巧达 53 层，后续可覆盖对角位置。R10 首次超过 350 有效层，R14 末奇迹达 111，R15 可以享受同本保底。")
    for r in rows:
        i=r['round'];b=r['battle']; team=[u for u in r['roster'] if u['pos']]
        bench=[u for u in r['roster'] if not u['pos']]
        a=r["positionTest"]
        headline=f'R{i}　{r["kind"]}　{r["level"]} 本'
        badges=[f'生命 {r["hpIn"]} → {r["hpOut"]}',f'{r["moneyIn"]} 费 · 余 {r["unused"]}',f'{r["rolls"]} 刷 · 免费 {free(r)}',f'有效 {r["effective"]} 层',sec(b['seconds'])]
        md.append('### '+headline+'\n');md.append('　'.join(badges)+'\n')
        html.append(f'<section class="card" id="R{i}"><div class="row"><h3>{headline}</h3>'+''.join('<span class="badge'+(' bad' if j==0 and b["loss"] else '')+'">'+E(v)+'</span>' for j,v in enumerate(badges))+'<a href="#rounds">回总表 ↑</a></div>')
        para(r['note'])
        if r["event"]:
            e=r['event']
            para(e['event']+'　'+join(('✓ ' if j==e["pick"] else '')+v['name']+(f'（风险 {v["risk"]}，击杀 +{v["gold"]} 费）' if "risk" in v else "") for j,v in enumerate(e["options"],1)))
        para('本轮新增　'+fmt(r['delta'],True),'plus')
        para('累计层数　'+fmt(r['total']))
        para('激活与计数　'+fmt(r['active']),'hint')
        result=f'{b["killed"]}/{b["total"]} 击杀，漏过 {b["leaks"]}，到时未击倒 {b["timeout"]}，随首领退场 {b["cleared"]}。'
        if i>=14:result+=f'首领剩余生命 {num(b["bossLeft"])}，超时扣血 {b["overtime"]}。'
        if i==14:result+=('已进入隐秘核心。' if r["qualify"] else '未进入隐秘核心。')
        para(result+f'比较 {a["tested"]} 个布阵，初排掉 {a["originalLoss"]}，实选掉 {a["selectedLoss"]}。')
        para("上阵　"+join(name(u)+pos(u["pos"])+ARROW[u["facing"]] for u in team),"hint")
        para("整备区　"+join(name(u) for u in bench),"hint")
        more("站位图、装备、技能与伤害")
        html.append(battle_grid(d,r))
        html.append('<p class="hint">× 为不可部署格，障为占位物，路为仅通行格。R14 橙框标出茧与图内重叠的受击格。</p>')
        keys="干员 坐标 装备 灵巧来源 开技 倒地 伤害 治疗"
        if i>=14:keys+=" 本体可打秒数 直伤"
        if i==15:keys+=" 碎铳可打秒数 对碎铳伤害"
        details=[]
        for u in team:
            k=str(u["uid"]);v=b['individual'][k]
            record=[name(u),pos(u["pos"])+ARROW[u["facing"]],join(u['equipment']),join(r["agilityCoverage"][k]),v['casts'],v["deaths"],num(v["damage"]),num(v["heal"])]
            if i>=14:record.extend([v["bodyTime"],num(v["bodyDmg"])])
            if i==15:record.extend([v["shardTime"],num(v["shardDmg"])])
            details.append(record)
        table(keys,details,(2,3))
        if i>=14:para("可打秒数统计能选到目标的时间窗，已扣除倒地、失能等时间。可能同时覆盖两个目标，也可能优先清理小怪。","hint")
        close()
        more("每笔收入、刷新牌面、买卖和换位")
        def lines():
            for j,q in enumerate(r["logs"],1):
                op=q['action']
                if "slot" in q:op+=f'（第 {q["slot"]} 位）'
                if 'page' in q:
                    op+='　'+join(f'{n} {v}费' for n,v in zip(q['page'],q['costs']))
                    if q.get("freeNext"):op+="　下次可免费刷新"
                yield j,op,f'{q["delta"]:+d}' if q["delta"] else '—',q['balance']
        table("步 操作 收支 余额",lines(),(1,))
        para("布阵日志中的两位数字依次为 x 和 y，例如 42右 表示 (4,2) 朝右。整备区记作备或短横线。","hint")
        close()
        more("层数来源与敌人面板")
        if r["gains"]:table("阶段 来源 新增",[(v['phase'],v['source'],fmt(v["add"],True)) for v in r['gains']],(2,))
        else:para("本轮没有叠层。")
        para("战前累计　"+fmt(r["start"]))
        para(f'波次 {r["wave"]}　常规成长倍率　生命 ×{r["stats"]["hp"]:.4f}，攻击 ×{r["stats"]["atk"]:.4f}。首领按本轮专用面板计。',"hint")
        table("入口 敌人 个数 首发秒 间隔秒 生命 攻击 防御 法抗",
              [(v['gate'],v['name']+('（悬赏）' if v['source']=='赏' else ''),v['count'],v['first'],v['spacing'],num(v['hp']),v['atk'],v['defense'],v['res']) for v in r['groups']])
        missed=Counter((v['gate'],v['state'],v['name']) for v in b["enemies"] if v['state'] not in ("击倒","退场"))
        if missed:para("未击倒　"+join(f'{gate}路 {who} ×{cnt}（{reason}）' for (gate,reason,who),cnt in missed.items()))
        close()
        html.append('</section>')
    section("复算口径与限制","methods")
    para(f'这局使用桌面项目的卡池、地图、敌方成长表和分层推演。首次未禁灵巧的种子为 {d["seed"]}。商店、事件与波次分别使用固定随机序列，按已持有张数扣除卡池。对比了 {num(d["nBoards"])} 次布阵，含同一轮不同候选阵容的局部搜索。没有重新抽种子挑胜局。')
    para("买卖决策和布阵比较使用了当轮试算结果。R9 的战术额外资金按 3 费估计。攻击、技能、治疗、招架和地图路径按 0.25 秒步长简化，首领超过 150 秒后每整秒扣 1 点生命。R14 的缠缚用短时失能估计。R15 按碎铳实际扣血等量传递，物理和法术直击本体按 20% 计算。铳的冲锋、锁链、碎铳反击和追逐路径没有完整还原，生存与击杀用时可能偏乐观。")
    para("原始数据保留在仓库的 数据/规则/卫戍协议_V3_1_1.json。复算依赖同一仓库中的stronghold 模块和数据目录中的基础配置。不会连接游戏。")
    refs=["假想敌：茧","假想敌：铳","“碎铳之簧”","假想敌：胄","假想敌：管","假想敌：械","盐风主教昆图斯","“萨米的意志”"]
    html.append("<p>受击判定与伤害规则参考 PRTS 的 "+'、'.join('<a href="https://prts.wiki/w/'+n+'">'+n+'</a>' for n in refs)+"。</p>")
    md.append("受击判定与伤害规则参考 PRTS 的 "+'、'.join('['+n+'](https://prts.wiki/w/'+n+')' for n in refs)+"。\n")
    para("在仓库根目录运行 python -m stronghold.replay.agile.replay 可重建战报。运行 python -m stronghold.replay.agile.positions 可重做局部站位搜索。决策.json 保存输入，本局数据.json 保存每次刷新、余额、阵容、逐项叠层、敌人结算和受击对照。")
    html.append('<footer><a href="本局数据.json">查看完整数据</a>　<a href="决策.json">查看决策记录</a>　<a href="单局复盘.md">Markdown</a>　<a href="#top">回到顶部 ↑</a></footer></main></body></html>')
    (folder/"单局复盘.html").write_text("\n".join(html),encoding="utf8")
    (folder/"单局复盘.md").write_text("\n".join(md)+"\n",encoding="utf8")

if __name__=="__main__":
    from stronghold.replay.agile import replay as 复算
    write_reports(复算.files.prepare(),复算.read("本局数据.json"))
