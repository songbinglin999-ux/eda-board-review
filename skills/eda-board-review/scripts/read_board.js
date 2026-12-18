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
const schStrictPass = await eda.sch_Drc.check(true, false, false);
if (!Array.isArray(schDrc) || typeof schStrictPass !== 'boolean' || schStrictPass !== (schDrc.length === 0)) {
  throw new Error('Native schematic DRC detail and strict result disagree or are incomplete');
}
// 4.1.126 returns flat entries. Keep unfamiliar detail trees verbatim without counting their group headers.
const schCount = schDrc.every(row => typeof row?.rule === 'string' && row.rule.length > 0
  && ['warn', 'error', 'fatalError'].includes(row.type) && Array.isArray(row.primitives)) ? schDrc.length : null;

await activate(pcbs[0].uuid);
const pcbDrc = await eda.pcb_Drc.checkDetailed();
if (!['failed', 'passed'].includes(pcbDrc?.state)
    || !Number.isInteger(pcbDrc.totalCount) || pcbDrc.totalCount < 0
    || pcbDrc.failedItems !== 0
    || !Array.isArray(pcbDrc.violations)
    || pcbDrc.totalCount !== pcbDrc.violations.length
    || (pcbDrc.totalCount === 0 && (pcbDrc.state !== 'passed' || pcbDrc.violations.length))
    || (pcbDrc.state === 'passed' && pcbDrc.totalCount > 0)) {
  throw new Error('Native PCB DRC did not complete');
}
// Rule APIs vary by desktop release. Preserve unreadable evidence as null,
// distinct from a successfully read empty set of per-net or region overrides.
async function readOptional(read) {
  try { return (await read()) ?? null; } catch { return null; }
}
const activeRules = await readOptional(() => eda.pcb_Drc.getCurrentRuleConfiguration());
const layers = await readOptional(() => eda.pcb_Layer.getAllLayers());
let copperLayerIds = null;
if (Array.isArray(layers)) {
  const copper = layers.filter(layer => ['SIGNAL', 'PLANE'].includes(layer.type));
  if (copper.length && copper.every(layer => Number.isInteger(layer.id) && [0, 1, 2].includes(layer.layerStatus))) {
    const ids = copper.filter(layer => layer.layerStatus !== 0).map(layer => layer.id);
    // Native IDs 1 and 2 are the outer layers; internal copper IDs start at 15.
    copperLayerIds = ids.sort((a, b) => (a === 2 ? Infinity : a) - (b === 2 ? Infinity : b));
  }
}
const stack = await readOptional(() => eda.pcb_Layer.getStackup());
const physical = Array.isArray(stack?.layers) ? stack.layers : [];
const dielectric = physical.filter(layer => layer?.kind === 'dielectric');
const foil = physical.filter(layer => layer?.kind === 'copper');
const nativeRules = {
  pcb_id: pcbs[0].uuid,
  name: activeRules?.name ?? null,
  config: activeRules?.config ?? null,
  copper_layer_ids: copperLayerIds,
  stackup_materials: dielectric.length && dielectric.every(layer => typeof layer.material === 'string' && layer.material.trim())
    ? dielectric.map(layer => layer.material) : null,
  stackup_copper: foil.length && typeof stack?.unit === 'string' && stack.unit
    && foil.every(layer => Number.isInteger(layer.layerId) && Number.isFinite(layer.thickness) && layer.thickness > 0)
    ? {unit: stack.unit, layers: foil.map(layer => ({id: layer.layerId, thickness: layer.thickness}))} : null,
  real_time_drc: await readOptional(() => eda.pcb_Drc.getRealTimeDrcStatus()),
  net_rules: await readOptional(() => eda.pcb_Drc.getNetRules()),
  net_pair_rules: await readOptional(() => eda.pcb_Drc.getNetByNetRules()),
  region_rules: await readOptional(() => eda.pcb_Drc.getRegionRules()),
  net_classes: await readOptional(() => eda.pcb_Drc.getAllNetClasses()),
  differential_pairs: await readOptional(() => eda.pcb_Drc.getAllDifferentialPairs())
};
const components = Object.create(null);
// A plated hole is a candidate for inspection, never evidence of the body side.
function padHole(pad) {
  const result = {through_hole: null};
  try {
    const layer = pad.getState_Layer(), hole = pad.getState_Hole();
    if ([1, 2].includes(layer) && hole === null) result.through_hole = false;
    if (layer === 12 && Array.isArray(hole) && ['ROUND', 'SLOT'].includes(hole[0])
        && Number.isFinite(hole[1]) && hole[1] > 0 && pad.getState_Metallization() === true) {
      result.through_hole = true;
      if (hole[0] === 'ROUND' && hole.length === 2 && pad.getState_HoleOffsetX() === 0
          && pad.getState_HoleOffsetY() === 0) result.native_hole = hole;
    }
  } catch { /* Older editors may only expose pad coordinates. */ }
  return result;
}

