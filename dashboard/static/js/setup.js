/* =========================================================
   ADM INTERACTIVE DISPLAY
   Installation Setup - Stage 1: Site Registration
   ========================================================= */

"use strict";

document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("createSiteForm");
    const createButton = document.getElementById("createSiteButton");
    const resetButton = document.getElementById("resetSiteForm");
    const refreshButton = document.getElementById("refreshSitesButton");
    const siteNameInput = document.getElementById("siteName");
    const siteIdInput = document.getElementById("siteId");
    const messagePanel = document.getElementById("setupMessage");
    const currentSitePanel = document.getElementById("currentSitePanel");
    const siteListPanel = document.getElementById("siteList");

    if (!form || !window.ADM) {
        console.error("Setup page could not initialise.");
        return;
    }

    let selectedSiteId = null;

    function escapeHTML(value) {
        return String(value ?? "").replace(/[&<>"']/g, character => ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#039;"
        })[character]);
    }

    function showMessage(message, type = "info") {
        messagePanel.textContent = message;
        messagePanel.className = `setup-message ${type}`;
        messagePanel.classList.remove("hidden");
    }

    function clearMessage() {
        messagePanel.textContent = "";
        messagePanel.className = "setup-message hidden";
    }

    function setBusy(busy, buttonText = "Create and select site") {
        createButton.disabled = busy;
        createButton.textContent = busy ? "Please wait..." : buttonText;
        refreshButton.disabled = busy;
    }

    function renderCurrentSite(site) {
        if (!site || !site.site_config) {
            currentSitePanel.innerHTML = `
                <div class="setup-empty">
                    No current site information is available.
                </div>`;
            return;
        }

        const config = site.site_config;

        currentSitePanel.innerHTML = `
            <div class="current-site-name">
                ${escapeHTML(config.site_name || site.site_id)}
            </div>
            <div class="current-site-id">
                ID: ${escapeHTML(site.site_id)}
            </div>
            <div class="current-site-details">
                <div class="site-detail">
                    <span>Coordinate frame</span>
                    <strong>${escapeHTML(config.coordinate_frame || "laser")}</strong>
                </div>
                <div class="site-detail">
                    <span>Configured zones</span>
                    <strong>${Number(site.zone_count ?? 0)}</strong>
                </div>
                <div class="site-detail">
                    <span>Status</span>
                    <strong class="text-success">Selected</strong>
                </div>
            </div>
            <p class="current-site-description">
                ${escapeHTML(config.description || "No description provided.")}
            </p>`;
    }

    function renderSites(sites, currentId) {
        if (!Array.isArray(sites) || sites.length === 0) {
            siteListPanel.innerHTML = `
                <div class="setup-empty">
                    No registered installations were found.
                </div>`;
            return;
        }

        siteListPanel.innerHTML = sites.map(site => {
            const isSelected = site.site_id === currentId;
            const siteName = site.site_name || site.site_id;

            return `
                <div class="site-list-item ${isSelected ? "selected" : ""}">
                    <div class="site-list-information">
                        <strong>${escapeHTML(siteName)}</strong>
                        <span>${escapeHTML(site.site_id)}</span>
                        <small>${escapeHTML(site.description || "No description")}</small>
                    </div>
                    <div class="site-list-action">
                        ${
                            isSelected
                                ? '<span class="selected-label">Selected</span>'
                                : `<button class="btn btn-secondary btn-small select-site-button"
                                    type="button"
                                    data-site-id="${escapeHTML(site.site_id)}">
                                    Select
                                   </button>`
                        }
                    </div>
                </div>`;
        }).join("");
    }

    async function loadSites() {
        siteListPanel.innerHTML =
            '<div class="setup-loading">Loading registered sites...</div>';

        try {
            const result = await ADM.request("/api/sites");
            selectedSiteId = result.selected_site_id || null;

            renderSites(result.sites, selectedSiteId);

            const currentSite = await ADM.request("/api/sites/current");
            selectedSiteId = currentSite.site_id || selectedSiteId;

            renderCurrentSite(currentSite);
            renderSites(result.sites, selectedSiteId);

        } catch (error) {
            console.error("Unable to load site information:", error);

            siteListPanel.innerHTML = `
                <div class="setup-error">
                    Unable to load registered installations.
                    ${escapeHTML(error.message)}
                </div>`;

            currentSitePanel.innerHTML = `
                <div class="setup-error">
                    Unable to retrieve current site information.
                </div>`;
        }
    }

    async function selectSite(siteId) {
        clearMessage();

        if (!siteId) return;

        const confirmed = window.confirm(
            `Select "${siteId}" as the active installation site?`
        );

        if (!confirmed) return;

        try {
            const result = await ADM.request("/api/sites/select", {
                method: "POST",
                body: JSON.stringify({ site_id: siteId })
            });

            showMessage(
                result.message || "Installation site selected successfully.",
                "success"
            );

            await loadSites();

        } catch (error) {
            showMessage(error.message, "error");
        }
    }

    async function createSite(event) {
        event.preventDefault();
        clearMessage();

        if (!form.reportValidity()) return;

        const siteId = siteIdInput.value.trim();
        const siteName = siteNameInput.value.trim();
        const bufferDistance = Number(
            document.getElementById("defaultBuffer").value
        );

        if (!/^[A-Za-z0-9_-]{1,64}$/.test(siteId)) {
            showMessage(
                "Site ID must contain only letters, numbers, underscores or hyphens.",
                "error"
            );
            return;
        }

        if (!siteName) {
            showMessage("Please enter an installation name.", "error");
            return;
        }

        if (!Number.isFinite(bufferDistance) ||
            bufferDistance < 0 || bufferDistance > 5) {
            showMessage(
                "Default buffer distance must be between 0 and 5 metres.",
                "error"
            );
            return;
        }

        const payload = {
            site_id: siteId,
            site_name: siteName,
            description: document.getElementById("siteDescription").value.trim(),
            coordinate_frame: document.getElementById("coordinateFrame").value,
            default_buffer_distance_m: bufferDistance
        };

        setBusy(true);

        try {
            const created = await ADM.request("/api/sites", {
                method: "POST",
                body: JSON.stringify(payload)
            });

            showMessage(
                `Site "${siteName}" was created. Selecting it now...`,
                "success"
            );

            try {
                await ADM.request("/api/sites/select", {
                    method: "POST",
                    body: JSON.stringify({ site_id: created.site_id })
                });

                showMessage(
                    `Site "${siteName}" was created and selected successfully. Its zone configuration is empty.`,
                    "success"
                );

                form.reset();
                document.getElementById("defaultBuffer").value = "1.0";

                await loadSites();

            } catch (selectionError) {
                showMessage(
                    `The site was created, but could not be selected: ${selectionError.message}. You can select it from the registered installations list.`,
                    "warning"
                );

                await loadSites();
            }

        } catch (error) {
            console.error("Site creation failed:", error);
            showMessage(error.message, "error");

        } finally {
            setBusy(false);
        }
    }

    form.addEventListener("submit", createSite);

    resetButton.addEventListener("click", () => {
        clearMessage();
        window.setTimeout(() => {
            document.getElementById("defaultBuffer").value = "1.0";
        }, 0);
    });

    refreshButton.addEventListener("click", loadSites);

    siteListPanel.addEventListener("click", event => {
        const button = event.target.closest(".select-site-button");

        if (!button) return;

        selectSite(button.dataset.siteId);
    });

    siteIdInput.addEventListener("blur", () => {
        siteIdInput.value = siteIdInput.value.trim();
    });

    loadSites();

    console.log("ADM setup wizard: Stage 1 initialised.");
});
