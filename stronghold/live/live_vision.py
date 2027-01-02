"""PC 客户端 16:10 展开商店视角。OCR 读取文字，独立提取单位阶级角标和格子。"""
from pathlib import Path
import re
import unicodedata

from stronghold.live._cv import cv2
import numpy as np

from stronghold.core.board import Board, OPS, TILES, planner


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


def life_value(im, box, reading):
    """单个 1 与 11 容易被 OCR 混读。只纠正居中的单窄笔画，分离双笔画不能猜。"""
    value = numeric(reading, 0, 99)
    if im is None or value not in (1, 11, None):
        return value
    raw = unicodedata.normalize("NFKC", reading[0]).strip()
    if raw not in ("1", "11") or reading[1] < .55:
        return value
    digits = crop(im, *box)
    if not digits.size:
        return value
    glyph = cv2.resize(digits, (26, 22), interpolation=cv2.INTER_AREA)
    mask = glyph.min(axis=2) > 138
    cols = np.flatnonzero(mask.sum(axis=0) >= 2)
    if (2 <= len(cols) <= 5 and cols[-1]-cols[0] < 5 and 10 <= cols[0] <= 13
            and cols[-1] <= 16 and 9 <= mask.any(axis=1).sum() <= 18):
        return 1
    if value == 1 and len(cols) and cols[-1]-cols[0] >= 8:
        return None
    return value


def shop_tab(vision, small, label):
    """光标盖住“开”时，用首字和收店专属的余位计数交叉确认。"""
    tab=norm(label)
    if tab in ("展开","收起"):
        return tab
    if ((tab and not tab.startswith("展")) or np.ptp(small[667:689,1050:1070])<90
            or np.mean(small[335:338,10:275,0]>180)>.75 or vision.decision_overlay(small)):
        return ""
    first,conf=vision.text(small,(1050,667,1070,689))
    if norm(first)!="展" or conf<.95:
        return ""
    closed,conf=vision.text(small,(1013,500,1149,529))
    if conf<.90 or not re.fullmatch(r"剩余可放置角色\D*[0-8]",closed):
        return ""
    opened,_=vision.text(small,(1013,441,1149,466))
    ready,conf=vision.text(small,(1027,78,1130,107))
    if "可放置" not in opened and norm(ready)=="准备就绪" and conf>=.90:
        return "展开"
    return ""


def shop_operator_alias(raw, score, other, confidence):
    """商店省略职业后缀时，仅在双读一致且规则库只有这一形态时补全。"""
    if (norm(raw)==norm(other)=="阿米娅" and min(score,confidence)>=.90
            and [n for n in OPS if n.startswith("阿米娅")]==["阿米娅（医疗）"]):
        return "阿米娅（医疗）"


def marker_layout(profile):
    key=profile.get("map")
    if key in TILES and (profile.get("opened") or profile.get("closed")):
        return Board(key,profile.get("closed",()),profile.get("opened",()))
    return key


def locate(mx, my, layout, shifted=False):
    """阶级角标中心 → 站位。高台的模型与角标一同向上偏移。"""
    if abs(my-410)<8:
        offset=mx-135-(38 if shifted else 0)
        slot = round(offset/76.25)+1
        if 1 <= slot <= 10 and abs(offset-(slot-1)*76.25)<9:
            return "bench", {"slot":slot}
    options = []
    board = layout if isinstance(layout,Board) else None
    grid = TILES.get(layout,"").split() if board is None else None
    for y in range(1,5):
        for x in range(1,8):
            block = board.grid[x,y] if board else (grid[4-y][x-1] if grid else ".")
            if block in "#_X": continue
            tag_x = 553 + (x-(3 if shifted else 3.5))*(70 - (y-1)*2.35)
            tag_y = (292,234,180,130)[y-1] - (16 if block=="^" else 0)
            dx = mx - tag_x
            dy = my - tag_y
            if not grid and board is None:  # 地图未标定时也允许高台角标。
                dy = min((dy,dy+16),key=abs)
            if abs(dx) < 9 and abs(dy) < 9:
                options.append((dx*dx+dy*dy,x,y))
    if options:
        _,x,y = min(options)
        return "board", {"pos":[x,y]}
    return None,None


