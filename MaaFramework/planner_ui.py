"""本地回合面板，无需网络、模拟器或额外安装包。"""
import json
from functools import lru_cache
from pathlib import Path
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
import planner as p
import sys
from shop_ui import ShopView

INK,BLUE,MUTED,BG,WHITE,ACCENT="#163346","#0a6474","#4e697b","#eef3f6","#ffffff","#114e62"
FONT="Microsoft YaHei UI"

NOTES_PATH = Path(__file__).resolve().parents[1] / "数据/卫戍协议_V3_1_1_辅助.json"


@lru_cache(maxsize=1)
def read_notes():
    """仅在用户勾选显示说明时读取，推演和导出始终使用主文件。"""
    notes = json.loads(NOTES_PATH.read_bytes())
    if any(notes['meta'][k] != p.DB['meta'][k] for k in ('versionId','dataId','schema')):
        raise ValueError("辅助资料与当前版本不匹配")
    return notes['enemies']


def label(host,text="",**kw):
    return ttk.Label(host,text=text,**kw)

def grid(host,cols,height):
    wrapper=ttk.Frame(host)
    wrapper.pack(fill="both",expand=True,pady=(4,6))
    t=ttk.Treeview(wrapper,columns=[c[0] for c in cols],show="headings",height=height,selectmode="browse")
    for k,title,size in cols:
        t.heading(k,text=title,anchor="w")
        t.column(k,width=size,minwidth=22,anchor="w",stretch=True)
    sb=ttk.Scrollbar(wrapper,orient="vertical",command=t.yview)
    t.configure(yscrollcommand=sb.set)
    sb.pack(side="right",fill="y")
    t.pack(side="left",fill="both",expand=True)
    t.tag_configure("stripe",background="#f2f7f9")
    t.tag_configure("em",background="#dbefed",foreground="#074c54")
    return t

def fill(table,rows,em=-1):
    table.delete(*table.get_children())
    for i,row in enumerate(rows):
        table.insert("", "end",iid=str(i),values=row,tags=("em" if i==em else "stripe" if i%2 else "plain",))

def span(m):
    if m["min"]==m["max"]:
        return f"{m['min']:,}"
    return f"{m['min']:,}–{m['max']:,}"

def panel(u):
    return (u["name"],u.get("count",1),"空" if u["fly"] else "地",f"{u['hp']:,}",u["atk"],u["def"],u["res"],u["aspd"],p.timing(u),f"{u['speed']:g}",u["weight"])

PANEL=[("n","敌人",152),("c","数",30),("kind","移动",43),("h","单体生命",84),("a","攻击",52),("d","防御",49),("r","法抗",44),("aSpd","攻速",45),("i","估算间隔",72),("s","移速",58),("m","重量",42)]

