(() => {
    "use strict";

    const API = "";
    const canvas = document.getElementById("zoneCanvas");
    if (!canvas) return;

    const ctx = canvas.getContext("2d");
    const el = (id) => document.getElementById(id);
    const BASE_RANGE_M = 5;
    const SCAN_POLL_MS = 100;

    const state = {
        siteId: null,
        coordinateFrame: "laser",
        zones: [],
        selectedId: null,
        drawing: false,
        draftPoints: [],
        scanPoints: [],
        scanAvailable: false,
        scanReceiving: false,
        scanCount: 0,
        scanRate: 0,
        scanTimestamp: null,
        scanError: null,
        zoom: 1,
        pixelRatio: window.devicePixelRatio || 1,
        pollTimer: null,
        pollInProgress: false,
        selectedMedia: null,
        mediaItems: []
    };

    function status(message, type = "") {
        const node = el("zoneStatus");
        node.textContent = message;
        node.className = `zone-status ${type}`;
    }

    async function request(path, options = {}) {
        const response = await fetch(`${API}${path}`, {
            headers: { "Content-Type": "application/json", ...(options.headers || {}) },
            cache: "no-store",
            ...options
        });
        const body = await response.json().catch(() => ({}));
        if (!response.ok) {
            const detail = body.detail || body.message || `HTTP ${response.status}`;
            throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
        }
        return body;
    }

    function dimensions() {
        const rect = canvas.getBoundingClientRect();
        return { width: rect.width, height: rect.height };
    }

    // Match the LiDAR Monitor: origin at canvas centre, +X right, +Y up,
    // and one equal scale for both axes (no geometric distortion).
    function pixelsPerMetre() {
        const { width, height } = dimensions();
        return (Math.min(width, height) / (2 * BASE_RANGE_M)) * state.zoom;
    }

    function worldToCanvas(point) {
        const { width, height } = dimensions();
        const scale = pixelsPerMetre();
        return [width / 2 + point[0] * scale, height / 2 - point[1] * scale];
    }

    function canvasToWorld(x, y) {
        const { width, height } = dimensions();
        const scale = pixelsPerMetre();
        if (!scale) return [0, 0];
        return [
            Number(((x - width / 2) / scale).toFixed(3)),
            Number(((height / 2 - y) / scale).toFixed(3))
        ];
    }

    function visibleBounds() {
        const { width, height } = dimensions();
        const scale = pixelsPerMetre();
        const halfW = width / (2 * scale);
        const halfH = height / (2 * scale);
        return { minX: -halfW, maxX: halfW, minY: -halfH, maxY: halfH };
    }

    function resizeCanvas() {
        const rect = canvas.getBoundingClientRect();
        const ratio = window.devicePixelRatio || 1;
        canvas.width = Math.max(1, Math.round(rect.width * ratio));
        canvas.height = Math.max(1, Math.round(rect.height * ratio));
        ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
        state.pixelRatio = ratio;
        draw();
    }

    function drawGrid() {
        const { width, height } = dimensions();
        const bounds = visibleBounds();
        ctx.fillStyle = "#08121a";
        ctx.fillRect(0, 0, width, height);

        ctx.lineWidth = 1;
        ctx.font = "11px sans-serif";
        ctx.textBaseline = "alphabetic";

        for (let x = Math.ceil(bounds.minX); x <= bounds.maxX; x += 1) {
            const [px] = worldToCanvas([x, 0]);
            ctx.strokeStyle = x === 0 ? "#597180" : "#1b2b36";
            ctx.beginPath(); ctx.moveTo(px, 0); ctx.lineTo(px, height); ctx.stroke();
            if (px > 24 && px < width - 24) {
                ctx.fillStyle = "#8195a2";
                ctx.textAlign = "center";
                ctx.fillText(String(x), px, height - 8);
            }
        }

        for (let y = Math.ceil(bounds.minY); y <= bounds.maxY; y += 1) {
            const [, py] = worldToCanvas([0, y]);
            ctx.strokeStyle = y === 0 ? "#597180" : "#1b2b36";
            ctx.beginPath(); ctx.moveTo(0, py); ctx.lineTo(width, py); ctx.stroke();
            if (py > 14 && py < height - 14) {
                ctx.fillStyle = "#8195a2";
                ctx.textAlign = "left";
                ctx.fillText(String(y), 7, py - 4);
            }
        }

        ctx.fillStyle = "#a9bac5";
        ctx.textAlign = "right";
        ctx.fillText("X (m)", width - 10, height - 8);
        ctx.save();
        ctx.translate(12, 14);
        ctx.rotate(-Math.PI / 2);
        ctx.textAlign = "left";
        ctx.fillText("Y (m)", 0, 0);
        ctx.restore();

        // Sensor origin, matching the LiDAR Monitor's (0, 0) position.
        const [ox, oy] = worldToCanvas([0, 0]);
        ctx.beginPath();
        ctx.arc(ox, oy, 4, 0, Math.PI * 2);
        ctx.fillStyle = "#ff6666";
        ctx.fill();
        ctx.strokeStyle = "#ffe1e1";
        ctx.lineWidth = 1;
        ctx.stroke();
    }

    function drawScan() {
        if (!state.scanPoints.length) return;
        ctx.fillStyle = "#42e58b";
        for (const point of state.scanPoints) {
            if (!Array.isArray(point) || point.length < 2) continue;
            const x = Number(point[0]);
            const y = Number(point[1]);
            if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
            const [sx, sy] = worldToCanvas([x, y]);
            ctx.beginPath();
            ctx.arc(sx, sy, 1.8, 0, Math.PI * 2);
            ctx.fill();
        }
    }

    function drawPolygon(points, color, selected, dashed = false) {
        if (!Array.isArray(points) || points.length === 0) return;
        const screen = points.map(worldToCanvas);
        ctx.beginPath();
        ctx.moveTo(screen[0][0], screen[0][1]);
        screen.slice(1).forEach(p => ctx.lineTo(p[0], p[1]));
        if (points.length >= 3 && !dashed) ctx.closePath();
        ctx.fillStyle = `${color}25`;
        if (points.length >= 3 && !dashed) ctx.fill();
        ctx.strokeStyle = color;
        ctx.lineWidth = selected ? 3 : 2;
        ctx.setLineDash(dashed ? [7, 5] : []);
        ctx.stroke();
        ctx.setLineDash([]);
        screen.forEach((p, index) => {
            ctx.beginPath();
            ctx.arc(p[0], p[1], selected ? 5 : 3.5, 0, Math.PI * 2);
            ctx.fillStyle = color;
            ctx.fill();
            if (dashed) {
                ctx.fillStyle = "#f4f7f9";
                ctx.font = "10px sans-serif";
                ctx.textAlign = "left";
                ctx.fillText(String(index + 1), p[0] + 7, p[1] - 7);
            }
        });
    }

    function draw() {
        const { width, height } = dimensions();
        if (!width || !height) return;
        drawGrid();
        // Draw live scan behind the editable zone polygons.
        drawScan();
        state.zones.forEach(zone => {
            drawPolygon(zone.points, zone.color || "#2585d8", String(zone.id) === String(state.selectedId));
        });
        if (state.draftPoints.length) {
            drawPolygon(state.draftPoints, "#f2c14e", true, true);
        }
        updateScanInformation();
    }

    function updateScanInformation() {
        const scanInfo = el("scanInfo");
        if (!scanInfo) return;
        if (state.scanReceiving && state.scanPoints.length) {
            scanInfo.textContent = `Live scan · ${state.scanPoints.length} points · ${state.scanRate.toFixed(1)} Hz · ${state.scanCount} scans`;
            scanInfo.className = "zone-small scan-live";
        } else if (state.scanAvailable) {
            scanInfo.textContent = "LiDAR connected; waiting for scan data…";
            scanInfo.className = "zone-small";
        } else {
            scanInfo.textContent = "No live scan. Start ADM to display the room scan here.";
            scanInfo.className = "zone-small scan-offline";
        }
    }

    async function pollScan() {
        if (state.pollInProgress) return;
        state.pollInProgress = true;
        try {
            const data = await request("/api/lidar/scan");
            state.scanAvailable = Boolean(data.available);
            if (data.available && Array.isArray(data.points)) {
                state.scanPoints = data.points.filter(point =>
                    Array.isArray(point) && point.length >= 2 &&
                    Number.isFinite(Number(point[0])) && Number.isFinite(Number(point[1]))
                );
                state.scanReceiving = data.receiving !== false && state.scanPoints.length > 0;
                state.scanCount = Number(data.scan_count || 0);
                state.scanRate = Number(data.scan_rate_hz || 0);
                state.scanTimestamp = data.timestamp || data.timestamp_ns || null;
                state.scanError = null;
            } else {
                state.scanPoints = [];
                state.scanReceiving = false;
                state.scanRate = 0;
            }
        } catch (error) {
            state.scanAvailable = false;
            state.scanReceiving = false;
            state.scanPoints = [];
            state.scanError = error.message;
        } finally {
            state.pollInProgress = false;
            draw();
        }
    }


    function legacyMediaFromZone(zone) {
        const filename = zone.video_path || zone.video || "";
        if (!filename) return null;
        return { filename: String(filename).split(/[\\/]/).pop(), type: "video" };
    }

    function setSelectedMedia(media) {
        if (media && media.filename && (media.type === "video" || media.type === "image")) {
            state.selectedMedia = {
                filename: media.filename,
                type: media.type
            };
        } else {
            state.selectedMedia = null;
        }

        const name = el("zoneMediaName");
        const type = el("zoneMediaType");
        const clear = el("clearMediaButton");
        if (name) {
            name.textContent = state.selectedMedia
                ? state.selectedMedia.filename
                : "No media assigned";
        }
        if (type) {
            type.textContent = state.selectedMedia
                ? state.selectedMedia.type
                : "";
        }
        if (clear) clear.disabled = !state.selectedMedia;
    }

    function closeMediaPicker() {
        const modal = el("mediaPickerModal");
        if (modal) modal.hidden = true;
    }

    function renderMediaPicker(items) {
        const grid = el("mediaPickerGrid");
        if (!grid) return;
        grid.replaceChildren();

        // Zone playback supports videos only; ADM cannot show an image when
        // a visitor enters a zone, so images are not offered here.
        items = items.filter(item => item.type !== "image");

        if (!items.length) {
            const empty = document.createElement("p");
            empty.className = "zone-small";
            empty.textContent = "No videos are available. Upload an MP4 in the Media Manager.";
            grid.appendChild(empty);
            return;
        }

        items.forEach(item => {
            const card = document.createElement("button");
            card.type = "button";
            card.className = "media-picker-item";
            card.setAttribute("aria-label", `Select ${item.filename}`);

            if (item.type === "image") {
                const preview = document.createElement("img");
                preview.src = item.url;
                preview.alt = item.filename;
                preview.loading = "lazy";
                card.appendChild(preview);
            } else {
                const preview = document.createElement("div");
                preview.className = "media-picker-video";
                preview.textContent = "VIDEO";
                card.appendChild(preview);
            }

            const filename = document.createElement("span");
            filename.className = "media-picker-filename";
            filename.textContent = item.filename;

            const kind = document.createElement("small");
            kind.textContent = item.type === "image" ? "Image" : "Video";

            card.append(filename, kind);
            card.addEventListener("click", () => {
                setSelectedMedia(item);
                closeMediaPicker();
                status(`${item.filename} selected for this zone. Save the zone to apply the assignment.`, "success");
            });
            grid.appendChild(card);
        });
    }

    async function openMediaPicker() {
        const modal = el("mediaPickerModal");
        if (!modal) {
            status("The media picker interface is missing from zones.html.", "error");
            return;
        }

        const grid = el("mediaPickerGrid");
        if (grid) {
            grid.replaceChildren();
            const loading = document.createElement("p");
            loading.className = "zone-small";
            loading.textContent = "Loading media library…";
            grid.appendChild(loading);
        }

        modal.hidden = false;
        try {
            const data = await request("/api/media");
            state.mediaItems = Array.isArray(data.media) ? data.media : [];
            renderMediaPicker(state.mediaItems);
        } catch (error) {
            if (grid) {
                grid.replaceChildren();
                const message = document.createElement("p");
                message.className = "zone-small";
                message.textContent = `Unable to load media: ${error.message}`;
                grid.appendChild(message);
            }
        }
    }

    function renderZoneList() {
        const list = el("zoneList");
        list.replaceChildren();
        if (!state.zones.length) {
            const empty = document.createElement("div");
            empty.className = "zone-small";
            empty.textContent = "No zones configured for this site yet.";
            list.appendChild(empty);
            return;
        }
        state.zones.forEach(zone => {
            const button = document.createElement("button");
            button.type = "button";
            const isSelected = String(zone.id) === String(state.selectedId);
            button.className = `zone-list-item${isSelected ? " selected" : ""}`;
            button.setAttribute("aria-pressed", String(isSelected));
            const left = document.createElement("span");
            const dot = document.createElement("span");
            dot.className = "zone-dot";
            dot.style.background = zone.color || "#2585d8";
            left.append(dot, document.createTextNode(zone.name || `Zone ${zone.id}`));
            const small = document.createElement("small");
            small.textContent = `ID ${zone.id} · ${zone.points?.length || 0} points · ${Number(zone.buffer_distance_m || 0).toFixed(1)} m buffer`;
            left.appendChild(small);
            const stateLabel = document.createElement("span");
            stateLabel.className = isSelected ? "zone-selection-label" : "zone-small";
            stateLabel.textContent = isSelected
                ? "✓ SELECTED"
                : (zone.enabled ? "Enabled" : "Disabled");
            button.append(left, stateLabel);
            button.addEventListener("click", () => selectZone(zone.id));
            list.appendChild(button);
        });
    }

    function selectZone(id) {
        const zone = state.zones.find(item => String(item.id) === String(id));
        if (!zone) return;
        state.selectedId = String(zone.id);
        state.draftPoints = [];
        state.drawing = false;
        el("zoneName").value = zone.name || "";
        el("zoneColor").value = zone.color || "#2585d8";
        el("zoneBuffer").value = zone.buffer_distance_m ?? 1;
        setSelectedMedia(zone.media || legacyMediaFromZone(zone));
        el("zonePriority").value = zone.playback_priority ?? zone.priority ?? 1;
        el("zoneEnabled").checked = Boolean(zone.enabled);
        el("formHeading").textContent = `Edit ${zone.name || `Zone ${zone.id}`}`;
        el("deleteZoneButton").disabled = false;
        el("polygonSummary").textContent = `Editing zone ${zone.id}: ${zone.points.length} polygon points. To change its shape, draw a replacement polygon.`;
        el("pointCount").textContent = `${zone.points.length} saved polygon points`;
        el("finishDrawButton").disabled = true;
        el("cancelDrawButton").disabled = true;
        renderZoneList();
        draw();
        status(`Zone "${zone.name || `Zone ${zone.id}`}" selected. Edit its properties or media, then press Save zone to store changes.`, "success");
    }

    function newZone() {
        state.selectedId = null;
        state.draftPoints = [];
        state.drawing = false;
        el("zoneForm").reset();
        setSelectedMedia(null);
        el("zoneColor").value = "#2585d8";
        el("zoneBuffer").value = 1;
        el("zonePriority").value = 1;
        el("zoneEnabled").checked = true;
        el("formHeading").textContent = "New zone properties";
        el("deleteZoneButton").disabled = true;
        el("polygonSummary").textContent = "Draw a polygon before saving the new zone.";
        el("pointCount").textContent = "No polygon being drawn";
        el("finishDrawButton").disabled = true;
        el("cancelDrawButton").disabled = true;
        renderZoneList();
        draw();
    }

    async function loadSites() {
        const data = await request("/api/sites");
        const select = el("siteSelect");
        select.replaceChildren();
        (data.sites || []).forEach(site => {
            const option = document.createElement("option");
            option.value = site.site_id;
            option.textContent = site.site_name || site.site_id;
            select.appendChild(option);
        });
        state.siteId = data.selected_site_id;
        if (state.siteId) select.value = state.siteId;
        const current = await request("/api/sites/current");
        el("siteDescription").textContent = `${current.site_config?.site_name || current.site_id} · ${current.zone_count} zones`;
    }

    async function loadZones() {
        const data = await request("/api/zones");
        state.siteId = data.site_id;
        state.coordinateFrame = data.coordinate_frame || "laser";
        state.zones = data.zones || [];
        el("coordinateInfo").textContent = `Coordinate frame: ${state.coordinateFrame} · Site: ${state.siteId} · Sensor origin (0, 0)`;
        el("siteSelect").value = state.siteId;
        renderZoneList();
        if (state.selectedId && state.zones.some(z => String(z.id) === String(state.selectedId))) {
            selectZone(state.selectedId);
        } else {
            newZone();
        }
        draw();
    }

    function startDrawing() {
        state.drawing = true;
        state.draftPoints = [];
        state.selectedId = null;
        setSelectedMedia(null);
        el("deleteZoneButton").disabled = true;
        el("formHeading").textContent = "New zone properties";
        el("polygonSummary").textContent = "Click at least three points on the live room scan, then finish the polygon.";
        el("finishDrawButton").disabled = true;
        el("cancelDrawButton").disabled = false;
        el("pointCount").textContent = "0 points";
        status("Drawing mode active. Click the room boundary to add polygon vertices.");
        renderZoneList();
        draw();
    }

    canvas.addEventListener("click", event => {
        if (!state.drawing) return;
        const rect = canvas.getBoundingClientRect();
        const point = canvasToWorld(event.clientX - rect.left, event.clientY - rect.top);
        state.draftPoints.push(point);
        el("pointCount").textContent = `${state.draftPoints.length} polygon points`;
        el("finishDrawButton").disabled = state.draftPoints.length < 3;
        draw();
    });

    const browseMediaButton = el("browseMediaButton");
    if (browseMediaButton) browseMediaButton.addEventListener("click", openMediaPicker);

    const clearMediaButton = el("clearMediaButton");
    if (clearMediaButton) clearMediaButton.addEventListener("click", () => {
        setSelectedMedia(null);
        status("Media assignment cleared. Save the zone to apply the change.");
    });

    const mediaPickerClose = el("mediaPickerClose");
    if (mediaPickerClose) mediaPickerClose.addEventListener("click", closeMediaPicker);

    const mediaPickerModal = el("mediaPickerModal");
    if (mediaPickerModal) {
        mediaPickerModal.addEventListener("click", event => {
            if (event.target === mediaPickerModal) closeMediaPicker();
        });
    }

    el("drawZoneButton").addEventListener("click", startDrawing);
    el("finishDrawButton").addEventListener("click", () => {
        if (state.draftPoints.length < 3) return;
        state.drawing = false;
        el("finishDrawButton").disabled = true;
        el("cancelDrawButton").disabled = false;
        el("polygonSummary").textContent = `Polygon ready: ${state.draftPoints.length} points. Complete the properties and save.`;
        status("Polygon completed. Save the zone to store it in this site's configuration.", "success");
        draw();
    });
    el("cancelDrawButton").addEventListener("click", () => {
        state.drawing = false;
        state.draftPoints = [];
        el("finishDrawButton").disabled = true;
        el("cancelDrawButton").disabled = true;
        el("pointCount").textContent = "Drawing cancelled";
        el("polygonSummary").textContent = "Draw a new polygon or select an existing zone.";
        draw();
    });
    el("newZoneButton").addEventListener("click", newZone);
    el("reloadZonesButton").addEventListener("click", async () => {
        try {
            await loadZones();
            await loadSites();
            status("Zone configuration reloaded.", "success");
        } catch (error) {
            status(error.message, "error");
        }
    });

    el("siteSelect").addEventListener("change", async event => {
        const nextSite = event.target.value;
        if (!nextSite || nextSite === state.siteId) return;
        try {
            await request("/api/sites/select", { method: "POST", body: JSON.stringify({ site_id: nextSite }) });
            state.selectedId = null;
            state.draftPoints = [];
            await loadZones();
            await loadSites();
            status(`Selected site ${nextSite}.`, "success");
        } catch (error) {
            event.target.value = state.siteId;
            status(error.message, "error");
        }
    });

    el("zoneForm").addEventListener("submit", async event => {
        event.preventDefault();

        const saveButton = el("saveZoneButton");
        if (saveButton.disabled) return;

        const points = state.draftPoints.length >= 3
            ? state.draftPoints
            : state.zones.find(z => String(z.id) === String(state.selectedId))?.points;

        if (!points || points.length < 3) {
            status("Draw a polygon with at least three points before saving.", "error");
            return;
        }

        const payload = {
            name: el("zoneName").value.trim(),
            enabled: el("zoneEnabled").checked,
            color: el("zoneColor").value,
            buffer_distance_m: Number(el("zoneBuffer").value),
            media: state.selectedMedia ? {
                filename: state.selectedMedia.filename,
                type: state.selectedMedia.type
            } : null,
            playback_priority: Number(el("zonePriority").value),
            points
        };

        if (!payload.name) {
            status("Enter a zone name.", "error");
            el("zoneName").focus();
            return;
        }
        if (!Number.isFinite(payload.buffer_distance_m) || payload.buffer_distance_m < 0 || payload.buffer_distance_m > 5) {
            status("Buffer distance must be between 0 and 5 metres.", "error");
            el("zoneBuffer").focus();
            return;
        }
        if (!Number.isInteger(payload.playback_priority) || payload.playback_priority < 1) {
            status("Playback priority must be a positive whole number.", "error");
            el("zonePriority").focus();
            return;
        }

        const originalLabel = saveButton.textContent;
        saveButton.disabled = true;
        saveButton.classList.add("is-saving");
        saveButton.textContent = "Saving...";
        status(`Saving "${payload.name}"... Please wait.`, "");

        try {
            let result;
            let savedId = state.selectedId;

            if (state.selectedId !== null) {
                result = await request(`/api/zones/${encodeURIComponent(state.selectedId)}`, {
                    method: "PUT",
                    body: JSON.stringify(payload)
                });
            } else {
                result = await request("/api/zones", {
                    method: "POST",
                    body: JSON.stringify(payload)
                });
                savedId = result.zone?.id ?? null;
            }

            state.draftPoints = [];
            await loadZones();
            if (savedId !== null && savedId !== undefined) selectZone(savedId);
            status(`✓ "${payload.name}" saved successfully.`, "success");
        } catch (error) {
            status(`Save failed: ${error.message}`, "error");
        } finally {
            saveButton.disabled = false;
            saveButton.classList.remove("is-saving");
            saveButton.textContent = originalLabel;
        }
    });

    el("deleteZoneButton").addEventListener("click", async () => {
        if (state.selectedId === null) return;
        const id = state.selectedId;
        if (!window.confirm(`Delete zone ${id} from site ${state.siteId}?`)) return;
        try {
            const result = await request(`/api/zones/${encodeURIComponent(id)}`, { method: "DELETE" });
            state.selectedId = null;
            await loadZones();
            status(result.message || "Zone deleted.", "success");
        } catch (error) {
            status(error.message, "error");
        }
    });

    el("zoomInButton").addEventListener("click", () => {
        state.zoom = Math.min(4, Number((state.zoom * 1.2).toFixed(3)));
        draw();
    });
    el("zoomOutButton").addEventListener("click", () => {
        state.zoom = Math.max(0.4, Number((state.zoom / 1.2).toFixed(3)));
        draw();
    });
    el("resetViewButton").addEventListener("click", () => {
        state.zoom = 1;
        draw();
    });

    canvas.addEventListener("wheel", event => {
        event.preventDefault();
        state.zoom = Math.max(0.4, Math.min(4, event.deltaY < 0 ? state.zoom * 1.1 : state.zoom / 1.1));
        draw();
    }, { passive: false });

    window.addEventListener("resize", resizeCanvas);

    async function initialise() {
        resizeCanvas();
        try {
            await loadSites();
            await loadZones();
            status("Zone configuration loaded. The editor is using the same live LiDAR scan as the LiDAR Monitor.", "success");
        } catch (error) {
            status(`Unable to load zone editor: ${error.message}`, "error");
        }
        await pollScan();
        state.pollTimer = window.setInterval(pollScan, SCAN_POLL_MS);
    }

    window.addEventListener("beforeunload", () => {
        if (state.pollTimer) window.clearInterval(state.pollTimer);
    });

    initialise();
})();
