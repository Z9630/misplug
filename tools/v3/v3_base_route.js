// base_v3：14 针母座焊盘比原 12 针大 4 mil，J2 附近部分走线不满足安全间距。只拆这些网络重新自动布线，其余走线保留
const b = await board(CFG.DST); await open(b.pcb.uuid);
const res0 = await eda.pcb_Drc.checkDetailed({});
const lines = await eda.pcb_PrimitiveLine.getAll(), vias = await eda.pcb_PrimitiveVia.getAll();
const byId = Object.fromEntries([...lines, ...vias].map(p => [p.getState_PrimitiveId(), p]));
// 信号和电源网络整网重布；GND 主要靠铺铜，只拆违规的那几段
const flagged = new Set((res0.violations || []).flatMap(v => [v.obj1, v.obj2]).filter(id => byId[id]));
const nets = [...new Set([...flagged].map(id => byId[id].getState_Net()).filter(Boolean))];
const rip = [...lines, ...vias].filter(p => p.getState_Net() === 'GND' ? flagged.has(p.getState_PrimitiveId()) : nets.includes(p.getState_Net()));
await eda.pcb_PrimitiveLine.delete(rip.filter(p => lines.includes(p)));
await eda.pcb_PrimitiveVia.delete(rip.filter(p => vias.includes(p)));
const routed = await eda.pcb_Document.autoRouting({RoutingNets: nets, existingPrimitiveMode: 'keep'});
await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
const res = await eda.pcb_Drc.checkDetailed({});
if (routed.success !== true || routed.failedNets?.length) throw new Error('第 7 步底板自动布线失败：' + JSON.stringify(routed.failedNets));
if (res.state !== 'passed' || res.totalCount !== 0) throw new Error('第 7 步底板 DRC 未通过：' + res.totalCount);
const saved = await eda.pcb_Document.save();
if (saved !== true) throw new Error('第 7 步底板保存失败');
const kinds = {};
for (const v of res.violations || []) { const k = [v.obj1Type, v.obj2Type, byId[v.obj1]?.getState_Net() || '', Math.round(v.position.x), Math.round(v.position.y)].join('|'); kinds[k] = (kinds[k] || 0) + 1; }
return {before: res0.totalCount, nets, ripped: rip.length, routed: {success: routed.success, ok: routed.successNetsCount, total: routed.totalNetsCount, failed: routed.failedNets, ms: routed.duration}, after: res.totalCount, drc: res.state, saved, kinds};
