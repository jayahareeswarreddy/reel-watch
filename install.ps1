# Install the reel-watch skill for every coding agent found in your home folder.
#
#   .\install.ps1                  # Claude Code, Codex, OpenClaw (whichever exist)
#   .\install.ps1 -DryRun          # show what would happen
#   .\install.ps1 -Target C:\dir   # install into C:\dir\reel-watch instead
#   .\install.ps1 -Deps            # also pip install the Python packages without asking
#
# Skill folders: Claude Code ~/.claude/skills, Codex ~/.agents/skills,
# OpenClaw ~/.openclaw/skills (https://docs.openclaw.ai/tools/skills; it also reads ~/.agents/skills)
param(
    [switch]$DryRun,
    [switch]$Deps,
    [string[]]$Target = @(),
    [string]$HomeDir = $HOME
)
$ErrorActionPreference = 'Stop'
$Name = 'reel-watch'
$Src = Join-Path (Join-Path $PSScriptRoot 'skills') $Name

if (-not (Test-Path (Join-Path $Src 'SKILL.md'))) {
    Write-Error "cannot find $Src\SKILL.md - run this from a clone of the repo"
    exit 1
}

$targets = @($Target)
if ($targets.Count -eq 0) {
    if (Test-Path (Join-Path $HomeDir '.claude')) { $targets += (Join-Path $HomeDir '.claude\skills') }
    if ((Test-Path (Join-Path $HomeDir '.codex')) -or (Test-Path (Join-Path $HomeDir '.agents'))) {
        $targets += (Join-Path $HomeDir '.agents\skills')
    }
    if (Test-Path (Join-Path $HomeDir '.openclaw')) { $targets += (Join-Path $HomeDir '.openclaw\skills') }
    if ($targets.Count -eq 0) { $targets += (Join-Path $HomeDir '.agents\skills') }
}

foreach ($t in $targets) {
    $dest = Join-Path $t $Name
    if ($DryRun) { Write-Output "would install: $dest"; continue }
    New-Item -ItemType Directory -Force -Path $t | Out-Null
    if (Test-Path $dest) { Remove-Item -Recurse -Force $dest }
    Copy-Item -Recurse $Src $dest
    Get-ChildItem -Path $dest -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force
    Write-Output "installed: $dest"
}
if (-not $DryRun) { Write-Output 'Done. Start a new agent session to pick up the skill.' }
if (-not $DryRun) {
    # reel-watch needs ffmpeg and a few Python packages: report what is missing, offer to pip install it
    $ErrorActionPreference = 'Continue'   # a failed import writes to stderr; that is an answer, not an error
    $pkgs = @('yt-dlp', 'Pillow', 'numpy', 'faster-whisper', 'rapidocr', 'onnxruntime')
    if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue) -or -not (Get-Command ffprobe -ErrorAction SilentlyContinue)) {
        Write-Output 'missing: ffmpeg/ffprobe - install it: winget install ffmpeg'
    }
    $py = $null
    foreach ($c in 'python', 'py') {   # first one that really runs Python 3.9+ (skips the Windows Store stub)
        $cmd = Get-Command $c -ErrorAction SilentlyContinue
        if ($cmd) {
            & $cmd.Source -c "import sys; sys.exit(sys.version_info < (3, 9))" 2>$null
            if ($LASTEXITCODE -eq 0) { $py = $cmd.Source; break }
        }
    }
    if (-not $py) { Write-Output 'missing: python 3.9+'; exit 0 }
    $missing = @()
    foreach ($m in 'yt_dlp', 'PIL', 'numpy', 'faster_whisper', 'rapidocr', 'onnxruntime') {
        & $py -c "import $m" 2>$null
        if ($LASTEXITCODE -ne 0) { $missing += $m }
    }
    if ($missing.Count -eq 0) { Write-Output 'Python packages: all present'; exit 0 }
    Write-Output ("missing Python packages: " + ($missing -join ' '))
    $ans = 'n'
    if ($Deps) { $ans = 'y' }
    elseif ([Environment]::UserInteractive -and -not [Console]::IsInputRedirected) {
        $ans = Read-Host ("Install them now with: python -m pip install " + ($pkgs -join ' ') + " ? [y/N]")
    }
    if ($ans -match '^(y|yes)$') { & $py -m pip install @pkgs }
    else { Write-Output ("skipped. To install later: python -m pip install " + ($pkgs -join ' ')) }
}
exit 0