class CaseView:
    def __init__(self,tabs,title):
        root=ttk.Frame(tabs,padding=(12,8))
        tabs.add(root,text=title)
        self.heading=label(root,style="Head.TLabel")
        self.heading.pack(anchor="w")
        self.info=label(root,style="Note.TLabel",wraplength=750)
        self.info.pack(anchor="w",pady=(3,5))
        self.probs=label(root,style="Em.TLabel",wraplength=760)
        self.probs.pack(anchor="w")
        self.choices=grid(root,[("pct","概率",65),("t","类型",54),("ct","总数",44),("air","空中",44),("sum","非领袖总生命",108),("names","出场名单",360)],5)
        self.choices.bind("<<TreeviewSelect>>",self.choose)
        self.hint=label(root,style="Em.TLabel")
        self.hint.pack(anchor="w")
        self.units=grid(root,PANEL,4)
        self.time=grid(root,[("start","首只 / 秒",80),("end","末只 / 秒",80),("t","敌人",194),("n","数量",55),("i","间隔 / 秒",86),("entry","入口行列",78),("route","路线",50)],4)
        self.current=None

    def set(self,x):
        self.current=x
        if not x:
            self.heading.configure(text="本局已结束或尚无可用推演")
            self.info.configure(text="可检查左侧信息，或开始新一局。")
            self.hint.configure(text="")
            self.probs.configure(text="")
            for t in (self.choices,self.units,self.time):
                fill(t,[])
            return
        g=x["growth"];m=x["metrics"]
        self.heading.configure(text=f"R{x['round']:02d}    {x['field']}    {x['seconds']} 秒    ·    {len(x['cases'])} 种候选" + ("    /    仅进入隐秘核心时"if x['conditional']else ""))
        self.info.configure(text=f"普通生命 ×{g['hp']:.4f}   攻击 ×{g['atk']:.4f}   {p.speed_summary(g)}   ·   新增 {g['effect']}\n敌人 {span(m['count'])}   空中 {span(m['air'])}   非领袖总生命 {span(m['mobHP'])}   最高防御 {span(m['maxDef'])}   最高法抗 {span(m['maxRes'])}")
        self.probs.configure(text="  ·  ".join(f"{t} {q:.1%}" for t,q in x["types"].items()))
        fill(self.choices,[(f"{o['p']:.2%}",o["type"],o["metrics"]["count"],o["metrics"]["air"],f"{o['metrics']['mobHP']:,}","、".join(u['name'] for u in sorted(o['units'],key=lambda u:not u['boss'])))for o in x["cases"]])
        self.choices.selection_set("0")
        self.choices.yview_moveto(0)
        self.choose()

    def choose(self,event=None):
        selected=self.choices.selection()
        if not self.current or not selected:
            return
        case=self.current["cases"][int(selected[0])]
        extra="  ·  联机领袖显示配置基数" if case["boss"] and self.current["mode"]=="终极模拟" else ""
        team=next((t["estimatedTeamHP"] for t in case["units"] if t.get("estimatedTeamHP")),None)
        if team:
            extra=f"  ·  全队血池估计 {team:,}（表内为基数）"
        if case["conditional"]:
            extra+="  ·  另有条件分支"
        self.hint.configure(text=f"所选波次    {case['type']}   /   最高攻击 {case['metrics']['maxAtk']}{extra}")
        fill(self.units,[panel(u)for u in case["units"]])
        def stamp(t):
            return "待定" if t is None else f"{t:.2f}".rstrip("0").rstrip(".")
        fill(self.time,[(stamp(t['start']),stamp(t['last']),t['name'],t['count'],stamp(t['interval']) if t['count']>1 else "—",
                         ",".join(map(str,t["entry"])) if t["entry"] else "增援",
                         t['route'] if t['route'] is not None else "—")for t in case["timeline"]])

