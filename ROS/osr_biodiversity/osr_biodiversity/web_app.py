"""Phone web page for Marpy: live camera view, Identify button, phone photo
upload, and the recent observations list.

create_app() takes plain callables instead of a ROS node, so the whole app can
be tested with Flask's test client and fakes (see test/test_web_app.py).
web_node.py supplies the real camera frames.
"""
import time
from datetime import datetime

from flask import Flask, Response, jsonify, request, send_file

from . import inat_export
from .auto_photos import WaitingPhotos
from .inaturalist import Client, INatError, TOKEN_PAGE, clean_token, observation_url
from .plantnet import ORGANS, PlantNetError
from .settings import parse_site_text

MAX_UPLOAD_BYTES = 25 * 1024 * 1024   # phone photos are usually 2-8 MB


def default_normalize_upload(data, max_side=2048, quality=90):
    """Decode an uploaded photo, shrink it so the longest side is max_side,
    and re-encode as JPEG. Raises ValueError if it isn't a readable image."""
    import cv2
    import numpy as np

    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("The rover couldn't read that file as a photo. Send a JPEG or PNG.")
    h, w = img.shape[:2]
    longest = max(h, w)
    if longest > max_side:
        scale = max_side / longest
        img = cv2.resize(img, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError("The rover couldn't save that photo.")
    return buf.tobytes()


def create_app(get_jpeg, store, identifier=None, get_status=None, settings=None,
               stream_width=640, stream_fps=10.0, stream_quality=70,
               normalize_upload=default_normalize_upload, uploader=None,
               make_client=Client, auto_capture=None, waiting_photos=None):
    """
    get_jpeg(max_width=None, quality=None) -> bytes or None
        Latest camera frame as JPEG; None if no frame has arrived yet.
    store
        an observations.ObservationStore
    identifier(jpeg_bytes, organ) -> list of matches, or None if no API key
        Raises plantnet.PlantNetError on failure.
    get_status() -> dict
        Extra status fields (camera frame age, ...) for /api/status.
    settings
        a settings.Settings (camera rotation, field site); get_jpeg applies the
        rotation. None hides the Rotate button and the field site card.
    uploader
        an inaturalist.Uploader for automatic iNaturalist uploads. None hides
        the iNaturalist card. make_client(token) -> inaturalist.Client (tests
        pass a fake).
    auto_capture
        an auto_photos.AutoCapture. None hides the automatic photos card.
    waiting_photos
        the auto_photos.WaitingPhotos that also runs in the background, so the
        Retry button and the background never send the same photo twice.
    """
    if waiting_photos is None:
        waiting_photos = WaitingPhotos(store, identifier)
    app = Flask(__name__)
    app.config['MAX_CONTENT_LENGTH'] = MAX_UPLOAD_BYTES

    def requested_organ():
        organ = (request.form.get('organ') or 'auto').lower()
        return organ if organ in ORGANS else 'auto'

    def site_coords():
        """Today's field site as (latitude, longitude), or ('', '') if not set.
        This stands in for a GPS until Marpy has one."""
        site = settings.site if settings else None
        return (site['latitude'], site['longitude']) if site else ('', '')

    def add_photo(jpeg, source):
        lat, lon = site_coords()
        return store.add_photo(jpeg, source=source, organ=requested_organ(),
                               latitude=lat, longitude=lon)

    def run_identification(row, jpeg):
        if identifier is None:
            return {'observation': row, 'results': [],
                    'message': 'Photo saved. No Pl@ntNet API key is set up on the rover, '
                               'so it is waiting to be identified.'}
        try:
            results = identifier(jpeg, row['organ'])
        except PlantNetError as e:
            row = store.update(row['id'], notes=str(e))
            return {'observation': row, 'results': [],
                    'message': f'Photo saved, not identified yet. {e}'}
        row = store.apply_results(row['id'], results)
        message = ('Identified.' if results else
                   'No match. Try a closer photo, or choose which plant part is in view.')
        return {'observation': row, 'results': results, 'message': message}

    @app.get('/')
    def index():
        return Response(PAGE_HTML, mimetype='text/html')

    @app.get('/stream')
    def stream():
        def frames():
            period = 1.0 / max(stream_fps, 0.5)
            while True:
                jpeg = get_jpeg(max_width=stream_width, quality=stream_quality)
                if jpeg:
                    yield (b'--frame\r\nContent-Type: image/jpeg\r\n'
                           b'Content-Length: ' + str(len(jpeg)).encode() + b'\r\n\r\n'
                           + jpeg + b'\r\n')
                time.sleep(period)
        return Response(frames(), mimetype='multipart/x-mixed-replace; boundary=frame')

    @app.get('/snapshot.jpg')
    def snapshot():
        """Current picture. Small by default; ?full=1 gives the full-size photo,
        which the marpy-web app uses. Nothing is saved on the rover."""
        if request.args.get('full') == '1':
            jpeg = get_jpeg()
        else:
            jpeg = get_jpeg(max_width=stream_width, quality=stream_quality)
        if not jpeg:
            return jsonify(error='No camera image yet.'), 503
        return Response(jpeg, mimetype='image/jpeg', headers={'Cache-Control': 'no-store'})

    @app.post('/api/identify')
    def identify_from_camera():
        jpeg = get_jpeg()          # full resolution
        if not jpeg:
            return jsonify(error='No camera image yet. Check the camera is plugged in '
                                 'and the camera node is running.'), 503
        row = add_photo(jpeg, 'rover')
        return jsonify(run_identification(row, jpeg))

    @app.post('/api/upload')
    def identify_from_upload():
        upload = request.files.get('photo')
        if upload is None or not upload.filename:
            return jsonify(error='No photo was attached.'), 400
        try:
            jpeg = normalize_upload(upload.read())
        except ValueError as e:
            return jsonify(error=str(e)), 400
        row = add_photo(jpeg, 'phone')
        return jsonify(run_identification(row, jpeg))

    @app.post('/api/retry')
    def retry_pending():
        """Identify waiting photos now. The rover also does this by itself."""
        return jsonify(waiting_photos.identify_all(max_seconds=20))

    @app.post('/api/auto')
    def set_auto_photo():
        """Take photos by itself every 'seconds' seconds; 0 turns it off."""
        if auto_capture is None:
            return jsonify(error='Automatic photos are not available.'), 404
        try:
            seconds = auto_capture.settings.set_auto_photo(request.form.get('seconds'))
        except ValueError as e:
            return jsonify(error=str(e)), 400
        return jsonify(every_s=seconds, message=(
            'Marpy now takes photos by itself, even without Wi-Fi and after a restart.'
            if seconds else 'Automatic photos are off.'))

    @app.post('/api/delete')
    def delete_observation():
        obs_id = request.form.get('id', '')
        try:
            row = store.delete(obs_id)
        except KeyError:
            return jsonify(error=f'Observation #{obs_id} was not found. '
                                 'It may already be deleted.'), 404
        return jsonify(deleted=row['id'],
                       message=f"Deleted observation #{row['id']}. The photo was moved "
                               "to the rover's deleted folder, in case you need it back.")

    @app.post('/api/rotate')
    def rotate():
        if settings is None:
            return jsonify(error='Rotating is not available.'), 404
        try:
            # 'rotation' sets an angle; without it, turn another 90 degrees
            wanted = request.form.get('rotation')
            degrees = int(wanted) if wanted is not None else settings.rotation + 90
            degrees = settings.set_rotation(degrees)
        except ValueError:
            return jsonify(error='Rotation must be 0, 90, 180 or 270 degrees.'), 400
        return jsonify(rotation=degrees, message=f'Camera picture turned to {degrees}°.')

    @app.post('/api/site')
    def set_site():
        """Set today's location from 'text' ("33.7490, -84.3880"), or clear it."""
        if settings is None:
            return jsonify(error='Setting a location is not available.'), 404
        if request.form.get('clear'):
            settings.clear_site()
            return jsonify(site=None, message='Location cleared. New photos will have no location.')
        try:
            site = settings.set_site(*parse_site_text(request.form.get('text', '')))
        except ValueError as e:
            return jsonify(error=str(e)), 400
        return jsonify(site=site, message=f"Location set to {site['latitude']}, "
                                          f"{site['longitude']}. New photos will use it.")

    @app.post('/api/review')
    def review():
        """A person marks an observation as checked (reviewed=yes) or unchecks it."""
        obs_id = request.form.get('id', '')
        value = 'yes' if request.form.get('reviewed', 'yes') == 'yes' else 'no'
        try:
            fields = {'reviewed': value}
            old = store.get(obs_id)
            if value == 'yes' and not old.get('inat_id'):
                fields['inat_note'] = ''      # checking again clears an old upload problem
            row = store.update(obs_id, **fields)
        except KeyError:
            return jsonify(error=f'Observation #{obs_id} was not found.'), 404
        if value == 'yes':
            message = f"Observation #{row['id']} marked as checked. " + (
                'It will upload to iNaturalist.' if uploader else
                'It will be in the iNaturalist download.')
        else:
            message = f"Observation #{row['id']} unchecked." + (
                " It's already on iNaturalist; change or delete it there." if row.get('inat_id')
                else " It won't go to iNaturalist.")
        return jsonify(observation=row, message=message)

    @app.post('/api/planted')
    def planted():
        """Wild or planted by people? iNaturalist calls planted 'captive / cultivated'."""
        obs_id = request.form.get('id', '')
        value = 'yes' if request.form.get('cultivated', 'yes') == 'yes' else ''
        try:
            row = store.update(obs_id, cultivated=value)
        except KeyError:
            return jsonify(error=f'Observation #{obs_id} was not found.'), 404
        message = (f"#{row['id']} marked as planted by people." if value else
                   f"#{row['id']} marked as wild.")
        if row.get('inat_id'):
            message += ' It is already on iNaturalist, so change it there too.'
        return jsonify(observation=row, message=message)

    @app.post('/api/inat/signin')
    def inat_signin():
        if uploader is None:
            return jsonify(error='iNaturalist upload is not set up on this rover.'), 404
        token = clean_token(request.form.get('token'))
        if len(token) < 20:
            return jsonify(error=f'That doesn\'t look like a sign-in code. Open {TOKEN_PAGE}, '
                                 'copy the whole long code, and paste it here.'), 400
        try:
            login = make_client(token).whoami()
        except INatError as e:
            return jsonify(error=str(e)), 400
        uploader.sign_in.save(token, login)
        waiting = len(uploader.waiting())
        return jsonify(inat=uploader.sign_in.status(),
                       message=f"Signed in to iNaturalist as {login or 'the team account'}. "
                               f'{waiting} checked observation(s) will upload now.'
                               if waiting else
                               f"Signed in to iNaturalist as {login or 'the team account'}. "
                               'Checked observations will upload by themselves.')

    @app.post('/api/inat/signout')
    def inat_signout():
        if uploader is None:
            return jsonify(error='iNaturalist upload is not set up on this rover.'), 404
        uploader.sign_in.forget()
        return jsonify(message='Signed out of iNaturalist. Nothing more will upload.')

    @app.post('/api/inat/upload')
    def inat_upload():
        if uploader is None:
            return jsonify(error='iNaturalist upload is not set up on this rover.'), 404
        return jsonify(uploader.upload_waiting())

    @app.get('/inaturalist.zip')
    def inaturalist_zip():
        rows = store.all()
        if not any(inat_export.is_checked(r) for r in rows):
            return jsonify(error='No checked observations yet. Tap "Mark checked" on the '
                                 'ones a person has looked at, then try again.'), 404
        if not any(inat_export.is_checked(r) and not r.get('inat_id') for r in rows):
            return jsonify(error='Every checked observation is already on iNaturalist. '
                                 'Nothing to download.'), 404
        try:
            data, summary = inat_export.build_zip(rows, store.read_photo)
        except ImportError:
            return jsonify(error='The rover is missing piexif. On the Pi, run: '
                                 'sudo apt install python3-piexif'), 500
        name = f"marpy_inaturalist_{datetime.now():%Y-%m-%d}.zip"
        return Response(data, mimetype='application/zip', headers={
            'Content-Disposition': f'attachment; filename="{name}"',
            'X-Marpy-Photos': str(summary['photos']),
            'X-Marpy-Without-Location': str(summary['without_location']),
            'X-Marpy-Already-Uploaded': str(summary['already_on_inaturalist']),
        })

    @app.get('/api/observations')
    def observations():
        try:
            limit = max(0, min(int(request.args.get('limit', 20)), 5000))
        except ValueError:
            limit = 20
        source = request.args.get('source')      # marpy-web asks for source=auto
        if source:
            rows = [r for r in reversed(store.all()) if r['source'] == source][:limit]
        else:
            rows = store.recent(limit)
        for row in rows:
            try:       # seconds since 1970: the same whatever time zone the rover is set to
                row['taken_unix'] = datetime.fromisoformat(row['time']).timestamp()
            except ValueError:
                row['taken_unix'] = None
            row['inat_url'] = observation_url(row['inat_id']) if row.get('inat_id') else ''
        return jsonify(observations=rows)

    @app.get('/api/status')
    def status():
        info = {'plantnet_ready': identifier is not None,
                'pending': len(store.pending()),
                'rotation': settings.rotation if settings else None,
                'site': settings.site if settings else None,
                'checked': sum(inat_export.is_checked(r) for r in store.all()),
                'zip_ready': sum(inat_export.is_checked(r) and not r.get('inat_id')
                                 for r in store.all())}
        if uploader is not None:
            info['inat'] = dict(uploader.sign_in.status(), waiting=len(uploader.waiting()),
                                last_message=uploader.last_message)
        if auto_capture is not None:
            info['auto'] = auto_capture.status()
        if get_status:
            info.update(get_status())
        return jsonify(info)

    @app.get('/photos/<path:rel_path>')
    def photo(rel_path):
        try:
            path = store.photo_path(rel_path)
        except ValueError:
            return jsonify(error='Not found.'), 404
        try:
            return send_file(path, mimetype='image/jpeg')
        except FileNotFoundError:
            return jsonify(error='Not found.'), 404

    @app.get('/observations.csv')
    def observations_csv():
        return send_file(store.csv_path, mimetype='text/csv', as_attachment=True,
                         download_name='marpy_observations.csv')

    return app


PAGE_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Marpy Field Station</title>
<style>
:root { --bg:#f3f5f1; --card:#ffffff; --fg:#1a231c; --muted:#5b685e; --line:#d6dcd3;
        --accent:#2e7a4d; --accent-fg:#ffffff; --warn:#9a5d14; --err:#b23a2d; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#111612; --card:#1a211c; --fg:#e3eae4; --muted:#9aa79c; --line:#2b352e;
          --accent:#5dbd85; --accent-fg:#0c1a11; --warn:#e2a95b; --err:#f07d6d; }
}
* { box-sizing: border-box; }
[hidden] { display: none !important; }   /* .card sets display, which would beat hidden */
body { margin:0; background:var(--bg); color:var(--fg);
       font: 16px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 720px; margin: 0 auto; padding: 12px 16px 48px;
       display:flex; flex-direction:column; gap:14px; }
header { display:flex; align-items:baseline; justify-content:space-between; gap:12px; flex-wrap:wrap; }
h1 { margin:0; font-size:26px; letter-spacing:.01em; }
h2 { margin:0; font-size:18px; }
.muted { color:var(--muted); font-size:14px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:14px;
        display:flex; flex-direction:column; gap:10px; }
#live { width:100%; aspect-ratio: 4 / 3; object-fit: contain; background:#000; border-radius:8px; }
.label { font-size:13px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); }
.organs { display:flex; flex-wrap:wrap; gap:8px; }
button, .button { font:inherit; border:1px solid var(--line); background:var(--bg); color:var(--fg);
                  border-radius:999px; padding:9px 14px; cursor:pointer; text-decoration:none;
                  display:inline-flex; align-items:center; justify-content:center; }
