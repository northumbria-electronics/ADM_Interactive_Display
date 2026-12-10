(() => {
    "use strict";
    const dayInput = document.getElementById("visitorDay");
    const box = document.getElementById("visitorSummary");
    if (!dayInput || !box) return;

    const cell = (tag, text) => { const el = document.createElement(tag); el.textContent = text; el.style.padding = "6px 14px 6px 0"; el.style.textAlign = "left"; return el; };
    function table(headers, rows) {
        const t = document.createElement("table");
        t.style.borderCollapse = "collapse";
        t.style.fontSize = "13px";
        const head = document.createElement("tr");
        headers.forEach(h => { const th = cell("th", h); th.style.color = "var(--text-secondary)"; head.appendChild(th); });
        t.appendChild(head);
        rows.forEach(r => { const tr = document.createElement("tr"); r.forEach(v => tr.appendChild(cell("td", v))); t.appendChild(tr); });
        return t;
    }

    async function load() {
        try {
            const r = await fetch(`/api/visitors/summary?day=${encodeURIComponent(dayInput.value)}`, {cache: "no-store"});
            const data = await r.json();
            if (!r.ok) throw new Error(data.detail || "Request failed");
            box.replaceChildren();
            if (!data.total_visits && !data.plays.length) {
                box.textContent = "No visitors recorded on this day.";
                return;
            }
            const total = document.createElement("p");
            total.textContent = `${data.total_visits} zone visit${data.total_visits === 1 ? "" : "s"}`;
            total.style.margin = "0 0 10px";
            box.appendChild(total);
            box.appendChild(table(["Zone", "Visits", "Average stay"],
                data.zones.map(z => [z.zone, String(z.visits), z.average_stay_s == null ? "–" : `${z.average_stay_s} s`])));
            if (data.plays.length) {
                const gap = document.createElement("div"); gap.style.height = "14px"; box.appendChild(gap);
                box.appendChild(table(["Content", "Played to the end"], data.plays.map(p => [p.media, String(p.count)])));
            }
        } catch (error) {
            box.textContent = `Could not load visitor activity: ${error.message}`;
        }
    }

    // Live "Video Playback" card: what is on the display right now.
    const playback = document.getElementById("playbackStatus");
    const playbackDetail = document.getElementById("playbackDetail");
    async function loadPlayback() {
        if (!playback) return;
        try {
            const d = await (await fetch("/api/display/status", {cache: "no-store"})).json();
            if (!d.runtime_running) {
                playback.textContent = "ADM is stopped";
                playback.className = "text-warning";
                if (playbackDetail) playbackDetail.textContent = "Start ADM to play content.";
                return;
            }
            const zone = String(d.zone_id || "");
            const source = zone === "idle_loop" ? "Idle content"
                : zone.startsWith("scheduled_ad:") ? "Scheduled advert"
                : zone ? `Zone ${zone}` : "";
            playback.textContent = d.playing && d.video_filename ? `Playing ${d.video_filename}` : "Nothing playing";
            playback.className = d.playing ? "text-success" : "text-muted";
            if (playbackDetail) {
                playbackDetail.textContent = d.playing
                    ? `${source}, shown on the ${d.video_output_mode === "browser" ? "kiosk display" : "GStreamer output"}`
                    : "Set idle content on the Idle Screen page so the display is never blank.";
            }
        } catch (e) {
            playback.textContent = "Status unavailable";
        }
    }
    loadPlayback();
    window.setInterval(loadPlayback, 2000);

    dayInput.value = new Date().toLocaleDateString("en-CA");
    dayInput.addEventListener("change", load);
    load();
    window.setInterval(load, 30000);
})();
