(() => {
    "use strict";
    const select = document.getElementById("idleMediaSelect");
    const saveButton = document.getElementById("idleSaveButton");
    const message = document.getElementById("idleMessage");
    const preview = document.getElementById("idlePreview");
    const current = document.getElementById("idleCurrent");
    let saved = "";

    function say(text, kind) {
        message.textContent = text;
        message.className = `idle-message ${kind === "error" ? "text-danger" : kind === "ok" ? "text-success" : ""}`;
    }

    function showPreview(item) {
        preview.replaceChildren();
        if (!item) {
            const p = document.createElement("p");
            p.textContent = "No idle content. The last picture shown stays on screen.";
            preview.appendChild(p);
            return;
        }
        if (item.type === "image") {
            const img = document.createElement("img");
            img.src = item.url;
            img.alt = item.filename;
            preview.appendChild(img);
        } else {
            const video = document.createElement("video");
            video.src = item.url;
            video.muted = true;
            video.loop = true;
            video.autoplay = true;
            video.playsInline = true;
            preview.appendChild(video);
        }
    }

    function describeSaved() {
        current.textContent = saved
            ? `Currently showing ${saved} when the area is empty.`
            : "No idle content is set.";
    }

    let media = [];
    function selectedItem() {
        return media.find(item => item.filename === select.value) || null;
    }

    async function load() {
        try {
            const [mediaResponse, settingsResponse] = await Promise.all([
                fetch("/api/media/", {cache: "no-store"}),
                fetch("/api/site-settings", {cache: "no-store"}),
            ]);
            if (!mediaResponse.ok || !settingsResponse.ok) throw new Error("Request failed");
            media = (await mediaResponse.json()).media || [];
            const settings = await settingsResponse.json();
            saved = settings.idle_media ? settings.idle_media.filename : "";

            select.replaceChildren();
            const none = new Option("No idle content", "");
            select.add(none);
            for (const [label, type] of [["Videos", "video"], ["Images", "image"]]) {
                const items = media.filter(item => item.type === type);
                if (!items.length) continue;
                const group = document.createElement("optgroup");
                group.label = label;
                items.forEach(item => group.appendChild(new Option(item.filename, item.filename)));
                select.appendChild(group);
            }
            select.value = saved;
            showPreview(selectedItem());
            describeSaved();
        } catch (error) {
            say("Could not load the media list. Check that the ADM service is running.", "error");
        }
    }

    select.addEventListener("change", () => {
        showPreview(selectedItem());
        say(select.value === saved ? "" : "Not saved yet.", "");
    });

    saveButton.addEventListener("click", async () => {
        saveButton.disabled = true;
        const item = selectedItem();
        const body = item
            ? {idle_media: {filename: item.filename, type: item.type}}
            : {clear_idle_media: true};
        try {
            const response = await fetch("/api/site-settings", {
                method: "PUT",
                headers: {"Content-Type": "application/json"},
                body: JSON.stringify(body),
            });
            const data = await response.json().catch(() => ({}));
            if (!response.ok) throw new Error(data.detail || `Save failed (${response.status})`);
            saved = data.idle_media ? data.idle_media.filename : "";
            describeSaved();
            say(saved ? "Saved. The display switches to it within a few seconds." : "Saved. Idle content removed.", "ok");
        } catch (error) {
            say(error.message, "error");
        } finally {
            saveButton.disabled = false;
        }
    });

    load();
})();