button[aria-pressed="true"] { background:var(--accent); color:var(--accent-fg); border-color:var(--accent); }
.primary { background:var(--accent); color:var(--accent-fg); border-color:var(--accent);
           font-weight:600; padding:13px 18px; border-radius:10px; }
.actions { display:grid; grid-template-columns: 1fr 1fr; gap:10px; }
.actions > * { border-radius:10px; padding:13px 12px; }
button:disabled { opacity:.55; cursor:wait; }
button:focus-visible, .button:focus-visible { outline:3px solid var(--accent); outline-offset:2px; }
#message.err { color:var(--err); } #message.warn { color:var(--warn); }
.match { display:flex; justify-content:space-between; gap:10px; padding:8px 0; border-top:1px solid var(--line); }
.match:first-of-type { border-top:0; }
.sci { font-style:italic; font-weight:600; }
.score { font-variant-numeric: tabular-nums; font-weight:600; white-space:nowrap; }
.row { display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; }
#recent { list-style:none; margin:0; padding:0; display:flex; flex-direction:column; gap:10px; }
#recent li { display:grid; grid-template-columns: 64px 1fr auto; gap:10px; align-items:center; }
.delete { font-size:14px; padding:7px 11px; color:var(--err); border-color:var(--line); }
#recent li img { width:64px; height:64px; object-fit:cover; border-radius:8px; background:var(--line); }
.pill { font-size:12px; border-radius:999px; padding:2px 8px; border:1px solid var(--line); }
.pill.pending { color:var(--warn); border-color:var(--warn); }
.pill.no_match { color:var(--muted); }
.pill.identified { color:var(--accent); border-color:var(--accent); }
.result-photo { width:100%; border-radius:8px; }
.check { font-size:14px; padding:7px 11px; }
.check[aria-pressed="true"] { background:var(--accent); color:var(--accent-fg); border-color:var(--accent); }
#recent li .buttons { display:flex; flex-direction:column; gap:6px; }
input[type=text], select { font:inherit; padding:10px 12px; border-radius:10px; border:1px solid var(--line);
                   background:var(--bg); color:var(--fg); width:100%; }
