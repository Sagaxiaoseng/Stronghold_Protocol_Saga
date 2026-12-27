"""收起商店的 16:10 备战视角。一次只执行一条实名指令，任何不确定都停止。"""
import time
from dataclasses import dataclass
import numpy as np

from stronghold.core.board import Board, DIRECTIONS
from stronghold.live import maa_session as maa
from stronghold.live._cv import cv2
from stronghold.live.live_vision import normalized, OPERATORS, EQUIPMENT, norm, Vision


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


def align_gear_drag(pilot, frame, values):
    """收店时的装备栏拖动吸附脚下。其他界面的通用手势保持原样。"""
    x,y,dx,dy=values[:4]
    if abs(y-493)>21 or not any(abs(x-(489+90*i))<=26 for i in range(5)):
        return values
    if not (160<=dy<=458 or 546<=dy<=618):
        return values
    img=normalized(frame)
    tab=read_label(pilot.reader,img,(1051,664,1094,692))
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
    for y,box in ((489,(81,484,222,505)),(576,(81,571,227,594))):
        value=read_label(reader,img,box)
        item=EQUIPMENT.get(value)
        # 空栏是均匀底色。图标边缘或纹理与读名结果矛盾时不能按空栏处理。
        icon=img[y:y+54,21:75]
        border=np.mean(icon[:,1:3].min(axis=2)>150)
        if item is None:
            if value or border>.2 or icon.std()>12:
                raise ValueError("有装备图标或文字，未核实名称，停止穿戴")
        elif border<.4 and icon.std()<12:
            raise ValueError("装备名称和栏位图标不一致，停止穿戴")
        gear.append(item)
    return name,tuple(gear)


def in_detail(img):
    return np.mean(img[335:338,10:275,0]>180)>.75


def face(img,point):
    """从脚边橙色箭头复核方向。没有可靠差距时要求人工核对。"""
    x,y=point
    hsv=cv2.cvtColor(img,cv2.COLOR_BGR2HSV)
    mask=cv2.inRange(hsv,(10,155,155),(25,255,255))
    scores={}
    for name,(dx,dy) in DIRECTIONS.items():
        a,b=x+dx*26,y+21-dy*22
        w,h=(9,13) if dx else (13,6)
        scores[name]=int(np.count_nonzero(mask[b-h:b+h,a-w:a+w]))
    best,second=sorted(scores,key=scores.get,reverse=True)[:2]
    return best if scores[best]>=32 and scores[best]>scores[second]*1.4 else None


