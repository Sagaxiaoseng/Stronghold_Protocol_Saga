"""收起商店的 16:10 备战视角。一次只执行一条实名指令，任何不确定都停止。"""
import time
import re
from dataclasses import dataclass
import numpy as np

from stronghold.core.board import Board, DIRECTIONS, OPS
from stronghold.live import maa_session as maa
from stronghold.live._cv import cv2
from stronghold.live.live_vision import normalized, OPERATORS, EQUIPMENT, norm, Vision, shop_tab


class UnclearLanding(ValueError):
    """动作返回成功，角标、稳定性或朝向暂时未能确认。只允许复读，不能据此重拖。"""


def read_label(reader, img, box, threshold=.90):
    left,top,right,bottom=box
    patch=cv2.resize(img[top:bottom,left:right],None,fx=2,fy=2)
    text,score=reader.line(patch)
    return norm(text) if score>=threshold else ""


def label_id(text, table):
    key=table.get(norm(text))
    if key is None:
        raise ValueError("未确认名称 "+text)
    return key


def gear_modal(reader,img):
    """直接读弹窗的持有者、新物品、两件旧物品和两枚按钮。"""
    def read(*box):
        return read_label(reader,img,box)
    if any(read(x,533,x+116,565)!="销毁并替换" for x in (764,980)):
        raise ValueError("没有核实两个销毁并替换按钮")
    name=label_id(read(783,207,928,231),OPERATORS)
    new=label_id(read(10,213,158,240),EQUIPMENT)
    slots=tuple(label_id(read(x,317,x+120,346),EQUIPMENT) for x in (788,1001))
    return name,new,slots


def replace_point(dialog,name,new,old):
    owner,item,slots=dialog
    if owner!=name or item!=new or slots.count(old)!=1 or new in slots:
        raise ValueError("替换弹窗目标、新旧装备不符或旧装备重名，未销毁")
    return ((810,550),(1026,550))[slots.index(old)]


def slot(text):
    if text.startswith("b") and text[1:].isdigit() and 1<=int(text[1:])<=10:
        return int(text[1:])
    if len(text)==2 and text[0] in "1234567" and text[1] in "1234":
        return (int(text[0]),int(text[1]))
    raise ValueError("场上用两位 xy，整备区用 b1 到 b10")


def center(board,pos):
    if isinstance(pos,int):
        return 112+93*(pos-1),574
    x,y=pos
    return (round(576+(x-3)*(83-2.9*(y-1))),
            (417,345,278,214)[y-1]-17*(board.grid[pos]=="^"))


def marker(img,board,pos):
    cx,cy=center(board,pos)
    bench=isinstance(pos,int)
    x,y=(cx-27,cy-48) if bench else (cx-24,cy-43)
    hx,hy=x-22,y-20
    gray=cv2.cvtColor(img[hy:y+21,hx:x+23],cv2.COLOR_BGR2GRAY)
    found=[]
    for threshold in (52,67,81,97):
        stats=cv2.connectedComponentsWithStats((gray<threshold).astype(np.uint8))[2]
        for left,top,w,h,area in stats[1:]:
            if not (16<=w<=25 and 16<=h<=25 and .50<area/(w*h)<.98):
                continue
            mx=round(hx+left+w/2)
            my=round(hy+top+h/2)
            inner=img[my-6:my+6,mx-5:mx+5]
            if abs(mx-x)>7 or abs(my-y)>7 or np.count_nonzero(inner.max(axis=2)>105)<5:
                continue
            found.append(((mx-x)**2+(my-y)**2,mx,my))
    if not found:
        return None
    _,mx,my=min(found)
    return (mx+27,my+48) if bench else (mx+24,my+43)


def gear_drop_point(pos, point):
    """以 1152×720 角标定位点为基准，放在脚边。高台高度已在 marker 中修正。"""
    x,y=point
    return x,y+(21 if isinstance(pos,int) else 27)


def drop_point(board,pos):
    """收店拖放用格心。center 是角色点选位置，比脚下高约 27 像素。"""
    x,y=center(board,pos)
    return (x,y) if isinstance(pos,int) else (x,y+27)


def align_gear_drag(pilot, frame, values):
    """收店时的装备栏拖动吸附脚下。其他界面的通用手势保持原样。"""
    x,y,dx,dy=values[:4]
    # 商店展开时，在整备区向上拖动不会出售干员。拦截整批，避免随后按虚增的钱买牌。
    if 120<=x<=910 and 440<=y<=480 and dy<390 and abs(dx-x)<45:
        img=normalized(frame)
        if (read_label(pilot.reader,img,(1051,664,1094,692))=="收起" and
                read_label(pilot.reader,img,(1027,78,1130,107))=="准备就绪"):
            raise ValueError("商店仍展开，不能上拖出售。请收店后用 sellplan 回合数 uid 核实出售")
    if abs(y-493)>21 or not any(abs(x-(489+90*i))<=26 for i in range(5)):
        return values
    if not (160<=dy<=458 or 546<=dy<=618):
        return values
    img=normalized(frame)
    tab=shop_tab(Vision(pilot.reader),img,read_label(pilot.reader,img,(1051,664,1094,692)))
    if tab=="收起":
        return values
    if (in_detail(img) or tab!="展开"
            or read_label(pilot.reader,img,(1027,78,1130,107))!="准备就绪"):
        raise ValueError("疑似装备拖动但未确认收店备战，已停止。请退出详情并等待画面稳定")
    layout=pilot.map_profile.get("map")
    if not layout:
        raise ValueError("穿装备前先用 map 确认地图，或使用 equip 指定干员")
    board=Board(layout,pilot.map_profile.get("closed",()),pilot.map_profile.get("opened",()))
    positions=range(1,11) if dy>=546 else board.grid
    candidates=[]
    for pos in positions:
        cx,cy=center(board,pos)
        if abs(dx-cx)>40 or not -26<=dy-cy<=49:
            continue
        pt=marker(img,board,pos)
        if pt and abs(dx-pt[0])<=32 and -18<=dy-pt[1]<=41:
            candidates.append(gear_drop_point(pos,pt))
    if len(candidates)!=1:
        raise ValueError("装备落点未匹配到唯一干员，停止拖动。请用 equip 核对格子和姓名")
    return [x,y,*candidates[0],*values[4:]]


