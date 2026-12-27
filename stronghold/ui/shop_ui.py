"""D 牌概率和本地试抽面板。试抽只修改此窗口中的模拟局面。"""
import tkinter as tk
from tkinter import ttk
import random
from stronghold.core.shop import (Shop, GEAR, BONDS, CORE, CUSTOM, PRESET, RULES, DB, TIERS,
                  whole, amounts, custom_slots, parts, gear_capacity, key, pct, fee)

TEAL="#0a6474"
MUTED="#4e697b"
WARN="#a83b26"
FONT="Microsoft YaHei UI"

def button(root,title,fn,go=False):
    b=ttk.Button(root,text=title,command=fn,style="Go.TButton" if go else "TButton",width=0)
    b.pack(side="left",padx=(0,5))
    return b

def text(root,s,style="Note.TLabel"):
    x=ttk.Label(root,text=s,style=style)
    x.pack(anchor="w",fill="x",pady=(2,3))
    return x

def line(root,space=2):
    x=ttk.Frame(root)
    x.pack(fill="x",pady=space)
    return x

def values(c):
    return "，".join(n+("*"+str(v) if v!=1 else "")for n,v in c.items() if v)

def table(root,columns,h,scroll=True):
    box=ttk.Frame(root)
    box.pack(fill="both" if scroll else "x",expand=scroll,pady=4)
    obj=ttk.Treeview(box,columns=[str(i)for i in range(len(columns))],show="headings",height=h,selectmode="browse")
    for col,(title,width) in enumerate(columns):
        obj.heading(str(col),text=title)
        obj.column(str(col),width=width,minwidth=22,anchor="center")
    obj.tag_configure("alt",background="#eff5f7")
    obj.tag_configure("active",background="#cae9e6",foreground="#064956")
    obj.tag_configure("muted",foreground="#8a969a")
    if scroll:
        bar=ttk.Scrollbar(box,orient="vertical",command=obj.yview)
        obj.configure(yscrollcommand=bar.set)
        bar.pack(side="right",fill="y")
    obj.pack(fill="both",expand=True)
    return obj

