import os
import random
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
import gdown

TMP = Path("/tmp/rain")
TMP.mkdir(parents=True, exist_ok=True)

# ── Source IDs ─────────────────────────────────────────────────────────────
MLIGHT2_FOLDER = "1gp7ZRbtorKcbACMxBQmDYvjLSp4FLMZu"
AUDIOS_FOLDER  = "1cScWwVtyArYK2wWNsHUZ58RLyuJjervP"
AD_FILE_ID     = "1RgG2oOoF4so-S3pvfwNtL4Df685SVw5C"
SUB_FILE_ID    = "1sLn94znVp69fcXDZHEJB8pa42UjBPCVa"

# ── Output size targets ──────────────────────────────────────────────────────
MIN_SIZE_BYTES    = 1_000_000_000
MAX_SIZE_BYTES    = int(1.99 * 1024 ** 3)  # stay safely under GitHub's 2 GiB per-asset hard limit

AUDIO_BITRATE_K   = 128
VIDEO_BITRATE_K   = 4500  # 4.5 Mbps @ 1080p30
TARGET_SIZE_BYTES = random.randint(int(1.7 * 1024 ** 3), int(1.95 * 1024 ** 3))
TOTAL_BITRATE_K   = VIDEO_BITRATE_K + AUDIO_BITRATE_K
DURATION          = int((TARGET_SIZE_BYTES * 8) / (TOTAL_BITRATE_K * 1000))

X264_PRESET = "medium"

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXT = {".mp4", ".mov", ".webm"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}

TARGET_VIDEO_NAME = os.environ.get("TARGET_VIDEO_NAME", "").strip()
if not TARGET_VIDEO_NAME:
    raise SystemExit("[FATAL] TARGET_VIDEO_NAME env var not set.")

# ── Seamless loop settings (for the base scene) ─────────────────────────────
LOOP_BLEND_FRACTION = 0.15
LOOP_BLEND_MIN_SEC  = 0.4
LOOP_BLEND_MAX_SEC  = 1.5

# ── Ambient audio mix ─────────────────────────────────────────────────────────
NUM_AUDIO_TRACKS         = 5
AUDIO_TRACK_VOLUME_RANGE = (0.30, 0.60)

# ── ad.mp4: small looping PiP window, fixed top-right corner, every 3 min ───
AD_INTERVAL_SEC = 180
AD_BOX_W        = 200
AD_BOX_H        = 200
AD_MARGIN       = 20

# ── SUB.mp4: small looping watermark, pseudo-random x, bottom band, 10 min ──
SUB_INTERVAL_SEC = 600
SUB_WIDTH        = 250   # height derived from source aspect ratio
SUB_BOTTOM_BAND  = 260   # overlay lands somewhere within the last N px of the canvas
SUB_SIDE_MARGIN  = 20

CANVAS_W = 1920
CANVAS_H = 1080

FFMPEG_COMMON = ["-y", "-hide_banner", "-nostdin"]


# ── Generic helpers ───────────────────────────────────────────────────────────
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


def run_ffmpeg(cmd, label):
    """Run an ffmpeg command, always with -nostdin/stdin=DEVNULL, printing full
    output on failure so the actual error is visible in CI logs."""
    print(f"[FFMPEG] {label}: {' '.join(cmd)}")
    proc = subprocess.run(
        cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL
    )
    if proc.returncode != 0:
        print(f"----- {label} STDOUT -----\n{proc.stdout}")
        print(f"----- {label} STDERR -----\n{proc.stderr}")
        raise SystemExit(f"[FATAL] {label} failed (exit {proc.returncode}).")
    return proc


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
        capture_output=True, text=True, stdin=subprocess.DEVNULL,
    )
    try:
        return float(result.stdout.strip())
    except (ValueError, AttributeError):
        raise SystemExit(f"[FATAL] Could not read duration for {path} via ffprobe: {result.stderr}")


def probe_dimensions(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0", str(path)],
        capture_output=True, text=True, stdin=subprocess.DEVNULL,
    )
    try:
        w, h = result.stdout.strip().split("x")
        return int(w), int(h)
    except Exception:
        raise SystemExit(f"[FATAL] Could not read dimensions for {path}: {result.stderr}")


def sanitize(path: Path) -> Path:
    safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in path.name)
    if safe_name != path.name:
        safe_path = path.parent / safe_name
        path.rename(safe_path)
        print(f"[OK] Renamed {path.name} -> {safe_name}")
        return safe_path
    return path