def detail(reader,img):
    name=Vision(reader).detail_name(img)
    gear=[]
    # 无独立特质行时两件装备上移一行。先看左右两条白框，不能只读到靠下的一件。
    l,r=(np.mean(img[402:449,x:x+2].min(axis=2)>150) for x in (22,73))
    rows=((489,(81,484,222,505)),(576,(81,571,227,594)))
    if l>.70 and r>.38:
        if np.mean(img[578:625,22:24].min(axis=2)>150)>.35:
            raise ValueError("装备栏位置不唯一，停止穿戴")
        rows=((399,(81,395,222,416)),(486,(81,481,227,503)))
    elif max(l,r)>.35:
        raise ValueError("上方装备图标边框不完整，停止穿戴")
    elif OPS[name].get("estimated") and all(
            read_label(reader,img,box)==title for title,box in (
                ("技能",(35,359,82,379)),("特性",(153,359,199,379)),("天赋",(273,359,315,379)))):
        # 自带干员未穿装备时只有这三个等宽标签。穿上第一件后会多出“特质”页。
        # 不能把技能的多行说明当装备名，也不能在可见装备框时认作空栏。
        if any(np.mean(img[y:y+46,x:x+2].min(axis=2)>150)>.35
               for y in (491,578) for x in (22,73)):
            raise ValueError("装备图标与详情页签不符，停止穿戴")
        return name,(None,None)
    for y,box in rows:
        value=read_label(reader,img,box)
        item=EQUIPMENT.get(value)
        # 空栏是均匀底色。图标边缘或纹理与读名结果矛盾时不能按空栏处理。
        icon=img[y:y+54,21:75]
        border=np.mean(icon[:,1:3].min(axis=2)>150)
        if item is None:
            if value or border>.2 or icon.std()>12:
                raise ValueError("有装备图标或文字，未核实名称，停止穿戴")
        elif border<.4:
            raise ValueError("装备名称和栏位图标不一致，停止穿戴")
        gear.append(item)
    return name,tuple(gear)


def in_detail(img):
    return np.mean(img[335:338,10:275,0]>180)>.75


def copy_reading(reader,img):
    """空装备栏也要核实。等级双裁区一致才参与评分，不能把 LV 60 的 0 读漏。"""
    import re
    from stronghold.live.live_vision import numeric
    if not in_detail(img):
        raise ValueError("同名核验缺少干员详情")
    name,items=detail(reader,img)
    data=dict(name=name,equipment=sorted(x for x in items if x))
    left,right=(numeric(reader.line(img[y:y2,x:x2]),min_score=.95)
                for x,y,x2,y2 in ((89,242,132,269),(90,244,130,268)))
    if left is not None and right is not None:
        if left!=right:
            raise ValueError("同名干员详情等级两次读数矛盾")
        data["panelLevel"]=left
    for attr,pattern,box in (
            ("maxHp",r"([0-9]{2,6})/([0-9]{2,6})",(291,338,377,359)),
            ("atk",r"攻击([0-9]{1,5})",(9,269,84,282)),
            ("def",r"防御([0-9]{1,5})",(8,282,85,296))):
        x,y,x2,y2=box
        text,confidence=reader.line(img[y:y2,x:x2])
        match=re.fullmatch(pattern,norm(text))
        if match and confidence>=.92:
            if attr=="maxHp" and int(match[1])>int(match[2]):
                raise ValueError("详情生命读数无效")
            data[attr]=int(match[2 if attr=="maxHp" else 1])
    return data


def arrow_pixels(img,point):
    """从脚边橙色箭头复核方向。没有可靠差距时要求人工核对。"""
    x,y=point
    hsv=cv2.cvtColor(img,cv2.COLOR_BGR2HSV)
    def count(lo,hi):
        mask=cv2.inRange(hsv,lo,hi)
        scores={}
        for name,(dx,dy) in DIRECTIONS.items():
            a,b=x+dx*26,y+21-dy*22
            w,h=(9,13) if dx else (13,6)
            scores[name]=int(np.count_nonzero(mask[b-h:b+h,a-w:a+w]))
        return scores
    return count((10,155,155),(25,255,255)), count((11,170,208),(23,255,255))


def occluded_arrow(img, point):
    """仅说明四个箭头区都看不到橙色，绝不能单独用它判朝上。"""
    return all(max(row.values())<=5 for row in arrow_pixels(img,point))


def face(img,point):
    def strongest(scores,minimum):
        best,second=sorted(scores,key=scores.get,reverse=True)[:2]
        return best if scores[best]>=minimum and scores[best]>scores[second]*1.4 else None
    orange,saturated=arrow_pixels(img,point)
    wide=strongest(orange,32)
    # 衣服和流血底板也有橙色。宽阈值打平时仅用高饱和的亮箭头补判，冲突仍需复核。
    bright=strongest(saturated,40)
    if wide in ("右","左") and saturated[wide]<20:
        return None
    return None if wide and bright and wide!=bright else wide or bright


def local_blocker(name):
    """仅限核实过的脚下接敌、没有朝向联动的干员。绝不对所有阻挡位放宽判定。"""
    from stronghold.core.board import reach
    return name in {"余","镜匠","折桠"} and all(
        reach(dict(name=name,elite=elite),(0,0))=={(0,0)} for elite in (False,True))


def _striped(mask, rect, coverage, contrast):
    """用两条对角线的差分确认斜纹。单色地板、箭头或衣服不能仅凭色相通过。"""
    x1,y1,x2,y2=rect
    patch=mask[y1:y2,x1:x2]
    if patch.mean()<coverage*255:
        return False
    along=cv2.absdiff(patch[8:,:-9],patch[:-8,9:]).mean()
    across=cv2.absdiff(patch[:-8,:-9],patch[8:,9:]).mean()
    return across-along>=contrast*255


