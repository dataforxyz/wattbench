#!/usr/bin/env bash
# Install wattbench user systemd logger timer (no root required)
# and print instructions for the optional root suspend-drain hook.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REAL_HOME="$(getent passwd "$(id -un)" | cut -d: -f6 || true)"
REAL_HOME="${REAL_HOME:-$HOME}"
USER_UNIT_DIR="${XDG_CONFIG_HOME:-$REAL_HOME/.config}/systemd/user"
BIN_DIR="$REAL_HOME/.local/bin"

mkdir -p "$USER_UNIT_DIR" "$BIN_DIR"

# Create a lightweight launcher in ~/.local/bin/wattbench pointing to this checkout
cat > "$BIN_DIR/wattbench" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="$REPO_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m wattbench "\$@"
EOF
chmod +x "$BIN_DIR/wattbench"

cp "$REPO_DIR/systemd/wattbench-logger.service" "$USER_UNIT_DIR/"
cp "$REPO_DIR/systemd/wattbench-logger.timer" "$USER_UNIT_DIR/"

systemctl --user daemon-reload
systemctl --user enable --now wattbench-logger.timer

echo "Installed ~/.local/bin/wattbench and enabled wattbench-logger.timer."
echo ""
echo "Optional: to track overnight suspend drain + Qualcomm qcom_stats (AOSD/CXSD),"
echo "install the system-sleep hook as root:"
echo "  sudo sed \"s/TARGET_USER=\\\".*\\\"/TARGET_USER=\\\"$USER\\\"/\" \\"
echo "    \"$REPO_DIR/systemd/wattbench-sleep-hook\" | sudo tee /usr/lib/systemd/system-sleep/wattbench >/dev/null"
echo "  sudo chmod +x /usr/lib/systemd/system-sleep/wattbench"
