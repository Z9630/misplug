"""把检查结果画成一个网页，由 misplug.py --html 调用。"""
from html import escape

from misplug import BURN, KEY, LABEL, NOGND, TOL, UNSURE

ICON = ['✓', '–', '?', '!', '✕', '✕']
STYLE = '''
:root{color-scheme:light dark;--page:light-dark(#f9f9f9,#0b0b0b);--card:light-dark(#fff,#191919);
--ink:light-dark(#191919,#efefef);--mute:light-dark(#666,#9c9c9c);--line:light-dark(#e7e7e7,#303030);
--socket:light-dark(#ececec,#2b2b2b);--PWR:light-dark(#f47230,#e76624);--GND:var(--ink);
--SIG:light-dark(#257de0,#338ced);--NC:light-dark(#b5b5b5,#666);--bad:#dc3c3d}
*{box-sizing:border-box}
body{margin:0 auto;max-width:1080px;padding:32px 20px;background:var(--page);color:var(--ink);
font:15px/1.6 system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
h1{font-size:15px;font-weight:600;margin:0}h2{font-size:18px;margin:36px 0 12px}p{margin:0}
h3{font-size:16px;margin:24px 0 12px}
.mute{color:var(--mute);font-size:13px}
.box,figure{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:20px;margin:0}
.box{margin-top:12px;overflow-x:auto}
.verdict{font-size:34px;font-weight:700;line-height:1.3}.advice{margin-top:12px;font-weight:600}
.lv2{--c:#fbb315}.lv3{--c:#f18a59}.lv4,.lv5{--c:var(--bad)}
.box.lv0{--c:#0aac23}.box{border-left:5px solid var(--c,var(--line))}
.grid{display:grid;gap:12px;grid-template-columns:repeat(auto-fill,minmax(240px,1fr))}
figure{border-top:3px solid var(--c,var(--NC));padding:14px;display:flex;flex-direction:column;gap:8px;overflow-wrap:anywhere}
svg{display:block;margin:auto;max-width:100%;height:auto}
figcaption{font-size:13px}figcaption b{font-size:15px}
.legend{display:flex;flex-wrap:wrap;gap:4px 18px;margin-bottom:14px;color:var(--mute);font-size:13px}
.legend span{display:flex;align-items:center;gap:6px}
summary{cursor:pointer;margin-top:24px}
.issues summary{margin-top:6px}.issues ul{margin:4px 0;padding-inline-start:20px}
table{border-collapse:collapse;margin-top:8px;font-variant-numeric:tabular-nums}
td,th{border-bottom:1px solid var(--line);padding:4px 16px 4px 0;text-align:left;font-size:13px}
code{overflow-wrap:anywhere}
text{font:12px system-ui,"Segoe UI","Microsoft YaHei",sans-serif;fill:var(--ink)}
.hole{fill:var(--card)}.PWR.hole{stroke:var(--PWR)}.GND.hole{stroke:var(--GND)}.SIG.hole{stroke:var(--SIG)}.NC.hole{stroke:var(--NC)}
.PWR.pin{fill:var(--PWR)}.GND.pin{fill:var(--GND)}.SIG.pin{fill:var(--SIG)}.NC.pin{fill:var(--NC)}
.hot{fill:none;stroke:var(--c);stroke-width:2.5}.socket{fill:var(--socket)}
.module{fill:none;stroke:var(--ink);stroke-width:1.2;stroke-linejoin:round}.corner{fill:var(--ink)}
.key{stroke:var(--bad);stroke-width:2.5;stroke-linecap:round}
.audit{margin-top:14px;overflow-x:auto}
.audit table{width:100%}.audit summary{margin-top:10px}
.audit td:nth-child(-n+3){white-space:nowrap}
.audit .scroll{max-height:380px;overflow:auto}
.audit .scroll th{position:sticky;top:0;background:var(--card)}
'''


def name(pin):
    return f'{pin.ref}.{pin.num} {pin.net or "悬空"}'


