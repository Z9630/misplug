// 排针上不接线的脚打「非连接标识」，与 v2 原图一致，原理图检查不再报悬空引脚
const res = {};
for (const [name, ref] of [['mcu_v3', 'J1'], ['base_v3', 'J2']]) {
  const b = await board(name);
  await open(b.schematic.page[0].uuid);
  const c = (await eda.sch_PrimitiveComponent.getAll()).find(c => c.getState_Designator() === ref);
  const pins = await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(c.getState_PrimitiveId());
  const wires = (await eda.sch_PrimitiveWire.getAll()).map(w => w.getState_Line());
  const touched = p => wires.some(l => [[l[0], l[1]], [l[l.length - 2], l[l.length - 1]]].some(([x, y]) => x === p.getState_X() && y === p.getState_Y()));
  const nc = [];
  for (const p of pins) if (!touched(p) && !p.getState_NoConnected()) { const a = p.toAsync(); a.setState_NoConnected(true); await a.done(); nc.push(p.getState_PinNumber()); }
  await eda.sch_Document.save();
  res[name] = nc.sort((a, b) => a - b);
}
return res;