#siteNow.unset { color:var(--warn); }
.note { font-size:13px; color:var(--warn); }
.inat-link { font-size:13px; color:var(--accent); }
ol { margin:0; padding-left:20px; display:flex; flex-direction:column; gap:4px; }
a { color:var(--accent); }
</style>
</head>
<body>
<main>
  <header>
    <h1>Marpy Field Station</h1>
    <span id="status" class="muted">Connecting to rover…</span>
  </header>

  <section class="card">
    <img id="live" src="/stream" alt="Live view from the rover camera">
    <div class="row">
      <span id="liveNote" class="muted"></span>
      <button type="button" id="rotate" hidden>Rotate ↻ <span id="rotation">0°</span></button>
    </div>
  </section>

  <section class="card">
    <span class="label">Plant part in view</span>
    <div class="organs" id="organs">
      <button type="button" data-organ="auto" aria-pressed="true">Not sure</button>
      <button type="button" data-organ="leaf" aria-pressed="false">Leaf</button>
      <button type="button" data-organ="flower" aria-pressed="false">Flower</button>
      <button type="button" data-organ="fruit" aria-pressed="false">Fruit</button>
      <button type="button" data-organ="bark" aria-pressed="false">Bark</button>
    </div>
    <div class="actions">
      <button type="button" id="identify" class="primary">Identify from rover</button>
      <label class="button" for="upload" id="uploadLabel">Use phone photo</label>
      <input id="upload" type="file" accept="image/*" capture="environment" hidden>
    </div>
    <span id="message" class="muted" role="status"></span>
  </section>

  <section class="card" id="result" hidden></section>

  <section class="card" id="autoCard" hidden>
    <div class="row"><h2>Take photos by itself</h2><span id="autoNow" class="muted"></span></div>
    <span class="muted">Works with no Wi-Fi. Photos are saved on the rover and identified when it
      has internet again. Stays on after a restart.</span>
    <select id="autoEvery" aria-label="How often to take a photo">
      <option value="0">Off</option>
      <option value="10">Every 10 seconds</option>
      <option value="30">Every 30 seconds</option>
      <option value="60">Every minute</option>
      <option value="300">Every 5 minutes</option>
    </select>
    <span id="autoMsg" class="muted" role="status"></span>
  </section>

  <section class="card" id="siteCard" hidden>
    <div class="row"><h2>Where is the rover?</h2><span id="siteNow" class="muted"></span></div>
    <span class="muted">Marpy has no GPS yet, so type today's location once. New photos get it.
      To find it: in Google Maps, press and hold the spot, then copy the numbers.
      In Apple Maps, drop a pin and swipe up.</span>
    <form id="siteForm" class="actions">
      <input type="text" id="siteText" inputmode="decimal" autocomplete="off"
             placeholder="33.7490, -84.3880" aria-label="Latitude, longitude">
      <button type="submit">Set location</button>
    </form>
    <button type="button" id="siteClear" hidden>Clear location</button>
  </section>

  <section class="card" id="inatCard" hidden>
    <div class="row"><h2>iNaturalist</h2><span id="inatNow" class="muted"></span></div>
    <div id="inatSignedOut">
      <span class="muted">Checked observations upload by themselves once an adult signs in
        (the code lasts 24 hours):</span>
      <ol class="muted">
        <li>On this phone, open <a href="https://www.inaturalist.org/users/api_token" target="_blank" rel="noopener">inaturalist.org/users/api_token</a>
          and sign in to the team account.</li>
        <li>Copy the whole long code it shows.</li>
        <li>Come back here, paste it, and tap Connect.</li>
      </ol>
      <form id="inatForm" class="actions" style="margin-top:8px">
        <input type="text" id="inatToken" autocomplete="off" autocapitalize="off" spellcheck="false"
               placeholder="Paste the code" aria-label="iNaturalist sign-in code">
        <button type="submit">Connect</button>
      </form>
    </div>
    <div id="inatSignedIn" class="actions" hidden>
      <button type="button" id="inatUpload" class="primary">Upload now</button>
      <button type="button" id="inatSignout">Sign out</button>
    </div>
    <span id="inatMsg" class="muted"></span>
  </section>

  <section class="card">
    <div class="row">
      <h2>Recent observations</h2>
      <div class="row">
        <button type="button" id="retry">Retry waiting</button>
        <a class="button" href="/observations.csv">Download CSV</a>
      </div>
    </div>
    <span class="muted">Check each ID yourself (look it up!), then tap <b>Mark checked</b>.
      Only checked observations go to iNaturalist.</span>
    <button type="button" id="inat" class="primary">Download for iNaturalist</button>
    <ul id="recent"><li class="muted" style="display:block">No observations yet. Point the camera at a plant and tap Identify.</li></ul>
    <button type="button" id="more" hidden>Show more</button>
  </section>