def picture(r, pose, px, hot=(), icon=''):
    """俯视主板，方向与 EDA 里一致。px：一个针距画几个像素；hot：要圈出来的脚对；icon：写上脚名，出问题的前面加这个图标。"""
    H = [p.at for p in r.host]
    pitch = min((d for i, a in enumerate(H) for b in H[:i] if (d := abs(a - b)) > TOL), default=2.54)
    flat = lambda p: p.at.conjugate() if pose.flip else p.at
    P = [flat(p) for p in r.mod]
    shift = pose.center - pose.turn * sum(P) / len(P)
    here = lambda z: (z * px / pitch).conjugate()                  # 板上坐标 → 画面坐标，y 朝下
    there = lambda z: here(pose.turn * z + shift)                  # 模块坐标 → 画面坐标
    kind = lambda p, side: r.role_info[side].get(p.net, ('', None))[0] or 'NC'
    mate, taken = dict(pose.pairs), {m for _, m in pose.pairs}

    def box(points, pad):
        xs, ys = [z.real for z in points], [z.imag for z in points]
        return min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad

    out = []
    for ref in dict.fromkeys(p.ref for p in r.host):
        x0, y0, x1, y1 = box([here(p.at) for p in r.host if p.ref == ref], 0.62 * px)
        out.append(f'<rect class="socket" x="{x0:.1f}" y="{y0:.1f}" width="{x1 - x0:.1f}" height="{y1 - y0:.1f}" rx="4"/>')
    whole = r.mod + r.cut                                          # 剪掉的针不参与对孔，但外形和 1 脚还是原来的
    x0, y0, x1, y1 = box([flat(p) for p in whole], 0.8 * pitch)
    corners = [complex(x0, y0), complex(x1, y0), complex(x1, y1), complex(x0, y1)]
    first = flat(next((p for p in whole if p.num == '1'), whole[0]))
    i = min(range(4), key=lambda i: abs(corners[i] - first))
    c, *ends = corners[i], corners[i - 1], corners[(i + 1) % 4]
    path = lambda zs: ' '.join(f'{z.real:.1f},{z.imag:.1f}' for z in map(there, zs))
    out.append(f'<polygon class="module" points="{path(corners)}"/>'
               f'<polygon class="corner" points="{path([c] + [c + (e - c) / abs(e - c) * pitch * 0.55 for e in ends])}"/>')
    dot = lambda z, radius, cls, extra='': f'<circle cx="{z.real:.1f}" cy="{z.imag:.1f}" r="{radius * px:.1f}" class="{cls}"{extra}/>'
    for p in r.host:
        z, m = here(p.at), mate.get(p)
        tip = f'{name(p)} ↔ {name(m)}' if m else f'{name(p)}（{"按标记模拟堵孔" if p.keyed else "没有针插进来"}）'
        out.append(f'<g><title>{escape(tip)}</title>' + dot(z, 0.36, f'hole {kind(p, "host")}', f' stroke-width="{0.16 * px:.1f}"')
                   + (dot(z, 0.2, f'pin {kind(m, "module")}') if m else '') + (dot(z, 0.52, 'hot') if (p, m) in hot else '') + '</g>')
        if p.keyed or icon and any(p is h for h, _ in r.keys):
            k = 0.42 * px
            out.append(f'<path class="key" d="M{z.real - k:.1f} {z.imag - k:.1f}l{2 * k:.1f} {2 * k:.1f}m0 {-2 * k:.1f}l{-2 * k:.1f} {2 * k:.1f}"/>')
    for q, m in zip(P, r.mod):
        if m not in taken:
            out.append(f'<g><title>{escape(name(m))}（悬在外面）</title>' + dot(there(q), 0.2, f'pin {kind(m, "module")}') + '</g>')

    x0, y0, x1, y1 = box([here(z) for z in H] + [there(z) for z in corners], 0.62 * px)
    if icon:
        spots = {p: here(p.at) for p in r.host}
        count = lambda f: len({round(f(z) / px) for z in spots.values()})
        wide = count(lambda z: z.real) > count(lambda z: z.imag)                # 横放的，脚名斜着写在上下
        across, along = (lambda z: z.imag, lambda z: z.real)[::1 if wide else -1]
        mid = (max(map(across, spots.values())) + min(map(across, spots.values()))) / 2
        sides = [], []
        for p, z in spots.items():
            m = mate.get(p)
            text = (f'{icon} ' if (p, m) in hot else '') + name(p) + (f' ↔ {name(m)}' if m else '')
            sides[across(z) > mid - 1].append((along(z) + 4, text + (f'（{KEY}）' if any(p is h for h, _ in r.keys) else '')))
        # ponytail: 脚太密写不下就不写，靠悬停和对照表；三排以上的接插件常见这种情况
        if all(b[0] - a[0] > 11 for s in sides for a, b in zip(sorted(s), sorted(s)[1:])):
            for i, s in enumerate(sides):
                edge = (y0 - 6, y1 + 6)[i] if wide else (x0 - 6, x1 + 6)[i]
                anchor = 'start' if i != wide else 'end'
                out += [f'<text transform="translate({f"{v:.1f} {edge:.1f}) rotate(-45" if wide else f"{edge:.1f} {v:.1f}"})"'
                        f' text-anchor="{anchor}">{escape(text)}</text>' for v, text in s]
            a, b = (max((sum(12.5 if ord(c) > 255 else 7.5 for c in text) + 10 for _, text in s), default=0) for s in sides)
            if wide:
                a, b = a * 0.71, b * 0.71
                y0, y1 = y0 - a, y1 + b
                a, b = b, a
            x0, x1 = x0 - a, x1 + b
    w, h = x1 - x0, y1 - y0
    return (f'<svg viewBox="{x0:.1f} {y0:.1f} {w:.1f} {h:.1f}" width="{w:.0f}" height="{h:.0f}" role="img"'
            f' aria-label="接插件俯视图">{"".join(out)}</svg>')


