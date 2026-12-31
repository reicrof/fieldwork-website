"""Run one fixed, authenticated RickFiles update request. No request arguments."""
from datetime import datetime, timezone
import fcntl
import grp
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time
import traceback

SOURCE = Path('/home/charles/code/RickFiles-Storyboard')
REMOTE = 'git@github.com:BurningBern/RickFiles-Storyboard.git'
REQUEST = Path('/run/rickfiles-auth/update-request')
STATE = Path('/var/lib/rickfiles-deploy')
SNIPPET = Path('/etc/caddy/rickfiles.caddy')
MAIN_CONFIG = Path('/etc/caddy/Caddyfile')
RELEASES = Path('/srv/rickfiles-storyboard/releases')
GIT_PREFIX = ['/usr/sbin/runuser', '-u', 'charles', '--', '/usr/bin/git']


class UpdateProblem(Exception):
    """A fixed message suitable for the authenticated update page."""


def git(*args, check=True, timeout=90):
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0',
               GIT_SSH_COMMAND='ssh -oBatchMode=yes -oStrictHostKeyChecking=yes -oConnectTimeout=10')
    return subprocess.run([*GIT_PREFIX, '--no-optional-locks', '-c', 'core.hooksPath=/dev/null',
                           '-c', 'core.fsmonitor=false', '-C', str(SOURCE), *args],
                          text=True, capture_output=True, timeout=timeout, check=check, env=env)


def advance_checkout():
    if git('status', '--porcelain').stdout.strip():
        raise UpdateProblem('Update paused: the Pi checkout has local changes. The published storyboard is unchanged.')
    if git('branch', '--show-current').stdout.strip() != 'main' or git('remote', 'get-url', 'origin').stdout.strip() != REMOTE:
        raise UpdateProblem('Update paused: the Pi checkout is not tracking the expected repository and branch.')
    git('fetch', '--no-tags', 'origin', 'main')
    if git('merge-base', '--is-ancestor', 'HEAD', 'FETCH_HEAD', check=False).returncode:
        raise UpdateProblem('Update paused: the Pi checkout has diverged or contains local commits.')
    git('merge', '--ff-only', '--no-edit', 'FETCH_HEAD')
    if git('status', '--porcelain').stdout.strip():
        raise UpdateProblem('Update paused: the checkout changed while updating. The published storyboard is unchanged.')
    return git('rev-parse', 'HEAD').stdout.strip()


def atomic_file(path, data, mode=0o640):
    # All callers use fixed paths inside root-owned directories.
    temporary = path.with_name(path.name + '.new')
    with temporary.open('wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(temporary, mode)
    os.chown(temporary, 0, grp.getgrnam('caddy').gr_gid)
    temporary.replace(path)


def status(state, message, *, started_at, revision='', completed=False):
    now = time.time()
    data = {'state': state, 'message': message, 'started_at': started_at,
            'updated_at': now, 'revision': revision}
    if completed:
        data['completed_at'] = now
    atomic_file(STATE / 'status.json', (json.dumps(data) + '\n').encode())


def published_revision():
    match = re.search(r'^\s*root \* ("[^"\n]+")\s*$', SNIPPET.read_text(), re.MULTILINE)
    if not match:
        raise UpdateProblem('Update paused: the current storyboard release could not be identified.')
    site = Path(json.loads(match.group(1)))
    if not site.resolve().is_relative_to(RELEASES.resolve()):
        raise UpdateProblem('Update paused: the current storyboard release is outside its deployment directory.')
    return json.loads((site.parent / 'manifest.json').read_text())['source_revision']


def switch_release(release):
    previous = SNIPPET.read_bytes()
    candidate = (release / 'rickfiles.caddy').read_bytes()
    main = MAIN_CONFIG.read_text()
    marker = 'import /etc/caddy/rickfiles.caddy'
    if main.count(marker) != 1:
        raise UpdateProblem('Update paused: the website configuration needs administrator review.')
    validation = STATE / 'Caddyfile.candidate'
    atomic_file(validation, main.replace(marker, 'import ' + json.dumps(str(release / 'rickfiles.caddy')), 1).encode())
    subprocess.run(['/usr/bin/caddy', 'validate', '--config', str(validation), '--adapter', 'caddyfile'],
                   check=True, timeout=30)
    atomic_file(STATE / 'last-good.caddy', previous)
    try:
        atomic_file(SNIPPET, candidate)
        subprocess.run(['systemctl', 'restart', 'caddy'], check=True, timeout=45)
        for path, expected in (('/rickfiles/login', '200'), ('/rickfiles/index.html', '303')):
            result = subprocess.run(['/usr/bin/curl', '--silent', '--show-error', '--max-time', '10',
                                     '--resolve', 'fieldwork.mynetgear.com:443:127.0.0.1',
                                     '--output', '/dev/null', '--write-out', '%{http_code}',
                                     'https://fieldwork.mynetgear.com' + path],
                                    check=True, capture_output=True, text=True, timeout=15)
            if result.stdout != expected:
                raise RuntimeError('Updated website did not pass its login/access check')
    except BaseException:
        atomic_file(SNIPPET, previous)
        subprocess.run(['systemctl', 'restart', 'caddy'], check=True, timeout=45)
        raise


def publish(revision):
    spec = importlib.util.spec_from_file_location('rickfiles_publisher', Path(__file__).with_name('publish_rickfiles.py'))
    publisher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(publisher)
    name = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + revision[:12]
    release = publisher.prepare(SOURCE, RELEASES / name)
    group = grp.getgrnam('caddy').gr_gid
    for path in [release, *release.rglob('*')]:
        os.chown(path, 0, group)
        path.chmod(0o750 if path.is_dir() else 0o640)
    switch_release(release)


def run():
    with (STATE / 'update.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not os.path.lexists(REQUEST):
            return
        started = time.time()
        previous = json.loads((STATE / 'status.json').read_text())
        if started - previous.get('started_at', 0) < 60:
            REQUEST.unlink()
            return
        old_revision = previous.get('revision', '')
        # Publish running status before removing the trigger, so polling never
        # sees an idle gap between accepting the request and starting the job.
        status('running', 'Updating the storyboard. This page will refresh when it is ready.',
               started_at=started, revision=old_revision)
        REQUEST.unlink()
        try:
            old_revision = published_revision()
            revision = advance_checkout()
            if revision != old_revision:
                publish(revision)
                message = 'The latest storyboard has been published.'
            else:
                message = 'The storyboard is already up to date.'
            status('success', message, started_at=started, revision=revision, completed=True)
        except Exception as error:
            traceback.print_exc()
            message = str(error) if isinstance(error, UpdateProblem) else 'Update failed. The previous storyboard is still available; ask the administrator to check the update log.'
            status('failed', message, started_at=started, revision=old_revision, completed=True)


if __name__ == '__main__':
    def interrupted(signum, frame):
        raise RuntimeError('Update service was interrupted')
    signal.signal(signal.SIGTERM, interrupted)
    run()
