# osr_biodiversity: Marpy's field station

Marpy is Team TurtleBots' FIRST LEGO League project: a modular rover for biodiversity research.
This package turns the rover's camera into a field station you use from a phone:

- **Live view** of the rover camera in the phone's browser
- **Identify** a plant from the rover camera, or from a photo taken with the phone, using the
  [Pl@ntNet](https://my.plantnet.org) API
- **Identify an animal** the same way, using the [Animal Detect](https://www.animaldetect.com/detection-api) API
- **Observation log**: every photo is saved on the rover with a row in `observations.csv`
  (time, species, confidence, plant part, reviewed yes/no)

It does not drive the rover. Driving stays on the controller.

## Pick a camera

The page works with either kind of camera. Set it up once, then pick it with `camera:=` when
you start the page.

| Camera | `camera:=` | Status |
|---|---|---|
| **Pick for me**: a USB webcam if one is plugged in, otherwise the ribbon camera | `auto` (the default) | ✅ |
| **Arducam OV5647** ribbon-cable (CSI) camera | `csi` | ✅ Camera tested on our rover |
| **USB webcam**, e.g. Logitech C920x | `usb` | ✅ Tested on our rover |
| A photo file, for testing without a camera | `test` | ✅ |
| Nothing: start only the page | `none` | For when you start a camera yourself |

## One-time setup (on the Pi)

1. Install what the page needs, then build it:

   ```bash
   sudo apt install ros-jazzy-image-publisher python3-flask python3-requests python3-opencv python3-piexif
   cd ~/osr_ws && source venv/bin/activate
   python3 -m colcon build --symlink-install --packages-select osr_biodiversity
   source install/setup.bash
   ```

2. Set up your camera:
   - **CSI camera (OV5647):** follow the [camera guide](../../TTB-Camera.md) through Step 5.2.
     It builds libcamera and camera_ros. Don't install `ros-jazzy-camera-ros` with apt: it
     brings a second libcamera that can't use the Pi 5's camera hardware.
   - **USB webcam:** `ros2 launch` needs `usb_cam`. If you ran `rosdep install` as in
     [TTB-README step 2.3](../../TTB-README.md#23-get-the-newest-code-onto-the-pi), it's already
     installed. Otherwise, or to get `v4l2-ctl` for finding the webcam, run:

     ```bash
     sudo apt install ros-jazzy-usb-cam v4l-utils
     ```

**Pl@ntNet API key.** Make a free account at https://my.plantnet.org, create an API key, then
save it on the Pi (never commit it to the repo):

```bash
mkdir -p ~/.config/osr_biodiversity
nano ~/.config/osr_biodiversity/plantnet_key      # paste the key, save
chmod 600 ~/.config/osr_biodiversity/plantnet_key
```

Without a key everything still works, but photos are saved as **pending**. Tap
**Retry waiting** after adding the key.

**Animal Detect API key (for animals).** An adult makes an account at
https://www.animaldetect.com and creates a key on its Developer page. Save it on the Pi:

```bash
nano ~/.config/osr_biodiversity/animaldetect_key      # paste the key (starts with sk_), save
chmod 600 ~/.config/osr_biodiversity/animaldetect_key
```

Restart the page after adding either key. Good to know about Animal Detect:
- The first 100 photos each month are free. More needs a payment card on the account.
- It is made for wildlife cameras: mammals and birds work best. Its docs don't mention insects.
- It may name a group ("canine family") when it isn't sure of the species.
- Photos are sent to the company and may be kept for up to 12 months. By default it may also use
  them to improve its AI; the account owner can turn that off. Keep people out of the photos.
- Set `animaldetect_country` (e.g. `USA`) in `config/biodiversity_params.yaml` so it only
  suggests animals that live there.

## Run it

1. Start the camera and the page. Use the line for your camera:

   ```bash
   # Pick automatically: the USB webcam if plugged in, otherwise the ribbon camera
   ros2 launch osr_biodiversity biodiversity.launch.py

   # Force one camera
   ros2 launch osr_biodiversity biodiversity.launch.py camera:=csi
   ros2 launch osr_biodiversity biodiversity.launch.py camera:=usb

   # No camera: put a plant photo at ~/test_plants/test.jpg first
   ros2 launch osr_biodiversity biodiversity.launch.py camera:=test
   ```

   The first lines say which camera it picked ("Using USB webcam ..." or "Using the ribbon
   (CSI) camera"). If a camera can't start, you get a WARNING line and the page still runs,
   showing "No camera image". With the CSI camera, a `camera_calibration_parsers` error about a missing calibration file
   is normal and harmless (see the [camera guide](../../TTB-Camera.md#step-5-start-the-camera)).

2. On a phone on the same network (home Wi-Fi or the phone's hotspot), open
   **http://TurtleBots.local:8000**. If that doesn't load, use the Pi's IP instead,
   e.g. http://192.168.68.80:8000 (`hostname -I` on the Pi shows it).

### CSI camera settings

| Setting | Default | What it does |
|---|---|---|
| `csi_width`, `csi_height` | `1296`, `972` | Picture size. This is the OV5647's full view at 30 pictures per second. `2592`×`1944` is sharper but slower. |
| `csi_format` | empty (camera default) | If plants look blue, try `csi_format:=BGR888` or `csi_format:=XRGB8888`. |

### Finding the USB webcam

```bash
v4l2-ctl --list-devices
ls /dev/v4l/by-id/           # stable names, e.g. usb-046d_HD_Pro_Webcam_C920_...-video-index0
```

On a Pi 5 the CSI camera hardware uses `/dev/video0`-`video7`, so a USB webcam is
usually `/dev/video8` or higher. The `/dev/v4l/by-id/...-video-index0` name never changes,
so prefer it. If you don't give `video_device`, the first webcam in `/dev/v4l/by-id/` is used,
which is right when only one is plugged in. The device is looked up once, at start, so
restart the launch after swapping webcams. Other USB settings: `image_width` (`1920`), `image_height` (`1080`), and `framerate`
(`10.0`).

Identify needs internet (Pl@ntNet and Animal Detect run online). In the field, the Pi joins the phone's
hotspot, and the hotspot provides the internet.

## Using the page

| Control | What it does |
|---|---|
| **Rotate ↻** | Turns the camera picture 90° clockwise per tap, for a camera mounted sideways or upside down. Applies to the live view and saved photos, and is remembered after a restart |
| **Plant / Animal** | Chooses who identifies the photo: Pl@ntNet for plants, Animal Detect for animals |
| Plant part chips | Tell Pl@ntNet what's in the photo (leaf, flower, fruit, bark). "Not sure" sends `auto`. |
| **Identify from rover** | Saves the current full-resolution camera frame and identifies it |
| **Use phone photo** | Opens the phone camera; the photo is saved on the rover and identified |
| **Save photo to phone** | Downloads the observation photo |
| **Retry waiting** | Identifies photos saved while offline or without a key |
| **Delete** | Removes an observation from the list and the CSV, after asking. The photo isn't destroyed: it moves to `~/bio_data/deleted/` |
| **Download CSV** | The whole observation log |
| **Where is the rover?** | Paste today's location (latitude, longitude) from a map app. Marpy has no GPS yet, so new photos get this location. Remembered after a restart |
| **Mark checked** | A person has checked the ID (sets `reviewed` to `yes`). Tap again to uncheck |
| **Wild / Planted** | Tap to say people planted it (garden, pot, flower bed). For animals it says **Captive** (pet, zoo, farm). iNaturalist calls this "captive / cultivated" |
| **iNaturalist: Connect** | Paste the team's iNaturalist sign-in code; checked observations then upload by themselves (see below) |
| **Download for iNaturalist** | A zip of the checked observations for uploading by hand (see below) |

Hold the camera still and 10-30 cm from the plant. Stop the rover before taking an
Identify photo so the picture isn't blurry. (The C920x also needs a moment to autofocus. The
OV5647 has fixed focus, so plants very close to it can look soft.)

## Sharing on iNaturalist

### Automatic upload

1. An adult signs in to the team's iNaturalist account on a phone and opens
   https://www.inaturalist.org/users/api_token. It shows a long code.
2. Copy the code, paste it into the **iNaturalist** card on Marpy's page, and tap **Connect**.
   The page shows the account name, so you know it worked.
3. From then on, for 24 hours, every observation marked **checked** uploads by itself about once
   a minute while the rover has internet: photo, date, location, species and planted/wild. Each
   observation in the list gets an **On iNaturalist ↗** link. **Upload now** doesn't wait.

The code is saved on the rover in `~/.config/osr_biodiversity/inat_token` (only the rover's user
can read it) and stops working after 24 hours; then paste a new one. Treat it like a password:
anyone with it can post as the team for a day. The page is plain `http`, so only connect on the
team's own hotspot.

Good to know:
- **A person must check every observation.** iNaturalist doesn't allow observations or IDs a
  machine posts with nobody looking, and can suspend the account for it
  (https://www.inaturalist.org/pages/machine_generated_content). That's why only **checked**
  observations upload.
- The exact location is hidden on iNaturalist by default (`inat_geoprivacy: obscured` in
  `config/biodiversity_params.yaml`; `open` shows it).
- Observations without a location wait with a note: use the zip for those.
- After an observation is on iNaturalist, changing or deleting it on Marpy doesn't change
  iNaturalist. Fix it on the iNaturalist website.
- No iNaturalist "app" registration is needed for this. (A future version could use one to avoid
  pasting the code each day.)

### By hand

**Download for iNaturalist** makes a zip with:

- one photo per checked observation, named like `marpy_00001_Acer_rubrum.jpg`, with the date
  and location written inside the photo the way a phone camera does
- `marpy_for_inaturalist.csv` with Marpy's ID for each photo
- `HOW_TO_UPLOAD.txt` with the upload steps

An adult signs in to the team's iNaturalist account, opens
https://www.inaturalist.org/observations/upload, and drags the photos in. iNaturalist reads the
date and place from the photos. Photos taken before a location was set have none: set it on the
map for those cards. Tick "Captive / cultivated" for planted plants, and consider "Obscured"
geoprivacy near homes or schools.

Only observations marked **checked** go in the zip, for the same reason.

## Data

```
~/bio_data/
├── observations.csv
├── settings.json                # page settings (camera rotation)
├── 2026-12-05/img_00001.jpg ...
└── deleted/                     # deleted photos + deleted_observations.csv
```

To undo a delete, move the photo back from `deleted/` and copy its row from
`deleted/deleted_observations.csv` into `observations.csv`. Numbers of deleted observations
are never reused.

`observations.csv` columns: `id, time, photo, source, organ, status, scientific_name,
common_name, score, alternatives, latitude, longitude, reviewed, notes, cultivated, inat_id,
inat_note, kind` (`plant` or `animal`; empty in old rows means plant).
AI identifications can be wrong, so have a person check them and set `reviewed` to `yes`.

## Start it with the rover

`osr_bringup/launch/osr_mod_launch.py` includes this launch file, so the rover's startup
service starts the page together with the driving. A camera problem only prints a warning, so
it can't stop the driving. If `osr_biodiversity` isn't built, the rover drives without the page.

Options for a hand-started run (stop the service first, `sudo systemctl stop osr_startup`):

```bash
ros2 launch osr_bringup osr_mod_launch.py enable_biodiversity:=false   # driving only
ros2 launch osr_bringup osr_mod_launch.py biodiversity_camera:=csi     # force the ribbon camera
```

To change what the service uses, edit the `default_value` of those two arguments in
`osr_mod_launch.py`. Don't also start `biodiversity.launch.py` by hand while the service runs:
the second copy can't use port 8000.

## Tests

The tests don't need ROS:

```bash
cd ROS/osr_biodiversity && python3 -m pytest test/
```

They need `pytest`, `numpy`, `flask`, `requests`, and OpenCV. On a PC, install them into a
virtual environment from the repo root:

```bash
cd ~/osr-rover-code
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements-dev.txt
```

On the Pi, use apt instead: `sudo apt install python3-pytest python3-numpy python3-flask
python3-requests python3-opencv`.

## Troubleshooting

| Problem | Fix |
|---|---|
| Page says "No camera image" | Is the camera node running? `ros2 topic hz /camera/image_raw`. With `usb`, check `video_device`. |
| `package 'camera_ros' not found` | camera_ros isn't built, or the workspace isn't sourced. Follow the [camera guide](../../TTB-Camera.md) Step 4, then `source ~/osr_ws/install/setup.bash`. |
| camera_ros says no cameras found | Run `cam -l`. If it lists nothing, go back to the [camera guide](../../TTB-Camera.md) Steps 2-3. |
| Plants look blue (CSI) | Red and blue are swapped. Try `csi_format:=BGR888` or `csi_format:=XRGB8888`. |
| `usb_cam` can't open the device | Wrong `/dev/video` number, or the node isn't allowed to open it (is `pi` in the `video` group? `groups`). |
| `framerate` type error at launch | Pass a decimal: `framerate:=10.0`, not `10`. |
| `cv2` import fails mentioning numpy | The venv has its own numpy that doesn't match the system OpenCV. In the venv: `python3 -m pip uninstall numpy`. |
| "Pl@ntNet rejected the API key" | Check the key file has only the key, no spaces or quotes. |
| "Animal Detect rejected the API key" | Check the key file has only the key, no spaces or quotes. |
| Animal Detect's free photos are used up | Wait for next month, or an adult adds billing. Photos stay pending; tap **Retry waiting** later. |
| "Couldn't reach Pl@ntNet" | No internet. Photos stay pending; tap **Retry waiting** later. |
| "iNaturalist sign-in code has expired" | Codes last 24 hours. Get a new one from inaturalist.org/users/api_token. |
| Note "iNaturalist refused it" on an observation | Read the note, fix the problem, then tap **Checked ✓** twice (uncheck, check) to try again. |
| Phone can't open `TurtleBots.local` | Some Android phones and school networks don't support `.local`. Use the IP. |
