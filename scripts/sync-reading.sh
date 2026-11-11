#!/usr/bin/env bash
set -u
export GIT_TERMINAL_PROMPT=0

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
py="$repo/.venv/bin/python"
if [ ! -x "$py" ]; then
  py="python3"
fi

cd "$repo" && "$py" -c "import app; print(app.perform_git_sync(push=True))"
