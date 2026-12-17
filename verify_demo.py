"""运行 misplug 参赛案例，在新目录生成可复核的报告与验证记录。"""

import argparse
import csv
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from html import escape

import misplug
from report import STYLE


HERE = Path(__file__).resolve().parent
CASES = HERE / 'cases'
PROJECT = CASES / 'misplug-demo'
PCB = 'cases/misplug-demo/pcb'
BASE = f'{PCB}/base_pcb.epcb2'
MCU = ('--face', 'front', '--expect', 'J2.1=J1.2', '--expect', 'J2.12=J1.11')
DRIVER = (f'{BASE}@J3,J4', 'cases/a4988.csv', '--role', 'module:VMOT=12V', '--role', 'module:VDD=3.3V')
OLED = ('--face', 'front', '--expect', 'J6.1=1')
V3 = CASES / 'misplug-v3'
V3_PCB = 'cases/misplug-v3/pcb'
MCU_V3 = (f'{V3_PCB}/base_v3_pcb.epcb2@J2', f'{V3_PCB}/mcu_v3_pcb.epcb2@J1',
          '--face', 'front', '--expect', 'J2.3=J1.4', '--expect', 'J2.14=J1.13')
V3_GRID_PAIR = 'J2.8 SDA ↔ J1.4 12V'  # 只在网格扩展检查里出现的接触脚对


class VerificationError(Exception):
    pass


class DrcTimeout(misplug.EdaTimeout):
    """仅表示 verify_drc.js 超时，不包含打开、预检或关闭会话。"""


def require(condition, message):
    if not condition:
        raise VerificationError(message)


def source_hashes():
    files = [p for root in (PROJECT, V3) for p in root.rglob('*') if p.is_file()] + list(CASES.glob('*.csv'))
    require((PROJECT / 'misplug-demo.eprj3').is_file() and (V3 / 'misplug-v3.eprj3').is_file(), '缺少示例工程')
    return {p.relative_to(HERE).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(files)}


def check_boards(log, timing, root):
    with tempfile.TemporaryDirectory(prefix='misplug-drc-') as stage:
        copy = shutil.copytree(root, Path(stage) / root.name)
        project = copy / f'{root.name}.eprj3'
        pcbs = json.loads(project.read_text(encoding='utf-8'))['profile']['pcbs']
        start = time.monotonic()
        opened = misplug.lceda('open', '--path', project.as_posix(), '--headless', 'true')
        timing['open_seconds'] = round(time.monotonic() - start, 2)
        require(isinstance(opened, dict) and opened.get('sessionId'), '未取得 DRC 会话编号')
        session = str(opened['sessionId'])
        try:
            timing['preflight'] = misplug.check_session(session, list(pcbs))
            start = time.monotonic()
            try:
                rows = misplug.lceda('invoke', '--session', session, '--code-file', str(HERE / 'verify_drc.js'),
                                     '--timeout', '180000')
            except misplug.EdaTimeout as error:
                raise DrcTimeout(str(error)) from error
            finally:
                timing['drc_seconds'] = round(time.monotonic() - start, 2)
            print('DRC', json.dumps(rows, ensure_ascii=False), file=log, flush=True)
            return rows
        finally:
            print('EDA 分段计时', timing, file=log, flush=True)
            try:
                misplug.lceda('session', 'close', '--session', session, '--destroy', 'true')
            except misplug.InputError:
                misplug.lceda('session', 'abort', '--session', session)
                raise


