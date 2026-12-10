
/* =========================================================
   ADM INTERACTIVE DISPLAY
   Operation Page Controller
   ========================================================= */

"use strict";

const ADMOperation = {

    lidarRefreshInterval: 15000,
    statusRefreshInterval: 5000,

    statusTimer: null,
    lidarTimer: null,

    statusRequestActive: false,
    lidarRequestActive: false,
    controlRequestActive: false,

    elements: {},

    initialise() {

        this.elements = {
            system: document.getElementById("operationSystemStatus"),
            lidar: document.getElementById("operationLidarStatus"),
            zones: document.getElementById("operationZoneCount"),
            message: document.getElementById("operationMessage"),
            start: document.getElementById("operationStartButton"),
            stop: document.getElementById("operationStopButton")
        };

        if (!this.elements.system) return;

        this.elements.start?.addEventListener(
            "click",
            () => this.startSystem()
        );

        this.elements.stop?.addEventListener(
            "click",
            () => this.stopSystem()
        );

        this.refreshStatus();
        this.refreshZones();

        this.statusTimer = window.setInterval(
            () => this.refreshStatus(),
            this.statusRefreshInterval
        );

        window.setInterval(
            () => this.refreshZones(),
            15000
        );

        this.lidarTimer = window.setInterval(
            () => this.refreshLidar(),
            this.lidarRefreshInterval
        );

        console.log("ADM Operation controller initialised.");
    },


    /* =====================================================
       DISPLAY HELPERS
       ===================================================== */

    setValue(element, value, state = "warning") {

        if (!element) return;

        element.textContent = value;

        element.dataset.status = state;
    },


    showMessage(message, state = "info") {

        const element = this.elements.message;

        if (!element) return;

        element.textContent = message;

        element.dataset.status = state;
    },


    updateButtons(running, busy = false) {

        if (this.elements.start) {
            this.elements.start.disabled = busy || running;
        }

        if (this.elements.stop) {
            this.elements.stop.disabled = busy || !running;
        }
    },


    /* =====================================================
       SYSTEM STATUS
       ===================================================== */

    async refreshStatus() {

        if (this.statusRequestActive) return;

        this.statusRequestActive = true;

        try {

            const data = await ADM.getStatus();

            if (!data) {
                this.setValue(
                    this.elements.system,
                    "Unavailable",
                    "error"
                );

                return;
            }

            const running = Boolean(data.runtime_connected);

            this.setValue(
                this.elements.system,
                running ? "Running" : "Stopped",
                running ? "success" : "warning"
            );

            if (!this.controlRequestActive) {
                this.updateButtons(running);
            }

            if (!running) {

                this.setValue(
                    this.elements.lidar,
                    "Not running",
                    "warning"
                );

            }

        } catch (error) {

            console.error("Operation status error:", error);

            this.setValue(
                this.elements.system,
                "Unavailable",
                "error"
            );

        } finally {

            this.statusRequestActive = false;
        }
    },


    /* =====================================================
       CONFIGURED ZONES
       ===================================================== */

    async refreshZones() {

        try {

            const data = await ADM.request("/api/zones");

            this.setValue(
                this.elements.zones,
                data.zone_count ?? 0,
                "success"
            );

        } catch (error) {

            console.error("Zone status error:", error);

            this.setValue(
                this.elements.zones,
                "Unavailable",
                "error"
            );
        }
    },


    /* =====================================================
       LIDAR HEALTH
       ===================================================== */

    async refreshLidar() {

        if (this.lidarRequestActive) return;

        this.lidarRequestActive = true;

        try {

            const status = await ADM.getStatus();

            if (!status || !status.runtime_connected) {

                this.setValue(
                    this.elements.lidar,
                    "Not running",
                    "warning"
                );

                return;
            }

            const health = await ADM.request(
                "/api/lidar/health"
            );

            if (health.healthy) {

                this.setValue(
                    this.elements.lidar,
                    "Healthy",
                    "success"
                );

            } else {

                this.setValue(
                    this.elements.lidar,
                    "Degraded",
                    "error"
                );
            }

            console.log("LiDAR health:", health);

        } catch (error) {

            console.error("LiDAR health error:", error);

            this.setValue(
                this.elements.lidar,
                "Unavailable",
                "error"
            );

        } finally {

            this.lidarRequestActive = false;
        }
    },


    /* =====================================================
       START ADM
       ===================================================== */

    async startSystem() {

        if (this.controlRequestActive) return;

        this.controlRequestActive = true;

        this.updateButtons(false, true);

        this.showMessage(
            "Starting ADM system. Please wait...",
            "warning"
        );

        this.setValue(
            this.elements.system,
            "Starting...",
            "warning"
        );

        try {

            const result = await ADM.request(
                "/api/system/start",
                {
                    method: "POST"
                }
            );

            if (!result.running || !result.runtime_connected) {
                throw new Error(
                    result.message || "ADM runtime did not start."
                );
            }

            this.showMessage(
                result.message,
                "success"
            );

            await this.refreshStatus();

            await this.refreshLidar();

            await this.refreshZones();

        } catch (error) {

            console.error("ADM startup error:", error);

            this.showMessage(
                error.message || "Unable to start ADM.",
                "error"
            );

            await this.refreshStatus();

        } finally {

            this.controlRequestActive = false;

            await this.refreshStatus();
        }
    },


    /* =====================================================
       STOP ADM
       ===================================================== */

    async stopSystem() {

        if (this.controlRequestActive) return;

        const confirmed = window.confirm(
            "Are you sure you want to stop the ADM system?"
        );

        if (!confirmed) return;

        this.controlRequestActive = true;

        this.updateButtons(true, true);

        this.showMessage(
            "Stopping ADM system. Please wait...",
            "warning"
        );

        try {

            const result = await ADM.request(
                "/api/system/stop",
                {
                    method: "POST"
                }
            );

            if (result.running || result.runtime_connected) {
                throw new Error(
                    result.message || "ADM runtime has not stopped."
                );
            }

            this.showMessage(
                result.message,
                "success"
            );

            await this.refreshStatus();

            await this.refreshLidar();

        } catch (error) {

            console.error("ADM shutdown error:", error);

            this.showMessage(
                error.message || "Unable to stop ADM.",
                "error"
            );

            await this.refreshStatus();

        } finally {

            this.controlRequestActive = false;

            await this.refreshStatus();
        }
    }

};


/* =========================================================
   INITIALISE OPERATION PAGE
   ========================================================= */

document.addEventListener(
    "DOMContentLoaded",
    () => ADMOperation.initialise()
);


/* GLOBAL ACCESS */

window.ADMOperation = ADMOperation;
