"""The updater on a Mac, run for real against throwaway repositories.

``launchctl`` and everything that could stop a process are stand-ins that only
write down what they were asked to do."""

import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import Mock

import psutil
import pytest

import bot

ROOT = Path(__file__).resolve().parents[2]
RESTART = 'launchctl kickstart -k'


def git(folder, *args):
    subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args],
                   cwd=folder, check=True, capture_output=True)


class Host:
    """A bot folder that follows a repository, on a pretend Mac."""

    def __init__(self, folder):
        self.source, self.bot, self.tools = folder / 'source', folder / 'bot', folder / 'tools'
        self.calls, self.live = folder / 'calls', self.bot
        self.source.mkdir()
        self.tools.mkdir()
        self.calls.touch()
        shutil.copy(ROOT / 'run_python_script.sh', self.source)
        (self.source / '.gitignore').write_text('*.log\n.bot_health\n.active_session\n.last_update_check\n')
        git(self.source, 'init', '-q', '-b', 'main')
        self.push('bot.py', 'one')
        git(folder, 'clone', '-q', str(self.source), str(self.bot))
        self.alive(0)
        self.tool('uname', 'echo Darwin')
        self.tool('launchctl', f'echo "launchctl $*" >> "{self.calls}"\n'
                  '[ "$1" = print ] && printf "\\tworking directory = %s\\n" "$LIVE"; exit 0')
        for name in ('pkill', 'screen', 'systemctl', 'sudo'):
            self.tool(name, f'echo "{name} $*" >> "{self.calls}"; exit 1')

    def tool(self, name, script):
        path = self.tools / name
        path.write_text(f'#!/bin/sh\n{script}\n')
        path.chmod(0o755)

    def push(self, name, text):
        path = self.source / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
        git(self.source, 'add', '-A')
        git(self.source, 'commit', '-q', '-m', name)

    def alive(self, seconds_ago):
        then = time.time() - seconds_ago
        (self.bot / '.bot_health').touch()
        os.utime(self.bot / '.bot_health', (then, then))

    def run(self, option='--force-update'):
        """Run the script and return what it did to anything outside its folder."""
        self.calls.write_text('')
        subprocess.run(['bash', str(self.bot / 'run_python_script.sh'), option], timeout=30,
                       capture_output=True, env={**os.environ, 'LIVE': str(self.live),
                                                 'PATH': f"{self.tools}:{os.environ['PATH']}"})
        return [line for line in self.calls.read_text().splitlines()
                if not line.startswith('launchctl print')]

    @property
    def version(self):
        return (self.bot / 'bot.py').read_text()


@pytest.fixture
def host(tmp_path):
    return Host(tmp_path)


def test_an_update_is_pulled_and_restarts_the_bot_once(host):
    assert host.run() == []
    host.push('bot.py', 'two')
    done, = host.run()
    assert done.startswith(RESTART) and done.endswith('/com.shootybot.bot') and host.version == 'two'
    assert host.run() == []


def test_a_session_in_progress_holds_the_update_back(host):
    host.push('bot.py', 'two')
    (host.bot / '.active_session').write_text(f'1 {int(time.time())}')
    assert host.run() == [] and host.version == 'one'
    (host.bot / '.active_session').write_text(f'0 {int(time.time())}')
    assert len(host.run()) == 1 and host.version == 'two'


def test_docs_and_site_changes_do_not_restart(host):
    host.push('README.md', 'words')
    host.push('site/page.html', 'words')
    assert host.run() == [] and (host.bot / 'README.md').exists()


def test_a_pull_that_fails_leaves_the_running_bot_alone(host):
    (host.bot / 'bot.py').write_text('changed by hand')
    host.push('bot.py', 'two')
    assert host.run() == [] and host.version == 'changed by hand'
    assert 'staying on the current version' in (host.bot / 'update.log').read_text()


def test_changed_agents_are_pointed_out_because_the_updater_cannot_replace_itself(host):
    host.push('deploy/com.shootybot.update.plist', 'new')
    assert len(host.run()) == 1
    assert 'setup_launchd.sh' in (host.bot / 'update.log').read_text()


@pytest.mark.parametrize('option', ['--force-update', '--monitor'])
def test_a_stuck_bot_is_restarted_and_a_live_one_is_not(host, option):
    host.alive(800)
    assert host.run(option) == []
    host.alive(1000)
    assert [c.startswith(RESTART) for c in host.run(option)] == [True]


@pytest.mark.parametrize('option', ['--force-update', '--monitor', '--start'])
def test_a_second_checkout_never_touches_the_live_bot(host, option):
    host.live = host.bot.parent / 'elsewhere'
    host.alive(99_999)
    host.push('bot.py', 'two')
    assert host.run(option) == []


def test_logs_are_cut_back_to_their_end(host):
    (host.bot / 'bot.log').write_bytes(b'old\n' * 6_000_000 + b'last line\n')
    host.run()
    assert (host.bot / 'bot.log').stat().st_size == 0
    kept = (host.bot / 'bot.old.log').read_bytes()
    assert len(kept) == 2_000_000 and kept.endswith(b'last line\n')


@pytest.mark.parametrize('name', ['bot', 'update'])
def test_the_agents_are_complete(name):
    text = (ROOT / f'deploy/com.shootybot.{name}.plist').read_text().replace('@BOT_DIR@', '/x/bot')
    agent = plistlib.loads(text.encode())
    assert agent['Label'] == f'com.shootybot.{name}' and agent['WorkingDirectory'] == '/x/bot'
    assert '/opt/homebrew/bin' in agent['EnvironmentVariables']['PATH']      # git and ffmpeg
    assert name == 'update' or (agent['KeepAlive'] is True and agent['RunAtLoad'] is True)


def test_only_a_bot_from_the_same_folder_counts_as_running(monkeypatch, tmp_path):
    def process(pid, folder, *cmdline, name='python3.12'):
        return Mock(info={'pid': pid, 'name': name, 'cmdline': list(cmdline)},
                    cwd=lambda: str(folder))
    here, other = tmp_path / 'here', tmp_path / 'other'
    here.mkdir()
    monkeypatch.chdir(here)
    others = [process(1, other, 'python', 'bot.py'), process(2, here, 'python', 'robot.py'),
              process(3, here, 'vim', 'bot.py', name='vim'), process(4, here, 'python', '-c', 'pass'),
              process(os.getpid(), here, 'python', 'bot.py')]
    hidden = process(5, here, 'python', 'bot.py')
    hidden.cwd = Mock(side_effect=psutil.AccessDenied(5))
    monkeypatch.setattr(psutil, 'process_iter', lambda *_: [*others, hidden])
    assert bot.other_instance() is None
    monkeypatch.setattr(psutil, 'process_iter',
                        lambda *_: [*others, process(6, here, sys.executable, 'bot.py')])
    assert bot.other_instance() == 6
