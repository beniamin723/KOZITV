"""New warm, dark ambience song every run. pip install numpy
python song_maker.py        -> 1 new song
python song_maker.py 5      -> 5 new songs"""
import os, sys, random, wave, shutil, subprocess
import numpy as np

SR, SEC, A4 = 44100, 256, 445          # tuning measured from your recording
N = SR * SEC
HOME = os.path.expanduser("~")
DESK = next((d for d in (os.path.join(HOME, "OneDrive", "Desktop"), os.path.join(HOME, "Desktop"))
             if os.path.isdir(d)), HOME)
OUT = os.path.join(DESK, "AmbienceSongs")
# loudness of each frequency band in your recording (dB)
BANDS = [(20,60,-20.2),(60,125,-6.4),(125,250,-3.5),(250,500,-5.1),(500,1000,-27.6),
         (1000,2000,-37.1),(2000,4000,-42.9),(4000,8000,-46.7),(8000,16000,-49.1)]
CHORDS = [(42,49,57,64,68),(45,52,57,61,68),(37,49,52,59,64),(40,47,56,59,61),(38,45,54,57,61)]

def hz(n): return A4 * 2 ** ((n - 69) / 12)

def add(mix, s, at, pan):
    i = (at + np.arange(len(s))) % N   # tails wrap round = seamless loop
    mix[i, 0] += s * (1 - pan)
    mix[i, 1] += s * pan

def tone(rng, note, sec, attack, decay=0.0):
    t = np.arange(int(SR * sec)) / SR
    s = sum(a * np.sin(2*np.pi*hz(note)*d*t + rng.uniform(0, 6.3))
            for d, a in ((.998, .5), (1.0, 1), (1.002, .5), (2.0, .08)))
    env = np.minimum(1, t/attack) * np.minimum(1, (sec - t)/min(attack*3, sec/2))
    return s * np.sin(env*np.pi/2)**2 * np.exp(-t*decay)

def make(seed):
    r, rng = random.Random(seed), np.random.default_rng(seed)
    mix = np.zeros((N, 2))
    chord = CHORDS[0]
    for k in range(16):                # one chord every 16 s, slowly overlapping
        for n in chord:
            add(mix, tone(rng, n, 24, 7) * .1, k*16*SR, r.uniform(.3, .7))
        t = k*16 + r.uniform(2, 5)     # few soft far-away notes
        while t < k*16 + 14:
            add(mix, tone(rng, r.choice(chord[2:]), 7, .4, .5) * .06, int(t*SR), r.uniform(.25, .75))
            t += r.uniform(3, 7)
        chord = r.choice([c for c in CHORDS if c != chord])
    f = np.fft.rfftfreq(N, 1/SR)
    for side in (0, 1):                # soft air noise
        spec = np.fft.rfft(rng.standard_normal(N)) / np.maximum(f, 60)
        air = np.fft.irfft(spec, N)
        mix[:, side] += air / air.std() * mix[:, side].std() * .12
    spec = np.fft.rfft(mix, axis=0)    # shape the tone to match your recording
    power = (np.abs(spec)**2).sum(1)
    total = sum(10**(db/10) for *_, db in BANDS)
    x, g = [], []
    for lo, hi, db in BANDS:
        have = power[(f >= lo) & (f < hi)].sum() / power.sum()
        x.append(np.log((lo*hi)**.5))
        g.append(np.clip(.5*np.log10(10**(db/10)/total / (have + 1e-12)), -3, 1.3))
    gain = 10**np.interp(np.log(f + 1), x, g)
    gain *= np.clip((f - 25)/25, 0, 1) * np.clip((16000 - f)/2000, 0, 1)
    mix = np.fft.irfft(spec * gain[:, None], N, axis=0)
    mix *= .05 / np.sqrt((mix**2).mean())      # same loudness as your recording
    return np.clip(mix, -.95, .95)

if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    for _ in range(int(sys.argv[1]) if len(sys.argv) > 1 else 1):
        seed = random.randrange(10**6)
        path = os.path.join(OUT, f"song_{seed}.wav")
        with wave.open(path, "wb") as w:
            w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR)
            w.writeframes((make(seed)*32767).astype("<i2").tobytes())
        if shutil.which("ffmpeg"):          # make a small MP3, then remove the big WAV
            mp3 = path[:-4] + ".mp3"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", path, "-b:a", "192k", mp3], check=True)
            os.remove(path)
            path = mp3
        print("Saved", path)