def _perspective_range(hsv, patterns, clear):
    """纵深三格的远程干员，要求远端、侧翼和至少四个格子同时吻合。"""
    ink=cv2.inRange(hsv,(12,180,166),(22,255,255))
    hit=set()
    strong=set()
    for i in range(-3,4):
        for j in range(-3,4):
            if not (i or j):
                continue
            x=576+round((87-3.8*j)*i)
            y=433-72*j+round(2.3*j*j)
            rect=(x-38,y-31,x+38,y+31)
            if _striped(ink,rect,.16,.10):
                hit.add((i,j))
                if _striped(ink,rect,.24,.27):
                    strong.add((i,j))
    if len(hit)<4 or len(strong)<2:
        return None
    matches=[f for f,(dx,dy) in DIRECTIONS.items()
             if (3*dx,3*dy) in strong and any(a*dy!=b*dx for a,b in hit)
             and all((hit|clear)<=p[f] for p in patterns)]
    return matches[0] if len(matches)==1 else None


def _partial_range(hsv, name, patterns, clear):
    """详情固定视角的局部证据。只在可见格能唯一排除其他方向时给出结果。"""
    if all(p[f]=={(0,0),delta} for p in patterns for f,delta in DIRECTIONS.items()):
        # 正前一格可能被队友遮住。要求唯一相邻格显色，且同侧同时包含亮暗两种橙色斜纹。
        # 只适用于普通和精锐射程相同的单格干员。对称、纯色和多格冲突不推断方向。
        gold=cv2.inRange(hsv,(12,105,166),(22,255,255))
        ink=cv2.inRange(hsv,(12,186,166),(22,255,255))
        if len(clear)==1:
            # 围墙和气流地面可能也呈金色。若前方一格斜纹完整，只剔除完全无纹的杂色。
            strong=[]
            for f,(i,j) in DIRECTIONS.items():
                x,y=576+87*i,433-72*j+round(2.3*j*j)
                rect=(x-40,y-33,x+40,y+33)
                if _striped(ink,rect,.12,.08):
                    strong.append(f if (i,j) in clear and _striped(ink,rect,.38,.45) else None)
            if len(strong)==1 and strong[0]:
                return strong[0]
        proof=None
        for f,(i,j) in DIRECTIONS.items():
            x,y=576+87*i,433-72*j+round(2.3*j*j)
            density=gold[y-33:y+33,x-40:x+40].mean()/255
            if density<.19:
                continue
            if density<.30 or proof or not clear<={(i,j)}:
                return None
            sides=((x-40,y-33,x-18,y+33),(x+18,y-33,x+40,y+33),
                   (x-40,y-33,x+40,y-11),(x-40,y+11,x+40,y+33))
            if not any(gold[b:d,a:c].mean()>=.72*255 and _striped(ink,(a,b,c,d),.31,.30)
                       for a,b,c,d in sides):
                return None
            proof=f
        return proof
    if name=="云迹":
        # 只有前方两格。近格常被队友遮挡，远格可见的底边是额外证据。
        mask=cv2.inRange(hsv,(8,154,145),(25,255,255))
        proofs=[]
        for f,(dx,dy) in DIRECTIONS.items():
            ray={(dx,dy),(2*dx,2*dy)}
            if not clear<=ray or not all(p[f]==ray|{(0,0)} for p in patterns):
                continue
            x=576+87*dx
            y=433-72*dy
            near=_striped(mask,(x-43,y-22,x+42,y+40),.15,.05)
            far=(2*dx,2*dy) in clear
            if f=="下" and not far:
                far=_striped(mask,(532,610,616,636),.30,.30)
            if near and far:
                proofs.append(f)
        return proofs[0] if len(proofs)==1 else None
    if name=="风絮":
        # 蓝色立绘、右下技能图标都在范围外。弧形外缘与中间十字分别采样，
        # 缺一侧时只能由另一个不共线的真实外格补足，不从缺色推断朝向。
        blue=cv2.inRange(hsv,(88,108,77),(104,255,255))
        core=set()
        outer=set()
        for i in range(-2,3):
            for j in range(-2,3):
                if (not i and not j) or abs(i)+abs(j)>3:
                    continue
                x=576+round((87-3.8*j)*i)
                y=433-72*j+round(2.3*j*j)
                rect=(x-36,y-32,x+36,y+32)
                if (i,j)==(2,-1):
                    rect=(758,520,795,558)
                if (i,j)==(1,-2):
                    rect=(625,563,644,629)
                is_outer=abs(i)+abs(j)==3
                if _striped(blue,rect,.17 if is_outer else .19,.155 if is_outer else .14):
                    (outer if is_outer else core).add((i,j))
        if len(core)>=3 and len(outer)>=2:
            matches=[f for f in DIRECTIONS if all((outer|core)<=p[f] for p in patterns)]
            return matches[0] if len(matches)==1 else None


