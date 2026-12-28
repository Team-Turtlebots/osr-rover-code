# CLAUDE.md: osr_biodiversity

Guidance for working in this package. See `README.md` for setup and usage.

## Project context

- **Marpy** is Team TurtleBots' FIRST LEGO League (FLL) project: a modular rover for
  biodiversity research, built on the JPL Open Source Rover in this repo.
- The team members are students. Explain things plainly, define terms, and prefer the
  simplest working approach. Keep code readable for beginners.
- This package is the biodiversity layer: camera → phone page → species ID → observation log.
  It never commands motion. Do not publish `/cmd_vel` from here without an explicit request,
  and if that comes, add a joystick-priority mux and a timeout first.

## Hardware and platform facts (learned the hard way)

- Raspberry Pi 5, Ubuntu 24.04, ROS 2 Jazzy. Python deps for the rover live in
  `~/osr_ws/venv` (created with `--system-site-packages`), so apt Python packages are visible.
- **CSI camera (Arducam OV5647) works, but only with libcamera built from source.** Ubuntu
  24.04's libcamera 0.2.0 has no Pi 5 (PiSP) pipeline handler, so `cam -l` lists nothing with
  it. The fix, done on the rover 2026-11-25, is Raspberry Pi's libcamera fork (v0.8.0+rpt,
  `rpi/pisp`) in `/usr/local` plus `camera_ros` built in `~/osr_ws/src`. Steps are in
  `TTB-Camera.md` at the repo root. Never add `camera_ros` to `package.xml` or install
  `ros-jazzy-camera-ros`/`ros-jazzy-libcamera`: rosdep would pull in the second libcamera.
  Tested: 1296x972 at ~30 fps on `/camera/image_raw`. A missing calibration file error from
  `camera_calibration_parsers` is expected and harmless.
- A USB UVC webcam (the team has a Logitech C920x) with `usb_cam` also works on the rover.
- The CSI hardware (`rp1-cfe`) registers `/dev/video0`-`video7` whether or not a camera is
  attached, so a USB webcam is usually `/dev/video8+`. Prefer `/dev/v4l/by-id/...-video-index0`.
  With no `video_device`, the launch file picks the first `/dev/v4l/by-id/usb-*-video-index0`
  (the CSI hardware has no by-id entry, so it is never picked). usb_cam mishandles by-id links
  (`/dev/../../video0`), so the launch resolves them with `os.path.realpath` first.
- The Pi is powered from the PCB's 5 V rail (Pololu D24V150F5, 15 A) through screw terminals,
  not USB-C PD, so it limits USB to 0.6 A total unless `PSU_MAX_CURRENT=5000` is set in the
  EEPROM. A single webcam fits. Heavier USB devices (e.g. Luxonis OAK-D Lite, ~5 W) need that
  setting or a powered hub.
- Internet in the field comes from a phone hotspot. Pl@ntNet identification needs it; everything
  else works offline (photos queue as `pending`).

## Architecture

```
camera_ros / usb_cam / image_publisher ──/camera/image_raw──► web_node (rclpy + Flask thread, port 8000)
                                                               ├─ web_app.py      routes + phone page (HTML/JS inline)
                                                               ├─ plantnet.py     Pl@ntNet API client
                                                               ├─ observations.py photos + observations.csv
                                                               ├─ settings.py     settings.json (camera rotation, field site)
                                                               ├─ inat_export.py  zip of checked photos for iNaturalist
                                                               ├─ inaturalist.py  automatic upload of checked rows (+ background thread)
                                                               ├─ auto_photos.py  photos on a timer + identify pending ones (background threads)
                                                               └─ image_utils.py  sensor_msgs/Image → BGR numpy
```

- `launch/biodiversity.launch.py`: `camera:=auto|csi|usb|test|none` (default `auto`: USB webcam
  if present, else CSI). It is included by `osr_mod_launch.py`, so it runs in the same launch as
  the driving nodes: **an exception in this launch file stops the driving too**. Camera problems
  must return a `LogInfo` warning and skip the camera, never raise. Every source is remapped to
  `image_topic` (default `/camera/image_raw`), so swapping cameras never touches the web node.
