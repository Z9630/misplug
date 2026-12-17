// 原理图改名：modifySchematicName 不接受与板子同名（返回 false），所以命名为 板名_sch，与 板名_pcb 对应
const log = [];
for (const name of ['mcu_v3', 'base_v3']) {
  const b = await board(name);
  await open(b.schematic.page[0].uuid);
  const tries = [];
  for (let i = 0; i < 10 && b.schematic.name !== name + '_sch'; i++) {
    tries.push(await eda.dmt_Schematic.modifySchematicName(b.schematic.uuid, name + '_sch'));
    if (tries[tries.length - 1]) break;
    await new Promise(r => setTimeout(r, 500));
  }
  log.push([name, tries.join(',')]);
}
return log;
