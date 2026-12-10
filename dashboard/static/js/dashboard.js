
/* =========================================================
   ADM INTERACTIVE DISPLAY
   Shared Dashboard JavaScript
   ========================================================= */

"use strict";

const ADM = {
    systemRunning: false,

    async getStatus() {
        try {
            const response = await fetch("/api/status");

            if (!response.ok) {
                throw new Error("Unable to retrieve system status");
            }

            const data = await response.json();

            this.systemRunning = Boolean(data.running);
            this.updateSystemStatus(data);

            return data;

        } catch (error) {
            console.error("ADM status error:", error);
            this.setStatusText("Status unavailable", "error");
            return null;
        }
    },

    updateSystemStatus(data) {
        if (!data) return;

        const running = Boolean(data.runtime_connected);
        const requested = Boolean(data.control_requested_running);

        if (running) {
            this.setStatusText("Running", "success");
        } else if (requested) {
            this.setStatusText("Starting / checking", "warning");
        } else {
            this.setStatusText("Not started", "warning");
        }
    },

    setStatusText(message, state = "warning") {
        const element = document.getElementById("systemStatus");

        if (!element) return;

        element.textContent = message;

        element.style.background =
            state === "success"
                ? "rgba(66, 207, 145, 0.12)"
                : state === "error"
                    ? "rgba(227, 107, 107, 0.12)"
                    : "rgba(242, 189, 85, 0.12)";

        element.style.color =
            state === "success"
                ? "#42cf91"
                : state === "error"
                    ? "#e36b6b"
                    : "#f2bd55";
    },

    async request(url, options = {}) {
        const response = await fetch(url, {
            ...options,
            headers: {
                "Content-Type": "application/json",
                ...(options.headers || {})
            }
        });

        const result = await response.json();

        if (!response.ok) {
            throw new Error(
                result.detail || result.message || "Request failed"
            );
        }

        return result;
    },

    async refreshStatus() {
        await this.getStatus();
    }
};


/* =========================================================
   INITIALISE DASHBOARD
   ========================================================= */

document.addEventListener("DOMContentLoaded", () => {
    ADM.getStatus();

    // Refresh system status periodically.
    window.setInterval(() => {
        ADM.refreshStatus();
    }, 5000);

    console.log("ADM dashboard JavaScript initialised.");
});


/* =========================================================
   GLOBAL ACCESS
   ========================================================= */

window.ADM = ADM;
