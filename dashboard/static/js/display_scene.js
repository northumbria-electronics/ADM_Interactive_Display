/* ADM Display Monitor: live site zones, visitor tracks and playback diagnostics.
   Uses existing ADM APIs and runtime objects; no synthetic visitor data. */
(() => {
  "use strict";
  const zonesPanel = document.querySelector('.dm-view-panel[data-panel="zones"]');
  const tracksPanel = document.querySelector('.dm-view-panel[data-panel="tracking"]');
  if (!zonesPanel || !tracksPanel) return;

  function mount(panel, mode) {
    const host = panel.querySelector(".dm-empty-state") || panel;
    host.className = "dm-scene-view";
    host.innerHTML = `
      <div class="dm-scene-toolbar">
        <div>
          <strong>${mode === "zones" ? "Configured site zones" : "Live visitor detection"}</strong>
          <span class="dm-scene-status">Loading current ADM data…</span>
        </div>
        <div class="dm-scene-meta"></div>
      </div>
      <div class="dm-scene-canvas-wrap">
        <canvas aria-label="${mode === "zones" ? "Configured zone polygons and buffer regions" : "Live visitor tracking positions"}"></canvas>
      </div>
      <div class="dm-scene-list"></div>
      <p class="dm-scene-help"></p>`;
    return {
      panel, mode, canvas: host.querySelector("canvas"),
      status: host.querySelector(".dm-scene-status"),
      meta: host.querySelector(".dm-scene-meta"),
      list: host.querySelector(".dm-scene-list"),
      help: host.querySelector(".dm-scene-help")
    };
  }
  const views = [mount(zonesPanel, "zones"), mount(tracksPanel, "tracking")];
  let scene = null, scanPoints = [], timer = null, busy = false;
  const RANGE_M = 5;

  const visible = v => !v.panel.hidden && v.panel.getClientRects().length > 0;
  const visibleAny = () => views.some(visible);

  function makeEl(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function renderList(v) {
    v.list.replaceChildren();
    if (v.mode === "zones") {
      const zones = scene?.zones || [];
      if (!zones.length) {
        v.list.append(makeEl("p", "dm-scene-empty", "No zones are configured for the selected installation site. Use Zone Editor to create site-specific polygons."));
      }
      zones.forEach(zone => {
        const row = makeEl("div", "dm-scene-row");
        const swatch = makeEl("span", "dm-zone-swatch");
        swatch.style.background = zone.color || "#35c994";
        const info = makeEl("span", "dm-scene-row-info");
        info.append(makeEl("strong", "", `${zone.name} (${zone.id})`));
        info.append(makeEl("small", "", `${zone.enabled ? "Enabled" : "Disabled"} · Buffer ${Number(zone.buffer_distance_m || 0).toFixed(2)} m · ${zone.points?.length || 0} vertices`));
        const media = zone.media?.filename || "No media assigned";
        row.append(swatch, info, makeEl("span", "dm-scene-row-media", media));
        v.list.append(row);
      });
      v.help.textContent = "Zone polygons and buffer distances are read from the selected site's saved configuration. Buffer bands are drawn from each polygon's own geometry and configured distance. Edit boundaries in Zone Editor.";
    } else {
      const tracks = scene?.tracks || [];
      if (!tracks.length) {
        v.list.append(makeEl("p", "dm-scene-empty", "No visitor tracks are currently detected. Positions will appear only when the ADM detection engine reports real tracks."));
      }
      tracks.forEach(track => {
        const row = makeEl("div", "dm-scene-row");
        const info = makeEl("span", "dm-scene-row-info");
        info.append(makeEl("strong", "", `Visitor track ${track.track_id}`));
        const zones = (track.zone_ids || []).length ? track.zone_ids.join(", ") : "Outside configured zones";
        info.append(makeEl("small", "", `${zones} · ${Number(track.speed_mps || 0).toFixed(2)} m/s · ${track.is_moving ? "Moving" : "Stationary"}`));
        row.append(makeEl("span", "dm-track-dot"), info);
        v.list.append(row);
      });
      const summary = scene?.tracking_summary || {};
      v.help.textContent = `Actual runtime tracks: ${summary.tracked_object_count ?? tracks.length}. Zone entries: ${summary.entry_event_count ?? 0}. Zone exits: ${summary.exit_event_count ?? 0}. No visitor positions are fabricated.`;
    }
  }

  function draw(v) {
    const canvas = v.canvas, ctx = canvas.getContext("2d");
    const rect = canvas.getBoundingClientRect();
    const w = rect.width, h = rect.height;
    if (!w || !h) return;
    const dpr = window.devicePixelRatio || 1;
    if (canvas.width !== Math.round(w*dpr) || canvas.height !== Math.round(h*dpr)) {
      canvas.width = Math.round(w*dpr); canvas.height = Math.round(h*dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = "#08121a"; ctx.fillRect(0, 0, w, h);
    const scale = Math.min(w, h) / (2 * RANGE_M);
    const cx = w/2, cy = h/2;
    const xy = (x,y) => [cx + Number(x)*scale, cy - Number(y)*scale];

    // Shared sensor coordinate grid.
    for (let r=1; r<=RANGE_M; r++) {
      ctx.beginPath(); ctx.arc(cx, cy, r*scale, 0, Math.PI*2);
      ctx.strokeStyle = r===RANGE_M ? "#405867" : "#1b2b36";
      ctx.lineWidth=1; ctx.stroke();
      ctx.fillStyle="#8195a2"; ctx.font="10px Arial"; ctx.textAlign="center";
      ctx.fillText(`${r} m`, cx+r*scale+13, cy-3);
    }
    ctx.strokeStyle="#526b7a"; ctx.beginPath();
    ctx.moveTo(0,cy); ctx.lineTo(w,cy); ctx.moveTo(cx,0); ctx.lineTo(cx,h); ctx.stroke();

    // Latest measured laser points as a spatial reference.
    ctx.fillStyle="rgba(53,201,148,.62)";
    for (const p of scanPoints) {
      if (!Array.isArray(p) || p.length<2) continue;
      const [x,y]=xy(p[0],p[1]);
      if (!Number.isFinite(x)||!Number.isFinite(y)) continue;
      ctx.beginPath(); ctx.arc(x,y,1.5,0,Math.PI*2); ctx.fill();
    }

    if (v.mode === "zones") {
      for (const zone of (scene?.zones || [])) {
        const polygon = zone.points || [];
        if (polygon.length < 3) continue;
        const pts = polygon.map(p => xy(p[0],p[1]));
        ctx.beginPath(); ctx.moveTo(pts[0][0],pts[0][1]);
        pts.slice(1).forEach(p=>ctx.lineTo(p[0],p[1]));
        ctx.closePath();
        const color = zone.color || "#35c994";
        // A round-joined outline with width 2*buffer distance visualises
        // the configured geometric buffer around the actual polygon boundary.
        const buffer = Math.max(0, Number(zone.buffer_distance_m || 0));
        if (buffer > 0) {
          ctx.save(); ctx.strokeStyle=color; ctx.globalAlpha=0.16;
          ctx.lineWidth=2*buffer*scale; ctx.lineJoin="round"; ctx.stroke(); ctx.restore();
        }
        ctx.save(); ctx.globalAlpha=zone.enabled ? 0.20 : 0.07;
        ctx.fillStyle=color; ctx.fill(); ctx.restore();
        ctx.strokeStyle=zone.enabled ? color : "#71808a";
        ctx.lineWidth=2; ctx.setLineDash(zone.enabled ? [] : [6,5]); ctx.stroke(); ctx.setLineDash([]);
        const center=pts.reduce((a,p)=>[a[0]+p[0]/pts.length,a[1]+p[1]/pts.length],[0,0]);
        ctx.fillStyle="#e8eef3"; ctx.font="bold 11px Arial"; ctx.textAlign="center";
        ctx.fillText(zone.name || `Zone ${zone.id}`,center[0],center[1]);
      }
    } else {
      for (const track of (scene?.tracks || [])) {
        const pos=track.position || {}, [x,y]=xy(pos.x,pos.y);
        ctx.beginPath(); ctx.arc(x,y,8,0,Math.PI*2);
        ctx.fillStyle="#ffbd4a"; ctx.fill(); ctx.strokeStyle="#fff"; ctx.lineWidth=1.5; ctx.stroke();
        ctx.fillStyle="#fff"; ctx.font="bold 11px Arial"; ctx.textAlign="left";
        ctx.fillText(`T${track.track_id}`,x+11,y-8);
        const vel=track.velocity || {};
        const vx=Number(vel.x||0), vy=Number(vel.y||0);
        if (Math.hypot(vx,vy)>0.08) {
          ctx.beginPath(); ctx.moveTo(x,y); ctx.lineTo(x+vx*0.6*scale,y-vy*0.6*scale);
          ctx.strokeStyle="#ffbd4a"; ctx.lineWidth=2; ctx.stroke();
        }
      }
    }
    ctx.beginPath(); ctx.arc(cx,cy,4,0,Math.PI*2);
    ctx.fillStyle="#e36b6b"; ctx.fill(); ctx.strokeStyle="#fff"; ctx.stroke();
  }

  function updateViews() {
    if (!scene) return;
    views.forEach(v => {
      const summary=scene.tracking_summary || {};
      v.status.textContent = scene.runtime_running ? "ADM Core online · Live site data" : "ADM Core stopped · Saved site configuration";
      v.status.className = "dm-scene-status" + (scene.runtime_running ? " online" : "");
      v.meta.textContent = v.mode==="zones"
        ? `${scene.site_id || "Selected site"} · ${(scene.zones||[]).length} zones · ${scene.coordinate_frame || "laser"}`
        : `${summary.tracked_object_count ?? (scene.tracks||[]).length} active tracks · ${(scene.zones||[]).length} configured zones`;
      renderList(v); if (visible(v)) draw(v);
    });
  }

  async function poll() {
    if (busy || !visibleAny()) return;
    busy=true;
    try {
      const [sceneResponse, scanResponse] = await Promise.all([
        fetch("/api/display/scene",{cache:"no-store"}),
        fetch("/api/lidar/scan",{cache:"no-store"})
      ]);
      if (!sceneResponse.ok) throw new Error(`Scene API HTTP ${sceneResponse.status}`);
      scene=await sceneResponse.json();
      if (scanResponse.ok) {
        const scan=await scanResponse.json();
        scanPoints=Array.isArray(scan.points) ? scan.points : [];
      }
      updateViews();
      // Media/zone/track fields are owned by display.js (/api/display/status).
      // Writing them here too made them flicker during scheduled adverts.
    } catch (error) {
      views.forEach(v=>{v.status.textContent=`Live scene unavailable: ${error.message}`;v.status.className="dm-scene-status error";});
      console.error("ADM Display scene update failed:",error);
    } finally { busy=false; }
  }

  function start() { if (timer===null) { poll(); timer=window.setInterval(poll,350); } }
  function stop() { if (timer!==null) { clearInterval(timer); timer=null; } }
  const observer = new MutationObserver(()=>visibleAny()?start():stop());
  [zonesPanel,tracksPanel].forEach(p=>observer.observe(p,{attributes:true,attributeFilter:["hidden"]}));
  window.addEventListener("resize",()=>views.forEach(v=>{if(visible(v))draw(v);}));
  if (visibleAny()) start();
})();