def range_direction(img, name):
    """详情页脚下为原点。医疗看蓝色范围，伤害看橙色斜纹，避免气流地砖干扰。"""
    from stronghold.core.board import reach, role
    if img.shape[:2] != (720,1152) or name not in OPS or not in_detail(img):
        return
    # m05 褐果下方有人时，箭头被挡、气流地砖却像右箭头。只取格内，避开白边和技能按钮。
    medical=role(dict(name=name,elite=False))["profession"]=="医疗"
    hsv=cv2.cvtColor(img,cv2.COLOR_BGR2HSV)
    mask=(cv2.inRange(hsv,(88,72,128),(112,255,255)) if medical
          else cv2.inRange(hsv,(8,154,157),(25,255,255)))
    hits=set()
    clear=set()
    for i in range(-3,4):
        for j in range(-3,4):
            if not (i or j):
                continue
            x,y=576+88*i,437-71*j
            crop=mask[y-26:y+26,x-29:x+29]
            if crop.mean()<.16*255:
                continue
            if not medical:
                # 范围斜线在同一斜向的取样点接近，垂直斜向相反。纯橙方块不算。
                along=cv2.absdiff(crop[9:,:-10],crop[:-9,10:]).mean()
                across=cv2.absdiff(crop[:-9,:-10],crop[9:,10:]).mean()
                if across-along<.09*255:
                    continue
                if across-along>.35*255 and crop.mean()>.30*255:
                    clear.add((i,j))
            hits.add((i,j))
    patterns=[{f:reach(dict(name=name,elite=elite,facing=f),(0,0)) for f in DIRECTIONS}
              for elite in (False,True)]
    special=_partial_range(hsv,name,patterns,clear)
    if special:
        return special
    if not medical and len(clear)==1 and clear==hits:
        # 单格近卫必须完整显示唯一相邻格。范围不随方向变化或精锐前后不同则不采用。
        only=[f for f in DIRECTIONS if all(p[f]==hits|{(0,0)} for p in patterns)]
        return only[0] if len(only)==1 else None
    if name=="拉普兰德" and len(clear)>=3:
        # m05 上排向下时，第二格可能被队友完全挡住。只认双侧翼、前侧斜格、
        # 前一格斜纹和三格远端，普通与精锐的范围须同时支持，任何反向斜纹都要复核。
        ink=cv2.inRange(hsv,(12,180,166),(22,255,255))
        matches=[]
        for f,(dx,dy) in DIRECTIONS.items():
            sides={(dy,-dx),(-dy,dx)}
            corners={(dx+x,dy+y) for x,y in sides}
            if (not sides<=clear or not (corners & clear) or (3*dx,3*dy) not in hits
                    or not all(hits<=p[f] for p in patterns)):
                continue
            x,y=576+87*dx,433-72*dy+round(2.3*dy*dy)
            if _striped(ink,(x-38,y-31,x+38,y+31),.16,.10):
                matches.append(f)
        if len(matches)==1:
            return matches[0]
    if name=="仇白" and len(hits)>=3 and len(clear)>=2:
        # 三格纵深必须连续，另需看清至少一个侧翼。不能把被气流地砖或技能按钮
        # 遮住的中心格当成反向证据，也不能只凭落在同一条直线的几个点判断。
        ink=cv2.inRange(hsv,(12,180,166),(22,255,255))
        for f,(dx,dy) in DIRECTIONS.items():
            if ((3*dx,3*dy) not in hits or (2*dx,2*dy) not in clear
                    or not any(a*dy!=b*dx for a,b in clear)
                    or not all(hits<=p[f] for p in patterns)):
                continue
            x=576+87*dx
            y=433-72*dy+round(2.3*dy*dy)
            if _striped(ink,(x-39,y-32,x+39,y+32),.20,.125):
                return f
    if name in ("星源","异客","雪猎","卡达") and not medical:
        alt=_perspective_range(hsv,patterns,clear)
        if alt:
            return alt
    if name=="卡达" and len(hits)==5 and len(clear)>=4:
        # 气流地图的正下方可能有队友和技能按钮。须看清最远格和至少三格斜纹。
        matches=[f for f,(dx,dy) in DIRECTIONS.items()
                 if (3*dx,3*dy) in clear and all(hits<=p[f] for p in patterns)]
        return matches[0] if len(matches)==1 else None
    if len(hits)<6 or (not medical and len(clear)<2):
        return
    # 即使阶级未知，两个范围模板也必须得出同一结论。全图或对称范围自然拒绝。
    result=None
    for pattern in patterns:
        scores={f:len(hits & pattern[f]) for f in DIRECTIONS}
        best,second=sorted(scores,key=scores.get,reverse=True)[:2]
        if (scores[best]<6 or scores[best]<.8*len(hits) or scores[best]-scores[second]<3
                or (result and result!=best)):
            return
        result=best
    return result


def detail_stamp(vision, img, expected):
    """仅在已确认的对局详情内补读被立绘覆盖的难度标题，绝不覆盖明确的冲突。"""
    h=vision.header(img)
    stamp=(h["actualDifficulty"],h["round"],h["life"])
    if (not expected or stamp[0] is not None or stamp[1:]!=expected[1:]
            or not in_detail(img) or not 10<=expected[0]<=20):
        return stamp
    text,score=vision.text(img,(85,15,182,39))
    if (score<.75 or not re.fullmatch(r"规[\u4e00-\u9fff]等[\u4e00-\u9fff]"+str(expected[0]),norm(text))):
        return stamp
    for box in ((162,17,178,34),(160,14,181,38)):
        token,quality=vision.text(img,box)
        if quality<.97 or token.strip()!=str(expected[0]):
            return stamp
    return expected[0],stamp[1],stamp[2]


