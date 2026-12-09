// Runs in a private desktop CLI session on a disposable project copy.
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
if (pages.length !== 1 || pcbs.length !== 1) throw new Error('Expected one sheet and one PCB');

async function activate(id) {
  const tab = await eda.dmt_EditorControl.openDocument(id);
  if (!tab || !await eda.dmt_EditorControl.waitForDocumentReady(tab, 30000)) {
    throw new Error('Could not activate the requested document');
  }
}

function finite(value) {
  if (typeof value !== 'number' || !Number.isFinite(value)) throw new Error('Invalid PCB coordinate or rotation');
  return value;
}
function mm(mil) { return Number((finite(mil) * 0.0254).toFixed(6)); }
function angle(deg) { return (finite(deg) % 360 + 360) % 360; }
function pinsFromNetlist(text) {
  if (!text) throw new Error('Empty native schematic netlist');
  const nets = JSON.parse(text).components;
  if (!nets || typeof nets !== 'object') throw new Error('Unsupported JLCEDA netlist');
  const result = Object.create(null);
  for (const entry of Object.values(nets)) {
    const ref = entry.props?.Designator;
    if (!ref || Object.hasOwn(result, ref) || !entry.pinInfoMap) throw new Error('Missing or duplicate native designator/pin map');
    const pins = Object.create(null);
    for (const pin of Object.values(entry.pinInfoMap)) {
      if (pin.number === undefined || typeof pin.net !== 'string') throw new Error('Missing schematic pin number or net');
      if (Object.hasOwn(pins, pin.number) && pins[pin.number] !== pin.net) throw new Error('Ambiguous schematic pin: ' + ref + '.' + pin.number);
      pins[pin.number] = pin.net;
    }
    result[ref] = pins;
  }
  return result;
}

await activate(pages[0].uuid);
const consistent = await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 30000 });
if (!consistent.ok) throw new Error('Schematic is not consistent');
const schematic = pinsFromNetlist(await eda.sch_Netlist.getNetlist('JLCEDA'));
const schDrc = await eda.sch_Drc.check(true, false, true);
if (!Array.isArray(schDrc)) throw new Error('Native schematic DRC returned no detail array');

await activate(pcbs[0].uuid);
const pcbDrc = await eda.pcb_Drc.checkDetailed();
if (!['failed', 'passed'].includes(pcbDrc?.state) || !Number.isInteger(pcbDrc.totalCount)) {
  throw new Error('Native PCB DRC did not complete');
}
const components = Object.create(null);
for (const part of await eda.pcb_PrimitiveComponent.getAll()) {
  const ref = part.getState_Designator();
  const layer = part.getState_Layer();
  if (!ref || Object.hasOwn(components, ref) || ![1, 2].includes(layer)) {
    throw new Error('Missing/duplicate PCB designator or invalid component side: ' + ref);
  }
  const pins = Object.create(null);
  for (const pad of await part.getAllPins()) {
    const number = pad.getState_PadNumber();
    if (number == null || number === '') continue; // An unnumbered mechanical pad is not an electrical pin.
    const net = pad.getState_Net() ?? '';
    if (Object.hasOwn(pins, number) && pins[number] !== net) {
      throw new Error('The same PCB pin has multiple physical nets: ' + ref + '.' + number);
    }
    pins[number] = net;
  }
  components[ref] = {
    x_mm: mm(part.getState_X()), y_mm: mm(part.getState_Y()), side: layer === 1 ? 'top' : 'bottom',
    rotation_deg: angle(part.getState_Rotation()), pins
  };
}

const silkscreen = [];
function addSilk(primitive, text, layer, kind) {
  if (!text) return;
  silkscreen.push({
    text, x_mm: mm(primitive.getState_X()), y_mm: mm(primitive.getState_Y()),
    side: layer === 3 ? 'top' : 'bottom', kind
  });
}
for (const layer of [3, 4]) {
  for (const item of await eda.pcb_PrimitiveString.getAll(layer)) {
    if (item.getState_Layer() === layer) addSilk(item, item.getState_Text(), layer, 'string');
  }
  for (const item of await eda.pcb_PrimitiveAttribute.getAll(undefined, layer)) {
    if (item.getState_Layer() !== layer) continue;
    const key = item.getState_KeyVisible();
    const value = item.getState_ValueVisible();
    if (!key && !value) continue;
    if (key && value) throw new Error('Cannot infer rendered text for a combined key/value silk attribute');
    addSilk(item, key ? item.getState_Key() : item.getState_Value(), layer, 'attribute');
  }
}
const traces = await eda.pcb_PrimitiveLine.getAll();
const fill = await eda.pcb_PrimitivePoured.getAll();
const fillsByBorder = new Map();
for (const item of fill) {
  const border = item.getState_PourPrimitiveId();
  const areas = item.getState_PourFills().length;
  fillsByBorder.set(border, (fillsByBorder.get(border) ?? 0) + areas);
}
const pours = (await eda.pcb_PrimitivePour.getAll()).map(p => ({
  id: p.getState_PrimitiveId(), net: p.getState_Net(), layer_id: p.getState_Layer(),
  retain_islands: p.getState_PreserveSilos(), fill_subregions: fillsByBorder.get(p.getState_PrimitiveId()) ?? 0
}));
// Named straight primitives only. Arcs, pads, vias and copper pours have distinct API models.
const netLines = traces.filter(p => p.getState_Net()).map(p => ({
  id: p.getState_PrimitiveId(), net: p.getState_Net(), layer_id: p.getState_Layer(),
  start_mm: [mm(p.getState_StartX()), mm(p.getState_StartY())],
  end_mm: [mm(p.getState_EndX()), mm(p.getState_EndY())], width_mm: mm(p.getState_LineWidth())
}));
const ratlines = await eda.pcb_Document.getRatlines({limit: 1});
const status = await eda.pcb_Document.getCalculatingRatlineStatus();
return {
  schema: 1, components, schematic_pins: schematic, silkscreen,
  drc: {pcb_count: pcbDrc.totalCount, sch_count: schDrc.length},
  geometry: {
    line_primitive_count: traces.length, net_lines: netLines,
    vias: (await eda.pcb_PrimitiveVia.getAll()).length,
    filled_copper_primitive_count: fill.length, pours,
    ratlines: status === 'active' && Number.isInteger(ratlines.total) ? ratlines.total : null,
    pcb_violations: pcbDrc.violations, schematic_violations: schDrc
  },
  coordinate_system: 'PCB native origin, top view, +X right, +Y up; mm; native CCW rotation about placement origin. Silk coordinates are text anchors.',
  silk_scope: 'Top/bottom board text strings and visible board text attributes. Excludes artwork outlines, raster images and footprint-internal graphics.'
};
