#!/bin/bash
# Run ShootyBot on a Mac: installs the bot and its update check as launchd
# agents of the current user. Safe to run again, for example after deploy/ changed.
# Usage: ./setup_launchd.sh   (no sudo)
#
# Only one machine may run the bot. Two with the same token both answer.

set -euo pipefail
cd "$(dirname "$0")"
BOT_DIR="$(pwd)"
AGENTS="${HOME}/Library/LaunchAgents"
DOMAIN="gui/$(id -u)"

if [ ! -f .env ]; then
    echo "❌ .env not found in ${BOT_DIR}. Copy .env.example to .env and add your bot token"
    exit 1
fi
chmod 600 .env
echo "📦 Installing the packages, if they are not there yet..."
if ! deploy/update_mac.sh --prepare; then
    echo "❌ The packages could not be installed, see update.log"
    exit 1
fi
command -v ffmpeg >/dev/null || echo "⚠️ ffmpeg not found: replays will be stills (brew install ffmpeg)"

mkdir -p "${AGENTS}"
for label in com.shootybot.bot com.shootybot.update; do
    launchctl bootout "${DOMAIN}/${label}" 2>/dev/null || true
    sed "s#@BOT_DIR@#${BOT_DIR}#g" "deploy/${label}.plist" > "${AGENTS}/${label}.plist"
    # The old one may still be shutting down, and launchd refuses until it is gone.
    for attempt in 1 2 3 4 5 6 7 8 9 10; do
        launchctl bootstrap "${DOMAIN}" "${AGENTS}/${label}.plist" 2>/dev/null && break
        if [ "${attempt}" -eq 10 ]; then
            echo "❌ launchd would not load ${label}"
            exit 1
        fi
        sleep 1
    done
    echo "✅ ${label}"
done
echo "ShootyBot is running from ${BOT_DIR}. Its log is bot.log, the updater's is update.log."
