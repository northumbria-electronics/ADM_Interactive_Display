#!/usr/bin/env bash
set -euo pipefail

# Configure the ADM installer Wi-Fi access point.
# The brief assumes no site network: installers commission the system by
# joining this Wi-Fi from a laptop, tablet or phone (brief 7.3.2). By default
# the hotspot starts at every boot; pass --manual to start it only on demand.
# Usage: sudo ./install_adm_hotspot.sh [--manual] [interface] [SSID]
AUTOCONNECT="yes"
if [[ "${1:-}" == "--manual" ]]; then
  AUTOCONNECT="no"
  shift
fi
IFACE="${1:-wlan0}"
SSID="${2:-ADM_Display}"
CON_NAME="ADM-Installer"
AP_ADDRESS="192.168.4.1/24"

if [[ "${EUID}" -ne 0 ]]; then
  echo "Please run with sudo: sudo $0 [--manual] [interface] [SSID]" >&2
  exit 1
fi

if ! command -v nmcli >/dev/null 2>&1; then
  echo "NetworkManager/nmcli is not installed. This script will not replace netplan or networkd automatically."
  echo "Install and configure NetworkManager deliberately for this Pi image, then rerun this script."
  exit 2
fi

if ! systemctl is-active --quiet NetworkManager; then
  echo "NetworkManager is not active. Start it and confirm it manages ${IFACE} before continuing."
  exit 2
fi

if ! nmcli -t -f DEVICE device status | grep -Fxq "${IFACE}"; then
  echo "Wi-Fi interface ${IFACE} was not found."
  nmcli device status
  exit 2
fi

# A fresh Raspberry Pi OS Lite install keeps Wi-Fi switched off until a Wi-Fi
# country is set (it shows as "unavailable"). Unblock it and set the country
# if none is set (WIFI_COUNTRY overrides the default GB).
rfkill unblock wifi 2>/dev/null || true
if command -v raspi-config >/dev/null 2>&1; then
  CURRENT_COUNTRY="$(raspi-config nonint get_wifi_country 2>/dev/null || true)"
  if [[ -z "${CURRENT_COUNTRY}" || "${CURRENT_COUNTRY}" == "00" ]]; then
    raspi-config nonint do_wifi_country "${WIFI_COUNTRY:-GB}" \
      && echo "Wi-Fi country set to ${WIFI_COUNTRY:-GB}."
    # Setting the country edits /boot/firmware/cmdline.txt; flush it to the
    # drive so a power cut cannot leave the file empty.
    sync
  fi
fi
for _ in $(seq 1 15); do
  STATE="$(nmcli -t -f DEVICE,STATE device status | awk -F: -v d="${IFACE}" '$1 == d {print $2}')"
  [[ "${STATE}" != "unavailable" ]] && break
  sleep 1
done
if [[ "${STATE}" == "unavailable" ]]; then
  echo "Wi-Fi ${IFACE} is still unavailable (switched off or blocked)."
  echo "Check with: rfkill list ; nmcli device status"
  exit 2
fi

if ! nmcli -f WIFI-PROPERTIES.AP device show "${IFACE}" | grep -q 'yes'; then
  echo "The Wi-Fi adapter/driver does not report AP mode support for ${IFACE}."
  exit 2
fi

read -r -s -p "Set Wi-Fi password (minimum 8 characters): " WIFI_PASSWORD
echo
if [[ ${#WIFI_PASSWORD} -lt 8 ]]; then
  echo "Password must contain at least 8 characters." >&2
  exit 2
fi

nmcli connection delete "${CON_NAME}" >/dev/null 2>&1 || true
nmcli connection add \
  type wifi \
  ifname "${IFACE}" \
  con-name "${CON_NAME}" \
  ssid "${SSID}" \
  802-11-wireless.mode ap \
  802-11-wireless.band bg \
  802-11-wireless.channel 6 \
  wifi-sec.key-mgmt wpa-psk \
  wifi-sec.psk "${WIFI_PASSWORD}" \
  ipv4.method shared \
  ipv4.addresses "${AP_ADDRESS}" \
  ipv6.method ignore \
  connection.autoconnect "${AUTOCONNECT}" \
  connection.autoconnect-priority 100

nmcli connection up "${CON_NAME}"

echo
echo "ADM installer hotspot is active."
echo "SSID: ${SSID}"
echo "Pi address: http://192.168.4.1:5000"
echo "Connect a laptop/tablet to this Wi-Fi, then open the address above."
if [[ "${AUTOCONNECT}" == "yes" ]]; then
  echo "It will start automatically at every boot."
else
  echo "It will NOT start at boot. Start it with: sudo nmcli connection up ${CON_NAME}"
fi
echo "To stop it now: sudo nmcli connection down ${CON_NAME}"
echo "To stop it starting at boot: sudo nmcli connection modify ${CON_NAME} connection.autoconnect no"
echo "Note: while it is on, wlan0 cannot also join another Wi-Fi network (Ethernet still works)."
