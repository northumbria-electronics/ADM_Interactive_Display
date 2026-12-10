# ADM Installer Hotspot

This optional setup creates a password-protected local Wi-Fi access point on the
Raspberry Pi so an installer can configure the site from a laptop or tablet.

## Requirements

- Raspberry Pi Wi-Fi adapter and driver support for Access Point (AP) mode.
- NetworkManager active and managing the Wi-Fi interface.
- ADM dashboard running and listening on `0.0.0.0:5000`.

The script intentionally does **not** replace Ubuntu's netplan/networkd setup or
install NetworkManager automatically. Some Ubuntu Server images use `systemd-networkd`;
changing the network renderer remotely can disconnect SSH. Confirm the network
stack and arrange local/ethernet access before changing it.

## Configure

From the ADM project directory:

```bash
chmod +x install_adm_hotspot.sh
sudo ./install_adm_hotspot.sh wlan0 ADM_Display
```

Enter a WPA2 password of at least 8 characters. Connect the installer laptop/tablet
to `ADM_Display`, then browse to:

`http://192.168.4.1:5000`

The ADM application service must already be running. The hotspot does not create
or start the dashboard service.

## Start and stop

```bash
# The Wi-Fi is named ADM_Display; its connection profile on the Pi is ADM-Installer.
sudo nmcli connection up ADM-Installer
sudo nmcli connection down ADM-Installer
```

The connection is configured not to autoconnect. This avoids unexpectedly
replacing the normal Wi-Fi connection at every boot. An installer can enable
autoconnect only after confirming the site's networking requirements.

## Important network limitation

A single Wi-Fi adapter generally cannot be assumed to maintain an uplink to the
venue Wi-Fi and provide an independent access point simultaneously. The Pi may
lose its normal Wi-Fi connection while the installer hotspot is active. Use
Ethernet for internet/SSH during installation where possible.

## Security

Use a unique password at each site, restrict dashboard access to the trusted
installer network, and do not expose the installer dashboard directly to the
public internet. The current project dashboard does not provide a complete
installer login system; hotspot WPA2 is network access control, not application
authentication.
