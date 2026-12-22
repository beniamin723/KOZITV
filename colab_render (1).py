# Paste into one Google Colab cell and run.
import os, glob, random, shutil, subprocess
from google.colab import drive

IN = "/content/drive/MyDrive/kozi_input"      # your folder: images + songs together
FPS = 1
MIN_MINUTES, MAX_MINUTES = 2, 2                # test; later change to 60, 170

drive.mount("/content/drive")
OUT = "/content/drive/MyDrive/AmbienceStudio/videos"
os.makedirs(OUT, exist_ok=True)

files = glob.glob(IN + "/*")
images = [f for f in files if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))]
songs = [f for f in files if f.lower().endswith((".mp3", ".wav", ".m4a"))]
assert images and songs, "Need at least 1 image and 1 song. Check the kozi_input folder."

def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args], check=True)

for image in sorted(images):
    name = os.path.splitext(os.path.basename(image))[0]
    final = f"{OUT}/{name}.mp4"
    if os.path.exists(final):
        print("already done:", name)
        continue
    minutes = random.randint(MIN_MINUTES, MAX_MINUTES)
    print("making", name, minutes, "min")
    ffmpeg("-loop", "1", "-framerate", str(FPS), "-i", image, "-t", "10",
           "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,format=yuv420p",
           "-c:v", "libx264", "-tune", "stillimage", "-bf", "0", "/content/clip.mp4")
    ffmpeg("-stream_loop", "-1", "-i", "/content/clip.mp4",
           "-stream_loop", "-1", "-i", random.choice(songs),
           "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
           "-t", str(minutes * 60), "-movflags", "+faststart", "/content/video.mp4")
    shutil.move("/content/video.mp4", final)
    print("saved", final)
