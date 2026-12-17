#!/usr/bin/env python3
"""misplug：插错了会烧什么？

读嘉立创EDA 的板子，由焊盘坐标推出两块板插到一起时哪些脚真的相碰，
再枚举模型范围内的插反、错位和翻面，逐一检查电气风险。

    python misplug.py 底板.epcb2@J1,J2 核心板.epcb2@H2,H3
    python misplug.py 核心板.epcb2@H2,H3                       只查一块板防不防呆
    python misplug.py 底板.epcb2@J1 核心板.epcb2@H2 --html 报告.html   把结果画成网页
    python misplug.py 底板.epcb2@J1 核心板.epcb2@H2 --fix 副本   把防呆标记写进工程副本

板子可以是 .eprj3 / .epcb2 / .epro2，或引脚表 .csv（列 num,net,x,y，俯视，单位 mm）。
退出码：0 在检查范围内通过；1 存在风险或待确认项；2 接口无法对合或参考插法有严重冲突；3 输入或 EDA 出错。
"""
import argparse
import cmath
import csv
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from collections import Counter, defaultdict, namedtuple
from functools import lru_cache
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace

MIL = 0.0254
TOL = 0.4            # mm，针心偏离孔心超过它就插不进去
IO_MAX = 3.6         # V，默认按 3.3V IO 估算
OK, MISWIRED, UNSURE, RISK, NOGND, BURN = range(6)             # UNSURE：信息不足，绝不当作安全
LABEL = ['未见异常', '信号待核对', '信息不足', '有风险', '地没接上', '高风险']
KEY = '防呆脚'       # 接插件属性，值为脚号，如 7,2；在主板上表示堵孔，在模块上表示剪针

# at：复数坐标，mm，俯视；layer：1 顶层，2 底层，0 不知道；keyed：带防呆标记
Pin = namedtuple('Pin', 'ref num net at layer keyed', defaults=(0, False))
Pose = namedtuple('Pose', 'flip turn center pairs')            # pairs：[(主板脚, 模块脚)]
Issue = namedtuple('Issue', 'level text pairs')                # pairs：惹出问题的那几对脚


class InputError(Exception):
    pass


class EdaTimeout(InputError):
    """客户端明确返回请求超时，或本地等待客户端进程超时。"""


# ---------- 读板 ----------

def documents(text):
    """V3 日志 → {(文档类型, uuid): {(图元类型, id): 内容}}。同一图元取 ticket 最大的，内容为空即已删除。"""
    docs, cur, deleted = {}, None, set()
    for line in text.splitlines():
        head, _, body = line.strip().rstrip('|').partition('||')
        if not head:
            continue
        head, body = json.loads(head), json.loads(body) if body.strip() else ''
        if head['type'] == 'DOCHEAD':
            key = (body['docType'], body['uuid'])
            cur = docs.setdefault(key, {})
        elif head['type'] == 'DELETE_DOC':
            deleted.add(key)
        else:
            k, ticket = (head['type'], head.get('id')), head.get('ticket', 0)
            if k not in cur or ticket >= cur[k][0]:
                cur[k] = ticket, body
    return {key: {k: body for k, (_, body) in doc.items() if body}
            for key, doc in docs.items() if key not in deleted}


def place(x, y, comp):
    """封装坐标 → 板上坐标（mil）。底层器件先沿 Y 镜像再旋转；官方规范没写，由真实板走线反推验证。"""
    z = complex(x, -y if comp['layerId'] == 2 else y)
    return complex(comp['x'], comp['y']) + z * cmath.rect(1, math.radians(comp['angle']))


def pcb_pins(docs):
    """返回 [(板名, [Pin])]。"""
    footprints = {uuid: d for (kind, uuid), d in docs.items() if kind == 'FOOTPRINT'}
    boards = []
    for (kind, _), pcb in docs.items():
        if kind != 'PCB':
            continue
        attrs, nets = defaultdict(dict), {}
        for (t, i), v in pcb.items():
            if t == 'ATTR':
                attrs[v['parentId']][v['key']] = v['value']
            elif t == 'PAD_NET':
                nets[tuple(json.loads(i)[1:])] = v['padNet']
        fanout = Counter(nets.values())
        pins = []
        for (t, cid), comp in pcb.items():
            if t != 'COMPONENT':
                continue
            attr = {**(comp.get('attrs') or {}), **attrs[cid]}
            keyed = re.split(r'[,，;；\s]+', attr.get(KEY) or '')
            for (pt, pid), pad in footprints.get(attr.get('Footprint'), {}).items():
                if pt == 'PAD':
                    net = nets.get((cid, pad['num'], pid), '')
                    net = net if fanout[net] > 1 else ''       # 只连着自己一个焊盘的网络等于悬空
                    pins.append(Pin(attr.get('Designator', '?'), pad['num'], net,
                                    place(pad['centerX'], pad['centerY'], comp) * MIL,
                                    comp['layerId'], pad['num'] in keyed))
        boards.append((pcb.get(('META', 'META'), {}).get('title', '?'), pins))
    return boards


def locate(spec):
    """'路径@J1,J2' → (文件, [位号])。"""
    name, _, refs = spec.rpartition('@') if '@' in spec and not Path(spec).exists() else (spec, '', '')
    path = Path(name)
    if not path.exists():
        raise InputError(f'找不到 {path}')
    if path.is_dir() or path.suffix == '.eprj3':
        files = sorted((path if path.is_dir() else path.parent).glob('pcb/*.epcb2'))
        if len(files) != 1:
            raise InputError(f'{path} 里有 {len(files)} 块 PCB，请直接指定其中一个：' + '、'.join(map(str, files)))
        path = files[0]
    return path, refs.split(',') if refs else []


def read(spec):
    """'路径@J1,J2' → [Pin]。"""
    path, want = locate(spec)
    if path.suffix == '.csv':
        with path.open(encoding='utf-8-sig', newline='') as f:
            rows = csv.DictReader(f, strict=True)
            try:
                if not {'num', 'net', 'x', 'y'}.issubset(rows.fieldnames or []):
                    raise InputError(f'{path} 需要 num,net,x,y 四列')
                pins = [Pin(path.stem, row['num'].strip(), row['net'].strip(),
                            complex(float(row['x']), float(row['y']))) for row in rows]
            except (AttributeError, TypeError, ValueError, csv.Error) as exc:
                raise InputError(f'{path} 第 {rows.line_num} 行的引脚数据无效') from exc
    else:
        try:
            if path.suffix == '.epro2':
                with zipfile.ZipFile(path) as z:
                    texts = [z.read(n).decode('utf-8') for n in z.namelist() if n.endswith('.epru')]
            elif path.suffix == '.epcb2':
                texts = [path.read_text(encoding='utf-8')]
            else:
                raise InputError(f'{path} 格式不受支持，请使用 .epcb2、.eprj3、.epro2 或 .csv')
            boards = [b for t in texts for b in pcb_pins(documents(t))]
        except (ValueError, TypeError, KeyError, zipfile.BadZipFile) as exc:
            raise InputError(f'{path} PCB 数据无效：{exc}') from exc
        if len(boards) != 1:
            raise InputError(f'{path} 里有 {len(boards)} 块 PCB，请另存为 .eprj3 工程，再指定其中一个 .epcb2 文件')
        pins = boards[0][1]
    if want:
        missing = set(want) - {p.ref for p in pins}
        if missing:
            raise InputError(f'{path} 里没有 {"、".join(sorted(missing))}；现有位号：'
                             + '、'.join(sorted({p.ref for p in pins})))
        pins = [p for p in pins if p.ref in want]
    elif path.suffix != '.csv':
        raise InputError(f'请用 @ 指定接插件位号，如 {path}@J1,J2；现有位号：'
                         + '、'.join(sorted({p.ref for p in pins})))
    if len(pins) < 2:
        raise InputError(f'{spec} 不足 2 个引脚，无法判断姿态')
    names = {(p.ref, p.num) for p in pins}
    if len(names) != len(pins) or any(not p.num for p in pins):
        raise InputError(f'{spec} 有重复或缺失的引脚编号')
    if any(not cmath.isfinite(p.at) for p in pins):
        raise InputError(f'{spec} 含无效的引脚坐标')
    return pins


