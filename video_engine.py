"""Images + songs -> 720p ambience videos. pip install psutil tkinterdnd2 (and install ffmpeg)"""
import os, json, random, shutil, subprocess, threading
import tkinter as tk
from tkinter import filedialog, messagebox
import psutil
try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
except ImportError:
    TkinterDnD = None

OUT = r"D:\AmbienceStudio\videos" if os.path.isdir("D:\\") else os.path.abspath("videos")
QUEUE = os.path.join(OUT, "queue.json")
IMG, AUD = (".png", ".jpg", ".jpeg", ".webp", ".bmp"), (".mp3", ".wav", ".m4a", ".flac", ".ogg")
proc, paused, stopped, status, worker = None, False, False, "Ready", None

def run(args):
    global proc
    if stopped: raise InterruptedError
    with open(os.path.join(OUT, "ffmpeg_log.txt"), "w") as log:
        proc = subprocess.Popen(["ffmpeg", "-y", "-v", "error", *args], stderr=log, stdin=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
        if paused: psutil.Process(proc.pid).suspend()
        code = proc.wait()
    if stopped: raise InterruptedError
    if code: raise RuntimeError("ffmpeg failed, see ffmpeg_log.txt")

def render(job):
    clip, part = os.path.join(OUT, "_clip.mp4"), job["out"] + ".part.mp4"
    fps, threads = str(job["fps"]), str(job["threads"])
    run(["-loop", "1", "-framerate", fps, "-i", job["image"], "-t", "10",
         "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,format=yuv420p",
         "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-bf", "0",
         "-threads", threads, clip])
    # the short clip is copied again and again, so hours of video cost little CPU
    run(["-stream_loop", "-1", "-i", clip, "-stream_loop", "-1", "-i", job["song"],
         "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
         "-threads", threads, "-t", str(job["seconds"]), "-movflags", "+faststart", part])
    os.replace(part, job["out"])

def load():
    try:
        with open(QUEUE, encoding="utf-8") as f: return json.load(f)
    except (OSError, ValueError): return []

def save(jobs):
    with open(QUEUE, "w", encoding="utf-8") as f: json.dump(jobs, f, indent=1)

def work(jobs):
    global status
    todo = [j for j in jobs if not j.get("done")]
    for i, job in enumerate(todo, 1):
        status = f"Video {i}/{len(todo)}: {os.path.basename(job['out'])} ({job['seconds']//60} min)"
        try:
            render(job)
        except InterruptedError:
            status = "Stopped. Press Start / Resume to continue."; return
        except Exception as e:
            status = f"Error: {e}"; return
        job["done"] = True
        save(jobs)
    status = "All done: " + OUT

def add(paths):
    for p in paths:
        ext = os.path.splitext(p)[1].lower()
        if ext in IMG: images.insert("end", p)
        elif ext in AUD: songs.insert("end", p)

def start():
    global worker, paused, stopped, status
    if worker and worker.is_alive(): return
    if not shutil.which("ffmpeg"): return messagebox.showerror("Missing", "Install ffmpeg first")
    jobs = [j for j in load() if not j.get("done")]
    pics, music = list(images.get(0, "end")), list(songs.get(0, "end"))
    if pics:
        if not music: return messagebox.showinfo("Songs", "Add at least one song")
        try:
            lo, hi, f, t = (int(v.get()) for v in (mn, mx, fps, threads))
            if not (0 < lo <= hi and f > 0 and t > 0): raise ValueError
        except ValueError:
            return messagebox.showerror("Settings", "Check the numbers")
        bag = []
        for p in pics:
            if not bag: bag = random.sample(music, len(music))
            name = os.path.splitext(os.path.basename(p))[0]
            jobs.append(dict(image=p, song=bag.pop(), seconds=random.randint(lo*60, hi*60), fps=f, threads=t,
                             out=os.path.join(OUT, f"{name}_{random.randrange(10**6)}.mp4")))
        images.delete(0, "end")
        save(jobs)
    if not jobs: return messagebox.showinfo("Images", "Add images first")
    paused = stopped = False
    worker = threading.Thread(target=work, args=(jobs,), daemon=True); worker.start()

def pause():
    global paused, status
    if not (worker and worker.is_alive()): return
    paused = not paused
    if proc and proc.poll() is None:
        p = psutil.Process(proc.pid)
        p.suspend() if paused else p.resume()
    status = "PAUSED, let the laptop cool. Press Pause again to continue." if paused else "Working..."

def stop():
    global stopped
    stopped = True
    if proc and proc.poll() is None: proc.kill()

def close():
    stop(); root.destroy()

os.makedirs(OUT, exist_ok=True)
root = TkinterDnD.Tk() if TkinterDnD else tk.Tk()
root.title("Ambience Video Engine 720p")
root.protocol("WM_DELETE_WINDOW", close)
def box(title, types):
    tk.Label(root, text=title).pack()
    lb = tk.Listbox(root, width=90, height=7); lb.pack(padx=10, fill="both", expand=True)
    row = tk.Frame(root); row.pack()
    tk.Button(row, text="Add files", command=lambda: add(filedialog.askopenfilenames(
        filetypes=[(title, " ".join("*" + e for e in types))]))).pack(side="left")
    tk.Button(row, text="Clear", command=lambda: lb.delete(0, "end")).pack(side="left")
    if TkinterDnD:
        lb.drop_target_register(DND_FILES)
        lb.dnd_bind("<<Drop>>", lambda e: add(root.tk.splitlist(e.data)))
    return lb
images, songs = box("Images", IMG), box("Songs", AUD)
row = tk.Frame(root); row.pack(pady=8)
def field(label, value):
    tk.Label(row, text=label).pack(side="left")
    v = tk.StringVar(value=value)
    tk.Entry(row, textvariable=v, width=5).pack(side="left", padx=(2, 10))
    return v
mn, mx, fps, threads = field("Min minutes", "60"), field("Max minutes", "170"), field("FPS", "2"), field("CPU threads", "2")
row2 = tk.Frame(root); row2.pack()
for text, cmd in (("Start / Resume", start), ("Pause / Continue", pause), ("Stop", stop)):
    tk.Button(row2, text=text, command=cmd, width=18).pack(side="left", padx=4)
label = tk.Label(root); label.pack(pady=8)
def tick():
    label.config(text=status); root.after(500, tick)
tick()
root.mainloop()
