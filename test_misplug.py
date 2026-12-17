"""python test_misplug.py        不需要安装嘉立创EDA"""
import contextlib
import io
import os
import re
import sys
import tempfile
from collections import Counter
from itertools import combinations
from pathlib import Path
from unittest.mock import patch

import misplug
from misplug import BURN, MISWIRED, NOGND, OK, RISK, UNSURE, Pin, analyse, documents, examine, judge, keying, pcb_pins, poses, read

CASES = Path(__file__).with_name('cases')
PCB = CASES / 'misplug-demo' / 'pcb'
BASE, MCU1, MCU2 = (PCB / f'{n}_pcb.epcb2' for n in ('base', 'mcu_v1', 'mcu_v2'))


def header(*nets, pitch=2.54, at=0):
    return [Pin('J1', str(i + 1), n, at + i * pitch) for i, n in enumerate(nets)]


def run(*argv):
    misplug.ROLES.clear()
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = misplug.main(list(argv))
    return code, out.getvalue()


def test_bottom_layer_is_mirrored_along_y():
    # 官方规范没写底层规则；43 个真实底层器件反推出先沿 Y 镜像再旋转，想当然的 X 镜像会差 180°
    log = '\n'.join([
        '{"type":"DOCHEAD"}||{"docType":"FOOTPRINT","uuid":"f"}|',
        '{"type":"PAD","ticket":1,"id":"a"}||{"num":"1","centerX":100,"centerY":50}|',
        '{"type":"PAD","ticket":1,"id":"b"}||{"num":"2","centerX":0,"centerY":0}|',
        '{"type":"PAD","ticket":2,"id":"b"}||{"num":"2","centerX":300,"centerY":0}|',     # 新 ticket 覆盖旧的
        '{"type":"PAD","ticket":3,"id":"c"}||{"num":"3","centerX":1,"centerY":1}|',
        '{"type":"PAD","ticket":4,"id":"c"}||""|',                                        # 已删除
        '{"type":"DOCHEAD"}||{"docType":"PCB","uuid":"p"}|',
        '{"type":"COMPONENT","ticket":1,"id":"c1"}||{"x":1000,"y":2000,"angle":90,"layerId":2,"attrs":{"防呆脚":"2"}}|',
        '{"type":"ATTR","ticket":1,"id":"c1x"}||{"parentId":"c1","key":"Designator","value":"J1"}|',
        '{"type":"ATTR","ticket":1,"id":"c1y"}||{"parentId":"c1","key":"Footprint","value":"f"}|',
        r'{"type":"PAD_NET","ticket":1,"id":"[\"PAD_NET\",\"c1\",\"1\",\"a\"]"}||{"padNet":"GND"}|',
        r'{"type":"PAD_NET","ticket":1,"id":"[\"PAD_NET\",\"c1\",\"2\",\"b\"]"}||{"padNet":"GND"}|'])
    [(_, pins)] = pcb_pins(documents(log))
    got = [(p.ref, p.num, p.net, round(p.at.real / misplug.MIL), round(p.at.imag / misplug.MIL)) for p in pins]
    assert got == [('J1', '1', 'GND', 1050, 2100), ('J1', '2', 'GND', 1000, 2300)], got
    assert [p.keyed for p in pins] == [False, True]                      # 防呆标记读得回来


def test_pose_counts():
    n = lambda pins, **k: len(poses(pins, pins, **k)[0])
    row = header('A', 'B', 'C', 'D')
    assert n(row, max_shift=0) == 2            # 正插、转 180°；单排翻面与转向等效，不重复计
    assert n(row) == 6                         # 各自再左右错一位
    double = header(*'ABCDE') + header(*'FGHIJ', at=2.54j)
    assert n(double, max_shift=0) == 4         # 双排翻面与转向不等效
    assert n(double) == 20                     # 各自再上下左右错一位


def test_single_row_keeps_both_faces_when_requested():
    row = header('A', 'B', 'C', 'D')
    found, _ = poses(row, row, max_shift=0, include_faces=True)
    assert Counter(p.flip for p in found) == {False: 2, True: 2}


def test_one_pin_per_hole_and_degenerate_geometry():
    holes = header('A', 'B', pitch=1)
    needles = [p._replace(at=at) for p, at in zip(header('A', 'B', 'C'), (0, 0.35, 1))]
    assert not poses(holes, needles, max_shift=0)[0]   # 两根针挤在同一个孔，不能报为 3/2 脚
    assert not poses(holes, needles[:1])[0]
    assert not poses(holes, [needles[0], needles[1]._replace(at=0)])[0]
    assert not poses(holes, [needles[0], needles[1]._replace(at=float('inf'))])[0]
    assert not poses(header('A', 'B', pitch=0.35), needles)[0]

    # A flexible candidate can take the other hole to leave room for the constrained pin.
    assert misplug.match_pins(((0, False), (0.6, False)), (0.25, 0), 0.6) == [(1, 0), (0, 1)]


def test_row_spacing_mismatch_is_reported():
    narrow = header(*'ABCD') + header(*'EFGH', at=22.86j)
    wide = header(*'ABCD') + header(*'EFGH', at=25.4j)
    assert analyse(narrow, narrow)[2] == 8
    assert analyse(narrow, wide)[2] == 4


def test_consequences():
    def level(a, b):
        return misplug.worst(judge(misplug.Pose(False, 1, 0, list(zip(header(*a), header(*b))))))
    assert level(['GND', '3V3', 'SDA'], ['GND', '3V3', 'SDA']) == OK
    assert level(['GND', '3V3'], ['3V3', 'GND']) == BURN
    assert level(['GND', '5V'], ['GND', '3V3']) == BURN
    assert level(['GND', '5V'], ['GND', 'SDA']) == BURN
    assert level(['GND', '3V3'], ['GND', 'SDA']) == RISK
    assert level(['3V3', 'SDA'], ['3V3', 'SDA']) == NOGND
    assert level(['GND', '3V3', 'SCL', 'SDA'], ['SDA', 'SCL', 'VCC', 'GND']) == NOGND
    assert level(['GND', 'VCC'], ['GND', '5V']) == UNSURE                # VCC 到底几伏，不能替人猜
    assert level(['TX', 'RX'], ['RX', 'TX']) == OK and level(['TX', 'RX'], ['TX', 'RX']) > OK
    assert level(['GND', 'VIN'], ['GND', 'VBAT']) == UNSURE
    assert level(['GND', 'SDA', ''], ['GND', '', 'SDA']) == MISWIRED     # 信号跑到了悬空脚上
    # 没有一对脚直接短路，但经由模块的同一网络把主板电源和地连到了一起
    assert level(['GND', '3V3'], ['X', 'X']) == BURN


