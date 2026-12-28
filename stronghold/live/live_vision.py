"""PC 客户端 16:10 展开商店视角。OCR 读取文字，独立提取单位阶级角标和格子。"""
from pathlib import Path
import re
import unicodedata

from stronghold.live._cv import cv2
import numpy as np

from stronghold.core.board import OPS, TILES, planner


def crop(im, x, y, x2, y2):
    ratio = im.shape[0] / 720
    return im[round(y*ratio):round(y2*ratio),round(x*ratio):round(x2*ratio)]


def norm(text):
    return re.sub(r'[\s“”「」()（）·.，,：:]+', '', unicodedata.normalize('NFKC',text)).casefold()


OPERATORS = {norm(n):n for n in OPS}
EQUIPMENT = {norm(x["name"]):x["name"] for x in planner.DB["equipment"]}
ENEMIES = {norm(e["name"]):e["name"].strip() for e in planner.DB["enemies"].values()}


def numeric(reading, lo=0, hi=999, min_score=.75):
    label,score = reading
    digits = unicodedata.normalize("NFKC",label).strip()
    if score >= min_score and re.fullmatch(r"[0-9]{1,3}",digits) and lo <= int(digits) <= hi:
        return int(digits)
    return None


def locate(mx, my, layout):
    """阶级角标中心 → 站位。高台的模型与角标一同向上偏移。"""
    if abs(my-410)<8:
        slot = round((mx-135)/76.25)+1
        if 1 <= slot <= 10 and abs(mx-135-(slot-1)*76.25)<9:
            return "bench", {"slot":slot}
    options = []
    grid = TILES.get(layout,"").split()
    for y in range(1,5):
        for x in range(1,8):
            block = grid[4-y][x-1] if grid else "."
            if block in "#_X": continue
            center_x = 575.5 + (x-3.5)*(72.7 - (y-1)*2.85)
            tag_y = (279,227,178,132)[y-1] - (14 if block=="^" else 0)
            dx = mx - (center_x - (24-y*.7))
            dy = my - tag_y
            if abs(dx) < 16 and abs(dy) < 19:
                options.append((dx*dx+dy*dy,x,y))
    if options:
        _,x,y = min(options)
        return "board", {"pos":[x,y]}
    return None,None


def markers(small, layout):
    gray = cv2.cvtColor(small,cv2.COLOR_BGR2GRAY)
    found = []
    # 角标深色方底，中心有浅色阶级。遍历不同阈值，兼容浅色和深色地面。
    for threshold in (71,57,87):
        mask = (gray[91:429,113:890]<threshold).astype(np.uint8)
        for x,y,w,h,area in cv2.connectedComponentsWithStats(mask)[2][1:].tolist():
            if not (16<=w<=22 and 16<=h<=22 and .60<area/(w*h)<.98):
                continue
            mx,my = round(113+x+w/2), round(91+y+h/2)
            if any(abs(mx-i)<9 and abs(my-j)<9 for i,j,*_ in found):
                continue
            tile = gray[my-7:my+7,mx-7:mx+7]
            if tile.mean()>76 or np.count_nonzero(tile[2:-2,3:-3]>92)<5:
                continue
            group, item = locate(mx,my,layout)
            if group:
                found.append((mx,my,group,item))
    return sorted(found)


def cut_sprite(small,mx,my,group):
    # 保存角色中央区域的局部特征，绕开角标、脚底和相邻格。
    cx = mx + (26 if group=="bench" else 22)
    cy = my + (39 if group=="bench" else 35)
    size = 32 if group=="bench" else 29
    patch = cv2.resize(small[cy-size:cy+size,cx-size:cx+size],(64,64))
    return cv2.GaussianBlur(patch,(3,3),0)


