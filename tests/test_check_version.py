"""A stale SKILL_DIR must not silently override the verified copy."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'skills/eda-board-review/scripts/check_version.py'


class VersionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.skill = self.repo / 'skills/eda-board-review'
        (self.skill / 'scripts').mkdir(parents=True)
        for f in ('SKILL.md', 'scripts/check_version.py', 'scripts/dfm_closure.py',
                  'scripts/revision.py', 'scripts/revision_supply.py', 'scripts/revision_variant.py',
                  'scripts/thermal_review.py', 'scripts/land_coverage.py',
                  'scripts/route_repair.py', 'scripts/layout_plan.py', 'scripts/board_report.py',
                  'scripts/board_report.html', 'scripts/kicad_snapshot.py', 'scripts/topology.py', 'scripts/harness.py'):
            (self.skill / f).write_text('fixture')
        self.git('init', '-q')
        self.git('add', 'skills')
        self.git('-c', 'user.name=Test', '-c', 'user.email=test@example.org',
                 'commit', '--no-gpg-sign', '-qm', 'fixture')
        self.sha = self.git('rev-parse', 'HEAD')
        self.git('update-ref', 'refs/remotes/origin/main', self.sha)

    def git(self, *args):
        return subprocess.check_output(['git', '-C', self.repo, *args], text=True).strip()

    def run_check(self, code, directory, sha=None):
        cmd = [sys.executable, '-B', SCRIPT, '--repo', self.repo, '--commit', sha or self.sha]
        p = subprocess.run(cmd, env=dict(os.environ, SKILL_DIR=str(directory)), capture_output=True, text=True)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def test_environment_override_missing_and_dirty(self):
        self.assertEqual(self.run_check(0, self.skill)['status'], 'pass')
        old = self.repo / 'old'
        old.mkdir()
        (old / 'SKILL.md').write_text('old')
        r = self.run_check(1, old)
        self.assertIn('scripts/dfm_closure.py', r['missing'])
        self.assertEqual(r['changed'], ['SKILL.md'])
        (self.skill / 'scripts/unused.py').write_text('old')
        self.assertEqual(self.run_check(1, self.skill)['extra'], ['scripts/unused.py'])

    def test_commit_must_match_fetched_main(self):
        self.assertEqual(self.run_check(3, self.skill, 'a' * 40)['status'], 'needs_review')