def test_roles():
    for net, want in {'GND': ('GND', None), 'AGND': ('GND', None), 'BAT-': ('GND', None), '3V3': ('PWR', 3.3),
                      '+5V': ('PWR', 5), '+3.3V': ('PWR', 3.3), 'VCC_1V8': ('PWR', 1.8), 'DRV3V3_AUX': ('PWR', 3.3), 'VCC12V': ('PWR', 12), '3.3V': ('PWR', 3.3), 'USB_VBUS': ('PWR', 5),
                      'VCC': ('PWR', None), 'SDA': ('SIG', None), '5V_EN': ('SIG', None), '': ('', None)}.items():
        assert misplug.role(net) == want, (net, misplug.role(net))


def test_negative_voltages_keep_their_sign():
    for net, want in {'-5V': -5, '−12V': -12, 'VCC_-12V': -12, '-3.3V': -3.3, 'LED-5V': 5, '+5V': 5}.items():
        assert misplug.role(net) == ('PWR', want), (net, misplug.role(net))
    def issues(a, b):
        return judge(misplug.Pose(False, 1, 0, list(zip(header(*a), header(*b)))))
    clash = issues(['GND', '+5V', 'GND'], ['GND', '-5V', 'GND'])      # 正负电源插反
    assert clash[0].level == BURN and clash[0].text.startswith('不同电压相连'), clash
    for rail in ('-12V', '-3.3V'):                                       # 负电压低于地，再小也会烧信号脚
        [issue] = issues(['GND', rail], ['GND', 'SDA'])
        assert issue.level == BURN and issue.text.startswith(f'{rail} 灌进信号脚'), issue
    pins = header('GND', 'VEE')
    assert misplug.parse_roles(['module:VEE=-5V'], pins, pins)[('module', 'VEE')] == ('PWR', -5)

def test_differential_pairs_keep_polarity():
    same = misplug.same
    assert same('USB_D+', 'USB_D+') and same('USB_D+', 'USB_DP') and same('+5V', '5V')
    assert not same('USB_D+', 'USB_D-') and not same('-5V', '5V')
    pins = lambda *nets: header('GND', *nets, 'GND')
    assert not judge(misplug.Pose(False, 1, 0, list(zip(pins('USB_D+', 'USB_D-'), pins('USB_D+', 'USB_D-')))))
    swapped = judge(misplug.Pose(False, 1, 0, list(zip(pins('USB_D+', 'USB_D-'), pins('USB_D-', 'USB_D+')))))
    assert [i.level for i in swapped] == [MISWIRED, MISWIRED], swapped           # 两根线都要报出来
    assert {h.num for i in swapped for h, _ in i.pairs} == {'2', '3'}

def test_missing_supply_only_checked_for_the_reference_pose():
    host, mod = header('GND', '', 'GND'), header('GND', '5V', 'GND')                # 底板根本没给模块供电
    r = examine(host, mod, 0, face='front', turn=0)
    assert r.code == 1 and any('模块的 5V 没接到主板' in note for note in r.notes), r.notes
    assert examine(host, mod, 0, face='front', turn=0, allow_float={'5V'}).code == 0
    assert not examine(header('GND', '', '5V', 'GND'), header('GND', '5V', '5V', 'GND'), 0, face='front', turn=0).notes
    r = examine(host, mod)                                                          # 错插只看实际接触，不单独报缺供电
    assert r.wrong and all('没接到主板' not in i.text for *_, issues in r.wrong for i in issues)
    # 缺供电又有防呆方案时，写回后复查（按参考脚对重查副本）的等级不能高于模拟，否则 --fix 会误判不一致
    board, plug = header('GND', '', '', '3V3', 'SDA'), header('GND', '5V', '', '3V3', 'SDA')
    r = examine(board, plug, face='front')
    assert r.keys and any('没接到主板' in note for note in r.notes), r.advice
    holes, cuts = zip(*r.keys)
    after = examine([p._replace(keyed=p in holes) for p in board], [p for p in plug if p not in cuts],
                    reference=r.simulated[0], reference_face=r.pose.flip, face='front')
    assert misplug.worst(after.issues) <= r.simulated[2] and misplug.burn_count(after.wrong) == r.simulated[1]
    with tempfile.TemporaryDirectory() as d:
        files = []
        for name, pins in (('host', host), ('module', mod)):
            files.append(str(Path(d, name + '.csv')))
            Path(files[-1]).write_text('num,net,x,y\n' + ''.join(f'{p.num},{p.net},{p.at.real},0\n' for p in pins), 'utf-8')
        args = (*files, '--face', 'front', '--turn', '0', '--max-shift', '0')
        assert run(*args)[0] == 1 and run(*args, '--allow-float', '5V')[0] == 0
        try:
            run(*args, '--allow-float', 'NOPE')
        except misplug.InputError:
            pass
        else:
            raise AssertionError('--allow-float 写错网络名要报错')

def test_keying_really_blocks_the_burning_poses():
    pins = header('GND', '3V3', 'SDA', '', '5V')
    best, wrong, _ = analyse(pins, pins)
    [(h, _)], simulation, stats = keying(pins, pins, best, wrong)
    assert simulation[1] == 0 and stats['tested'] == stats['verified'] == 1
    assert h.num == '4' and any(lv == BURN for lv, *_ in wrong)
    # 不用 keying 自己的算法复核：真的去掉那根针、堵上那个孔，再数一遍还剩几种
    left = [p for lv, _, p, _ in wrong if lv == BURN
            and not any(hh.num == '4' and mm.num != '4' for hh, mm in p.pairs)]
    assert not left