def markers(small, layout):
    gray = cv2.cvtColor(small,cv2.COLOR_BGR2GRAY)
    found = []
    # 角标深色方底，中心有浅色阶级。遍历不同阈值，兼容浅色和深色地面。
    for threshold in (71,57,87,48):
        mask = (gray[91:429,113:890]<threshold).astype(np.uint8)
        for x,y,w,h,area in cv2.connectedComponentsWithStats(mask)[2][1:].tolist():
            if not (16<=w<=22 and 16<=h<=22 and .50<area/(w*h)<.98):
                continue
            mx,my = round(113+x+w/2), round(91+y+h/2)
            if threshold==48 and my>=123:
                continue  # 顶行高台角标与上方 HUD 深色背景相连，仅在该行尝试更暗的方框
            if any(abs(mx-i)<9 and abs(my-j)<9 for i,j in found):
                continue
            tile = gray[my-7:my+7,mx-7:mx+7]
            # III、IV 等亮色字形占比大，只检查字形外沿的底色。
            border = np.concatenate((tile[:,0],tile[:,-1],tile[0],tile[-1]))
            if border.mean()>80 or np.count_nonzero(tile[2:-2,3:-3]>92)<8:
                continue
            found.append((mx,my))
    # 首领开店时镜头可能右移半格，战场透视与整备区位移不同。
    # 用整个画面的角标共同选视角，避免逐个角标混用两套坐标。
    def project(shifted):
        result = []
        for mx,my in found:
            group, item = locate(mx,my,layout,shifted)
            if group:
                result.append((mx,my,group,item))
        return result
    normal,shifted = project(False),project(True)
    return sorted(shifted if len(shifted)>len(normal) else normal)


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

    def coins(self, frame, small=None):
        """原生分辨率的金额边框可能被读成 0，导致 1 金被读成 10 金。"""
        value=numeric(self.text(frame,(1074,553,1108,577)))
        if value not in (None,1,10) and not 11<=value<=19:
            return value
        if small is None:
            small=normalized(frame)
        # 去掉金色外框后检查数字宽度。图形证据仅做否决，不单独推断余额。
        gray=cv2.cvtColor(small[556:573,1074:1103],cv2.COLOR_BGR2GRAY)
        ink=np.flatnonzero((gray>110).sum(axis=0)>=2)
        width=int(np.ptp(ink))+1 if len(ink) else 0
        # 例如窄字 1 靠近外框时也会读作 12。两位数的正常字宽走原分支。
        if value is not None and 11<=value<=19 and width>6:
            return value
        if not (4<=width<=6 or 15<=width<=19):
            return None
        a,b=(numeric(self.text(small,box),min_score=.90)
             for box in ((1074,554,1105,576),(1073,555,1103,575)))
        if a==b and ((a==1 and 4<=width<=6) or (a==10 and 15<=width<=19)):
            return a
        return None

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
        # 有余款时“准备”只会弹窗。先用暗底和红色按钮筛选，正常扫描不增加 OCR。
        if (small[240:278,400:743].shape==(38,343,3)
                and np.mean(small[240:278,400:743])<48
                and np.mean(small[438:480,620:760,2])>100):
            label,score=self.text(small,(511,288,643,320))
            if score>=.90 and "确认准备吗" in norm(label):
                warning,score=self.text(small,(425,319,730,352))
                if score>=.90 and "剩余资金将在离开休整期时清空" in norm(warning):
                    return "unspent"
        title=(145,22,280,64)
        for color_box,box,keyword,screen in (
            (title,title,"悬赏决策","bounty"),
            (title,title,"战术决策","decision"),
            (title,title,"机密商店","secretShop"),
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
                if box[0]==1051 and shop_tab(self,small,label if confidence>=.80 else "")=="展开":
                    continue
                raise ValueError("备战画面不稳定，未使用指令")
        if not skill_lit(small):
            raise ValueError("未确认指令可用，未点击。悬赏或动画结束后请重新 scan")
        return header

    def detail_name(self, frame):
        small = normalized(frame)
        if np.mean(small[335:338,10:275,0]>180)<.75:
            raise ValueError("未看到干员详情面板")
        text,score = self.text(frame,(11,214,161,241))
        # 短名字右侧的立绘会拉低整行置信度。只允许原结果和两个短框完全一致。
        key=norm(text)
        if key=="青积" and score>=.86 and key not in OPERATORS:
            # 冰面地图的详情页会把青枳读成青积。两种短框和两枚原生盟约都要命中。
            bonds=("坚守","迅捷")
            if ([n for n,u in OPS.items() if tuple(u.get("bonds",()))==bonds]==["青枳"]
                    and all(norm(t)==name and c>=minimum
                            for name,minimum,box in (
                                ("青枳",.89,(8,212,60,244)), ("青枳",.84,(6,210,63,243)),
                                ("坚守",.94,(161,303,222,327)), ("迅捷",.94,(218,303,276,327)))
                            for t,c in (self.text(frame,box),))):
                return "青枳"
        if key in ("锏","铜") and score>=.50 and (key=="锏" or key not in OPERATORS):
            # 全行常把单字「锏」读成「铜」。短框与三个独有盟约都一致才能消歧。
            short=[self.text(frame,b) for b in ((9,216,36,239),(6,210,43,243),(6,211,45,242))]
            bonds=("卡西米尔","谢拉格","莱塔尼亚")
            if (sum(norm(t)=="锏" and c>=.90 for t,c in short)>=2
                    and [n for n,u in OPS.items() if tuple(u.get("bonds",()))==bonds]==["锏"]):
                for expected,box in zip(bonds,((152,304,219,327),(214,302,273,327),(268,300,350,328))):
                    t,c=self.text(frame,box)
                    if c<.94 or norm(t)!=expected:
                        break
                else:
                    return "锏"
        if .60<=score<.88 and key in OPERATORS and 2<=len(key)<=3:
            # 两字姓名右侧约 56px 后就是立绘。先看足宽文字，避免把更长的姓名截成前缀。
            boxes=(((8,212,60,244),(9,216,56,239)) if len(key)==2
                   else ((7,213,76,241),(9,212,95,244)))
            for box in boxes:
                other,confidence=self.text(frame,box)
                if confidence<.95 or norm(other)!=key:
                    break
            else:
                return OPERATORS[key]
        # 全行可能带进立绘。两种足宽框须一致，别把前缀认成另一名干员。
        if key=="阿米娅" or (score<.88 and (not key or key in OPERATORS or key.startswith("空"))):
            a,ca=self.text(small,(7,211,124,244))
            b,cb=self.text(small,(7,211,150,244))
            match=norm(a)
            if min(ca,cb)>=.96 and match==norm(b):
                if match=="阿米娅":
                    alias=shop_operator_alias(text,score,a,ca)
                    if alias:
                        return alias
                if (match in OPERATORS and 2<=len(match)<=4 and (not key or key==match)
                        and not any(k!=match and k.startswith(match) for k in OPERATORS)):
                    return OPERATORS[match]
            # 长框均受立绘干扰时，只对库内唯一的原生双盟约组合补读。
            # 有其他合法姓名或高置信矛盾时一律不替换，不向函数传入预期人名。
            if (key not in OPERATORS and (not key or score<.88)
                    and not any(norm(t) in OPERATORS and norm(t)!="空弦" for t in (a,b))
                    and [n for n,u in OPS.items() if tuple(u.get("bonds",()))==("精准","远见")]==["空弦"]
                    and all(norm(t)==label and c>=.96 for label,box in (
                        ("空弦",(7,211,60,244)),("空弦",(7,211,79,244)),
                        ("精准",(160,301,220,328)),("远见",(211,301,275,328)))
                        for t,c in (self.text(small,box),))):
                return "空弦"
        if score < .88 or norm(text) not in OPERATORS:
            raise ValueError("详情姓名无法核实，未学习模板")
        return OPERATORS[norm(text)]

    def learn(self, view, detail, group, at):
        name = self.detail_name(detail)
        small = normalized(view)
        key = "pos" if group=="board" else "slot"
        targets = [(x,y) for x,y,where,item in markers(small,marker_layout(self.profile))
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
                "life":life_value(im,life_box,self.text(im,life_box))}

    def preview_offset(self, im):
        label,score = self.text(im,(701,62,759,90))
        if norm(label)=="敌人" and score>=.85:
            return 0
        if norm(label)=="领袖" and score>=.94 and self.header(im)["round"] in (14,15):
            return 0
        if norm(label)=="悬赏" and score>=.9:
            # 悬赏另占一栏，敌人标题的高度取决于上方说明行数。
            for shift in (174,154,134,194,114,94,214,234,254,274):
                label,score=self.text(im,(701,62+shift,759,90+shift))
                if norm(label)=="敌人" and score>=.93:
                    return shift
        raise ValueError("请提供 W 打开的敌人预览页")

    def read_preview(self, im):
        """W 面板列出即将开战的敌人，名称不含数量。"""
        normalized(im)
        hdr = self.header(im)
        if not hdr["round"] or not hdr["actualDifficulty"]:
            raise ValueError("预览页缺少回合或难度")
        shift=self.preview_offset(im)
        if not shift and hdr["round"] in (14,15):
            label,score=self.text(im,(701,62,759,90))
            if norm(label)=="领袖" and score>=.94:
                # 领袖只读最上面一条。下方整段是技能说明，不能当作普通怪名。
                choices=[self.text(im,b) for b in ((752,96,1000,122),(748,92,917,125))]
                names=[ENEMIES.get(norm(t)) for t,c in choices if c>=.90]
                if len(names)==2 and names[0] and names[0]==names[1]:
                    try:
                        code=planner.BOSS_BY_KEY.get(planner.resolve(names[0],hdr["round"]))
                    except ValueError:
                        code=None
                    if code and planner.BOSS[code]["round"]==hdr["round"]:
                        return dict(hdr,seen=names[:1],unresolved=[])
                raise ValueError("领袖姓名或所属回合未核实")
        seen = []
        unresolved = []
        for k in range(7):
            y = 96+shift+k*93
            if y+32>709:
                break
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
        # 第一次点击只会预览下一等级。按钮变蓝再读文字，避免每次扫店多做 OCR。
        b,g,r=cv2.split(small[659:678,cx-34:cx+34].astype(np.int16))
        maxed=False
        if np.mean((b-g>20)&(b-r>20))>.55:
            label,conf=self.text(im,(cx-39,655,cx+39,684))
            if conf>=.85 and norm(label)=="确认升级":
                out["screen"]="upgradePending"
                out["upgradeX"]=cx
                out["issues"].append("等待确认升级，未核实扣款前不能买牌")
                # 继续读旧等级和原店。只有专用升级指令允许在预览页确认。
            elif cx==168 and conf>=.90 and norm(label)=="已满级":
                # 六本仍是蓝色按钮。必须再核实 VI 和六格布局，不能把满级字样
                # 当成一次升本回执，尤其不能在预览页把五本误改成六本。
                maxed=True
            elif conf<.85 or norm(label)!="升级":
                out["issues"].append("升级按钮处于过渡状态，待文字恢复后核对")
                return
        cols=np.nonzero(np.sum(gray[590:598,cx-26:cx+30]<70,axis=0)>4)[0]
        x=cx
        if 20<=len(cols)<=36 and 28<=cols[-1]-cols[0]<=36:
            x=cx+round((int(cols[0])+int(cols[-1]))/2-26)
        bars=np.sum(gray[605:620,x-18:x+18]<116,axis=0)>6
        spans=[(m.start(),m.end()) for m in re.finditer("1{3,8}","".join("1" if b else "0" for b in bars))]
        width=spans[-1][1]-spans[0][0] if spans else 0
        level=None
        pending = out.get("screen") == "upgradePending"
        if cx==430 and pending and len(spans)==2 and 10<=width<=16 and spans[0][1]<spans[1][0]:
            # 一本预览显示 II，店面仍有四格。纯 OCR 容易把两根竖线读成空白。
            level=2
        elif cx==430 and not pending and len(spans)==1 and width<=7:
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
        if maxed and (level!=6 or pending or conf<.85):
            out["issues"].append("已满级与 VI 等级标识未同时确认")
            return
        if out.get("screen")=="upgradePending" and level:
            # 紫色预览卡的罗马数字已经是下一等级，店内槽数仍按旧等级。
            out["upgradeTo"]=level
            level-=1
        if not level:
            out["issues"].append("调度等级待核对")
            return
        rule = planner.DB["staticRules"]["shop"][planner.SOLO][level-1]
        total = rule["charChessCount"] + rule["itemCount"]
        if total!=4+centers.index(cx):
            out["issues"].append("等级和商店槽数不符")
            return
        out["level"] = level
        if maxed:
            out["maxLevel"]=True
        store = []
        for i in range(total):
            x = cx+76+131*i
            # 空槽为深色。买不起的灰色卡片仍须读取。
            if np.median(gray[676:695,x:x+87])<65:
                store.append(dict(slot=i+1,kind="empty"))
                continue
            raw,score = self.text(im,(x,673,x+91,697))
            kind = "equipment" if i<rule["itemCount"] else "operator"
            # 升二、升四扩容后旧店仍右对齐，最左侧新增一格空位。保留物理槽号，
            # 不能将已经买掉装备后露出的普通第二格干员误判为装备。
            if (i==1 and total in (5,6) and store[0]["kind"]=="empty" and score>=.80
                    and norm(raw) in EQUIPMENT and norm(raw) not in OPERATORS):
                kind="equipment"
            lookup = EQUIPMENT if kind=="equipment" else OPERATORS
            name = lookup.get(norm(raw)) if score>=.73 else None
            if not name:
                # 低分或未匹配时仅复读该格，识别冲突不猜。青枳在 PC 小字下易误作“青积”。
                other,confidence=self.text(im,(x-7,671,x+96,699))
                if norm(raw)==norm(other) and confidence>=.80:
                    name=lookup.get(norm(other))
                    if not name and kind=="operator" and norm(other)=="青积" and score>=.80:
                        name=lookup.get("青枳")
                    if not name and kind=="operator":
                        name=shop_operator_alias(raw,score,other,confidence)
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
            reason={"unspent":"离开休整期将清空余款，请复核后处理确认框",
                    "secretShop":"机密商店待选，选完装备后等待商店稳定"}.get(
                        decision,"悬赏或决策未结束，结束后重新 scan 核对指令与资金")
            return dict(screen=decision,protocolSkill="blocked",actualDifficulty=None,
                        round=None,life=None,level=None,coins=None,board=None,bench=None,store=None,
                        issues=[reason],previews=[])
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
                           coins=self.coins(frame,small))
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
                if shop_tab(self,small,tab if conf>=.9 else "")=="展开":
                    ready,conf=self.text(frame,(1027,78,1130,107))
                    if conf>=.85 and norm(ready)=="准备就绪":
                        out.update(screen="shopClosed",coins=self.coins(frame,small))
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
        out["coins"] = self.coins(frame,small)
        if out["coins"] is None:
            out["issues"].append("费用未确认")
        elif out["coins"] in (1,10):
            # coins() 对这两个值已检查字宽和两次独立裁区。保留证据供跨帧纠错。
            out["amountChecked"]=True
        self.level_shop(frame,small,out)
        if out.get("store"):
            out["coinSlots"]=coin_slots(small)
        if shop_only:
            out["shopOnly"]=True
            return out
        out["board"],out["bench"] = [],[]
        for x,y,where,item in markers(small,marker_layout(self.profile)):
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