</main>
<script>
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const pct = s => (s === '' || s == null) ? '' : Math.round(parseFloat(s) * 100) + '%';
let organ = 'auto';

document.querySelectorAll('[data-organ]').forEach(btn => btn.addEventListener('click', () => {
  organ = btn.dataset.organ;
  document.querySelectorAll('[data-organ]').forEach(b => b.setAttribute('aria-pressed', String(b === btn)));
}));

function say(text, kind) { const m = $('message'); m.textContent = text; m.className = kind || 'muted'; }

async function post(url, body) {
  const r = await fetch(url, { method: 'POST', body });
  const j = await r.json().catch(() => ({ error: 'The rover sent an unexpected reply.' }));
  if (!r.ok) throw new Error(j.error || ('Request failed (' + r.status + ')'));
  return j;
}

function showResult(j) {
  const o = j.observation, box = $('result');
  const matches = (j.results || []).map(r => `
    <div class="match"><div><div class="sci">${esc(r.scientific_name)}</div>
    <div class="muted">${esc(r.common_name)}${r.family ? ' · ' + esc(r.family) : ''}</div></div>
    <div class="score">${pct(r.score)}</div></div>`).join('');
  box.innerHTML = `
    <div class="row"><h2>Observation #${esc(o.id)}</h2><span class="pill ${esc(o.status)}">${esc(o.status.replace('_', ' '))}</span></div>
    <img class="result-photo" src="/photos/${esc(o.photo)}" alt="Photo for observation ${esc(o.id)}">
    ${matches || '<span class="muted">' + esc(j.message) + '</span>'}
    <div class="actions">
      <a class="button" href="/photos/${esc(o.photo)}" download="marpy_${esc(o.id)}.jpg">Save photo to phone</a>
      <button type="button" class="delete" data-delete="${esc(o.id)}">Delete</button>
    </div>`;
  box.dataset.id = o.id;
  box.hidden = false;
  say(j.message, o.status === 'pending' ? 'warn' : 'muted');
}

