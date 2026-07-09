import os
import random
import subprocess
import threading
import time
from pathlib import Path
import gdown

TMP = Path("/tmp/rain")
TMP.mkdir(parents=True, exist_ok=True)

MLIGHT2_FOLDER = "1gp7ZRbtorKcbACMxBQmDYvjLSp4FLMZu"
AUDIOS_FOLDER  = "1cScWwVtyArYK2wWNsHUZ58RLyuJjervP"
AD_FILE_ID     = "1RgG2oOoF4so-S3pvfwNtL4Df685SVw5C"
SUB_FILE_ID    = "1sLn94znVp69fcXDZHEJB8pa42UjBPCVa"

MIN_SIZE_BYTES    = 1_000_000_000
MAX_SIZE_BYTES    = int(1.99 * 1024 ** 3)  # stay safely under GitHub's 2 GiB per-asset hard limit

# --- QUALITY-FIRST MODE ---
AUDIO_BITRATE_K   = 128
VIDEO_BITRATE_K   = 4500  # 4.5 Mbps @ 1080p30

TARGET_SIZE_BYTES = random.randint(int(1.7 * 1024 ** 3), int(1.95 * 1024 ** 3))

TOTAL_BITRATE_K   = VIDEO_BITRATE_K + AUDIO_BITRATE_K
DURATION          = int((TARGET_SIZE_BYTES * 8) / (TOTAL_BITRATE_K * 1000))

X264_PRESET      = "medium"

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXT = {".mp4", ".mov", ".webm"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}

TARGET_VIDEO_NAME = os.environ.get("TARGET_VIDEO_NAME", "").strip()
if not TARGET_VIDEO_NAME:
    raise SystemExit("[FATAL] TARGET_VIDEO_NAME env var not set.")

# --- Seamless loop settings (for the base scene) ---
LOOP_BLEND_FRACTION = 0.15
LOOP_BLEND_MIN_SEC  = 0.4
LOOP_BLEND_MAX_SEC  = 1.5

# --- Ambient audio mix ---
NUM_AUDIO_TRACKS         = 5
AUDIO_TRACK_VOLUME_RANGE = (0.30, 0.60)

# --- ad.mp4: small PiP window, fixed top-right corner, every 3 minutes ---
AD_INTERVAL_SEC = 180
AD_BOX_W        = 200
AD_BOX_H        = 200
AD_MARGIN       = 20

# --- SUB.mp4: small watermark, random x, bottom band, every 10 minutes ---
SUB_INTERVAL_SEC  = 600
SUB_WIDTH         = 250   # height derived from aspect ratio
SUB_BOTTOM_BAND   = 260   # overlay is placed somewhere within the last N px of the 1080 canvas
SUB_SIDE_MARGIN   = 20

CANVAS_W = 1920
CANVAS_H = 1080


def run_with_timeout(fn, timeout_sec=1800, label="operation"):
    result = [None]; error = [None]
    def worker():
        try: result[0] = fn()
        except Exception as e: error[0] = e
    t = threading.Thread(target=worker, daemon=True)
    t.start(); t.join(timeout_sec)
    if t.is_alive():
        raise TimeoutError(f"[TIMEOUT] {label} exceeded {timeout_sec}s")
    if error[0]: raise error[0]
    return result[0]


def dl_folder(folder_id, dest_dir, label, retries=3, timeout=900):
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    for attempt in range(1, retries + 1):
        try:
            print(f"[DL] {label} attempt {attempt}/{retries}")
            run_with_timeout(
                lambda: gdown.download_folder(id=folder_id, output=str(dest_dir), quiet=False),
                timeout_sec=timeout, label=label,
            )
            print(f"[OK] {label} downloaded.")
            return
        except Exception as e:
            print(f"[WARN] {label} attempt {attempt} failed: {e}")
            if attempt < retries:
                time.sleep(30 * attempt)
    raise SystemExit(f"[FATAL] Could not download {label}.")


def dl_file(file_id, dest_path, label, retries=3, timeout=600):
    dest_path = Path(dest_path)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(1, retries + 1):
        try:
            print(f"[DL] {label} attempt {attempt}/{retries}")
            run_with_timeout(
                lambda: gdown.download(id=file_id, output=str(dest_path), quiet=False, fuzzy=True),
                timeout_sec=timeout, label=label,
            )
            if dest_path.exists() and dest_path.stat().st_size > 0:
                print(f"[OK] {label} downloaded.")
                return
            raise RuntimeError("file missing or empty after download")
        except Exception as e:
            print(f"[WARN] {label} attempt {attempt} failed: {e}")
            if attempt < retries:
                time.sleep(30 * attempt)
    raise SystemExit(f"[FATAL] Could not download {label}.")


