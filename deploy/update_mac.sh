#!/bin/bash
# Keeps the bot on a Mac on the latest main. launchd runs this every minute
# (com.shootybot.update.plist, installed by setup_launchd.sh).
#
# A new version is first tested in a folder of its own, then waits for a session
# in progress to end. If the bot doesn't come up on it, the previous version
# goes back. "Update cadence (launchd on the Mac)" in CLAUDE.md has the details.
#
#   deploy/update_mac.sh             one check, as launchd does it
#   deploy/update_mac.sh --prepare   only install the packages (setup_launchd.sh)

set -u
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
BOT_DIR="$(pwd -P)"
BOT="gui/$(id -u)/com.shootybot.bot"
LOG=update.log
TESTED=.update_tested           # the version that passed and waits for its turn
REJECTED=.update_rejected       # the version that failed, and "for good" or nothing
PATIENCE="${PATIENCE:-120}"     # seconds the bot gets to connect to Discord

# Changed paths the running bot doesn't use (extended regex, one path per line).
NOT_THE_BOT='^(site/|\.github/|docs/|tests/|scripts/|site_export\.py$|site_roster\.py$|ruff\.toml$|[^/]+\.md$)'

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" >> "${LOG}"
}

# Run a command, but for no longer than $1 seconds. macOS has no timeout(1).
within() {
    perl -e 'alarm shift; exec @ARGV or exit 127' "$@"
}

# A second checkout for development must never touch the live bot.
runs_the_bot() {
    launchctl print "${BOT}" 2>/dev/null \
        | grep -qxF "$(printf '\t')working directory = ${BOT_DIR}"
}

# The virtual environment for the requirements.txt in folder $1. Each version of
# that file has its own, so the bot's packages never change under it.
packages() {
    local env python=python3
    env="${BOT_DIR}/venvs/$(shasum -a 256 "$1/requirements.txt" | cut -c1-12)"
    [ -x venv/bin/python ] && python=venv/bin/python
    if [ ! -f "${env}/complete" ]; then
        log "📦 Installing the packages"
        { rm -rf "${env}" && "${python}" -m venv "${env}" \
            && within 900 "${env}/bin/python" -m pip install --quiet --disable-pip-version-check \
                -r "$1/requirements.txt" \
            && touch "${env}/complete"; } >> "${LOG}" 2>&1 || return 1
    fi
    echo "${env}"
}

# Give the bot the packages for the version that is checked out.
use_packages() {
    local env
    env="$(packages .)" || return 1
    # An ordinary folder from before there was one per requirements.txt.
    if [ -d venv ] && [ ! -L venv ]; then mv venv venvs/before; fi
    ln -sfn "${env}" venv
}

# Run the tests of the folder it is called in, for no longer than $1 seconds.
tests() {
    within "$1" "${env}/bin/python" -m pytest -q --no-cov "${@:2}"
}

# Whether version $1 passes the tests, in a copy without the bot's keys or data.
# What failed gets a second try by itself: on a Mac that is busy with other
# things it may only have run out of time.
passes() {
    local copy env result=1
    copy="$(mktemp -d "${TMPDIR:-/tmp}/shootybot.XXXXXX")" || return 1
    echo "The packages could not be installed, see ${LOG}" > test.log
    if git archive "$1" | tar -x -C "${copy}" && env="$(packages "${copy}")"; then
        (cd "${copy}" && {
            tests 1200 -n 8 || tests 600 --last-failed --last-failed-no-failures none
        }) > test.log 2>&1
        result=$?
    fi
    rm -rf "${copy}"
    return "${result}"
}

# How many stacks are playing, as the bot last reported. An old report means the
# bot is down, so nobody would be interrupted.
playing() {
    local count=0 stamp=0
    read -r count stamp 2>/dev/null < .active_session
    [ "${count:-0}" -gt 0 ] && [ $(($(date +%s) - ${stamp:-0})) -lt 600 ]
}

# Restart the bot and wait until it reports in, which it does once connected.
restart() {
    launchctl kickstart -k "${BOT}" >> "${LOG}" 2>&1
    rm -f .active_session
    local waited
    for ((waited = 0; waited < PATIENCE; waited++)); do
        sleep 1
        [ -s .active_session ] && return 0
    done
    return 1
}

