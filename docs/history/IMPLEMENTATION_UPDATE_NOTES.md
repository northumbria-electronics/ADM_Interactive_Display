# ADM implementation update – recovery, calibration and installer hotspot

## What changed in this update

### LiDAR reconnection and recovery
- The active runtime checks for persistent scan loss.
- A single background recovery worker stops and restarts the existing SDK bridge object.
- A missing configured serial device is not repeatedly restarted; the runtime waits for the device.
- A unique matching USB serial adapter under `/dev/serial/by-id` can be resolved when `/dev/rplidar` is absent. Ambiguous matches are deliberately not guessed.
- Bridge termination must be confirmed before the node clears process references; this prevents launching a second bridge while an old child may still own the serial port.
- Scan counters/timestamps are reset on bridge start so stale scans cannot be mistaken for fresh recovery.
- Retries are bounded and use backoff/cooldown.
- After recovery, visitor tracking is reset and the saved room map is realigned before zone triggers resume.

### Room calibration and zone protection
- On boot with an existing calibration, the saved room map is loaded in a `localising` state.
- The first scans must align against the saved room map before visitor/zone processing is enabled.
- A scan that cannot be localised is not passed through to zone triggers.
- ICP coarse search now considers a full 360-degree range before refinement.
- The manual Display Monitor action is now accurately labelled **Realign moved sensor**. It preserves the saved reference map, zone polygons and buffer distances.
- The application does not silently replace a room map. Replacing a reference map after a major room-layout change needs a deliberate installer workflow and a review of zone coordinates.

### Static objects and visitor tracking
- The existing static-scene mask and temporal visitor confirmation remain in place.
- Track association now uses a capped short-horizon velocity prediction, reducing identity swaps when visitors cross or scan updates are delayed.
- The existing tests for stationary jitter, slow visitors and a visitor stopping remain.
- The LiDAR is geometric, not semantic: moving furniture or unusual objects can still resemble a person. Validate thresholds in the installed room; do not claim perfect human recognition from a 2-D LiDAR.

### Scheduled advertisements
- No scheduler timing or schedule configuration was changed in this update.
- Preserve the current schedule that stops at 18:00; the user's observed behaviour is consistent with the configured end time.
- Validate the next scheduled occurrence on the physical display after installation.

### Installer hotspot
- `install_adm_hotspot.sh` configures a password-protected NetworkManager AP on `wlan0` (or the interface supplied).
- Connect the laptop/tablet to the AP and open `http://192.168.4.1:5000`.
- The script deliberately refuses to change a system that does not already have active NetworkManager. It does not switch Ubuntu's network renderer automatically.
- A single Wi-Fi radio may not be able to provide both venue Wi-Fi uplink and installer AP at the same time. Ethernet is recommended during setup.

## Important installation procedure

1. Back up the live ADM project and site data on the Raspberry Pi.
2. Inspect `config/sites/<site_id>/zones.json` and the existing `calibration.json` before installation. Do not replace either file.
3. Install the updated source using the project's normal controlled update process.
4. Restart the ADM service.
5. Watch the LiDAR health page and Display Monitor calibration status.
6. If the sensor has moved, keep the room as clear as practical while status changes from `localising`/`aligning` to `ready`.
7. Confirm the sensor is aligned and that the existing zones overlay the correct physical areas before enabling public visitor-triggered playback.
8. Test a visitor walking through each zone, a visitor standing still, an empty room, and known stationary furniture.
9. Test USB disconnect/reconnect only with physical access to the Pi and display.
10. Configure the installer hotspot only after confirming NetworkManager owns the Wi-Fi interface and you have an alternative way back into the Pi.

## Not verified by software tests

The package has not been tested against the actual RPLIDAR C1, USB unplug/replug, venue Wi-Fi, laptop/tablet association, physical room geometry, HDMI output or a full unattended shift. Those checks are mandatory before production use.