async function run(button, url, body) {
  button.disabled = true; say('Identifying…');
  try { showResult(await post(url, body)); }
  catch (e) { say(e.message, 'err'); }
  finally { button.disabled = false; loadRecent(); loadStatus(); }
}

$('identify').addEventListener('click', () => {
  const fd = new FormData(); fd.append('organ', organ);
  run($('identify'), '/api/identify', fd);
});

$('upload').addEventListener('change', () => {
  const file = $('upload').files[0]; if (!file) return;
  const fd = new FormData(); fd.append('organ', organ); fd.append('photo', file);
  run($('identify'), '/api/upload', fd);
  $('upload').value = '';
});

$('rotate').addEventListener('click', async () => {
  $('rotate').disabled = true;
  try { const j = await post('/api/rotate', new FormData()); $('rotation').textContent = j.rotation + '°'; }
  catch (e) { say(e.message, 'err'); }
  finally { $('rotate').disabled = false; }
});

$('retry').addEventListener('click', async () => {
  $('retry').disabled = true; say('Retrying waiting photos…');
  try { const j = await post('/api/retry', new FormData()); say(j.message, j.still_pending ? 'warn' : 'muted'); }
  catch (e) { say(e.message, 'err'); }
  finally { $('retry').disabled = false; loadRecent(); loadStatus(); }
});

