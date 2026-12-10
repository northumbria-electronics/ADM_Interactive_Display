
/* =========================================================
   ADM MEDIA MANAGER
   ========================================================= */

document.addEventListener("DOMContentLoaded", () => {

    const API = "/api/media";

    const ALLOWED_EXTENSIONS = [
        ".mp4", ".jpg", ".jpeg", ".png", ".webp", ".gif"
    ];

    const MAX_FILE_SIZE = 500 * 1024 * 1024;

    const fileInput = document.getElementById("mediaFileInput");
    const browseButton = document.getElementById("browseMediaButton");
    const uploadButton = document.getElementById("uploadMediaButton");
    const clearButton = document.getElementById("clearSelectionButton");
    const dropZone = document.getElementById("mediaDropZone");
    const selectedFiles = document.getElementById("selectedFiles");

    const grid = document.getElementById("mediaGrid");
    const searchInput = document.getElementById("mediaSearch");
    const filterSelect = document.getElementById("mediaFilter");
    const refreshButton = document.getElementById("refreshMediaButton");

    const messageBox = document.getElementById("mediaMessage");
    const emptyMessage = document.getElementById("emptyMediaMessage");

    const totalMedia = document.getElementById("totalMedia");
    const totalVideos = document.getElementById("totalVideos");
    const totalImages = document.getElementById("totalImages");

    const progressArea = document.getElementById("uploadProgressArea");
    const progressBar = document.getElementById("uploadProgressBar");
    const progressText = document.getElementById("uploadProgressText");

    const previewModal = document.getElementById("mediaPreviewModal");
    const previewFilename = document.getElementById("previewFilename");
    const previewContent = document.getElementById("mediaPreviewContent");
    const closePreviewButton = document.getElementById("closePreviewButton");

    let selectedFileList = [];
    let mediaItems = [];
    let uploading = false;


    /* -----------------------------------------------------
       HELPERS
       ----------------------------------------------------- */

    function escapeHTML(value) {
        return String(value).replace(/[&<>"']/g, character => ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#39;"
        })[character]);
    }


    function getExtension(filename) {
        const index = filename.lastIndexOf(".");
        return index >= 0
            ? filename.substring(index).toLowerCase()
            : "";
    }


    function isAllowedFile(file) {
        return ALLOWED_EXTENSIONS.includes(
            getExtension(file.name)
        );
    }


    function formatSize(bytes) {
        if (bytes < 1024) return `${bytes} B`;
        if (bytes < 1024 * 1024) {
            return `${(bytes / 1024).toFixed(1)} KB`;
        }
        if (bytes < 1024 * 1024 * 1024) {
            return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
        }
        return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
    }


    function showMessage(message, type = "info") {
        messageBox.textContent = message;
        messageBox.className = `media-message ${type}`;
        messageBox.classList.remove("hidden");
    }


    function clearMessage() {
        messageBox.textContent = "";
        messageBox.className = "media-message hidden";
    }


    function setUploadingState(state) {
        uploading = state;

        uploadButton.disabled =
            state || selectedFileList.length === 0;

        clearButton.disabled =
            state || selectedFileList.length === 0;

        browseButton.disabled = state;
        refreshButton.disabled = state;
    }


    /* -----------------------------------------------------
       FILE SELECTION
       ----------------------------------------------------- */

    function addSelectedFiles(files) {

        const newFiles = Array.from(files);
        const errors = [];

        for (const file of newFiles) {

            if (!isAllowedFile(file)) {
                errors.push(`${file.name}: unsupported format`);
                continue;
            }

            if (file.size === 0) {
                errors.push(`${file.name}: empty file`);
                continue;
            }

            if (file.size > MAX_FILE_SIZE) {
                errors.push(`${file.name}: exceeds 500 MB`);
                continue;
            }

            const duplicate = selectedFileList.some(existing =>
                existing.name === file.name &&
                existing.size === file.size &&
                existing.lastModified === file.lastModified
            );

            if (!duplicate) {
                selectedFileList.push(file);
            }
        }

        renderSelectedFiles();

        if (errors.length) {
            showMessage(errors.join(" | "), "error");
        } else if (selectedFileList.length) {
            clearMessage();
        }
    }


    function renderSelectedFiles() {

        selectedFiles.innerHTML = "";

        if (!selectedFileList.length) {
            selectedFiles.classList.add("hidden");
            uploadButton.disabled = true;
            clearButton.disabled = true;
            return;
        }

        selectedFiles.classList.remove("hidden");

        selectedFiles.innerHTML = selectedFileList.map(file => `
            <div class="selected-file-row">
                <span class="selected-file-name">
                    ${escapeHTML(file.name)}
                </span>
                <span class="selected-file-size">
                    ${formatSize(file.size)}
                </span>
            </div>
        `).join("");

        uploadButton.disabled = uploading;
        clearButton.disabled = uploading;
    }


    browseButton.addEventListener("click", () => {
        fileInput.click();
    });


    fileInput.addEventListener("change", () => {
        addSelectedFiles(fileInput.files);
        fileInput.value = "";
    });


    clearButton.addEventListener("click", () => {
        selectedFileList = [];
        renderSelectedFiles();
        clearMessage();
    });


    /* -----------------------------------------------------
       DRAG AND DROP
       ----------------------------------------------------- */

    ["dragenter", "dragover"].forEach(eventName => {
        dropZone.addEventListener(eventName, event => {
            event.preventDefault();
            dropZone.classList.add("drag-active");
        });
    });


    ["dragleave", "drop"].forEach(eventName => {
        dropZone.addEventListener(eventName, event => {
            event.preventDefault();
            dropZone.classList.remove("drag-active");
        });
    });


    dropZone.addEventListener("drop", event => {
        addSelectedFiles(event.dataTransfer.files);
    });


    /* -----------------------------------------------------
       UPLOAD
       ----------------------------------------------------- */

    uploadButton.addEventListener("click", uploadSelectedFiles);


    function uploadSelectedFiles() {

        if (uploading || selectedFileList.length === 0) {
            return;
        }

        const formData = new FormData();

        selectedFileList.forEach(file => {
            formData.append("files", file);
        });

        const totalFiles = selectedFileList.length;

        setUploadingState(true);

        progressArea.classList.remove("hidden");
        progressBar.style.width = "0%";
        progressText.textContent = "Starting upload...";

        const request = new XMLHttpRequest();

        request.open("POST", `${API}/upload`);
        request.responseType = "json";

        request.upload.addEventListener("progress", event => {

            if (!event.lengthComputable) return;

            const percent = Math.round(
                (event.loaded / event.total) * 100
            );

            progressBar.style.width = `${percent}%`;

            progressText.textContent =
                `Uploading ${totalFiles} file(s): ${percent}%`;
        });


        request.addEventListener("load", async () => {

            setUploadingState(false);

            const result = request.response;

            if (request.status < 200 || request.status >= 300) {
                const detail = result?.detail;
                const message = typeof detail === "string"
                    ? detail
                    : "Upload failed. Please check the selected files.";

                showMessage(message, "error");
                progressText.textContent = "Upload failed.";
                return;
            }

            const uploadedCount = result.uploaded_count || 0;
            const errorCount = result.error_count || 0;

            selectedFileList = [];
            renderSelectedFiles();

            progressBar.style.width = "100%";

            if (errorCount) {
                const errorDetails = (result.errors || [])
                    .map(item => `${item.filename}: ${item.error}`)
                    .join(" | ");

                showMessage(
                    `${uploadedCount} file(s) uploaded. ` +
                    `${errorCount} failed. ${errorDetails}`,
                    uploadedCount ? "info" : "error"
                );
            } else {
                showMessage(
                    `${uploadedCount} file(s) uploaded successfully.`,
                    "success"
                );
            }

            progressText.textContent = "Upload complete.";

            await loadMedia();
        });


        request.addEventListener("error", () => {
            setUploadingState(false);
            showMessage(
                "Network error during upload. Please try again.",
                "error"
            );
            progressText.textContent = "Upload interrupted.";
        });


        request.addEventListener("abort", () => {
            setUploadingState(false);
            showMessage("Upload was cancelled.", "error");
        });


        request.send(formData);
    }


    /* -----------------------------------------------------
       LOAD MEDIA LIBRARY
       ----------------------------------------------------- */

    async function loadMedia() {

        grid.innerHTML = `
            <div class="media-loading">
                Loading media library...
            </div>
        `;

        emptyMessage.classList.add("hidden");

        try {

            const response = await fetch(API, {
                cache: "no-store"
            });

            if (!response.ok) {
                throw new Error("Unable to load media library.");
            }

            const result = await response.json();

            mediaItems = result.media || [];

            totalMedia.textContent = result.count || 0;
            totalVideos.textContent = result.video_count || 0;
            totalImages.textContent = result.image_count || 0;

            renderMediaGrid();

        } catch (error) {

            grid.innerHTML = "";
            showMessage(error.message, "error");

        }
    }


    /* -----------------------------------------------------
       RENDER MEDIA GRID
       ----------------------------------------------------- */

    function renderMediaGrid() {

        const search = searchInput.value.trim().toLowerCase();
        const filter = filterSelect.value;

        const filteredItems = mediaItems.filter(item => {

            const matchesSearch =
                item.filename.toLowerCase().includes(search);

            const matchesType =
                filter === "all" || item.type === filter;

            return matchesSearch && matchesType;
        });


        grid.innerHTML = "";

        if (!filteredItems.length) {
            emptyMessage.classList.remove("hidden");
            return;
        }

        emptyMessage.classList.add("hidden");


        grid.innerHTML = filteredItems.map((item, index) => {

            const filename = escapeHTML(item.filename);
            const url = API + "/" + encodeURIComponent(item.filename);

            let preview;

            if (item.type === "image") {

                preview = `
                    <img
                        src="${url}"
                        alt="${filename}"
                        loading="lazy"
                    >
                `;

            } else {

                preview = `
                    <video
                        src="${url}"
                        muted
                        preload="metadata"
                        playsinline>
                    </video>
                    <span class="media-video-placeholder">▶</span>
                `;
            }


            const assignment = item.referenced
                ? `
                    <div class="media-assignment-status">
                        Assigned to: ${
                            escapeHTML(item.referenced_by.join(", "))
                        }
                    </div>
                `
                : `
                    <div class="media-unassigned-status">
                        Not currently assigned to a zone
                    </div>
                `;


            const deleteButton = item.can_delete
                ? `
                    <button
                        type="button"
                        class="btn btn-danger"
                        data-action="delete"
                        data-index="${index}">
                        Delete
                    </button>
                `
                : `
                    <button
                        type="button"
                        class="btn btn-danger media-delete-disabled"
                        disabled
                        title="This file is assigned to a site">
                        In Use
                    </button>
                `;


            return `
                <article class="media-card">

                    <div class="media-card-preview">
                        ${preview}
                        <span class="media-type-badge">
                            ${escapeHTML(item.type)}
                        </span>
                    </div>

                    <div class="media-card-body">

                        <h3 class="media-card-filename">
                            ${filename}
                        </h3>

                        <div class="media-card-meta">
                            <span>${escapeHTML(item.extension)}</span>
                            <span>${formatSize(item.size_bytes)}</span>
                        </div>

                        ${assignment}

                        <div class="media-card-actions">

                            <button
                                type="button"
                                class="btn btn-secondary"
                                data-action="preview"
                                data-index="${index}">
                                Preview
                            </button>

                            ${deleteButton}

                        </div>

                    </div>

                </article>
            `;

        }).join("");


        // Attach actions to the rendered cards.
        grid.querySelectorAll("[data-action]").forEach(button => {

            button.addEventListener("click", () => {

                const item = filteredItems[
                    Number(button.dataset.index)
                ];

                if (!item) return;

                if (button.dataset.action === "preview") {
                    openPreview(item);
                }

                if (button.dataset.action === "delete") {
                    deleteMedia(item);
                }

            });

        });

    }


    searchInput.addEventListener("input", renderMediaGrid);
    filterSelect.addEventListener("change", renderMediaGrid);
    refreshButton.addEventListener("click", loadMedia);


    /* -----------------------------------------------------
       PREVIEW
       ----------------------------------------------------- */

    function openPreview(item) {

        const url = API + "/" + encodeURIComponent(item.filename);

        previewFilename.textContent = item.filename;
        previewContent.innerHTML = "";

        let element;

        if (item.type === "image") {

            element = document.createElement("img");
            element.src = url;
            element.alt = item.filename;

        } else {

            element = document.createElement("video");
            element.src = url;
            element.controls = true;
            element.autoplay = true;
            element.playsInline = true;
        }

        previewContent.appendChild(element);
        previewModal.classList.remove("hidden");
    }


    function closePreview() {

        const video = previewContent.querySelector("video");

        if (video) {
            video.pause();
            video.removeAttribute("src");
            video.load();
        }

        previewContent.innerHTML = "";
        previewModal.classList.add("hidden");
    }


    closePreviewButton.addEventListener("click", closePreview);


    previewModal.addEventListener("click", event => {
        if (event.target === previewModal) {
            closePreview();
        }
    });


    document.addEventListener("keydown", event => {
        if (event.key === "Escape") {
            closePreview();
        }
    });


    /* -----------------------------------------------------
       DELETE MEDIA
       ----------------------------------------------------- */

    async function deleteMedia(item) {

        if (!item.can_delete) {
            showMessage(
                "This media is assigned to a site and cannot be deleted.",
                "error"
            );
            return;
        }

        const confirmed = window.confirm(
            `Delete "${item.filename}" permanently?\n\n` +
            "This cannot be undone."
        );

        if (!confirmed) return;

        try {

            const response = await fetch(
                `${API}/${encodeURIComponent(item.filename)}`,
                { method: "DELETE" }
            );

            const result = await response.json();

            if (!response.ok) {

                const detail = result.detail;

                if (typeof detail === "object" && detail !== null) {
                    throw new Error(
                        `${detail.message} Assigned to: ${
                            (detail.referenced_by || []).join(", ")
                        }`
                    );
                }

                throw new Error(
                    typeof detail === "string"
                        ? detail
                        : "Unable to delete media."
                );
            }

            showMessage(
                `${item.filename} deleted successfully.`,
                "success"
            );

            await loadMedia();

        } catch (error) {

            showMessage(error.message, "error");

        }
    }


    /* -----------------------------------------------------
       INITIALISE
       ----------------------------------------------------- */

    loadMedia();

});
