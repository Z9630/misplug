let project;
for (let i = 0; i < 240 && !(project = await eda.dmt_Project.getCurrentProjectInfo()); i++) await new Promise(r => setTimeout(r, 250));
if (!project || !(await eda.dmt_Project.waitForReady(project.uuid, 60000))) throw new Error('工程未就绪');
const E = eda.dmt_EditorControl;
async function open(id) { const t = await E.openDocument(id); if (!t || !(await E.waitForDocumentReady(t, 60000)) || !(await E.activateDocument(t))) throw new Error('打不开 ' + id);
  if (typeof SHOW !== 'undefined' && SHOW) { await Promise.race([E.zoomToAllPrimitives(t).catch(() => false), new Promise(r => setTimeout(r, 5000))]); await new Promise(r => setTimeout(r, 2000)); } }  // 录屏：先看改之前
async function board(name) { return (await eda.dmt_Board.getAllBoardsInfo()).find(b => b.name === name); }
async function retry(f, what) { for (let i = 0; i < 20; i++) { if (await f()) return true; await new Promise(r => setTimeout(r, 500)); } throw new Error(what + ' 失败'); }