class Gallery:
    """本机校准库。模板来自点开详情读取姓名前的备战画面，不从游戏包提取资源。"""
    def __init__(self, path=None):
        self.path = path
        self.entries = []
        if path and Path(path).is_file():
            with np.load(path,allow_pickle=False) as data:
                for name,im in zip(data["names"],data["samples"]):
                    if str(name) in OPS and im.shape == (64,64,3):
                        self.entries.append((str(name),im))

    def learn(self, name, img):
        if name not in OPS: raise ValueError("无法核实干员名")
        self.entries.append((name,img.copy()))

    def save(self):
        if self.path and self.entries:
            path = Path(self.path)
            path.parent.mkdir(parents=True,exist_ok=True)
            temp = path.with_suffix(".part")
            with temp.open("wb") as fp:
                np.savez_compressed(fp,names=[n for n,_ in self.entries],
                                    samples=[a for _,a in self.entries])
            temp.replace(path)

    def recognize(self, img):
        scores = {}
        for name,ref in self.entries:
            template = ref[13:49,18:46]
            score = max(float(cv2.matchTemplate(img,t,cv2.TM_CCOEFF_NORMED).max())
                        for t in (template,cv2.flip(template,1)))
            scores[name] = max(scores.get(name,0.),score)
        ordered = sorted(scores.items(),key=lambda t:-t[1])
        if not ordered: return None,0.
        name,best = ordered[0]
        gap = best-(ordered[1][1] if len(ordered)>1 else 0.)
        return (name if best>=.68 and gap>=.09 else None), round(best,3)


def normalized(frame):
    if frame.ndim != 3 or frame.shape[2]!=3 or abs(frame.shape[1]/frame.shape[0]-1.6)>.006:
        raise ValueError("当前只校准了 16:10 的 PC 游戏窗口，不可拉伸图片")
    return cv2.resize(frame,(1152,720),interpolation=cv2.INTER_AREA)


def _cyan(img):
    b,g,r=cv2.split(img)
    return (b>145)&(g>165)&(r<100)


def coin_slots(small):
    """展开商店的 5 个装备位。只看露在整备区头像上方的币面、暗色边缘和星芒。"""
    slots=[]
    for i,x in enumerate((470,542,615,687,760),1):
        b,g,r=small[394:401,x-6:x+7].mean(axis=(0,1))
        if not (75<b<140 and 140<g<204 and 168<r<235 and 51<r-b<119):
            continue
        rim=small[392:399,x-16:x-10,2].mean()
        star=small[383:388,x-5:x+3,2].max()
        if r-rim<40 or star<225:
            continue
        # 金币的金色光柱延伸至币面上方。过渡区、背景冲突时保留未知面额。
        blue,green,red=small[374:381,x-10:x+10].mean(axis=(0,1))
        value=None
        if red>193 and red-blue>106 and red>green>blue:
            value=2
        elif red<170 and red-blue<75 and green>65:
            value=1
        slots.append(dict(slot=i,value=value))
    return slots


# 右侧协议指令头像的青色外圈。只看四段圆弧，避免把路过的敌人或特效当成技能。
_y,_x=np.ogrid[-39:41,-40:40]
_ring=np.abs(np.hypot(_x,_y)-33)<2.3


def skill_lit(small):
    """仅证明指令环亮起。未看见环不等于技能已用或正在冷却。"""
    area=small[150:230,1071:1151]
    if area.shape!=(80,80,3):
        return False
    lit=_cyan(area)&_ring
    return all(np.count_nonzero(lit[y:y+40,x:x+40])>=42
               for y in (0,40) for x in (0,40))