// One listener handles every Delete button, including ones added later.
document.addEventListener('click', async e => {
  const btn = e.target.closest('[data-delete]'); if (!btn) return;
  const id = btn.dataset.delete;
  if (!confirm('Delete observation #' + id + '? It will disappear from the list and the CSV.')) return;
  btn.disabled = true;
  const fd = new FormData(); fd.append('id', id);
  try {
    const j = await post('/api/delete', fd);
    say(j.message);
    if ($('result').dataset.id === id) $('result').hidden = true;
  } catch (err) { say(err.message, 'err'); btn.disabled = false; }
  finally { loadRecent(); loadStatus(); }
});

document.addEventListener('click', async e => {
  const btn = e.target.closest('[data-check]'); if (!btn) return;
  const checked = btn.getAttribute('aria-pressed') === 'true';
  btn.disabled = true;
  const fd = new FormData(); fd.append('id', btn.dataset.check); fd.append('reviewed', checked ? 'no' : 'yes');
  try { say((await post('/api/review', fd)).message); }
  catch (err) { say(err.message, 'err'); }
  finally { loadRecent(); loadStatus(); }
});

document.addEventListener('click', async e => {
  const btn = e.target.closest('[data-planted]'); if (!btn) return;
  const planted = btn.getAttribute('aria-pressed') === 'true';
  btn.disabled = true;
  const fd = new FormData(); fd.append('id', btn.dataset.planted); fd.append('cultivated', planted ? 'no' : 'yes');
  try { say((await post('/api/planted', fd)).message); }
  catch (err) { say(err.message, 'err'); }
  finally { loadRecent(); }
});

