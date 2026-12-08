#!/bin/sh
set -eu

expected_version=${1:?Pass the expected LyX major.minor version (2.4 or 2.5)}
version=$(lyx -version)
printf '%s\n' "$version"
case "$version" in
    "LyX $expected_version."*) ;;
    *) printf 'Expected LyX %s.x\n' "$expected_version" >&2; exit 1 ;;
esac

unset LYX_MCP_CONFIG LYX_MCP_PROFILE_SEED_DIR
export LYX_MCP_RUN_STDIO_TEST=1
exec python -m pytest -q -rs