def check_binaries():
    for exe in ("ffmpeg", "ffprobe"):
        result = subprocess.run(["which", exe], capture_output=True, text=True)
        if result.returncode != 0:
            raise SystemExit(f"[FATAL] Required binary not found on PATH: {exe}")
    v = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True)
    print(f"[OK] {v.stdout.splitlines()[0] if v.stdout else 'ffmpeg present'}")


# ── Scene loop ─────────────────────────────────────────────────────────────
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
        "ffmpeg", *FFMPEG_COMMON,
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
    run_ffmpeg(cmd, "seamless loop")

    if not out_path.exists() or out_path.stat().st_size == 0:
        raise SystemExit("[FATAL] Seamless loop generation produced no output.")
    print(f"[OK] Seamless loop created: {out_path.name}")
    return out_path


# ── Looping overlay "unit" builder (used for both ad.mp4 and SUB.mp4) ──────
def build_loop_unit(src_path, box_w, box_h, interval_sec, out_path, label):
    """
    Scales src to box_w x box_h and pads it (with black filler) so the unit's
    total duration equals interval_sec exactly. Looping this unit with
    -stream_loop -1 then guarantees the source clip always restarts cleanly
    at the top of every interval, with no drift.

    If the source clip is itself longer than interval_sec, no filler is
    added and the loop period becomes the clip's own duration instead.

    Returns (out_path, effective_interval_sec, clip_dur_sec).
    """
    clip_dur = probe_duration(src_path)
    filler_dur = round(interval_sec - clip_dur, 3)

    if filler_dur <= 0:
        print(f"[UNIT] {label}: clip ({clip_dur:.2f}s) is longer than the requested "
              f"interval ({interval_sec}s) — looping the clip on its own natural length instead.")
        cmd = [
            "ffmpeg", *FFMPEG_COMMON,
            "-i", str(src_path),
            "-vf", f"scale={box_w}:{box_h}:force_original_aspect_ratio=decrease,"
                   f"pad={box_w}:{box_h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p",
            "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
            str(out_path),
        ]
        run_ffmpeg(cmd, f"{label} unit build")
        return out_path, clip_dur, clip_dur

    filter_complex = (
        f"[0:v]scale={box_w}:{box_h}:force_original_aspect_ratio=decrease,"
        f"pad={box_w}:{box_h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p[main];"
        f"[1:v]format=yuv420p,setsar=1[filler];"
        f"[main][filler]concat=n=2:v=1:a=0[outv]"
    )
    cmd = [
        "ffmpeg", *FFMPEG_COMMON,
        "-i", str(src_path),
        "-f", "lavfi", "-t", f"{filler_dur:.3f}", "-i", f"color=c=black:s={box_w}x{box_h}:r=30",
        "-filter_complex", filter_complex,
        "-map", "[outv]",
        "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        str(out_path),
    ]
    print(f"[UNIT] {label}: clip={clip_dur:.2f}s + filler={filler_dur:.2f}s = unit {interval_sec}s")
    run_ffmpeg(cmd, f"{label} unit build")

    if not out_path.exists() or out_path.stat().st_size == 0:
        raise SystemExit(f"[FATAL] {label} unit build produced no output.")
    print(f"[OK] {label} loop unit created: {out_path.name}")
    return out_path, interval_sec, clip_dur


