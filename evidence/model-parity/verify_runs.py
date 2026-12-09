"""Rebuild the published scores from the saved model answers and native snapshots."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from replay import CASES, VERSIONS


ROOT = Path(__file__).resolve().parent


def check_receipt(folder, prompt):
    receipt_path = folder / 'run.json'
    if not receipt_path.exists():
        receipt_path = folder / 'metadata.json'
    receipt = json.loads(receipt_path.read_bytes())
    prompt_sha = hashlib.sha256(prompt.read_bytes()).hexdigest()
    answer_sha = hashlib.sha256((folder / 'answer.txt').read_bytes()).hexdigest()
    if (prompt_sha != receipt.get('input_sha256', receipt.get('prompt_sha256'))
            or answer_sha != receipt['answer_sha256']):
        raise ValueError(f'{folder.relative_to(ROOT)}: prompt or answer differs from run receipt')
    return receipt


def check_run(repo, folder, tmp):
    label = folder.relative_to(ROOT)
    if folder.parent.name == 'per-case':
        identities = set()
        for case in CASES:
            receipt = check_receipt(folder / case, ROOT / 'per-case' / 'prompts' / (case + '.txt'))
            identities.add(receipt.get('cli_model') or receipt['model_file_sha256'])
        if folder.name != 'openai-auto' and len(identities) != 1:
            raise ValueError(f'{label}: model changed between cases')
        answer = tmp / 'assembled.json'
        subprocess.run([sys.executable, ROOT / 'assemble.py', folder, answer], check=True)
        if answer.read_bytes() != (folder / 'assembled.json').read_bytes():
            raise ValueError(f'{label}: assembled rules differ')
    else:
        check_receipt(folder, ROOT / 'prompt.txt')
        answer = folder / 'answer.txt'

    expected = (folder / 'replay.json').read_bytes()
    archive = json.loads(expected)
    output = tmp / 'replay.json'
    output.unlink(missing_ok=True)
    result = subprocess.run([sys.executable, ROOT / 'replay.py', repo, tmp / 'snapshots', answer, output],
                            capture_output=True, text=True)
    if result.returncode != (0 if archive['pass'] else 1) or not output.exists() or output.read_bytes() != expected:
        raise ValueError(f'{label}: replay differs from the published result\n{result.stderr}')
    runs = archive['runs']
    matched = sum(r['identical_to_published'] and r['exit_code'] == r['expected_exit_code'] for r in runs)
    coverage = f'{matched}/{len(runs)} reports match' if runs else 'no board-level runs'
    print(f'{label} reproduced ({coverage}, pass={archive["pass"]})')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repo', type=Path, help='checkout of the tested eda-board-review commit')
    repo = parser.parse_args().repo.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        expected = {f'{c}/{v}/snapshot.json' for c in CASES for v in VERSIONS}
        with ZipFile(ROOT / 'native-snapshots.zip') as snapshots:
            if len(snapshots.namelist()) != len(expected) or set(snapshots.namelist()) != expected:
                raise ValueError('Unexpected native snapshot archive contents')
            snapshots.extractall(folder / 'snapshots')
        for name in ('openai', 'qwen3-4b', 'qwen3-8b', 'per-case/openai-auto', 'per-case/openai',
                     'per-case/qwen3-8b', 'per-case/qwen3.5-9b'):
            check_run(repo, ROOT / name, folder)


if __name__ == '__main__':
    main()
