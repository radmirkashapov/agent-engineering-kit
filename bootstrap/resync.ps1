$ErrorActionPreference = "Stop"
agent-kit resync @args
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
