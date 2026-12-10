ADM BROWSER PLAYBACK INTEGRATION PATCH

Overlay this patch onto the existing ADM_Display project. It is deliberately a
small set of changed/new files, not a replacement for the whole application.
It preserves the existing PlaybackController queue, LiDAR, scheduler, site
configuration, videos, and dashboard.

FILES IN THIS PATCH (paths are relative to the project root):
- main.py
- zones/zone_manager.py
- dashboard/app.py
- dashboard/public_display_routes.py
- dashboard/templates/public_display.html
- dashboard/static/js/public_display.js
- dashboard/static/css/public_display.css
- video/browser_output.py

The zone_manager.py change restores a video_path compatibility field from the
validated site media filename because the existing BufferManager and main.py
consume video_path. The path remains rooted inside the configured VIDEO_DIR.

INSTALL ON THE RASPBERRY PI:
1. In the engineering dashboard Operation page, stop ADM.
2. Stop the existing Uvicorn/dashboard process.
3. Back up the target files (at minimum main.py, zones/zone_manager.py and
   dashboard/app.py).
4. Extract this ZIP over:
   /home/adm_display/ADM_Display_review/ADM_Display
   Preserve the ADM_Display/ folder paths and allow overwrite.
5. In the VS Code Remote SSH terminal:
   cd /home/adm_display/ADM_Display_review/ADM_Display
   source .venv/bin/activate
   python -m py_compile main.py zones/zone_manager.py dashboard/app.py dashboard/public_display_routes.py video/browser_output.py
6. Restart Uvicorn using the project's existing launch command.
7. Open http://admdisplay.local:5000/public-display in the display browser.
8. Open the engineering dashboard separately and start ADM from Operation.
9. Test one scheduled MP4 and one zone-triggered MP4.

OUTPUT SELECTION:
- No connected HDMI connector: browser output is selected automatically.
- Connected HDMI connector: existing GStreamer output remains selected.
- Keep the public display browser tab open during playback.
- If autoplay is blocked, click Start display once.

The patch is a rapid demonstration integration, not a claim of completed
long-duration, reconnect, multi-person, pause/resume, or full hardware testing.