def card(r, lv, what, pose, issues):
    top = [i for i in issues if i.level == lv]
    remaining = [i for i in issues if not top or i is not top[0]]
    more = ''
    if remaining:
        items = ''.join(f'<li>{LABEL[i.level]} · {escape(i.text)}</li>' for i in remaining)
        more = f'<details class="issues"><summary>其余 {len(remaining)} 项</summary><ul>{items}</ul></details>'
    holes = {h for h, _ in r.keys}
    cuts = {m for _, m in r.keys}
    stops = [f'堵住 {h.ref}.{h.num} 会挡住 {m.ref}.{m.num}' for h, m in pose.pairs if h in holes and m not in cuts]
    barrier = f'<p class="mute">按建议装配后，{escape("，".join(stops))}。</p>' if stops else ''
    return (f'<figure class="lv{lv}">{picture(r, pose, 16, [l for i in top for l in i.pairs] if lv >= UNSURE else ())}'
            f'<figcaption><b>{ICON[lv]} {LABEL[lv]}</b>　{escape(what)}'
            f'<p>{escape(top[0].text) if top else ""}</p>{barrier}{more}</figcaption></figure>')


def risks(r):
    return int(any(issue.level == BURN for issue in r.issues)) + sum(level == BURN for level, *_ in r.wrong)


def verdict(r):
    if not r.pose:
        return NOGND, '未找到符合条件的完整插法'
    if r.status == 'incompatible':
        level = max((issue.level for issue in r.issues), default=NOGND)
        return level, '参考姿态有电气接线问题'
    if r.ambiguous:
        return UNSURE, '预期装配姿态需要确认'
    if r.status == 'unconfirmed':
        if not r.issues or any(issue.level == UNSURE for issue in r.issues):
            return UNSURE, '信息不足，需复核'
        return UNSURE, '参考姿态的接线需要复核'
    if (count := risks(r)):
        return BURN, f'有 {count} 种候选姿态存在高风险'
    if r.audits and r.audits[0].risks:
        return BURN, '网格扩展检查发现高风险接触'
    if r.code:
        return UNSURE, '有候选姿态需要复核'
    return 0, '本次模型未发现需复核的风险'