def test_keying_retains_required_pairs_and_a_recheckable_pose():
    host, mod = header('', '', 'GND'), header('GND', '3V3', '')
    best, wrong, _ = analyse(host, mod)
    expected, _ = best
    keys, simulation, _ = keying(host, mod, best, wrong)
    assert len(keys) == 1
    assert simulation[1] == 1   # 仍有风险，不能把部分改善当成全部消除
    assert keying(host, mod, best, wrong, required=misplug.pair_ids(expected.pairs))[0] == []

    fixed_host, fixed_mod, verified = misplug.keyed_pose(host, mod, expected, keys)
    assert len(fixed_mod) == 2 and sum(p.keyed for p in fixed_host) == 1
    assert verified.flip == expected.flip and set(verified.pairs) == set(expected.pairs) - set(keys)
    assert misplug.keyed_pose(host, mod, expected, expected.pairs[:2])[-1] is None


def test_keying_replays_offsets_even_if_full_reverse_is_blocked():
    pins = header('GND', '', '5V', 'GND')
    best, wrong, _ = analyse(pins, pins)
    # 只堵 2 号并剪去 2 号，反向错一位仍会把 3 号和 1 号接反。
    keep = misplug.pair_ids((best[0].pairs[0], best[0].pairs[3]))
    keys, simulation, stats = keying(pins, pins, best, wrong, required=keep)
    assert len(keys) == 1 and simulation[1] == 1 and stats['tested'] == 1
    host, mod, _ = misplug.keyed_pose(pins, pins, best[0], keys)
    assert frozenset([(pins[0], pins[2]), (pins[2], pins[0])]) in brute_force(host, mod)
    keys, simulation, stats = keying(pins, pins, best, wrong, redundant=True)
    assert len(keys) == 1 and simulation[1] == 1 and stats['candidates'] == 5 and stats['tested'] < 5


def test_keying_defaults_to_pins_unwired_on_both_sides():
    # 默认只用两边都没接线的脚；重复的地、电源要用户明确同意（--key-redundant），剪之前还得确认载流
    pins = header('GND', '', '5V', 'GND')
    best, wrong, _ = analyse(pins, pins)
    keys, _, stats = keying(pins, pins, best, wrong)
    assert [(h.num, m.num) for h, m in keys] == [('2', '2')] and stats['candidates'] == 1
    host, mod = header('', '', 'GND'), header('GND', '3V3', '3V3')                     # 只有一边空的始终不算
    best, wrong, _ = analyse(host, mod)
    assert keying(host, mod, best, wrong)[0] == [] == keying(host, mod, best, wrong, redundant=True)[0]
    mcu = (f'{BASE}@J2', f'{MCU2}@J1', '--face', 'front', '--expect', 'J2.1=J1.2', '--expect', 'J2.12=J1.11')
    text = run(*mcu)[1]
    assert '堵住主板 J2.7 的孔，剪掉模块 J1.8 的针，模型中高风险插法由 14 种降到 2 种' in text and '--key-redundant' in text
    text = run(*mcu, '--key-redundant')[1]                                              # 复现已发布的宣传片
    assert '堵住主板 J2.7、J2.2 的孔，剪掉模块 J1.8、J1.1 的针，模型中高风险插法由 14 种降到 0 种' in text
    assert '冗余的 GND 脚，剪之前请确认剩下的脚载流够用' in text
    text = run(f'{BASE}@J3,J4', f'{CASES}/a4988.csv', '--role', 'module:VMOT=12V', '--role', 'module:VDD=3.3V')[1]
    assert '建议：' not in text and '预留一个两边都不接的针位' in text


def brute_force(host, mod, radius=1):
    """不共用 misplug 的任何代码：把脚放到 2.54 mm 的格子上，穷举 8 种朝向和所有平移。"""
    def grid(pins):
        x0, y0 = min(p.at.real for p in pins), min(p.at.imag for p in pins)
        return [(round((p.at.real - x0) / 2.54), round((p.at.imag - y0) / 2.54), p) for p in pins]
    holes = {(x, y): p for x, y, p in grid(host)}
    found = {}
    for mirror in (1, -1):
        for a, b, c, d in ((1, 0, 0, 1), (0, -1, 1, 0), (-1, 0, 0, -1), (0, 1, -1, 0)):
            turned = [(a * x + b * y * mirror, c * x + d * y * mirror, p) for x, y, p in grid(mod)]
            hits = {}
            for dx in range(-max(x for x, _, _ in turned), 1 + max(x for x, _ in holes) - min(x for x, _, _ in turned)):
                for dy in range(-max(y for _, y, _ in turned), 1 + max(y for _, y in holes) - min(y for _, y, _ in turned)):
                    pairs = [(holes[x + dx, y + dy], p) for x, y, p in turned if (x + dx, y + dy) in holes]
                    if len(pairs) > 1:
                        hits[dx, dy] = frozenset(pairs)
            found[mirror, a, b] = hits
    def clear(pairs):
        return not any(h.keyed for h, _ in pairs)
    sizes = [len(v) for hits in found.values() for v in hits.values() if clear(v)]
    if not sizes:
        return set()
    full = max(len(v) for hits in found.values() for v in hits.values())
    deepest = max(sizes)
    def seat(pairs):
        return len(pairs) == full or (len(pairs) == deepest and clear(pairs))
    result = set()
    for hits in found.values():
        seats = [point for point, pairs in hits.items() if seat(pairs)]
        for (x, y), pairs in hits.items():
            if clear(pairs) and (radius is None or any((x-a)**2 + (y-b)**2 <= radius**2 for a, b in seats)):
                result.add(pairs)
    return result


