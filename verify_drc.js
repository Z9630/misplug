// verify_demo.py 仅在一次性工程副本中运行，逐板检查原理图和 PCB。
const editor = eda.dmt_EditorControl;
async function activate(uuid) {
  const tab = await editor.openDocument(uuid);
  if (!tab || !(await editor.waitForDocumentReady(tab, 60000)) || !(await editor.activateDocument(tab))) {
    throw new Error('无法激活文档 ' + uuid);
  }
}

let project;
for (let i = 0; i < 240 && !(project = await eda.dmt_Project.getCurrentProjectInfo()); i++) {
  await new Promise(resolve => setTimeout(resolve, 250));
}
if (!project || !(await eda.dmt_Project.waitForReady(project.uuid, 60000))) throw new Error('工程未就绪');
const result = [];
for (const { schematic, pcb } of await eda.dmt_Board.getAllBoardsInfo()) {
  if (!pcb?.uuid || schematic?.page?.length !== 1) throw new Error('示例工程需要每块板对应一张原理图和一张 PCB');
  await activate(schematic.page[0].uuid);
  const synced = await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 60000 });
  if (!synced.ok) throw new Error('原理图未同步 ' + schematic.name);
  const issues = await eda.sch_Drc.check(true, false, true);
  if (!Array.isArray(issues) || issues.some(i => !['fatalError', 'error', 'warn'].includes(i.type))) {
    throw new Error('原理图 DRC 返回未知结果 ' + JSON.stringify(issues).slice(0, 300));
  }
  await activate(pcb.uuid);
  const check = await eda.pcb_Drc.checkDetailed({});
  if (!['passed', 'failed'].includes(check.state) || check.failedItems !== 0 ||
      !Array.isArray(check.violations) || check.violations.length !== check.totalCount) {
    throw new Error('PCB DRC 未完成 ' + schematic.name);
  }
  result.push({ board: schematic.name, pcb_id: pcb.uuid, page_id: schematic.page[0].uuid,
    sch_errors: issues.filter(i => i.type !== 'warn').length,
    sch_warnings: issues.filter(i => i.type === 'warn').length, pcb_violations: check.totalCount });
}
return result;