def check_disk(path, min_gb, label="disk check"):
    stat = os.statvfs(str(path))
    free_gb = (stat.f_bavail * stat.f_frsize) / (1024 ** 3)
    print(f"[DISK] {label}: {free_gb:.1f} GB free")
    if free_gb < min_gb:
        raise SystemExit(f"[FATAL] Need {min_gb} GB, only {free_gb:.1f} GB free.")
    return free_gb


def probe_duration(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True,
    )
    try:
        return float(result.stdout.strip())
    except (ValueError, AttributeError):
        raise SystemExit(f"[FATAL] Could not read duration for {path} via ffprobe: {result.stderr}")


def probe_dimensions(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0", str(path)],
        capture_output=True, text=True,
    )
    try:
        w, h = result.stdout.strip().split("x")
        return int(w), int(h)
    except Exception:
        raise SystemExit(f"[FATAL] Could not read dimensions for {path}: {result.stderr}")


def make_seamless_loop(src_path):
    clip_dur = probe_duration(src_path)
    if clip_dur <= 1.0:
        print(f"[LOOP] Clip too short ({clip_dur:.2f}s) to blend safely — using as-is.")
        return src_path

    blend = max(LOOP_BLEND_MIN_SEC, min(LOOP_BLEND_MAX_SEC, clip_dur * LOOP_BLEND_FRACTION))
    blend = min(blend, clip_dur * 0.4)
    offset = round(clip_dur - blend, 3)

    out_path = src_path.parent / f"seamless_{src_path.stem}.mp4"

    filter_complex = (
        f"[0:v]split=2[v1][v2];"
        f"[v2]trim=0:{blend:.3f},setpts=PTS-STARTPTS[vtail];"
        f"[v1][vtail]xfade=transition=fade:duration={blend:.3f}:offset={offset:.3f}[outv]"
    )

    cmd = [
        "ffmpeg", "-y", "-hide_banner",
        "-i", str(src_path),
        "-filter_complex", filter_complex,
        "-map", "[outv]",
        "-an",
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "18",
        str(out_path),
    ]

    print(f"[LOOP] Building seamless loop: clip={clip_dur:.2f}s blend={blend:.2f}s offset={offset:.2f}s")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not out_path.exists() or out_path.stat().st_size == 0:
        print(proc.stdout)
        print(proc.stderr)
        raise SystemExit("[FATAL] Seamless loop generation failed.")

    print(f"[OK] Seamless loop created: {out_path.name}")
    return out_path


def sanitize(path: Path) -> Path:
    safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in path.name)
    if safe_name != path.name:
        safe_path = path.parent / safe_name
        path.rename(safe_path)
        print(f"[OK] Renamed {path.name} -> {safe_name}")
        return safe_path
    return path


# ── Downloads ──────────────────────────────────────────────────────────────────
check_disk(TMP, 5.0, "before downloads")

mlight2_dir = TMP / "mlight2"
audios_dir  = TMP / "audios"
ad_path     = TMP / "ad.mp4"
sub_path    = TMP / "SUB.mp4"

dl_folder(MLIGHT2_FOLDER, mlight2_dir, "mlight2")
dl_folder(AUDIOS_FOLDER,  audios_dir,  "audios")
dl_file(AD_FILE_ID,  ad_path,  "ad.mp4")
dl_file(SUB_FILE_ID, sub_path, "SUB.mp4")

# ── Locate target video ──────────────────────────────────────────────────────
matches = [p for p in mlight2_dir.rglob("*") if p.is_file() and p.name == TARGET_VIDEO_NAME]
if not matches:
    raise SystemExit(f"[FATAL] {TARGET_VIDEO_NAME} not found in mlight2 folder.")
scene_path = sanitize(matches[0])

scene_ext = scene_path.suffix.lower()
is_image  = scene_ext in IMAGE_EXT
is_video  = scene_ext in VIDEO_EXT
if not is_image and not is_video:
    raise SystemExit(f"[FATAL] Unsupported file type: {scene_ext}")
print(f"[OK] Scene: {scene_path.name} ({'image' if is_image else 'video'})")

if is_video:
    scene_path = make_seamless_loop(scene_path)

# ── Pick 5 random ambient audio tracks ───────────────────────────────────────
audio_files = sorted(p for p in audios_dir.rglob("*") if p.suffix.lower() in AUDIO_EXT and p.is_file())
if not audio_files:
    raise SystemExit("[FATAL] No audio found in audios folder.")

