$ErrorActionPreference = "Stop"
python (Join-Path $PSScriptRoot "agent_kit.py") resync @args
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