def verify_drc(log, summary):
    summary['board_drc'] = []
    for root, boards in ((PROJECT, 3), (V3, 2)):
        print(f'正在检查 {root.name} 的 {boards} 块板的原理图及 PCB…', flush=True)
        for attempt in range(2):
            try:
                timing = {}
                summary.setdefault('eda_timings', []).append(timing)
                rows = check_boards(log, timing, root)
                break
            except DrcTimeout as error:
                if attempt:
                    raise
                # 仅读取一次性副本，原会话已经关闭。另建工程与会话，保留首次失败详情。
                summary['drc_first_timeout'] = str(error)
                print(error, file=log, flush=True)
                print('首次检查超时，换用新副本重试一次。', flush=True)
        summary['board_drc'] += rows if isinstance(rows, list) else [rows]
        profile = json.loads((root / f'{root.name}.eprj3').read_text(encoding='utf-8'))['profile']
        expected = {(s['name'], page_id, pcb_id) for sid, s in profile['schematics'].items()
                    for page_id, page in profile['sheets'].items() if page['schematic_uuid'] == sid
                    for pcb_id, pcb in profile['pcbs'].items() if pcb['board'] == s['board']}
        require(isinstance(rows, list) and len(rows) == len(expected) == boards and all(isinstance(r, dict) for r in rows)
                and {(r.get('board'), r.get('page_id'), r.get('pcb_id')) for r in rows} == expected,
                f'DRC 覆盖范围与 {root.name} 不符')
        for row in rows:
            require(all(type(row.get(field)) is int and row[field] == 0
                        for field in ('sch_errors', 'sch_warnings', 'pcb_violations')), f'DRC 检查未通过：{row}')
            print(f'[通过] {row["board"]} · 原理图 0 错误 0 警告 · PCB 0 违规')


def run_case(out, log, records, name, args, expected, *, report=True, fix=None, env=None):
    report_path = out / f'{name}.html' if report else None
    command = [sys.executable, '-B', 'misplug.py', *args]
    if report_path:
        command += ['--html', str(report_path)]
    if fix:
        command += ['--fix', str(out / fix)]
        if env is None:
            print(f'正在验证 {name} 的 EDA 写回…', flush=True)
        else:
            print('模拟无 EDA 环境（仅本次调用清空 PATH 和 LCEDA_PRO）', file=log)
    row = {'id': name, 'expected_exit_code': expected, 'exit_code': None}
    records.append(row)

    print(f'\n== {name} ==\n> {subprocess.list2cmdline(command)}', file=log, flush=True)
    try:
        result = subprocess.run(command, cwd=HERE, env=env, capture_output=True, encoding='utf-8', errors='replace',
                                timeout=480 if fix else 60, check=False)
    except subprocess.TimeoutExpired as error:
        for captured in (error.stdout, error.stderr):
            if captured:
                print(captured.decode('utf-8', 'replace') if isinstance(captured, bytes) else captured, file=log)
        raise VerificationError(f'{name} 运行超时') from error
    print(result.stdout.rstrip(), file=log)
    if result.stderr:
        print(result.stderr.rstrip(), file=log)
    print(f'实际退出码 {result.returncode}，预期 {expected}', file=log, flush=True)
    row['exit_code'] = result.returncode
    require(result.returncode == expected, f'{name} 退出码 {result.returncode}，预期 {expected}')
    rendered = ''
    if report_path:
        require(report_path.is_file(), f'{name} 未生成 HTML 报告')
        rendered = report_path.read_text(encoding='utf-8')
        require('<!doctype html>' in rendered and '逐脚对照表' in rendered, f'{name} 的 HTML 报告不完整')
        row['report'] = report_path.name
    return row, result.stdout + result.stderr, rendered


def require_text(case, output, *pieces):
    for piece in pieces:
        require(piece in output, f'{case} 未找到证据「{piece}」')


def record_risks(row, output, report, count, *, projected=None):
    name = row['id']
    found = sum(line.strip().startswith('[高风险] ') for line in output.splitlines())
    require(found == count, f'{name} 输出 {found} 种高风险插法，预期 {count} 种')
    require_text(name, report, f'其中 {count} 种存在高风险')
    row['high_risk_candidates'] = found
    if projected is not None:
        require_text(name, output, f'模型中高风险插法由 {count} 种降到 {projected} 种')
        row['projected_high_risk_candidates'] = projected


def check_grid(row, output, report, *, driver=False, copy=False, numbers=None, pair=None):
    """分别核对常规方案的模拟结果和实际读回的副本，避免将两个检查范围混用。默认数字是 --key-redundant 的方案。"""
    label = '防呆副本' if copy else '按建议模拟'
    others, risks, cross = numbers or ((265, 102, 59) if driver else (119, 37, 19))
    expected = f'{label} · 不限整格错位，{others} 种其他接法中有 {risks} 种高风险，含 90° / 270° 的 {cross} 种'
    require_text(row['id'], output, expected)
    require_text(row['id'], report, '网格扩展检查', f'{label} · 查看 {others} 种接法',
                 pair or ('J4.1 12V ↔ a4988.R8 GND' if driver else 'J2.9 STEP ↔ J1.2 12V'))
    row['grid_after_keying'] = dict(other_connections=others, high_risk=risks, crosswise_high_risk=cross)


