# ADM Display static correction report

This archive contains a coordinated static compatibility correction pass based on
the uploaded source snapshot.

## Corrections made
- Added compatibility aliases for configuration names referenced by modules.
- Corrected tracking to use the canonical person movement speed setting.
- Updated ZoneManager to accept `site_id`, expose compatibility accessors, load
  both list- and dictionary-based zone JSON, and accept legacy `video` /
  `playback_priority` fields as well as `video_path` / `priority`.
- Normalised zone video paths relative to the project's `videos/` directory.
- Added the missing ZoneMonitor occupancy accessor used by the main application.
- Aligned VideoPreloader with the main application's constructor and request
  arguments; added readiness, player and last-error accessors.
- Aligned playback controller setting references.
- Updated main application buffer-state access and selected-zone fields.
- Updated main playback preparation to use the preloader's actual track/zone API.
- Corrected active STARTING-request cancellation so it removes the relevant
  preload request before releasing the controller request, without blindly
  stopping a potentially different prepared request.
- Updated player event handling for the dictionary result returned by
  `VideoPlayer.poll()`.
- Changed default zone video paths to be relative to `videos/`.
- Documented the remaining unimplemented integrations in README.

## Validation performed in this environment
- All Python files passed `py_compile`.
- All `settings.*` references in Python source resolve to names defined in
  `config/settings.py`.
- ZoneManager loaded the default site and all three zones successfully.
- BufferManager, ZoneMonitor, ObjectTracker and PlaybackController constructors
  succeeded.
- A sample track inside a configured buffer generated `BUFFER_ENTRY` and
  `PRELOAD_REQUEST`.

## Not validated
- ROS 2 startup and `/scan` reception on the Raspberry Pi.
- RPLIDAR C1 hardware behaviour.
- GStreamer sink selection, MP4 decoding, display output or timing.
- Full video preload / cancellation / playback transition under live scans.
- Dashboard runtime start/stop integration.
- Recording logger integration and SQLite persistence.
- End-to-end tests on the target 2 GB Raspberry Pi.

The application is not production-ready until these remaining items are tested
and any runtime issues are resolved. The dashboard runtime and recording
integration remain known incomplete features in this source snapshot.
