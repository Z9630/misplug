// 12V 原走线贴着新空列。改成：原 2 脚（新 4 脚）往上出，绕到新空列外侧，再斜回原竖线
const b = await board(CFG.DST);
await open(b.pcb.uuid);
const L = eda.pcb_PrimitiveLine, all = await L.getAll();
const find = (x1, y1, x2, y2) => all.find(l => l.getState_Net() === '12V' && Math.abs(l.getState_StartX() - x1) < 0.01 && Math.abs(l.getState_StartY() - y1) < 0.01 && Math.abs(l.getState_EndX() - x2) < 0.01 && Math.abs(l.getState_EndY() - y2) < 0.01);
const diag = find(378.986, 126.815, 302.2145, 203.5865), vert = find(302.2145, 203.5865, 302.2145, 784.294);
if (!diag || !vert) throw new Error('没找到要改的 12V 走线');
const w = vert.getState_LineWidth(), X = 215, TOP = 60, BEND = 300, x0 = 302.2145;
await L.delete([diag, vert]);
const pts = [[378.986, 126.815], [378.986, TOP], [X, TOP], [X, BEND], [x0, BEND + (x0 - X)], [x0, 784.294]];
for (let i = 1; i < pts.length; i++) await L.create('12V', 1, ...pts[i - 1], ...pts[i], w);
await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
const pad = (await (await eda.pcb_PrimitiveComponent.getAll()).find(c => c.getState_Designator() === 'J1').getAllPins())[0];
const res = await eda.pcb_Drc.checkDetailed({});
if (res.state !== 'passed' || res.totalCount !== 0) throw new Error('第 4 步主控 DRC 未通过：' + res.totalCount);
const saved = await eda.pcb_Document.save();
if (saved !== true) throw new Error('第 4 步主控保存失败');
const kinds = {};
for (const v of res.violations || []) { const k = [v.ruleName, v.obj1Type, v.obj2Type, Math.round(v.position.x), Math.round(v.position.y)].join('|'); kinds[k] = (kinds[k] || 0) + 1; }
return {pad: pad.getState_Pad ? pad.getState_Pad() : null, drc: res.state, total: res.totalCount, saved, kinds};
