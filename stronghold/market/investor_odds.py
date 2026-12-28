"""固定刷新次数与买牌预算下，最多五名不同投资人的普通商店收集概率。"""
from functools import lru_cache
from math import comb


def snapshot(pool, targets):
    """保留可 JSON 序列化的库存。非候选及超预算的牌仍占抽取分母。"""
    level=pool.level
    top=pool.counts[level-1] if pool.guarantee else 0
    cards={}
    for name in sorted(set(targets)):
        c=pool.cards.get(name)
        if c and not c.own and c.tier<=level and c.remaining>0:
            cards[name]=[c.remaining,c.price,bool(top and c.tier==level)]
    return dict(total=sum(pool.counts[:level]),top=top,
                slots=pool.rows[level-1]["charChessCount"],cards=cards)


@lru_cache(maxsize=2048)
def _shop(total,top,slots,cards,held):
    """计算本店恰好出现的未持有姓名集合。只扣实际买到的一张，其他同名副本仍会占格。"""
    total-=held.bit_count()
    top-=sum(c[2] for i,c in enumerate(cards) if held & (1<<i))
    slots=min(slots,total)
    if not slots:
        return ()
    unknown=[(1<<i,c) for i,c in enumerate(cards) if not held & (1<<i)]
    # ways[S] 先计只允许 S 中的新姓名出现的抽法。保底格先从当前本阶取一，
    # 再从余池无放回抽其余格。全程使用整数，避免罕见同店组合相减丢精度。
    size=1<<len(cards)
    ways=[0]*size
    for seen in range(size):
        if seen & held:
            continue
        banned=locked=0
        for bit,(copies,_,is_top) in unknown:
            if not seen & bit:
                banned+=copies
                if is_top:
                    locked+=copies
        allowed=total-banned
        if allowed>=slots:
            ways[seen]=((top-locked)*comb(allowed-1,slots-1) if top else comb(allowed,slots))
    denominator=ways[(size-1)^held]
    # 子集反演把“至多这些名字”变成“恰好这些名字”，同店两张山只算一人。
    for bit,_ in unknown:
        for seen in range(size):
            if seen & bit:
                ways[seen]-=ways[seen^bit]
    return tuple((seen,count/denominator) for seen,count in enumerate(ways) if seen and count)


@lru_cache(maxsize=512)
def _steps(total,top,slots,cards,need,budget):
    """只保留余额能到达的组合。买入后余额由实际持有的姓名集合唯一决定。"""
    size=1<<len(cards)
    goals=[m for m in range(size) if m.bit_count()==need
           and sum(c[1] for i,c in enumerate(cards) if m & (1<<i))<=budget]
    states=[m for m in range(size) if m.bit_count()<need and any(m & g==m for g in goals)]
    steps=[]
    for held in states:
        finish=0.
        moves={}
        possible=[g for g in goals if g & held==held]
        children=[m for m in states if m!=held and m & held==held]
        for seen,p in _shop(total,top,slots,cards,held):
            available=held | seen
            if any(g & available==g for g in possible):
                finish+=p
            else:
                buys=tuple(m for m in children if m & available==m)
                if buys:
                    moves[buys]=moves.get(buys,0.)+p
        steps.append((held,finish,tuple(moves.items())))
    return tuple(steps)


@lru_cache(maxsize=512)
def _curve(total,top,slots,cards,need,rolls,budget):
    """一次递推同时给出多个刷新次数的结果，供同一回合比较不同预算。"""
    steps=_steps(total,top,slots,cards,need,budget)
    curve=[0.]
    values=[0.]*(1<<len(cards))
    for _ in range(rolls):
        previous=values.copy()
        # 持有码从小到大，买任何一人都指向尚未更新的更大编码。
        # 按当前店面比较购买任意子集或全跳过，不预知下一店。
        for held,finish,moves in steps:
            skip=values[held]
            gain=finish*(1-skip)
            for buys,p in moves:
                best=skip
                for m in buys:
                    if values[m]>best:
                        best=values[m]
                gain+=p*(best-skip)
            values[held]=skip+gain
        curve.append(min(1.,values[0]))
        if values[0]>=1. or previous==values:
            break
    return tuple(curve)


def completion(pool, targets, need, rolls, budget):
    """最多看 rolls 家新店、花 budget 金买牌，最优选择下集齐 need 名的概率。

    调用方已扣刷新费并算好免费次数。pool 可传 Shop 或 snapshot 的 JSON 往返结果。
    本店未买全回池，其他玩家与盟约保持不变，不计卖牌、电话或三连奖励。
    """
    if need<=0:
        return 1.
    if rolls<=0 or budget<0:
        return 0.
    names=set(targets)
    data=pool if isinstance(pool,dict) else snapshot(pool,names)
    cards=tuple(sorted(tuple(c) for n,c in data["cards"].items() if n in names and c[1]<=budget))
    prices=sorted(c[1] for c in cards)
    if len(cards)<need or sum(prices[:need])>budget or rolls*data["slots"]<need:
        return 0.
    args=data["total"],data["top"],data["slots"],cards
    if need==1:
        hit=sum(p for _,p in _shop(*args,0))
        return 1-max(0.,1-hit)**rolls
    horizon=max(8,1<<(rolls-1).bit_length())
    curve=_curve(*args,need,horizon,min(budget,sum(prices[-need:])))
    return curve[min(rolls,len(curve)-1)]