$('inatForm').addEventListener('submit', async e => {
  e.preventDefault();
  const fd = new FormData(); fd.append('token', $('inatToken').value);
  $('inatMsg').textContent = 'Checking the code with iNaturalist…';
  try {
    $('inatMsg').textContent = (await post('/api/inat/signin', fd)).message;
    $('inatToken').value = '';
    const u = await post('/api/inat/upload', new FormData());
    $('inatMsg').textContent = u.message;
  } catch (err) { $('inatMsg').textContent = err.message; }
  finally { loadStatus(); loadRecent(); }
});

$('inatUpload').addEventListener('click', async () => {
  $('inatUpload').disabled = true; $('inatMsg').textContent = 'Uploading…';
  try { $('inatMsg').textContent = (await post('/api/inat/upload', new FormData())).message; }
  catch (err) { $('inatMsg').textContent = err.message; }
  finally { $('inatUpload').disabled = false; loadStatus(); loadRecent(); }
});

$('inatSignout').addEventListener('click', async () => {
  try { $('inatMsg').textContent = (await post('/api/inat/signout', new FormData())).message; }
  catch (err) { $('inatMsg').textContent = err.message; }
  finally { loadStatus(); }
});

$('autoEvery').addEventListener('change', async () => {
  const fd = new FormData(); fd.append('seconds', $('autoEvery').value);
  try { $('autoMsg').textContent = (await post('/api/auto', fd)).message; }
  catch (err) { $('autoMsg').textContent = err.message; }
  finally { $('autoEvery').blur(); loadStatus(); }
});

$('more').addEventListener('click', () => { shown += 30; loadRecent(); });

$('siteForm').addEventListener('submit', async e => {
  e.preventDefault();
  const fd = new FormData(); fd.append('text', $('siteText').value);
  try { say((await post('/api/site', fd)).message); $('siteText').value = ''; }
  catch (err) { say(err.message, 'err'); }
  finally { loadStatus(); }
});

$('siteClear').addEventListener('click', async () => {
  const fd = new FormData(); fd.append('clear', '1');
  try { say((await post('/api/site', fd)).message); }
  catch (err) { say(err.message, 'err'); }
  finally { loadStatus(); }
});

// Ask first so a "nothing checked yet" message shows on the page instead of a
// broken download; then let the browser download the zip normally.
$('inat').addEventListener('click', async () => {
  const s = await (await fetch('/api/status')).json().catch(() => ({}));
  if (!s.checked) { say('No checked observations yet. Tap "Mark checked" on the ones a person has looked at.', 'warn'); return; }
  if (!s.zip_ready) { say('Every checked observation is already on iNaturalist. Nothing to download.'); return; }
  say('Preparing ' + s.zip_ready + ' photo(s) for iNaturalist…');
  window.location.href = '/inaturalist.zip';
});

