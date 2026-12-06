#!/bin/bash
# scripts/install.sh -- SmartGuide Pi full setup (idempotent)
#
# Run once on a fresh Pi OS Lite 64-bit Bookworm install:
#   sudo ./smartguide/scripts/install.sh
#
# Behaviour:
#   * Installs system packages (python3-venv, opencv, hostapd, dnsmasq...).
#   * If ../env/ already exists (real venv or symlink to an existing one with
#     ultralytics etc.), reuses it. Otherwise creates a fresh venv there.
#   * Installs missing Python deps from requirements.txt into the venv.
#   * Configures the Pi as a WiFi hotspot SmartGuide-Device / smartguide2025.
#   * Registers a systemd service that runs main.py on boot using the venv.

set -e
echo "=== SmartGuide Pi Setup ==="

if [ "$EUID" -ne 0 ]; then
  echo "This script must be run as root (use sudo)." >&2
  exit 1
fi

# ---------------------------------------------------------------------------
# Resolve directories
# ---------------------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SMARTGUIDE_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
PI_ROOT="$(cd "$SMARTGUIDE_DIR/.." && pwd)"
ENV_DIR="$PI_ROOT/env"

echo "[Setup] Pi root      : $PI_ROOT"
echo "[Setup] SmartGuide   : $SMARTGUIDE_DIR"
echo "[Setup] Virtual env  : $ENV_DIR"

# ---------------------------------------------------------------------------
# System packages
# ---------------------------------------------------------------------------
echo "=== Installing system packages ==="
apt-get update -y
apt-get install -y \
    python3-pip \
    python3-venv \
    hostapd \
    dnsmasq \
    git \
    libgl1 \
    libglib2.0-0

# ---------------------------------------------------------------------------
# Python virtual environment
# ---------------------------------------------------------------------------
if [ -d "$ENV_DIR" ]; then
  echo "[Setup] Reusing existing env at $ENV_DIR"
else
  echo "[Setup] Creating fresh venv at $ENV_DIR"
  python3 -m venv "$ENV_DIR"
fi

PYTHON="$ENV_DIR/bin/python"
PIP="$ENV_DIR/bin/pip"

echo "=== Installing Python dependencies (this may take a few minutes) ==="
"$PIP" install --upgrade pip
"$PIP" install -r "$SMARTGUIDE_DIR/requirements.txt"

echo "[Setup] Python packages installed in $ENV_DIR"

# ---------------------------------------------------------------------------
# WiFi hotspot
# ---------------------------------------------------------------------------
echo "=== Configuring WiFi hotspot ==="

systemctl stop hostapd dnsmasq 2>/dev/null || true

cat > /etc/hostapd/hostapd.conf << 'EOF'
interface=wlan0
driver=nl80211
ssid=SmartGuide-Device
hw_mode=g
channel=7
wmm_enabled=0
macaddr_acl=0
auth_algs=1
ignore_broadcast_ssid=0
wpa=2
wpa_passphrase=smartguide2025
wpa_key_mgmt=WPA-PSK
wpa_pairwise=TKIP
rsn_pairwise=CCMP
EOF

if ! grep -q "DAEMON_CONF=" /etc/default/hostapd; then
  echo 'DAEMON_CONF="/etc/hostapd/hostapd.conf"' >> /etc/default/hostapd
fi

cat > /etc/dnsmasq.conf << 'EOF'
interface=wlan0
dhcp-range=192.168.4.2,192.168.4.20,255.255.255.0,24h
EOF

if ! grep -q "interface wlan0" /etc/dhcpcd.conf 2>/dev/null; then
  cat >> /etc/dhcpcd.conf << 'EOF'
interface wlan0
    static ip_address=192.168.4.1/24
    nohook wpa_supplicant
EOF
fi

systemctl unmask hostapd
systemctl enable hostapd dnsmasq
systemctl start hostapd dnsmasq

echo "[Setup] Hotspot configured: SmartGuide-Device / smartguide2025"

# ---------------------------------------------------------------------------
# systemd service
# ---------------------------------------------------------------------------
echo "=== Configuring systemd autostart ==="

cat > /etc/systemd/system/smartguide.service << EOF
[Unit]
Description=SmartGuide Vision Pi Service
After=network.target

[Service]
Type=simple
User=pi
WorkingDirectory=$SMARTGUIDE_DIR
ExecStart=$PYTHON $SMARTGUIDE_DIR/main.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable smartguide
systemctl restart smartguide

echo ""
echo "=== Setup complete ==="
echo "Hotspot : SmartGuide-Device / smartguide2025"
echo "Pi IP   : 192.168.4.1"
echo "WS port : 8765"
echo "Service : systemctl status smartguide"
echo "Logs    : journalctl -u smartguide -f"
echo ""
echo "Manual run (without systemd):"
echo "  source $ENV_DIR/bin/activate"
echo "  cd $SMARTGUIDE_DIR"
echo "  python main.py"
