/* ADM Display Monitor live LiDAR view.
   Read-only consumer of the existing /api/lidar/scan endpoint. */
(() => {
    "use strict";
    const panel = document.querySelector('.dm-view-panel[data-panel="lidar"]');
    if (!panel) return;

    // Replace the static placeholder with a live canvas; do not alter the LiDAR driver.
    const host = panel.querySelector(".dm-empty-state") || panel;
    host.className = "dm-lidar-live";
    host.innerHTML = `
      <div class="dm-lidar-toolbar">
        <div><strong>Live RPLIDAR C1 scan</strong><span id="dmLidarStatus" class="dm-lidar-status">Connecting to existing LiDAR stream…</span></div>
        <div class="dm-lidar-metrics">
          <span>Points <strong id="dmLidarPointCount">0</strong></span>
          <span>Scans <strong id="dmLidarScanCount">0</strong></span>
          <span>Frame <strong id="dmLidarFrame">laser</strong></span>
        </div>
      </div>
      <div class="dm-lidar-canvas-wrap"><canvas id="dmLidarCanvas" aria-label="Live RPLIDAR C1 scan"></canvas></div>
      <p class="dm-lidar-help">Read-only live data from /api/lidar/scan. This view does not open a second serial connection or start another LiDAR process.</p>`;
    const canvas=panel.querySelector("#dmLidarCanvas"), ctx=canvas.getContext("2d");
    const status=panel.querySelector("#dmLidarStatus"), count=panel.querySelector("#dmLidarPointCount");
    const scans=panel.querySelector("#dmLidarScanCount"), frame=panel.querySelector("#dmLidarFrame");
    let points=[], zoom=1, panX=0, panY=0, busy=false, timer=null, drag=null;
    const baseRange=5;
    const visible=()=>!panel.hidden && panel.getClientRects().length > 0;
    function dimensions(){const r=canvas.getBoundingClientRect();return {w:r.width,h:r.height};}
    function resize(){
      const {w,h}=dimensions(); if(!w||!h)return;
      const d=window.devicePixelRatio||1; canvas.width=Math.round(w*d);canvas.height=Math.round(h*d);
      ctx.setTransform(d,0,0,d,0,0);draw();
    }
    function draw(){
      const {w,h}=dimensions();if(!w||!h)return;
      ctx.fillStyle="#08121a";ctx.fillRect(0,0,w,h);
      const scale=Math.min(w,h)/(2*baseRange)*zoom,cx=w/2+panX,cy=h/2+panY;
      for(let r=1;r<=baseRange;r++){
        ctx.beginPath();ctx.arc(cx,cy,r*scale,0,Math.PI*2);
        ctx.strokeStyle=r===5?"#405867":"#1b2b36";ctx.lineWidth=1;ctx.stroke();
        ctx.fillStyle="#8195a2";ctx.font="11px Arial";ctx.textAlign="center";ctx.fillText(`${r} m`,cx+r*scale+15,cy-3);
      }
      ctx.strokeStyle="#526b7a";ctx.beginPath();ctx.moveTo(0,cy);ctx.lineTo(w,cy);ctx.moveTo(cx,0);ctx.lineTo(cx,h);ctx.stroke();
      ctx.fillStyle="#35c994";
      for(const p of points){if(!Array.isArray(p)||p.length<2)continue;const x=Number(p[0]),y=Number(p[1]);if(!Number.isFinite(x)||!Number.isFinite(y))continue;ctx.beginPath();ctx.arc(cx+x*scale,cy-y*scale,2,0,Math.PI*2);ctx.fill();}
      ctx.beginPath();ctx.arc(cx,cy,5,0,Math.PI*2);ctx.fillStyle="#e36b6b";ctx.fill();ctx.strokeStyle="#fff";ctx.stroke();
      ctx.font="11px Arial";ctx.textAlign="left";ctx.fillStyle="#35c994";ctx.fillText("● Measured LiDAR points",12,h-25);ctx.fillStyle="#e36b6b";ctx.fillText("● Sensor origin",12,h-10);
    }
    async function poll(){
      if(busy||!visible())return;busy=true;
      try{
        const r=await fetch("/api/lidar/scan",{cache:"no-store",headers:{"Accept":"application/json"}});
        if(!r.ok)throw new Error(`HTTP ${r.status}`);
        const data=await r.json();
        if(!data.available||!Array.isArray(data.points)){points=[];status.textContent="ADM online; waiting for scan data";status.className="dm-lidar-status";draw();}
        else{
          points=data.points;count.textContent=String(data.point_count??points.length);
          scans.textContent=String(data.scan_count??"—");frame.textContent=data.frame_id||"laser";
          status.textContent=data.receiving===false?"Scan stream not currently receiving":"Receiving live LiDAR data";
          status.className=data.receiving===false?"dm-lidar-status":"dm-lidar-status online";draw();
        }
      }catch(e){status.textContent=`LiDAR feed unavailable: ${e.message}`;status.className="dm-lidar-status error";}
      finally{busy=false;}
    }
    function start(){if(timer===null){resize();poll();timer=setInterval(poll,150);}}
    function stop(){if(timer!==null){clearInterval(timer);timer=null;}}
    new MutationObserver(()=>visible()?start():stop()).observe(panel,{attributes:true,attributeFilter:["class","hidden"]});
    window.addEventListener("resize",resize);
    canvas.addEventListener("wheel",e=>{e.preventDefault();zoom=Math.max(.3,Math.min(8,zoom*(e.deltaY<0?1.15:1/1.15)));draw();},{passive:false});
    canvas.addEventListener("pointerdown",e=>{drag={x:e.clientX,y:e.clientY};canvas.classList.add("dragging");canvas.setPointerCapture(e.pointerId);});
    canvas.addEventListener("pointermove",e=>{if(!drag)return;panX+=e.clientX-drag.x;panY+=e.clientY-drag.y;drag={x:e.clientX,y:e.clientY};draw();});
    const end=()=>{drag=null;canvas.classList.remove("dragging");};
    canvas.addEventListener("pointerup",end);canvas.addEventListener("pointercancel",end);
    if(visible())start();
})();
