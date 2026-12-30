"""Check the actual SKILL_DIR against a previously fetched, verified main commit."""
import argparse
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

SKILL = 'skills/eda-board-review'
REQUIRED = {'SKILL.md', 'scripts/check_version.py', 'scripts/dfm_closure.py',
            'scripts/revision.py', 'scripts/revision_supply.py', 'scripts/revision_variant.py',
            'scripts/thermal_review.py', 'scripts/land_coverage.py',
            'scripts/route_repair.py', 'scripts/layout_plan.py', 'scripts/board_report.py',
            'scripts/board_report.html', 'scripts/kicad_snapshot.py', 'scripts/topology.py', 'scripts/harness.py'}


def check(repo, commit, folder):
    if not re.fullmatch('[0-9a-f]{40}', commit):
        raise ValueError('请提供本轮从上游 main 核实的完整提交号')
    git = ['git', '-C', str(repo)]
    main = subprocess.check_output(git + ['rev-parse', '--verify', 'refs/remotes/origin/main'], text=True).strip()
    folder = folder.resolve()
    result = dict(commit=commit, origin_main=main, skill_dir=str(folder))
    if main != commit:
        return dict(result, status='needs_review', reason='本地 origin/main 与核实的提交不一致，先更新引用')
    raw = subprocess.check_output(git + ['archive', '--format=zip', commit + ':' + SKILL])
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        files = {item.filename for item in z.infolist() if not item.is_dir()}
        if not REQUIRED <= files:
            return dict(result, status='needs_review', reason='参照版本缺少新版复核入口')
        actual = {p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file()
                  and p.name not in ('LICENSE', '.DS_Store') and '__pycache__' not in p.parts}
        missing = sorted(files - actual)
        extra = sorted(actual - files)
        changed = sorted(f for f in files & actual if (folder / f).read_bytes() != z.read(f))
    return dict(result, status='fail' if missing or extra or changed else 'pass',
                missing=missing, changed=changed, extra=extra)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, required=True, help='已更新 origin/main 的参赛仓库')
    parser.add_argument('--commit', required=True, help='本轮核实的上游 main 完整提交号')
    parser.add_argument('--skill-dir', type=Path, default=os.environ.get('SKILL_DIR') or Path(__file__).resolve().parents[1],
                        help='实际调用的目录，默认取 SKILL_DIR，未设置时检查自身')
    args = parser.parse_args()
    try:
        result = check(args.repo, args.commit, args.skill_dir)
    except (ValueError, OSError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        print(f'无法验证 Skill 版本，{exc}', file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return {'pass': 0, 'fail': 1, 'needs_review': 3}[result['status']]


if __name__ == '__main__':
    sys.exit(main())
