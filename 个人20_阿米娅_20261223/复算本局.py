"""只读复算本局的调度、战斗和判定。保留与上层 数据、MaaFramework 的相对路径。
用 Python 3.10+ 运行。默认验证主线，传入 --share 0.5 可试不同传伤假设。
此文件针对本局固定阵容和已经记录的选择，不含任何游戏连接、点击或识别功能。
"""
from copy import deepcopy
from pathlib import Path
import sys, json, random, math, argparse
sys.dont_write_bytecode=True
folder=Path(__file__).resolve().parent
record=json.loads((folder/'本局数据.json').read_bytes())
inp=record['inputs']
sys.path.insert(0,str(folder.parent/'MaaFramework'))
import shop,planner as pl
from collections import Counter
d=pl.DB
cfg=ms=inp
s='mode_single_20'
seed=record['seed']
E={k:{'effectName':v} for k,v in inp['effects'].items()}
def rng(key):return random.Random(str(seed)+'/'+key)
maps=record['maps']
stage=rng('map').choices(*zip(*maps))[0]
core=[v['name'] for v in d['bonds'] if v['type']=='核心']
aux=inp["aux"]
rng('core').shuffle(core)
banned=core[5:]+rng('bans').sample(aux,5)
types=d['spawnRules']['types']
tt=rng('types').sample([t for t in types if t!='SPECIAL'],2)
boss={r:rng('boss'+str(r)).choice([b for b,v in d['bosses'].items() if v['round']==r])for r in (14,15)}
plan=pl.Planner('个人20',types=[types[t] for t in tt],boss=boss[14],hidden=boss[15])
custom={'止颂':5,'焰影苇草':5,'银灰':6,'澄闪':6}
ops=shop.PRESET|{k:shop.CUSTOM[k]for k in custom}
allcards=shop.Shop('个人20',6,banned_bonds=banned,custom=custom).cards
gear=shop.GEAR
sr=d['staticRules']['shop'][s]
def join(a):return '、'.join(map(str,a)) or '无'
def fxy(xy):return '（%s,%s）'%tuple(xy)
def odds(options,rand):return rand.choices(options,[a[2]for a in options])[0]
def makewaves():
 w=rng('waves')
 q=[tt[0]]*4+[tt[1]]*4+['SPECIAL']*7
 w.shuffle(q)
 waves={}
 for r,t in enumerate(q,1):
  wave=d['spawnRules']['normalMaps'][r-1] if r<14 else pl.BOSS[boss[r]]['wave'][s]
  group=odds([x for x in d['groups'] if x[0]==t and x[1]==1+(r>7) and x[2]>0],w)
  waves[r]=(wave,t,group,list(pl.instantiate(wave,group)))
 return waves
waves=makewaves()
def choices():
 z=rng('events')
 rr=d['rewardActions']
 res={}
 for r in ms['spRounds']:
  cat='低难悬赏' if r==3 else z.choice(['低难悬赏','高难悬赏','装备补给','战术决策'])
  if cat=='低难悬赏':
   src=[k for k,v in rr.items()if v[3]==(2 if r==3 else 1)and E[k]['effectName'].startswith('悬赏·') and v[-1]=='add_enemy_kill_gain_coin']
   opts=z.sample(src,3)
  elif cat=='高难悬赏':
   src=[k for k,v in rr.items()if v[3]==1 and v[-1]=='add_enemy_kill_gain_coin' and '·悬赏' in E[k]['effectName']]
   opts=z.sample(src,2)+['虫']
   z.shuffle(opts)
  elif cat=='装备补给':
   src=[k for k,v in gear.items() if v['basePrice'] and shop.gear_capacity(k)]
   opts=z.choices(src,[gear[n]['tier']**2 for n in src],k=3)
  else:
   opts=z.sample(['随机核心干员','两件一阶装备','下一名干员免费','下一件装备免费','本回合额外资金'],3)
  res[r]=[cat,opts]
 return res
sp=choices()
assert stage=='m04'
legal={(a["x"],a["y"]) for row in record["grid"] for a in row if a["deploy"]}
paths={'上':[(8,4),(7,4),(7,3),(6,3),(5,3),(4,3),(3,3),(2,3),(2,2),(2,1),(1,1),(0,1)],'下':[(8,1),(7,1),(6,1),(6,2),(5,2),(4,2),(3,2),(2,2),(2,1),(1,1),(0,1)]}

bonds={v['name']:v for v in d['bonds']}
def fields(n):return ops[n].get('bonds',[])
# 复盘沿用当局记录的技能名称和 inputs.skills 数值，避免当前账号换技能后改写历史。
recorded_skills={u['name']:u['skill'] for z in record['rounds'] for u in z['roster']}
def cost(n):return gear[n]['basePrice'] if n in gear else allcards[n].price
def tag(n):return str(n)+'·'+str(cost(n))if n else '空'
def label(u):return u['name']+('★' if u['elite'] else '')+'#'+str(u['id'])
def unit(n,pos=0):return (n,tuple(map(int,str(pos))) if pos else None)
def desc(a):return ' / '.join(map(tag,a))
def getunit(n,board=None):
 vs=[u for u in army if u['name']==n and (board==None or bool(u['xy'])==board)]
 if not vs:raise KeyError((n,board))
 return vs[0]
