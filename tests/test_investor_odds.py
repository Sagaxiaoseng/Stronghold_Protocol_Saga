"""独立枚举小卡池的全部抽牌顺序及合法买牌选择，校验投资人组齐概率。"""
from functools import lru_cache
from itertools import combinations, permutations
import json
import unittest

from stronghold.core.shop import Shop
from stronghold.market.investor_odds import completion, snapshot
from stronghold.market.market_guards import INVESTORS


def exhaustive(stock,top,prices,slots,need,rolls,budget):
    """每张实体单独枚举。同一店只按当前能看到的名字做决定。"""
    @lru_cache(None)
    def search(pool,held,left,cash):
        if len(held)==need:
            return 1.
        if not left:
            return 0.
        guaranteed=any(n in top for n in pool)
        total=count=0
        for offer in permutations(pool,min(slots,len(pool))):
            if guaranteed and offer[0] not in top:
                continue
            names=set(offer).intersection(prices)-held
            best=0.
            for size in range(min(len(names),need-len(held))+1):
                for buy in combinations(names,size):
                    cost=sum(prices[n] for n in buy)
                    if cost>cash:
                        continue
                    remaining=list(pool)
                    for n in buy:
                        remaining.remove(n)
                    best=max(best,search(tuple(remaining),held.union(buy),left-1,cash-cost))
            count+=1
            total+=best
        return total/count
    return search(tuple(stock),frozenset(),rolls,budget)


class InvestorOdds(unittest.TestCase):
    def test_full_order_enumeration_with_rerolls_and_variable_cost(self):
        stock="AABCCDX"
        prices={"A":4,"B":3,"C":4,"D":3}
        for top in (set(),{"A","C","X"},{"B"}):
            data=dict(total=len(stock),top=sum(n in top for n in stock),slots=2,
                      cards={n:[stock.count(n),price,n in top] for n,price in prices.items()})
            for need,budget in ((1,3),(2,6),(2,7),(3,10),(3,11)):
                with self.subTest(top=top,need=need,budget=budget):
                    exact=exhaustive(stock,top,prices,2,need,3,budget)
                    self.assertAlmostEqual(completion(data,prices,need,3,budget),exact,places=12)

    def test_buying_one_copy_changes_next_pool_untaken_cards_return(self):
        data=dict(total=3,top=0,slots=1,cards={"山":[2,3,False],"锡人":[1,3,False]})
        names=["山","山","锡人"]
        # 第一店山或锡人分别有 2/3 和 1/3 的概率。买下后第二店分母都是 2。
        self.assertAlmostEqual(completion(data,names,2,2,6),2/3*1/2+1/3)
        self.assertAlmostEqual(completion(data,["锡人"],1,3,3),1-(2/3)**3)
        self.assertEqual(completion(data,["山","山"],2,50,6),0.)
        self.assertEqual(completion(data,names,2,50,5),0.)
        self.assertEqual(completion(data,names,0,0,0),1.)
        self.assertEqual(completion(data,names,1,0,9),0.)

    def test_real_shop_single_target_matches_existing_odds_and_json(self):
        for guarantee in (False,True):
            pool=Shop("联机终极",5,own={"锡人":1},others={"山":8,"老鲤":2},
                      banned=["可露希尔"],guarantee=guarantee)
            state=json.loads(json.dumps(snapshot(pool,INVESTORS)))
            self.assertEqual(set(state["cards"]),{"山","老鲤","凛御银灰"})
            for name in state["cards"]:
                p=pool.quote(name)["chance"]
                self.assertAlmostEqual(completion(state,[name],1,7,4),1-(1-p)**7)
            for need in (1,2,3):
                self.assertEqual(completion(state,INVESTORS,need,8,12),
                                 completion(pool,INVESTORS,need,8,12))

    def test_held_banned_higher_tier_and_exhausted_excluded(self):
        pool=Shop("个人20",4,own={"锡人":1})
        self.assertEqual(set(snapshot(pool,INVESTORS)["cards"]),{"山"})
        self.assertEqual(completion(pool,INVESTORS,2,20,20),0.)
        empty=Shop("联机终极",4,others={"山":Shop("联机终极",4).cards["山"].capacity})
        self.assertNotIn("山",snapshot(empty,INVESTORS)["cards"])
