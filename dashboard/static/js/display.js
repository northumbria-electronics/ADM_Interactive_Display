/* ADM Display Monitor - view navigation, playback preview and site calibration */
"use strict";
(() => {
    const POLL_MS = 1500;
    const $ = (id) => document.getElementById(id);
    const viewCopy = {
        hdmi: ["HDMI Output", "Check the Raspberry Pi display connection and ADM output state."],
        lidar: ["LiDAR Scan", "Live room scan visualisation from the connected RPLIDAR sensor."],
        zones: ["Zone View", "Room geometry, site-specific zone polygons and buffer regions."],
        tracking: ["Zone Tracking", "Visitor positions, track identifiers and zone entry/exit events."],
        video: ["Video Playback", "Browser preview of the active ADM media item."],
        ads: ["Advertisement Preview", "Inspect the active media and its zone/visitor trigger details."]
    };

    let requestActive = false;
    let currentUrl = null;
    let lastPlaying = false;
    let calibrationStatus = "unknown";
    let calibrationRequestActive = false;
    let calibrationMapKey = null;

    function setStatus(el, text, kind = "") {
        if (!el) return;
        el.textContent = text;
        el.className = "dm-status" + (kind ? " " + kind : "");
    }

    function selectView(name) {
        if (!viewCopy[name]) return;
        document.querySelectorAll(".dm-view-button").forEach(b => {
            const active = b.dataset.view === name;
            b.classList.toggle("active", active);
            b.setAttribute("aria-pressed", active ? "true" : "false");
        });
        document.querySelectorAll(".dm-view-panel").forEach(p => {
            p.hidden = p.dataset.panel !== name;
        });
        if ($("dmViewTitle")) $("dmViewTitle").textContent = viewCopy[name][0];
        if ($("dmViewDescription")) $("dmViewDescription").textContent = viewCopy[name][1];
        setStatus($("dmViewStatus"), name === "hdmi" ? "Diagnostics" : "Preview workspace");
        if (name === "lidar") refreshCalibration();
    }

    document.querySelectorAll(".dm-view-button").forEach(b =>
        b.addEventListener("click", () => selectView(b.dataset.view))
    );

    $("dmFullscreen")?.addEventListener("click", async () => {
        const stage = $("dmVisualStage");
        if (!stage) return;
        try {
            if (!document.fullscreenElement) await stage.requestFullscreen();
            else await document.exitFullscreen();
        } catch (e) {
            $("displayMonitor")?.classList.toggle("dm-fullscreen");
        }
    });

    function updateCalibrationMap(c) {
        const panel = $("calibrationMapPanel");
        const image = $("calibrationMapImage");
        const message = $("calibrationMapMessage");
        if (!panel || !image) return;

        const hasReference = Number(c.reference_points || 0) >= 30;
        panel.hidden = !hasReference;

        if (!hasReference) {
            image.hidden = true;
            calibrationMapKey = null;
            return;
        }

        // Request the preview once per site/map. Previously a failed load
        // left the "loaded" flag false, so the image was re-requested on
        // every 1.5 s poll indefinitely.
        const mapKey = `${c.site_id || ""}|${c.reference_points || 0}`;
        if (calibrationMapKey !== mapKey) {
            calibrationMapKey = mapKey;
            const site = encodeURIComponent(String(c.site_id || "site"));
            image.onload = () => {
                image.hidden = false;
                if (message) message.hidden = true;
            };
            image.onerror = () => {
                image.hidden = true;
                if (message) {
                    message.hidden = false;
                    message.textContent = "The numerical room reference is saved, but its SVG preview is not currently available.";
                }
            };
            image.src = `/api/display/calibration/map?site=${site}&v=${Date.now()}`;
        }
    }

    function updateCalibrationControls(c) {
        const initialButton = $("calibrationInitialStart");
        const realignButton = $("calibrationRealign");
        const available = c.available !== false;
        const busy = calibrationRequestActive ||
            ["calibrating", "aligning", "localising"].includes(calibrationStatus);
        const hasReference = Number(c.reference_points || 0) >= 30;
        const captureStarted = Boolean(c.initial_capture_started);

        if (initialButton) {
            initialButton.disabled = !available || busy || hasReference;
            initialButton.textContent = hasReference
                ? "Room Map Already Saved"
                : captureStarted ? "Initial Calibration Running" : "Start Initial Room Calibration";
        }
        const replaceButton = $("calibrationReplace");
        if (replaceButton) {
            replaceButton.disabled = !available || !hasReference || calibrationRequestActive || captureStarted;
        }
        if (realignButton) {
            realignButton.disabled = !available || !hasReference || busy;
            realignButton.textContent = calibrationStatus === "ready"
                ? "Realign Sensor" : "Realign Sensor Against Saved Map";
        }
    }

    function updateCalibrationProgress(c) {
        const collected = Math.max(0, Number(c.calibration_scans_collected || 0));
        const required = Math.max(1, Number(c.calibration_scans_required || 10));
        const percent = Math.min(100, Math.round((collected / required) * 100));
        const bar = $("calibrationProgressBar");
        const text = $("calibrationProgressText");
        if (bar) bar.style.width = `${percent}%`;
        if (text) text.textContent = `${collected} / ${required} scans`;

        const summary = $("calibrationSummary");
        if (summary) {
            if (c.available === false) {
                summary.textContent = c.message || "ADM runtime is stopped. Start ADM before calibration.";
            } else {
                const reason = c.reason || "No additional calibration information.";
                summary.textContent = `${c.status || "unknown"} — ${reason}`;
            }
        }
    }

    async function refreshCalibration() {
        try {
            const r = await fetch("/api/display/calibration", {
                cache: "no-store",
                headers: { "Accept": "application/json" }
            });
            if (!r.ok) throw new Error(`Calibration status HTTP ${r.status}`);
            const c = await r.json();
            calibrationStatus = c.status || "unknown";
            updateCalibrationProgress(c);
            updateCalibrationControls(c);
            updateCalibrationMap(c);
        } catch (error) {
            const summary = $("calibrationSummary");
            if (summary) summary.textContent = "Unable to retrieve calibration status. Check that ADM is running.";
            if ($("calibrationInitialStart")) $("calibrationInitialStart").disabled = true;
            if ($("calibrationRealign")) $("calibrationRealign").disabled = true;
            if ($("calibrationReplace")) $("calibrationReplace").disabled = true;
            console.warn("ADM calibration status unavailable:", error);
        }
    }

    async function postCalibration(url, confirmation) {
        if (calibrationRequestActive) return;
        if (!window.confirm(confirmation)) return;

        calibrationRequestActive = true;
        if ($("calibrationInitialStart")) $("calibrationInitialStart").disabled = true;
        if ($("calibrationRealign")) $("calibrationRealign").disabled = true;
        if ($("calibrationReplace")) $("calibrationReplace").disabled = true;
        const summary = $("calibrationSummary");
        if (summary) summary.textContent = "Sending calibration request…";
        let failure = null;

        try {
            const response = await fetch(url, {
                method: "POST",
                cache: "no-store",
                headers: { "Accept": "application/json" }
            });
            const data = await response.json().catch(() => ({}));
            if (!response.ok) {
                throw new Error(data.detail || data.message || `Calibration request failed (HTTP ${response.status})`);
            }
            if (summary) summary.textContent = data.reason || "Calibration request accepted.";
        } catch (error) {
            failure = error.message;
        } finally {
            calibrationRequestActive = false;
            await refreshCalibration();
            // refreshCalibration rewrites the summary; keep a rejection
            // (e.g. HTTP 409 "map already exists") visible to the installer.
            if (failure && summary) summary.textContent = failure;
        }
    }

    $("calibrationInitialStart")?.addEventListener("click", () => {
        postCalibration(
            "/api/display/calibration/initial/start",
            "Start initial room calibration for this site? The room must be empty. Thirty clear-room scans (about 3 seconds) will be collected to create the permanent reference map; stay out of the sensor’s view until it finishes. Existing zone polygons will not be changed."
        );
    });

    $("calibrationRealign")?.addEventListener("click", () => {
        postCalibration(
            "/api/display/calibration/realign",
            "Realign the LiDAR sensor against the saved room reference map? This updates the sensor pose only. It will not replace the reference map or change zone polygons."
        );
    });

    $("calibrationReplace")?.addEventListener("click", () => {
        postCalibration(
            "/api/display/calibration/replace",
            "Replace this site's room map? Use this only if the sensor has been moved for good (new position, height or room). The current map is kept as a backup and zones are not changed. Afterwards, clear the room and start initial room calibration."
        );
    });

    function renderConnectors(connectors) {
        const target = $("hdmiConnectors");
        if (!target) return;
        if (!Array.isArray(connectors) || !connectors.length) {
            target.textContent = "No HDMI connector status files were found.";
            return;
        }
        target.replaceChildren();
        connectors.forEach(item => {
            const row = document.createElement("div");
            row.className = "dm-connector";
            const name = document.createElement("span");
            name.textContent = item.connector || "Display connector";
            const state = document.createElement("strong");
            state.textContent = item.status || "Unknown";
            row.append(name, state);
            target.append(row);
        });
    }

    function setText(id, value) {
        const el = $(id);
        if (el) el.textContent = value === null || value === undefined || value === "" ? "—" : String(value);
    }

    function stopPreview(message) {
        const video = $("admBrowserPreview");
        const placeholder = $("previewPlaceholder");
        if (video) {
            video.pause();
            video.removeAttribute("src");
            video.load();
            video.hidden = true;
        }
        if (placeholder) {
            placeholder.hidden = false;
            const small = placeholder.querySelector("small");
            if (small && message) small.textContent = message;
        }
        currentUrl = null;
        lastPlaying = false;
    }

    async function updatePreview(data) {
        const video = $("admBrowserPreview");
        const placeholder = $("previewPlaceholder");
        // Keep the dashboard preview available even when HDMI is connected.
        // It remains separate HTML5 playback and is not synchronised to HDMI.
        const available = data.runtime_running && data.preview_available && Boolean(data.video_url);
        if (!available) {
            stopPreview(data.hdmi_connected
                ? "HDMI is connected; no separate browser preview media is currently available."
                : "The preview will appear when ADM reports an available MP4.");
            setStatus($("previewState"), data.hdmi_connected ? "No browser media" : "No active video");
            return;
        }
        if (!video || !placeholder) return;
        placeholder.hidden = true;
        video.hidden = false;
        if (currentUrl !== data.video_url) {
            currentUrl = data.video_url;
            video.src = currentUrl;
            video.load();
        }
        if (data.playing && !lastPlaying) {
            try {
                await video.play();
            } catch (e) {
                setStatus($("previewState"), "Press play", "warn");
            }
        } else if (!data.playing && lastPlaying) {
            video.pause();
        }
        lastPlaying = Boolean(data.playing);
        setStatus(
            $("previewState"),
            data.playing ? "Confirmed playing"
                : data.playback_status === "queued" ? "Queued / waiting"
                    : "Preview ready",
            data.playing ? "ok" : "warn"
        );
    }

    async function refresh() {
        if (requestActive) return;
        requestActive = true;
        try {
            const response = await fetch("/api/display/status", {
                cache: "no-store",
                headers: { "Accept": "application/json" }
            });
            if (!response.ok) throw new Error("HTTP " + response.status);
            const data = await response.json();

            setText("hdmiState", data.hdmi_connected ? "Connected" : "Disconnected");
            setText("runtimeState", data.runtime_running ? "Running" : "Stopped");
            setText("playbackState", data.playback_status || "Unknown");
            setText("outputMode", data.video_output_mode || "Unknown");

            const eventLabel = data.event_type === "scheduled_ad"
                ? "Scheduled advertisement"
                : data.event_type === "visitor_triggered"
                    ? "Visitor-triggered advertisement"
                    : "No active event";
            const ad = data.advertisement || {};
            const scheduleLabel = ad.schedule_mode === "interval"
                ? `Every ${ad.interval_minutes || "—"} minutes (${ad.start_time || "—"}–${ad.end_time || "—"})`
                : ad.schedule_mode === "specific_times"
                    ? `Specific times: ${(ad.times || []).join(", ")}`
                    : "—";
            const nextRunLabel = ad.next_run
                ? new Date(ad.next_run).toLocaleString()
                : "Not scheduled";
            const playback = data.playback || {};

            setText("mediaName", data.video_filename);
            setText("zoneName", data.zone_id);
            setText("trackId", data.track_id);
            setText("eventType", eventLabel);
            setText("adName", ad.name);
            setText("adSchedule", scheduleLabel);
            setText("adNextRun", nextRunLabel);
            setText("adStartedCount", playback.started_count ?? 0);
            setText("adCompletedCount", playback.completed_count ?? 0);
            setText("adFailedCount", playback.failed_count ?? 0);
            setText("videoMediaName", data.video_filename);
            setText("videoEventType", eventLabel);
            setText("videoZoneName", data.zone_id);
            setText("videoTrackId", data.track_id);

            setStatus(
                $("dmViewStatus"),
                data.runtime_running ? "ADM Core online" : "ADM Core stopped",
                data.runtime_running ? "ok" : "warn"
            );
            const note = $("hdmiNote");
            if (note) note.textContent = data.note || "";
            renderConnectors(data.connectors);
            await updatePreview(data);
            await refreshCalibration();
        } catch (error) {
            setStatus($("dmViewStatus"), "Status unavailable", "error");
            setStatus($("previewState"), "Status unavailable", "error");
            setText("runtimeState", "Unable to retrieve display status");
            console.error("ADM Display Monitor update failed:", error);
        } finally {
            requestActive = false;
        }
    }

    selectView("hdmi");
    refresh();
    window.setInterval(refresh, POLL_MS);
})();