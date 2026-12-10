# ADM Interactive Display — Consolidated Project

This folder is the consolidated ADM application source for Raspberry Pi 5 and Slamtec RPLIDAR C1.

## Start the dashboard

From the project directory:

```bash
./run_adm.sh
```

Open the dashboard from a device on the same network:

- `http://<raspberry-pi-ip>:5000`
- LiDAR Monitor: `http://<raspberry-pi-ip>:5000/lidar`
- Display Monitor: `http://<raspberry-pi-ip>:5000/display`

The script expects an existing Python virtual environment at `.venv`. It deliberately does not create environments or install packages automatically.

## How the system behaves

The multi-person policy, idle content, clean transitions, configuration
recovery and logging are described in **[docs/behaviour.md](docs/behaviour.md)**.

## Measuring performance

Response time, false triggers and detection rate: see
**[docs/measurement_procedure.md](docs/measurement_procedure.md)** and
`python tools/measurements.py --help`.

## Setting up a new Pi

For a complete walkthrough from a blank SD card (Raspberry Pi Imager → OS →
LiDAR → calibration → start on boot), see **[SETUP.md](SETUP.md)**.

## Installing this package on the Pi

Extract on the Pi itself (or any Linux/macOS machine) so folder paths and the
executable permission on the LiDAR bridge are preserved:

```bash
unzip ADM_Interactive_Display_clean.zip -d ~/ADM_Display_review/
cd ~/ADM_Display_review/ADM_Interactive_Display
ls -l hardware/rplidar_sdk/output/Linux/Release/adm_lidar_bridge   # should show -rwxr-xr-x
```

If the bridge is not executable, run `chmod 755` on it. If it will not run on
your OS image, rebuild it with `./build_lidar_bridge.sh`.

When updating an existing installation, **keep your live `config/sites/`
folder** (zones, advertisements, and any `calibration.json`), and do not
overwrite it with the copies in this package.

## First-time Python setup

GStreamer and its Python bindings come from the OS, not pip:

```bash
sudo apt install python3-gi gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 \
    gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-libav
```

Create the venv **with `--system-site-packages`** so it can see those
bindings. A plain venv cannot import `gi`, and HDMI playback then fails for
every video:

```bash
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt pytest
python -c "import gi; gi.require_version('Gst', '1.0'); print('GStreamer OK')"
```

An existing venv can be fixed in place: set
`include-system-site-packages = true` in `.venv/pyvenv.cfg`.

ROS 2 is no longer required. The LiDAR is read through the bundled SDK bridge.

Application logs are written to the console (`journalctl -u adm-display`
when installed as a service) and to `logs/adm_display.log` (5 MB × 3,
rotated).

## Networking: Ethernet, venue Wi-Fi and installer hotspot

### Ethernet
Connect the Pi Ethernet port to the same LAN as the installer laptop. Find the Pi address with:

```bash
hostname -I
```

Then open `http://<pi-ip>:5000`.

### Existing Wi-Fi
Connect the Pi and laptop/tablet to the same Wi-Fi network. Find the Pi address using `hostname -I` or your router's DHCP client list, then open `http://<pi-ip>:5000`.

### Optional installer access point
The optional `install_adm_hotspot.sh` configures a password-protected NetworkManager access point. Review `HOTSPOT_SETUP.md` before running it. It requires NetworkManager to be active and managing the Wi-Fi interface. A single Wi-Fi radio may not provide both venue Wi-Fi uplink and an installer AP simultaneously; Ethernet is recommended during setup. Do not change Ubuntu's network renderer remotely without a recovery path.

## Site configuration and calibration

Site-specific configuration is stored under `config/sites/<site_id>/`. Each site has its own `site.json`, `zones.json`, advertisements and runtime configuration as applicable. Calibration code stores its reference map at:

`config/sites/<site_id>/calibration.json`

Calibration operations are distinct:

1. **Initial calibration**: if a site has no saved calibration, collect a clear-room reference map for that site.
2. **Sensor realignment**: if a saved map exists, align the moved sensor against that site's saved map. This must not replace the map or silently rewrite zones.
3. **Reference-map replacement**: a deliberate installer operation for a changed room layout, followed by zone review and validation.

Zone polygons and buffer distances are site-specific. Do not copy a calibration map between sites. Do not enable visitor-triggered playback until the room alignment and every zone overlay have been checked at the physical installation.

The Display Monitor calibration control is placed in its LiDAR Scan panel. The Display Monitor's embedded scan workspace currently links to the dedicated `/lidar` page for the actual live scan view; it does not fabricate scan data.

## Hardware and recovery

The project includes the RPLIDAR SDK and ADM bridge sources/binaries present in the source bundle. Confirm the configured serial device (normally `/dev/rplidar`), baud rate (C1: 460800), USB permissions and sensor power on the target Pi. Do not run multiple LiDAR readers simultaneously.

The reliability implementation includes bounded recovery and saved-map localisation logic. Hardware unplug/replug, power-loss recovery, venue Wi-Fi, HDMI and unattended-shift behaviour must be verified on the target installation.

## Tests

Run the active project tests only:

```bash
source .venv/bin/activate
python -m pytest -q tests
```

Do not run pytest recursively over historical backup folders; the consolidated package excludes those duplicate backups.

## Important limitations

- A 2-D RPLIDAR provides geometry, not semantic human identification. Validate detection thresholds and false positives in the actual room.
- No calibration reference maps were present in the uploaded site folders. Initial calibration is therefore required independently for each site before realignment is possible.
- The project has not been physically tested as part of this consolidation on the user's Raspberry Pi, sensor, HDMI display or venue network.
