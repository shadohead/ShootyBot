"""The update scripts, run for real against throwaway repositories.

Python, ``launchctl`` and everything that could stop a process are stand-ins
that write down what they were asked to do. What the stand-ins make of a version
is up to the words in its files: "bad tests", "slow tests", "won't start" and
"impossible"."""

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
SCRIPT = 'deploy/update_mac.sh'

PYTHON = r'''
echo "python $2 in $(pwd -P)" >> "$CALLS"
case "$2" in
    venv) mkdir -p "$3/bin" && cp "$0" "$3/bin/python" ;;
    pip) ! grep -q impossible "${@: -1}" ;;
    pytest)
        echo "1 failed"
        ! grep -q "bad tests" bot.py && { [[ "$*" == *--last-failed* ]] || ! grep -q "slow tests" bot.py; } ;;
esac'''

LAUNCHCTL = r'''
case "$1" in
    print) printf "\tworking directory = %s\n" "$LIVE" ;;
    kickstart)
        echo "restart on $(cat "$LIVE/bot.py")" >> "$CALLS"
        if [ ! -e "$LIVE/../discord is down" ] && ! grep -q "won't start" "$LIVE/bot.py"; then
            (sleep .2; echo "0 $(date +%s)" > "$LIVE/.active_session") >/dev/null 2>&1 &
        fi ;;
esac'''


def git(folder, *args):
    return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args],
                          cwd=folder, check=True, capture_output=True, text=True).stdout.strip()


class Host:
    """A bot folder that follows a repository, on a pretend computer."""

    def __init__(self, folder):
        self.source, self.bot, self.tools = folder / 'source', folder / 'bot', folder / 'tools'
        self.calls, self.live = folder / 'calls', self.bot
        self.source.mkdir()
        self.tools.mkdir()
        git(self.source, 'init', '-q', '-b', 'main')
        for name in (SCRIPT, 'run_python_script.sh', '.gitignore'):
            (self.source / name).parent.mkdir(exist_ok=True)
            shutil.copy(ROOT / name, self.source / name)
        self.push('requirements.txt', 'something')
        self.push('bot.py', 'one')
        git(folder, 'clone', '-q', str(self.source), str(self.bot))
        self.tool('python3', PYTHON)
        self.tool('launchctl', LAUNCHCTL)
        self.system('Darwin')
        for name in ('osascript', 'pkill', 'screen', 'systemctl', 'sudo'):
            self.tool(name, f'echo "{name} $*" >> "$CALLS"; [ {name} = osascript ]')
        (self.bot / 'venv').mkdir()         # as an older setup left it
        self.run('--prepare')
        self.health(0)

    def tool(self, name, script):
        path = self.tools / name
        path.write_text(f'#!/bin/bash\n{script}\n')
        path.chmod(0o755)

    def system(self, name):
        self.tool('uname', f'echo {name}')

    def push(self, name, text):
        path = self.source / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
        git(self.source, 'add', '-A')
        git(self.source, 'commit', '-q', '-m', f'{name}: {text}')

    def age(self, name, seconds):
        then = time.time() - seconds
        (self.bot / name).touch()
        os.utime(self.bot / name, (then, then))

    def health(self, seconds_ago):
        self.age('.bot_health', seconds_ago)

    def session(self, count):
        (self.bot / '.active_session').write_text(f'{count} {int(time.time())}')

    def run(self, *options, script=SCRIPT):
        """Run a script and return what it asked of the stand-ins."""
        self.calls.write_text('')
        subprocess.run(['bash', str(self.bot / script), *options], timeout=60, capture_output=True,
                       env={**os.environ, 'LIVE': str(self.live), 'CALLS': str(self.calls),
                            'PATIENCE': '2', 'PATH': f"{self.tools}:{os.environ['PATH']}"})
        return self.calls.read_text().splitlines()

    def restarts(self, *options, **more):
        return [call[len('restart on '):] for call in self.run(*options, **more)
                if call.startswith('restart')]

    @property
    def version(self):
        return (self.bot / 'bot.py').read_text()

    @property
    def log(self):
        return (self.bot / 'update.log').read_text()


@pytest.fixture
def host(tmp_path):
    return Host(tmp_path)


def test_a_new_version_is_tested_elsewhere_and_then_restarts_the_bot_once(host):
    assert host.run() == []
    host.push('bot.py', 'two')
    tests, restart = host.run()
    assert tests.startswith('python pytest in ') and str(host.bot) not in tests
    assert not Path(tests.split(' in ')[1]).exists()
    assert restart == 'restart on two' and host.version == 'two'
    assert host.run() == []


def test_a_version_that_fails_its_tests_never_reaches_the_bot(host):
    host.push('bot.py', 'bad tests')
    assert [call.split()[0] for call in host.run()] == ['python', 'python', 'osascript']
    assert host.version == 'one' and '1 failed' in host.log
    assert host.run() == []                                 # not every minute
    host.age('.update_rejected', 3700)
    assert len(host.run()) == 3                             # but it may have been bad luck
    host.push('bot.py', 'fixed')
    assert host.restarts() == ['fixed']


def test_a_test_that_only_fails_on_a_busy_mac_gets_a_second_try(host):
    host.push('bot.py', 'slow tests')
    first, second, restart = host.run()
    assert first == second and restart == 'restart on slow tests'


def test_a_version_that_does_not_start_is_taken_back_for_good(host):
    host.push('bot.py', "won't start")
    assert host.restarts() == ["won't start", 'one'] and host.version == 'one'
    host.age('.update_rejected', 99_999)
    assert host.run() == []
    host.push('bot.py', 'fixed')
    assert host.restarts() == ['fixed']


