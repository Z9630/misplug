// misplug-v3 工程里原地改名。排序位置与创建顺序一致，modifyBoardName 才不会改错板子（见同目录 README.md）
const names = async () => (await eda.dmt_Board.getAllBoardsInfo()).map(b => [b.name, b.schematic?.name, b.pcb?.name].join('/'));
const log = [await names()];
for (const [from, to] of [['mcu_v2', 'mcu_v3'], ['base', 'base_v3']]) {
  if (!(await board(to))) {
    let ok = false, tries = [];
    for (let i = 0; i < 20 && !ok; i++) {             // 刚打开工程时改名会直接返回 false，要重试调用本身
      tries.push(await eda.dmt_Board.modifyBoardName(from, to));
      for (let j = 0; j < 6 && !(ok = (await board(to)) && !(await board(from))); j++) { await eda.dmt_Project.waitForReady(); await new Promise(r => setTimeout(r, 500)); }
    }
    log.push(`${from}→${to} 调用 ${tries.length} 次：${tries.join(',')}`);
    if (!ok) throw new Error(`改名 ${from} → ${to} 未生效：` + (await names()).join(' '));
  }
  const b = await board(to);
  await open((await eda.dmt_Schematic.getSchematicInfo(b.schematic.uuid)).page[0].uuid);
  if (b.schematic.name !== to) await eda.dmt_Schematic.modifySchematicName(b.schematic.uuid, to);
  await eda.dmt_Project.waitForReady();
  await open(b.pcb.uuid);
  if (b.pcb.name !== to + '_pcb') await eda.dmt_Pcb.modifyPcbName(b.pcb.uuid, to + '_pcb');
  await eda.dmt_Project.waitForReady();
  log.push(await names());
}
if (await board('mcu_v1')) { await eda.dmt_Board.deleteBoard('mcu_v1'); await eda.dmt_Project.waitForReady(); }
log.push(await names());
return log;
