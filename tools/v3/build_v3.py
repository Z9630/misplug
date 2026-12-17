"""从 cases/misplug-demo 从零生成 misplug-v3 工程（base_v3 + mcu_v3）：AI 写的脚本经 lceda-pro CLI 驱动嘉立创EDA，每个会话做一步，便于复核和录屏。
用法：python -B -X utf8 build_v3.py 新目录 [--show]      --show 时打开嘉立创EDA 窗口（录屏用），否则无界面
各步骤的 JS 在本目录；改名、删板等分会话进行的原因见同目录 README.md。"""
import json, shutil, sys
from pathlib import Path
from tempfile import TemporaryDirectory
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from misplug import check_session, lceda

HERE = Path(__file__).parent
COMMON = (HERE / 'common.js').read_text('utf-8')
CFG = {'mcu': "const CFG = {SRC: 'mcu_v2', DST: 'mcu_v3', REF: 'J1', DEVICE: 'PZ254V-12-14P', EMPTY: ['8']};\n",
       'base': "const CFG = {SRC: 'base', DST: 'base_v3', REF: 'J2', DEVICE: 'PM254-2-07-Z-8.5', EMPTY: ['7']};\n"}
VIEW = 'await Promise.race([eda.dmt_EditorControl.zoomToAllPrimitives().catch(() => false), new Promise(r => setTimeout(r, 5000))]); await new Promise(r => setTimeout(r, 4000)); return true;\n'
STEPS = [  # (说明, 板子配置, 脚本)
    ('改名：mcu_v2 → mcu_v3、base → base_v3，删掉用不到的 mcu_v1', None, 'v3_rename.js'),
    ('主控原理图：J1 换成 2×7 排针，原 n 脚网络挪到 n+2 脚', 'mcu', 'v3_sch.js'),
    ('主控 PCB：导入变更，新 3~14 脚对准原 1~12 脚', 'mcu', 'v3_pcb.js'),
    ('主控 PCB：12V 走线绕开新空列，重铺铜', 'mcu', 'v3_route.js'),
    ('底板原理图：J2 换成 2×7 母座', 'base', 'v3_sch.js'),
    ('底板 PCB：导入变更并对位', 'base', 'v3_pcb.js'),
    ('底板 PCB：间距不足的网络拆线重布', 'base', 'v3_base_route.js'),
    ('两张原理图：不接线的排针脚打非连接标识', None, 'v3_nc.js'),
    ('清理 mcu_v1 留下的文档', None, 'v3_orphans.js'),
    ('原理图改名为 板名_sch', None, 'v3_schname.js'),
    ('主控 PCB：丝印板名改为 mcu v3', 'mcu', 'v3_silk.js'),
]


def main():
    out, show = Path(sys.argv[1]).resolve(), '--show' in sys.argv  # EDA 按自己的目录解析相对路径，必须给绝对路径
    if out.exists():
        raise SystemExit(f'{out} 已存在，请换一个新目录')
    shutil.copytree(ROOT / 'cases' / 'misplug-demo', out)
    (out / 'misplug-demo.eprj3').rename(out / 'misplug-v3.eprj3')
    project = out / 'misplug-v3.eprj3'
    data = json.loads(project.read_text('utf-8'))
    data.update(name='misplug-v3', content='misplug 参赛案例 v3：主控排针加宽为 2×7，预留一列两边都不接线的防呆针位')
    project.write_text(json.dumps(data, ensure_ascii=False, indent=2), 'utf-8', newline='\n')
    with TemporaryDirectory(prefix='misplug-v3-') as tmp:
        run_steps(project, Path(tmp) / 'step.js', show)
    print('完成：' + str(project))


def check_route(js, result, step):
    if js not in ('v3_route.js', 'v3_base_route.js'):
        return
    if not isinstance(result, dict) or result.get('saved') is not True or result.get('drc') != 'passed':
        raise SystemExit(f'第 {step} 步检查或保存未通过：{result}')
    count = result.get('total' if js == 'v3_route.js' else 'after')
    if type(count) is not int or count != 0:
        raise SystemExit(f'第 {step} 步 DRC 未通过：{result}')
    if js == 'v3_base_route.js':
        routed = result.get('routed')
        if not isinstance(routed, dict) or routed.get('success') is not True or routed.get('failed'):
            raise SystemExit(f'第 {step} 步自动布线失败：{result}')


def run_steps(project, script, show):
    for i, (what, cfg, js) in enumerate(STEPS, 1):
        print(f'[{i}/{len(STEPS)}] {what}', flush=True)
        code = f'const SHOW = {str(show).lower()};\n' + (CFG[cfg] if cfg else '') + COMMON + (HERE / js).read_text('utf-8')
        script.write_text(code, 'utf-8', newline='\n')
        session = str(lceda('open', '--path', project.as_posix(), '--headless', 'false' if show else 'true')['sessionId'])
        try:
            profile = json.loads(project.read_text('utf-8'))['profile']  # 冷启动时第一次调用可能卡住：先只读预检，超时在同一会话再查一次
            check_session(session, [u for u, pcb in profile['pcbs'].items() if pcb.get('board') in profile['boards']])
            result = lceda('invoke', '--session', session, '--code-file', str(script), '--timeout', '300000')
            check_route(js, result, i)
            if show:  # 录屏：改完缩放到全图，停 4 秒再关窗口
                script.write_text(VIEW, 'utf-8', newline='\n')
                lceda('invoke', '--session', session, '--code-file', str(script), '--timeout', '60000')
        finally:
            lceda('session', 'close', '--session', session, '--destroy', 'true')

        print('    ' + json.dumps(result, ensure_ascii=False)[:300], flush=True)


main()
