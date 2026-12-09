#!/usr/bin/env python3
"""在新工程副本中提高共享默认线宽和线间距，并由嘉立创 CLI 重新打开验证。"""

import argparse
from copy import deepcopy
from decimal import Decimal, ROUND_CEILING
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from extract import SCRIPT_DIR, cli_binary, invoke_project_copy, project_file, validate_project
from preflight import PROFILES, board_family, default_scope, fr4_materials, same_rules, track_settings


def planned_rules(snapshot, process):
    native = snapshot['native_rules']
    layers, _, minimum, _, _ = PROFILES[process]
    ids = native.get('copper_layer_ids')
    scope = default_scope(native, snapshot)
    if not isinstance(ids, list) or len(ids) != layers or len(set(ids)) != layers or ids[:1] != [1] or ids[-1:] != [2]:
        raise ValueError('工程的实际铜层与所选工艺不符或无法识别')
    if board_family(native, layers) is not True or fr4_materials(native) is not True:
        raise ValueError('无法确认原生常规板模板和 FR4 介质，请核对所选工艺')
    if scope is None or any(scope.values()):
        raise ValueError('工程含网络、网络类、网络对或区域定制规则，或无法确认作用范围，请在编辑器中复核')
    config = deepcopy(native['config'])
    sizes, row, idx = track_settings(config)
    # The official desktop editor stores these dimensions to 0.0001 mil.
    grid = Decimal('0.00000254')
    limit = float((Decimal(str(minimum)) / grid).to_integral_value(rounding=ROUND_CEILING) * grid)
    before = [sizes['minValue'], row[idx]]
    if sizes['minValue'] < minimum:
        sizes['minValue'] = limit
    if row[idx] < minimum:
        row[idx] = limit
    if not sizes['minValue'] <= sizes['defaultValue'] <= sizes['maxValue']:
        raise ValueError('线宽起步值或最大值与目标范围冲突，请在编辑器中复核')
    return config, before, [sizes['minValue'], row[idx]]


def prepare(binary, index, output, process):
    if os.path.lexists(output) or output.resolve().is_relative_to(index.parent):
        raise ValueError('请提供工程目录之外的全新输出目录')
    validate_project(index)
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='eda-rule-setup-', dir=output.parent) as temp:
        copy = Path(temp) / 'project'
        shutil.copytree(index.parent, copy)
        staged = copy / index.name
        reader = SCRIPT_DIR / 'read_board.js'
        initial = invoke_project_copy(binary, staged, reader)
        before = initial['native_rules']
        config, old, planned = planned_rules(initial, process)
        written_name = before['name']
        if old != planned:
            script = Path(temp) / 'apply.js'
            script.write_text(
                "const [pcb] = await eda.dmt_Pcb.getAllPcbsInfo();\n"
                "const tab = await eda.dmt_EditorControl.openDocument(pcb.uuid);\n"
                "if (!tab || !await eda.dmt_EditorControl.waitForDocumentReady(tab, 30000)) throw Error('PCB not ready');\n"
                "const config = " + json.dumps(config, ensure_ascii=False, allow_nan=False) + ";\n"
                "if (!await eda.pcb_Drc.overwriteCurrentRuleConfiguration(config)) throw Error('Rule update failed');\n"
                "if (!await eda.pcb_Document.save()) throw Error('Save failed');\n"
                "return (await eda.pcb_Drc.getCurrentRuleConfiguration()).name;\n", encoding='utf-8')
            written_name = invoke_project_copy(binary, staged, script)
            if not isinstance(written_name, str) or not written_name:
                raise RuntimeError('编辑器未确认保存工程')
        reopened = invoke_project_copy(binary, staged, reader)
        after = reopened['native_rules']
        if after['name'] != written_name or not before['pcb_id'] or after['pcb_id'] != before['pcb_id']:
            raise RuntimeError('重新打开后 PCB 或设计规则配置名称不一致')
        for key in ('net_rules', 'net_pair_rules', 'region_rules', 'net_classes', 'differential_pairs', 'copper_layer_ids',
                    'stackup_materials', 'stackup_copper'):
            if not same_rules(before[key], after[key]):
                raise RuntimeError('重新打开时发现规则绑定或层叠发生变化：' + key)
        if not same_rules(config, after['config']):
            raise RuntimeError('重新打开后原生规则与计划值不符，未交付副本')
        for key in ('components', 'schematic_pins', 'silkscreen'):
            if not same_rules(initial[key], reopened[key]):
                raise RuntimeError('重新打开后元件、接口或丝印有变化：' + key)
        for key in ('net_lines', 'via_sizes', 'pours'):
            if not same_rules(initial['geometry'][key], reopened['geometry'][key]):
                raise RuntimeError('重新打开后 PCB 几何有变化：' + key)
        sizes, row, idx = track_settings(after['config'])
        # Reserve a fresh name at publication time. On Windows, rename already rejects existing targets.
        if os.name == 'nt':
            copy.rename(output)
        else:
            output.mkdir()
            try:
                copy.replace(output)
            except OSError:
                output.rmdir()
                raise
    return {'project': str(output / index.name), 'process': process,
            'before_mm': {'track_width_min': old[0], 'track_to_track_min': old[1]},
            'reopened_mm': {'track_width_min': sizes['minValue'], 'track_to_track_min': row[idx]},
            'editor_rule_configuration': written_name,
            'reopened_pcb_drc': reopened['drc']['pcb_count'],
            'status': 'drc_violations' if reopened['drc']['pcb_count'] else 'rules_verified'}


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog='4.1.126 会将写入后的规则登记为编辑器用户预设，可以在其他工程的预设列表中看到。'
               '重开仍有 PCB DRC 违规时保留副本供修正，命令退出码为 1。')
    parser.add_argument('project', type=Path)
    parser.add_argument('--output-project', type=Path, required=True)
    parser.add_argument('--process', choices=PROFILES, required=True)
    parser.add_argument('--cli', help='Desktop CLI executable (otherwise EDA_CLI or PATH)')
    args = parser.parse_args()
    result = prepare(cli_binary(args.cli), project_file(args.project), args.output_project, args.process)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result['reopened_pcb_drc'] else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.TimeoutExpired) as exc:
        sys.exit(f'prepare_drc: {exc}')