def test_no_pose_is_missed():
    for a, b in ((f'{BASE}@J2', f'{MCU1}@J1'), (f'{BASE}@J2', f'{MCU2}@J1'), (f'{BASE}@J3,J4', f'{CASES}/a4988.csv'),
                 (f'{BASE}@J6', f'{CASES}/oled_gnd.csv'), (f'{BASE}@J2', f'{BASE}@J2')):
        host, mod = read(a), read(b)
        want, got = brute_force(host, mod), {frozenset(p.pairs) for p in poses(host, mod)[0]}
        assert got == want and len(got) > 5, (a, b, len(got), len(want))
        host = [p._replace(keyed=p.num == '2') for p in host]            # 堵一个孔再比一次
        assert {frozenset(p.pairs) for p in poses(host, mod)[0]} == brute_force(host, mod)


def test_demo_keys_block_each_original_burn_and_preserve_reference():
    import report
    anchors = {(('J2', '1'), ('J1', '2')), (('J2', '12'), ('J1', '11'))}
    for refs, source, count, kept, options, stop in (
            ('J2', f'{MCU2}@J1', 14, 10, dict(face='front', required=anchors, key_redundant=True), '堵住 J2.7 会挡住 J1.5'),
            ('J3,J4', f'{CASES}/a4988.csv', 10, 15, dict(roles={'VMOT': ('PWR', 12), 'VDD': ('PWR', 3.3)}, key_redundant=True),
             '堵住 J4.2 会挡住 a4988.L7')):
        host, mod = read(f'{BASE}@{refs}'), read(source)
        r = examine(host, mod, **options)
        assert misplug.burn_count(r.wrong) == count and r.simulated[1] == 0
        holes, cuts = map(set, zip(*r.keys))
        for level, label, pose, issues in r.wrong:
            if level == BURN:
                assert any(h in holes and m not in cuts for h, m in pose.pairs), label
                if label == '转 180°':
                    assert stop in report.card(r, level, label, pose, issues)
        fixed_host = [p._replace(keyed=p in holes) for p in host]
        fixed_mod = [p for p in mod if p not in cuts]
        wanted = frozenset(r.pose.pairs) - set(r.keys)
        actual = brute_force(fixed_host, fixed_mod)
        assert len(wanted) == kept and wanted in actual
        assert len(actual) == (4 if refs == 'J2' else 1)
        assert {frozenset(p.pairs) for p in poses(fixed_host, fixed_mod)[0]} == actual
        checked = examine(fixed_host, fixed_mod, reference=r.simulated[0], reference_face=r.pose.flip, **options)
        assert [lv for lv, *_ in checked.wrong] == ([NOGND, NOGND, OK] if refs == 'J2' else [])
        if refs == 'J2':
            assert '另有 2 种错插需要复核' in ' '.join(r.advice)
        wide = examine(fixed_host, fixed_mod, max_shift=2, reference=r.simulated[0], reference_face=r.pose.flip, **options)
        expanded = {frozenset(p.pairs) for p in poses(fixed_host, fixed_mod, 2)[0]}
        assert expanded == brute_force(fixed_host, fixed_mod, 2) and actual < expanded
        assert misplug.burn_count(wide.wrong) == (2 if refs == 'J2' else 3)
        if refs == 'J2':
            assert any(lv == BURN and label == '向右错 1 位+向上错 1 位' for lv, label, *_ in wide.wrong)
        # 不设错位上限：错得更远、只插进几根针的姿态防呆管不到。README「模型边界」引用这两个数
        far = brute_force(fixed_host, fixed_mod, 99) - {wanted}
        assert {frozenset(p.pairs) for p in poses(fixed_host, fixed_mod, 99)[0]} == far | {wanted}
        burns = sum(misplug.worst(judge(misplug.Pose(False, 1, 0, list(s)), options.get('roles', {}))) == BURN for s in far)
        assert burns == (18 if refs == 'J2' else 43), burns


def test_grid_audit_matches_exhaustive_offsets_and_crosswise_contacts():
    for refs, source, original, remaining, cross in (
            ('J2', f'{MCU2}@J1', 135, 37, 19), ('J3,J4', f'{CASES}/a4988.csv', 183, 102, 59)):
        host, mod = read(f'{BASE}@{refs}'), read(source)
        roles = {} if refs == 'J2' else {'VMOT': ('PWR', 12), 'VDD': ('PWR', 3.3)}
        r = examine(host, mod, roles=roles, audit=True, key_redundant=True)
        assert [group.risks for group in r.audits] == [original, remaining]
        assert r.audits[-1].cross == cross
        for group, keys in zip(r.audits, ([], r.keys)):
            holes = [p._replace(keyed=p in dict(keys)) for p in host]
            needles = [p for p in mod if p not in dict(keys).values()]
            reference = frozenset(r.pose.pairs) - set(keys)
            observed = {frozenset(p.pairs) for _, _, p, _ in group.rows}
            assert len(observed) == len(group.rows)
            assert observed == brute_force(holes, needles, None) - {reference}
        if refs == 'J3,J4':
            assert any(len(p.pairs) == 2 and 'J4.1 12V ↔ a4988.R8 GND' in reason
                       for _, _, p, reason in r.audits[-1].rows)
        else:
            assert any(len(p.pairs) == 3 and 'J2.9 STEP ↔ J1.2 12V' in reason and angle == 0 and not p.flip
                       for _, angle, p, reason in r.audits[-1].rows)


def test_grid_audit_rejects_irregular_geometry_and_keeps_warnings():
    row = header('GND', '5V', 'GND')
    assert examine(row, row, 0, face='front', turn=0).code == 0
    extended = examine(row, row, 0, face='front', turn=0, audit=True)
    assert extended.code == 1 and extended.audits[0].risks == 4
    odd = row[:2] + [row[2]._replace(at=5.1)]
    assert examine(odd, odd).pose
    try:
        examine(odd, odd, audit=True)
    except misplug.InputError as error:
        assert '--audit-grid' in str(error)
    else:
        raise AssertionError('不能把偏离网格的针强行对齐')


