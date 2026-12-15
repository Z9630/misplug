// 只读检查。先让新会话载入工程树，再在独立调用中执行 DRC 或写回。
const started = Date.now();
let project;
for (let i = 0; i < 100 && !(project = await eda.dmt_Project.getCurrentProjectInfo()); i++) {
  await new Promise(resolve => setTimeout(resolve, 250));
}
if (!project?.uuid) throw new Error('客户端尚未载入工程');
const loaded = Date.now();
if (!(await eda.dmt_Project.waitForReady(project.uuid, 25000))) throw new Error('工程树尚未就绪');
const boards = await eda.dmt_Board.getAllBoardsInfo();
return {
  projectMs: loaded - started,
  treeMs: Date.now() - loaded,
  pcbs: boards.map(board => board.pcb?.uuid).filter(Boolean),
};