class ShopView(ttk.Frame):
    def __init__(self,parent,mode,on_mode):
        super().__init__(parent,padding=10)
        self.mode=mode
        self.rng=random.Random()
        self.pending=None
        self.locked=True
        self.shop=None
        self.q=None
        self.old=[]
        self.offer=[]
        self.bought=set()
        self.fields={k:tk.StringVar(self) for k in
            ('target','level','budget','free','own','others','banned','five','six','gear','layers')}
        self.ban_vars={v['name']:tk.BooleanVar(self)for v in DB["bonds"]}
        self.reserve=tk.BooleanVar(self,value=True)
        self.guarantee=tk.BooleanVar(self)
        self.use_miracle=tk.BooleanVar(self)
        self.search=tk.StringVar(self)
        self.filter_kind=tk.StringVar(self,value="全部")
        left=ttk.Frame(self,width=268)
        left.pack(side="left",fill="y",padx=(0,12))
        left.pack_propagate(False)
        sb=ttk.Scrollbar(left,orient="vertical")
        canvas=tk.Canvas(left,background="white",highlightthickness=0,yscrollcommand=sb.set)
        sb.configure(command=canvas.yview)
        sb.pack(side="right",fill="y")
        canvas.pack(side="left",fill="both",expand=True)
        form=ttk.Frame(canvas,padding=(2,0,8,5))
        win=canvas.create_window((0,0),window=form,anchor="nw")
        form.bind("<Configure>",lambda e:canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",lambda e:canvas.itemconfigure(win,width=e.width))
        text(form,"D 牌  /  调度中心","Head.TLabel")
        r=line(form)
        modebox=ttk.Combobox(r,width=9,state="readonly",textvariable=mode,values=["联机终极","个人20"])
        modebox.pack(side="left")
        modebox.bind("<<ComboboxSelected>>",lambda e:on_mode())
        ttk.Label(r,text="   等级 ").pack(side="left")
        ttk.Combobox(r,state="readonly",width=4,textvariable=self.fields["level"],values=TIERS).pack(side="left")
        text(form,"目标干员","Em.TLabel")
        self.choose=ttk.Combobox(form,textvariable=self.fields["target"],height=14)
        self.choose.pack(fill="x")
        r=line(form,5)
        for title,which in [("资金 ","budget"),("  免费 ","free")]:
            ttk.Label(r,text=title).pack(side="left")
            ttk.Spinbox(r,from_=0,to=9999,textvariable=self.fields[which],width=5).pack(side="left",fill="x",expand=True)
        def entry(title,which):
            text(form,title,"Em.TLabel")
            f=ttk.Entry(form,textvariable=self.fields[which])
            f.pack(fill="x",pady=(0,3))
            return f
        entry("我方持有","own")
        self.teammates=entry("队友合计持有","others")
        text(form,"例  塔露拉*2，星极精锐")
        entry("额外禁用的干员","banned")
        r=line(form)
        for i,k in enumerate(("five","six")):
            cell=ttk.Frame(r)
            cell.pack(side="left",fill="x",expand=True,padx=(0,5))
            text(cell,["五阶自编","六阶自编"][i],"Em.TLabel")
            ttk.Entry(cell,width=9,textvariable=self.fields[k]).pack(fill="x")
        text(form,"自编每阶最多两名，逗号分隔。")
        r=line(form,4)
        ttk.Checkbutton(r,text="奇迹层数",variable=self.use_miracle).pack(side="left")
        self.layer_box=ttk.Spinbox(r,from_=0,to=9999,textvariable=self.fields['layers'],width=6)
        self.layer_box.pack(side="left",padx=8)
        ttk.Checkbutton(form,text="已解锁同阶保底",variable=self.guarantee).pack(anchor="w")
        self.mira=text(form,"")
        r=line(form,6)
        button(r,"重置卡池",self.reset)
        button(r,"撤销试抽 / 买入",self.undo)
        self.note=tk.Label(form,anchor="w",justify="left",fg=MUTED,bg="white",font=(FONT,9),wraplength=226)
        self.note.pack(fill="x",pady=3)
        right=ttk.Frame(self)
        right.pack(side="left",fill="both",expand=True)
        self.title=text(right,"","Head.TLabel")
        r=line(right,3)
        self.cards=[]
        for i,title in enumerate(("单次刷新命中","期望刷新费","预算内刷到","预留后买到")):
            tile=tk.Frame(r,bg="#e4f4f1" if i==0 else "#eef4f7",padx=10,pady=5)
            r.columnconfigure(i,weight=1,uniform="tiles")
            tile.grid(row=0,column=i,sticky="ew",padx=(0,6 if i!=3 else 0))
            tk.Label(tile,text=title,bg=tile["bg"],fg=MUTED,font=(FONT,9)).pack(anchor="w")
            val=tk.Label(tile,bg=tile["bg"],fg=TEAL,font=(FONT,15,"bold"))
            val.pack(anchor="w")
            self.cards.append(val)
        self.detail=text(right,"")
        self.msg=tk.Label(right,anchor="w",justify="left",fg=TEAL,bg="white",font=(FONT,9))
        self.msg.pack(fill="x",pady=(1,6))
        self.sub=ttk.Notebook(right)
        self.sub.pack(fill="both",expand=True)
        panes=[]
        for title in ["各级概率与试抽","干员库存","盟约禁用","装备库存"]:
            b=ttk.Frame(self.sub,padding=(7,6))
            self.sub.add(b,text=title)
            panes.append(b)
        view,stock,bans,gear=panes
        text(view,"单栏出现各阶的概率  ·  末两列按整次刷新计算  ·  点行切换等级","Em.TLabel")
        self.odds=table(view,[("级",32)]+[(f"{t} 阶",62) for t in TIERS]+[("命中",68),("期望费",70)],6,False)
        self.odds.bind("<ButtonRelease-1>",self.set_level)
        self.half=text(view,"")
        r=line(view,5)
        button(r,"D 一次",lambda:self.roll(1),True)
        button(r,"D 到命中或用完",lambda:self.roll(1000))
        ttk.Checkbutton(r,text="试抽预留购买费",variable=self.reserve).pack(side="left")
        self.runline=text(view,"","Em.TLabel")
        self.hand=line(view,4)
        self.equipline=text(view,"")
        text(view,"点击试抽出的干员或装备可模拟买入。再次刷新会退回未买的牌。")
        r=line(stock)
        ttk.Label(r,text="查找  ").pack(side="left")
        ttk.Entry(r,textvariable=self.search,width=16).pack(side="left")
        ttk.Combobox(r,textvariable=self.filter_kind,state="readonly",width=7,
                     values=["全部","可抽","持有","禁用","自编"]+[f"{x}阶"for x in TIERS]).pack(side="left",padx=6)
        button(r,"设为目标",self.set_card,True)
        button(r,"禁用 / 恢复",self.toggle_card)
        bar=line(stock)
        for lbl,w,c in [("我方 +1","own",1),("我方 −1","own",-1),("我方 +精锐","own",0),("队友 +1","others",1),("队友 −1","others",-1)]:
            button(bar,lbl,lambda w=w,c=c:self.change(w,c))
        text(stock,"先选中一行调整库存。可用干员名或盟约搜索，双击行可设为目标。")
        self.stock=table(stock,[("干员",106),("阶",30),("价格",40),("上限",42),("我方",45),("队友",45),("剩余",45),("单次命中",78),("本局状态",74)],8)
        self.stock.bind("<Double-1>",lambda e:self.set_card())
        text(bans,"勾选本局禁用的盟约。名单留空时展示全池参考值。","Em.TLabel")
        for size,title in [(True,"核心盟约"),(False,"附加盟约")]:
            text(bans,title)
            holder=line(bans)
            for i,n in enumerate(t for t in self.ban_vars if (t in CORE)==size):
                cb=ttk.Checkbutton(holder,text=n,variable=self.ban_vars[n])
                if n in RULES['banRule']['alwaysActive']:
                    cb.configure(state="disabled")
                holder.columnconfigure(i%4,weight=1)
                cb.grid(row=i//4,column=i%4,sticky="w",pady=3)
        self.ban_summary=text(bans,"","Em.TLabel")
        text(bans,"有核心盟约的预设干员在全部核心都被禁用时离池。无核心的看全部附加盟约。")
        text(bans,"自编按左侧本局带入名单计算。若实机有额外禁用，请在左侧填写名称。")
        button(line(bans,5),"清空禁用盟约",self.clear_bans)
        text(gear,"已占用的装备  ·  例如  维式重锤*2，寻呼模块","Em.TLabel")
        ttk.Entry(gear,textvariable=self.fields["gear"]).pack(fill="x",pady=3)
        text(gear,"装备单独抽取。库存为实测参考，出现概率沿用同阶及以下按剩余件数加权的假设。")
        self.gears=table(gear,[("装备",151),("等阶",48),("价格",48),("上限",48),("占用",48),("剩余",48),("单栏估算",94)],9)
        for v in [*self.fields.values(),*self.ban_vars.values(),self.guarantee,self.use_miracle]:
            v.trace_add("write",self.edited)
        self.search.trace_add("write",lambda *_:self.show_stock())
        self.filter_kind.trace_add("write",lambda *_:self.show_stock())
        self.reset()

    def get(self,k):
        return self.fields[k].get().strip()

    def reset(self):
        self.locked=True
        for name,var in self.fields.items():
            var.set(dict(target="塔露拉",budget="10",free="0",level="6",layers="0").get(name,""))
        self.use_miracle.set(False)
        self.guarantee.set(False)
        self.reserve.set(True)
        self.teammates.configure(state="normal" if self.mode.get()=="联机终极" else "disabled")
        self.clear_bans()
        self.search.set("")
        self.filter_kind.set("全部")
        self.old.clear()
        self.offer=[]
        self.bought=set()
        self.record=""
        self.locked=False
        self.sub.select(0)
        self.refresh()

    def clear_bans(self):
        for v in self.ban_vars.values():
            v.set(False)

    def edited(self,*_):
        if self.locked:
            return
        self.offer=[]
        self.bought=set()
        self.record=""
        self.old.clear()
        if self.pending:
            self.after_cancel(self.pending)
        self.pending=self.after(130,self.refresh)

    def cancel_timer(self):
        if self.pending:
            self.after_cancel(self.pending)
            self.pending=None

    def notice(self,s,bad=False):
        self.note.configure(text=s,fg=WARN if bad else MUTED)

    def sync(self):
        self.cancel_timer()
        self.refresh()
        return self.q is not None

    def refresh(self):
        self.cancel_timer()
        self.layer_box.configure(state="normal"if self.use_miracle.get() else "disabled")
        self.q=None
        self.shop=None
        try:
            custom=custom_slots(self.get("five"),self.get("six"))
            self.shop=shop=Shop(self.mode.get(),self.get("level"),own=self.get("own"),others=self.get("others"),
                gear_held=self.get("gear"),custom=custom,banned=self.get("banned"),
                banned_bonds=[v for v,b in self.ban_vars.items()if b.get()],
                miracle=self.get("layers") if self.use_miracle.get()else None,guarantee=self.guarantee.get())
            self.choose.configure(values=list(shop.cards))
            rows=shop.table(self.get("target"),self.get("budget"),self.get("free"))
            self.q=q=rows[shop.level-1]
        except ValueError as exc:
            self.choose.configure(values=list(self.shop.cards) if self.shop else list(PRESET))
            self.title.configure(text="请检查本局输入")
            self.detail.configure(text="")
            self.msg.configure(text=str(exc),fg=WARN)
            self.half.configure(text="")
            self.ban_summary.configure(text="")
            self.mira.configure(text="")
            self.notice(str(exc),True)
            for v in self.cards:
                v.configure(text="—")
            for table_ in (self.odds,self.gears):
                table_.delete(*table_.get_children())
            self.show_stock()
            self.show_offer()
            return
        label=f"{shop.level} 级  /  {q['target']}   ·   {q['tier']} 阶   ·   买入 {q['price']} 金"
        self.title.configure(text=label)
        for l,v in zip(self.cards,(pct(q['chance']),fee(q['expectedPaid']),pct(q["budgetHit"]),pct(q["budgetBuy"]))):
            l.configure(text=v)
        self.detail.configure(text=f"可抽 {q['eligible']} / {q['pool']} 张    单栏 {pct(q['slotChance'])}    平均 {fee(q['expectedRolls'])} 次    含购买期望 {fee(q['expectedWithBuy'])} 金    预算内平均刷新费 {fee(q['paidWithinBudget'])} 金")
        hint="当前输入下无法命中，"+q['reason'] if q['reason'] else f"下一次刷新有 {q['slots']} 个干员栏。期望按持续刷新到首次命中计算。"
        self.msg.configure(text=hint,fg=WARN if q['reason']else TEAL)
        self.odds.delete(*self.odds.get_children())
        for r in rows:
            vals=(r['level'],*[pct(v) if v else "—" for v in r['tierShare']],pct(r["chance"]),fee(r['expectedPaid']))
            self.odds.insert("","end",iid=str(r["level"]),values=vals,tags=("active" if r["level"]==shop.level else "alt" if r["level"]%2==0 else "plain",))
        self.half.configure(text=f"约 {q['medianRolls']} 次刷新达到 50% 命中，{q['rolls90']} 次达到 90%。当前免费 {self.get('free')} 次。"if q['chance'] else "目标未进入可抽池。横线表示无可用结果。")
        self.mira.configure(text=f"返刷 {pct(shop.rebate)}  /  同阶保底"+("已启用" if q["guaranteed"] else "未启用"))
        banned=sum(c.banned for c in shop.cards.values())
        self.ban_summary.configure(text=f"当前禁用 {len(shop.bonds)} 个盟约，排除 {banned} 名干员。")
        self.notice(f"预设 {len(PRESET)} 名，已排除 {banned} 名，带入自编 {len(shop.custom)} 名。按本局实际持有量计算。")
        self.show_stock()
        self.gears.delete(*self.gears.get_children())
        denom=sum(shop.gear.values())
        for j,(name,info) in enumerate(GEAR.items()):
            remain=gear_capacity(name)-shop.gear_held[name]
            v=(name,info['tier'],info.get('basePrice','—'),gear_capacity(name),shop.gear_held[name],remain,
               pct(shop.gear.get(name,0)/denom) if denom else "—")
            self.gears.insert("","end",values=v,tags=("muted" if name not in shop.gear else "alt" if j%2 else "plain",))
        self.show_offer()

    def show_stock(self):
        tab=self.stock
        selected=tab.selection()
        pos=tab.yview()[0]
        tab.delete(*tab.get_children())
        if not self.shop:
            return
        keyword=key(self.search.get())
        kind=self.filter_kind.get()
        for i,(n,c)in enumerate(self.shop.cards.items()):
            v=CUSTOM[n] if c.custom else PRESET[n]
            if keyword not in key(n+" "+" ".join(v.get("bonds",[]))):
                continue
            q=self.shop.quote(n)
            if (kind=="可抽" and not q["chance"] or kind=="持有" and not c.own+c.others
                or kind=="禁用" and not c.banned or kind=="自编" and not c.custom
                or kind.endswith('阶') and kind!=f"{c.tier}阶"):
                continue
            row=(n,c.tier,c.price,c.capacity,c.own,c.others,c.remaining,pct(q["chance"]),
                 q["reason"] or ("自编" if c.custom else "可抽"))
            tab.insert("","end",iid=n,values=row,tags=("active" if n==self.get('target')else "muted" if not q['chance']else "alt" if i%2 else "plain",))
        if selected and tab.exists(selected[0]):
            tab.selection_set(selected[0])
            tab.yview_moveto(pos)
        else:
            tab.yview_moveto(0)

    def set_level(self,event):
        row=self.odds.identify_row(event.y)
        if row and row!=self.get('level'):
            self.fields['level'].set(row)

    def selection(self):
        s=self.stock.selection()
        if not s:
            self.notice("请先选择一名干员。",True)
        return s[0] if s else None

    def set_card(self):
        n=self.selection()
        if n:
            self.fields["target"].set(n)
            self.sub.select(0)
            self.refresh()

    def change(self,k,delta):
        name=self.selection()
        if not name or not self.shop:
            return
        c=self.shop.cards[name]
        if k=="others" and (self.mode.get()=="个人20" or c.custom):
            self.notice("此卡池不计入队友持牌。",True)
            return
        if delta==0:
            delta=PRESET.get(name,{}).get("upgradeCopies",3)
        counts=amounts(self.get(k))
        if counts[name]+delta<0 or c.own+c.others+delta>c.capacity:
            self.notice("持有量超出范围。",True)
            return
        counts[name]+=delta
        self.fields[k].set(values(counts))
        self.refresh()

    def toggle_card(self):
        n=self.selection()
        if n and self.shop:
            bans=self.shop.banned.copy()
            if n in bans:
                bans.remove(n)
            elif self.shop.cards[n].banned:
                self.notice("这名干员受禁用盟约影响，请在盟约页恢复。",True)
                return
            else:
                bans.add(n)
            self.fields["banned"].set("，".join(sorted(bans)))
            self.refresh()

    def save(self):
        self.old.append(({k:v.get()for k,v in self.fields.items()},self.offer[:],self.bought.copy(),self.record,self.rng.getstate()))
        self.old=self.old[-30:]

    def undo(self):
        if not self.old:
            self.notice("没有可撤销的操作。手动修改局面后会清空撤销记录。",True)
            return
        prior,self.offer,self.bought,self.record,state=self.old.pop()
        self.locked=True
        for k,v in prior.items():
            self.fields[k].set(v)
        self.rng.setstate(state)
        self.locked=False
        self.refresh()

    def roll(self,limit):
        if not self.sync():
            return
        self.save()
        try:
            run=self.shop.simulate(self.get("target"),self.get("budget"),self.get("free"),
                                   limit=limit,reserve=self.reserve.get(),rng=self.rng)
            if not run['rolls']:
                raise ValueError("资金不足。可补充模拟资金或关闭预留购买费。")
        except ValueError as exc:
            self.old.pop()
            self.notice(str(exc),True)
            return
        self.locked=True
        self.fields['budget'].set(run['wallet'])
        self.fields['free'].set(run['free'])
        self.locked=False
        last=run['results'][-1]
        self.offer=[(n,False)for n in last["cards"]]+[(n,True)for n in last["equipment"]]
        self.bought=set()
        result=("命中，可买入" if run["affordable"] else "命中，余额不足") if run["hit"] else "未命中"
        self.record=f"本次 D 了 {run['rolls']} 次，花费 {run['spent']} 金，{result}。"
        self.refresh()

    def show_offer(self):
        for b in self.hand.winfo_children():
            b.destroy()
        self.runline.configure(text=self.record or "尚未试抽  ·  模拟会更新左侧资金和免费次数，可撤销。")
        self.equipline.configure(text="上方的概率均指下一次刷新以后的结果。")
        if not self.shop or not self.q:
            return
        for i,(name,gear) in enumerate(self.offer):
            price=GEAR[name]["basePrice"] if gear else self.shop.cards[name].price
            word="已购" if i in self.bought else f"{'装备 ' if gear else ''}{price} 金"
            b=ttk.Button(self.hand,text=f"{name}\n{word}",style="Go.TButton" if name==self.q['target'] else "TButton",
                         width=0,command=lambda j=i:self.buy(j))
            self.hand.columnconfigure(i,weight=1,uniform="draw")
            b.grid(row=0,column=i,sticky="ew",padx=2)
            if i in self.bought:
                b.configure(state="disabled")

    def buy(self,i):
        if not self.shop or i>=len(self.offer) or i in self.bought:
            return
        name,gear=self.offer[i]
        cost=GEAR[name]['basePrice'] if gear else self.shop.cards[name].price
        if int(self.get("budget"))<cost:
            self.notice("模拟资金不足，无法买入。",True)
            return
        self.save()
        field="gear" if gear else "own"
        quantities=amounts(self.get(field),gear)
        quantities[name]+=1
        self.locked=True
        self.fields["budget"].set(int(self.get("budget"))-cost)
        self.fields[field].set(values(quantities))
        self.locked=False
        self.bought.add(i)
        self.record=f"买入 {name}，花费 {cost} 金。库存已更新。"
        self.refresh()