def test_rpi40_power_evidence_and_indirect_voltage_conflict():
    pins = read(f'{CASES}/rpi40.csv')
    anchors = misplug.parse_expected(['1=1', '2=2'], pins, pins)
    result = examine(pins, pins, required=anchors, face='front', key_redundant=True)
    assert {frozenset(p.pairs) for p in poses(pins, pins)[0]} == brute_force(pins, pins)
    assert len(result.wrong) == 19 and misplug.burn_count(result.wrong) == 17
    assert {h.num for h, _ in result.keys} == {'14', '39'} and result.simulated[1] == 0
    expected = {'转 180°': ('39', '2'), '向右错 1 位': ('6', '4'), '向左错 1 位': ('4', '6'),
                '向上错 1 位': ('2', '1'), '向下错 1 位': ('1', '2'), '焊反面': ('2', '1')}
    for level, name, _, issues in result.wrong:
        if name in expected:
            assert level == BURN and expected.pop(name) in {(h.num, m.num) for h, m in issues[0].pairs}
        for issue in issues:
            if issue.text.startswith('不同电压相连'):
                assert all({h.net, m.net} == {'3V3', '5V'} for h, m in issue.pairs)
    assert not expected
    pairs = list(zip(header('SDA', '5V', '3V3'), header('X', 'X', 'X')))
    issue = judge(misplug.Pose(False, 1, 0, pairs))[0]
    assert issue.level == BURN and '经同一网络' in issue.text and {h.net for h, _ in issue.pairs} == {'5V', '3V3'}
    pairs = list(zip(header('VCC', 'VCC', '12V', 'GND'), header('VCC', '12V', 'VCC', 'GND')))
    issue = judge(misplug.Pose(False, 1, 0, pairs))[0]
    assert issue.level == misplug.UNSURE and all({h.net, m.net} == {'VCC', '12V'} for h, m in issue.pairs)


def faults(mod):
    """模拟画板时的错误，一次只改一处。返回 (种类, 改坏的引脚表)。"""
    nets = [p.net for p in mod]
    center = sum(p.at for p in mod) / len(mod)
    wire = lambda new: [p._replace(net=n) for p, n in zip(mod, new)]
    move = lambda f, layer=lambda n: n: [p._replace(at=center + f(p.at - center), layer=layer(p.layer)) for p in mod]
    for i, j in combinations(range(len(mod)), 2):
        new = nets[:]
        new[i], new[j] = new[j], new[i]
        yield '两脚接反', wire(new)
    for i in range(len(mod)):
        for n in sorted(set(nets) - {''}):
            yield '接错网络', wire(nets[:i] + [n] + nets[i + 1:])
    yield '整排错位', wire(nets[1:] + nets[:1])
    yield '整排错位', wire(nets[-1:] + nets[:-1])
    yield '整排倒序', wire(nets[::-1])
    yield '镜像', move(lambda z: z.conjugate())
    yield '镜像', move(lambda z: -z.conjugate())
    if any(p.layer for p in mod):
        yield '画错层', move(lambda z: -z.conjugate(), lambda n: 3 - n)
    for mm in (2.0, 3.96):
        yield '针距错', move(lambda z: z * mm / 2.54)
    for mm in (1.27, 2.54):
        yield '排距错', move(lambda z: z + (mm if z.real > 0.1 else 0))
        yield '排距错', move(lambda z: z + (mm * 1j if z.imag > 0.1 else 0))


def test_injected_faults_are_found():
    for setup in ({}, {'face': 'front', 'turn': 0}):
        print('   固定正面 0°' if setup else '   自动推定')
        check_injected_faults(setup)


def check_injected_faults(setup):
    total, missed = Counter(), Counter()
    for a, b, roles in ((f'{BASE}@J2', f'{MCU2}@J1', {}), (f'{BASE}@J6', f'{CASES}/oled_gnd.csv', {}),
                        (f'{BASE}@J3,J4', f'{CASES}/a4988.csv', {'VMOT': ('PWR', 12), 'VDD': ('PWR', 3.3)})):
        host, mod = read(a), read(b)

        def check(pins):
            misplug.ROLES.clear()
            misplug.ROLES.update(roles)
            r = examine(host, pins, **setup)
            return r, {re.sub(r'\S+\.\S+ ', '', note) for note in r.notes + ([] if r.pose else [r.head])}

        def wired(pins):
            """不用 misplug 的判断：照原来那样插，接通了哪些网络。"""
            put = lambda at: pose.turn * (at.conjugate() if pose.flip else at)
            shift = pose.center - sum(put(p.at) for p in mod) / len(mod)
            return {(h.net, p.net) for p in pins for h in host if abs(put(p.at) + shift - h.at) < 0.4 and h.net and p.net}
        good, usual = check(mod)
        pose = good.pose
        for kind, bad in faults(mod):
            if wired(bad) != wired(mod):                                 # 接通的网络没变，就不算画错
                total[kind] += 1
                missed[kind] += not check(bad)[1] - usual
    n, found = sum(total.values()), sum(total.values()) - sum(missed.values())
    print(f'   注入 {n} 处错误，检出 {found} 处（{found / n:.1%}）：'
          + '，'.join(f'{k} {total[k] - missed[k]}/{total[k]}' for k in total))
    assert n == 550 and found >= (550 if setup else 548)


def test_rotation_locks_only_reference():
    row = header('GND', '5V', 'SDA')
    turned = [p._replace(at=p.at * -1j) for p in row]
    assert examine(row, turned, face='front', turn=0).pose is None
    r = examine(row, turned, face='front', turn=90)
    assert r.pose and not r.issues and any(name == '转 180°' for _, name, *_ in r.wrong)
    assert examine(row, turned, face='front', turn=270).code == 2
    for refs, file, kind in (('J6', 'oled_gnd', '镜像'), ('J3,J4', 'a4988', '整排倒序')):
        host, mod = read(f'{BASE}@{refs}'), read(f'{CASES}/{file}.csv')
        faulty = next(p for k, p in faults(mod) if k == kind and examine(host, p).pose.turn.real < -0.99)
        automatic = examine(host, faulty)
        locked = examine(host, faulty, face='front', turn=0)
        assert automatic.code == 1 and '180°（推定）' in automatic.head
        assert locked.code == 2 and '0°（指定）' in locked.head and not locked.keys
    try:
        run(f'{BASE}@J2', '--turn', '0')
    except misplug.InputError as ex:
        assert '--face' in str(ex)
    else:
        raise AssertionError('指定角度必须同时明确朝上面')