# ---------- 枚举姿态 ----------

def neighbours(points):
    """每个点和它所有等距近邻。只取一个会漏掉双排针整排错位：被选中的近邻可能正好悬空。"""
    for a in points:
        distances = [(abs(q - a), q) for q in points if q != a]
        nearest = min((d for d, _ in distances), default=math.inf)
        yield from ((a, q) for d, q in distances if d <= nearest + TOL)


def poses(host, mod, max_shift=1, *, include_faces=False):
    """枚举 mod 插得进 host 的姿态：错位不超过 max_shift 个针距，含翻面。返回 ([Pose], 针距)。"""
    found, pitch = fits(tuple((p.at, p.keyed) for p in host), tuple(p.at for p in mod), max_shift,
                        include_faces=include_faces)
    return [p._replace(pairs=[(host[j], mod[i]) for j, i in p.pairs]) for p in found], pitch


def hole_grid(holes, pitch):
    """孔按针距分格。离一根针不到一个针距的孔，都在它所在格和周围 8 格里。返回 (格子, 格号范围)。"""
    grid = defaultdict(list)
    for j, (at, _) in enumerate(holes):
        grid[round(at.real / pitch), round(at.imag / pitch)].append(j)
    xs, ys = [x for x, _ in grid], [y for _, y in grid]
    return grid, (min(xs) - 1, max(xs) + 1, min(ys) - 1, max(ys) + 1)


def match_pins(holes, pins, pitch, grid=None):
    """固定姿态下一孔只配一针。返回 (孔下标, 针下标)，有针撞上插座或共用孔则返回 None。"""
    grid, (x0, x1, y0, y1) = grid or hole_grid(holes, pitch)
    candidates = {}
    for i, pin in enumerate(pins):
        x, y = round(pin.real / pitch), round(pin.imag / pitch)
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            continue                               # 离所有孔都超过一个针距，悬在接插件外面
        # 只看周围 9 格：判断用到的距离（TOL、0.75 针距）都小于一个针距
        distances = [(abs(holes[j][0] - pin), j) for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                     for j in grid.get((x + dx, y + dy), ())]
        nearby = sorted((d, j) for d, j in distances if d <= TOL and not holes[j][1])
        if nearby:
            candidates[i] = [j for _, j in nearby]
        else:
            nearest = min((d for d, _ in distances), default=math.inf)
            if nearest <= TOL or nearest < 0.75 * pitch:
                return None

    occupied = {}

    def assign(i, seen):
        for j in candidates[i]:
            if j in seen:
                continue
            seen.add(j)
            if j not in occupied or assign(occupied[j], seen):
                occupied[j] = i
                return True
        return False

    for i in sorted(candidates, key=lambda i: (len(candidates[i]), i)):
        if not assign(i, set()):
            return None
    return sorted(occupied.items(), key=lambda pair: pair[1])


def grid_fits(holes, pins, pitch):
    """两边都是同一正交网格时，按针孔对齐所需的平移量分组。每组即一次插接。

    包含间距很远的两根针单独接触、转 90° 后只有局部重合等情况。
    返回下标脚对。非网格输入返回 None，避免把有偏差的实物尺寸吸附到格点。
    """
    def grid(points):
        result = []
        for point in points:
            offset = (point - points[0]) / pitch
            cell = complex(round(offset.real), round(offset.imag))
            if abs(offset - cell) > 1e-6:
                return None
            result.append(cell)
        return result if len(set(result)) == len(result) else None

    H = grid([z for z, _ in holes])
    P = grid(pins)
    if H is None or P is None:
        return None
    found = []
    for flip in (False, True):
        if flip:
            P = [z.conjugate() for z in P]
        mid = sum(P) / len(P)
        for turn in (1, 1j, -1, -1j):
            groups = defaultdict(list)
            for i, point in enumerate(P):
                rotated = turn * point
                for j, hole in enumerate(H):
                    groups[hole - rotated].append((j, i))
            for offset, pairs in groups.items():
                if len(pairs) < 2 or any(holes[j][1] for j, _ in pairs):
                    continue
                center = holes[0][0] + pitch * (turn * mid + offset)
                found.append(Pose(flip, turn, center, pairs))
    return found


@lru_cache
def fits(holes, pins, max_shift, *, include_faces=False):
    """poses 的几何部分，只看位置，pairs 是下标。holes：((坐标, 堵没堵), …)。"""
    H = [at for at, _ in holes]
    for points in (H, pins):
        if len(points) < 2 or len(set(points)) != len(points):
            return [], 0
        if not all(math.isfinite(at.real) and math.isfinite(at.imag) for at in points):
            return [], 0
    pitch = min((d for i, a in enumerate(H) for b in H[:i] if (d := abs(a - b)) > TOL), default=0)
    if not pitch:
        return [], 0
    # ponytail: 逐个试所有能把一对相邻针放进一对孔的摆法，摆法数约为针数×孔数，80~96 针约 6~7 秒；
    # 要更快就只在完整插入的姿态附近试平移
    found, gaps, grid = {}, {}, hole_grid(holes, pitch)
    for flip in (False, True):
        P = [at.conjugate() if flip else at for at in pins]
        mid = sum(P) / len(P)
        tried = set()
        for a, b in neighbours(P):
            d = abs(a - b)
            if d not in gaps:                      # 同样间距的孔对只找一次
                gaps[d] = [(h, k) for h in H for k in H if h != k and abs(abs(h - k) - d) <= TOL]
            for h, k in gaps[d]:
                turn = (k - h) / (b - a)
                turn /= abs(turn)
                shift = h - turn * a
                key = (round(turn.real, 1), round(turn.imag, 1), round(shift.real, 1), round(shift.imag, 1))
                if key in tried:
                    continue
                tried.add(key)
                pairs = match_pins(holes, [turn * q + shift for q in P], pitch, grid)
                if pairs and len(pairs) > 1:
                    matched = (flip if include_faces else None, frozenset(pairs))
                    found.setdefault(matched, Pose(flip, turn, turn * mid + shift, pairs))
    # 近邻法漏掉只碰到两排末端、接触的针互不相邻的情况。
    # 保留原有任意角度候选，再补入网格上遗漏的配对。仍使用相同的错位范围。
    for p in grid_fits(holes, pins, pitch) or ():
        matched = (p.flip if include_faces else None, frozenset(p.pairs))
        found.setdefault(matched, p)
    if not found:
        return [], pitch
    full = max(len(p.pairs) for p in found.values())
    seated = [p for p in found.values() if len(p.pairs) == full]
    # 即使堵孔挡住反插，反向错一位也可能插入。保留未堵孔时的定位基准。
    if any(keyed for _, keyed in holes):
        seated.extend(fits(tuple((at, False) for at in H), pins, 0, include_faces=True)[0])
    near = [p for p in found.values() if any(
        p.flip == s.flip and abs(p.turn - s.turn) < 0.05
        and abs(p.center - s.center) <= (max_shift + 0.1) * pitch for s in seated)]
    return near, pitch


# ---------- 判断后果 ----------

ROLES = {}           # Python 调用者可提供的默认网络角色


def role(net, side=None, roles=None):
    """网络名 → ('GND'|'PWR'|'SIG'|'', 电压或 None)。"""
    roles = ROLES if roles is None else roles
    if (side, net) in roles or net in roles:
        return roles.get((side, net), roles.get(net))
    n = net.upper()
    if not n:
        return '', None
    if re.search(r'(^|_)([ADPS]?GND|VSS|BAT-)', n):
        return 'GND', None
    if re.search(r'_(EN|PG|FB|DET|CTRL|SENSE)$', n):
        return 'SIG', None
    m = re.search(r'(?<![\d.])(\d+)V(\d*)(?![A-Z0-9])|(\d+\.\d+)V', n)
    if m:
        volts = float(m[3] or f'{m[1]}.{m[2] or 0}')
        # 负号要留下：-5V 和 5V 是两路电源。紧跟在字母、数字后面的 - 只是分隔符，如 LED-5V
        before = n[:m.start()]
        negative = before.endswith(('−', '－')) or re.search(r'(^|[^A-Z0-9])-$', before)
        return 'PWR', -volts if negative else volts
    if re.search(r'(^|_)VBUS', n):
        return 'PWR', 5.0
    if re.search(r'(^|_)(A?VCC|A?VDD|VIN|VBAT|BAT\+|VSYS|VOUT|VM)', n):
        return 'PWR', None
    return 'SIG', None