- `auto_photos.py`, `observations.py`, `plantnet.py`, `image_utils.py`, `settings.py`, `inat_export.py`, `inaturalist.py`, `web_app.py` have **no ROS imports** and
  are unit-tested. Keep it that way: put ROS glue only in `web_node.py`.
- `web_app.create_app()` takes callables (`get_jpeg`, `identifier`, `get_status`,
  `normalize_upload`) so tests use fakes. Add new features the same way.
- Images are converted by hand in `image_utils.py` instead of cv_bridge, which breaks when the
  venv's numpy differs from the system's.
- Data lives outside the repo in `~/bio_data`. The API key lives in
  `~/.config/osr_biodiversity/plantnet_key`. Never put either in git.

## Conventions

- Don't modify upstream OSR files for this feature. The repo syncs `nasa-jpl/osr-rover-code`
  daily (see the root CLAUDE.md). Hook into the rover only through
  `osr_bringup/launch/osr_mod_launch.py` (the team's per-rover file); README has the snippet.
  On the Pi, that file may have uncommitted button-mapping changes, so ask before editing it.
- The phone page must keep working on iPhone Safari and Android Chrome over plain `http`
  on a LAN: no external CDNs (the hotspot may be offline), no secure-context-only APIs
  (geolocation, camera APIs; use `<input type="file" capture>` for phone photos).
- `observations.csv` is the research record. Add columns only at the end of `FIELDS` and keep
  old rows readable (`_read_rows` fills missing fields).
- User-facing messages say what happened and what to do next ("Photo saved, not identified yet.
  Check the rover has internet.").

## Tests

```bash
cd ROS/osr_biodiversity && python3 -m pytest test/     # no ROS needed; deps in /requirements-dev.txt
```

The Pl@ntNet endpoint and response fields in `plantnet.py` were written from memory of the v2
API. If real calls fail, check https://my.plantnet.org/doc and update `parse_response` and its
test fixture together.

## Status and next steps

Draft 1 (2026-11-25), for the FLL demo on 2026-12-05. On the Pi so far: the OV5647 publishes
through camera_ros (run by hand, `ros2 run`). The web node and `camera:=csi` launch haven't run on
the Pi yet. Next, roughly in order:

1. First run on the Pi with the OV5647: `camera:=csi`, live view (check colors), Identify,
   phone upload, CSV. Later, the same with the C920x on `camera:=usb`.
2. Confirm the Pl@ntNet API call against the real service.
3. ~~Add it to `osr_mod_launch.py`~~ done 2026-12-01 (`enable_biodiversity`, `biodiversity_camera`).
4. ~~Save a photo every N seconds~~ draft 2026-12-25: `auto_photos.py`, turned on from the page. marpy-web
   copies these photos through `/api/observations?source=auto`. Not yet tried on the Pi.
5. GPS (`/fix` from a USB GPS) into `latitude`/`longitude`.
6. Animals: run MegaDetector + SpeciesNet on a laptop over saved photos; import results.
7. ~~iNaturalist sharing~~ draft 2026-12-15: field-site location (stand-in for GPS), "Mark checked",
   and a "Download for iNaturalist" zip (`inat_export.py`, photos with EXIF date + GPS for manual
   upload). Automatic upload (`inaturalist.py`): an adult pastes a 24 h JWT from
   inaturalist.org/users/api_token; checked rows upload via API v1 (observations +
   observation_photos). iNaturalist's species-ID model has no public API, so Pl@ntNet stays the
   identifier. **Never upload rows a person hasn't checked** (iNaturalist's machine-generated
   content rule; the account can be suspended). Not yet tried against the real API.
   Later: an iNaturalist OAuth app so the code needn't be pasted daily; Darwin Core export.
8. Optional: BirdNET on the webcam microphone.

Known limits: Flask's development server (fine on a LAN, not for the internet); no login, so
anyone on the network can use the page (keep the hotspot password private).
