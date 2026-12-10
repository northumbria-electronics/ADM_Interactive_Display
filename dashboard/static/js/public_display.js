(() => {
  "use strict";
  // Double-buffered display (FR11). The next item loads in the hidden layer
  // and is brought to the front only once it is actually playing (or, for an
  // image, decoded). Ended videos keep their last frame on screen until the
  // next item takes over, so the screen never goes black between items.
  const POLL_MS = 100;
  const layers = ["layerA", "layerB"].map(id => {
    const root = document.getElementById(id);
    return { root, video: root.querySelector("video"), image: root.querySelector("img") };
  });
  const notice = document.getElementById("notice");
  const status = document.getElementById("status");
  const startButton = document.getElementById("startButton");

  let front = null;          // layer currently visible
  let shownToken = null;     // token of the item in front
  let loadingToken = null;   // token being prepared in the back layer
  let finishedToken = null;  // ended/failed; never replay it
  let imageTimer = null;
  const reported = new Set();

  function showNotice(text, withButton = false) {
    status.textContent = text;
    startButton.hidden = !withButton;
    notice.hidden = false;
  }
  function hideNotice() { notice.hidden = true; }

  async function sendEvent(token, event, detail = "") {
    const key = `${token}:${event === "started" ? "s" : "e"}`;
    if (!token || reported.has(key)) return;
    reported.add(key);
    try {
      const r = await fetch("/api/public-display/event", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({token, event, detail})
      });
      if (!r.ok) console.warn("ADM event rejected:", r.status);
    } catch (e) { console.error("Could not report playback event", e); }
  }

  function backLayer() { return front === layers[0] ? layers[1] : layers[0]; }

  function resetLayer(layer) {
    layer.video.onplaying = layer.video.onended = layer.video.onerror = null;
    layer.image.onload = layer.image.onerror = null;
    layer.video.pause();
    layer.video.removeAttribute("src");
    layer.video.load();
    layer.video.loop = false;
    layer.image.removeAttribute("src");
  }

  function bringToFront(layer, req) {
    const swappedAt = Date.now();
    window.clearTimeout(imageTimer);
    const old = front;
    layer.root.classList.add("front");
    front = layer;
    shownToken = req.token;
    loadingToken = null;
    if (old && old !== layer) {
      old.root.classList.remove("front");
      // Release the old item only after the new one is painted.
      requestAnimationFrame(() => requestAnimationFrame(() => {
        if (front !== old) resetLayer(old);
      }));
    }
    hideNotice();
    // Wall-clock time of the swap, for ADM's response-time log (7.1.1).
    sendEvent(req.token, "started", `shown_at=${swappedAt}`);
  }

  function fail(req, detail) {
    finishedToken = req.token;
    if (loadingToken === req.token) loadingToken = null;
    sendEvent(req.token, "error", detail);
    // Keep whatever is already on screen; ADM moves the queue on.
  }

  function prepare(req) {
    const layer = backLayer();
    resetLayer(layer);
    loadingToken = req.token;

    if (req.media_type === "image") {
      layer.video.hidden = true;
      layer.image.hidden = false;
      layer.image.onload = () => {
        if (loadingToken !== req.token) return;
        bringToFront(layer, req);
        if (!req.loop) {
          const ms = Math.max(1, Number(req.image_duration_s) || 10) * 1000;
          imageTimer = window.setTimeout(() => {
            finishedToken = req.token;
            sendEvent(req.token, "ended");   // image stays until replaced
          }, ms);
        }
      };
      layer.image.onerror = () => fail(req, "Image could not be loaded");
      layer.image.src = req.video_url;
      return;
    }

    const video = layer.video;
    layer.image.hidden = true;
    video.hidden = false;
    video.muted = true;               // audio is out of scope; muted always autoplays
    video.loop = Boolean(req.loop);   // idle content loops until replaced
    video.onplaying = () => {
      if (loadingToken === req.token) bringToFront(layer, req);
    };
    video.onended = () => {
      if (video.loop) return;
      finishedToken = req.token;
      sendEvent(req.token, "ended");  // last frame stays on screen
    };
    video.onerror = () => {
      fail(req, video.error ? `HTML5 media error ${video.error.code}` : "HTML5 playback error");
    };
    video.src = req.video_url;
    video.play().catch(() => {
      if (loadingToken !== req.token) return;
      showNotice("Tap to start the display", true);
    });
  }

  startButton.addEventListener("click", () => {
    const layer = backLayer();
    if (layer.video.getAttribute("src")) layer.video.play().catch(() => {});
    hideNotice();
  });

  let inFlight = false;
  async function refresh() {
    if (inFlight) return;
    inFlight = true;
    try {
      const r = await fetch("/api/public-display/state", {cache: "no-store"});
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const req = (await r.json()).request;
      if (notice.dataset.kind === "connection") { hideNotice(); delete notice.dataset.kind; }
      if (!req) return;                           // keep the current picture
      if (req.token === finishedToken) return;    // already played
      if (req.token === shownToken || req.token === loadingToken) return;
      prepare(req);
    } catch (e) {
      notice.dataset.kind = "connection";
      showNotice("Cannot connect to ADM. Check that the ADM service is running.");
    } finally {
      inFlight = false;
    }
  }

  refresh();
  window.setInterval(refresh, POLL_MS);
})();
