// mcu_v3 PCB：导入原理图变更，把 14 针 J1 摆到新 3~14 脚与原 1~12 脚重合的位置
const {DST, REF} = CFG;
const b = await board(DST);
await open(b.pcb.uuid);
const pads = async () => { const c = (await eda.pcb_PrimitiveComponent.getAll()).find(c => c.getState_Designator() === REF);
  return c && [c, Object.fromEntries((await c.getAllPins()).map(p => [p.getState_PadNumber ? p.getState_PadNumber() : p.getState_PinNumber(), [p.getState_X(), p.getState_Y(), p.getState_Net()]]))]; };
const [oldC, oldPads] = await pads();
const before = {fp: oldC.getState_Footprint().name, x: oldC.getState_X(), y: oldC.getState_Y(), rot: oldC.getState_Rotation(), layer: oldC.getState_Layer(), pads: oldPads};
if (!(await eda.pcb_Document.importChanges(undefined, true))) throw new Error('导入未成功');
let got;
for (let i = 0; i < 40 && !((got = await pads()) && Object.keys(got[1]).length === 14); i++) await new Promise(r => setTimeout(r, 500));
if (!got || Object.keys(got[1]).length !== 14) throw new Error('导入后 ' + REF + ' 不是 14 脚，未保存');
const [c, p0] = got;
const imported = {fp: c.getState_Footprint().name, x: c.getState_X(), y: c.getState_Y(), rot: c.getState_Rotation(), layer: c.getState_Layer()};
// 新 3 脚对准原 1 脚，原有走线保持连在焊盘上
const dx = oldPads['1'][0] - p0['3'][0], dy = oldPads['1'][1] - p0['3'][1];
await eda.pcb_PrimitiveComponent.modify(c, {x: c.getState_X() + dx, y: c.getState_Y() + dy});
const [c2, p1] = await pads();
const moved = Object.keys(oldPads).every(n => Math.abs(p1[String(+n + 2)][0] - oldPads[n][0]) < 1e-3 && Math.abs(p1[String(+n + 2)][1] - oldPads[n][1]) < 1e-3 && p1[String(+n + 2)][2] === oldPads[n][2]);
if (!moved) throw new Error('新 3~14 脚没有与原 1~12 脚重合，未保存：' + JSON.stringify(p1));
await eda.pcb_Document.save();
return {before, imported, dx, dy, after: p1};