class Vision:
    def __init__(self, reader, profile=None, gallery=None):
        self.reader = reader
        self.profile = profile or {}
        self.gallery = gallery or Gallery()

    def text(self, im, box):
        return self.reader.line(crop(im,*box))

    def coin_detail(self, im):
        """收店点开道具后复核。名称、完整效果及资金局部读数必须同时一致。"""
        def label(box):
            text,score=self.text(im,box)
            return norm(text) if score>=.9 else ""
        if label((8,214,107,242))!="盟约之币":
            return
        match=re.fullmatch(r"装备时销毁并获得([12])资金",label((73,427,255,450)))
        if match and label((151,427,233,450))=="并获得"+match[1]+"资金":
            return int(match[1])

    def decision_overlay(self, small):
        """悬赏可以暂时收起。两种画面都不能读作普通备战。"""
        title=(145,22,280,64)
        for color_box,box,keyword,screen in (
            (title,title,"悬赏决策","bounty"),
            ((1030,330,1092,389),(517,578,660,608),"正在决策","decision")
        ):
            x,y,u,v=color_box
            patch=small[y:v,x:u]
            if patch.shape!=(v-y,u-x,3) or np.count_nonzero(_cyan(patch))<700:
                continue
            label,confidence=self.text(small,box)
            if confidence>=.75 and keyword in norm(label):
                return screen
        return None

    def check_skill(self, frame, expected=None):
        small=normalized(frame)
        if self.decision_overlay(small):
            raise ValueError("悬赏或决策尚未结束。待商店恢复后重新核对指令")
        header=self.header(frame)
        if not all(header.values()) or (expected is not None and header["round"]!=expected):
            raise ValueError("未确认指令所属回合、规程等级或生命")
        for box,allowed in (((1027,78,1130,107),("准备就绪",)),((1051,664,1094,692),("展开","收起"))):
            label,confidence=self.text(small,box)
            if confidence<.80 or norm(label) not in allowed:
                raise ValueError("备战画面不稳定，未使用指令")
        if not skill_lit(small):
            raise ValueError("未确认指令可用，未点击。悬赏或动画结束后请重新 scan")
        return header

    def detail_name(self, frame):
        small = normalized(frame)
        if np.mean(small[335:338,10:275,0]>180)<.75:
            raise ValueError("未看到干员详情面板")
        text,score = self.text(frame,(11,214,161,241))
        if score < .88 or norm(text) not in OPERATORS:
            raise ValueError("详情姓名无法核实，未学习模板")
        return OPERATORS[norm(text)]

    def learn(self, view, detail, group, at):
        name = self.detail_name(detail)
        small = normalized(view)
        key = "pos" if group=="board" else "slot"
        targets = [(x,y) for x,y,where,item in markers(small,self.profile.get("map"))
                   if group==where and item[key]==at]
        if len(targets)!=1:
            raise ValueError("当前格子未定位到唯一角标")
        hdr = self.header(view)
        if not hdr["round"] or not hdr["actualDifficulty"] or hdr != self.header(detail):
            raise ValueError("干员详情与备战截图不属于同一回合或状态")
        self.gallery.learn(name,cut_sprite(small,*targets[0],group))
        return name

    def header(self, im):
        label,score = self.text(im,(85,15,182,39))
        match = re.search(r"规程等级\s*(\d{1,2})(?!\d)",label)
        value = int(match[1]) if match and score>.75 else None
        difficulty = value if planner.personal_difficulty(value) else None
        token,confidence = self.text(im,(448,16,476,39))
        current = numeric((token,confidence),1,15)
        life_box = (701,16,727,38)
        # 隐秘核心的“回合??”横幅更宽。仅在独立标题也吻合时改用右侧生命栏。
        if difficulty and confidence>=.85 and token.strip().replace("？","?")=="??":
            title,quality = self.text(im,(412,11,487,41))
            if quality>=.85 and re.fullmatch(r"回合\s*[?？]{2}",title.strip()):
                current = 15
                life_box = (724,16,749,38)
        return {"actualDifficulty":difficulty,"round":current,
                "life":numeric(self.text(im,life_box),0,99)}

    def read_preview(self, im):
        """W 面板列出即将开战的敌人，名称不含数量。"""
        normalized(im)
        hdr = self.header(im)
        if not hdr["round"] or not hdr["actualDifficulty"]:
            raise ValueError("预览页缺少回合或难度")
        label,score = self.text(im,(701,62,759,90))
        if "敌人" not in label or score < .75:
            raise ValueError("请提供 W 打开的敌人预览页")
        seen = []
        unresolved = []
        for k in range(7):
            y = 96+k*93
            # 头像右侧的名称背景为深色。列表下方的地图不能送入文字识别。
            if k>0 and np.median(crop(im,755,y-4,999,y+32))>85:
                break
            raw,conf = self.text(im,(752,y,1000,y+26))
            if not raw.strip():
                break
            enemy = ENEMIES.get(norm(raw))
            if enemy and conf>=.78:
                seen.append(enemy)
            else:
                unresolved.append(raw)
        if not seen:
            raise ValueError("未能确认预览敌人")
        return dict(hdr,seen=seen,unresolved=unresolved)

    def level_shop(self,im,small,out):
        # 最左侧升级卡的 LEVEL 黑色标题比明亮的干员立绘可靠。展开动画可能有水平位移。
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        centers = (430,299,168)
        cx = next((x for x in reversed(centers) if np.mean(gray[603:629,x-15:x+15]>130)>=.43),None)
        if cx is None:
            out["issues"].append("未定位升级栏，展开商店并等待动画结束")
            return
        cols=np.nonzero(np.sum(gray[590:598,cx-26:cx+30]<70,axis=0)>4)[0]
        x=cx
        if 20<=len(cols)<=36 and 28<=cols[-1]-cols[0]<=36:
            x=cx+round((int(cols[0])+int(cols[-1]))/2-26)
        bars=np.sum(gray[605:620,x-18:x+18]<116,axis=0)>6
        spans=[(m.start(),m.end()) for m in re.finditer("1{3,8}","".join("1" if b else "0" for b in bars))]
        width=spans[-1][1]-spans[0][0] if spans else 0
        level=None
        if cx==430 and len(spans)==1 and width<=7:
            level=1
        elif cx==299 and len(spans) in (2,3) and 5*len(spans)<=width<=8*len(spans):
            level=len(spans)
        else:
            reading=self.text(im,(x-18,600,x+19,630))
            label,conf=reading
            if conf>=.60:
                level={"I":1,"II":2,"III":3,"IV":4,"V":5,"VI":6}.get(norm(label).upper()) or numeric(reading,1,6,min_score=.60)
            if level in (4,6) and len(spans)==3:
                # IV 和 VI 的竖线在相反方，置信不足或冲突时留空复核。
                left,right=spans[0][0],36-spans[-1][1]
                if (level==4 and left>right+1) or (level==6 and right>left+1):
                    level=None
        if not level:
            out["issues"].append("调度等级待核对")
            return
        rule = planner.DB["staticRules"]["shop"][planner.SOLO][level-1]
        total = rule["charChessCount"] + rule["itemCount"]
        if total!=4+centers.index(cx):
            out["issues"].append("等级和商店槽数不符")
            return
        out["level"] = level
        store = []
        for i in range(total):
            x = cx+76+131*i
            # 空槽为深色。买不起的灰色卡片仍须读取。
            if np.median(gray[676:695,x:x+87])<65:
                store.append(dict(slot=i+1,kind="empty"))
                continue
            raw,score = self.text(im,(x,673,x+91,697))
            kind = "equipment" if i<rule["itemCount"] else "operator"
            lookup = EQUIPMENT if kind=="equipment" else OPERATORS
            name = lookup.get(norm(raw)) if score>=.73 else None
            if not name:
                # 低分或未匹配时仅复读该格，识别冲突不猜。青枳在 PC 小字下易误作“青积”。
                other,confidence=self.text(im,(x-7,671,x+96,699))
                if norm(raw)==norm(other) and confidence>=.80:
                    name=lookup.get(norm(other))
                    if not name and kind=="operator" and norm(other)=="青积" and score>=.80:
                        name=lookup.get("青枳")
                    if name:
                        score=confidence
            item = dict(slot=i+1,kind=kind,name=name,score=score)
            if not name:
                item["raw"] = raw
                out["issues"].append(f"商店第 {i+1} 格未确认")
            store.append(item)
        out["store"] = store

    def scan(self, frame, preview=None, *, shop_only=False):
        small = normalized(frame)
        decision=self.decision_overlay(small)
        if decision:
            return dict(screen=decision,protocolSkill="blocked",actualDifficulty=None,
                        round=None,life=None,level=None,coins=None,board=None,bench=None,store=None,
                        issues=["悬赏或决策未结束，结束后重新 scan 核对指令与资金"],previews=[])
        out = dict(self.header(frame), level=None, coins=None, board=None, bench=None, store=None,
                   issues=[], previews=[])
        if skill_lit(small) and out["round"] and out["actualDifficulty"]:
            out["protocolSkill"]="lit"
        if not out["round"] or out["life"] is None or not planner.personal_difficulty(out["actualDifficulty"]):
            out["issues"].append("当前无法确认个人规程等级、回合或生命")
            return out
        if np.mean(small[335:338,10:275,0]>180)>.75:
            value=self.coin_detail(frame)
            if value:
                out.update(screen="coinDetail",coinValue=value,
                           coins=numeric(self.text(frame,(1074,553,1108,577))))
                return out
        if preview is not None:
            if all(preview.get(k)==out[k] for k in ("actualDifficulty","round","life")):
                out["previews"].append(preview)
                if preview.get("unresolved"): out["issues"].append("预览中有未确认的名称")
            else:
                out["issues"].append("预览的难度、回合或生命不符，忽略旧预览")
        remain,score = self.text(frame,(1013,441,1149,466))
        m = re.search(r"剩余可放置角色\D*([0-8])$",remain)
        if not m or score < .70:
            # 兑换后仍处于收店画面。仅回读现金，不能当成可自动买牌的商店。
            if np.mean(small[335:338,10:275,0]>180)<=.75:
                tab,conf=self.text(frame,(1051,664,1094,692))
                if conf>=.9 and norm(tab)=="展开":
                    ready,conf=self.text(frame,(1027,78,1130,107))
                    if conf>=.85 and norm(ready)=="准备就绪":
                        out.update(screen="shopClosed",coins=numeric(self.text(frame,(1074,553,1108,577))))
                        if out["coins"] is None:
                            out["issues"].append("费用未确认")
                        return out
            if np.median(small[95:171,750:987])<65:
                try:
                    out["previews"] = [self.read_preview(frame)]
                    out["screen"] = "preview"
                    return out
                except ValueError:
                    pass
            if np.mean(small[621:658,1057:1090].min(axis=2)>170)>.1:
                dp = numeric(self.text(frame,(1093,618,1145,661)))
                if dp is not None:
                    out.update(screen="battle",deploymentPoints=dp)
                    return out
            out["issues"].append("需要展开商店的稳定备战画面")
            return out
        out["screen"] = "shop"
        out["remaining"] = int(m[1])
        out["coins"] = numeric(self.text(frame,(1074,553,1108,577)))
        if out["coins"] is None:
            out["issues"].append("费用未确认")
        self.level_shop(frame,small,out)
        if out.get("store"):
            out["coinSlots"]=coin_slots(small)
        if shop_only:
            out["shopOnly"]=True
            return out
        out["board"],out["bench"] = [],[]
        for x,y,where,item in markers(small,self.profile.get("map")):
            name,score = self.gallery.recognize(cut_sprite(small,x,y,where))
            item.update(name=name,score=score,marker=[x,y])
            if not name:
                out["issues"].append(f"{where} {item.get('pos',item.get('slot'))} 需要详情校准")
            out[where].append(item)
        if len(out["board"])+out["remaining"]!=planner.DB["staticRules"]["maxBoard"]:
            out["issues"].append("上场人数与剩余部署位不符，停止阵容推演")
            out["boardDetected"] = out["board"]
            out["board"] = None
        return out
