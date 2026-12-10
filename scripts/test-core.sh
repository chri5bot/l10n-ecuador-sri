#!/usr/bin/env bash
# Core tests (no Odoo, no network, simulated SRI only). Requires uv.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../core"
uv sync --frozen
uv run --frozen pytest --cov=sri_ec
uv run --frozen ruff check . && uv run --frozen ruff format --check .