// The drill can be round on both a square land and a circular one.
function nativePad(pad) {
  try {
    const special = pad.getState_SpecialPad();
    if (pad.getState_PadType() !== 0 || !Array.isArray(special) || special.length) return null;
    const land = pad.getState_Pad();
    if (Array.isArray(land) && ['RECT', 'ELLIPSE', 'OVAL'].includes(land[0])) return land;
  } catch { /* Older editors may not expose the copper outline. */ }
  return null;
}

const componentPads = [];
for (const part of await eda.pcb_PrimitiveComponent.getAll()) {
  const ref = part.getState_Designator();
  const layer = part.getState_Layer();
  if (!ref || Object.hasOwn(components, ref) || ![1, 2].includes(layer)) {
    throw new Error('Missing/duplicate PCB designator or invalid component side: ' + ref);
  }
  const pins = Object.create(null);
  const physicalPads = await part.getAllPins();
  for (const pad of physicalPads) {
    componentPads.push(pad);
    const number = pad.getState_PadNumber();
    if (number == null || number === '') continue; // An unnumbered mechanical pad is not an electrical pin.
    const net = pad.getState_Net() ?? '';
    if (Object.hasOwn(pins, number) && pins[number] !== net) {
      throw new Error('The same PCB pin has multiple physical nets: ' + ref + '.' + number);
    }
    pins[number] = net;
  }
  // Preserve duplicate pin numbers and actual, already rotated/mirrored board coordinates.
  // A partial set must never let a marker appear closest to the wrong pad.
  const pads = await readOptional(() => physicalPads.flatMap(pad => {
    const number = pad.getState_PadNumber();
    if (number == null || number === '') return [];
    return [{pin: String(number), x_mm: mm(pad.getState_X()), y_mm: mm(pad.getState_Y()),
             ...padHole(pad), native_pad: nativePad(pad), shape: null}];
  }));
  components[ref] = {
    x_mm: mm(part.getState_X()), y_mm: mm(part.getState_Y()), side: layer === 1 ? 'top' : 'bottom',
    rotation_deg: angle(part.getState_Rotation()), pins, pads,
    footprint_uuid: await readOptional(() => part.getState_Footprint()?.uuid)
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
const vias = await eda.pcb_PrimitiveVia.getAll();
const viaSizes = vias.map(via => ({
  id: via.getState_PrimitiveId(), net: via.getState_Net(), type: via.getState_ViaType(),
  x_mm: mm(via.getState_X()), y_mm: mm(via.getState_Y()),
  drill_mm: mm(via.getState_HoleDiameter()), diameter_mm: mm(via.getState_Diameter())
}));
// Exclude exact centers and arc endpoints from ordinary straight-to-straight turns.
// Through pads and vias are excluded on every layer (the snapshot has no via span).
const routeJunctionExclusions = await readOptional(async () => {
  const points = new Map();
  function add(kind, net, layer, x, y) {
    if (!net) return;
    if (typeof net !== 'string' || (layer !== null && !Number.isInteger(layer))) {
      throw new Error('Invalid junction primitive');
    }
    const point = {kind, net, layer_id: layer === 12 ? null : layer, position_mm: [mm(x), mm(y)]};
    // Some desktop builds include component pads in the document-level pad list as well.
    points.set(JSON.stringify(point), point);
  }
  const standalonePads = await eda.pcb_PrimitivePad.getAll();
  for (const pad of [...componentPads, ...standalonePads]) {
    add('pad', pad.getState_Net(), pad.getState_Layer(), pad.getState_X(), pad.getState_Y());
  }
  for (const via of vias) {
    add('via', via.getState_Net(), null, via.getState_X(), via.getState_Y());
  }
  for (const arc of await eda.pcb_PrimitiveArc.getAll()) {
    const net = arc.getState_Net(), layer = arc.getState_Layer();
    add('arc', net, layer, arc.getState_StartX(), arc.getState_StartY());
    add('arc', net, layer, arc.getState_EndX(), arc.getState_EndY());
  }
  return Array.from(points.values());
});
return {
  schema: 1, components, schematic_pins: schematic, silkscreen, native_rules: nativeRules,
  drc: {pcb_count: pcbDrc.totalCount, sch_count: schCount,
        run: {pcb_state: pcbDrc.state, pcb_failed_items: pcbDrc.failedItems, sch_strict_pass: schStrictPass}},
  geometry: {
    line_primitive_count: traces.length, net_lines: netLines,
    vias: vias.length, via_sizes: viaSizes, route_junction_exclusions: routeJunctionExclusions,
    filled_copper_primitive_count: fill.length, pours,
    ratlines: status === 'active' && Number.isInteger(ratlines.total) ? ratlines.total : null,
    pcb_violations: pcbDrc.violations, schematic_violations: schDrc
  },
  coordinate_system: 'PCB native origin, top view, +X right, +Y up; mm; native CCW rotation about placement origin. Silk coordinates are text anchors.',
  silk_scope: 'silkscreen lists board text strings and visible text attributes. Optional component silk_marks cover selected footprint shapes only. Final clipping and assembled visibility require separate checks.'
};