def grid_report(audits):
    body = ['<section class="box audit lv3"><b>网格扩展检查 · 如果只插进几根针呢？</b>',
            '<p class="mute">保持原来的防呆方案，检查正反两面、四个直角方向的所有整格平移。'
            '至少接触两对脚，相同接线只计一次。下表包含常规范围内的接法，不能与上面的数字相加。'
            '外壳与元件可能挡住部分接法，请用实物核实。</p>',
            '<table><tr><th>范围</th><th>其他接法</th><th>高风险</th><th>其中转 90° / 270°</th></tr>']
    for audit in audits:
        body.append(f'<tr><td>{audit.label}</td><td>{len(audit.rows)}</td><td><b>{audit.risks}</b></td>'
                    f'<td>{audit.cross}</td></tr>')
    body.append('</table>')
    for audit in audits:
        if not audit.rows:
            continue
        body.append(f'<details><summary>{audit.label} · 查看 {len(audit.rows)} 种接法</summary>'
                    '<p class="mute">角度按输入坐标计算。按指定面和角度摆好模块，再对齐表中一对脚即可定位。</p>'
                    '<div class="scroll"><table><thead><tr><th>面和角度</th><th>接触</th><th>定位脚对</th>'
                    '<th>最高等级与首条依据</th></tr></thead><tbody>')
        for level, angle, pose, reason in audit.rows:
            h, m = pose.pairs[0]
            anchor = f'{h.ref}.{h.num} ↔ {m.ref}.{m.num}'
            body.append(f'<tr><td>{"背面" if pose.flip else "正面"} {angle}°</td><td>{len(pose.pairs)} 对</td>'
                        f'<td>{escape(anchor)}</td><td>{LABEL[level]}　{escape(reason)}</td></tr>')
        body.append('</tbody></table></div></details>')
    return ''.join(body) + '</section>'


def result(r, heading='h2'):
    lv, headline = verdict(r)
    constraints = []
    if r.face:
        face = '模块正面朝上' if r.face == 'front' else '模块背面朝上'
        constraints.append(f'朝向 {face}')
    if r.turn is not None:
        constraints.append(f'参考角度 {r.turn}°')
    if r.expected:
        constraints.append('预期脚对 ' + '、'.join(r.expected))
    reference = '<p class="mute">装配约束　' + escape(' · '.join(constraints)) + '</p>' if constraints else ''
    key_model = '<p class="mute">复查按防呆标记模拟堵孔和剪针。</p>' if r.model_keys else ''
    body = [f'<div class="box lv{lv}"><p class="verdict">{ICON[lv]} {headline}</p><p>{escape(r.head)}</p>'
            + reference
            + ''.join(f'<p>{escape(n)}</p>' for n in r.notes)
            + ''.join(f'<p class="{"mute" if i else "advice"}">{escape(a)}</p>' for i, a in enumerate(r.advice))
            + key_model + '</div>']
    if r.audits:
        body.append(grid_report(r.audits))
    if r.pose:
        swatch = lambda k, text: (f'<span><svg width="14" height="14" viewBox="-7 -7 14 14"><circle r="5" stroke-width="2.5" class="hole {k}"/>'
                                  f'<circle r="2.5" class="pin {k}"/></svg>{text}</span>')
        key_legend = '✕ 建议堵孔剪针' if r.keys else '✕ 按标记模拟堵孔' if any(p.keyed for p in r.host) else ''
        body.append(f'<{heading}>{escape(r.pose_label)}</{heading}><div class="box {f"lv{lv}" if r.code == 2 else "lv2" if r.issues else ""}"><div class="legend">'
                    '<span>俯视主板。外圈是主板的孔，内芯是模块的针。</span>'
                    + swatch('PWR', '电源') + swatch('GND', '地') + swatch('SIG', '信号') + swatch('NC', '悬空')
                    + '<span>线框示意模块。实心角靠近 1 脚或引脚表的首脚。</span>'
                    + (f'<span>{key_legend}</span>' if key_legend else '')
                    + f'</div>{picture(r, r.pose, 28, [link for issue in r.issues for link in issue.pairs], ICON[lv if r.code == 2 else UNSURE])}</div>')
    shown, mild = [w for w in r.wrong if w[0] >= UNSURE], [w for w in r.wrong if w[0] < UNSURE]
    if r.pose and r.status == 'incompatible':
        body.append('<p class="mute">参考接线存在严重冲突，本次仅展示该接线，未列出其他候选姿态。</p>')
    elif r.pose:
        count = sum(level == BURN for level, *_ in r.wrong)
        summary = f'共 {len(r.wrong)} 种，其中 {count} 种存在高风险。'
        if shown:
            summary += '彩圈标出判定涉及的脚。'
        body.append(f'<{heading}>其他候选姿态</{heading}><p class="mute">{summary}</p>')
    if shown:
        body.append('<br>')
        body.append(f'<div class="grid">{"".join(card(r, *w) for w in shown)}</div>')
    if mild:
        body.append(f'<details><summary>{len(mild)} 种候选未见异常或信号待核对</summary><br><div class="grid">{"".join(card(r, *w) for w in mild)}</div></details>')
    if r.pose:
        rows = ''.join('<tr>' + ''.join(f'<td>{escape(v)}</td>' for v in (
            f'{h.ref}.{h.num}', h.net or '悬空', f'{m.ref}.{m.num}', m.net or '悬空',
            '、'.join(f'{ICON[i.level]} {LABEL[i.level]}' for i in r.issues if (h, m) in i.pairs))) + '</tr>' for h, m in r.pose.pairs)
        body.append('<details><summary>逐脚对照表</summary><table><tr><th scope="col">主板脚</th><th scope="col">网络</th>'
                    '<th scope="col">模块脚</th><th scope="col">网络</th><th scope="col">问题</th></tr>' + rows + '</table></details>')

    def networks(side, kind):
        groups = []
        for net, (role, volts) in sorted(r.role_info[side].items()):
            if role == kind:
                voltage = f'（{volts:g} V）' if volts is not None else '（电压未知）'
                groups.append(net + voltage if kind == 'PWR' else net)
        return escape('、'.join(groups) or '无')

    body.append(f'<{heading}>网络角色</{heading}><table><tr><th scope="col">接口</th><th scope="col">电源</th>'
                '<th scope="col">地</th><th scope="col">信号</th></tr>'
                + ''.join(f'<tr><th scope="row">{label}</th><td>{networks(side, "PWR")}</td>'
                          f'<td>{networks(side, "GND")}</td><td>{networks(side, "SIG")}</td></tr>'
                          for side, label in (('host', '主板'), ('module', '模块'))) + '</table>'
                '<p class="mute">网络角色按输入指定和网络名识别。可用 <code>--role</code> 纠正角色或补充电压。</p>')
    return '\n'.join(body)