def drc_counts(text):
    return {board: [int(initial), int(checked)] for board, initial, checked in
            re.findall(r'(?m)[\\/]([^\\/\r\n]+\.epcb2)：[^\r\n]+；DRC 错误 (\d+) → (\d+)$', text)}


def csv_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as source:
        return {row['num']: row for row in csv.DictReader(source)}


def verify_eda(run, out, name, args, expected, expected_risks, paired, *, csv_module=False):
    folder = f'{name}-project'
    row, text, report = run(name, args, expected, fix=folder)
    before, separator, after = text.partition('复查副本（按防呆已实施计算）')
    require(separator, f'{name} 未执行副本复查')
    require(sum(line.strip().startswith('[高风险] ') for line in before.splitlines()) == expected_risks,
            f'{name} 写回前的高风险候选数应为 {expected_risks}')
    require(not any(line.strip().startswith('[高风险] ') for line in after.splitlines()),
            f'{name} 复查仍存在高风险')
    require_text(name, after, f'{paired}/{paired} 脚对上')
    require_text(name, before, '工程只读预检通过')
    check_grid(row, after, report, driver=csv_module, copy=True)
    if not csv_module:
        require_text(name, after, '可能的插错方式：3 种', '焊反面+向下错 1 位', '焊反面+转 180°+向右错 1 位')
        require(after.count('两块板的地没有接到一起') == 2, 'MCU 复查必须保留两种地线未连通的错插警告')
    require_text(name, report, '写回前检查', '写回后复查', f'{expected_risks} → 0', '实际装配时需实施')
    drc = drc_counts(text)
    expected_drc = {'base_pcb.epcb2': [0, 0]}
    if not csv_module:
        expected_drc['mcu_v2_pcb.epcb2'] = [0, 0]
    require(drc == expected_drc, f'{name} 的 PCB DRC 计数不符合预期：{drc}')

    copy = out / folder / PROJECT.name
    require((copy / 'misplug-demo.eprj3').is_file(), f'{name} 缺少工程副本')
    host = misplug.read(f'{copy / "pcb" / "base_pcb.epcb2"}@{"J3,J4" if csv_module else "J2"}')
    marked = [f'{p.ref}.{p.num}' for p in host if p.keyed]
    require(sorted(marked) == (['J4.2'] if csv_module else ['J2.2', 'J2.7']), f'{name} 主板标记与建议不一致')
    if csv_module:
        original = csv_rows(CASES / 'a4988.csv')
        remaining = csv_rows(out / folder / 'a4988.csv')
        removed = sorted(original.keys() - remaining.keys())
        require(removed == ['R2'] and all(original.get(pin) == data for pin, data in remaining.items()),
                f'{name} 的 CSV 副本与主板防呆标记数量不符或修改了保留脚位')
    else:
        module = misplug.read(f'{copy / "pcb" / "mcu_v2_pcb.epcb2"}@J1')
        removed = [f'{p.ref}.{p.num}' for p in module if p.keyed]
        require(sorted(removed) == ['J1.1', 'J1.8'], f'{name} 模块标记与建议不一致')
    row.update(project_copy=folder, high_risk_candidates=[expected_risks, 0], drc=drc,
               model_paired_pins=paired, host_marked_pins=marked, module_cut_pins=removed)
    print(f'[通过] {name} · 模型 {expected_risks} → 0 · {paired} 对脚 · PCB DRC 均为 0 → 0')

    # 直接用落盘的同一份副本扩大窗口，禁止把再次优化后的数字当作原方案的效果。
    refs = 'J3,J4' if csv_module else 'J2'
    module = str(out / folder / 'a4988.csv') if csv_module else f'{copy / "pcb" / "mcu_v2_pcb.epcb2"}@J1'
    wide_args = (f'{copy / "pcb" / "base_pcb.epcb2"}@{refs}', module, *args[2:], '--max-shift', '2')
    row, text, report = run(name + '-wide', wide_args, 1)
    residual = 3 if csv_module else 2
    record_risks(row, text, report, residual)
    require_text(name, text, '向下错 2 位' if csv_module else '向右错 1 位+向上错 1 位')
    print(f'[通过] {name} · 同一份副本扩大至 2 个针距 · 仍有 {residual} 种高风险姿态')