# ── Main pipeline ────────────────────────────────────────────────────────────
def main():
    check_binaries()
    check_disk(TMP, 5.0, "before downloads")

    mlight2_dir = TMP / "mlight2"
    audios_dir  = TMP / "audios"
    ad_raw_path  = TMP / "ad.mp4"
    sub_raw_path = TMP / "SUB.mp4"

    dl_folder(MLIGHT2_FOLDER, mlight2_dir, "mlight2")
    dl_folder(AUDIOS_FOLDER,  audios_dir,  "audios")
    dl_file(AD_FILE_ID,  ad_raw_path,  "ad.mp4")
    dl_file(SUB_FILE_ID, sub_raw_path, "SUB.mp4")

    # Locate target video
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

    # Pick 5 random ambient audio tracks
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

    # Build looping overlay units for ad + SUB
    sub_w0, sub_h0 = probe_dimensions(sub_raw_path)
    sub_scaled_h = max(20, round(SUB_WIDTH * sub_h0 / sub_w0))

    ad_unit_path, ad_interval, ad_dur = build_loop_unit(
        ad_raw_path, AD_BOX_W, AD_BOX_H, AD_INTERVAL_SEC, TMP / "ad_unit.mp4", "ad.mp4"
    )
    sub_unit_path, sub_interval, sub_dur = build_loop_unit(
        sub_raw_path, SUB_WIDTH, sub_scaled_h, SUB_INTERVAL_SEC, TMP / "sub_unit.mp4", "SUB.mp4"
    )

    check_disk(TMP, 3.0, "after downloads")

    output_path = TMP / f"OUT_{scene_path.stem}.mp4"

    print(f"""
=== RENDER JOB ===
  SCENE        : {scene_path.name} ({'image' if is_image else 'video'})
  AUDIO TRACKS : {len(selected_audio)} random from audios/
  AD           : {AD_BOX_W}x{AD_BOX_H} top-right, every {ad_interval:.1f}s, plays {ad_dur:.1f}s
  SUB          : {SUB_WIDTH}x{sub_scaled_h} bottom band, every {sub_interval:.1f}s, plays {sub_dur:.1f}s
  DURATION     : {DURATION}s ({DURATION//3600}h {(DURATION%3600)//60}m)
  TARGET SIZE  : {TARGET_SIZE_BYTES / 1e9:.2f} GB
  VIDEO BITRATE: {VIDEO_BITRATE_K}k
  PRESET       : {X264_PRESET}
""")

    # ── Inputs: 0=scene, 1=ad_unit, 2=sub_unit, 3..7=audio tracks ──────────
    input_args = []
    if is_image:
        input_args += ["-loop", "1", "-framerate", "1", "-i", str(scene_path)]
    else:
        input_args += ["-stream_loop", "-1", "-i", str(scene_path)]

    input_args += ["-stream_loop", "-1", "-i", str(ad_unit_path)]
    input_args += ["-stream_loop", "-1", "-i", str(sub_unit_path)]

    audio_indices = []
    idx = 3
    for f in selected_audio:
        input_args += ["-stream_loop", "-1", "-i", str(f)]
        audio_indices.append(idx)
        idx += 1

    # SUB position: deterministic pseudo-random per cycle via a sine hash,
    # so each 10-minute cycle lands somewhere different in the bottom band.
    y_top    = CANVAS_H - SUB_BOTTOM_BAND
    y_range  = max(10, SUB_BOTTOM_BAND - sub_scaled_h - 10)
    x_range  = max(10, CANVAS_W - SUB_WIDTH - 2 * SUB_SIDE_MARGIN)
    sub_x_expr = f"{SUB_SIDE_MARGIN}+({x_range})*abs(sin(floor(t/{sub_interval})*12.9898))"
    sub_y_expr = f"{y_top}+({y_range})*abs(sin(floor(t/{sub_interval})*78.233))"

    filter_complex = (
        f"[0:v]scale={CANVAS_W}:{CANVAS_H}:force_original_aspect_ratio=decrease,"
        f"pad={CANVAS_W}:{CANVAS_H}:(ow-iw)/2:(oh-ih)/2,fps=30,format=yuv420p[base];"
        f"[base][1:v]overlay=x=W-w-{AD_MARGIN}:y={AD_MARGIN}:"
        f"enable='lt(mod(t\\,{ad_interval}),{ad_dur:.3f})'[v1];"
        f"[v1][2:v]overlay=x='{sub_x_expr}':y='{sub_y_expr}':"
        f"enable='lt(mod(t\\,{sub_interval}),{sub_dur:.3f})'[v2]"
    )

    audio_parts = []
    mix_refs = []
    for i, (in_idx, vol) in enumerate(zip(audio_indices, audio_volumes)):
        lbl = f"a{i}"
        audio_parts.append(f"[{in_idx}:a]volume={vol}[{lbl}]")
        mix_refs.append(f"[{lbl}]")
    audio_parts.append(f"{''.join(mix_refs)}amix=inputs={len(mix_refs)}:duration=longest:normalize=0[outa]")

    filter_complex = ";".join([filter_complex] + audio_parts)

    cmd = [
        "ffmpeg", *FFMPEG_COMMON, "-fflags", "+genpts",
        *input_args,
        "-filter_complex", filter_complex,
        "-map", "[v2]",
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
    print(" ".join(cmd))
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        stdin=subprocess.DEVNULL,
    )
    stopped_by_watcher = False

    def size_watcher():
        nonlocal stopped_by_watcher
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


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        print("----- UNCAUGHT EXCEPTION -----")
        traceback.print_exc()
        sys.exit(1)