def infer(pairs, roles):
    """名字认不出、两块板上却都占了多个脚的网络，多半是为了过大电流的电源，当作电压不明的电源。
    只有一边占多个脚的不算：那通常是把几个配置脚接在一起。"""
    inferred = roles.copy()
    for side, a, b in (('host', 0, 1), ('module', 1, 0)):
        mates = defaultdict(list)
        for pair in pairs:
            mates[pair[a].net].append(pair[b].net)
        for net, other in mates.items():
            if (side, net) not in roles and net not in roles and len(other) > 1 and len(set(other)) == 1:
                if other[0] and role(net, side, roles)[0] == 'SIG':
                    inferred[side, net] = 'PWR', None
    return inferred


def pin_id(pin):
    return pin.ref, pin.num


def pair_ids(pairs):
    return frozenset((pin_id(h), pin_id(m)) for h, m in pairs)


def normalized(net):
    """去掉符号再比较。末尾的 +、- 是差分极性（USB_D+ 对 USB_DP），开头的 - 是负电压，都要留下。"""
    n = re.sub(r'[-−－]$', 'N', re.sub(r'\+$', 'P', net.upper().strip()))
    return re.sub(r'[^A-Z0-9]', '', re.sub(r'^[-−－]', 'N', n))


def same(a, b, aliases=()):
    """比较规范化后的完整信号名，串口按 TX 对 RX。aliases：用户核对过、逐对写明的 (主板名, 模块名)。"""
    if (a, b) in aliases:   # 别名按原名比较：写明 SHT_SDA 不代表 SHTSDA 也核对过，虽然去掉符号后两者相同
        return True
    a, b = normalized(a), normalized(b)
    cross = {'TX': 'RX', 'RX': 'TX'}
    target = re.sub(r'(TX|RX)(?=D?\d*$)', lambda m: cross[m[0]], b)
    return bool(a and a == target)


def judge(pose, roles=None, aliases=()):
    """返回 [Issue]，最严重的在前：把这个姿态下接通的网络并成组，看每组里混进了什么。"""
    parent = {}

    def pair_roles(link):
        h, m = link
        return role(h.net, 'host', roles), role(m.net, 'module', roles)

    def find(x):
        while parent.get(x, x) != x:
            x = parent[x]
        return x

    live = [(h, m) for h, m in pose.pairs if h.net and m.net]
    for h, m in live:
        parent[find(('主', h.net))] = find(('模', m.net))
    groups = defaultdict(list)
    for h, m in live:
        groups[find(('模', m.net))].append((h, m))

    out = []
    for links in groups.values():
        electrical = [item for link in links for item in pair_roles(link)]
        kinds = {k for k, _ in electrical}
        volts = {v for k, v in electrical if k == 'PWR'}
        known = volts - {None}

        def add(level, why, *clash):
            """举证：优先给出直接相碰的那几对脚，没有就给出分别碰到这两类的脚。"""
            if clash == ('PWR',) and len(known) > 1:
                hit = [link for link in links
                       if len({v for k, v in pair_roles(link) if k == 'PWR' and v is not None}) == 2]
                if not hit:
                    why = '经同一网络接通不同电压：'
                    hit = [next(link for link in links if ('PWR', v) in pair_roles(link))
                           for v in (min(known), max(known))]
            elif clash == ('PWR',):
                unknown = [link for link in links if ('PWR', None) in pair_roles(link)]
                hit = [link for link in unknown if len(set(pair_roles(link))) > 1] or unknown   # 先举 VCC ↔ 12V，再举 VCC ↔ VCC
            else:
                hit = [l for l in links if {k for k, _ in pair_roles(l)} >= set(clash)]
                if not hit:
                    hit = [next(l for l in links if c in {k for k, _ in pair_roles(l)}) for c in clash]
            out.append(Issue(level, why + '；'.join(
                f'{h.ref}.{h.num} {h.net} ↔ {m.ref}.{m.num} {m.net}' for h, m in hit[:2]), hit))
        if kinds >= {'GND', 'PWR'}:
            add(BURN, '电源碰地：', 'GND', 'PWR')
        elif len(known) > 1:
            add(BURN, '不同电压相连：', 'PWR')
        elif kinds >= {'PWR', 'SIG'}:
            peak = max(known, key=abs, default=0)
            if peak > IO_MAX or peak < 0:      # 负电压低于地，信号脚的保护二极管直接导通
                add(BURN, f'{peak:g}V 灌进信号脚：', 'PWR', 'SIG')
            else:
                add(RISK, '电源顶住信号脚：', 'PWR', 'SIG')
        elif kinds >= {'GND', 'SIG'}:
            add(RISK, '信号脚被接地：', 'GND', 'SIG')
        elif kinds == {'PWR'} and None in volts:
            add(UNSURE, '电压不明，请核对能否相连：', 'PWR')
        elif kinds == {'SIG'}:
            out += [Issue(MISWIRED, f'信号名对不上：{h.ref}.{h.num} {h.net} ↔ {m.ref}.{m.num} {m.net}', [(h, m)])
                    for h, m in links if not same(h.net, m.net, aliases)]
    # 一边的线跑到了悬空脚上：同名网络两边都有，却没接通。串口本来就要交叉，不算
    ours = {normalized(h.net): h.net for h, _ in pose.pairs if h.net}
    theirs = {normalized(m.net): m.net for _, m in pose.pairs if m.net}
    out += [Issue(MISWIRED, f'两边都有 {ours[n]}，却没有接到一起', [l for l in pose.pairs if l[0].net == ours[n] or l[1].net == theirs[n]])
            for n in sorted(ours.keys() & theirs.keys())
            if not re.search(r'(TX|RX)D?\d*$', n) and find(('主', ours[n])) != find(('模', theirs[n]))
            and any((not h.net or not m.net) and (h.net == ours[n] or m.net == theirs[n]) for h, m in pose.pairs)]
    kinds = {tuple(k for k, _ in pair_roles(link)) for link in live}
    both = all('GND' in side for side in zip(*kinds))              # 两边都有地脚插进去了
    if ('GND', 'GND') not in kinds and (('PWR', 'PWR') in kinds or kinds and both):
        out.append(Issue(NOGND, '两块板的地没有接到一起', [l for l in pose.pairs if any(k == 'GND' for k, _ in pair_roles(l))]))
    return sorted(out, key=lambda i: (i.level, i.text), reverse=True)


def unpowered(pairs, roles, allowed=()):
    """按图纸插时，模块的某路电源一根也没接到主板：模块可能没供电。
    只查参考插法；错插不单独报缺供电，那里只看实际接触会不会烧。"""
    nets = defaultdict(list)
    for h, m in pairs:
        if m.net and m.net not in allowed and role(m.net, 'module', roles)[0] == 'PWR':
            nets[m.net].append((h, m))
    return [Issue(UNSURE, f'模块的 {net} 没接到主板，可能没供电（确认可以不接就加 --allow-float {net}）：'
                  + '；'.join(f'{h.ref}.{h.num} 空孔 ↔ {m.ref}.{m.num} {m.net}' for h, m in links[:2]), links)
            for net, links in nets.items() if not any(h.net for h, _ in links)]


def worst(issues):
    return issues[0].level if issues else OK


def stacked_connectors(host, mod):
    return {frozenset(p.layer for p in side) for side in (host, mod)} == {frozenset([1]), frozenset([2])}


def offset_label(gap, pitch):
    """以俯视主板的坐标标出两个分量，避免把斜移写成轴向错位。"""
    parts = []
    for delta, positive, negative in ((gap.real, '右', '左'), (gap.imag, '上', '下')):
        if abs(delta) <= 0.05 * pitch:
            continue
        steps = abs(delta) / pitch
        distance = f'{round(steps)} 位' if abs(steps - round(steps)) < 0.05 else f'{abs(delta):.2f} mm'
        parts.append(f'向{positive if delta > 0 else negative}错 {distance}')
    return '+'.join(parts)


