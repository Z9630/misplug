// misplug.py --fix 在临时工程中调用本脚本，同步标注原理图、PCB 属性和丝印。
const { uuid, parts, attr } = __CLI__.args;
const E = eda.dmt_EditorControl;
const INTERNAL = /^(Symbol|SymbolName|Device|DeviceName|Devices|Footprint|FootprintName|Footprints|Unique ID)$/;

function must(result) {
  if (!result.ok) throw new Error(result.error.code + ' ' + result.error.message);
  return result.value;
}

async function ready(id) {
  const tab = await E.openDocument(id);
  if (!tab || !(await E.waitForDocumentReady(tab, 60000)) || !(await E.activateDocument(tab))) {
    throw new Error('打不开文档 ' + id);
  }
}

async function drc() {
  const result = await eda.pcb_Drc.checkDetailed({});
  if (!['passed', 'failed'].includes(result.state) || result.failedItems !== 0
      || !Array.isArray(result.violations) || result.violations.length !== result.totalCount) {
    throw new Error('DRC 未返回完整结果');
  }
  return result.violations;
}

function signature(violation) {
  const objects = [[violation.obj1Type, violation.obj1]];
  if (violation.obj2) objects.push([violation.obj2Type, violation.obj2]);
  return JSON.stringify([
    violation.ruleName, violation.errorType, [...violation.layerIds].sort(), objects.sort(),
    violation.position.x, violation.position.y,
  ]);
}

function addedViolations(before, after) {
  const counts = new Map();
  for (const item of before) {
    const key = signature(item);
    counts.set(key, (counts.get(key) || 0) + 1);
  }
  return after.filter(item => {
    const key = signature(item);
    const remaining = counts.get(key) || 0;
    if (remaining) counts.set(key, remaining - 1);
    return !remaining;
  });
}

function keyNumbers(value) {
  return String(value ?? '').split(/[\s,，;；]+/).filter(Boolean);
}

const components = eda.pcb_PrimitiveComponent;
const schematic = eda.sch_SourcePrimitiveComponent;
const strings = eda.pcb_PrimitiveString;

let project; // open 返回时工程可能还在加载。
for (let i = 0; i < 240 && !(project = await eda.dmt_Project.getCurrentProjectInfo()); i++) {
  await new Promise(resolve => setTimeout(resolve, 250));
}
if (!project || !(await eda.dmt_Project.waitForReady(project.uuid, 60000))) {
  throw new Error('工程未就绪');
}
const projectId = project.uuid;
const board = (await eda.dmt_Board.getAllBoardsInfo()).find(item => item.pcb?.uuid === uuid);
if (!board?.schematic?.page?.length) throw new Error('这块 PCB 没有关联的原理图');
await ready(uuid);
const before = await drc();

const allComponents = await components.getAll();
const targets = [];
for (const [ref, requested] of Object.entries(parts)) {
  const pcbMatches = allComponents.filter(component => component.getState_Designator() === ref);
  if (pcbMatches.length !== 1) throw new Error('PCB 上无法唯一定位 ' + ref);
  const [component] = pcbMatches;
  const schMatches = [];
  for (const page of board.schematic.page) {
    const at = { projectId, schematicName: board.schematic.name, pageName: page.name };
    const result = await schematic.get({ ...at, designator: ref });
    if (!result.ok && result.error.code === 'PRIMITIVE_NOT_FOUND') continue;
    schMatches.push({ page, at, item: must(result) });
  }
  if (schMatches.length !== 1) throw new Error('原理图中无法唯一定位 ' + ref);
  const [{ page, at, item }] = schMatches;
  const properties = item.properties || {};
  const pcbValue = component.getState_OtherProperty()?.[attr];
  const nums = [...new Set([...keyNumbers(pcbValue), ...keyNumbers(properties[attr]), ...requested])];
  const pins = (await component.getAllPins()).map(pin => ({
    num: String(pin.getState_PadNumber()), x: pin.getState_X(), y: pin.getState_Y(),
  }));
  for (const num of nums) {
    if (pins.filter(pin => pin.num === num).length !== 1) {
      throw new Error('PCB 上无法唯一定位焊盘 ' + ref + '.' + num);
    }
  }
  targets.push({ ref, component, pcbValue, page, at, item, properties, nums, pins, value: nums.join(',') });
}

for (const { at, item, properties, value } of targets) {
  if (properties[attr] === value) continue;
  const keep = Object.fromEntries(Object.entries(properties).filter(([key]) => !INTERNAL.test(key)));
  must(await schematic.update({ ...at, primitiveId: item.primitiveId, properties: { ...keep, [attr]: value } }));
}
const persisted = must(await eda.sch_SourceDocument.waitForPersistReady({ projectId }));
if (persisted.notApplicable) throw new Error('原理图不是可落盘的本地工程');
// PCB DRC 对照的是原理图画布，源数据落盘后还要刷新关联图页。
for (const page of new Set(targets.map(target => target.page.uuid))) await ready(page);
const consistent = await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 60000 });
if (!consistent.ok) throw new Error('原理图画布未同步完成');
await ready(uuid);

const texts = await strings.getAll();
const receipt = [];
for (const { ref, component, pcbValue, page, item, nums, pins, value } of targets) {
  const pcbId = component.getState_PrimitiveId();
  if (pcbValue !== value && !(await components.modify(pcbId, { otherProperty: { [attr]: value } }))) {
    throw new Error('PCB 防呆属性写入失败：' + ref);
  }
  const span = axis => Math.max(...pins.map(pin => pin[axis])) - Math.min(...pins.map(pin => pin[axis]));
  const axis = span('x') < span('y') ? 'x' : 'y';
  const mid = pins.reduce((sum, pin) => sum + pin[axis], 0) / pins.length;
  const bottom = component.getState_Layer() === 2;
  const layer = bottom ? 4 : 3;
  const silk = [];
  for (const pin of pins.filter(pin => nums.includes(pin.num))) {
    const position = { x: pin.x, y: pin.y };
    position[axis] += pin[axis] < mid ? -110 : 110;
    let text = texts.find(existing => existing.getState_Layer() === layer && existing.getState_Text() === 'KEY'
      && Math.abs(existing.getState_X() - position.x) < 0.05 && Math.abs(existing.getState_Y() - position.y) < 0.05);
    if (!text) {
      text = await strings.create(layer, position.x, position.y, 'KEY', 'default', 40, 6, 5, 0, false, 0, bottom, false);
      if (!text) throw new Error('PCB 丝印写入失败：' + ref + '.' + pin.num);
      texts.push(text);
    }
    silk.push(text.getState_PrimitiveId());
  }
  receipt.push({ ref, pcbId, page: page.uuid, schId: item.primitiveId, nums, silk });
}

if (!(await eda.pcb_Document.save())) throw new Error('PCB 保存失败');
const after = await drc();
const added = addedViolations(before, after);
if (added.length) {
  const details = added.slice(0, 3).map(violation => violation.ruleName + ' ' + violation.explanation);
  throw new Error('DRC 新增 ' + added.length + ' 项：' + details.join('；'));
}
return { before: before.length, after: after.length, receipt };