def test_strapped_pins_are_not_power():
    # 底板把模块的几个配置脚接在一起，不能当成电源；把使能脚接 3V3 也是正常用法，只请人确认
    with tempfile.TemporaryDirectory() as d:
        a, b = Path(d, 'a.csv'), Path(d, 'b.csv')
        for f, nets in ((a, 'GND 3V3 MS MS MS 3V3'), (b, 'GND 3V3 MS1 MS2 MS3 EN')):
            f.write_text('num,net,x,y\n' + ''.join(f'{i},{n},{i * 2.54},0\n' for i, n in enumerate(nets.split())), 'utf-8')
        code, text = run(str(a), str(b))
        assert code == 1 and text.startswith('推定插法') and ' | 信号 MS\n' in text, text


def test_cases():
    for args, code, phrase in (
            ((f'{BASE}@J2', f'{MCU1}@J1', '--face', 'front', '--expect', 'J2.1=J1.2'), 2, '脚位是否画成镜像'),
            ((f'{BASE}@J2', f'{MCU2}@J1'), 1, '高风险插法由 14 种降到 2 种'),
            ((f'{BASE}@J2', f'{MCU2}@J1', '--key-redundant'), 1, '高风险插法由 14 种降到 0 种'),
            ((f'{BASE}@J3,J4', f'{CASES}/a4988.csv'), 1, '12V 灌进信号脚：J4.1 12V ↔ a4988.L8 DIR'),
            ((f'{BASE}@J6', f'{CASES}/oled_gnd.csv'), 1, '电压不明'),
            ((f'{BASE}@J6', f'{CASES}/oled_vcc.csv'), 2, '参考插法存在严重冲突')):
        got, text = run(*args)
        assert got == code and phrase in text, (args, got, text)


def test_report():
    with tempfile.TemporaryDirectory() as d:
        page = Path(d, 'r.html')
        for args, verdict, pictures in (
                ((f'{BASE}@J2', f'{MCU1}@J1', '--face', 'front', '--expect', 'J2.1=J1.2'), '参考姿态有电气接线问题', 1),
                ((f'{BASE}@J2', f'{MCU2}@J1'), '有 14 种候选姿态存在高风险', 20),
                ((f'{BASE}@J2', f'{CASES}/a4988.csv'), '未找到符合条件的完整插法', 0)):
            _, text = run(*args, '--html', str(page))
            html = page.read_text('utf-8')
            assert f'{verdict}</p>' in html and html.count('接插件俯视图') == pictures and str(page) in text, args
        # 网络名来自别人的文件，不能原样写进网页
        bad = Path(d, 'bad.csv')
        bad.write_text('num,net,x,y\n1,<script>,0,0\n2,"a"" onload=""x",2.54,0\n', 'utf-8')
        run(str(bad), '--html', str(page))
        html = page.read_text('utf-8')
        assert '<script' not in html and '" onload' not in html and '&lt;script&gt;' in html
        # 手滑把板子文件写在 --html 后面，不能盖掉它
        try:
            run(str(bad), '--html', str(bad))
        except misplug.InputError:
            return
        raise AssertionError('板子文件被盖掉了')


def test_signal_mismatch_and_ambiguous_pose_need_review():
    assert not misplug.same('GPIO1', 'GPIO10')
    left, right = header('A', 'B', 'C'), header('D', 'E', 'F')
    r = examine(left, right, 0)
    assert r.code == 1 and r.ambiguous and '候选姿态' in r.head
    assert sum(i.level == MISWIRED for i in r.issues) == 3
    declared = misplug.parse_expected(['1=1', '2=2', '3=3'], left, right)
    r = examine(left, right, 0, required=declared, face='back')
    assert r.pose.flip and r.status == 'unconfirmed' and sum(i.level == MISWIRED for i in r.issues) == 3, r
    aliases = misplug.parse_aliases(['A=D', 'B=E', 'C=F'], left, right, {})
    r = examine(left, right, 0, required=declared, face='back', aliases=aliases)
    assert r.pose.flip and r.status == 'confirmed' and r.code == 1, r  # 反向的其他候选仍有信号不符


def test_expect_only_anchors_and_alias_is_explicit():
    host, mod = header('GND', '3V3', 'SHT_SDA', 'SHT_SCL'), header('GND', '3V3', 'GPIO6', 'GPIO7')
    anchors = misplug.parse_expected(['1=1', '2=2', '3=3', '4=4'], host, mod)
    flagged = lambda r: sorted(h.num for i in r.issues if i.level == MISWIRED for h, _ in i.pairs)
    assert flagged(examine(host, mod, 0, required=anchors, face='front')) == ['3', '4']   # 声明位置不等于名字对得上
    aliases = misplug.parse_aliases(['SHT_SDA=GPIO6', 'SHT_SCL=GPIO7'], host, mod, {})
    assert not examine(host, mod, 0, required=anchors, face='front', aliases=aliases).issues
    swapped = header('GND', '3V3', 'SHT_SCL', 'SHT_SDA')                                 # 改版时 SDA、SCL 接反
    assert flagged(examine(swapped, mod, 0, required=anchors, face='front', aliases=aliases)) == ['3', '4']
    collide = header('GND', 'SHT_SDA', 'SHTSDA', 'GND'), header('GND', 'GPIO6', 'GPIO_6', 'GND')  # 去掉符号后两组撞名
    only = misplug.parse_aliases(['SHT_SDA=GPIO6'], *collide, {})
    assert flagged(examine(*collide, 0, required=anchors, face='front', aliases=only)) == ['3']      # 只认写明的那组
    for bad in (['3V3=GPIO6'], ['SHT_SDA=NOPE']):                                        # 不能拿别名压电源告警
        try:
            misplug.parse_aliases(bad, host, mod, {})
        except misplug.InputError:
            continue
        raise AssertionError(bad)
    with tempfile.TemporaryDirectory() as d:
        files = []
        for name, pins in (('host', host), ('module', mod)):
            files.append(Path(d, name + '.csv'))
            files[-1].write_text('num,net,x,y\n' + ''.join(f'{p.num},{p.net},{p.at.real},0\n' for p in pins), 'utf-8')
        args = (*map(str, files), '--face', 'front', *[x for i in range(1, 5) for x in ('--expect', f'{i}={i}')])
        top = lambda text: text.partition('可能的插错方式')[0]
        assert '信号名对不上' in top(run(*args)[1])
        assert '信号名对不上' not in top(run(*args, '--alias', 'SHT_SDA=GPIO6', '--alias', 'SHT_SCL=GPIO7')[1])


