
(() => {
    "use strict";

    const canvas = document.getElementById("lidarCanvas");

    if (!canvas) {
        return;
    }

    const ctx = canvas.getContext("2d");

    const el = (id) => document.getElementById(id);

    const state = {
        points: [],
        scanCount: 0,
        scanRate: 0,
        receiving: false,
        runtimeRunning: false,
        frameId: "laser",
        health: null,

        zoom: 1,
        panX: 0,
        panY: 0,

        dragging: false,
        pointerX: 0,
        pointerY: 0,

        lastScanTime: 0,
        lastHealthTime: 0,
        pollTimer: null,
        healthTimer: null
    };

    const BASE_RANGE = 5;


    // ---------------------------------------------------------
    // API REQUEST
    // ---------------------------------------------------------

    async function request(path, options = {}) {
        const response = await fetch(path, {
            cache: "no-store",
            headers: {
                "Content-Type": "application/json"
            },
            ...options
        });

        const data = await response.json().catch(() => ({}));

        if (!response.ok) {
            throw new Error(
                data.detail ||
                data.message ||
                `HTTP ${response.status}`
            );
        }

        return data;
    }


    // ---------------------------------------------------------
    // STATUS DISPLAY
    // ---------------------------------------------------------

    function setLidarStatus(message, type = "") {
        const node = el("lidarStatus");

        node.textContent = message;
        node.className = `lidar-status ${type}`;
    }


    function setSystemMessage(message) {
        el("lidarSystemMessage").textContent = message;
    }


    function updateButtons() {
        el("lidarStartButton").disabled = state.runtimeRunning;
        el("lidarStopButton").disabled = !state.runtimeRunning;
    }


    // ---------------------------------------------------------
    // CANVAS SIZE
    // ---------------------------------------------------------

    function resizeCanvas() {
        const rect = canvas.getBoundingClientRect();
        const ratio = window.devicePixelRatio || 1;

        canvas.width = Math.max(1, Math.round(rect.width * ratio));
        canvas.height = Math.max(1, Math.round(rect.height * ratio));

        ctx.setTransform(ratio, 0, 0, ratio, 0, 0);

        draw();
    }


    function dimensions() {
        const rect = canvas.getBoundingClientRect();

        return {
            width: rect.width,
            height: rect.height
        };
    }


    // ---------------------------------------------------------
    // WORLD / SCREEN COORDINATES
    // ---------------------------------------------------------

    function getViewScale() {
        const { width, height } = dimensions();

        return Math.min(width, height) /
            (2 * BASE_RANGE) * state.zoom;
    }


    function worldToScreen(x, y) {
        const { width, height } = dimensions();
        const scale = getViewScale();

        return {
            x: width / 2 + state.panX + x * scale,
            y: height / 2 + state.panY - y * scale
        };
    }


    // ---------------------------------------------------------
    // GRID
    // ---------------------------------------------------------

    function drawGrid() {
        const { width, height } = dimensions();

        ctx.fillStyle = "#08121a";
        ctx.fillRect(0, 0, width, height);

        const centre = worldToScreen(0, 0);
        const scale = getViewScale();

        const maxRadius = Math.max(width, height) / scale;

        ctx.lineWidth = 1;
        ctx.font = "11px Arial";
        ctx.textAlign = "center";

        for (let radius = 1; radius <= maxRadius; radius++) {
            const pixelRadius = radius * scale;

            ctx.beginPath();
            ctx.arc(
                centre.x,
                centre.y,
                pixelRadius,
                0,
                Math.PI * 2
            );

            ctx.strokeStyle = radius % 5 === 0
                ? "#405867"
                : "#1b2b36";

            ctx.stroke();

            ctx.fillStyle = "#8195a2";

            ctx.fillText(
                `${radius} m`,
                centre.x + pixelRadius + 15,
                centre.y - 3
            );
        }

        ctx.strokeStyle = "#526b7a";
        ctx.lineWidth = 1;

        ctx.beginPath();
        ctx.moveTo(0, centre.y);
        ctx.lineTo(width, centre.y);
        ctx.moveTo(centre.x, 0);
        ctx.lineTo(centre.x, height);
        ctx.stroke();

        ctx.fillStyle = "#9eafb9";
        ctx.fillText("X", width - 15, centre.y - 10);

        ctx.save();
        ctx.translate(centre.x + 12, 15);
        ctx.rotate(-Math.PI / 2);
        ctx.fillText("Y", 0, 0);
        ctx.restore();
    }


    // ---------------------------------------------------------
    // SCAN POINTS
    // ---------------------------------------------------------

    function drawPoints() {
        if (!state.points.length) {
            return;
        }

        ctx.fillStyle = "#35c994";

        for (const point of state.points) {
            if (
                !Array.isArray(point) ||
                point.length < 2
            ) {
                continue;
            }

            const x = Number(point[0]);
            const y = Number(point[1]);

            if (!Number.isFinite(x) || !Number.isFinite(y)) {
                continue;
            }

            const screen = worldToScreen(x, y);

            ctx.beginPath();
            ctx.arc(
                screen.x,
                screen.y,
                2,
                0,
                Math.PI * 2
            );

            ctx.fill();
        }
    }


    // ---------------------------------------------------------
    // SENSOR ORIGIN
    // ---------------------------------------------------------

    function drawSensorOrigin() {
        const centre = worldToScreen(0, 0);

        ctx.beginPath();
        ctx.arc(
            centre.x,
            centre.y,
            5,
            0,
            Math.PI * 2
        );

        ctx.fillStyle = "#e36b6b";
        ctx.fill();

        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 1;
        ctx.stroke();
    }


    // ---------------------------------------------------------
    // COMPLETE DRAW
    // ---------------------------------------------------------

    function draw() {
        const { width, height } = dimensions();

        if (!width || !height) {
            return;
        }

        drawGrid();
        drawPoints();
        drawSensorOrigin();
    }


    // ---------------------------------------------------------
    // SCAN METRICS
    // ---------------------------------------------------------

    function updateMetrics(data) {
        const points = state.points;

        let maximumRange = 0;

        for (const point of points) {
            if (!Array.isArray(point) || point.length < 2) {
                continue;
            }

            const x = Number(point[0]);
            const y = Number(point[1]);

            if (!Number.isFinite(x) || !Number.isFinite(y)) {
                continue;
            }

            maximumRange = Math.max(
                maximumRange,
                Math.hypot(x, y)
            );
        }

        el("lidarPointCount").textContent =
            data.point_count ?? points.length;

        el("lidarScanRate").textContent =
            `${Number(data.scan_rate_hz ?? state.scanRate).toFixed(2)} Hz`;

        el("lidarScanCount").textContent =
            data.scan_count ?? state.scanCount;

        el("lidarRange").textContent =
            `${maximumRange.toFixed(2)} m`;

        el("lidarFrameInfo").textContent =
            `Coordinate frame: ${state.frameId}`;
    }


    // ---------------------------------------------------------
    // LIVE SCAN POLLING
    // ---------------------------------------------------------

    async function pollScan() {
        try {
            const data = await request("/api/lidar/scan");

            if (!data.available) {
                state.receiving = false;
                setLidarStatus(
                    "ADM running - waiting for scan",
                    ""
                );
                draw();
                return;
            }

            if (!Array.isArray(data.points)) {
                throw new Error("Scan response does not contain a points array.");
            }

            state.points = data.points;

            state.receiving = data.receiving !== false;
            state.scanCount = data.scan_count ?? state.scanCount;
            state.scanRate = data.scan_rate_hz ?? state.scanRate;
            state.frameId = data.frame_id || "laser";
            state.lastScanTime = Date.now();

            updateMetrics(data);

            setLidarStatus(
                "Receiving live LiDAR data",
                "online"
            );

            draw();

        } catch (error) {
            state.receiving = false;

            setLidarStatus(
                `Scan unavailable: ${error.message}`,
                "error"
            );
        }
    }


    // ---------------------------------------------------------
    // HARDWARE HEALTH
    // ---------------------------------------------------------

    async function pollHealth() {
        try {
            const health = await request("/api/lidar/health");

            state.health = health;

            state.runtimeRunning =
                Boolean(health.runtime_running);

            updateButtons();

            const usb = health.usb || {};
            const serial = health.serial || {};
            const bridge = health.sdk_bridge || {};

            el("lidarUsbHealth").textContent =
                usb.connected ? "Connected" : "Not detected";

            el("lidarSerialHealth").textContent =
                serial.available ? "Available" : "Unavailable";

            el("lidarBridgeHealth").textContent =
                bridge.running ? "Running" : "Stopped";

            const recovery = health.recovery || {};
            const calibration = health.calibration || {};
            const baseMessage = health.message ||
                (health.hardware_ready
                    ? "Hardware is ready."
                    : "Check the hardware connections.");
            const recoveryMessage = recovery.message
                ? ` Recovery: ${recovery.status || "UNKNOWN"} — ${recovery.message}`
                : "";
            const calibrationMessage = calibration.reason
                ? ` Calibration: ${calibration.status} — ${calibration.reason}`
                : "";
            el("lidarHealthMessage").textContent =
                baseMessage + recoveryMessage + calibrationMessage;

            if (health.scanning) {
                setLidarStatus(
                    "LiDAR scanning active",
                    "online"
                );
            } else if (health.runtime_running) {
                setLidarStatus(
                    "ADM running - waiting for scan",
                    ""
                );
            } else if (health.hardware_ready) {
                setLidarStatus(
                    "Hardware ready - ADM stopped",
                    ""
                );
            } else {
                setLidarStatus(
                    "Hardware not ready",
                    "error"
                );
            }

            setSystemMessage(
                health.runtime_running
                    ? "ADM system is running."
                    : "ADM system is stopped."
            );

            state.lastHealthTime = Date.now();

        } catch (error) {
            setLidarStatus(
                `Health check failed: ${error.message}`,
                "error"
            );

            setSystemMessage("Unable to retrieve ADM status.");
        }
    }


    // ---------------------------------------------------------
    // START ADM
    // ---------------------------------------------------------

    async function startSystem() {
        el("lidarStartButton").disabled = true;
        setSystemMessage("Starting ADM system...");

        try {
            const result = await request(
                "/api/system/start",
                {
                    method: "POST"
                }
            );

            setSystemMessage(
                result.message || "ADM system started."
            );

            await pollHealth();
            await pollScan();

        } catch (error) {
            setSystemMessage(
                `Unable to start ADM: ${error.message}`
            );

            await pollHealth();
        }
    }


    // ---------------------------------------------------------
    // STOP ADM
    // ---------------------------------------------------------

    async function stopSystem() {
        el("lidarStopButton").disabled = true;
        setSystemMessage("Stopping ADM system...");

        try {
            const result = await request(
                "/api/system/stop",
                {
                    method: "POST"
                }
            );

            state.points = [];
            state.receiving = false;

            draw();

            setSystemMessage(
                result.message || "ADM system stopped."
            );

            await pollHealth();

        } catch (error) {
            setSystemMessage(
                `Unable to stop ADM: ${error.message}`
            );

            await pollHealth();
        }
    }


    // ---------------------------------------------------------
    // ZOOM
    // ---------------------------------------------------------

    function zoomIn() {
        state.zoom = Math.min(state.zoom * 1.25, 8);
        draw();
    }


    function zoomOut() {
        state.zoom = Math.max(state.zoom / 1.25, 0.25);
        draw();
    }


    function resetView() {
        state.zoom = 1;
        state.panX = 0;
        state.panY = 0;
        draw();
    }


    // ---------------------------------------------------------
    // MOUSE / TOUCH PAN
    // ---------------------------------------------------------

    canvas.addEventListener("pointerdown", event => {
        state.dragging = true;

        state.pointerX = event.clientX;
        state.pointerY = event.clientY;

        canvas.classList.add("dragging");
        canvas.setPointerCapture(event.pointerId);
    });


    canvas.addEventListener("pointermove", event => {
        if (!state.dragging) {
            return;
        }

        state.panX += event.clientX - state.pointerX;
        state.panY += event.clientY - state.pointerY;

        state.pointerX = event.clientX;
        state.pointerY = event.clientY;

        draw();
    });


    function finishDragging() {
        state.dragging = false;
        canvas.classList.remove("dragging");
    }


    canvas.addEventListener("pointerup", finishDragging);
    canvas.addEventListener("pointercancel", finishDragging);


    // ---------------------------------------------------------
    // MOUSE WHEEL ZOOM
    // ---------------------------------------------------------

    canvas.addEventListener(
        "wheel",
        event => {
            event.preventDefault();

            if (event.deltaY < 0) {
                zoomIn();
            } else {
                zoomOut();
            }
        },
        { passive: false }
    );


    // ---------------------------------------------------------
    // BUTTON EVENTS
    // ---------------------------------------------------------

    el("lidarStartButton").addEventListener(
        "click",
        startSystem
    );

    el("lidarStopButton").addEventListener(
        "click",
        stopSystem
    );

    el("lidarZoomIn").addEventListener(
        "click",
        zoomIn
    );

    el("lidarZoomOut").addEventListener(
        "click",
        zoomOut
    );

    el("lidarResetView").addEventListener(
        "click",
        resetView
    );


    // ---------------------------------------------------------
    // INITIALISE
    // ---------------------------------------------------------

    function initialise() {
        resizeCanvas();

        pollHealth();
        pollScan();

        state.healthTimer = window.setInterval(
            pollHealth,
            1000
        );

        state.pollTimer = window.setInterval(
            pollScan,
            100
        );

        window.addEventListener(
            "resize",
            resizeCanvas
        );
    }


    initialise();

})();
