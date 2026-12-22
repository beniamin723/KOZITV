import os, glob, random, shutil, subprocess
from google.colab import drive

IN = "/content/drive/MyDrive/kozi_input"   # pictures + songs
FPS = 1
MIN_MINUTES, MAX_MINUTES = 60, 170         # random length
MIN_GB, MAX_GB = 1.73, 1.87                # random size, with a safety margin

drive.mount("/content/drive")
OUT = "/content/drive/MyDrive/AmbienceStudio/videos"
os.makedirs(OUT, exist_ok=True)

files = glob.glob(IN + "/*")
images = [f for f in files if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))]
songs = [f for f in files if f.lower().endswith((".mp3", ".wav", ".m4a"))]
assert images and songs, "Need at least 1 image and 1 song in kozi_input"

def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args], check=True)

for image in sorted(images):
    name = os.path.splitext(os.path.basename(image))[0]
    final = f"{OUT}/{name}.mp4"
    if os.path.exists(final):
        print("already done:", name)
        continue
    seconds = random.randint(MIN_MINUTES, MAX_MINUTES) * 60
    target = random.uniform(MIN_GB, MAX_GB) * 1024**3
    rate = str(int((target * 8 / seconds - 192000) * 0.998))   # video bits per second
    print("making", name, seconds // 60, "min, about", round(target / 1024**3, 2), "GB")
    ffmpeg("-loop", "1", "-framerate", str(FPS), "-i", image, "-t", "60",
           "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,format=yuv420p",
           "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-bf", "0",
           "-b:v", rate, "-minrate", rate, "-maxrate", rate, "-bufsize", str(int(rate) * 2),
           "-x264-params", "nal-hrd=cbr:force-cfr=1", "/content/clip.mp4")
    ffmpeg("-stream_loop", "-1", "-i", "/content/clip.mp4",
           "-stream_loop", "-1", "-i", random.choice(songs),
           "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
           "-t", str(seconds), "-movflags", "+faststart", "/content/video.mp4")
    size = os.path.getsize("/content/video.mp4") / 1024**3
    shutil.move("/content/video.mp4", final)
    print("saved", final, "size:", round(size, 2), "GB")