def membership():
 members=Counter()
 for n in dict.fromkeys(u['name'] for u in army):
  field=any(u['xy']for u in army if u['name']==n)
  for b in fields(n):
   if b not in banned and (field or b in ['投资人','远见']):members[b]+=1
 if members['调和']:
  for b in core[:5]:members[b]+=1
 members['绝技']=sum(u['elite']for u in army if u['xy'])
 return {b:members[b]for b,v in bonds.items()if members[b]>=v['activeCount'] and (b!='独行'or members[b]==1)}
def init():
 global coins,level,price,lp,army,inv,logs,results,lay,tr,ar,br,carry,bonus,serial,held,lock,offers,extra,bag,special,rolls,auto,selected,horn,moneyadd
 coins=serial=carry=bonus=horn=moneyadd=0
 held=Counter()
 level=1;price=5;lp=25;lock=False
 army=[];inv=[];logs=[];results=[];lay=Counter();extra={};bag=[];offers=[]
 tr,ar,br=(rng(k)for k in ('shop','rewards','battle'))
def entry(what,why='',change=0,kind='操作',**kw):
 global coins
 before=coins;coins+=change
 assert coins>=0,(r,what,why,before,coins)
 a=dict(no=len(logs)+1,round=r,kind=kind,action=what,detail=why,before=before,delta=change,after=coins,level=level)
 a.update(kw);logs.append(a)