def verify_default_eda(run, out, args):
    """默认只剪两边都没接线的脚：写回 J2.7 / J1.8，副本复查仍有 2 种高风险，与模拟一致。"""
    name, folder = 'mcu-eda-default', 'mcu-eda-default-project'
    row, text, _ = run(name, args, 1, fix=folder)
    before, separator, after = text.partition('复查副本（按防呆已实施计算）')
    require(separator, f'{name} 未执行副本复查')
    require(sum(line.strip().startswith('[高风险] ') for line in after.splitlines()) == 2, f'{name} 复查应剩 2 种高风险')
    require_text(name, after, '11/11 脚对上')
    copy = out / folder / PROJECT.name
    marked = [f'{p.ref}.{p.num}' for p in misplug.read(f'{copy / "pcb" / "base_pcb.epcb2"}@J2') if p.keyed]
    removed = [f'{p.ref}.{p.num}' for p in misplug.read(f'{copy / "pcb" / "mcu_v2_pcb.epcb2"}@J1') if p.keyed]
    require(marked == ['J2.7'] and removed == ['J1.8'], f'{name} 的标记与默认方案不一致：{marked} {removed}')
    drc = drc_counts(text)
    require(drc == {'base_pcb.epcb2': [0, 0], 'mcu_v2_pcb.epcb2': [0, 0]}, f'{name} 的 PCB DRC 计数不符合预期：{drc}')
    row.update(project_copy=folder, high_risk_candidates=[14, 2], drc=drc, host_marked_pins=marked, module_cut_pins=removed)
    print(f'[通过] {name} · 默认只剪空脚 · 写回 J2.7 / J1.8 · 模型 14 → 2 · PCB DRC 均为 0 → 0')


def verify_v3_eda(run, out):
    """v3 默认方案写回：只剪两边都没接线的脚 J2.2、J2.9 / J1.1、J1.10，副本复查 15 → 0，再扩大到两个针距。"""
    name, folder = 'mcu-v3-eda', 'mcu-v3-eda-project'
    row, text, report = run(name, (*MCU_V3, '--audit-grid'), 1, fix=folder)
    before, separator, after = text.partition('复查副本（按防呆已实施计算）')
    require(separator, f'{name} 未执行副本复查')
    require(sum(line.strip().startswith('[高风险] ') for line in before.splitlines()) == 15, f'{name} 写回前应有 15 种高风险')
    require(not any(line.strip().startswith('[高风险] ') for line in after.splitlines()), f'{name} 复查仍存在高风险')
    require_text(name, before, '工程只读预检通过')
    require_text(name, after, '12/12 脚对上', '可能的插错方式：2 种', '焊反面+向下错 1 位')
    require_text(name, report, '写回前检查', '写回后复查', '15 → 0')
    check_grid(row, after, report, copy=True, numbers=(167, 74, 52), pair=V3_GRID_PAIR)
    drc = drc_counts(text)
    require(drc == {'base_v3_pcb.epcb2': [0, 0], 'mcu_v3_pcb.epcb2': [0, 0]}, f'{name} 的 PCB DRC 计数不符合预期：{drc}')
    pcb = out / folder / V3.name / 'pcb'
    marked = sorted(f'{p.ref}.{p.num}' for p in misplug.read(f'{pcb / "base_v3_pcb.epcb2"}@J2') if p.keyed)
    removed = sorted(f'{p.ref}.{p.num}' for p in misplug.read(f'{pcb / "mcu_v3_pcb.epcb2"}@J1') if p.keyed)
    require(marked == ['J2.2', 'J2.9'] and removed == ['J1.1', 'J1.10'], f'{name} 的标记与建议不一致：{marked} {removed}')
    row.update(project_copy=folder, high_risk_candidates=[15, 0], drc=drc, model_paired_pins=12,
               host_marked_pins=marked, module_cut_pins=removed)
    print(f'[通过] {name} · 写回 J2.2、J2.9 / J1.1、J1.10 · 模型 15 → 0 · PCB DRC 均为 0 → 0')

    wide = (f'{pcb / "base_v3_pcb.epcb2"}@J2', f'{pcb / "mcu_v3_pcb.epcb2"}@J1', *MCU_V3[2:], '--max-shift', '2')
    row, text, report = run(name + '-wide', wide, 1)
    record_risks(row, text, report, 3)
    require_text(name, text, '转 180°+向左错 2 位')
    print(f'[通过] {name} · 同一份副本扩大至 2 个针距 · 仍有 3 种高风险姿态')


