"""Reopen a disposable copy of the public pins board and exercise native track-width DRC."""
import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time


ACTIVATE = """
if (!await eda.dmt_Project.waitForReady()) throw Error('Project not ready');
const [pcb] = await eda.dmt_Pcb.getAllPcbsInfo();
const tab = await eda.dmt_EditorControl.openDocument(pcb.uuid);
if (!await eda.dmt_EditorControl.waitForDocumentReady(tab, 30000)) throw Error('PCB not ready');
const lines = (await eda.pcb_PrimitiveLine.getAll('SDA', 1)).filter(p => p.getState_Net() === 'SDA');
if (lines.length !== 1) throw Error('Expected exactly one SDA top trace in the pins fixture');
const line = lines[0];
"""
MEASURE = """
const config = await eda.pcb_Drc.getCurrentRuleConfiguration();
const rules = await eda.pcb_Drc.getNetRules();
const drc = await eda.pcb_Drc.checkDetailed({includeGroups:true});
const netRows = rules.filter(r => r.name === 'SDA' && r.type === 'net');
if (netRows.length !== 1) throw Error('Missing SDA net rule');
const assigned = netRows[0].Track;
const trackRules = Object.entries(config.config.Physics.Track);
const applied = trackRules.filter(([name, rule]) =>
    assigned === 'default' ? rule.isSetDefault : name === assigned);
if (applied.length !== 1) throw Error('Missing or ambiguous effective track rule');
const [ruleName, rule] = applied[0];
const range = rule.form.data[String(line.getState_Layer())];
if (rule.unit !== 'mm' || !range) throw Error('Expected a native range in mm for this test layer');
return {template: config.name, net: 'SDA', layer_id: line.getState_Layer(), net_rule: assigned,
        rule_name: ruleName, min_width_mm: range.minValue, default_width_mm: range.defaultValue,
        max_width_mm: range.maxValue, width_mil: line.getState_LineWidth(),
        width_mm: Number((line.getState_LineWidth()*0.0254).toFixed(7)),
        primitive_id: line.getState_PrimitiveId(),
        drc: {state:drc.state, totalCount:drc.totalCount, failedItems:drc.failedItems, violations:drc.violations}};
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', default=Path(__file__).resolve().parent, type=Path)
    parser.add_argument('--cli', default=os.getenv('EDA_CLI') or 'lceda-pro')
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    repo = args.repo.resolve()
    sys.path.insert(0, str(repo / 'skills/eda-board-review/scripts'))
    from extract import run_cli

    @contextmanager
    def session(index):
        ident = run_cli(args.cli, 'open', '--headless', '--path', str(index))['sessionId']
        try:
            deadline = time.monotonic() + 45
            while not run_cli(args.cli, 'invoke', '--session', ident, '--code',
                              'return (await eda.dmt_Pcb.getAllPcbsInfo())?.length || 0;'):
                if time.monotonic() > deadline:
                    raise RuntimeError('PCB load timed out')
                time.sleep(0.5)
            def invoke(code):
                return run_cli(args.cli, 'invoke', '--session', ident, '--code', ACTIVATE + code, '--timeout', '90000')
            yield invoke
        finally:
            run_cli(args.cli, 'session', 'close', '--session', ident, '--destroy')

    source = repo / 'examples/pins/correct'
    if args.output.resolve().is_relative_to(source.resolve()):
        raise ValueError('Write the report outside the input board')
    with tempfile.TemporaryDirectory(prefix='pcb-drc-') as temporary:
        dest = Path(temporary) / 'board'
        shutil.copytree(source, dest)
        index, = dest.glob('*.eprj3')
        report = {}
        for label in ('correct', 'faulty', 'fixed'):
            with session(index) as invoke:
                row = invoke(MEASURE)
                report[label] = row
                print(label, 'width_mm', row['width_mm'], 'DRC', row['drc']['totalCount'], flush=True)
                if label == 'fixed':
                    continue
                width = 3 if label == 'correct' else report['correct']['width_mil']
                code = """
                    await eda.pcb_PrimitiveLine.modify(line.getState_PrimitiveId(), {lineWidth: WIDTH});
                    const saved = await eda.pcb_Document.save();
                    if (!saved) throw Error('Could not persist trace width');
                    return saved;
                """.replace('WIDTH', json.dumps(width))
                invoke(code)
    normal, fault, restored = (report[k] for k in ('correct', 'faulty', 'fixed'))
    for row in (normal, restored):
        drc = row['drc']
        if drc['state'] != 'passed' or drc['failedItems'] or drc['totalCount'] or drc['violations']:
            raise RuntimeError('Expected a complete clean native run')
    if (fault['width_mil'] != 3
            or not math.isclose(restored['width_mm'], normal['width_mm'], abs_tol=0.00001)):
        raise RuntimeError('Reopened trace geometry does not match the edits')
    if not fault['width_mm'] < fault['min_width_mm'] <= normal['width_mm']:
        raise RuntimeError('The injected width must be below the active minimum')
    if any(row['rule_name'] != normal['rule_name'] or row['min_width_mm'] != normal['min_width_mm']
           for row in (fault, restored)):
        raise RuntimeError('The effective track rule changed between runs')
    drc = fault['drc']
    if (drc['state'] != 'failed' or drc['failedItems'] or drc['totalCount'] != 1
            or len(drc['violations']) != 1):
        raise RuntimeError('Expected exactly one completed native DRC finding')
    violation, = drc['violations']
    if (violation['errorType'] != 'Track Error' or violation['ruleName'] != fault['rule_name']
            or violation['obj1'] != fault['primitive_id'] or violation['layerIds'] != [fault['layer_id']]):
        raise RuntimeError('Native DRC did not locate the injected track')
    fault['violation_position_mm'] = {key: round(violation['position'][key] * 0.0254, 4) for key in ('x', 'y')}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
