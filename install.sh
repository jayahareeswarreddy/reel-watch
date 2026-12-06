#!/usr/bin/env bash
# Install the reel-watch skill for every coding agent found in $HOME.
#
#   ./install.sh                 # Claude Code, Codex, OpenClaw (whichever exist)
#   ./install.sh --dry-run       # show what would happen
#   ./install.sh --target DIR    # install into DIR/reel-watch instead
#
# Skill folders:
#   Claude Code  ~/.claude/skills
#   Codex        ~/.agents/skills
#   OpenClaw     ~/.openclaw/skills  (https://docs.openclaw.ai/tools/skills; it also reads ~/.agents/skills)
set -euo pipefail

NAME="reel-watch"
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/skills/$NAME"
DRY=0
TARGETS=()

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --target) shift; TARGETS+=("$1") ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

if [ ! -f "$SRC/SKILL.md" ]; then
  echo "cannot find $SRC/SKILL.md - run this from a clone of the repo" >&2
  exit 1
fi

if [ ${#TARGETS[@]} -eq 0 ]; then
  [ -d "$HOME/.claude" ] && TARGETS+=("$HOME/.claude/skills")
  { [ -d "$HOME/.codex" ] || [ -d "$HOME/.agents" ]; } && TARGETS+=("$HOME/.agents/skills")
  [ -d "$HOME/.openclaw" ] && TARGETS+=("$HOME/.openclaw/skills")
  [ ${#TARGETS[@]} -eq 0 ] && TARGETS+=("$HOME/.agents/skills")
fi

for t in "${TARGETS[@]}"; do
  dest="$t/$NAME"
  if [ "$DRY" -eq 1 ]; then
    echo "would install: $dest"
    continue
  fi
  mkdir -p "$t"
  rm -rf "$dest"
  cp -R "$SRC" "$dest"
  find "$dest" -name __pycache__ -type d -prune -exec rm -rf {} +
  echo "installed: $dest"
done

[ "$DRY" -eq 1 ] || echo "Done. Start a new agent session to pick up the skill."

[ "$DRY" -eq 1 ] && exit 0
# reel-watch needs ffmpeg and a few Python packages; say what is missing (nothing is installed for you)
PY=""
for c in python3 python; do   # first one that really runs Python 3.9+ (skips the Windows Store stub)
  if command -v "$c" >/dev/null && "$c" -c "import sys; sys.exit(sys.version_info < (3, 9))" 2>/dev/null; then PY="$c"; break; fi
done
for t in ffmpeg ffprobe; do command -v "$t" >/dev/null || echo "missing: $t - install ffmpeg (https://ffmpeg.org/download.html)"; done
if [ -n "$PY" ]; then
  for m in yt_dlp PIL numpy faster_whisper; do
    "$PY" -c "import $m" 2>/dev/null || echo "missing Python package: $m - run: $PY -m pip install yt-dlp Pillow numpy faster-whisper"
  done
else
  echo "missing: python 3.9+"
fi
