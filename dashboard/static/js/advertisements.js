(() => {
    "use strict";

    const root = document.querySelector(".ads-page");
    if (!root) return;

    const $ = (id) => document.getElementById(id);
    const form = $("adsForm");
    const formPanel = $("adsFormPanel");
    const message = $("adsMessage");
    const list = $("adsList");
    const mediaSelect = $("adMedia");
    const previewModal = $("adsPreviewModal");

    let mediaItems = [];
    let advertisements = [];

    function showMessage(text, isError = false) {
        message.textContent = text;
        message.className = `ads-message ${isError ? "ads-message-error" : "ads-message-success"}`;
        message.hidden = false;
    }

    function hideMessage() {
        message.hidden = true;
        message.textContent = "";
    }

    async function api(url, options = {}) {
        const response = await fetch(url, {
            ...options,
            headers: {
                ...(options.body ? { "Content-Type": "application/json" } : {}),
                ...(options.headers || {})
            }
        });

        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
            throw new Error(data.detail || data.message || `Request failed (${response.status})`);
        }
        return data;
    }

    function escapeHtml(value) {
        return String(value ?? "").replace(/[&<>"']/g, (character) => ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#39;"
        })[character]);
    }

    function getSelectedDays() {
        return Array.from(document.querySelectorAll('input[name="weekday"]:checked'))
            .map((input) => input.value);
    }

    function setSelectedDays(days) {
        document.querySelectorAll('input[name="weekday"]').forEach((input) => {
            input.checked = Array.isArray(days) && days.includes(input.value);
        });
    }

    function updateScheduleMode() {
        const isInterval = $("scheduleMode").value === "interval";
        $("intervalField").hidden = !isInterval;
        $("timesField").hidden = isInterval;
        $("intervalMinutes").required = isInterval;
        $("specificTimes").required = !isInterval;
    }

    function selectedMedia() {
        return mediaItems.find((item) => item.filename === mediaSelect.value) || null;
    }

    async function loadMediaLibrary() {
        const data = await api("/api/media");
        mediaItems = Array.isArray(data.media) ? data.media : [];

        mediaSelect.replaceChildren();
        const placeholder = document.createElement("option");
        placeholder.value = "";
        placeholder.textContent = mediaItems.length
            ? "Choose a video or image"
            : "No media found - upload files in Media Manager";
        mediaSelect.appendChild(placeholder);

        mediaItems.forEach((item) => {
            const option = document.createElement("option");
            option.value = item.filename;
            const kind = item.type === "video" ? "Video" : "Image";
            option.textContent = `${item.filename} (${kind})`;
            option.dataset.mediaType = item.type || "";
            option.dataset.mediaUrl = item.url || `/api/media/${encodeURIComponent(item.filename)}`;
            mediaSelect.appendChild(option);
        });

        $("mediaHelp").textContent = mediaItems.length
            ? `${data.video_count ?? ""} videos and ${data.image_count ?? ""} images available in Media Manager.`
            : "Open Media Manager and upload the required video or image first.";

        updatePreviewButton();
    }

    function updatePreviewButton() {
        $("previewMediaButton").disabled = !selectedMedia();
    }

    function closePreview() {
        $("adsPreviewBody").replaceChildren();
        previewModal.hidden = true;
    }

    function openPreview() {
        const item = selectedMedia();
        if (!item) return;

        const body = $("adsPreviewBody");
        body.replaceChildren();

        const url = item.url || `/api/media/${encodeURIComponent(item.filename)}`;
        if (item.type === "video") {
            const video = document.createElement("video");
            video.src = url;
            video.controls = true;
            video.autoplay = true;
            video.playsInline = true;
            body.appendChild(video);
        } else {
            const image = document.createElement("img");
            image.src = url;
            image.alt = item.filename;
            body.appendChild(image);
        }

        $("adsPreviewFilename").textContent = item.filename;
        previewModal.hidden = false;
    }

    function scheduleDescription(ad) {
        if (ad.schedule_mode === "interval") {
            return `Every ${ad.interval_minutes} minutes`;
        }
        return `At ${(ad.times || []).join(", ")}`;
    }

    function renderAdvertisements() {
        if (!advertisements.length) {
            list.innerHTML = '<p class="ads-empty">No advertisements configured for this site yet.</p>';
            return;
        }

        list.innerHTML = advertisements.map((ad) => {
            const days = (ad.weekdays || []).map((day) => day.toUpperCase()).join(", ");
            const mediaKind = ad.media_type === "video" ? "Video" : "Image";
            const dates = ad.start_date || ad.end_date
                ? `${ad.start_date || "No start date"} to ${ad.end_date || "No end date"}`
                : "No date limit";
            return `
                <article class="ads-item">
                    <div class="ads-item-main">
                        <div class="ads-item-title-row">
                            <h3>${escapeHtml(ad.name)}</h3>
                            <span class="ads-status ${ad.enabled ? "is-enabled" : "is-disabled"}">
                                ${ad.enabled ? "Enabled" : "Disabled"}
                            </span>
                        </div>
                        <p class="ads-media-name">${escapeHtml(ad.media_filename)} · ${mediaKind}</p>
                        <p>${escapeHtml(scheduleDescription(ad))}</p>
                        <p>${escapeHtml(days)} · ${escapeHtml(ad.start_time)}–${escapeHtml(ad.end_time)}</p>
                        <p>${escapeHtml(dates)} · Priority ${Number(ad.priority)}</p>
                        ${ad.media_type === "image"
                            ? `<p>Image display: ${Number(ad.image_duration_seconds)} seconds</p>`
                            : ""}
                    </div>
                    <div class="ads-item-actions">
                        <button type="button" class="ads-button ads-button-secondary"
                                data-edit-id="${escapeHtml(ad.id)}">Edit</button>
                        <button type="button" class="ads-button ads-button-danger"
                                data-delete-id="${escapeHtml(ad.id)}">Delete</button>
                    </div>
                </article>`;
        }).join("");

        list.querySelectorAll("[data-edit-id]").forEach((button) => {
            button.addEventListener("click", () => {
                const record = advertisements.find((item) => item.id === button.dataset.editId);
                if (record) editAdvertisement(record);
            });
        });

        list.querySelectorAll("[data-delete-id]").forEach((button) => {
            button.addEventListener("click", () => deleteAdvertisement(button.dataset.deleteId));
        });
    }

    async function loadAdvertisements() {
        list.textContent = "Loading schedules…";
        const data = await api("/api/advertisements");
        advertisements = Array.isArray(data.advertisements) ? data.advertisements : [];
        renderAdvertisements();
    }

    function resetForm() {
        form.reset();
        $("adId").value = "";
        $("scheduleMode").value = "interval";
        $("startTime").value = "09:00";
        $("endTime").value = "18:00";
        $("intervalMinutes").value = "30";
        $("specificTimes").value = "";
        $("startDate").value = "";
        $("endDate").value = "";
        $("imageDuration").value = "30";
        $("priority").value = "100";
        $("adEnabled").checked = true;
        setSelectedDays(["mon", "tue", "wed", "thu", "fri"]);
        updateScheduleMode();
        updatePreviewButton();
        $("adsFormTitle").textContent = "New advertisement";
    }

    function editAdvertisement(ad) {
        $("adId").value = ad.id;
        $("adName").value = ad.name;
        $("adMedia").value = ad.media_filename;
        $("scheduleMode").value = ad.schedule_mode;
        $("startTime").value = ad.start_time;
        $("endTime").value = ad.end_time;
        $("intervalMinutes").value = ad.interval_minutes ?? 30;
        $("specificTimes").value = (ad.times || []).join(", ");
        $("startDate").value = ad.start_date || "";
        $("endDate").value = ad.end_date || "";
        $("imageDuration").value = ad.image_duration_seconds ?? 30;
        $("priority").value = ad.priority ?? 100;
        $("adEnabled").checked = Boolean(ad.enabled);
        setSelectedDays(ad.weekdays || []);
        updateScheduleMode();
        updatePreviewButton();

        $("adsFormTitle").textContent = "Edit advertisement";
        formPanel.hidden = false;
        formPanel.scrollIntoView({ behavior: "smooth", block: "start" });
    }

    async function deleteAdvertisement(id) {
        if (!window.confirm("Delete this advertisement schedule?")) return;
        hideMessage();
        try {
            await api(`/api/advertisements/${encodeURIComponent(id)}`, { method: "DELETE" });
            showMessage("Advertisement schedule deleted.");
            await loadAdvertisements();
        } catch (error) {
            showMessage(error.message, true);
        }
    }

    function buildPayload() {
        const mode = $("scheduleMode").value;
        const rawTimes = $("specificTimes").value
            .split(",")
            .map((value) => value.trim())
            .filter(Boolean);

        return {
            name: $("adName").value.trim(),
            media_filename: mediaSelect.value,
            enabled: $("adEnabled").checked,
            schedule_mode: mode,
            weekdays: getSelectedDays(),
            start_time: $("startTime").value,
            end_time: $("endTime").value,
            interval_minutes: mode === "interval" ? Number($("intervalMinutes").value) : null,
            times: mode === "specific_times" ? rawTimes : [],
            start_date: $("startDate").value || null,
            end_date: $("endDate").value || null,
            image_duration_seconds: Number($("imageDuration").value),
            priority: Number($("priority").value)
        };
    }

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        hideMessage();

        const payload = buildPayload();
        if (!payload.weekdays.length) {
            showMessage("Select at least one day of the week.", true);
            return;
        }
        if (payload.schedule_mode === "specific_times" && !payload.times.length) {
            showMessage("Enter at least one specific playback time.", true);
            return;
        }

        const id = $("adId").value;
        const url = id
            ? `/api/advertisements/${encodeURIComponent(id)}`
            : "/api/advertisements";

        try {
            await api(url, {
                method: id ? "PUT" : "POST",
                body: JSON.stringify(payload)
            });
            showMessage("Advertisement schedule saved for this site.");
            resetForm();
            formPanel.hidden = true;
            await loadAdvertisements();
        } catch (error) {
            showMessage(error.message, true);
        }
    });

    $("newAdButton").addEventListener("click", () => {
        hideMessage();
        resetForm();
        formPanel.hidden = false;
        formPanel.scrollIntoView({ behavior: "smooth", block: "start" });
    });

    $("cancelAdButton").addEventListener("click", () => {
        formPanel.hidden = true;
        resetForm();
    });

    $("refreshAdsButton").addEventListener("click", async () => {
        hideMessage();
        try {
            await Promise.all([loadMediaLibrary(), loadAdvertisements()]);
            showMessage("Media library and schedules refreshed.");
        } catch (error) {
            showMessage(error.message, true);
        }
    });

    $("scheduleMode").addEventListener("change", updateScheduleMode);
    mediaSelect.addEventListener("change", updatePreviewButton);
    $("previewMediaButton").addEventListener("click", openPreview);
    $("closePreviewButton").addEventListener("click", closePreview);
    previewModal.querySelector("[data-close-preview]").addEventListener("click", closePreview);

    Promise.all([loadMediaLibrary(), loadAdvertisements()]).catch((error) => {
        showMessage(error.message, true);
        if (mediaSelect.options.length === 0) {
            mediaSelect.innerHTML = '<option value="">Unable to load media library</option>';
        }
    });

    updateScheduleMode();
})();