// 复制 mcu_v2 为 mcu_v3，原理图里把 J1 换成 2×7 排针：原第 n 脚的网络挪到新第 n+2 脚，新 1、2 脚空着
const {SRC, DST, REF, DEVICE, EMPTY} = CFG;   // EMPTY：原接口上本来就空着、没有引出线的脚
const b = await board(DST);
if (!b) throw new Error('找不到 ' + DST + '，先跑 v3_rename.js');
await open((await eda.dmt_Schematic.getSchematicInfo(b.schematic.uuid)).page[0].uuid);
const old = (await eda.sch_PrimitiveComponent.getAll()).find(c => c.getState_Designator() === REF);
const oldPins = await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(old.getState_PrimitiveId());
const at = Object.fromEntries(oldPins.map(p => [p.getState_PinNumber(), [p.getState_X(), p.getState_Y()]]));
const stubs = (await eda.sch_PrimitiveWire.getAll()).filter(w => { const l = w.getState_Line(); return Object.values(at).some(([x, y]) => l[0] === x && l[1] === y); });
const nets = {};
for (const w of stubs) { const l = w.getState_Line(); const n = Object.keys(at).find(k => at[k][0] === l[0] && at[k][1] === l[1]); nets[n] = [w.getState_Net(), l[2] - l[0]]; }
if (Object.keys(at).filter(n => !nets[n]).sort().join() !== EMPTY.join()) throw new Error(REF + ' 短线与原板不符：' + JSON.stringify(nets));
const [dev] = (await eda.lib_Device.search(DEVICE)).filter(d => d.name === DEVICE);
const x = old.getState_X(), y = old.getState_Y();
await eda.sch_PrimitiveWire.delete(stubs);
await eda.sch_PrimitiveComponent.delete(old);
const fresh = await eda.sch_PrimitiveComponent.create(dev, x, y - 10);
await eda.sch_PrimitiveComponent.modify(fresh, {designator: REF});
const pins = await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(fresh.getState_PrimitiveId());
const made = [];
for (const p of pins) {
  const n = Number(p.getState_PinNumber()), src = nets[String(n - 2)];
  if (!src) continue;                                // 新增的 1、2 脚不接线
  const px = p.getState_X(), py = p.getState_Y();
  await eda.sch_PrimitiveWire.create([px, py, px + src[1], py], src[0]);
  made.push([n, src[0]]);
}
await eda.sch_Document.save();
return {board: b.name, newPins: pins.map(p => [p.getState_PinNumber(), p.getState_X(), p.getState_Y()]), wired: made.sort((a, b) => a[0] - b[0])};
