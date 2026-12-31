"""Exercise fast-forward updates and publication rollback using temporary data."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('rickfiles_update', Path(__file__).resolve().parents[1] / 'server/update_rickfiles.py')
update = importlib.util.module_from_spec(spec)
spec.loader.exec_module(update)


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.remote = self.root / 'remote.git'
        self.author = self.root / 'author'
        self.checkout = self.root / 'checkout'
        self.command('git', 'init', '--bare', '--initial-branch=main', str(self.remote))
        self.command('git', 'clone', str(self.remote), str(self.author))
        for key, value in (('user.name', 'Test author'), ('user.email', 'test@example.invalid')):
            self.command('git', '-C', str(self.author), 'config', key, value)
        self.commit_remote('first version')
        self.command('git', 'clone', str(self.remote), str(self.checkout))
        for name, value in (('SOURCE', self.checkout), ('REMOTE', str(self.remote)), ('GIT_PREFIX', ['git'])):
            setting = patch.object(update, name, value)
            setting.start()
            self.addCleanup(setting.stop)

    def command(self, *args):
        return subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL).strip()

    def commit_remote(self, content):
        (self.author / 'index.html').write_text(content)
        self.command('git', '-C', str(self.author), 'add', 'index.html')
        self.command('git', '-C', str(self.author), 'commit', '-m', 'Update fixture')
        self.command('git', '-C', str(self.author), 'push', 'origin', 'main')
        return self.command('git', '-C', str(self.author), 'rev-parse', 'HEAD')

    def test_fast_forward_pulls_latest_revision(self):
        expected = self.commit_remote('second version')
        self.assertEqual(update.advance_checkout(), expected)
        self.assertEqual((self.checkout / 'index.html').read_text(), 'second version')

    def test_local_edits_are_preserved(self):
        (self.checkout / 'index.html').write_text('local edit')
        with self.assertRaisesRegex(update.UpdateProblem, 'local changes'):
            update.advance_checkout()
        self.assertEqual((self.checkout / 'index.html').read_text(), 'local edit')

    def test_local_commits_are_not_published(self):
        for key, value in (('user.name', 'Test author'), ('user.email', 'test@example.invalid')):
            self.command('git', '-C', str(self.checkout), 'config', key, value)
        (self.checkout / 'index.html').write_text('local commit')
        self.command('git', '-C', str(self.checkout), 'commit', '-am', 'Local-only commit')
        with self.assertRaisesRegex(update.UpdateProblem, 'local commits'):
            update.advance_checkout()
        self.assertEqual((self.checkout / 'index.html').read_text(), 'local commit')

    def test_wrong_branch_does_not_pull(self):
        self.command('git', '-C', str(self.checkout), 'switch', '-c', 'work')
        with self.assertRaisesRegex(update.UpdateProblem, 'expected repository and branch'):
            update.advance_checkout()

    def test_failed_restart_restores_previous_configuration(self):
        snippet = self.root / 'rickfiles.caddy'
        main = self.root / 'Caddyfile'
        release = self.root / 'release'
        release.mkdir()
        snippet.write_text('old working config')
        main.write_text('example {\n import /etc/caddy/rickfiles.caddy\n}')
        (release / 'rickfiles.caddy').write_text('new config')
        calls = []
        def run(command, **kwargs):
            calls.append(command)
            if len(calls) == 2:
                raise subprocess.CalledProcessError(1, command)
            return subprocess.CompletedProcess(command, 0)
        with patch.object(update, 'SNIPPET', snippet), patch.object(update, 'MAIN_CONFIG', main), \
             patch.object(update, 'STATE', self.root), patch.object(update, 'atomic_file', lambda p, data: p.write_bytes(data)), \
             patch.object(update.subprocess, 'run', run):
            with self.assertRaises(subprocess.CalledProcessError):
                update.switch_release(release)
        self.assertEqual(snippet.read_text(), 'old working config')
        self.assertEqual(calls[-1], ['systemctl', 'restart', 'caddy'])


if __name__ == '__main__':
    unittest.main()