@dataclass
class Verified:
    pilot: object
    board: Board
    header: tuple = ()
    # 只由本次排阵的双帧身份预检填入，跨局或跨批次不复用。
    identities: dict | None = None
    groups: dict | None = None
    range_proof: tuple | None = None
    guard: object | None = None

    def frame(self):
        if self.guard:
            self.guard.gate(self.pilot)
        else:
            self.pilot.before_input()
        frame=self.pilot.reader.capture()
        return frame,normalized(frame)

    def observe(self, img, *, modal=False):
        reader=self.pilot.reader
        vision=Vision(reader)
        stamp=detail_stamp(vision,img,self.header if modal else ())
        if (not all(stamp) or (self.header and stamp!=self.header)
                or read_label(reader,img,(1027,78,1130,107))!="准备就绪"
                or shop_tab(vision,img,read_label(reader,img,(1051,664,1094,692)))!="展开"
                or (not modal and in_detail(img))):
            raise ValueError("需要收起商店的稳定备战画面。请关闭弹窗并核对回合")
        self.header=stamp

    def stable(self, *, first=None):
        """关闭详情后可传入首帧。退场动画只补读，不重复点击或拖动。"""
        for attempt in range(3):
            frame,img=first if first is not None and attempt==0 else self.frame()
            try:
                self.observe(img)
            except ValueError:
                if ((not self.guard and first is None) or attempt==2
                        or in_detail(img) or facing_prompt(img)):
                    raise
                # 淡入淡出时按钮与黑条可能少一帧。只等待原回合，不用新画面覆盖明确冲突。
                vision=Vision(self.pilot.reader)
                header=vision.header(img)
                if (not self.header or any(header.get(k) not in (None,v) for k,v in
                        zip(("actualDifficulty","round","life"),self.header)) or vision.decision_overlay(img)):
                    raise
                time.sleep(.16)
                continue
            if attempt and self.guard:
                self.guard.view(self,img)
                self.guard.events.append(dict(event="stableReread",extra=attempt))
            return frame,img

    def click(self,frame,point,delay=.62):
        if self.guard:
            self.guard.send(self,frame,list(point))
        else:
            self.pilot.before_input()
            self.pilot.click(frame,*point)
        time.sleep(delay)

    def drag(self,frame,src,dst,ms):
        if self.guard:
            self.guard.send(self,frame,[*src,*dst,ms])
        else:
            self.pilot.before_input()
            maa.swipe(frame,*src,*dst,ms,expected_session=self.pilot.sid)
        time.sleep(.55)

    def at(self,pos):
        frame,img=self.stable()
        pt=marker(img,self.board,pos)
        if not pt:
            raise UnclearLanding(f"{pos} 未找到可靠角标")
        return frame,pt

    def dismiss(self,frame):
        # R1 的 m06 详情视角下，(932,308) 可能点到阻隔工事。选用棋盘上方的留白。
        # m05 点开左侧整备槽后镜头偏移，右上会点中场上干员或气流装置。
        point = (870,665) if getattr(self.board, "key", None) == "m05" else (892,168)
        self.click(frame,point,.85)
        frame,img=self.frame()
        if in_detail(img):
            # 收起动画延后时只等画面。禁止盲点，第二下可能选中另一名干员。
            self.observe(img,modal=True)
            time.sleep(.28)
            if self.guard and getattr(self.board,"key",None)=="m05":
                return self.clear_detail(img)
            return self.stable()
        return self.stable(first=(frame,img))

    def panel_owner(self,img):
        if not in_detail(img) or facing_prompt(img):
            return None
        self.observe(img,modal=True)
        vision=Vision(self.pilot.reader)
        if vision.decision_overlay(img):
            return None
        labels=[vision.text(img,b) for b in ((11,214,161,241),(8,210,208,242))]
        if all(norm(t)=="源石流发生装置" and c>=.96 for t,c in labels):
            return "源石流发生装置"
        # 关闭陨星详情时镜头平移可能再次选中已持有的装备。只认背包里可读的名称，
        # 只允许随后点棋盘外的空白。未知面板与装备领取、销毁确认均不能继续。
        for item in self.guard.state.get("inventory",()):
            if (isinstance(item,str) and item=="变形同构体"
                    and all(norm(t)==norm(item) and c>=.98 for t,c in labels)):
                return item
        try:
            name=vision.detail_name(img)
        except ValueError:
            return None
        if name in {u["name"] for u in self.guard.state["roster"]}:
            return name
        return None

    def clear_detail(self,img):
        """气流图关详情偶尔又选中装置或干员。只对双帧确认的查看面板补一次关闭。"""
        first=self.panel_owner(img)
        frame,img=self.frame()
        if not in_detail(img):
            self.observe(img)
            return frame,img
        if not first or self.panel_owner(img)!=first:
            raise ValueError("关闭后仍有其他详情，未点击")
        self.guard.gate(self.pilot,2)
        blank={"源石流发生装置":(308,153),"变形同构体":(1034,394)}
        self.click(frame,blank.get(first,(896,128)),.75)
        self.guard.events.append(dict(event="dismissedDetail",name=first))
        return self.stable()

    def open_detail(self,pos):
        frame,point=self.at(pos)
        tap=point
        if self.guard and self.guard.slot_probe:
            slot,previous,offset=self.guard.slot_probe
            self.guard.slot_probe=None
            if pos!=slot or not near(previous,point,3):
                raise ValueError("撤回后的整备槽已变化，不再点选")
            tap=(point[0],point[1]+offset)
        self.click(frame,tap)
        # 姓名弹窗可能迟一拍。先补读，只有原位、备战视角和同一回合都未变时才补一次点选。
        for attempt in range(2):
            frame,img=self.frame()
            if in_detail(img):
                break
            self.observe(img)
            if marker(img,self.board,pos)!=point or facing_prompt(img):
                raise ValueError("打开详情时目标或选向状态变化，未补点")
            time.sleep(.27)
            frame,img=self.frame()
            if in_detail(img):
                break
            self.observe(img)
            if attempt or marker(img,self.board,pos)!=point or facing_prompt(img):
                raise ValueError("未确认目标详情，停止点选")
            self.click(frame,tap)
        return frame,img

    def read_copy(self,pos,peers):
        from stronghold.live.identity import identify
        frame,img=self.open_detail(pos)
        last=None
        previous_direction=None
        self.range_proof=None
        issue=None
        for attempt in range(4):
            if attempt:
                time.sleep(.12)
                frame,img=self.frame()
            if not in_detail(img):
                raise ValueError("同名干员详情已关闭，取消核验")
            try:
                self.observe(img,modal=True)
            except ValueError:
                # 投影晋升/打开详情动画会短暂遮住标题。只在同回合仍可解释且无弹窗时只读重采。
                vision=Vision(self.pilot.reader)
                h=vision.header(img)
                if (not self.header or attempt==3 or facing_prompt(img) or vision.decision_overlay(img)
                        or any(h.get(k) not in (None,v) for k,v in
                               zip(("actualDifficulty","round","life"),self.header))):
                    raise
                last=previous_direction=None
                continue
            try:
                value=copy_reading(self.pilot.reader,img)
                signature=identify(peers,value)
            except ValueError as exc:
                issue=str(exc)
                last=None
                previous_direction=None
                continue
            direction=(range_direction(img,value["name"]) if self.guard and not isinstance(pos,int)
                       and getattr(self.board,"key",None) in ("m05","m06") else None)
            if last is not None and last!=signature:
                raise ValueError("同名干员两帧精锐或装备发生变化，禁止调位")
            if last==signature:
                if direction and direction==previous_direction:
                    self.range_proof=(pos,value["name"],direction)
                self.dismiss(frame)
                return value
            last=signature
            previous_direction=direction
        raise ValueError(issue or "同名干员详情未能连续两次核实")

    def _swap_checks(self,src,dst):
        if not self.identities:
            return
        one,two=self.identities.pop(src,None),self.identities.pop(dst,None)
        if one is not None:
            self.identities[dst]=one
        if two is not None:
            self.identities[src]=two

    def inspect(self,pos,name,*,gear=False):
        self.range_proof=None
        if self.groups and name in self.groups:
            from stronghold.live.identity import identify,key
            peers=self.groups[name]
            unit=(self.identities or {}).get(pos)
            if not unit or unit["name"]!=name:
                raise ValueError("同名干员的定位索引不符")
            value=self.read_copy(pos,peers)
            if identify(peers,value)!=key(unit):
                raise ValueError("同名干员的精锐或装备不符，停止后续拖动")
            return tuple(value["equipment"])
        frame,img=self.open_detail(pos)
        if self.guard:
            self.observe(img,modal=True)
        retry_name=False
        confirmed=None
        attempts=5 if self.guard or gear else 3
        for attempt in range(attempts):
            try:
                if gear:
                    actual,slots=detail(self.pilot.reader,img)
                else:
                    actual,slots=Vision(self.pilot.reader).detail_name(img),()
                if actual!=name or not retry_name:
                    break
                if confirmed is not None:
                    if confirmed!=slots:
                        raise ValueError("补读时装备栏变化，停止操作")
                    break
                confirmed=slots
            except ValueError as exc:
                if attempt==attempts-1 or "详情姓名无法核实" not in str(exc):
                    raise
                retry_name=bool(self.guard or gear)
                confirmed=None
            # 淡入时保留原详情。重读只认连续两次一致，不接受一次正确覆盖一次明确冲突。
            time.sleep(.16)
            frame,img=self.frame()
            self.observe(img,modal=True)
            if not in_detail(img):
                raise ValueError("复读时干员详情已关闭，停止操作")
        else:
            raise ValueError("补读姓名仍不稳定，未继续部署")
        if actual!=name:
            raise ValueError(f"{pos} 实际为{actual}，预期{name}，中止")
        if retry_name and self.guard:
            self.guard.events.append(dict(event="detailReread", at=pos, name=name))
        if not gear and not isinstance(pos,int) and getattr(self.board,"key",None) in ("m05","m06"):
            direction=range_direction(img,name)
            if not direction and not local_blocker(name):
                # 排阵从展开动画取到第一帧时，范围着色尚不完整。只复读同一个详情。
                time.sleep(.16)
                frame,img=self.frame()
                self.observe(img,modal=True)
                if not in_detail(img) or Vision(self.pilot.reader).detail_name(img)!=name:
                    raise ValueError("补读攻击范围时详情身份改变，停止操作")
                direction=range_direction(img,name)
            if direction:
                frame,other=self.frame()
                self.observe(other,modal=True)
                if range_direction(other,name)==direction and Vision(self.pilot.reader).detail_name(other)==name:
                    self.range_proof=(pos,name,direction)
            if not self.range_proof and not local_blocker(name) and getattr(self.pilot,"records",None):
                # 每个格子仅保留最近一次失败的游戏画面，不持续缓存成功帧。
                try:
                    ok,buf=cv2.imencode(".jpg",img,[cv2.IMWRITE_JPEG_QUALITY,94])
                    if ok:
                        (self.pilot.records/f"范围复核_{pos[0]}_{pos[1]}.jpg").write_bytes(buf.tobytes())
                except OSError:
                    pass
        self.dismiss(frame)
        return slots

    def confirm(self,name,new,old,expected=None):
        last=None
        for _ in range(2):
            frame,img=self.frame()
            self.observe(img,modal=True)
            seen=gear_modal(self.pilot.reader,img)
            point=replace_point(seen,name,new,old)
            if expected and sorted(seen[2])!=sorted(expected):
                raise ValueError("弹窗与原装备不一致，未销毁")
            if last is not None and last!=seen:
                raise ValueError("替换弹窗两帧不一致，未销毁")
            last=seen
            time.sleep(.10)
        self.click(frame,point,1.25)
        self.stable()
        return seen[2]

    def equip(self,index,dst,name,new,old=None,*,expected_before=None):
        if not 1<=index<=5:
            raise ValueError("装备栏编号须为从左至右 1～5")
        if not isinstance(dst,int) and not self.board.legal({"name":name},dst):
            raise ValueError("目标干员与地形不符，请核对地图和格子")
        slots=self.inspect(dst,name,gear=True)
        if expected_before is not None and sorted(x for x in slots if x)!=sorted(expected_before):
            raise ValueError("穿戴前实际装备与已核实名单不符，未拖动")
        if old:
            if not all(slots) or slots.count(old)!=1 or new in slots:
                raise ValueError("必须先核实满装、唯一待挤掉装备和另一件保留装备")
        elif all(slots) or new in slots:
            raise ValueError("已满装或会合成，请另行核实")
        source=(489+90*(index-1),493)
        # 普通穿戴没有确认框，先点装备读回名称。满装时还须单独核对替换弹窗。
        frame,img=self.stable()
        self.click(frame,source)
        frame,img=self.frame()
        for attempt in range(3):
            if in_detail(img):
                if self.header:
                    self.observe(img,modal=True)
                label=read_label(self.pilot.reader,img,(10,213,158,240))
                if label and label!=norm(new):
                    raise ValueError("装备槽已变化，未拖动")
                if label==norm(new):
                    break
            if attempt==2:
                raise ValueError("未核实装备栏物品，停止拖动")
            time.sleep(.16)
            frame,img=self.frame()
        self.dismiss(frame)
        frame,pt=self.at(dst)
        self.drag(frame,source,gear_drop_point(dst,pt),720)
        time.sleep(.45)
        if old:
            self.confirm(name,new,old,slots)
        after=self.inspect(dst,name,gear=True)
        expected=sorted([n for n in slots if n and n!=old]+[new])
        if not old and after==slots and self.guard:
            # 回执可能晚到。只检查一次原对象，禁止把未见装备当作允许再拖的证据。
            time.sleep(.22)
            after=self.inspect(dst,name,gear=True)
        if sorted(n for n in after if n)!=expected:
            raise ValueError(f"{dst} {name} 穿戴后读到{after}，预期{expected}，请核对相邻格，禁止自动重试")
        return dict(verified=True,unit=name,at=dst,removed=old,equipment=after)

    def unchanged_move(self,before,after,src,dst):
        """仅允许重新尝试一次明确未移动的空格拖动。换人、置换装备一律不适用。"""
        if not self.header or not self.board:
            return False
        def footprint(img):
            return {p for p in (*self.board.grid,*range(1,11)) if marker(img,self.board,p)}
        baseline=footprint(before)
        if src not in baseline or dst in baseline:
            return False
        for img in (after,None):
            if img is None:
                time.sleep(.29)
                _,img=self.stable()
            if (facing_prompt(img) or footprint(img)!=baseline
                    or Vision(self.pilot.reader).decision_overlay(img)):
                return False
        return True

    def settle_withdrawal(self,frame,img,src,dst):
        """撤回落位后角标先出现，立绘和光效稍后才稳定。此时只采样，不发点击。"""
        for delay in (.15,.21,.28,.35):
            point=marker(img,self.board,dst)
            if not point or marker(img,self.board,src) or facing_prompt(img):
                raise UnclearLanding("撤回后的占位发生变化，仅复核，不自动重拖")
            time.sleep(delay)
            later,view=self.stable()
            current=marker(view,self.board,dst)
            if current and not marker(view,self.board,src) and not facing_prompt(view):
                if self.guard:
                    from stronghold.live.deploy_recovery import bench_probe
                    offset=bench_probe(frame,later,dst,point,current)
                    if offset is not None:
                        self.guard.slot_probe=(dst,current,offset)
                        if offset:
                            self.guard.events.append(dict(event="stableBenchTap",slot=dst,offset=offset))
                        return
                elif current==point and maa._matches(maa._stamp(frame,point),maa._stamp(later,point)):
                    return
            frame,img=later,view
        raise UnclearLanding("撤回后的整备区仍在变化，未点击详情")

    def withdraw(self,src,dst,name,*,_retry=False):
        """只撤回到指定的空整备位，不触碰出售按钮。"""
        if src not in self.board.grid or type(dst) is not int or not 1<=dst<=10:
            raise ValueError("撤回需要场上起点和空整备位")
        self.inspect(src,name)
        frame,img=self.stable()
        start=marker(img,self.board,src)
        if not start or marker(img,self.board,dst):
            raise ValueError("撤回起点或空位有变化")
        self.drag(frame,start,center(self.board,dst),615)
        if self.guard:
            self.guard.attempted=True
        before=img
        frame,img=self.stable()
        if marker(img,self.board,src) or not marker(img,self.board,dst):
            if not _retry and self.unchanged_move(before,img,src,dst):
                return self.withdraw(src,dst,name,_retry=True)
            raise UnclearLanding("未确认撤回落点，禁止重复拖动")
        self._swap_checks(src,dst)
        if self.guard:
            self.guard.inspected=True
        self.settle_withdrawal(frame,img,src,dst)
        self.inspect(dst,name)
        return dict(verified=True,unit=name,at=dst,facing=None,recovered=_retry)

    def move(self,src,dst,name,direction,other=None,*,previous_facing=None,_retry=False):
        if isinstance(dst,int) or not self.board.legal({"name":name},dst):
            raise ValueError("目标必须为合法场上格")
        if direction not in DIRECTIONS or src==dst:
            raise ValueError("移动须给出不同落点和右、上、左、下之一")
        self.inspect(src,name)
        if other:
            if other==name:
                from stronghold.live.identity import key
                checks=self.identities or {}
                if (not self.groups or name not in self.groups or src not in checks or dst not in checks
                        or key(checks[src])==key(checks[dst])):
                    raise ValueError("同名互换缺少可区分的身份，未拖动")
            if not isinstance(src,int) and not self.board.legal({"name":other},src):
                raise ValueError("同名互换无法核对或交换格不合法")
            self.inspect(dst,other)
        frame,img=self.stable()
        start=marker(img,self.board,src)
        occupied=marker(img,self.board,dst)
        if not start or bool(occupied)!=bool(other):
            raise ValueError("起点或目标占用已改变，未拖动")
        end=drop_point(self.board,dst)
        before=img
        self.drag(frame,start,end,615)
        if self.guard:
            self.guard.attempted=True
        frame,img=self.frame()
        prompt=facing_prompt(img)
        if not prompt:
            # 延迟出现的方向框只补读，不重复拖动。
            time.sleep(.25)
            frame,img=self.frame()
            prompt=facing_prompt(img)
        if prompt:
            if not self.select_direction(frame,img,prompt,end,name,direction):
                if self.guard:
                    self.guard.attempted=False
                _,after=self.stable()
                if not other and not _retry and self.unchanged_move(before,after,src,dst):
                    return self.move(src,dst,name,direction,previous_facing=previous_facing,_retry=True)
                raise ValueError(f"{name}选向预览偏离{dst}，已取消，未继续部署")
            if self.guard:
                self.guard.selected=True
            time.sleep(.36)
        frame,img=self.stable()
        dest=marker(img,self.board,dst)
        origin=marker(img,self.board,src)
        if not dest or bool(origin)!=bool(other):
            if (not other and not prompt and not _retry and origin and not dest
                    and self.unchanged_move(before,img,src,dst)):
                return self.move(src,dst,name,direction,previous_facing=previous_facing,_retry=True)
            raise UnclearLanding("拖后落点或原位与预期不符，请按新截图重新排阵")
        actual=face(img,dest)
        self._swap_checks(src,dst)
        if self.guard:
            self.guard.inspected=True
        self.inspect(dst,name)
        verified_range=self.range_proof
        if other:
            self.inspect(src,other)
        # 朝上的脚下箭头会被立绘完全挡住。仅接受本次方向框选向成功、姓名和落点已复核，
        # 且两张独立稳定画面均无其它方向迹象的情况。无方向框的拖动不能推断朝向。
        proof=None
        if verified_range and verified_range[:2]==(dst,name):
            actual=verified_range[2]
            proof="detailRange"
        if (prompt or self.guard) and actual is None and local_blocker(name):
            # 仍先核实选向框消失、落点及详情姓名。仅在等价方向时用发出的方向作规划值。
            _,later=self.stable()
            check=marker(later,self.board,dst)
            if (check and near(check,dest,3) and not facing_prompt(later)
                    and bool(marker(later,self.board,src))==bool(other)
                    and face(later,check) in (None,direction)):
                if not self.guard or self.guard.equivalent(name):
                    actual=direction
                    proof="equivalentRange"
        if prompt and direction=="上" and actual is None and occluded_arrow(img,dest):
            _,later=self.stable()
            check=marker(later,self.board,dst)
            if (check and near(check,dest,3) and not facing_prompt(later)
                    and bool(marker(later,self.board,src))==bool(other) and occluded_arrow(later,check)):
                actual="上"
                proof="prompt+name+twoFrames"
        # 场内平移/互换如果没有选向界面，可保留已知原朝向。独立的转向仍要复核。
        kept=(not prompt and not isinstance(src,int) and previous_facing in DIRECTIONS
              and actual==previous_facing)
        if actual!=direction and not kept:
            raise UnclearLanding(f"{name}落在{dst}，朝向{actual or '未确认'}，请复核，未继续执行")
        receipt=dict(verified=True,unit=name,at=dst,facing=actual,swapped=other,recovered=_retry)
        if proof:
            receipt["facingProof"]=proof
        return receipt

    def select_direction(self,frame,img,point,end,name,direction):
        """只对同一回合、同一个格子的方向框划动。返回 False 表示已撤销未确认的预览。"""
        def check(view):
            h=Vision(self.pilot.reader).header(view)
            if (h["actualDifficulty"],h["round"],h["life"])!=self.header:
                raise ValueError("选向时回合信息变化，未继续操作")

        def reread():
            time.sleep(.18)
            current,view=self.frame()
            found=facing_prompt(view)
            if not found or not near(found,point,8):
                raise ValueError("选向框已改变，未继续操作")
            check(view)
            return current,view,found

        check(img)
        if not near(point,end,22):
            # 此时尚未确认落格。只有两帧的姓名、红色取消按钮和方向框都一致才可撤销。
            cancel=cancel_point(self.pilot.reader,img,point,name)
            frame,img,again=reread()
            if not near(cancel_point(self.pilot.reader,img,again,name),cancel,5):
                raise ValueError("取消按钮位置改变，未点击")
            self.click(frame,cancel,.7)
            return False
        dx,dy=DIRECTIONS[direction]
        for attempt in range(2):
            x,y=point
            self.drag(frame,point,(x+dx*166,y-dy*154),350)
            frame,img=self.frame()
            first=facing_prompt(img)
            if not first:
                return True
            if not near(first,point,8):
                raise ValueError("选向框位置改变，未补划")
            if attempt:
                raise ValueError("选向两次后方向框未消失，停止操作")
            # 已拖动但方向框仍在，限原格、原回合再补一次。棋盘已恢复时禁止补划。
            time.sleep(.2)
            frame,img=self.frame()
            seen=facing_prompt(img)
            if not seen:
                return True
            if not near(seen,point,8) or not near(seen,end,22):
                raise ValueError("选向框位置改变，未补划")
            check(img)
            point=seen