def fix_summary(before, after, changes):
    rows = []
    descriptions = ['工程副本写入防呆属性与 KEY 丝印。']
    if after.code:
        descriptions.insert(0, '复查仍需人工确认，请查看下方「写回后复查」。')
    for change in changes:
        initial, checked = change['before'], change['after']
        drc = f'{initial} → {checked}' if initial is not None else '引脚表'
        pins = '、'.join(f'{ref}.{num}' for ref, nums in change['parts'].items() for num in nums)
        rows.append(f'<tr><td><code>{escape(str(change["path"]))}</code></td><td>{escape(pins)}</td><td>{drc}</td></tr>')
    if any(change['before'] is None for change in changes):
        descriptions.append('引脚表副本移除计划剪除的引脚。')
    descriptions.append('复查按所标记的变化模拟。实际装配时需实施并检查剪针和堵孔。')
    return ('<h2>防呆写回与复查</h2><div class="box">'
            f'<p>最多错 {before.max_shift} 个针距时，高风险候选姿态 <strong>{risks(before)} → {risks(after)}</strong> 种</p>'
            + (f'<p>扩大到所有整格错位及横插后，副本仍有 {after.audits[0].risks} 种高风险接法。</p>'
               if after.audits and after.audits[0].risks else '') +
            '<table><tr><th scope="col">副本文件</th><th scope="col">防呆脚</th><th scope="col">PCB DRC 检查项计数</th></tr>'
            + ''.join(rows) + '</table>'
            f'<p class="mute">{"".join(descriptions)}</p></div>')


def page(title, r, *, after=None, changes=()):
    headline = '防呆写回与复查' if after is not None else verdict(r)[1]
    body = [f'<h1>{escape(title)}</h1>',
            f'<p class="mute">通过焊盘几何和网络角色，检查最多错 {r.max_shift} 个针距的候选姿态。'
            '高风险指模型识别到的严重电气冲突。板框和器件碰撞、保护电路及实际载流能力需另行核对。</p>']
    if after is None:
        body.append(result(r))
    else:
        body.extend((fix_summary(r, after, changes),
                     '<h2>写回前检查</h2>', result(r, 'h3'),
                     '<h2>写回后复查</h2>', result(after, 'h3')))
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            f'<title>{escape(headline)} · {escape(title)}</title><style>{STYLE}</style></head><body>\n'
            + '\n'.join(body) + '\n</body></html>\n')