if len(audio_files) >= NUM_AUDIO_TRACKS:
    selected_audio = random.sample(audio_files, NUM_AUDIO_TRACKS)
else:
    selected_audio = [random.choice(audio_files) for _ in range(NUM_AUDIO_TRACKS)]

audio_volumes = [round(random.uniform(*AUDIO_TRACK_VOLUME_RANGE), 2) for _ in selected_audio]
for f, v in zip(selected_audio, audio_volumes):
    print(f"[OK] Audio track: {f.name} @ {int(v*100)}%")

# ── ad.mp4 / SUB.mp4 metadata ────────────────────────────────────────────────
ad_dur  = probe_duration(ad_path)
sub_dur = probe_duration(sub_path)
sub_w0, sub_h0 = probe_dimensions(sub_path)
sub_scaled_h = max(2, round(SUB_WIDTH * sub_h0 / sub_w0))
print(f"[OK] ad.mp4 duration={ad_dur:.2f}s | SUB.mp4 duration={sub_dur:.2f}s scaled={SUB_WIDTH}x{sub_scaled_h}")

check_disk(TMP, 3.0, "after downloads")

output_path = TMP / f"OUT_{scene_path.stem}.mp4"

# ── Compute ad / SUB occurrence schedule ─────────────────────────────────────
ad_starts = []
t = AD_INTERVAL_SEC
while t + ad_dur <= DURATION:
    ad_starts.append(t)
    t += AD_INTERVAL_SEC

sub_starts = []
t = SUB_INTERVAL_SEC
while t + sub_dur <= DURATION:
    sub_starts.append(t)
    t += SUB_INTERVAL_SEC

sub_positions = []
y_min = CANVAS_H - SUB_BOTTOM_BAND
y_max = CANVAS_H - sub_scaled_h - 10
lo, hi = min(y_min, y_max), max(y_min, y_max)
for _ in sub_starts:
    x = random.randint(SUB_SIDE_MARGIN, max(SUB_SIDE_MARGIN, CANVAS_W - SUB_WIDTH - SUB_SIDE_MARGIN))
    y = random.randint(lo, hi)
    sub_positions.append((x, y))

print(f"""
=== RENDER JOB ===
  SCENE        : {scene_path.name} ({'image' if is_image else 'video'})
  AUDIO TRACKS  : {len(selected_audio)} random from audios/
  AD OCCURRENCES: {len(ad_starts)} (every {AD_INTERVAL_SEC}s, {AD_BOX_W}x{AD_BOX_H} top-right)
  SUB OCCURRENCES: {len(sub_starts)} (every {SUB_INTERVAL_SEC}s, random bottom position)
  DURATION     : {DURATION}s ({DURATION//3600}h {(DURATION%3600)//60}m)
  TARGET SIZE  : {TARGET_SIZE_BYTES / 1e9:.2f} GB
  VIDEO BITRATE: {VIDEO_BITRATE_K}k
  PRESET       : {X264_PRESET}
""")

# ── Build ffmpeg inputs ──────────────────────────────────────────────────────
input_args = []
idx = 0

if is_image:
    input_args += ["-loop", "1", "-framerate", "1", "-i", str(scene_path)]
else:
    input_args += ["-stream_loop", "-1", "-i", str(scene_path)]
scene_idx = idx; idx += 1

audio_indices = []
for f in selected_audio:
    input_args += ["-stream_loop", "-1", "-i", str(f)]
    audio_indices.append(idx); idx += 1

ad_indices = []
for start in ad_starts:
    input_args += ["-itsoffset", f"{start}", "-i", str(ad_path)]
    ad_indices.append(idx); idx += 1

sub_indices = []
for start in sub_starts:
    input_args += ["-itsoffset", f"{start}", "-i", str(sub_path)]
    sub_indices.append(idx); idx += 1

# ── Build filter_complex ──────────────────────────────────────────────────────
parts = [
    f"[{scene_idx}:v]scale={CANVAS_W}:{CANVAS_H}:force_original_aspect_ratio=decrease,"
    f"pad={CANVAS_W}:{CANVAS_H}:(ow-iw)/2:(oh-ih)/2,fps=30,format=yuv420p[base0]"
]
current_label = "base0"
stage = 0

