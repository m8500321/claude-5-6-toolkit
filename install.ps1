param(
  [string]$Theme = "aurora",
  [string]$InstallDir = "$env:LOCALAPPDATA\claude-5-6-toolkit"
)

$ErrorActionPreference = "Stop"
Write-Host "[claude-5-6-toolkit] Installing into $InstallDir ..."
if (Test-Path (Join-Path $InstallDir ".git")) {
  git -C $InstallDir pull --ff-only
} else {
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $InstallDir) | Out-Null
  git clone --depth 1 https://github.com/m8500321/claude-5-6-toolkit.git $InstallDir
}

$py = if (Get-Command py -ErrorAction SilentlyContinue) { "py" } else { "python" }
& $py (Join-Path $InstallDir "src\cli.py") setup --theme $Theme --apply
& $py (Join-Path $InstallDir "src\cli.py") doctor
Write-Host "[claude-5-6-toolkit] Done! Restart Claude Code to activate the 5.6 statusline & safety-net."
