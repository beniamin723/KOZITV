import glob, hashlib, json, os, random, re, subprocess, sys

FPS = 24
MIN_MINUTES, MAX_MINUTES = 60, 170
MIN_GB, MAX_GB = 1.73, 1.87          # GitHub release files must be under 2 GiB
SNOW = "input/snow_greenscreen.mp4"

def run(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout

def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args], check=True)

# Inputs come from the release called "input"
os.makedirs("input", exist_ok=True)
subprocess.run(["gh", "release", "download", "input", "--dir", "input", "--clobber"], check=True)

# Finished videos go to the release called "videos"
if subprocess.run(["gh", "release", "view", "videos"], capture_output=True).returncode != 0:
    run("gh", "release", "create", "videos", "--title", "Videos", "--notes", "Finished videos")
assets = json.loads(run("gh", "release", "view", "videos", "--json", "assets"))["assets"]
done = {a["name"] for a in assets if a["state"] == "uploaded"}

files = glob.glob("input/*")
images = sorted(f for f in files if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp")))
songs = [f for f in files if f.lower().endswith((".mp3", ".wav", ".m4a"))]
assert images and songs, "Upload at least 1 image and 1 song to the 'input' release"
assert os.path.exists(SNOW), "Upload snow_greenscreen.mp4 to the 'input' release"

SNOW_SECONDS = float(run("ffprobe", "-v", "error", "-show_entries", "format=duration",
                         "-of", "csv=p=0", SNOW))

MIX = ("[0:v]scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,"
       "setsar=1,format=gbrp[bg];"
       f"[1:v]fps={FPS},scale=1280:720,format=gbrp,extractplanes=r,"
       "lut=y='clip((val-6)*255/232,0,255)',format=gray,format=gbrp,setsar=1[mask];"
       f"color=c=0xF0F6FA:s=1280x720:r={FPS},format=gbrp[white];"
       "[bg][white][mask]maskedmerge,format=yuv420p[v]")

def make(image, out_name):
    seconds = random.randint(MIN_MINUTES, MAX_MINUTES) * 60
    target = random.uniform(MIN_GB, MAX_GB) * 1024**3
    rate = str(int((target * 8 / seconds - 192000) * 0.998))
    print("making", out_name, seconds // 60, "min", flush=True)
    ffmpeg("-loop", "1", "-framerate", str(FPS), "-i", image,
           "-stream_loop", "-1", "-i", SNOW,
           "-filter_complex", MIX, "-map", "[v]", "-an", "-t", str(SNOW_SECONDS),
           "-c:v", "libx264", "-preset", "veryfast", "-bf", "0",
           "-b:v", rate, "-minrate", rate, "-maxrate", rate, "-bufsize", str(int(rate) * 2),
           "-x264-params", "nal-hrd=cbr:force-cfr=1", "clip.mp4")
    ffmpeg("-stream_loop", "-1", "-i", "clip.mp4",
           "-stream_loop", "-1", "-i", random.choice(songs),
           "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
           "-t", str(seconds), "-movflags", "+faststart", out_name)
    size = os.path.getsize(out_name)
    assert size < 2 * 1024**3, f"{out_name} is over 2 GiB"
    subprocess.run(["gh", "release", "upload", "videos", out_name, "--clobber"], check=True)
    print("uploaded", out_name, round(size / 1024**3, 2), "GB", flush=True)

failed = []
for image in images:
    stem = os.path.splitext(os.path.basename(image))[0]
    safe = re.sub(r"[^A-Za-z0-9_-]+", "-", stem).strip("-") or "video"
    out_name = f"{safe}-{hashlib.md5(stem.encode()).hexdigest()[:6]}.mp4"
    if out_name in done:
        print("already done:", stem)
        continue
    try:
        make(image, out_name)
    except Exception as error:
        print("FAILED:", stem, error, flush=True)
        failed.append(stem)
    finally:
        for temp in ("clip.mp4", out_name):
            if os.path.exists(temp):
                os.remove(temp)

sys.exit(f"Failed: {failed}" if failed else 0)
