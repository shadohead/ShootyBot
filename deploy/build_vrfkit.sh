#!/bin/bash
# Builds vrfkit, which reads Valorant's replay files, into data/vrfkit
# (stage_recording.py). Needs git and Rust's cargo.
#
#   deploy/build_vrfkit.sh            the version the bot was tested with
#   deploy/build_vrfkit.sh <commit>   another one, after the game changed its format
#
# https://github.com/yakisoba0728/vrfkit, under the Apache License 2.0

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
COMMIT="${1:-ab13d81f2eb8d73e542f001df1d1f033994b4f1c}"
DATA="${DATA_DIR:-data}"
work="$(mktemp -d "${TMPDIR:-/tmp}/vrfkit.XXXXXX")"
trap 'rm -rf "${work}"' EXIT

git init -q "${work}"
git -C "${work}" fetch -q --depth 1 https://github.com/yakisoba0728/vrfkit "${COMMIT}"
git -C "${work}" checkout -q FETCH_HEAD
(cd "${work}" && cargo build --release --locked --bin vrfkit)
mkdir -p "${DATA}"
install -m 755 "${work}/target/release/vrfkit" "${DATA}/vrfkit.new"
mv "${DATA}/vrfkit.new" "${DATA}/vrfkit"
"${DATA}/vrfkit" --version
