"""Submit only prompt.txt to the named OpenAI model via a fresh Codex CLI chat."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("prompt", type=Path)
parser.add_argument("out", type=Path)
parser.add_argument('--model', default='default')
args = parser.parse_args()
args.out.mkdir(parents=True, exist_ok=True)
prompt = args.prompt.read_bytes()
raw = (args.out / 'answer.txt').resolve()
receipt = args.out / 'run.json'
if raw.exists() or receipt.exists():
    parser.error('Use a new output directory; existing results would be overwritten')
model = args.model
now = datetime.now(timezone.utc).isoformat()
with tempfile.TemporaryDirectory(prefix='eda-parity-') as empty:
    command = ['codex', '-a', 'never', 'exec', '--ignore-user-config', '--ephemeral',
               '--skip-git-repo-check', '--color', 'never', '-s', 'read-only', '-C', empty]
    if model != 'default':
        command += ['-m', model]
    command += ['-o', str(raw), '-']
    r = subprocess.run(command, input=prompt, capture_output=True)
version = subprocess.check_output(['codex', '--version'], stderr=subprocess.DEVNULL).decode().strip()
metadata = {'provider':'OpenAI','requested_model':model,'client':version,'start_utc':now,
            'end_utc':datetime.now(timezone.utc).isoformat(),'input_sha256':hashlib.sha256(prompt).hexdigest(),
            'exit_code':r.returncode}
for line in r.stderr.decode(errors='replace').splitlines():
    if line.startswith(('model:', 'provider:')):
        key, val = line.split(':', 1)
        metadata['cli_'+key] = val.strip()
    if r.returncode and 'model_not_in_accessible_catalog' in line:
        metadata['model_access'] = 'model_not_in_accessible_catalog'
if r.returncode == 0 and raw.is_file() and raw.stat().st_size:
    metadata['answer_sha256'] = hashlib.sha256(raw.read_bytes()).hexdigest()
elif r.returncode == 0:
    metadata['output_error'] = 'No final answer received'
receipt.write_text(json.dumps(metadata,indent=2)+'\n')
print(json.dumps(metadata,indent=2))
raise SystemExit(r.returncode or int('output_error' in metadata))