def verify(out, log, summary, use_eda):
    def run(name, args, code, **options):
        return run_case(out, log, summary['cases'], name, args, code, **options)

    mcu_v1 = (f'{BASE}@J2', f'{PCB}/mcu_v1_pcb.epcb2@J1', *MCU)
    mcu_v2 = (f'{BASE}@J2', f'{PCB}/mcu_v2_pcb.epcb2@J1', *MCU)
    mcu_audit = (*mcu_v2, '--audit-grid')
    driver_audit = (*DRIVER, '--audit-grid')
    row, text, html = run('mcu-v1', mcu_v1, 2)
    pair = 'J2.1 12V ↔ J1.2 GND'
    require_text(row['id'], text, pair, '镜像')
    require_text(row['id'], html, pair)
    print(f'[通过] MCU v1 · 退出码 2 · 镜像风险 · {pair}')

    row, text, html = run('mcu-v2', mcu_audit, 1)
    require_text(row['id'], text, '预期插法', '12/12 脚对上', '堵住主板 J2.7 的孔，剪掉模块 J1.8 的针', '--key-redundant')
    record_risks(row, text, html, 14, projected=2)
    check_grid(row, text, html, numbers=(199, 97, 64))
    print('[通过] MCU v2 · 退出码 1 · 12 对脚 · 默认只剪空脚，防呆模拟 14 → 2')

    row, text, html = run('mcu-v2-redundant', (*mcu_audit, '--key-redundant'), 1)
    require_text(row['id'], text, '堵住主板 J2.7、J2.2 的孔，剪掉模块 J1.8、J1.1 的针', '剪之前请确认剩下的脚载流够用')
    record_risks(row, text, html, 14, projected=0)
    check_grid(row, text, html)
    print('[通过] MCU v2 · --key-redundant 复现宣传片 · 防呆模拟 14 → 0')

    row, text, html = run('mcu-v3', (*MCU_V3, '--audit-grid'), 1)
    require_text(row['id'], text, '14/14 脚对上', '堵住主板 J2.2、J2.9 的孔，剪掉模块 J1.1、J1.10 的针',
                 '实施后另有 1 种错插需要复核：焊反面+向下错 1 位')
    require('载流' not in text, 'v3 默认方案只剪两边都没接线的脚，不应剪重复脚')
    record_risks(row, text, html, 15, projected=0)
    check_grid(row, text, html, numbers=(167, 74, 52), pair=V3_GRID_PAIR)
    print('[通过] MCU v3 · 退出码 1 · 接口加宽一列空针 · 默认只剪空脚，防呆模拟 15 → 0，不剪地线')

    row, text, html = run('a4988', driver_audit, 1)
    pair = 'J4.1 12V ↔ a4988.L8 DIR'
    require_text(row['id'], text, f'转 180°：12V 灌进信号脚：{pair}', '预留一个两边都不接的针位')
    require_text(row['id'], html, pair)
    require('建议：' not in text, 'A4988 默认不应给出剪重复脚的方案')
    record_risks(row, text, html, 10)
    print(f'[通过] A4988 · 退出码 1 · 反插 {pair} · 默认没有只剪空脚的方案')

    row, text, html = run('a4988-redundant', (*driver_audit, '--key-redundant'), 1)
    require_text(row['id'], text, '堵住主板 J4.2 的孔，剪掉模块 a4988.R2 的针')
    record_risks(row, text, html, 10, projected=0)
    check_grid(row, text, html, driver=True)
    print('[通过] A4988 · --key-redundant · 防呆模拟 10 → 0')

    row, text, _ = run('a4988-no-fix', DRIVER, 1, report=False, fix='a4988-no-fix-project',
                       env={**os.environ, 'PATH': '', 'LCEDA_PRO': ''})
    require_text(row['id'], text, '当前检查没有可写回的防呆方案')
    require(not (out / 'a4988-no-fix-project').exists(), '没有方案时不应生成工程副本')
    print('[通过] A4988 · 默认没有方案 · 不调用 EDA、不写副本')

    row, text, html = run('a4988-180', (*DRIVER, '--face', 'front', '--turn', '180'), 2)
    require_text(row['id'], text, '180°（指定）', '参考插法存在严重冲突', pair)
    require_text(row['id'], html, '参考角度 180°', pair)
    print('[通过] A4988 · 锁定正面 180° · 参考接线冲突')

    row, text, html = run('oled-vcc', (f'{BASE}@J6', 'cases/oled_vcc.csv', *OLED, '--role', 'module:VCC=3.3V'), 2)
    pair = 'J6.2 3V3 ↔ oled_vcc.2 GND'
    require_text(row['id'], text, pair)
    require_text(row['id'], html, pair)
    print(f'[通过] OLED VCC 在前 · 退出码 2 · {pair}')

    oled_gnd = (f'{BASE}@J6', 'cases/oled_gnd.csv', *OLED)
    row, text, html = run('oled-gnd', (*oled_gnd, '--role', 'module:VCC=3.3V'), 1)
    require_text(row['id'], text, '4/4 脚对上', 'VCC(3.3V)')
    require_text(row['id'], html, 'VCC（3.3 V）')
    print('[通过] OLED GND 在前 · 退出码 1 · 参考姿态 4 对脚配合，其他候选仍需复核')

    row, text, html = run('oled-voltage-unknown', oled_gnd, 1)
    require_text(row['id'], text, '电压不明，请核对能否相连')
    require_text(row['id'], html, 'VCC（电压未知）')
    print('[通过] OLED 电压未设置 · 退出码 1 · 提示复核 VCC')

    rpi = ('cases/rpi40.csv', '--face', 'front', '--expect', '1=1', '--expect', '2=2')
    row, text, html = run('rpi40', rpi, 1)
    pair = 'rpi40.39 GND ↔ rpi40.2 5V'
    require_text(row['id'], text, '40/40 脚对上', f'转 180°：电源碰地：{pair}')
    record_risks(row, text, html, 17)
    print(f'[通过] 40 针 GPIO（样例外）· 退出码 1 · 转 180° {pair} · 默认没有只剪空脚的方案')
    row, text, html = run('rpi40-redundant', (*rpi, '--key-redundant'), 1)
    require_text(row['id'], text, '堵住主板 rpi40.14、rpi40.39 的孔')
    record_risks(row, text, html, 17, projected=0)
    print('[通过] 40 针 GPIO · --key-redundant · 防呆模拟 17 → 0')

    row, text, _ = run('invalid-designator', (f'{BASE}@J999', f'{PCB}/mcu_v2_pcb.epcb2@J1'), 3, report=False)
    require_text(row['id'], text, '没有 J999')
    print('[通过] 输入错误 · 退出码 3 · 定位到不存在的位号 J999')

    row, text, _ = run('missing-file', (f'{BASE}@J2', 'missing-board.epcb2@J1'), 3, report=False)
    require_text(row['id'], text, '找不到', 'missing-board.epcb2')
    print('[通过] 输入错误 · 找不到文件')
    row, text, _ = run('missing-eda', mcu_v2, 3, report=False, fix='no-eda-project',
                       env={**os.environ, 'PATH': '', 'LCEDA_PRO': ''})
    require_text(row['id'], text, '找不到 lceda-pro')
    require(not (out / 'no-eda-project').exists(), '客户端不可用时留下了不完整副本')
    print('[通过] 模拟 EDA 不可用 · 未发布副本')

    if use_eda:
        summary['eda_already_connected'] = misplug.lceda('doctor').get('connected')
        verify_drc(log, summary)
        summary['eda_bridge_version'] = misplug.lceda('doctor').get('bridgeVersion')
        verify_eda(run, out, 'mcu-eda', (*mcu_audit, '--key-redundant'), 1, 14, 10)
        verify_eda(run, out, 'a4988-eda', (*driver_audit, '--key-redundant'), 1, 10, 15, csv_module=True)
        verify_default_eda(run, out, mcu_v2)
        verify_v3_eda(run, out)


