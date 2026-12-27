#!/usr/bin/env bash
set -euo pipefail

INSTALL_DIR="${CLAUDE_56_TOOLKIT_DIR:-$HOME/.local/share/claude-5-6-toolkit}"
THEME="${1:-aurora}"

echo "[claude-5-6-toolkit] Installing into $INSTALL_DIR ..."
if [ -d "$INSTALL_DIR/.git" ]; then
  git -C "$INSTALL_DIR" pull --ff-only
else
  mkdir -p "$(dirname "$INSTALL_DIR")"
  git clone --depth 1 https://github.com/m8500321/claude-5-6-toolkit.git "$INSTALL_DIR"
fi

python3 "$INSTALL_DIR/src/cli.py" setup --theme "$THEME" --apply
python3 "$INSTALL_DIR/src/cli.py" doctor || true
echo "[claude-5-6-toolkit] Done! Restart Claude Code to see your 5.6 statusline & safety-net."