def system(what,why='',change=0,**kw):entry(what,why,change,'系统',**kw)
def gain(src,b,add,force=False):
 global carry
 if not add or b in banned or not bonds[b]['canStack'] or (not force and b not in membership()):return
 old=lay[b];lay[b]+=add
 entry(src,f'{b} +{add}（{old} → {lay[b]}）',kind='叠层',bond=b,layers=add)
 if b=='远见'and b in membership():carry+=2*(lay[b]//10-old//10)
def pool():
 return shop.Shop('个人20',level,own=dict(Counter(u['name']for u in army for _ in range(u['copies']))),banned_bonds=banned,custom=custom,gear_held=dict(held))
def roll(paid=False):
 global rolls,lock,offers,rollid
 p=pool()
 a=sr[level-1]
 keep=not paid and lock
 if keep:
  old=Counter(n for n in offers[:-1]if n)
  weights={n:c.remaining-old[n]for n,c in p.cards.items()if c.tier<=level and c.remaining>old[n]}
  more=iter(tr.sample(list(weights),counts=list(weights.values()),k=a['charChessCount']-sum(old.values())))
  offers=[x or next(more) for x in offers[:-1]+[None]*(a['charChessCount']-len(offers)+1)]+[offers[-1]or tr.sample(list(p.gear),counts=list(p.gear.values()),k=1)[0]]
 else:
  draw=p.draw(tr);offers=draw['cards']+draw['equipment']
 if paid:rolls+=1
 rollid+=1
 lock=False
 assert all(v<=p.cards[n].remaining and p.cards[n].tier<=level for n,v in Counter(offers[:-1]).items())
 entry('D'+str(rolls) if paid else ('解冻补位'if keep else '回合免费发牌'),desc(offers[:-1])+' ｜ '+tag(offers[-1]),-int(paid),'操作' if paid else '系统',offer=list(offers),hold={n:v for n,v in p.own.items()if v},tiers=list(p.counts),stock={n:p.cards[n].remaining for n in offers[:-1]},page=rollid)
 if rolls==1 and paid:
  for u in army:
   if u['name']=='复奏':gain('复奏·首次主动刷新','莱塔尼亚',6 if u['elite']else 3)
def gearget(n,source='商店',shopqty=0):
 global held
 held[n]+=shopqty
 obj={'item':n,'plus':False,'qty':shopqty}
 if gear[n].get('mergeCount')==2:
  for box in [inv]+[u['gear'] for u in army]:
   o=next((k for k in box if k['item']==n and not k['plus']),None)
   if o:
    box.remove(o);obj.update(plus=True,qty=o['qty']+shopqty)
    system('装备进阶',n+' ×2，返回背包')
    break
 inv.append(obj);assert len(inv)<=5
 if source!='商店':system(source,'获得 '+n)
def itname(o):return o['item']+('★'if o['plus']else '')
def addunit(n):
 global serial,bag,horn
 serial+=1;k=ops[n].get('upgradeCopies',3)
 v={'id':serial,'name':n,'xy':None,'elite':False,'copies':1,'gear':[],'skill':recorded_skills[n],'tier':allcards[n].tier}
 same=sorted([u for u in army if u['name']==n and not u['elite']],key=lambda u:not u['xy'])
 if len(same)==k-1:
  v.update(xy=same[0]['xy'],copies=k,elite=True)
  for u in same:army.remove(u);inv.extend(u['gear'])
  system('自动晋升',join(map(label,same))+' 与新牌合成 '+label(v)+('，继承'+fxy(v['xy']) if v['xy']else '，入整备区')+'，装备退回')
 army.append(v)
 assert sum(not u['xy'] for u in army)<=10
 system('入队',label(v)+' / '+join(fields(n))+' / '+v['skill'])
 for _ in range(1+int('投资人'in membership())*(1+int(lay['投资人']>=100))):
  if n=='角峰':horn=min(8,horn+1);gain(n,'谢拉格',horn,True)
  for b,a in {'灰喉':[('精准',2)],'霜叶':[('灵巧',2)],'哈洛德':[('维多利亚',4),('谢拉格',4)],'雪猎':[('精准',4),('谢拉格',4)],'锏':[(b,8)for b in fields(n)],'逻各斯':[('远见',5)],'锡人':[('投资人',4)],'摆渡人':[('不屈',1)]}.get(n,[]):gain(n,b,a*(2 if v['elite'] and n in ['霜叶','灰喉','雪猎','哈洛德']else 1),True)
  if n=='车尔尼':gearget('莱塔尼亚小鼓',n)
  if n=='卡涅利安':gearget('迅捷作战粮',n)
  if n=='承曦格雷伊':gearget(ar.choice(['灵巧涡轮手套','精准狙击镜','随身身份牌']),n)
 if v['elite']:
  tier=min(6,level+1);p=pool()
  mask=Counter(x for x in offers[:-1] if x)
  weights={m:c.remaining-mask[m] for m,c in p.cards.items() if c.tier==tier and c.remaining>mask[m]}
  bag=ar.sample(list(weights),counts=list(weights.values()),k=3)
  system('晋升奖励候选',str(tier)+' 阶 / '+join(bag),candidates=list(bag))
def do(x):
 global level,price,offers,lock,bag,carry,bonus,free
 if x=='D':roll(True)
 elif x=='U':
  old=price;level+=1;price=sr[level-1]['initialUpgradePrice']
  entry('升级至 Lv.'+str(level),'下次升级 '+str(price if price!=None else '已满级')+'，已展示商品保留',-old)
 elif x=='F':
  lock=True;entry('冻结剩余商品',join(n for n in offers if n))
 elif x[0]=='!':
  n=x[1:];assert n in bag;entry('免费选取',n);bag=[];addunit(n)
 elif x[0]=='-':
  u=getunit(x[1:]);n=u['name'];army.remove(u);inv.extend(u['gear'])
  if n=='波登可':carry+=1
  entry('出售 '+label(u),f"返还 {u['copies']} 张"+('，退回'+join(map(itname,u['gear'])) if u['gear']else ''),{'温蒂':3,'铸铁':2}.get(n,1))
 elif x[0]=='@':
  n,_,t=x[1:].partition('>')
  obj=next(a for a in inv if a['item']==n)
  inv.remove(obj)
  if n=='人事部记录':
   u=getunit(t);b=fields(t)[0];held[n]-=obj['qty'];entry('消耗 '+n,label(u)+' / '+b)
   p=pool();weights={m:c.remaining for m,c in p.cards.items()if c.tier<=level and b in fields(m)and c.remaining}
   offers=tr.sample(list(weights),counts=list(weights.values()),k=sr[level-1]['charChessCount'])+tr.sample(list(p.gear),counts=list(p.gear.values()),k=1)
   system('优先同盟约刷新',desc(offers[:-1])+' ｜ '+tag(offers[-1]),offer=list(offers),hold=dict(p.own),stock={n:p.cards[n].remaining for n in offers[:-1]},tiers=list(p.counts))
  elif n=='寻呼模块':
   held[n]-=obj['qty'];u=getunit(t);b=fields(t)[0];entry('消耗 '+n,label(u)+' / '+b)
   mask=Counter(offers[:-1]);p=pool()
   weights={m:c.remaining-mask[m] for m,c in p.cards.items() if c.tier<=level and b in fields(m)and c.remaining>mask[m]}
   bag=ar.sample(list(weights),counts=list(weights.values()),k=3)
   system('寻呼候选',join(bag),candidates=list(bag))
  elif n in ('盟约之币','见钱眼开玩偶','精打细算玩偶','驮兽储蓄罐','随身身份牌'):
   amt=1 if n=='盟约之币'else ar.randint(1,6)if n=='驮兽储蓄罐'else 0
   held[n]-=obj['qty']
   if n=='精打细算玩偶':bonus+=1
   if n=='见钱眼开玩偶':carry+=2
   entry('消耗 '+itname(obj),{'见钱眼开玩偶':'下回合 +2','精打细算玩偶':'以后每回合 +1'}.get(n,t),amt)
   if n=='随身身份牌':
    getunit(t)
    for b in fields(t):gain(n,b,3,True)
  else:
   u=getunit(t);assert len(u['gear'])<2
   u['gear'].append(obj);entry('装备 '+itname(obj),label(u)+' / '+gear[n]['effects'][int(obj['plus'])])
 elif x[0]=='~':
  u=getunit(x[1:],True);entry('调回整备区',label(u)+' '+fxy(u['xy']));u['xy']=None
 elif x[-1].isdigit() and x not in ops and x not in gear:
  n,pos=unit(x[:-2],x[-2:])
  assert pos in legal,(x,pos)
  u=getunit(n,False) if any(a["name"]==n and not a["xy"]for a in army) else getunit(n)
  o=next((u for u in army if u['xy']==pos),None)
  assert o!=u
  src=fxy(u['xy'])if u['xy']else '整备区'
  entry('交换'if o else '移位' if u['xy']else '部署',label(u)+' '+src+' → '+fxy(pos)+' 向右'+(' / '+label(o)+' → '+src if o else ''))
  if o:o['xy']=u['xy']
  u['xy']=pos
  assert sum(bool(u['xy']) for u in army)<=8
 else:
  idx=offers.index(x);offers[idx]=None;op=x in ops
  off=free and op
  if off:free=False
  entry('购买 '+x,f'第 {idx+1} 槽'+('，免单'if off else ''),0 if off else -cost(x))
  if op:addunit(x)
  else:gearget(x,shopqty=1)

def start(i):
 global r,rolls,price,free,carry,rollid,sp_result
 r=i;rolls=rollid=0;free=False
 if r>1 and price!=None:price=max(0,price-1)
 w,t,g,ac=waves[r]
 names=join(dict.fromkeys(pl.ENEMY[x[0]]['name']for x in ac))
 system('侦察',types[t]+' / '+names)
 for u in army:
  for o in list(u['gear']):
   if o['item']=='博士投影':
    held[o['item']]-=o['qty'];u['gear'].remove(o);u['elite']=True
    system('博士投影消耗',label(u)+' 晋升，保留原占池张数，不再额外抽取晋升奖励')
  if u['name']=='青枳' and u['xy']:
   x,y=u['xy']
   for a in army:
    if a==u or a['xy']==(x-1,y):
     for b in fields(a['name']):gain('青枳·'+a['name'],b,3)
 sp_result=None
 if r in sp:
  cat,opts=sp[r];names=[]
  for k in opts:
   if k=='虫':names.append('源石虫·特训（0）')
   elif k in E:
    v=d['rewardActions'][k]
    names.append(E[k]['effectName']+' '+pl.ENEMY[v[0]]['name']+f'（每只 {v[2]}，共 {v[3]} 轮）')
   else:names.append(k)
  system('机变 · '+cat,join(names))
  index={3:0,9:1,11:2}[r]
  choice=opts[index]
  sp_result=dict(category=cat,options=names,selected=index+1)
  entry('选第 '+str(index+1)+' 项',names[index])
  if choice in d['rewardActions']:
   v=d['rewardActions'][choice]
   for j in range(r,r+v[3]):extra[j]=v[:3]
  elif choice=='下一名干员免费':free=True
  else:raise Exception(choice)
 income=cfg['economy']['income'][r]
 system('休整收入',f'基础 {income} + 持续 {bonus} + 上轮结转奖励 {carry}，升级价 '+str(price if price!=None else '已满级'),income+bonus+carry)
 carry=0
 roll()
def tempfinish():
 global carry
 if r in extra:carry+=extra[r][2]
 if coins:system('余款清零','',-coins)
def replay(lines,finish=tempfinish,verbose=True):
 init()
 for i,cmd in enumerate(lines,1):
  start(i)
  try:
   for x in cmd.split():do(x)
  finally:
   if verbose and i==len(lines):
    for log in logs:
     if log['round']==i and (log['kind']=='操作' or 'offer'in log or '候选'in log['action'] or '获得 'in log['detail']): print(log['after'],log['action'],log['detail'])
    print(f'R{i} 余{coins} Lv{level} 升{price}',desc(offers),'奖励',bag,'包',[itname(a)for a in inv])
    print(' '.join((fxy(u["xy"])if u['xy']else '')+label(u)+('+'+join(map(itname,u['gear'])) if u['gear']else '')for u in army),membership())
  if i<len(lines)or finish!=tempfinish:
   assert not bag
   finish()

commands=record['commands']
LE='莱塔尼亚';PR='精准';SW='迅捷';AG='灵巧';EY='艾雅法拉';HE='纯烬艾雅法拉';CA='卡涅利安';LK='蕾缪安';BK='黑键';PE='折光';GR='承曦格雷伊'
SHARDS={'enemy_9018_actrpa':'法术盾','enemy_9019_actrpb':'元素盾','enemy_9020_actrpc':'频次盾'}
def islink(k):return k in SHARDS
def iname(n):return pl.ENEMY[n]['name']+('·'+SHARDS[n]if n in SHARDS else '（侵蚀）' if n=='enemy_9017_achunt_2'else '')
def team():
 return sorted([u for u in army if u['xy']],key=lambda u:(u['xy'][0],-u['xy'][1]))
def squad():
 return [dict(uid=u['id'],name=u['name'],elite=u['elite'],label=label(u),pos=u['xy'],skill=u['skill'],tier=u['tier'],copies=u['copies'],equipment=list(map(itname,u['gear'])),bonds=fields(u['name']))for u in team()+[u for u in army if not u['xy']]]
def amiya(a):return [0,0,0,20,30,40][min(len(a),5)]
def attackbox(u):
 x,y=u['xy'];i=ops[u['name']]['unit']['rangeIds'][int(u['elite'])]
 return {(x+q['col'],y+q['row'])for q in d['staticRules']['ranges'][i]}
def setup(u,active):
 n=u['name'];xy=u['xy'];x,y=xy;star=u['elite'];unit=ops[n]['unit']
 p=unit['elite'if star else 'normal'];f=unit.get('eliteModule')or {}
 flat=f.get('flat',{})if star else {}
 equip={o['item']:int(o['plus'])+1 for o in u['gear']}
 att=p['atk']+flat.get('atk',0);defe=p['def']+flat.get('def',0)
 asp=p['attackSpeed']+flat.get('attackSpeed',0)
 buff=1+amiya(active)/100+(.30 if '绝技'in active and star else 0)
 if (x,y) in [(4,2),(4,3)]:buff+=.20;asp+=20
 if '维式重锤'in equip:buff+=.15
 if '乌萨斯呼吸器'in equip:buff+=.20
 if '双模机械臂'in equip:buff+=.30
 ranged=unit['position']=='远程'
 if '灵巧'in active and any(AG in fields(a['name']) and abs(x-a['xy'][0])+abs(y-a['xy'][1])<=1 for a in team()):asp+=10+lay[AG]
 if LE in active and LE in fields(n):buff+=.30+lay[LE]/100
 prec=PR in active and (PR in fields(n) or (active[PR]>=3 and ranged))
 if prec:buff+=.10+.012*lay[PR]
 if n==LK:buff+=(lay[PR]//5+lay[SW]//5)*.02
 if n==EY:buff+=.01*(lay[LE]//2)
 attack=round(att*1.1*buff,1)
 maxhp=round((p['maxHp']+flat.get('maxHp',0))*1.1*(1+amiya(active)/100))
 sk=inp['skills'][n][int(star)]
 spneed=math.ceil(sk['spData']['spCost']*(.7 if active.get('绝技',0)>=5 and star else 1))
 initial=sk['spData']['initSp']
 if '迅捷作战粮'in equip:
  initial+=equip['迅捷作战粮']*3*sum(bool(set(fields(n))&set(fields(t['name'])))for t in team())
 return dict(unit=u,n=n,e=equip,uid=u['id'],atk=attack,defense=round(defe*1.1),hp=maxhp,maxHp=maxhp,aspd=asp,xy=xy,range=attackbox(u),ranged=ranged,med=unit['profession']=='医疗',arts=unit['profession']=='术师',pierce=prec and active[PR]>=3,
             block=0 if ranged else p['blockCnt']+int('乌萨斯呼吸器'in equip),bat=p['baseAttackTime'],sp=initial,need=spneed,duration=max(sk['duration'],0),until=0,used=[],injury=0,down=0,falls=[],count=0,damage=0,healing=0,kills=0)
def spawn():
 w,t,g,acts=waves[r]
 seq=[];groups=[];stats={}
 if r in extra:
  k,count,pay=extra[r]
  acts=acts+[(k,count,12,3 if count>1 else 0,-1,0,8,'赏')]
 for k,num,at,step,route,y,x,source in acts:
  assert num>0
  z=stats.setdefault(k,plan.stats(k,r,w))
  origin='中央' if islink(k)or z['boss'] else '上' if y in ([4]if r>=14 else [3]) else '下'
  groups.append(dict(id=k,name=iname(k),count=num,first=round(at,3),spacing=round(step,3),route=route,source=source,gate=origin,raw=[x,y]))
  for i in range(num):
   seq.append(dict(at=round(at+i*step,3),gate=origin,id=k,route=route,source=source,name=iname(k),stats=z,hp=z['hp'],progress=0,blocked=None,shield=0,nextShield=0,hits=0,ep=0,stun=0,linked=0))
 seq.sort(key=lambda a:a['at'])
 for i,a in enumerate(seq,1):a['seq']=i
 return seq,groups,stats
def point(a,t):
 k=a['id']
 if a['stats']['boss']:
  if r==14:return (7,2)
  return (round(3+abs((t*.4+4)%8-4)),2 if t%20<10 else 3)
 if islink(k):
  i=a['route']-1
  if t>=20 and (t-20)%45<5:return (6,2)
  return (round(3+abs((t*.3+2.7*i)%8-4)),3 if (t+i*7)%18<9 else 2)
 path=paths[a['gate']]
 return path[min(len(path)-1,round(a['progress']))]
def battle(active,shared=1.0):
 global carry
 seq,groups,stats=spawn()
 units=[setup(u,active)for u in team()]
 targets=[];events=[];timeline=[];summons=[];dt=.5;esc=kill=paid=0;totalminion=0
 bossobj=next((a for a in seq if a['stats']['boss']),None)
 limit=ms['combatTimeLimit'][str(r)]or d['modes'][s]['bossDrainAt']
 maxT=limit if not bossobj else limit+lp
 linkD=0;directD=0;bkilled=False
 def note(x):events.append([t,x])
 def living(u):return u['hp']>0
 def close(p,q):return math.dist(p,q)
 def hit(u,a):
  n=u['n'];q=a['xy'];p=u['xy']
  if not u['ranged'] and a['stats']['fly'] and n!='霜叶':return False
  if a['stats']['boss'] and r==14:
   return any(x>=6 and 1<=y<=4 for x,y in u['range']) or (n in (CA,EY)and u['until']>t and p[0]>=3)
  if q in u['range']:return True
  if n==CA and u['until']>t:return close(p,q)<=3.2
  if n==EY and u['until']>t:return close(p,q)<=3.25
  if n==LK and u['sp']>=u['need']:return True
  return False
 def finishmob(a,status,who=''):
  nonlocal kill,esc,paid
  if a.get('end'):return
  a.update(end=status,time=t,by=who,pos=a['xy'])
  if status=='击倒':
   kill+=1
   if a['source']=='赏':
    paid+=extra[r][2];note(a['name']+' 悬赏完成，下轮 +'+str(extra[r][2]))
   if a['stats']['boss']:note('本体生命归零');return
   for u in units:
    if living(u) and (a['xy']in u['range'] or (u['n']==HE and u['until']>t)):
     u['count']+=1
     u['sp']+=2*u['e'].get('莱塔尼亚小鼓',0)
   if LE in active and len(summons)<(20 if active[LE]>=6 else 10):
    big=active[LE]>=6 and br.random()<min(1,.30+.001*lay[LE])
    summons.append((t+7,a['xy'],big))
  elif status in ('入门','超时'):
   esc+=1;note(f"#{a['seq']} {a['name']} "+status)
 def hurt(a,val,who):
  nonlocal linkD,directD
  if val<=0 or a.get('end'):return 0
  if a['stats']['boss']:
   if r==15:val*=.20
   if val>300000:return 0
   directD+=min(val,a['hp'])
  if islink(a['id']):
   if t>=20 and (t-20)%45<5:return 0
   passed=min(bossobj['hp'],val*shared)
   if not bossobj.get('end') and passed>0:
    bossobj['hp']-=passed;linkD+=passed;a['linked']+=passed
    if bossobj['hp']<=0:finishmob(bossobj,'击倒',who+'·连结')
  applied=min(a['hp'],val);a['hp']-=applied
  if a['hp']<=.001:finishmob(a,'击倒',who)
  return applied
 def priority(u,a):
  if a['blocked']==u['uid']:return -10
  if a['source']=='赏':return -6
  if a['gate']!='中央' and a['progress']>=4:return -4
  if islink(a['id']):
   typ=SHARDS[a['id']]
   return -3.5 if (typ=='频次盾' or (typ=='法术盾'and u['arts'])or (typ=='元素盾'and u['n']==PE))else -1
  if a['stats']['boss']:return 0 if r==14 else 2
  return -2-a['progress']/10
 def throughput(u,a,on,number):
  n=u['n'];z=a['stats'];e=u['e'];p=u['xy'];weak='双模机械臂'in e
  adef,res=z['def'],z['res']
  if z['boss']and r==14 and a['hp']<z['hp']/2:adef*=2;res+=45
  if u['pierce']:adef*=.7;res*=.7
  spd=u['aspd']+(20 if any(s[2]for s in summons)and LE in fields(n) else 0)
  if '灵巧涡轮手套'in e and u['injury']==0:spd+=min(20,t)*(1+e['灵巧涡轮手套'])
  raw=u['atk'];atk=raw;mult=1;arti=u['arts'];splash=1;pure=0
  if n=='灰喉':mult=(3 if on else 1)*1.06;atk*=1.20 if on else 1
  if n=='霜叶':
   if on:spd+=35
   if a['blocked']!=u['uid']:atk*=.8
   if on:a['stun']=max(a['stun'],t+.5)
  if n=='复奏':mult=1.47
  if n=='陨星':mult=1.17
  if n==GR:mult=2.05;a['stun']=max(a['stun'],t+.5)
  if n==PE and on:spd+=95;pure=.6 if a.get('decay',0)>t else 0
  if n==BK:mult=2.25 if on else 1.25
  if n==CA:
   if not on:return 0
   elapsed=t-u['until']+u['duration']
   mult=1+min(1,.2*elapsed);atk*=1+min(2.2,2.2*(elapsed+1)/max(1,u['duration']))
  if n==LK:mult=3.3 if on else 1.0
  if n==EY:
   mult=1.14
   if on:atk*=1.85;mult*=u['bat']/.5
  if n=='车尔尼'and on:mult=1.9;arti=True
  if n=='镜匠'and on:mult=1.7
  if '炎国短刀'in e:atk*=1+.05*min(10,len(u['used']))
  if '动能单手弩'in e and br.random()<.30:atk*=1.3
  phys=max(atk*.05,atk-adef);magic=atk*max(.05,1-res/100)
  val=max(phys,magic) if weak else magic if arti else phys
  hits=dt*spd/(u['bat']*100)
  if islink(a['id']):
   typ=SHARDS[a['id']]
   if a['nextShield']<=t:
    if typ=='频次盾':
     a['hits']+=hits
     if a['hits']<5:return 0
    elif typ=='法术盾':
     if arti or weak:
      absorbed=min(val*hits*mult, max(0,z['hp']*.005-a['shield']))
      a['shield']+=absorbed
      if a['shield']<z['hp']*.005-.0001:return 0
      val-=absorbed/(hits*mult)
     else:return .10*val*hits*mult
    else:
     if n==PE:a['ep']+=hits*atk*.2
     if a['ep']<1000:return .10*val*hits*mult
    a['nextShield']=t+25;a['hits']=a['shield']=a['ep']=0
    note(typ+'破除，25 秒后重置')
  if n==PE and a.get('decay',0)<=t:
   a['decayValue']=a.get('decayValue',0)+atk*hits*.15
   if a['decayValue']>= (2000 if z['boss']else 1000):
    a['decay']=t+15;a['decayValue']=0
  if number and n in ['陨星','复奏',GR]and close(a['xy'],u['primary'])>1.65:return 0
  if number and n==LK and close(a['xy'],u['primary'])>1.75:return 0
  return (val*mult+pure*raw)*hits*br.uniform(.93,1.07)

 waiting=0
 for tick in range(int(maxT/dt)+1):
  t=tick*dt
  if bossobj and (bossobj.get('end')or (t>=limit and lp-esc-int(t-limit)<=0)):break
  while waiting<len(seq)and seq[waiting]['at']<=t:
   a=seq[waiting];targets.append(a);waiting+=1
  summons[:]=[x for x in summons if x[0]>t]
  for u in units:
   if not living(u)and t>=u['down']:
    u['hp']=u['maxHp'];u['sp']=0;note(label(u['unit'])+' 自动再部署')
   u['dmg']=70*dt if u['xy'][0]==4 else 0
   u['reserved']=0
  for a in targets:
   if a.get('end'):continue
   a['xy']=point(a,t);a['blocked']=None;z=a['stats'];p=a['xy']
   if a['gate']!='中央':
    if not z['fly']:
     block=next((u for u in units if living(u) and p==u['xy']and u['block']-u['reserved']>=max(1,z['block'])),None)
     if block:
      block['reserved']+=max(1,z['block']);a['blocked']=block['uid']
     elif any(s[1]==p and not s[2]for s in summons):a['blocked']=-1
    if p[0]==4 and p[1]in [2,3]:a['ore']=True
    if a.get('ore'):hurt(a,70*dt,'源石')
   if a.get('decay',0)>t:hurt(a,800*dt,'凋亡')
  for u in units:
   if not living(u)or u['med']:continue
   n=u['n'];rate=1+(.02*(lay[LE]//2)if n==EY else 0)
   if t>=u['until']:u['sp']+=dt*(rate if n not in ['陨星','灰喉']else 1.0/u['bat'])
   available=[a for a in targets if not a.get('end')and hit(u,a)]
   if not available:continue
   if t>=u['until'] and u['sp']>=u['need']:
    u['sp']=max(0,u['sp']-u['need']) if n in (BK,CA)else 0
    u['used'].append(t);u['until']=t+(u['duration']or {BK:3,LK:5,GR:10,'复奏':6}.get(n,.5))
    if SW in active and SW in fields(n) and br.random()<min(1,.2+.0035*lay[SW]):u['sp']+=12
    if SW in active and lay[SW]>=40 and br.random()<min(1,.2+.0035*lay[SW]):u['sp']+=15
   on=u['until']>t
   mx={'复奏':3,'陨星':4,CA:10,PE:2 if on else 1,BK:3 if on else 1,EY:5 if on else 1,GR:4,LK:5 if on else 1}.get(n,1)
   cand=sorted(available,key=lambda a:priority(u,a))[:mx]
   u['primary']=cand[0]['xy']
   for j,a in enumerate(cand):
    x=throughput(u,a,on,j)
    u['damage']+=hurt(a,x,label(u['unit']))
    if a.get('end')=='击倒':u['kills']+=1
  for _,pos,big in summons:
   enemy=next((a for a in targets if not a.get('end')and close(pos,a['xy'])<=(2.4 if big else .6)),None)
   if enemy:
    x=dt*(950 if big else 450)/3*(1.30+.01*lay[LE])*(1-enemy['stats']['res']/100)
    totalminion+=hurt(enemy,x,'盟约召唤')
  for a in targets:
   if a.get('end'):continue
   z=a['stats'];p=a['xy'];owner=next((u for u in units if u['uid']==a['blocked']),None)
   if owner==None and (z['radius']>0 or z['boss'] or islink(a['id'])):
    cand=[u for u in units if living(u) and close(u['xy'],p)<=max(1.,z['radius'])]
    if cand:owner=max(cand,key=lambda u:u['defense']if z['boss']else u['xy'][0])
   if owner:
    val=z['atk']*(1.2 if a.get('ore') else 1)
    loss=val*.85 if 'MAGIC'in z['damage']else max(.05*val,val-owner['defense'])
    owner['dmg']+=dt*loss/max(1,z['interval'])*(.75 if not islink(a['id'])else .32)
   if a['gate']!='中央'and not a['blocked']:
    a['progress']+=dt*z['speed']*(.60 if a['stun']>t else 1.0)
    if a['progress']>=len(paths[a['gate']])-1:
     a['xy']=(0,1);finishmob(a,'入门')
  if r==14 and t>0 and t%25==0 and not bossobj.get('end'):
   tar=br.choice(units);note('王权号令·估算落点 '+fxy(tar['xy']))
   for u in units:
    if close(u['xy'],tar['xy'])<=1:u['dmg']+=max(0,bossobj['stats']['atk']-u['defense'])
  if r==15 and t>=20 and (t-20)%45==0:note('末日布道，估算连结暂停 5 秒')
  for u in units:
   if living(u) and u['dmg']>0:u['hp']-=u['dmg'];u['injury']+=u['dmg']
  for u in units:
   if not u['med'] or not living(u):continue
   if t>=u['until']:u['sp']+=dt
   if t>=u['until']and u['sp']>=u['need']:
    u['used'].append(t);u['until']=t+u['duration'];u['sp']=0
   available=[a for a in units if a['hp']>0 and a['hp']<a['maxHp']and (a['xy']in u['range']or (u['n']==HE and u['until']>t))]
   available.sort(key=lambda a:a['hp']/a['maxHp'])
   for a in available[:(2 if u['n']==HE else 1)]:
    heal=min(a['maxHp']-a['hp'],u['atk']/u['bat']*dt*(1.65 if u['until']>t else 1.10))
    a['hp']+=heal;u['healing']+=heal
  for u in units:
   if u['hp']<=0 and u['down']<=t:
    u['falls'].append(t);u['down']=t+ops[u['n']]['unit']['normal']['respawnTime']
    note(label(u['unit'])+' 退场')
  if bossobj and bossobj.get('end'):
   bkilled=True
   for a in seq:
    if not a.get('end'):a.update(end='随领袖结算'if a['at']<=t else '未到出场时刻',time=t,by='',pos=a.get('xy'))
  if t%10==0 or bkilled:
   timeline.append([t,waiting,kill,esc,round(max(0,bossobj['hp']))if bossobj else None,round(linkD)])
  if bkilled or (waiting==len(seq) and all(x.get('end')for x in seq)):break
 for a in seq:
  if not a.get('end'):
   if 'xy' not in a:a['xy']=point(a,t)
   finishmob(a,'超时' if a['gate']!='中央'else '未击倒')
 if not timeline or timeline[-1][1:4]!=[waiting,kill,esc]or timeline[-1][0]!=t:
  timeline.append([t,waiting,kill,esc,round(max(0,bossobj['hp']))if bossobj else None,round(linkD)])
 carry+=paid
 for u in units:
  n=u['n'];cnt=u['count'];star=int(u['unit']['elite'])
  if n==BK:gain(label(u['unit'])+f'·范围倒下 {cnt}',LE,min(cnt,14)*(1+star))
  if n==HE:gain(label(u['unit'])+f'·范围倒下 {cnt}',LE,min(cnt,10)*2*(1+star))
  if n=='陨星':
   for b in (SW,AG):gain('陨星·开技 '+str(len(u['used'])),b,min(2,len(u['used'])))
 perf=[dict(id=u['uid'],label=label(u['unit']),atk=u['atk'],aspd=u['aspd'],defense=u['defense'],hp=u['maxHp'],damage=round(u['damage']),healing=round(u['healing']),kills=u['kills'],skill=u['unit']['skill'],casts=u['used'],inRange=u['count'],falls=u['falls']) for u in units]
 per=[{**{k:a[k] for k in ('seq','name','id','at','gate','source','route','end','time','by','pos')},'left':round(max(0,a['hp'])),'transfer':round(a['linked'])} for a in seq]
 loss=min(10,esc)if not bossobj else esc+max(0,int(t-limit))
 return dict(started=waiting,planned=len(seq),groups=groups,stats=stats,perEnemy=per,defeated=kill,leaks=esc,loss=min(lp,loss),seconds=t,limit=limit,perf=perf,summons=round(totalminion),events=events,track=timeline,bounty=paid,boss=bool(bossobj),bossWin=bkilled,bossLeft=round(max(0,bossobj['hp']))if bossobj else None,direct=round(directD),transfer=round(linkD))

def end(share=1):
 global lp
 active=membership()
 entry('确认出战',('冻结保留 ' if lock else '放弃余牌 ')+join(n for n in offers if n))
 if coins:system('余款清零','阿米娅不留存余款',-coins)
 for u in team():
  if u['name']==PE:
   for b in [LE,PR]:gain(label(u)+'·休整结束',b,6 if u['elite']else 3)
  if u['name']=='镜匠':
   for b in active:
    if b not in core:gain('镜匠·休整结束',b,1)
 system('自动部署顺序',join(label(x)+fxy(x['xy']) for x in team()))
 system('众志合一',join(active)+f' / 攻击、生命 +{amiya(active)}%')
 startlay=dict(lay)
 info=battle(active,share)
 old=lp;lp-=info['loss'];total=sum(lay[b]for b in active)
 system('作战结算',f"击倒 {info['defeated']}，未处理 {info['leaks']}，生命 {old} → {lp}，激活 {total} 层，赏金 {info['bounty']}")
 qualify=r==14 and info['bossWin']and total>350 and lp>1
 if r==14:system('隐秘核心判定',f"{'通过'if qualify else '未通过'} / 击倒领袖 {info['bossWin']}，有效 {total} 层，生命 {lp}")
 results.append(dict(round=r,stage=stage,wave=waves[r][0],kind=types[waves[r][1]],group=waves[r][2],growth=plan.growth()[r-1],hpIn=old,hpOut=lp,sp=sp_result,level=level,rerolls=rolls,active=active,amiya=amiya(active),startLayers=startlay,layers=dict(lay),effective=total,qualify=qualify,roster=squad(),inventory=list(map(itname,inv)),battle=info))

if __name__=='__main__':
 parser=argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--share',type=float,default=record['transferAssumption'],help='连结传伤比例，0 到 1')
 args=parser.parse_args()
 if not 0<=args.share<=1:parser.error('传伤比例范围为 0 至 1')
 init()
 for idx,cmd in enumerate(commands,1):
  start(idx)
  for x in cmd.split():do(x)
  assert not bag
  end(args.share)
  z=results[-1]
  b=z['battle']
  print(f"R{idx:02d}  生命 {lp:2}  层数 {z['effective']:3}  用时 {b['seconds']:5.1f} 秒  领袖剩余 {b['bossLeft'] if b['boss'] else '-'}")
  if not lp or idx==14 and not z['qualify']:break
 if args.share==record['transferAssumption']:
  # 对照所有逐只入场与结算、站位、装备、技能时刻和操作流水。
  for row in results:
   expected=deepcopy(record['rounds'][row['round']-1])
   # 原始复盘快照包含旧版敌人说明，只排除这一展示字段，其余仍逐项比对。
   for panel in expected['battle']['stats'].values():
    panel.pop('traits',None)
   assert all(json.loads(json.dumps(v))==expected[k] for k,v in row.items()),row['round']
  assert len(results)==len(record['rounds'])
  assert json.loads(json.dumps(logs))==record['events']
  print('主线数据与操作记录逐项一致')
 print('模拟通过隐秘核心' if len(results)==15 and lp>0 and results[-1]['battle']['bossWin'] else '未通过隐秘核心')