@dataclass
class Verified:
    pilot: object
    board: Board
    header: tuple = ()

    def frame(self):
        self.pilot.before_input()
        frame=self.pilot.reader.capture()
        return frame,normalized(frame)

    def observe(self, img, *, modal=False):
        reader=self.pilot.reader
        h=Vision(reader).header(img)
        stamp=(h["actualDifficulty"],h["round"],h["life"])
        if (not all(stamp) or (self.header and stamp!=self.header)
                or read_label(reader,img,(1027,78,1130,107))!="准备就绪"
                or read_label(reader,img,(1051,664,1094,692))!="展开"
                or (not modal and in_detail(img))):
            raise ValueError("需要收起商店的稳定备战画面。请关闭弹窗并核对回合")
        self.header=stamp

    def stable(self):
        frame,img=self.frame()
        self.observe(img)
        return frame,img

    def click(self,frame,point,delay=.62):
        self.pilot.before_input()
        self.pilot.click(frame,*point)
        time.sleep(delay)

    def drag(self,frame,src,dst,ms):
        self.pilot.before_input()
        maa.swipe(frame,*src,*dst,ms,expected_session=self.pilot.sid)
        time.sleep(.55)

    def at(self,pos):
        frame,img=self.stable()
        pt=marker(img,self.board,pos)
        if not pt:
            raise ValueError(f"{pos} 未找到可靠角标")
        return frame,pt

    def dismiss(self,frame):
        # 远离出售、撤退、准备就绪和物品槽。相机回正后再做下一步。
        self.click(frame,(932,308),.85)
        return self.stable()

    def inspect(self,pos,name,*,gear=False):
        frame,point=self.at(pos)
        self.click(frame,point)
        frame,img=self.frame()
        if gear:
            actual,slots=detail(self.pilot.reader,img)
        else:
            actual,slots=Vision(self.pilot.reader).detail_name(img),()
        if actual!=name:
            raise ValueError(f"{pos} 实际为{actual}，预期{name}，中止")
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

    def equip(self,index,dst,name,new,old=None):
        if not 1<=index<=5:
            raise ValueError("装备栏编号须为从左至右 1～5")
        if not isinstance(dst,int) and not self.board.legal({"name":name},dst):
            raise ValueError("目标干员与地形不符，请核对地图和格子")
        slots=self.inspect(dst,name,gear=True)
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
        if not in_detail(img) or read_label(self.pilot.reader,img,(10,213,158,240))!=norm(new):
            raise ValueError("未核实装备栏物品，停止拖动")
        self.dismiss(frame)
        frame,pt=self.at(dst)
        self.drag(frame,source,gear_drop_point(dst,pt),720)
        time.sleep(.45)
        if old:
            self.confirm(name,new,old,slots)
        after=self.inspect(dst,name,gear=True)
        expected=sorted([n for n in slots if n and n!=old]+[new])
        if sorted(n for n in after if n)!=expected:
            raise ValueError(f"{dst} {name} 穿戴后读到{after}，预期{expected}，请核对相邻格，禁止自动重试")
        return dict(verified=True,unit=name,at=dst,removed=old,equipment=after)

    def move(self,src,dst,name,direction,other=None):
        if isinstance(dst,int) or not self.board.legal({"name":name},dst):
            raise ValueError("目标必须为合法场上格")
        if direction not in DIRECTIONS or src==dst:
            raise ValueError("移动须给出不同落点和右、上、左、下之一")
        self.inspect(src,name)
        if other:
            if other==name or (not isinstance(src,int) and not self.board.legal({"name":other},src)):
                raise ValueError("同名互换无法核对或交换格不合法")
            self.inspect(dst,other)
        frame,img=self.stable()
        start=marker(img,self.board,src)
        occupied=marker(img,self.board,dst)
        if not start or bool(occupied)!=bool(other):
            raise ValueError("起点或目标占用已改变，未拖动")
        end=occupied or center(self.board,dst)
        self.drag(frame,start,end,615)
        frame,img=self.frame()
        # 仅在方向选择画面出现时补划。绝不对已经恢复的棋盘盲划第二次。
        if facing_prompt(img):
            dx,dy=DIRECTIONS[direction]
            self.drag(frame,end,(end[0]+dx*166,end[1]-dy*154),350)
        time.sleep(.36)
        frame,img=self.stable()
        dest=marker(img,self.board,dst)
        origin=marker(img,self.board,src)
        if not dest or bool(origin)!=bool(other):
            raise ValueError("拖后落点或原位与预期不符，请按新截图重新排阵")
        actual=face(img,dest)
        self.inspect(dst,name)
        if other:
            self.inspect(src,other)
        if actual!=direction:
            raise ValueError(f"{name}落在{dst}，朝向{actual or '未确认'}，请复核，未继续执行")
        return dict(verified=True,unit=name,at=dst,facing=actual,swapped=other)


def facing_prompt(img):
    """方向菱形的四条白色边缘，不能仅用角标有无判定。"""
    if in_detail(img):
        return False
    # 方向选择或部署预览时会出现半透明菱形框，要求同时有相反的两组斜线。
    white=cv2.inRange(img[98:640,155:1010],(211,211,211),(255,255,255))
    lines=cv2.HoughLinesP(white,1,np.pi/180,65,minLineLength=103,maxLineGap=14)
    if lines is None:
        return False
    slopes=[(b-d)/(a-c) for (a,b,c,d), in lines if abs(a-c)>60]
    return any(.55<t<1.4 for t in slopes) and any(-1.4<t<-.55 for t in slopes)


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
