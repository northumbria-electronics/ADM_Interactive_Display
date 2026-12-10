# ADM Interactive Display — setup from a blank SD card

You need: a Raspberry Pi 5, a microSD card (32 GB or more), a PC with a
card reader, the RPLIDAR C1 with its USB cable, an HDMI screen, and a network
connection (Ethernet is recommended during setup). This guide uses hostname
`admdisplay` and user `adm_display`. If you choose different ones,
substitute them throughout.

> **Reusing the old Pi's SD card?** Back up your live data first, from your PC:
> `scp -r adm_display@admdisplay.local:~/ADM_Display_review/ADM_Display/config/sites ./sites_backup`
> `scp -r adm_display@admdisplay.local:~/ADM_Display_review/ADM_Display/videos ./videos_backup`

## 1. Write the SD card with Raspberry Pi Imager

1. Install Raspberry Pi Imager from https://www.raspberrypi.com/software/ and open it.
2. **Device:** Raspberry Pi 5.
3. **Operating system:** *Raspberry Pi OS (other) → Raspberry Pi OS Lite
   (64-bit)*. Lite has no desktop; the full-screen display runs on its own in
   a minimal kiosk (cage and Chromium), set up in step 5. (The desktop version
   also works: `install_kiosk.sh` detects it.)
4. **Storage:** your microSD card. Everything on it will be erased.
5. **Customisation:**
   - Hostname: `admdisplay`
   - Localisation: time zone `Europe/London`, keyboard `gb`. The time zone
     matters because scheduled adverts run on local time.
   - User: `adm_display` and a password you will remember
   - Wi-Fi: optional (Ethernet is more reliable for setup)
   - Remote access: **enable SSH** with password authentication
6. Write the card, wait for verification, then eject it.

## 2. First boot

1. Insert the card. Connect the HDMI screen, Ethernet, the LiDAR (USB), and
   power last. Allow a few minutes for the first boot.
2. From your PC (Windows Terminal or PowerShell):
   ```
   ssh adm_display@admdisplay.local
   ```
   If the name isn't found, use the Pi's IP address from your router. If SSH
   isn't enabled, plug a keyboard into the Pi and finish setup on screen
   (some Imager versions occasionally skip customisation settings).
3. Update the system and reboot:
   ```bash
   sudo apt update && sudo apt full-upgrade -y
   sudo reboot
   ```
   (Automatic login and screen settings are done by `install_kiosk.sh` in
   step 5.)

## 3. Install ADM

1. Copy the package from your PC:
   ```
   scp ADM_Interactive_Display_clean.zip adm_display@admdisplay.local:~/
   ```
2. On the Pi:
   ```bash
   cd ~
   sudo apt install -y unzip
   unzip ADM_Interactive_Display_clean.zip
   cd ADM_Interactive_Display
   ```
3. If you backed up an old installation, copy the backups over from your PC
   (`scp -r sites_backup videos_backup adm_display@admdisplay.local:~/`),
   then restore them on the Pi:
   ```bash
   cp -a ~/sites_backup/. config/sites/
   cp -n ~/videos_backup/* videos/
   ```
4. System packages:
   ```bash
   sudo apt install -y python3-venv
   ```
   Optional: GStreamer, used only if `VIDEO_OUTPUT_MODE` in
   `config/settings.py` is changed from the default `"browser"` to
   `"gstreamer"` or `"auto"`. The kiosk display does not need it.
   ```bash
   sudo apt install -y python3-gi gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 \
       gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-libav
   ```
5. Python environment. Keep the `--system-site-packages` flag:
   ```bash
   cd ~/ADM_Interactive_Display
   python3 -m venv --system-site-packages .venv
   source .venv/bin/activate
   pip install --upgrade pip
   pip install -r requirements.txt pytest
   python -m pytest -q tests
   ```
   Expect `67 passed`. Without the optional GStreamer packages, expect
   `66 passed, 1 skipped` (the skipped test needs GStreamer).

## 4. Connect the LiDAR

1. Confirm the Pi sees the sensor:
   ```bash
   lsusb | grep -i "10c4:ea60"
   ```
   You should see a Silicon Labs CP210x line. If not, check the cable and
   that the sensor has power.
2. Give it a fixed name, `/dev/rplidar`, which is what ADM expects:
   ```bash
   echo 'SUBSYSTEM=="tty", ATTRS{idVendor}=="10c4", ATTRS{idProduct}=="ea60", SYMLINK+="rplidar", GROUP="dialout", MODE="0660"' | sudo tee /etc/udev/rules.d/99-rplidar.rules
   sudo udevadm control --reload-rules && sudo udevadm trigger
   ls -l /dev/rplidar
   groups | grep -q dialout && echo "dialout OK" || sudo usermod -aG dialout $USER
   ```
   If the last line added you to `dialout`, log out and SSH in again.
3. Test the sensor on its own. Readings should scroll; stop with Ctrl+C:
   ```bash
   hardware/rplidar_sdk/output/Linux/Release/ultra_simple --channel --serial /dev/rplidar 460800
   ```
   If the program won't start, rebuild it for this OS:
   `sudo apt install -y build-essential && ./build_lidar_bridge.sh`

## 5. Start ADM and the display on boot