for i, (start, in_idx) in enumerate(zip(ad_starts, ad_indices)):
    stage += 1
    scaled_label = f"ad{i}"
    out_label = f"v{stage}"
    parts.append(f"[{in_idx}:v]scale={AD_BOX_W}:{AD_BOX_H}[{scaled_label}]")
    parts.append(
        f"[{current_label}][{scaled_label}]overlay=x=W-w-{AD_MARGIN}:y={AD_MARGIN}:"
        f"enable='between(t,{start},{start + ad_dur:.3f})'[{out_label}]"
    )
    current_label = out_label

for i, (start, (x, y), in_idx) in enumerate(zip(sub_starts, sub_positions, sub_indices)):
    stage += 1
    scaled_label = f"sub{i}"
    out_label = f"v{stage}"
    parts.append(f"[{in_idx}:v]scale={SUB_WIDTH}:-2[{scaled_label}]")
    parts.append(
        f"[{current_label}][{scaled_label}]overlay=x={x}:y={y}:"
        f"enable='between(t,{start},{start + sub_dur:.3f})'[{out_label}]"
    )
    current_label = out_label

final_video_label = current_label

audio_mix_parts = []
mix_refs = []
for i, (in_idx, vol) in enumerate(zip(audio_indices, audio_volumes)):
    lbl = f"a{i}"
    audio_mix_parts.append(f"[{in_idx}:a]volume={vol}[{lbl}]")
    mix_refs.append(f"[{lbl}]")
audio_mix_parts.append(f"{''.join(mix_refs)}amix=inputs={len(mix_refs)}:duration=longest:normalize=0[outa]")

filter_complex = ";".join(parts + audio_mix_parts)

cmd = [
    "ffmpeg", "-y", "-hide_banner", "-fflags", "+genpts",
    *input_args,
    "-filter_complex", filter_complex,
    "-map", f"[{final_video_label}]",
    "-map", "[outa]",
    "-t", str(DURATION),
    "-c:v", "libx264",
    "-preset", X264_PRESET,
    "-b:v", f"{VIDEO_BITRATE_K}k",
    "-bufsize", f"{VIDEO_BITRATE_K * 2}k",
    "-maxrate", f"{int(VIDEO_BITRATE_K * 1.2)}k",
    "-c:a", "aac",
    "-b:a", f"{AUDIO_BITRATE_K}k",
    "-ar", "44100",
    "-pix_fmt", "yuv420p",
    "-r", "30",
    "-g", "60",
    "-profile:v", "high",
    "-level", "4.1",
    "-movflags", "+faststart",
    str(output_path),
]

print("=== Starting FFmpeg ===")
proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
stopped_by_watcher = False


def size_watcher():
    global stopped_by_watcher
    while proc.poll() is None:
        time.sleep(10)
        if output_path.exists():
            size = output_path.stat().st_size
            print(f"[SIZE] {size/1024**2:.0f} MB  ({size/1024**3:.3f} GB)", flush=True)
            if size >= MAX_SIZE_BYTES:
                print("[SIZE] Reached cap — stopping FFmpeg.", flush=True)
                stopped_by_watcher = True
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                break


watcher_thread = threading.Thread(target=size_watcher, daemon=True)
watcher_thread.start()

for line in proc.stdout:
    print(line, end="", flush=True)

proc.wait()
watcher_thread.join(timeout=30)

if not stopped_by_watcher and proc.returncode not in (0, -15, 255):
    raise SystemExit(f"[FATAL] FFmpeg exited with code {proc.returncode}")

if not output_path.exists() or output_path.stat().st_size == 0:
    raise SystemExit("[FATAL] Output file missing or empty.")

final_size    = output_path.stat().st_size
final_size_mb = final_size / (1024 ** 2)
final_size_gb = final_size / (1024 ** 3)
stop_reason   = "size cap" if stopped_by_watcher else "duration reached"

if final_size < MIN_SIZE_BYTES:
    raise SystemExit(f"[FATAL] Output only {final_size_gb:.3f} GB — below 1 GB minimum.")

print(f"""
=== RENDER COMPLETE ===
  Output    : {output_path}
  Stop      : {stop_reason}
  Size      : {final_size_mb:.1f} MB ({final_size_gb:.3f} GB)
  OK        : {'YES' if MIN_SIZE_BYTES <= final_size <= MAX_SIZE_BYTES else 'OUT OF RANGE'}
""")

github_output = os.environ.get("GITHUB_OUTPUT")
if github_output:
    with open(github_output, "a") as f:
        f.write(f"output_path={output_path}\n")
        f.write(f"scene_name={scene_path.name}\n")
        f.write(f"duration_seconds={DURATION}\n")
        f.write(f"final_size_mb={final_size_mb:.1f}\n")
        f.write(f"stop_reason={stop_reason}\n")