def test_a_version_is_not_blamed_while_discord_is_down(host):
    host.push('bot.py', 'two')
    down = host.bot.parent / 'discord is down'
    down.touch()
    assert host.restarts() == ['two', 'one']
    down.unlink()
    host.age('.update_rejected', 3700)
    assert host.restarts() == ['two'] and host.version == 'two'


def test_a_session_in_progress_holds_a_tested_version_back(host):
    host.push('bot.py', 'two')
    host.session(1)
    assert len(host.run()) == 1 and host.version == 'one'
    assert host.run() == []                                 # tested once, however long it takes
    host.session(0)
    assert host.run() == ['restart on two']


def test_a_session_reported_long_ago_holds_nothing_back(host):
    host.push('bot.py', 'two')
    (host.bot / '.active_session').write_text(f'1 {int(time.time()) - 900}')
    assert host.restarts() == ['two']


def test_docs_and_site_changes_need_no_tests_and_no_restart(host):
    host.push('README.md', 'words')
    host.push('site/page.html', 'words')
    host.session(1)
    assert host.run() == [] and (host.bot / 'README.md').exists()


def test_new_packages_are_installed_beside_the_ones_in_use(host):
    before = os.path.realpath(host.bot / 'venv')
    host.push('requirements.txt', 'something else')
    host.session(1)
    assert [call.split()[1] for call in host.run()] == ['venv', 'pip', 'pytest']
    assert os.path.realpath(host.bot / 'venv') == before
    host.session(0)
    assert host.restarts() == ['one']
    after = os.path.realpath(host.bot / 'venv')
    assert after != before and os.listdir(host.bot / 'venvs') == [os.path.basename(after)]


def test_packages_that_cannot_be_installed_change_nothing(host):
    before = os.path.realpath(host.bot / 'venv')
    host.push('requirements.txt', 'impossible')
    assert host.restarts() == [] and os.path.realpath(host.bot / 'venv') == before
    assert 'packages could not be installed' in host.log


def test_the_previous_packages_come_back_with_the_previous_version(host):
    before = os.path.realpath(host.bot / 'venv')
    (host.source / 'requirements.txt').write_text('something else')
    host.push('bot.py', "won't start")
    assert host.restarts() == ["won't start", 'one']
    assert os.path.realpath(host.bot / 'venv') == before


def test_changes_made_by_hand_are_never_overwritten(host):
    (host.bot / 'bot.py').write_text('changed by hand')
    host.push('bot.py', 'two')
    assert host.restarts() == [] and host.version == 'changed by hand'
    assert 'could not be pulled' in host.log


def test_the_script_can_replace_itself(host):
    host.push(SCRIPT, 'echo "replaced" >> "$CALLS"\n')
    assert host.restarts() == ['one'] and 'Running' in host.log
    assert host.run() == ['replaced']


def test_changed_agents_are_pointed_out_because_the_script_cannot_reload_itself(host):
    host.push('deploy/com.shootybot.update.plist', 'new')
    assert host.restarts() == ['one'] and 'setup_launchd.sh' in host.log


def test_a_stuck_bot_is_restarted_and_a_live_one_is_not(host):
    host.health(800)
    assert host.run() == []
    host.health(1000)
    assert host.run() == ['restart on one']
    assert host.run() == []                                 # it gets time to start


def test_a_second_checkout_never_touches_the_live_bot(host):
    host.live = host.bot.parent / 'elsewhere'
    host.health(99_999)
    host.push('bot.py', 'two')
    assert host.run() == [] and host.version == 'one'


def test_logs_are_cut_back_to_their_end(host):
    (host.bot / 'bot.log').write_bytes(b'old\n' * 6_000_000 + b'last line\n')
    host.run()
    assert (host.bot / 'bot.log').stat().st_size == 0
    kept = (host.bot / 'bot.old.log').read_bytes()
    assert len(kept) == 2_000_000 and kept.endswith(b'last line\n')


@pytest.mark.parametrize('option', ['--force-update', '--monitor', '--start'])
def test_the_script_for_linux_does_nothing_on_a_mac(host, option):
    host.health(99_999)
    host.push('bot.py', 'two')
    assert host.run(option, script='run_python_script.sh') == [] and host.version == 'one'


def test_on_linux_a_pull_that_fails_leaves_the_running_bot_alone(host):
    host.system('Linux')
    (host.bot / 'bot.py').write_text('changed by hand')
    host.push('bot.py', 'two')
    assert host.run('--force-update', script='run_python_script.sh') == []
    assert host.version == 'changed by hand' and 'staying on the current version' in host.log


@pytest.mark.parametrize('name', ['bot', 'update'])
def test_the_agents_are_complete(name):
    text = (ROOT / f'deploy/com.shootybot.{name}.plist').read_text().replace('@BOT_DIR@', '/x/bot')
    agent = plistlib.loads(text.encode())
    assert agent['Label'] == f'com.shootybot.{name}' and agent['WorkingDirectory'] == '/x/bot'
    assert '/opt/homebrew/bin' in agent['EnvironmentVariables']['PATH']      # git and ffmpeg
    if name == 'bot':
        assert agent['KeepAlive'] is True and agent['RunAtLoad'] is True
    else:
        assert agent['ProgramArguments'][-1] == f'/x/bot/{SCRIPT}' and agent['StartInterval'] == 60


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