def test_scoped_roles_cannot_hide_a_voltage_conflict():
    with tempfile.TemporaryDirectory() as d:
        host, mod = Path(d, 'host.csv'), Path(d, 'module.csv')
        data = 'num,net,x,y\n1,GND,0,0\n2,VCC,2.54,0\n3,SDA,5.08,0\n'
        for file in (host, mod):
            file.write_text(data, 'utf-8')
        args = str(host), str(mod), '--face', 'front', '--expect', '1=1', '--expect', '2=2'
        code, text = run(*args, '--role', 'VCC=3.3V', '--role', 'host:VCC=5V')
        assert code == 2 and '不同电压相连' in text and 'VCC(5V)' in text and 'VCC(3.3V)' in text
        code, text = run(*args)
        assert code == 1 and 'VCC(电压待确认)' in text and '电压不明' in text


def test_command_line():
    with tempfile.TemporaryDirectory() as d:
        def board(name, *nets):
            f = Path(d, name + '.csv')
            f.write_text('num,net,x,y\n' + ''.join(f'{i + 1},{n},{i * 2.54},0\n' for i, n in enumerate(nets)), 'utf-8')
            return str(f)
        ours = board('ours', 'GND', '3V3', 'SCL', 'SDA')
        assert run(ours, board('oled', 'VCC', 'GND', 'SCL', 'SDA'))[0] == 2     # 市面上另一种 OLED 脚序
        assert run(ours)[0] == 1                                               # 自己配自己没错，但插反会烧
        assert run(board('safe', '', '', ''), '--face', 'front', '--expect', '1=1')[0] == 0
        # 真实小车板上的漏报：DRV5_IN 看名字认不出是电源，错一位会把 5V 接到 3.3V
        car = board('car', 'GND', 'DRV3V3_AUX', 'DRV3V3_AUX', 'DRV5_IN', 'DRV5_IN', 'GND')
        code, text = run(car, '--max-shift', '1')
        assert code == 1 and 'DRV5_IN(电压待确认)' in text, text
        out = Path(d, 'out')
        with patch.dict(os.environ, PATH='', LCEDA_PRO=''):                    # 没装嘉立创EDA
            for bad in ((ours + '@J9',), (str(Path(d, 'none.eprj3')) + '@J1',), (f'{BASE}@J2', f'{MCU2}@J1', '--fix', str(out))):
                try:
                    run(*bad)
                except misplug.InputError:
                    assert not out.exists()                                    # 不留下复制到一半的工程
                    continue
                raise AssertionError(bad)


def test_qwiic_reference_and_reverse_candidate():
    code, text = run(str(CASES / 'qwiic.csv'), '--face', 'front', '--turn', '0', '--max-shift', '0')
    reference, wrong = text.split('可能的插错方式', 1)
    assert code == 1 and '4/4 脚对上' in reference and '请确认' not in reference, text
    assert '1 种' in wrong and '[地没接上] 转 180°' in wrong, text


def test_preflight_retries_only_explicit_timeouts():
    import json
    import subprocess

    def reply(payload):
        return subprocess.CompletedProcess([], 0 if payload['ok'] else 1, json.dumps(payload), '')

    ready = reply({'ok': True, 'value': {'pcbs': ['board']}})
    for first, retry in (
        (reply({'ok': False, 'error': {'code': 'REQUEST_TIMEOUT', 'message': 'invoke timed out'}}), True),
        (reply({'ok': False, 'error': 'REQUEST_TIMEOUT invoke timed out after 59750ms (budget 60000ms)'}), True),
        (subprocess.TimeoutExpired('invoke', 90), True),
        (reply({'ok': False, 'error': {'code': 'INVALID_SESSION', 'message': 'REQUEST_TIMEOUT'}}), False),
        (reply({'ok': False, 'error': 'REQUEST_TIMEOUT_OTHER'}), False),
        (subprocess.CompletedProcess([], 1, '', 'REQUEST_TIMEOUT'), False),
    ):
        with patch.dict(os.environ, LCEDA_PRO='mock'), patch.object(subprocess, 'run', side_effect=[first, ready]) as call:
            with contextlib.redirect_stdout(io.StringIO()) as output:
                try:
                    timing = misplug.check_session('session', ['board'])
                except misplug.InputError as error:
                    assert not retry and '只读预检失败' in str(error)
                else:
                    assert retry and timing['attempts'] == 2
            assert call.call_count == (2 if retry else 1)
            assert ('再检查一次' in output.getvalue()) == retry
            assert all(c == call.call_args_list[0] for c in call.call_args_list)


def test_drc_does_not_repeat_failed_preflight():
    import json
    import verify_demo

    project = verify_demo.PROJECT / 'misplug-demo.eprj3'
    boards = list(json.loads(project.read_text(encoding='utf-8'))['profile']['pcbs'])

    def fake_lceda(*command):
        if command[0] == 'open':
            return {'sessionId': 'mock'}
        if command[0] == 'invoke':
            script = Path(command[command.index('--code-file') + 1]).name
            calls.append(script)
            if script == failure:
                raise misplug.EdaTimeout('REQUEST_TIMEOUT')
            return {'pcbs': boards}

    for failure, expected in [('ready.js', ['ready.js'] * 2),
                              ('verify_drc.js', ['ready.js', 'verify_drc.js'] * 2)]:
        calls = []
        with patch.object(misplug, 'lceda', fake_lceda), contextlib.redirect_stdout(io.StringIO()):
            try:
                verify_demo.verify_drc(io.StringIO(), {})
            except misplug.InputError as error:
                assert 'REQUEST_TIMEOUT' in str(error)
            else:
                raise AssertionError(failure)
        assert calls == expected, calls


