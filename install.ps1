# Install the reel-watch skill for every coding agent found in your home folder.
#
#   .\install.ps1                  # Claude Code, Codex, OpenClaw (whichever exist)
#   .\install.ps1 -DryRun          # show what would happen
#   .\install.ps1 -Target C:\dir   # install into C:\dir\reel-watch instead
#
# Skill folders: Claude Code ~/.claude/skills, Codex ~/.agents/skills,
# OpenClaw ~/.openclaw/skills (https://docs.openclaw.ai/tools/skills; it also reads ~/.agents/skills)
param(
    [switch]$DryRun,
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
    # reel-watch needs ffmpeg and a few Python packages; say what is missing (nothing is installed for you)
    foreach ($t in 'ffmpeg', 'ffprobe') {
        if (-not (Get-Command $t -ErrorAction SilentlyContinue)) { Write-Output "missing: $t - install ffmpeg (https://ffmpeg.org/download.html)" }
    }
    $py = Get-Command python -ErrorAction SilentlyContinue
    if ($py) {
        foreach ($m in 'yt_dlp', 'PIL', 'numpy', 'faster_whisper') {
            & $py.Source -c "import $m" 2>$null
            if ($LASTEXITCODE -ne 0) { Write-Output "missing Python package: $m - run: python -m pip install yt-dlp Pillow numpy faster-whisper" }
        }
    } else { Write-Output 'missing: python 3.9+' }
}
exit 0
