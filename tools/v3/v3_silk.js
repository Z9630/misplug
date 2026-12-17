// 主控 PCB 丝印上的板名从 mcu v2 改为 mcu v3，改完回读核对再保存
const b = await board(CFG.DST);
await open(b.pcb.uuid);
const old = (await eda.pcb_PrimitiveString.getAll()).filter(s => s.getState_Text() === 'mcu v2');
if (old.length !== 1) throw new Error('应有 1 处 mcu v2 丝印，实际 ' + old.length);
await eda.pcb_PrimitiveString.modify(old[0], {text: 'mcu v3'});
const now = (await eda.pcb_PrimitiveString.getAll()).map(s => s.getState_Text());
if (now.includes('mcu v2') || now.filter(t => t === 'mcu v3').length !== 1) throw new Error('丝印没有改成 mcu v3：' + now.join(','));
if (!(await eda.pcb_Document.save())) throw new Error('保存失败');
return {board: b.name, text: 'mcu v2 → mcu v3'};
