$ErrorActionPreference = 'Continue'
$env:GIT_TERMINAL_PROMPT = '0'

$repo = Split-Path -Parent $PSScriptRoot
$py = Join-Path $repo '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { $py = 'python' }

& $py -c "import app; print(app.perform_git_sync(push=True))"