def near(a,b,tolerance):
    return max(abs(a[0]-b[0]),abs(a[1]-b[1]))<=tolerance


def facing_prompt(img):
    """方向框的中心对应实际预览格，不能直接假定鼠标松开位置就是预览格。"""
    white=cv2.inRange(img,(211,211,211),(255,255,255))
    lines=cv2.HoughLinesP(white,1,np.pi/180,65,minLineLength=103,maxLineGap=14)
    if lines is None or not lines.size:
        return None
    # OpenCV 4 常返回 (N,1,4)，OpenCV 5 返回 (N,4)。只保留长斜边。
    lines=lines.reshape(-1,4)
    dx,dy=np.abs(lines[:,2:]-lines[:,:2]).T
    edges=lines[(dx>60)&(dy>.50*dx)&(dy<1.5*dx)]
    if len(edges)<4:
        return None
    points=edges.reshape(-1,2)
    left,top=points.min(axis=0)
    right,bottom=points.max(axis=0)
    if not (305<=right-left<=475 and 245<=bottom-top<=410):
        return None
    x,y=int((left+right)//2),int((top+bottom)//2)
    # 横向两个尖角受透视影响，通常在中心上方十余像素。
    for edge in (left,right):
        side=points[np.abs(points[:,0]-edge)<12,1]
        if not len(side) or abs(np.median(side)-y)>42:
            return None
        for apex in (top,bottom):
            # 四边都要有连续的白线，排除交叉光效、详情页及其他直线。
            # 近屏幕边缘透视会令上下顶点向相反方向错开，不能用中心代替顶点。
            tips=points[np.abs(points[:,1]-apex)<12,0]
            tip_x=float(np.median(tips))
            if abs(tip_x-x)>56:
                return None
            a=np.linspace(edge,tip_x,13)[1:-1].astype(int)
            b=np.linspace(np.median(side),apex,13)[1:-1].astype(int)
            if sum(white[j-6:j+7,i-6:i+7].any() for i,j in zip(a,b))<9:
                return None
    return x,y


def cancel_point(reader,img,point,name):
    """只允许点击当前单位方向框左上角、文字和颜色都核实的取消按钮。"""
    if read_label(reader,img,(10,215,160,239))!=norm(name):
        raise ValueError("预览姓名不符，未点击取消")
    red=cv2.inRange(img,(0,0,125),(100,100,255))
    stats=cv2.connectedComponentsWithStats(red)[2]
    candidates=[]
    for x,y,w,h,area in stats[1:].tolist():
        if not (60<=w<=110 and 45<=h<=80 and area>.5*w*h):
            continue
        cx,cy=x+w//2,y+h//2
        if not (85<=point[0]-cx<=170 and 80<=point[1]-cy<=165):
            continue
        if read_label(reader,img,(x,y+h//2,x+w,y+h-5))=="点击取消":
            candidates.append((cx,cy))
    if len(candidates)!=1:
        raise ValueError("选向落格不符，未核实唯一取消按钮，请手动核对")
    return candidates[0]


def command(pilot,token):
    op,*args=token.split()
    if op=="confirmgear" and len(args)==3:
        name,new,old=args
        name=label_id(name,OPERATORS)
        new,old=label_id(new,EQUIPMENT),label_id(old,EQUIPMENT)
        Verified(pilot,None).confirm(name,new,old)
        return dict(submitted=True,unit=name,new=new,removed=old,
                    review="已核对弹窗并提交，单独确认模式仍需查目标装备栏")
    if op=="place" and len(args) in (5,6):
        layout,src,dst,direction,name,*other=args
        return Verified(pilot,Board(layout)).move(slot(src),slot(dst),label_id(name,OPERATORS),direction,
                                                   label_id(other[0],OPERATORS) if other else None)
    if (op=="equip" and len(args)==5) or (op=="replace" and len(args)==6):
        layout,index,dst,name,new,*old=args
        return Verified(pilot,Board(layout)).equip(int(index),slot(dst),label_id(name,OPERATORS),
                                                   label_id(new,EQUIPMENT),label_id(old[0],EQUIPMENT) if old else None)
    raise ValueError("实名操作参数错误，请输入 help。没有主动卸下装备的指令")