# Leave version $1 alone: for an hour, or with $3 until there is a newer one.
reject() {
    log "❌ ${1:0:7} $2"
    echo "$1 ${3:-}" > "${REJECTED}"
    osascript -e "display notification \"${1:0:7} $2\" with title \"ShootyBot was not updated\"" \
        >/dev/null 2>&1
}

rejected() {
    local version='' for_good=''
    read -r version for_good 2>/dev/null < "${REJECTED}"
    [ "${version}" = "$1" ] \
        && { [ -n "${for_good}" ] || [ -n "$(find "${REJECTED}" -mmin -60)" ]; }
}

update() {
    local old=$1 new=$2 env
    if ! git diff --name-only "${old}" "${new}" | grep -qvE "${NOT_THE_BOT}"; then
        if git merge -q --ff-only "${new}" >> "${LOG}" 2>&1; then
            log "📝 ${new:0:7} changes nothing the bot runs"
        else
            reject "${new}" "could not be pulled"
        fi
        return
    fi

    if [ "$(cat "${TESTED}" 2>/dev/null)" != "${new}" ]; then
        log "🧪 Testing ${new:0:7}: $(git log -1 --format=%s "${new}")"
        if ! passes "${new}"; then
            grep -E '^(FAILED|ERROR|The packages)| (passed|failed)' test.log | tail -n 15 >> "${LOG}"
            reject "${new}" "failed its tests, see test.log"
            return
        fi
        echo "${new}" > "${TESTED}"
        playing && log "⏸️ ${new:0:7} passed and waits for the session in progress"
    fi
    playing && return

    if ! git merge -q --ff-only "${new}" >> "${LOG}" 2>&1; then
        reject "${new}" "could not be pulled"
        return
    fi
    if git diff --name-only "${old}" "${new}" | grep -qE '^(deploy/.*\.plist|setup_launchd\.sh)$'; then
        # Not done from here: this script would have to replace itself.
        log "🧩 The launchd agents changed. Run once: ${BOT_DIR}/setup_launchd.sh"
    fi
    if use_packages && restart; then
        log "✅ Running ${new:0:7}"
        for env in venvs/*; do
            [ "${env}" -ef venv ] || rm -rf "${env}"
        done
        return
    fi

    log "↩️ The bot didn't come up on ${new:0:7}, going back to ${old:0:7}"
    git reset -q --keep "${old}" >> "${LOG}" 2>&1
    if use_packages && restart; then
        reject "${new}" "did not start, so ${old:0:7} is back" "for good"
    else
        # Then the new version is not to blame. Discord may be down.
        reject "${new}" "did not start, and neither did ${old:0:7}"
    fi
}

# launchd relaunches a bot that exits, but not one that is stuck. The bot
# touches its health file every 2 minutes and whenever it starts.
restart_if_stuck() {
    if [ -f .bot_health ] && [ -z "$(find .bot_health -mmin -15)" ]; then
        log "⚠️ No sign of life from the bot for 15 minutes, restarting it"
        touch .bot_health
        launchctl kickstart -k "${BOT}" >> "${LOG}" 2>&1
    fi
}

# launchd never rotates logs: keep the end of one that has grown past 20 MB.
trim_logs() {
    local file
    for file in bot.log "${LOG}"; do
        if [ "$(wc -c 2>/dev/null < "${file}" || echo 0)" -gt 20000000 ]; then
            tail -c 2000000 "${file}" > "${file%.log}.old.log"
            : > "${file}"
        fi
    done
}

main() {
    if [ "${1:-}" = "--prepare" ]; then
        mkdir -p venvs && use_packages
        return
    fi
    runs_the_bot || return 0
    mkdir -p venvs
    within 60 git fetch -q origin main 2>/dev/null      # offline: the next check will do

    local old new
    old="$(git rev-parse HEAD)"
    new="$(git rev-parse origin/main)"
    if [ "${old}" != "${new}" ] && ! rejected "${new}"; then
        update "${old}" "${new}"
    fi
    restart_if_stuck
    trim_logs
}

# On one line, because an update replaces this file while it runs.
main "$@"; exit