def write_index(out, summary):
    labels = {
        'mcu-v1': '主控 v1 · 镜像接线', 'mcu-v2': '主控 v2 · 默认只剪空脚',
        'mcu-v2-redundant': '主控 v2 · 允许剪重复脚', 'a4988': 'A4988 · 枚举错插',
        'a4988-redundant': 'A4988 · 允许剪重复脚', 'a4988-no-fix': 'A4988 · 无方案不写回', 'a4988-180': 'A4988 · 锁定 180°',
        'oled-vcc': 'OLED · VCC 在前', 'oled-gnd': 'OLED · GND 在前',
        'oled-voltage-unknown': 'OLED · 电压缺失', 'rpi40': '40 针 GPIO · 样例外',
        'rpi40-redundant': '40 针 GPIO · 允许剪重复脚', 'invalid-designator': '位号不存在',
        'missing-file': '文件不存在', 'missing-eda': '模拟缺少 EDA',
        'mcu-eda': '主控 v2 · 副本复查', 'a4988-eda': 'A4988 · 副本复查',
        'mcu-eda-wide': '主控 v2 · 扩至两个针距', 'a4988-eda-wide': 'A4988 · 扩至两个针距',
        'mcu-eda-default': '主控 v2 · 默认方案写回', 'mcu-v3': '主控 v3 · 接口加宽一列空针',
        'mcu-v3-eda': '主控 v3 · 默认方案写回', 'mcu-v3-eda-wide': '主控 v3 · 扩至两个针距',
    }
    passed = summary['status'] == 'passed'
    mode = '含 EDA 工程写回' if summary['mode'] == 'eda' else '离线检查'
    count = len(summary['cases'])
    status = f'{count} 项符合预期' if passed else '验收中断'
    links = '<a href="terminal.log">终端记录</a>　<a href="summary.json">数据与文件校验</a>'
    body = [f'<header>misplug　/　{mode}　·　Python {summary["python_version"]}</header>',
            f'<h1>{status}</h1><p>{links}</p>']
    if not passed:
        body.append(f'<p class="box lv5">{escape(summary["error"])}</p>')
    else:
        if summary.get('board_drc'):
            bridge = escape(str(summary.get('eda_bridge_version') or '版本未知'))
            body.append(f'<p class="box lv0">嘉立创 EDA {bridge}　·　示例工程和 v3 工程共五块板的原理图与 PCB 均通过 DRC。'
                        '每次写回均未新增 PCB 违规。</p>')
        size = len(summary['source_sha256']['before'])
        body.append(f'<p class="mute">{size} 个输入文件校验一致。验收通过表示诊断符合预期。'
                    '高风险计数仅限当前模型，实际装配还需验证。</p>')
    if passed:
        wanted = ('mcu-eda', 'a4988-eda') if summary['mode'] == 'eda' else ('mcu-v2-redundant', 'a4988-redundant')
        audited = [row for row in summary['cases'] if row['id'] in wanted]
        body.append('<h2>同一套防呆，错得更远会怎样？</h2>'
                    '<p>允许剪重复脚的方案（--key-redundant）在默认范围内把高风险接法降到了零。'
                    '如果模块能横过来，或只插进几根针，仍可能发生冲突。</p>'
                    '<div class="grid" style="margin-bottom:10px">')
        for row in audited:
            data = row['grid_after_keying']
            title = '主控 v2' if row['id'].startswith('mcu') else 'A4988'
            body.append(f'<div class="box lv3"><a href="{row["report"]}">{title} · 查看接触脚对</a>'
                        f'<p>不限整格错位时有 <strong>{data["high_risk"]}</strong> 种高风险接法，'
                        f'其中 <strong>{data["crosswise_high_risk"]}</strong> 种来自横插。</p></div>')
        body.append('</div><p class="mute">默认最多错一个针距。扩展检查包括横插，不计外壳、板框和元件碰撞。'
                    '数字是模型中的不同接法数量，不能当作事故概率。</p>')
    body.append('<h2>案例与证据</h2><div style="overflow:auto"><table><thead><tr><th>查看报告</th>'
                '<th>退出码 / 预期</th><th>高风险姿态</th><th>工程副本</th></tr></thead><tbody>')
    for row in summary['cases']:
        title = labels[row['id']]
        href = row.get('report', 'terminal.log')
        actual = row['exit_code'] if row['exit_code'] is not None else '未完成'
        risk = row.get('high_risk_candidates')
        if isinstance(risk, list):
            risk = f'{risk[0]} → {risk[1]} · 复查'
        elif 'projected_high_risk_candidates' in row:
            risk = f'{risk} → {row["projected_high_risk_candidates"]} · 模拟'
        elif risk is not None:
            risk = f'仍有 {risk} 种'
        project = f'<a href="{row["project_copy"]}/">查看副本</a>' if row.get('project_copy') else '—'
        body.append(f'<tr><td><a href="{href}">{title}</a></td><td>{actual} / {row["expected_exit_code"]}</td>'
                    f'<td>{risk or "—"}</td><td>{project}</td></tr>')
    body.append('</tbody></table></div><p class="mute">1 表示需复核，2 表示参考接线冲突或无法插合，'
                '3 表示输入或运行错误。破折号表示该项未统计。</p>')
    if passed:
        body.append('<h2>复核重点</h2><p>默认只剪两边都没接线的脚：主控 v2 模拟后仍有 2 种高风险，A4988 没有可用方案。'
                    '加 --key-redundant 剪一根重复的地线可降到 0，但剪之前要确认载流，主控 v2 仍有两种错插地线不通。'
                    'A4988 的信号名差异需要对照原理图。写回复查的预期退出码均为 1。</p>'
                    '<p>主控 v3 把接口加宽一列两边都不接线的针位，默认方案就从 15 降到 0，不用剪地线。'
                    '仍有 1 种错插两块板的地不通，需要复核；错到两个针距时仍有 3 种高风险。</p>')
        if summary['mode'] == 'eda':
            body.append('<p class="box lv3">--key-redundant 方案的高风险降至 0 适用于默认一个针距。保持同一份防呆方案，'
                        '将范围扩大到两个针距后，主控仍有 2 种、A4988 仍有 3 种高风险姿态。</p>')
    style = STYLE + 'body{max-width:880px}h1{font-size:32px;margin:10px 0}table{width:100%}td,th{padding:9px 6px;white-space:nowrap}a{color:var(--SIG)}.mute{margin-top:12px}'
    page = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            f'<title>misplug · {status}</title><style>{style}</style><body>' + '\n'.join(body) + '</body></html>')
    (out / 'index.html').write_text(page, encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, help='在新目录保留证据，默认创建并保留系统临时目录')
    parser.add_argument('--eda', action='store_true', help='同时通过本机嘉立创 EDA 专业版验证两次写回')
    args = parser.parse_args()
    if args.out is None:
        out = Path(tempfile.mkdtemp(prefix='misplug-demo-'))
    else:
        out = args.out.resolve()
        if CASES == out or CASES in out.parents:
            parser.error('输出目录必须位于样例目录之外')
        try:
            out.mkdir(parents=True)
        except OSError as error:
            parser.error(f'无法创建新输出目录：{error}')

    summary = {'status': 'failed', 'mode': 'eda' if args.eda else 'offline',
               'python_version': platform.python_version(), 'cases': [], 'terminal_log': 'terminal.log'}
    print(f'证据目录：{out}')
    with (out / 'terminal.log').open('w', encoding='utf-8') as log:
        print(f'Python {summary["python_version"]} · {summary["mode"]}', file=log)
        try:
            before = source_hashes()
            summary['source_sha256'] = {'before': before, 'unchanged': None}
            try:
                verify(out, log, summary, args.eda)
            finally:
                after = source_hashes()
                summary['source_sha256']['unchanged'] = (after == before)
                if after != before:
                    summary['source_sha256']['after'] = after
                    raise VerificationError('样例工程或引脚表的 SHA-256 发生变化')
                print(f'[通过] 样例输入 SHA-256 校验一致（{len(before)} 个文件）')
                print(f'样例输入 SHA-256 校验一致（{len(before)} 个文件）', file=log)
            summary['status'] = 'passed'
        except (VerificationError, misplug.InputError, OSError) as error:
            summary['error'] = str(error)
            print(f'[失败] {error}', file=sys.stderr)
            print(f'[失败] {error}', file=log)
    (out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    write_index(out, summary)
    if summary['status'] == 'failed':
        print('请查看证据目录中的 terminal.log 和 summary.json', file=sys.stderr)
        return 1
    print(f'验证通过 · {len(summary["cases"])} 项 · {out}')
    return 0


if __name__ == '__main__':
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding='utf-8')
    sys.exit(main())