let shown = 15;
async function loadRecent() {
  try {
    const j = await (await fetch('/api/observations?limit=' + shown)).json();
    $('more').hidden = j.observations.length < shown;
    if (!j.observations.length) {
      $('recent').innerHTML = '<li class="muted" style="display:block">No observations yet. Point the camera at a plant and tap Identify.</li>';
      return;
    }
    $('recent').innerHTML = j.observations.map(o => `
      <li><a href="/photos/${esc(o.photo)}"><img src="/photos/${esc(o.photo)}" alt="Observation ${esc(o.id)}" loading="lazy"></a>
      <div><div class="row"><span class="sci">${esc(o.scientific_name || 'Not identified yet')}</span>
      <span class="score">${pct(o.score)}</span></div>
      <div class="muted">${esc(o.common_name)}${o.common_name ? ' · ' : ''}#${esc(o.id)} · ${esc(o.source)} · ${esc(o.time.replace('T', ' '))}
      <span class="pill ${esc(o.status)}">${esc(o.status.replace('_', ' '))}</span></div>
      ${o.inat_url ? `<a class="inat-link" href="${esc(o.inat_url)}" target="_blank" rel="noopener">On iNaturalist ↗</a>` : ''}
      ${o.inat_note ? `<div class="note">${esc(o.inat_note)}</div>` : ''}</div>
      <div class="buttons">
        <button type="button" class="check" data-check="${esc(o.id)}" aria-pressed="${o.reviewed === 'yes'}"
          aria-label="Mark observation ${esc(o.id)} as checked">${o.reviewed === 'yes' ? 'Checked ✓' : 'Mark checked'}</button>
        <button type="button" class="check" data-planted="${esc(o.id)}" aria-pressed="${o.cultivated === 'yes'}"
          aria-label="Planted by people? Observation ${esc(o.id)}">${o.cultivated === 'yes' ? 'Planted' : 'Wild'}</button>
        <button type="button" class="delete" data-delete="${esc(o.id)}" aria-label="Delete observation ${esc(o.id)}">Delete</button>
      </div></li>`).join('');
  } catch (e) { /* keep the old list */ }
}

async function loadStatus() {
  try {
    const s = await (await fetch('/api/status')).json();
    const parts = [];
    parts.push(s.camera_ok ? 'Camera live' : 'No camera image');
    parts.push(s.plantnet_ready ? 'Pl@ntNet ready' : 'No Pl@ntNet key');
    if (s.pending) parts.push(s.pending + ' waiting');
    if (s.rotation != null) { $('rotate').hidden = false; $('rotation').textContent = s.rotation + '°'; }
    if ('site' in s && s.rotation != null) {
      $('siteCard').hidden = false;
      $('siteNow').textContent = s.site ? s.site.latitude + ', ' + s.site.longitude : 'Not set';
      $('siteNow').className = s.site ? 'muted' : 'unset';
      $('siteClear').hidden = !s.site;
    }
    if (s.auto) {
      $('autoCard').hidden = false;
      const every = $('autoEvery'), value = String(s.auto.every_s);
      if (![...every.options].some(o => o.value === value)) every.add(new Option('Every ' + value + ' seconds', value));
      if (document.activeElement !== every) every.value = value;     // not while someone is choosing
      $('autoNow').textContent = s.auto.message || (s.auto.every_s ? 'On' : 'Off');
    }
    if (s.inat) {
      $('inatCard').hidden = false;
      $('inatSignedOut').hidden = s.inat.signed_in;
      $('inatSignedIn').hidden = !s.inat.signed_in;
      $('inatNow').textContent = s.inat.signed_in
        ? 'Signed in' + (s.inat.login ? ' as ' + s.inat.login : '') + ' until ' + s.inat.expires.replace('T', ' ')
        : 'Not signed in';
      if (s.inat.waiting) parts.push(s.inat.waiting + ' to upload');
      if (s.inat.last_message && !$('inatMsg').textContent) $('inatMsg').textContent = s.inat.last_message;
    }
    $('status').textContent = parts.join(' · ');
  } catch (e) { $('status').textContent = 'Rover not reachable'; }
}

// Some browsers drop MJPEG streams; fall back to refreshing a snapshot.
let polling = false;
$('live').addEventListener('error', () => {
  if (polling) return; polling = true;
  $('liveNote').textContent = 'Showing snapshots (live stream unavailable).';
  setInterval(() => { $('live').src = '/snapshot.jpg?t=' + Date.now(); }, 700);
});

loadStatus(); loadRecent();
setInterval(loadStatus, 5000);
</script>
</body>
</html>
"""