def test_publish_waits_only_for_windows_directory_lock():
    from unittest.mock import Mock

    busy = PermissionError('access denied')
    busy.winerror = 5
    with tempfile.TemporaryDirectory() as d, patch.object(misplug.time, 'sleep') as sleep, \
            patch.object(misplug, 'lceda') as eda, contextlib.redirect_stdout(io.StringIO()):
        out = Path(d) / 'result'
        detached = Mock()
        detached.rename.side_effect = [busy, None]
        misplug.publish_detached(detached, out)
        assert detached.rename.call_count == 2 and sleep.call_count == 1
        for error, count in ((busy, 5), (PermissionError('other'), 1)):
            detached.reset_mock()
            detached.rename.side_effect = error
            try:
                misplug.publish_detached(detached, out)
            except PermissionError as caught:
                assert caught is error and detached.rename.call_count == count
            else:
                raise AssertionError(error)
        # 等待期间若有人创建了目标目录，后续不能覆盖它。
        detached.reset_mock()
        detached.rename.side_effect = busy
        sleep.side_effect = lambda _: out.mkdir()
        try:
            misplug.publish_detached(detached, out)
        except misplug.InputError as error:
            assert '已存在' in str(error) and detached.rename.call_count == 1
        else:
            raise AssertionError('目标目录被占用时仍继续发布')
        eda.assert_not_called()


def test_write_back_transaction():
    import json

    def write_document(path, kind, uuid, records=()):
        entries = [({'type': 'DOCHEAD'}, {'docType': kind, 'uuid': uuid})]
        entries += [({'type': primitive, 'id': key}, value) for primitive, key, value in records]
        path.write_text(''.join(f'{json.dumps(head)}||{json.dumps(value)}|\n' for head, value in entries), encoding='utf-8')

    with tempfile.TemporaryDirectory() as d:
        workspace = Path(d)
        boards = []
        for parent in ('left', 'right'):
            project = workspace / parent / 'shared'
            board = project / 'pcb' / 'main.epcb2'
            board.parent.mkdir(parents=True)
            (project / 'sch').mkdir()
            (project / 'main.eprj3').write_text('{}', encoding='utf-8')
            write_document(board, 'PCB', 'board')
            write_document(project / 'sch' / 'main.esch2', 'SCH_PAGE', 'page')
            boards.append(board)
        sources = [p.read_bytes() for p in boards]
        marks = [(p, {'J1': ['1']}) for p in boards]
        opened = None

        def fake_lceda(*command):
            nonlocal opened
            if command[0] == 'open':
                opened = Path(command[2]).parent
                return {'sessionId': 'mock'}
            if command[:2] == ('session', 'close'):
                closed.append(command[3])
            if command[0] != 'invoke':
                return None
            if Path(command[command.index('--code-file') + 1]).name == 'ready.js':
                reads.append(command[2])
                if scenario == 'notready' or (scenario == 'recover' and len(reads) == 1):
                    raise misplug.EdaTimeout('REQUEST_TIMEOUT')
                return {'pcbs': [] if scenario == 'wrongboard' else ['board']}
            writes.append(scenario)
            if scenario == 'write-timeout':
                raise misplug.EdaTimeout('写入超时')
            if scenario == 'invoke':
                raise misplug.InputError('写入中途失败')
            properties = {'attrs': {misplug.KEY: '1'}}
            markers = () if scenario == 'disk' else (('STRING', 'silk', {'text': 'KEY'}),)
            write_document(opened / 'pcb' / 'main.epcb2', 'PCB', 'board', (('COMPONENT', 'pcb', properties), *markers))
            write_document(opened / 'sch' / 'main.esch2', 'SCH_PAGE', 'page', (('COMPONENT', 'sch', properties),))
            return {'before': 0, 'after': int(scenario == 'drc'),
                    'receipt': [{'ref': 'J1', 'pcbId': 'pcb', 'page': 'page', 'schId': 'sch',
                                 'nums': ['1'], 'silk': ['silk']}]}

        def finalize(stage, copied, changes):
            assert not out.exists()
            assert set(copied) == {p for p, _ in selected}
            assert all(stage in path.parents and path.is_file() for path in copied.values())
            assert all(out in change['path'].parents and change['before'] == change['after'] == 0 for change in changes)
            if scenario == 'finalize':
                raise misplug.InputError('复查失败')

        for scenario, message, preflights, write_count in (
            ('recover', '', 2, 1), ('notready', '只读预检失败（第 2 次）', 2, 0),
            ('wrongboard', '预检未找到目标 PCB', 1, 0), ('write-timeout', '写入超时', 1, 1),
            ('invoke', '写入中途失败', 1, 1), ('drc', 'DRC 违规增加', 1, 1),
            ('disk', '丝印未落盘', 1, 1), ('finalize', '复查失败', 2, 2), ('success', '', 2, 2),
        ):
            reads, writes, closed = [], [], []
            selected = marks[:1] if scenario == 'recover' else marks
            out = workspace / scenario
            with patch.object(misplug, 'lceda', fake_lceda), contextlib.redirect_stdout(io.StringIO()):
                try:
                    published = misplug.write_back(out, selected, finalize=finalize)
                except misplug.InputError as error:
                    assert message and message in str(error) and not out.exists()
                else:
                    assert not message
                    assert [published[p].parent.parent.name for p, _ in selected] == ['shared', 'shared-2'][:len(selected)]
                    assert all(p.exists() for p in published.values())
            assert not list(workspace.glob('.misplug-*'))
            assert [p.read_bytes() for p in boards] == sources
            assert reads == ['mock'] * preflights, scenario
            assert writes == [scenario] * write_count, scenario
            assert closed == ['mock'] * (2 if scenario in ('finalize', 'success') else 1), scenario


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    for name, f in list(globals().items()):
        if name.startswith('test_'):
            f()
            print('ok', name)