1. Mount the LiDAR in its final position. Calibration is tied to where it sits.
2. Make ADM start automatically, and turn the Pi's screen into the display:
   ```bash
   cd ~/ADM_Interactive_Display
   ./install_adm_service.sh
   ./install_kiosk.sh
   sudo reboot
   ```
   `install_kiosk.sh` installs cage and Chromium, logs in automatically on
   the screen only (SSH is unaffected), and hides boot messages and the
   cursor. After the reboot, the screen shows only the ADM display. It stays
   black until content is set in step 6.
3. To watch the log at any time:
   ```bash
   journalctl -u adm-display -f
   ```
   There is also a copy in `logs/adm_display.log`.

## 6. Commission the site (from a laptop, tablet or phone)

Open `http://admdisplay.local:5000` (or `http://192.168.4.1:5000` when using
the installer hotspot from step 7).

1. **Setup Wizard:** choose your site, or create one.
2. **Calibrate:** Display Monitor → LiDAR Scan. Clear the room, click
   **Start Initial Room Calibration**, and stay out until it says *ready*.
   If you restored a site that already had a calibration, it localises by
   itself instead.
3. **Media Manager:** upload your MP4 videos (and any images for adverts or
   the idle screen).
4. **Idle Screen:** choose what plays while the area is empty.
5. **Zone Editor:** draw each zone on the floor plan and choose its video.
6. **Scheduled Advertisements (optional):** make each one's interval longer
   than its video.
7. **Check:** Display Monitor → Zone View: the zones should line up with the
   real floor. Walk into each zone: its video should replace the idle content
   immediately and play to the end even if you walk out, then the idle
   content returns.

## 7. Installer Wi-Fi (for sites with no network)

On site there is usually no network to join. Make the Pi create its own
Wi-Fi so an installer can reach the dashboard from any device:

```bash
cd ~/ADM_Interactive_Display
sudo ./install_adm_hotspot.sh
```

Choose a password when asked (at least 8 characters, different at each
site). The **ADM_Display** network then starts at every boot. Join it and
open `http://192.168.4.1:5000`. Ethernet keeps working alongside it. Use
`sudo ./install_adm_hotspot.sh --manual` instead if it should only start on
demand.

## 8. Final checks

- Walk through every zone. Each video should play once and the next queued
  one should follow, with no black screen or desktop visible between items.
- Leave the area empty: the idle content should play.
- Turn the screen off and on during a video. The queue should carry on.
- Unplug and replug the LiDAR. It should recover within about 30 seconds.
- Switch the power off and on. Everything should come back without anyone
  touching it.

## If something goes wrong

- **The screen stays black or shows a login prompt after a reboot:** check
  that ADM is running (`systemctl status adm-display`): the display waits for
  ADM before it appears. Then check `tail -5 ~/.profile` shows the "ADM kiosk"
  block, and that `cage` and `chromium` are installed (`dpkg -s cage chromium`).
  To see why cage stopped, log in on the Pi's screen and run
  `cage -s -- ~/ADM_Interactive_Display/kiosk.sh` by hand.
- **"GStreamer bindings (gi) are not importable"** (only shown when the
  GStreamer output is selected): install the optional GStreamer packages from
  section 3, and check the venv was created with `--system-site-packages`.
- **The Pi stops at an `(initramfs)` prompt with "ALERT! /dev/mmcblk0p2 does
  not exist":** `cmdline.txt` on the boot partition is empty, usually after a
  power cut while it was being changed. Put the drive in a PC, open
  `cmdline.txt` on the **bootfs** drive and put back a single line such as
  `console=serial0,115200 console=tty1 root=/dev/sda2 rootfstype=ext4
  fsck.repair=yes rootwait quiet loglevel=1 logo.nologo
  vt.global_cursor_default=0 consoleblank=0` (use `/dev/mmcblk0p2` for a
  microSD card). Use a proper 5 A supply to prevent it.
- **Visitors are not detected and LiDAR Scan says "recalibration required":**
  the live scan has not matched the saved room map for 15 s. If the sensor
  was only touched or blocked, ADM recovers by itself within a few seconds of
  the view clearing. If it was nudged, click **Realign Sensor Against Saved
  Map** with nobody near it. If it was moved for good (new height, position or
  room), click **Replace Room Map**, then **Start Initial Room Calibration**
  with the room empty, and check the zones in Zone View.
- **Visitor tracks appear in an empty room, or a zone triggers by itself:**
  usually fixed objects (chair or desk legs) that were not in the room map.
  After updating to this version, click **Replace Room Map** and calibrate
  again (30 scans, about 3 s, with nobody in view). Keep zones at least
  0.4 m clear of walls, desks and seating. Check with the room empty:
  `python tools/measurements.py false-triggers --from "…" --to "…"`.
- **Mount the sensor at about 0.5 to 0.9 m, level.** On the floor it sees
  ankles and furniture legs rather than people, so detection is unreliable
  and furniture appears as visitor tracks.
- **The ADM_Display Wi-Fi does not appear:** run `nmcli device status`. If
  `wlan0` is "unavailable", the Wi-Fi is switched off:
  `sudo raspi-config nonint do_wifi_country GB`, `sudo rfkill unblock wifi`,
  then `sudo nmcli connection up ADM-Installer`.
- **LiDAR "device not present":** check `ls -l /dev/rplidar` and section 4.
- **Using a separate screen device (smart TV, tablet or PC browser) instead
  of the Pi's own screen:** the display is a web page, so open
  `http://admdisplay.local:5000/public-display` on that device in full-screen
  mode.
