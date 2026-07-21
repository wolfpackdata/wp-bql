#!/usr/bin/env bash
#
# Run bql against an isolated, throwaway data directory.
#
# Sets BQL_DATA_DIR for this process only, so the test instance and your real one can run
# side by side and neither can see the other's environments, generated documents, or logs.
#
# What isolation does NOT cover: Google Cloud. If a test environment names a real project
# and you run `apply --no-dry-run`, real datasets are created in that real project. Use
# --offline, or a throwaway project, when you mean to test rather than provision.
#
# Usage:
#   ./scripts/run-test-instance.sh list
#   ./scripts/run-test-instance.sh plan acme --offline
#   ./scripts/run-test-instance.sh --reset

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_DATA_DIR="${REPO_ROOT}/.bql-test"

# Guard: the reset path deletes recursively, so refuse anything that is not our own
# dedicated test directory.
if [[ "$(basename "${TEST_DATA_DIR}")" != ".bql-test" ]]; then
    echo "Refusing to run: the test data directory must be named '.bql-test'." >&2
    exit 1
fi

if [[ "${1:-}" == "--reset" ]]; then
    if [[ -d "${TEST_DATA_DIR}" ]]; then
        rm -rf "${TEST_DATA_DIR}"
        echo "Removed test data directory: ${TEST_DATA_DIR}"
    else
        echo "Nothing to remove; ${TEST_DATA_DIR} does not exist."
    fi
    echo "The test instance is now factory-fresh. Your real data was not touched."
    exit 0
fi

mkdir -p "${TEST_DATA_DIR}"

PYTHON="${REPO_ROOT}/.venv/bin/python"
[[ -x "${PYTHON}" ]] || PYTHON="python3"

echo "TEST INSTANCE - data directory: ${TEST_DATA_DIR}"

# Per-process only: exported into this command's environment, never written to a shell rc.
BQL_DATA_DIR="${TEST_DATA_DIR}" "${PYTHON}" -m bqlooker.cli "${@:---help}"