def analyse(host, mod, max_shift=1, *, roles=None, required=(), face=None, reference=(), turn=None, aliases=()):
    """返回 (参考插法, [(等级, 名称, 姿态, 问题)] 插错方式, 最多同时对上的脚数)。"""
    all_poses, pitch = poses(host, mod, max_shift, include_faces=face is not None)
    if not all_poses:
        return None, [], 0
    full = max(len(p.pairs) for p in all_poses)
    judged = [(p, judge(p, roles, aliases)) for p in all_poses]
    wanted = set(required) | set(reference)
    options = [item for item in judged if len(item[0].pairs) == full
               and (turn is None or abs(item[0].turn - 1j ** (turn // 90)) < 0.05)
               and (face is None or item[0].flip == face) and wanted <= pair_ids(item[0].pairs)]
    if not options:
        return None, [], full
    stacked = not wanted and face is None and stacked_connectors(host, mod)

    def rank(item):
        p, issues = item
        level = worst(issues)
        # 没有一种对的，就拿脚号对得最齐的那种来说明问题
        likely = (-sum(h.num == m.num for h, m in p.pairs), abs(cmath.phase(p.turn))) if level >= NOGND else (0, 0)
        return stacked and p.flip, level >= NOGND, likely, level, len(issues), p.flip
    best = min(options, key=rank)
    wrong = []
    seats = [p for p in all_poses if len(p.pairs) == full]
    if any(h.keyed for h in host):
        seats.extend(poses([h._replace(keyed=False) for h in host], mod, 0, include_faces=True)[0])
    seen = {pair_ids(best[0].pairs)} if face is not None else set()
    for p, issues in sorted(judged, key=lambda item: item[0].flip != best[0].flip):
        pairing = pair_ids(p.pairs)
        if p is best[0] or pairing in seen:
            continue
        if face is not None:
            seen.add(pairing)
        deg = round(math.degrees(cmath.phase(p.turn / best[0].turn))) % 360
        seat = min((q for q in seats if q.flip == p.flip
                    and abs(q.turn - p.turn) < 0.05), key=lambda q: abs(q.center - p.center))
        name = '+'.join(s for s in ('焊反面' if p.flip != best[0].flip else '',
                                    f'转 {deg}°' if deg else '', offset_label(p.center - seat.center, pitch)) if s)
        wrong.append((worst(issues), name or '换个位置', p, issues))
    return best, sorted(wrong, key=lambda w: (-w[0], w[1])), full


def keyed_pose(host, mod, best, keys, max_shift=1):
    """模拟堵孔剪针并确认原插法的其余脚对仍能同时插上。"""
    holes = {h for h, _ in keys}
    cuts = {m for _, m in keys}
    fixed_host = [p._replace(keyed=True) if p in holes else p for p in host]
    fixed_mod = [p for p in mod if p not in cuts]
    remaining = set(best.pairs) - set(keys)
    possible, _ = poses(fixed_host, fixed_mod, max_shift, include_faces=True)
    expected = next((p for p in possible if p.flip == best.flip and set(p.pairs) == remaining), None)
    return fixed_host, fixed_mod, expected


def burn_count(wrong):
    return sum(lv == BURN for lv, *_ in wrong)


def audit_grid(host, mod, reference, roles, aliases, label):
    """扩展检查保持参考脚对与防呆选择不变，按实际接通的脚对集合去重。"""
    holes = [(h.at, h.keyed) for h in host]
    pitch = min(abs(h.at - k.at) for h, k in combinations(host, 2))
    candidates = grid_fits(holes, [m.at for m in mod], pitch) if pitch > TOL else None
    if candidates is None:
        raise InputError('--audit-grid 只支持两边均沿图纸坐标轴、落在相同针距网格上的排针，请去掉此参数做常规检查')
    seen, rows = set(), []
    for p in candidates:
        pairs = [(host[j], mod[i]) for j, i in p.pairs]
        mapping = pair_ids(pairs)
        if mapping in seen:
            continue
        seen.add(mapping)
        if mapping == reference:
            continue
        pose = p._replace(pairs=pairs)
        issues = judge(pose, roles, aliases)
        angle = round(math.degrees(cmath.phase(p.turn))) % 360
        rows.append((worst(issues), angle, pose, issues[0].text if issues else ''))
    if reference not in seen:
        raise InputError('参考脚对不在正交网格中，请去掉 --audit-grid 做常规检查')
    rows.sort(key=lambda row: (-row[0], row[1], row[2].flip, -len(row[2].pairs)))
    risks = burn_count(rows)
    cross = sum(lv == BURN and angle in (90, 270) for lv, angle, *_ in rows)
    summary = f'{label} · 不限整格错位，{len(rows)} 种其他接法中有 {risks} 种高风险，含 90° / 270° 的 {cross} 种'
    return SimpleNamespace(label=label, rows=rows, summary=summary, risks=risks, cross=cross)


def keying(host, mod, best, wrong, max_shift=1, *, roles=None, required=(), aliases=(), redundant=False):
    """比较最多两对可牺牲脚。候选按重放下限排序，逐一重新枚举并核对预期连接和风险。
    默认只用两边都没接线的脚；redundant 时也用重复的地、电源、信号脚（同一对网络不止一对，剪之前要确认载流）。
    只有一边接线的脚始终不用：另一边可能正缺这根线，比如模块唯一的 12V 脚对着主板空孔。"""
    expected, original_issues = best
    required = set(required)
    live = Counter((h.net, m.net) for h, m in expected.pairs if h.net and m.net)

    def cost(pair):
        h, m = pair
        if not h.net or not m.net:
            return int(bool(h.net or m.net))
        kinds = {role(h.net, 'host', roles)[0], role(m.net, 'module', roles)[0]}
        return 4 if 'PWR' in kinds else 2 if kinds == {'GND'} else 3

    eligible = sorted((p for p in expected.pairs if (pin_id(p[0]), pin_id(p[1])) not in required
                       and (not (p[0].net or p[1].net) or redundant and live[p[0].net, p[1].net] > 1)),
                      key=lambda p: (cost(p), pin_id(p[0]), pin_id(p[1])))
    touched = {p for lv, _, pose, _ in wrong if lv == BURN for pair in pose.pairs for p in pair}
    baseline = burn_count(wrong)
    rejudged = {}

    def replay(keys):
        """把原有错插逐一按这组防呆重放：{剩下的脚对: (原等级, 现等级)}，挡住的和不足两对的不算。"""
        blocked, clipped = map(set, zip(*keys))
        out = {}
        for lv, _, pose, _ in wrong:
            surviving = [(h, m) for h, m in pose.pairs if m not in clipped]
            if len(surviving) < 2 or any(h in blocked for h, _ in surviving):
                continue
            mapping = pair_ids(surviving)
            if mapping not in rejudged:
                rejudged[mapping] = lv if len(surviving) == len(pose.pairs) else worst(
                    judge(pose._replace(pairs=surviving), roles, aliases))
            out[mapping] = max(lv, out.get(mapping, (OK, OK))[0]), rejudged[mapping]
        return out

    candidates = []
    for size in range(1, min(2, len(expected.pairs) - 2) + 1):
        for keys in combinations(eligible, size):
            if not any(h in touched or m in touched for h, m in keys):
                continue
            removed = Counter((h.net, m.net) for h, m in keys if h.net and m.net)
            if any(count == live[link] for link, count in removed.items()):
                continue
            replayed = replay(keys)
            # 通过验证的方案必须保留重放中仍有风险的每一种错插，所以剩下的高风险只会比 floor 多
            floor = sum(now == BURN for _, now in replayed.values())
            bound = floor, size, tuple(sorted(map(cost, keys), reverse=True))
            candidates.append((bound, len(candidates), keys, replayed))
    search = {'candidates': len(candidates), 'tested': 0, 'verified': 0, 'fit_rejected': 0, 'risk_rejected': 0}
    best_score, chosen, simulation = None, [], None
    # 按下限从小到大完整复算；剩下的下限都不可能更好时就停，选出的方案与逐个复算相同
    for bound, index, keys, replayed in sorted(candidates, key=lambda c: c[:2]):
        if bound[0] >= baseline or best_score and (bound, index) >= best_score:
            break
        search['tested'] += 1
        fixed_host, fixed_mod, fixed_pose = keyed_pose(host, mod, expected, keys, max_shift)
        if fixed_pose is None:
            search['fit_rejected'] += 1
            continue
        pairing = pair_ids(fixed_pose.pairs)
        fixed_best, fixed_wrong, _ = analyse(fixed_host, fixed_mod, max_shift, roles=roles, required=required,
                                             face=expected.flip, reference=pairing, aliases=aliases)
        if fixed_best is None or worst(fixed_best[1]) > worst(original_issues):
            search['fit_rejected'] += 1
            continue
        remaining = burn_count(fixed_wrong)
        if remaining >= baseline:
            search['risk_rejected'] += 1
            continue
        checked = {pair_ids(p.pairs) for _, _, p, _ in fixed_wrong}
        # 堵孔可能挡住某方向的正插，却仍允许这个方向错一位。
        # 复算的搜索中心会改变，必须逐一重放原姿态，不能把移出窗口算成消除。
        if any(now >= RISK and mapping not in checked for mapping, (_, now) in replayed.items()) or any(
                lv >= RISK and lv > replayed.get(pair_ids(pose.pairs), (OK, OK))[0] for lv, _, pose, _ in fixed_wrong):
            search['risk_rejected'] += 1
            continue
        search['verified'] += 1
        score = (remaining, *bound[1:]), index
        if best_score is None or score < best_score:
            best_score, chosen = score, list(keys)
            simulation = pairing, remaining, worst(fixed_best[1])
            search['other_warnings'] = [name for level, name, *_ in fixed_wrong if OK < level < BURN]
    return chosen, simulation, search


def examine(host, mod, max_shift=1, *, roles=None, required=(), face=None, turn=None, cut=(), audit=False,
            reference=(), reference_face=None, aliases=(), key_redundant=False, allow_float=()):
    """检查一遍。结论供命令行、网页报告和测试共用。"""
    if turn is not None and (not face or turn not in (0, 90, 180, 270)):
        raise InputError('--turn 需要同时指定 --face，角度可选 0、90、180、270')
    r = SimpleNamespace(code=2, status='no_fit', pose=None, pose_label='候选姿态', issues=[], notes=[], wrong=[],
                        summary='', keys=[], advice=[], host=host, mod=mod, cut=list(cut), max_shift=max_shift,
                        explicit=bool(required or face), face=face, turn=turn, ambiguous=False,
                        model_keys=bool(cut or any(p.keyed for p in host)), simulated=None,
                        search=None, audits=[])
    r.expected = tuple(f'{h[0]}.{h[1]}={m[0]}.{m[1]}' for h, m in required)
    roles = ROLES if roles is None else roles
    flip = None if face is None else face == 'back'
    if reference_face is not None:
        flip = reference_face
    anchors = set(required)
    constrained = anchors | set(reference)
    criteria = dict(required=anchors, face=flip, reference=reference, turn=turn, aliases=aliases)
    best, _, full = analyse(host, mod, max_shift, roles=roles, **criteria)
    if best:
        roles = infer(best[0].pairs, roles)
    r.role_info = {side: {p.net: role(p.net, side, roles) for p in pins}
                   for side, pins in (('host', host), ('module', [*mod, *cut]))}
    host_size, mod_size = sum(not p.keyed for p in host), len(mod)
    need = min(host_size, mod_size)
    if need < 2:
        r.head = '插不进去：防呆标记生效后少于两对可接触的引脚。'
        return r
    if full < need:
        r.head = f'插不进去：最多只有 {full}/{need} 个脚能对上孔，请检查针距和排距。'
        return r
    if not best:
        r.status = 'incompatible'
        r.head = '找不到满足指定方向和脚对的完整插法，请核对 --expect、--face、--turn 和针距。'
        return r
    (r.pose, r.issues), wrong, _ = analyse(host, mod, max_shift, roles=roles, **criteria)
    level = worst(r.issues)
    r.notes = [f'[{LABEL[i.level] if i.level >= NOGND else "请确认"}] {i.text}'
               for i in r.issues if level < NOGND or i.level >= NOGND]
    if level >= NOGND and not r.pose.flip and any(p.flip and len(p.pairs) == full and lv < NOGND for lv, _, p, _ in wrong):
        r.notes.append('另一面配对更接近预期，请检查模块脚位是否画成镜像。')
    stacked = not required and flip is None and stacked_connectors(host, mod)
    alternatives = [lv for lv, _, p, issues in wrong if len(p.pairs) == full and (flip is None or p.flip == flip)
                    and (turn is None or abs(p.turn - 1j ** (turn // 90)) < 0.05)
                    and (not stacked or p.flip == r.pose.flip) and constrained <= pair_ids(p.pairs)
                    and (required or (lv, len(issues)) == (level, len(r.issues)))]
    r.ambiguous = bool(alternatives)
    partial = host_size != mod_size and (not required or full != mod_size)
    inferred_flip = r.pose.flip and not r.explicit and reference_face is None
    if r.ambiguous:
        r.notes.append('有多个完整插法满足当前条件，请增加 --expect 脚对或指定 --face。')
    if partial:
        r.notes.append(f'接口有 {host_size} 个可用孔和 {mod_size} 根针，请核对未配对的引脚。')
    if inferred_flip:
        r.notes.append('参考姿态是背面朝上，请确认装配方向或检查脚位镜像。')
    missing = [] if level >= NOGND else unpowered(r.pose.pairs, roles, allow_float)
    judged = r.issues                   # 防呆搜索只比较实际接触的判断，缺供电提示另算
    r.issues = sorted(judged + missing, key=lambda i: (i.level, i.text), reverse=True)
    r.notes += [f'[请确认] {i.text}' for i in missing]
    r.status = ('incompatible' if min([level, *alternatives]) >= NOGND else
                'unconfirmed' if r.issues or r.ambiguous or partial or inferred_flip else 'confirmed')
    r.pose_label = ('候选姿态' if r.ambiguous else '预期插法' if r.explicit or reference else '推定插法')
    header = '参考插法存在严重冲突' if r.status == 'incompatible' else r.pose_label
    r.head = f'{header}：模块{"背面朝上" if r.pose.flip else "正面朝上"}，{full}/{need} 脚对上'
    angle = round(math.degrees(cmath.phase(r.pose.turn)), 1) % 360
    r.head += f'，相对输入坐标旋转 {angle:g}°' + ('（指定）' if turn is not None else '（推定）')
    if r.status == 'incompatible':
        if audit:
            r.notes.append('当前参考接线存在严重冲突，未进行网格扩展检查。')
        return r

    if all(p.num.isdigit() for p in host + mod):
        apart = lambda p: sum(abs(int(h.num) - int(m.num)) for h, m in p.pairs)
        trap = [issues for lv, _, p, issues in wrong if lv >= RISK and p.flip == r.pose.flip
                and len(p.pairs) == full and 2 * apart(p) < apart(r.pose)]
        if trap:
            r.notes.append(f'注意：两边的 1 脚不在同一头，照着 1 脚对 1 脚插会出问题。{trap[0][0].text}')
    r.wrong = wrong
    r.code = 1 if r.status == 'unconfirmed' or any(lv > OK for lv, *_ in wrong) else 0
    clear = sum(lv == OK for lv, *_ in wrong)
    r.summary = f'可能的插错方式：{len(wrong)} 种' + (f'，其中 {clear} 种未见异常' if clear else '')
    if burn_count(wrong) and not reference and not (r.ambiguous or partial or inferred_flip or level >= RISK):
        r.keys, r.simulated, r.search = keying(host, mod, (r.pose, judged), wrong, max_shift,
                                              roles=roles, required=anchors, aliases=aliases, redundant=key_redundant)
        tip = ('可以在设计里预留一个两边都不接的针位，或换带防呆结构的插座（如 XH、牛角座）；'
               '确认载流够用时，可加 --key-redundant 允许用重复的地、电源或信号脚。')
        if r.keys:
            # 写回后复查的正插也会带上缺供电提示，模拟的等级要按同一口径算，否则副本复查会误判不一致
            left = [p for p in r.pose.pairs if p not in r.keys]
            r.simulated = (*r.simulated[:2], max(r.simulated[2], worst(unpowered(left, roles, allow_float))))
            holes, cuts = zip(*r.keys)
            names = lambda pins: '、'.join(f'{p.ref}.{p.num}' for p in pins)
            r.advice = [f'建议：堵住主板 {names(holes)} 的孔，剪掉模块 {names(cuts)} 的针，'
                        f'模型中高风险插法由 {burn_count(wrong)} 种降到 {r.simulated[1]} 种',
                        f'比较 {r.search["candidates"]} 个防呆方案，完整复算 {r.search["tested"]} 个，'
                        f'{r.search["verified"]} 个保留预期连接并降低高风险。']
            pending = r.search['other_warnings']
            if pending:
                r.advice.append(f'实施后另有 {len(pending)} 种错插需要复核：' + '、'.join(pending))
            spare = [h for h, m in r.keys if h.net and m.net]
            if spare:
                r.advice.append(f'{names(spare)} 是冗余的 {"、".join(sorted({p.net for p in spare}))} 脚，剪之前请确认剩下的脚载流够用')
            # 解析时只连一个焊盘的网络也算没接线，图纸上空着不代表实物上没用
            r.advice.append('动手前请对照实物，确认要剪的针、要堵的孔确实没有用到。')
            if r.simulated[1] and not key_redundant:
                r.advice.append('只用两边都没接线的脚挡不全。' + tip)
            # 独立穷举（不设错位上限）显示：错得更远、只插进几根针时仍可能接触，见 README「模型边界」
            r.advice.append(f'上述数字只统计最多错 {max_shift} 个针距的范围。横插或只插入少数几根针时仍可能接触，请核对机械限位。')
        else:
            reason = (f'比较 {r.search["candidates"]} 个候选，完整复算 {r.search["tested"]} 个，均未同时通过接线与风险验证。'
                      if r.search['tested'] else f'比较 {r.search["candidates"]} 个候选，都挡不住原有的高风险插法。'
                      if r.search['candidates'] else '没有可调整且能影响高风险插法的脚对。')
            r.advice = [reason, '可以考虑带防呆结构的接插件（如 XH、牛角座）。' if key_redundant else tip]
    if audit:
        label = '防呆副本' if r.model_keys else '当前接口'
        r.audits.append(audit_grid(host, mod, pair_ids(r.pose.pairs), roles, aliases, label))
        if r.keys:
            fixed_host, fixed_mod, _ = keyed_pose(host, mod, r.pose, r.keys, max_shift)
            r.audits.append(audit_grid(fixed_host, fixed_mod, r.simulated[0], roles, aliases, '按建议模拟'))
        if any(lv > OK for lv, *_ in r.audits[0].rows):
            r.code = 1
    return r


# ---------- 写回嘉立创EDA ----------

def lceda(*args):
    """调用嘉立创EDA 的命令行，返回结果。"""
    exe = os.environ.get('LCEDA_PRO') or shutil.which('lceda-pro')
    if not exe:
        raise InputError('找不到 lceda-pro。请安装嘉立创EDA 专业版 V4.1.118 以上，或用环境变量 LCEDA_PRO 指定它的路径')
    command = ' '.join(args[:2]) if args[0] == 'session' else args[0]
    timeout = int(args[args.index('--timeout') + 1]) / 1000 + 30 if '--timeout' in args else 90
    try:
        process = subprocess.run([exe, *args], capture_output=True, encoding='utf-8', errors='replace', timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raise EdaTimeout(f'嘉立创EDA {command} 等待 {timeout:g} 秒后超时') from error
    except OSError as error:
        raise InputError(f'无法启动嘉立创EDA {command}：{error}') from error
    for line in reversed(process.stdout.splitlines()):
        if not line.lstrip().startswith('{'):
            continue
        try:
            reply = json.loads(line)
        except ValueError:
            continue
        if not isinstance(reply, dict) or type(reply.get('ok')) is not bool:
            continue
        if not reply['ok']:
            detail = reply.get('error')
            code = detail.get('code') if isinstance(detail, dict) else str(detail).partition(' ')[0]
            error_type = EdaTimeout if code == 'REQUEST_TIMEOUT' else InputError
            raise error_type(f'嘉立创EDA {command} 报错：{detail}')
        if process.returncode == 0:
            return reply.get('value')
        break
    detail = (process.stderr.strip() or process.stdout.strip())[:200]
    raise InputError(f'嘉立创EDA {command} 返回异常（退出码 {process.returncode}）：{detail or "无输出"}')


def check_session(session, expected_pcbs):
    """先确认临时会话真的载入了目标 PCB。此阶段只读，失败时不调用写入脚本。"""
    start = time.monotonic()
    for attempt in (1, 2):
        try:
            result = lceda('invoke', '--session', session, '--code-file', str(Path(__file__).with_name('ready.js')),
                           '--timeout', '60000')
            break
        except InputError as error:
            if attempt == 1 and isinstance(error, EdaTimeout):
                print('  工程只读预检超时，在同一会话再检查一次，尚未写入本工程。', flush=True)
                continue
            raise InputError(f'工程只读预检失败（第 {attempt} 次），尚未执行本工程的写入：{error}') from error
    if not isinstance(result, dict) or not isinstance(result.get('pcbs'), list) or not expected_pcbs or not all(
            uuid in result['pcbs'] for uuid in expected_pcbs):
        raise InputError('工程只读预检未找到目标 PCB，尚未执行本工程的写入')
    return {'attempts': attempt, 'elapsed_seconds': round(time.monotonic() - start, 2),
            'project_ms': result.get('projectMs'), 'tree_ms': result.get('treeMs')}


def verify_write_back(root, path, uuid, parts, result):
    """关闭会话后，从磁盘工程核对两份属性和丝印。"""
    if not isinstance(result, dict) or any(type(result.get(name)) is not int for name in ('before', 'after')):
        raise InputError(f'{path.name} 缺少完整 DRC 结果')
    if not 0 <= result['after'] <= result['before']:
        raise InputError(f'{path.name} 的 DRC 违规增加：{result["before"]} → {result["after"]}')
    receipt = result.get('receipt')
    if not isinstance(receipt, list) or len(receipt) != len(parts):
        raise InputError(f'{path.name} 缺少防呆标记的写入记录')

    pcb = documents(path.read_text(encoding='utf-8')).get(('PCB', uuid), {})
    pages = {}
    for page_path in (root / 'sch').rglob('*.esch2'):
        pages.update((page_id, doc) for (kind, page_id), doc in documents(page_path.read_text(encoding='utf-8')).items()
                     if kind == 'SCH_PAGE')

    def property_value(doc, primitive):
        comp = doc.get(('COMPONENT', primitive))
        if comp is None:
            return None
        return next((item['value'] for (kind, _), item in doc.items()
                     if kind == 'ATTR' and item['parentId'] == primitive and item['key'] == KEY),
                    (comp.get('attrs') or {}).get(KEY))

    seen = set()
    for item in receipt:
        ref = item['ref']
        if ref in seen or ref not in parts or not set(parts[ref]) <= set(item['nums']):
            raise InputError(f'{path.name} 的防呆脚写入记录不一致：{ref}')
        seen.add(ref)
        value = ','.join(item['nums'])
        if property_value(pcb, item['pcbId']) != value:
            raise InputError(f'PCB 防呆脚未落盘：{path.name} {ref}')
        if property_value(pages.get(item['page'], {}), item['schId']) != value:
            raise InputError(f'原理图防呆脚未落盘：{path.name} {ref}')
        if len(item['silk']) != len(item['nums']) or any(
                pcb.get(('STRING', silk_id), {}).get('text') != 'KEY' for silk_id in item['silk']):
            raise InputError(f'PCB 防呆丝印未落盘：{path.name} {ref}')


def publish_detached(detached, out):
    """Windows 有时也会短暂占用刚复制的目录。只等目录释放，绝不重跑 EDA。"""
    for delay in (0.1, 0.25, 0.5, 1, None):
        if out.exists() or out.is_symlink():
            raise InputError(f'{out} 已存在，为免覆盖请换个位置')
        try:
            detached.rename(out)
            return
        except PermissionError as error:
            if getattr(error, 'winerror', None) not in (5, 32, 33) or delay is None:
                raise
            print(f'  发布副本目录受阻，{delay} 秒后再试重命名，不重复写入工程。', flush=True)
            time.sleep(delay)


def write_back(out, marks, *, finalize=None):
    """暂存并校验工程，成功后发布，返回 {原文件: 发布的副本文件}。

    finalize(stage, copied, changes) 可补充副本并复查。copied 指向暂存文件，
    changes 每条含发布后的 path、parts 和 DRC before/after。
    """
    from tempfile import TemporaryDirectory

    out = Path(out)
    if out.exists() or out.is_symlink():
        raise InputError(f'{out} 已存在，为免覆盖请换个位置')
    if not marks:
        raise InputError('两块板都是引脚表，没有嘉立创EDA 工程可以写回')

    destination = out.resolve()
    projects, manifests, sources = {}, {}, {}
    for original, parts in marks:
        path = original.resolve()
        root = path.parent.parent
        if path.suffix.lower() != '.epcb2' or not path.is_file() or path.parent.name.lower() != 'pcb':
            raise InputError(f'{original} 不在 .eprj3 工程的 pcb 目录里，没法写回')
        if root == destination or root in destination.parents:
            raise InputError(f'{out} 在原工程里面，请换到工程外面')
        if root not in manifests:
            files = list(root.glob('*.eprj3'))
            if len(files) != 1:
                raise InputError(f'{root} 需要恰好一个 .eprj3 工程文件才能写回')
            manifests[root] = files[0].name
        sources[original] = path
        combined = projects.setdefault(root, {}).setdefault(path, {})
        for ref, nums in parts.items():
            combined[ref] = list(dict.fromkeys(combined.get(ref, []) + list(nums)))

    lceda('doctor')
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.misplug-', dir=out.parent) as temp:
        stage = Path(temp).resolve() / 'project'
        stage.mkdir()
        destinations, changes = {}, []
        for root, boards in projects.items():
            copy = stage / root.name
            n = 2
            while copy.exists():
                copy = stage / f'{root.name}-{n}'
                n += 1
            shutil.copytree(root, copy)
            project = (copy / manifests[root]).as_posix()
            opened = lceda('open', '--path', project, '--headless', 'true')
            if not isinstance(opened, dict) or not opened.get('sessionId'):
                raise InputError('嘉立创EDA 未返回工程会话编号')
            session = str(opened['sessionId'])
            checks = []
            failure = None
            try:
                targets = []
                for path, parts in boards.items():
                    saved = copy / path.relative_to(root)
                    uuids = [u for kind, u in documents(saved.read_text(encoding='utf-8')) if kind == 'PCB']
                    if len(uuids) != 1:
                        raise InputError(f'{path} 需要恰好一个 PCB 文档才能写回')
                    targets.append((saved, uuids[0], parts))
                    destinations[path] = saved
                timing = check_session(session, [uuid for _, uuid, _ in targets])
                print(f'  工程只读预检通过，耗时 {timing["elapsed_seconds"]} 秒，开始写入副本。', flush=True)
                for saved, uuid, parts in targets:
                    done = lceda('invoke', '--session', session, '--code-file', str(Path(__file__).with_name('fix.js')),
                                 '--args', json.dumps({'uuid': uuid, 'parts': parts, 'attr': KEY}), '--timeout', '180000')
                    checks.append((saved, uuid, parts, done))
            except BaseException as error:
                failure = error
                raise
            finally:
                try:
                    lceda('session', 'close', '--session', session, '--destroy', 'true')
                except InputError as close_error:
                    try:
                        lceda('session', 'abort', '--session', session)
                    except InputError as abort_error:
                        raise InputError(f'{close_error}；终止临时会话也失败：{abort_error}') from failure or abort_error
                    if failure is None:
                        raise

            for saved, uuid, parts, done in checks:
                verify_write_back(copy, saved, uuid, parts, done)
                changes.append({'path': out / saved.relative_to(stage), 'parts': parts,
                                'before': done['before'], 'after': done['after']})

        copied = {source: destinations[path] for source, path in sources.items()}
        if finalize is not None:
            finalize(stage, copied, changes)
        published = {source: out / saved.relative_to(stage) for source, saved in copied.items()}
        if out.exists() or out.is_symlink():
            raise InputError(f'{out} 已存在，为免覆盖请换个位置')
        try:
            stage.rename(out)
        except PermissionError:
            if os.name != 'nt' or out.exists() or out.is_symlink():
                raise
            # Windows 上 EDA 关闭会话后可能仍短暂占用工程目录。
            detached = Path(temp) / 'publish'
            shutil.copytree(stage, detached)
            publish_detached(detached, out)

    for change in changes:
        if change['before'] is not None:
            mark_text = '；'.join(f'{ref} 防呆脚 {",".join(nums)}' for ref, nums in change['parts'].items())
            print(f'  {change["path"]}：{mark_text}；DRC 错误 {change["before"]} → {change["after"]}')
    return published


# ---------- 命令行 ----------

class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise InputError(message)


def parse_roles(items, host, mod):
    roles = dict(ROLES)
    nets = {'host': {p.net for p in host}, 'module': {p.net for p in mod}}
    for item in items:
        name, eq, val = (s.strip() for s in item.partition('='))
        side, sep, net = name.partition(':')
        scoped = sep and side in nets
        net = net if scoped else name
        valid = nets[side] if scoped else nets['host'] | nets['module']
        if not eq or not net or net not in valid:
            raise InputError(f'--role {item} 未指定可识别的网络，示例：--role module:VMOT=12V')
        val = val.upper()
        match = re.fullmatch(r'([-−－]?)(\d+(?:\.\d+)?)V', val)
        voltage = (-1 if match[1] else 1) * float(match[2]) if match else None
        if not (val in ('GND', 'SIG', 'PWR') or voltage is not None and math.isfinite(voltage)):
            raise InputError(f'--role {item} 的角色应为 GND、SIG、PWR 或电压如 5V、-12V')
        key = (side, net) if scoped else net
        roles[key] = ('PWR', voltage) if match else (val, None)
    return roles


def parse_expected(items, host, mod):
    pairs = []
    for item in items:
        h, eq, m = (s.strip() for s in item.partition('='))
        choices = [[pin_id(p) for p in pins if ref in (p.num, f'{p.ref}.{p.num}')]
                   for ref, pins in ((h, host), (m, mod))]
        if not eq or any(len(side) != 1 for side in choices):
            raise InputError(f'--expect {item} 需要两侧各一个明确的引脚，示例：--expect J2.1=J1.2')
        pairs.append((choices[0][0], choices[1][0]))
    if any(len(set(side)) != len(pairs) for side in zip(*pairs)):
        raise InputError('--expect 中一个引脚只能对应一个引脚')
    return tuple(pairs)


def parse_aliases(items, host, mod, roles):
    """--alias 主板网络=模块网络：两边名字不同，但已核对是同一根信号。只认写明的完整名字，不做模糊匹配。"""
    pairs = set()
    for item in items:
        h, eq, m = (s.strip() for s in item.partition('='))
        if not eq or h not in {p.net for p in host if p.net} or m not in {p.net for p in mod if p.net}:
            raise InputError(f'--alias {item} 需要主板和模块上各一个存在的网络名，示例：--alias SHT_SDA=GPIO6')
        if role(h, 'host', roles)[0] != 'SIG' or role(m, 'module', roles)[0] != 'SIG':
            raise InputError(f'--alias {item} 只用于信号名；电源、地请用 --role 指定')
        pairs.add((h, m))
    return frozenset(pairs)


def print_result(r):
    print('\n  '.join([r.head, *r.notes]))
    if r.summary:
        print('\n' + r.summary)
    for lv, name, _, issues in r.wrong:
        if lv > OK:
            print(f'  [{LABEL[lv]}] {name}：{issues[0].text}')
    if r.advice:
        print('\n' + '\n  '.join(r.advice))
    for audit in r.audits:
        print('\n网格扩展检查 · ' + audit.summary)
        example = next((row for row in audit.rows if row[0] == BURN and row[1] in (90, 270)), None)
        if example:
            _, angle, pose, reason = example
            print(f'  例如模块{"背面" if pose.flip else "正面"}朝上转 {angle}°，接触 {len(pose.pairs)} 对脚，{reason}')
    print('\n识别结果，可用 --role 指定：')
    for side, label in (('host', '主板'), ('module', '模块')):
        nets = r.role_info[side]
        power = ' '.join(f'{n}({"电压待确认" if v is None else f"{v:g}V"})'
                         for n, (k, v) in sorted(nets.items()) if k == 'PWR') or '无'
        ground = ' '.join(sorted(n for n, (k, _) in nets.items() if k == 'GND')) or '无'
        signal = ' '.join(sorted(n for n, (k, _) in nets.items() if k == 'SIG')) or '无'
        print(f'  {label} 电源 {power} | 地 {ground} | 信号 {signal}')


def check_boards(host, mod, criteria, *, removed=(), **reference):
    cut = [p for p in mod if p.keyed] + list(removed)
    active = [p for p in mod if not p.keyed]
    return examine(host, active, cut=cut, **criteria, **reference)


def fix_and_recheck(out, boards, before, criteria):
    holes, cuts = zip(*before.keys)
    edits = defaultdict(lambda: defaultdict(list))
    for (path, _), pins in zip(boards, (holes, cuts)):
        if path.suffix != '.csv':
            for p in pins:
                edits[path][p.ref].append(p.num)
    module_path, _ = boards[1]
    after, completed = None, ()
    expected, limit, previous_level = before.simulated
    verified_roles = {(side, net): value for side, nets in before.role_info.items() for net, value in nets.items()}
    recheck = {**criteria, 'roles': verified_roles}

    def finalize(stage, copied, changes):
        nonlocal after, completed
        removed = ()
        if module_path.suffix == '.csv':
            copied[module_path] = stage / module_path.name
            removed = cuts
            nums = {p.num for p in cuts}
            with module_path.open(encoding='utf-8-sig', newline='') as f, copied[module_path].open('w', encoding='utf-8', newline='') as g:
                rows = csv.DictReader(f)
                table = csv.DictWriter(g, rows.fieldnames)
                table.writeheader()
                table.writerows(row for row in rows if row['num'].strip() not in nums)
            changes.append(dict(path=out / module_path.name, parts={module_path.stem: sorted(nums)}, before=None, after=None))
        host, mod = (read(str(copied[p]) + ('@' + ','.join(refs) if refs else '')) for p, refs in boards)
        after = check_boards(host, mod, recheck, removed=removed, reference=expected, reference_face=before.pose.flip)
        if (after.code == 2 or not after.pose or pair_ids(after.pose.pairs) != expected
                or burn_count(after.wrong) != limit or worst(after.issues) > previous_level):
            raise InputError('副本复查与预期的脚对或高风险姿态不一致，防呆方案未发布')
        if before.audits:
            def connections(group):
                return {pair_ids(pose.pairs): level for level, _, pose, _ in group.rows}
            if not after.audits or connections(before.audits[-1]) != connections(after.audits[0]):
                raise InputError('副本网格扩展检查与防呆模拟的脚对或风险等级不一致，防呆方案未发布')
        completed = changes

    write_back(out, list(edits.items()), finalize=finalize)
    return after, completed


def main(argv=None):
    ap = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('host', help='主板，如 底板.eprj3@J1,J2')
    ap.add_argument('module', nargs='?', help='插上去的板，省略时用主板接口作为假想模块')
    ap.add_argument('--role', action='append', default=[], metavar='[SIDE:]网络=角色',
                    help='指定网络角色，如 VMOT=12V、host:VCC=5V、module:VEE=-5V，可重复')
    ap.add_argument('--expect', action='append', default=[], metavar='主板脚=模块脚',
                    help='指定必须配对的引脚，如 J2.1=J1.2，可重复；只定位置，两边的名字照常核对')
    ap.add_argument('--alias', action='append', default=[], metavar='主板网络=模块网络',
                    help='两边名字不同、但已核对是同一根信号，如 SHT_SDA=GPIO6，可重复；只用于信号名')
    ap.add_argument('--key-redundant', action='store_true',
                    help='防呆也可剪重复的地、电源、信号脚（剪之前确认载流）。默认只用两边都没接线的脚，只有一边接线的脚始终不用')
    ap.add_argument('--allow-float', action='append', default=[], metavar='模块网络',
                    help='模块的这路电源允许不接主板（另有供电或是输出脚），不再提示缺供电，可重复')
    ap.add_argument('--face', choices=('front', 'back'), help='指定模块正面或背面朝上')
    ap.add_argument('--turn', type=int, choices=(0, 90, 180, 270),
                    help='与 --face 同用，锁定参考装配角度。背面先反转 y，再相对输入坐标逆时针旋转')
    ap.add_argument('--max-shift', type=int, default=1, help='最多考虑错几个针距，默认 1')
    ap.add_argument('--audit-grid', action='store_true', help='另查正交排针的所有整格平移和横插，保留常规范围选出的防呆方案')
    ap.add_argument('--html', type=Path, metavar='文件', help='生成检查报告，可包含写回前后两阶段')
    ap.add_argument('--fix', type=Path, metavar='目录', help='通过嘉立创EDA 将防呆方案写入工程副本并复查')
    args = ap.parse_args(argv)
    if args.max_shift < 0:
        raise InputError('--max-shift 需要非负整数')
    if args.html and args.html.suffix.lower() != '.html':
        raise InputError('--html 需要扩展名为 .html 的文件')

    specs = (args.host, args.module) if args.module else (args.host,)
    boards = [(path.resolve(), refs) for path, refs in map(locate, specs)]
    if args.fix and (len(boards) != 2 or boards[0][0].suffix != '.epcb2' or boards[1][0].suffix not in ('.epcb2', '.csv')):
        raise InputError('--fix 需要明确指定主板 .eprj3 内的 PCB，以及模块 PCB 或引脚 CSV')
    if args.fix and boards[0][0] == boards[1][0] and set(boards[0][1]) & set(boards[1][1]):
        raise InputError('--fix 需要两个独立的插接端，主板和模块不能是同一 PCB 上的同一器件')

    host = read(args.host)
    mod = read(args.module) if args.module else host
    roles = parse_roles(args.role, host, mod)
    unknown = set(args.allow_float) - {p.net for p in mod if p.net}
    if unknown:
        raise InputError(f'--allow-float 需要模块上存在的网络名，没有 {"、".join(sorted(unknown))}')
    criteria = dict(max_shift=args.max_shift, roles=roles, aliases=parse_aliases(args.alias, host, mod, roles),
                    required=parse_expected(args.expect, host, mod), face=args.face, turn=args.turn, audit=args.audit_grid,
                    key_redundant=args.key_redundant, allow_float=frozenset(args.allow_float))
    result = check_boards(host, mod, criteria)
    print_result(result)
    after, changes = None, ()
    if args.fix:
        if not result.keys:
            print('\n当前检查没有可写回的防呆方案。')
        else:
            print('\n写入防呆标记并复查工程副本…', flush=True)
            after, changes = fix_and_recheck(args.fix, boards, result, criteria)
            for change in changes:
                if change['before'] is None:
                    print(f'  {change["path"]}：已在模型引脚表移除 {"、".join(next(iter(change["parts"].values())))}')
            print('\n复查副本（按防呆已实施计算）：')
            print_result(after)
    if args.html:
        import report
        title = ' ← '.join(f'{p.stem} {",".join(refs)}'.strip() for p, refs in boards)
        args.html.write_text(report.page(title, result, after=after, changes=changes), encoding='utf-8')
        print(f'\n网页报告：{args.html}')
    return after.code if after else result.code


if __name__ == '__main__':
    try:
        for stream in (sys.stdout, sys.stderr):
            stream.reconfigure(encoding='utf-8')
        sys.exit(main())
    except (InputError, OSError) as e:
        print(f'错误：{e}', file=sys.stderr)
        sys.exit(3)