class Window:
    def __init__(self,root):
        self.root=root
        root.title("卫戍协议   /   回合推演     ·     国服 V3_1_1")
        root.geometry(f"{min(1200,root.winfo_screenwidth()-42)}x{min(824,root.winfo_screenheight()-90)}")
        root.minsize(970,620)
        root.configure(bg=BG)
        style=ttk.Style(root);style.theme_use("clam")
        root.option_add("*Font",(FONT,10))
        style.configure(".",font=(FONT,10),background=WHITE,foreground=INK)
        style.configure("TFrame",background=WHITE)
        style.configure("Head.TLabel",font=(FONT,13,"bold"),foreground=ACCENT)
        style.configure("Note.TLabel",font=(FONT,9),foreground=MUTED)
        style.configure("Em.TLabel",font=(FONT,10,"bold"),foreground=BLUE)
        style.configure("TButton",padding=(7,5),background="#e6f0f4",borderwidth=0)
        style.map("TButton",background=[("active","#d3e9ec")])
        style.configure("Go.TButton",background=BLUE,foreground=WHITE)
        style.map("Go.TButton",background=[("active",ACCENT)])
        style.configure("TNotebook",background=BG,borderwidth=0)
        style.configure("TNotebook.Tab",padding=(13,8),font=(FONT,10,"bold"))
        style.map("TNotebook.Tab",background=[("selected",BLUE),("!selected","#dce6eb")],foreground=[("selected",WHITE)])
        style.configure("Treeview",rowheight=25,fieldbackground=WHITE,borderwidth=0,font=(FONT,9))
        style.configure("Treeview.Heading",font=(FONT,9,"bold"),background="#e3edf2",foreground=INK,padding=4)
        style.map("Treeview",background=[("selected","#c7e7e7")],foreground=[("selected","#0d424a")])
        self.status=tk.Label(root,bg=BG,fg=MUTED,font=(FONT,9),anchor="w",pady=6)
        self.status.pack(side="bottom",fill="x",padx=15)
        self.left=ttk.Frame(root,padding=(13,10),width=288)
        self.left.pack(side="left",fill="y",padx=(12,10),pady=(12,0))
        self.left.pack_propagate(False)
        # A scrolling form keeps the controls accessible on scaled and smaller screens.
        sc=ttk.Scrollbar(self.left,orient="vertical")
        canvas=tk.Canvas(self.left,background=WHITE,highlightthickness=0,yscrollcommand=sc.set)
        sc.configure(command=canvas.yview)
        sc.pack(side="right",fill="y");canvas.pack(fill="both",expand=True)
        form=ttk.Frame(canvas,padding=(0,0,6,0))
        window=canvas.create_window((0,0),window=form,anchor="nw")
        form.bind("<Configure>",lambda e:canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",lambda e:canvas.itemconfigure(window,width=e.width))
        self.tabs=tabs=ttk.Notebook(root)
        tabs.pack(fill="both",expand=True,padx=(0,12),pady=(12,0))
        self.future=CaseView(tabs,"下一回合")
        self.present=CaseView(tabs,"当前回合")
        self.plan=None
        self.result=None
        self.pending=None
        self.history={}
        self.bonuses={}
        self.r=1
        self.mode=tk.StringVar(value="联机终极")
        self.round=tk.StringVar(value="1")
        self.seen=tk.StringVar();self.preview=tk.StringVar()
        self.extra=tk.StringVar();self.extra_next=tk.StringVar()
        self.boss=tk.StringVar();self.hidden=tk.StringVar()
        self.single=tk.BooleanVar()
        self.allow=tk.BooleanVar(value=True)
        self.tags={v:tk.BooleanVar()for k,v in p.TYPES.items() if k!="SPECIAL"}
        label(form,"卫戍协议   |   敌情",style="Head.TLabel").pack(anchor="w")
        line=ttk.Frame(form);line.pack(fill="x",pady=6)
        menu=ttk.Combobox(line,state="readonly",textvariable=self.mode,values=["联机终极","个人20"],width=9)
        menu.pack(side="left");menu.bind("<<ComboboxSelected>>",lambda e:self.reset())
        label(line,"  回合 ").pack(side="left")
        rnd=ttk.Combobox(line,state="readonly",textvariable=self.round,values=list(range(1,16)),width=4)
        rnd.pack(side="left");rnd.bind("<<ComboboxSelected>>",lambda e:self.jump(int(self.round.get())))
        self.subtitle=label(form,style="Note.TLabel")
        self.subtitle.pack(anchor="w")
        pane=ttk.Frame(form);pane.pack(fill="x",pady=(4,5))
        for i,(name,var)in enumerate(self.tags.items()):
            ttk.Checkbutton(pane,text=name,variable=var,command=self.schedule).grid(row=i//3,column=i%3,sticky="w",padx=(0,5))
        def field(title,var):
            label(form,title,style="Em.TLabel").pack(anchor="w",pady=(4,1))
            ttk.Entry(form,textvariable=var).pack(fill="x")
            var.trace_add("write",self.schedule)
        field("本轮已知敌人或类型",self.seen)
        field("下一轮预览，可留空",self.preview)
        label(form,"例如  妖怪*2，源石虫  或  飞行",style="Note.TLabel").pack(anchor="w",pady=(2,0))
        line=ttk.Frame(form);line.pack(fill="x",pady=(8,3))
        ttk.Button(line,text="重算",command=self.refresh,width=6).pack(side="left")
        ttk.Button(line,text="确认本轮，进入下一轮",command=self.advance,style="Go.TButton").pack(side="right",fill="x",expand=True,padx=(5,0))
        for r,var in ((14,self.boss),(15,self.hidden)):
            row=ttk.Frame(form);row.pack(fill="x",pady=3)
            label(row,f"R{r}  ").pack(side="left")
            items=[""]+[p.ENEMY[u["enemy"]]["name"]for u in p.BOSS.values()if u["round"]==r]
            combo=ttk.Combobox(row,state="readonly",textvariable=var,values=items,width=15)
            combo.pack(side="left",fill="x",expand=True)
            combo.bind("<<ComboboxSelected>>",self.schedule)
        ttk.Checkbutton(form,text="推演隐秘核心条件分支",variable=self.allow,command=self.schedule).pack(anchor="w")
        self.one=ttk.Checkbutton(form,text="联机领袖轮落单",variable=self.single,command=self.schedule)
        self.one.pack(anchor="w")
        row=ttk.Frame(form);row.pack(fill="x",pady=3)
        label(row,"联机存活人数  ").pack(side="left")
        self.players=tk.StringVar()
        self.num=ttk.Combobox(row,state="readonly",textvariable=self.players,values=["",1,2,3,4],width=5)
        self.num.pack(side="left")
        self.num.bind("<<ComboboxSelected>>",self.schedule)
        field("本轮额外悬赏或增援",self.extra)
        field("下轮额外悬赏或增援",self.extra_next)
        line=ttk.Frame(form);line.pack(fill="x",pady=(8,2))
        ttk.Button(line,text="新对局",command=self.reset).pack(side="left")
        ttk.Button(line,text="导出本次推演",command=self.export).pack(side="right")
        self.log=label(form,style="Note.TLabel",wraplength=224)
        self.log.pack(anchor="w",pady=3)
        self.build_library()
        self.shopview=ShopView(self.tabs,self.mode,self.reset)
        self.tabs.add(self.shopview,text="D 牌计算")
        self.tabs.bind("<<NotebookTabChanged>>",self.switch_tab)
        self.reset()

    def switch_tab(self,event=None):
        if self.tabs.select()==str(self.shopview):
            self.left.pack_forget()
            self.tabs.pack_configure(padx=12)
            self.status.configure(fg=MUTED,text="按剩余张数加权估算。试抽只修改本地模拟值，手动改局面会清空试抽记录。切换模式会重置回合和卡池。")
        elif not self.left.winfo_manager():
            self.left.pack(side="left",fill="y",padx=(12,10),pady=(12,0),before=self.tabs)
            self.tabs.pack_configure(padx=(0,12))
            self.refresh()

    def build_library(self):
        box=ttk.Frame(self.tabs,padding=14)
        self.tabs.add(box,text="逐轮成长")
        label(box,"普通敌人  /  累计倍率",style="Head.TLabel").pack(anchor="w")
        label(box,"生命、攻击和移速逐轮相乘，攻速按点数相加。领袖和特殊单位可在「敌人查询」查看。",style="Note.TLabel").pack(anchor="w",pady=5)
        self.gtable=grid(box,[("r","回合",48),("e","本轮新增",148),("h","生命倍率",126),("a","攻击倍率",126),("as","攻速点数",81),("ms","移速加成",79),("t","时限 / 秒",77)],15)
        self.source=label(box,style="Note.TLabel",wraplength=665)
        self.source.pack(anchor="w",pady=(4,2))
        box=ttk.Frame(self.tabs,padding=14)
        self.tabs.add(box,text="敌人查询")
        self.libTitle=label(box,style="Head.TLabel")
        self.libTitle.pack(anchor="w")
        row=ttk.Frame(box);row.pack(fill="x",pady=(6,3))
        self.keyword=tk.StringVar()
        label(row,"名称、编号或类型    ").pack(side="left")
        ttk.Entry(row,textvariable=self.keyword).pack(side="left",expand=True,fill="x",padx=(0,5))
        self.keyword.trace_add("write",lambda *_:self.lookup())
        self.show_notes=tk.BooleanVar(value=False)
        ttk.Checkbutton(row,text="显示说明",variable=self.show_notes,command=self.select_enemy).pack(side="left",padx=5)
        ttk.Button(row,text="加入本轮",command=lambda:self.add(self.seen)).pack(side="left")
        ttk.Button(row,text="加入下轮",command=lambda:self.add(self.preview)).pack(side="left",padx=4)
        self.catalog=grid(box,[PANEL[0],("g","所属 / 用途",119)]+PANEL[2:],11)
        self.catalog.bind("<<TreeviewSelect>>",self.select_enemy)
        self.details=tk.Text(box,height=9,foreground=INK,background="#f0f6f8",relief="flat",padx=12,pady=9,wrap="char",font=(FONT,10),state="disabled")
        self.details.pack(fill="both",expand=True)
        label(box,"估算间隔按基础攻击间隔 × 100 ÷ 当前攻速计算。特殊机制与战中技能需另计。",style="Note.TLabel").pack(anchor="w",pady=(5,0))

    def lookup(self):
        if not self.plan:
            return
        self.libTitle.configure(text=f"R{self.r:02d}    {self.mode.get()}    /    计算面板")
        term=p.norm(self.keyword.get())
        self.keys=[]
        rows=[]
        for key,x in p.ENEMY.items():
            kind="、".join(p.TYPES[t]for t in x.get("groups",[]))
            rank=x.get('boss')
            if rank:
                kind=f"R{p.BOSS[rank]['round']} 领袖"
            if not kind:
                kind="模板" if x.get("placeholder") else "悬赏" if x.get("reward")else "固定 / 关联"
            if term not in p.norm(key+x["name"]+kind+x.get("index","")):
                continue
            q=panel(self.plan.stats(key,self.r))
            rows.append((q[0],kind,*q[2:]))
            self.keys.append(key)
        fill(self.catalog,rows)
        if self.keys:
            self.catalog.selection_set("0")
            self.catalog.yview_moveto(0)
        self.select_enemy()

    def selected(self):
        selection=self.catalog.selection()
        return self.keys[int(selection[0])] if selection else None

    def select_enemy(self,event=None):
        k=self.selected()
        text="没有找到匹配条目。"
        if k:
            v=self.plan.stats(k,self.r)
            name=v["name"]
            extra="、".join(p.ENEMY[z]["name"]for z in v.get("extra",[]))
            text=f"{name}    {k}    {v.get('hpScope','')}\n生命 ×{v['hpMul']:.6f}    攻击 ×{v['atkMul']:.6f}    攻速 {v['aspd']}    占阻挡 {v['block']}    攻击半径 {v['radius'] if v['radius']>=0 else '—'}"
            text+=f"\n基础间隔 {v['interval']} 秒    基础攻速 {v.get('baseAspd',v['aspd'])}    基础移速 {v.get('baseSpeed',v['speed']):g}    {p.speed_summary(v)}"
            if v.get("estimatedTeamHP"):
                text+=f"\n按存活人数估计全队血池    {v['estimatedTeamHP']:,}"
            if v.get('boss') and v["bossRound"]!=self.r:
                text+=f"\n仅在第 {v['bossRound']} 回合出现，当前显示跨轮参考值。"
            if v.get("overridden"):
                text+="\n已应用活动关卡单独修正。"
            if extra:
                text+="\n关联单位    "+extra
            if v.get("immune"):
                zh={'stun':'晕眩','silence':'沉默','sleep':'沉睡','frozen':'冻结','levitate':'浮空','disarmedCombat':'缴械','feared':'恐惧','palsy':'麻痹','attract':'牵引','teleport':'传送','groundBound':'束地','isolate':'隔离'}
                text+="\n免疫    "+"、".join(zh.get(t,t) for t in v["immune"])
            if self.show_notes.get():
                try:
                    remarks=read_notes().get(k,{}).get("traits",[])
                    text+="\n"+("\n".join(remarks) or "该敌人没有额外说明。")
                except (OSError,ValueError,KeyError,TypeError,AttributeError):
                    text+="\n未找到匹配的辅助资料，数值推演仍可使用。"
        self.details.configure(state="normal")
        self.details.delete("1.0","end");self.details.insert("end",text)
        self.details.configure(state="disabled")

    def add(self,var):
        k=self.selected()
        if not k:
            return
        r=self.r+int(var==self.preview)
        if r>15:
            return
        x=p.ENEMY[k]
        if x.get("boss") and p.BOSS[x["boss"]]['round']==r:
            (self.boss if r==14 else self.hidden).set(x["name"])
        else:
            value=x["name"].strip() if len(p.NAMES[p.norm(x["name"])])==1 else k
            var.set("，".join([a for a in (var.get().strip(),value) if a]))
        self.tabs.select(0 if var==self.preview else 1)
        self.refresh()

    def reset(self):
        keep_shop=self.tabs.select()==str(self.shopview)
        self.shopview.reset()
        self.history.clear();self.bonuses.clear()
        for v in (self.seen,self.preview,self.boss,self.hidden,self.extra,self.extra_next):
            v.set("")
        for v in self.tags.values():
            v.set(False)
        self.single.set(False);self.allow.set(True)
        self.players.set("")
        self.num.configure(state="readonly" if self.mode.get()=="联机终极" else "disabled")
        self.one.configure(state="normal" if self.mode.get()=="联机终极" else "disabled")
        self.r=1;self.round.set("1")
        if not keep_shop:
            self.tabs.select(0)
        self.refresh()
        self.switch_tab()

    def schedule(self,*_):
        if self.pending:
            self.root.after_cancel(self.pending)
        self.pending=self.root.after(240,self.refresh)

    def jump(self,new):
        self.history[self.r]=self.seen.get()
        self.bonuses[self.r]=self.extra.get()
        if self.r<15:
            self.history[self.r+1]=self.preview.get()
            self.bonuses[self.r+1]=self.extra_next.get()
        self.r=new;self.round.set(str(new))
        for store,var,prev in ((self.history,self.seen,self.preview),(self.bonuses,self.extra,self.extra_next)):
            var.set(store.get(new,""))
            prev.set(store.get(new+1,""))
        if new==15 or (new==14 and not self.allow.get()):
            self.tabs.select(1)
        self.refresh()

    def advance(self):
        self.refresh()
        if self.result and self.result["next"]:
            self.jump(self.r+1)

    def refresh(self):
        if self.pending:
            self.root.after_cancel(self.pending)
            self.pending=None
        self.subtitle.configure(text="简报选 "+("3"if self.mode.get()=="联机终极"else "2")+" 类，可留空。特异自动加入。")
        try:
            plan=p.Planner(self.mode.get(),[t for t,v in self.tags.items()if v.get()],self.boss.get(),self.hidden.get(),self.single.get(),int(self.players.get()) if self.players.get() else None)
            self.plan=plan
            fill(self.gtable,[(x['round'],x['effect'],f"×{x['hp']:.8f}",f"×{x['atk']:.8f}",f"+{x.get('aspdAdd',0)}",f"+{x.get('speedMul',1)-1:.0%}",x['seconds'])for x in plan.growth()],self.r-1)
            self.source.configure(text="R15 仅在隐秘核心触发后进入。倍率依据与引用见数据目录中的辅助文件。")
            self.lookup()
            observed={i:t for i,t in self.history.items()if i<self.r and t}
            self.log.configure(text="已计入历史  "+("、".join("R"+str(i) for i in sorted(observed)) or "无"))
            observed[self.r]=self.seen.get()
            extras={i:t for i,t in self.bonuses.items()if i<self.r and t}
            extras[self.r]=self.extra.get()
            if self.r<15:
                observed[self.r+1]=self.preview.get()
                extras[self.r+1]=self.extra_next.get()
            self.result=plan.simulate(self.r,observed,extras,self.allow.get())
            self.present.set(self.result["current"])
            self.future.set(self.result["next"])
            self.status.configure(fg=MUTED,text="概率来自候选池与剩余名额。点选候选查看面板和时间线。条件召唤、战中增益与实际战损未计入。切换模式会清空当局输入。")
        except ValueError as err:
            self.result=None
            self.present.set(None);self.future.set(None)
            self.status.configure(fg="#ad3426",text=str(err))

    def export(self):
        self.refresh()
        if not self.result:
            return
        target=filedialog.asksaveasfilename(defaultextension=".json",initialfile=f"推演_R{self.r:02d}.json",filetypes=[("JSON","*.json")])
        if target:
            try:
                with open(target,"w",encoding="utf-8")as f:
                    json.dump(self.result,f,ensure_ascii=False,indent=2)
            except OSError as exc:
                messagebox.showerror("导出失败",str(exc))

if __name__=="__main__":
    root=tk.Tk()
    ui=Window(root)
    if "--shop" in sys.argv:
        ui.tabs.select(ui.shopview)
        ui.switch_tab()
    root.mainloop()
