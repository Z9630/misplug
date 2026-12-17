// 删除板子只删板子记录，它的原理图、PCB 文档还留在工程里，这里一并删掉
const sch = await eda.dmt_Schematic.getAllSchematicsInfo(), pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const used = new Set((await eda.dmt_Board.getAllBoardsInfo()).flatMap(b => [b.schematic?.uuid, b.pcb?.uuid]));
const log = [];
for (const s of sch) if (!used.has(s.uuid)) log.push(['sch', s.name, await eda.dmt_Schematic.deleteSchematic(s.uuid)]);
for (const p of pcbs) if (!used.has(p.uuid)) log.push(['pcb', p.name, await eda.dmt_Pcb.deletePcb(p.uuid)]);
await eda.dmt_Project.waitForReady();
log.push(['left', (await eda.dmt_Schematic.getAllSchematicsInfo()).map(s => s.name).join(','), (await eda.dmt_Pcb.getAllPcbsInfo()).map(p => p.name).join(',')]);
return log;
