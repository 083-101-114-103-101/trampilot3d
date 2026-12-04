"""Makes the game's sounds from scratch (no recordings, so no licences to clear) as WAV files in RawData/sounds.

    python Tools/build-sounds.py        (plain Python with numpy; then Tools/import-sounds.py in Unreal)

  tram_motor.wav     loop: whine of the traction motors and their inverters; the game raises its pitch with speed
  tram_roll.wav      loop: steel wheels rolling on grooved rail, with the odd rail joint
  tram_bell.wav      the warning bell, two strokes
  tram_brake.wav     air and brake pads when the tram comes to a stand
  door_chime.wav     the warning tone before the doors move
  door_move.wav      the door leaves sliding
  city.wav           loop: a city in the distance - traffic hum, a little wind
  rain_roof.wav      loop: rain drumming on the cab roof and running down the windscreen

The loops are built in the frequency domain, so their end runs into their start without a click.
"""
import os
import wave

import numpy as np

RATE = 44100
OUT_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "RawData", "sounds"))
rng = np.random.default_rng(17)


def save(name, samples, peak=0.85):
    samples = np.asarray(samples, dtype=np.float64)
    samples = samples / max(1e-9, np.abs(samples).max()) * peak
    with wave.open(os.path.join(OUT_DIR, name + ".wav"), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes((samples * 32767.0).astype("<i2").tobytes())
    print(f"build-sounds: {name}.wav  {len(samples) / RATE:.1f} s")


def looped_noise(seconds, shape):
    """Noise that repeats without a seam; shape(frequencies in Hz) gives the level of each frequency."""
    count = int(seconds * RATE)
    frequencies = np.fft.rfftfreq(count, 1.0 / RATE)
    spectrum = shape(frequencies) * np.exp(1j * rng.uniform(0.0, 2.0 * np.pi, len(frequencies)))
    spectrum[0] = 0.0
    return np.fft.irfft(spectrum, count)


def band(frequencies, centre, width):
    return np.exp(-0.5 * ((frequencies - centre) / width) ** 2)


def time(seconds):
    return np.arange(int(seconds * RATE)) / RATE


def motor():
    seconds = 3.0
    t = time(seconds)
    out = np.zeros_like(t)
    # gear whine and its harmonics; every frequency fits the loop a whole number of times
    for frequency, level in ((180.0, 1.0), (360.0, 0.55), (540.0, 0.30), (723.0, 0.22), (1080.0, 0.10)):
        frequency = round(frequency * seconds) / seconds
        wobble = 1.0 + 0.12 * np.sin(2 * np.pi * t * round(5 * seconds) / seconds + frequency)
        out += level * wobble * np.sin(2 * np.pi * frequency * t + rng.uniform(0, 6.28))
    # the inverter's fine buzz
    out += 0.9 * looped_noise(seconds, lambda f: band(f, 2400.0, 500.0) * 0.5 + band(f, 90.0, 40.0)) / 0.02 * 0.004
    save("tram_motor", out, 0.6)


def roll():
    seconds = 6.0
    rumble = looped_noise(seconds, lambda f: 1.0 / (1.0 + (f / 110.0) ** 2) + 0.25 * band(f, 900.0, 600.0) + 0.08 * band(f, 3500.0, 1500.0))
    rumble /= np.abs(rumble).max()
    t = time(seconds)
    out = rumble * (1.0 + 0.25 * np.sin(2 * np.pi * t * 2.0 / seconds * 3))
    # rail joints: a double knock now and then
    for start in (0.9, 2.6, 4.7):
        for offset in (0.0, 0.11):
            knock_t = t - start - offset
            knock = np.where(knock_t >= 0.0, np.exp(-knock_t * 38.0) * np.sin(2 * np.pi * 95.0 * knock_t), 0.0)
            out += 0.8 * knock
    save("tram_roll", out, 0.7)


def squeal():
    """Flange squeal in tight curves: a few high, drifting tones, a loop of 4 s."""
    seconds = 4.0
    t = time(seconds)
    out = np.zeros_like(t)
    for frequency, level in ((2730.0, 1.0), (3410.0, 0.55), (5460.0, 0.25)):
        frequency = round(frequency * seconds) / seconds
        drift = 2 * np.pi * 18.0 * np.sin(2 * np.pi * t * round(0.75 * seconds) / seconds) / (2 * np.pi * 0.75)
        swell = 0.6 + 0.4 * np.sin(2 * np.pi * t * round(1.5 * seconds) / seconds + frequency) ** 2
        out += level * swell * np.sin(2 * np.pi * frequency * t + drift)
    out += 0.15 * looped_noise(seconds, lambda f: band(f, 3000.0, 700.0)) / 0.01 * 0.01
    save("tram_squeal", out, 0.5)


def bell():
    stroke_t = time(1.4)
    stroke = np.zeros_like(stroke_t)
    # partials of a small brass gong
    for ratio, level, decay in ((1.0, 1.0, 4.0), (2.76, 0.6, 6.0), (5.4, 0.35, 9.0), (8.93, 0.2, 14.0), (13.3, 0.1, 20.0)):
        stroke += level * np.exp(-stroke_t * decay) * np.sin(2 * np.pi * 640.0 * ratio * stroke_t)
    stroke *= np.minimum(1.0, stroke_t / 0.002)
    out = np.zeros(int(1.9 * RATE))
    for start in (0.0, 0.42):
        first = int(start * RATE)
        out[first:first + len(stroke)] += stroke[:len(out) - first]
    save("tram_bell", out)


def brake():
    t = time(1.6)
    hiss = rng.normal(size=len(t))
    spectrum = np.fft.rfft(hiss)
    frequencies = np.fft.rfftfreq(len(t), 1.0 / RATE)
    hiss = np.fft.irfft(spectrum * (band(frequencies, 5200.0, 2600.0) + 0.2), len(t))
    out = hiss / np.abs(hiss).max() * np.minimum(1.0, t / 0.05) * np.exp(-t * 2.6)
    save("tram_brake", out, 0.5)


def door_chime():
    out = np.zeros(int(1.5 * RATE))
    for index in range(4):
        t = time(0.16)
        beep = np.sin(2 * np.pi * 1870.0 * t) * np.minimum(1.0, t / 0.005) * np.minimum(1.0, (0.16 - t) / 0.01)
        first = int(index * 0.32 * RATE)
        out[first:first + len(beep)] += beep
    save("door_chime", out, 0.45)


def door_move():
    t = time(2.2)
    noise = rng.normal(size=len(t))
    frequencies = np.fft.rfftfreq(len(t), 1.0 / RATE)
    slide = np.fft.irfft(np.fft.rfft(noise) * (band(frequencies, 700.0, 500.0) + 0.1 * band(frequencies, 3000.0, 1500.0)), len(t))
    slide = slide / np.abs(slide).max() * np.minimum(1.0, t / 0.15) * np.minimum(1.0, (2.2 - t) / 0.2)
    motor_hum = 0.35 * np.sin(2 * np.pi * (140.0 + 30.0 * np.minimum(1.0, t / 0.3)) * t) * np.minimum(1.0, (2.2 - t) / 0.2)
    thud_t = t - 2.0
    thud = np.where(thud_t >= 0.0, np.exp(-thud_t * 30.0) * np.sin(2 * np.pi * 70.0 * thud_t), 0.0)
    save("door_move", 0.6 * slide + motor_hum + 1.2 * thud, 0.55)


def city():
    seconds = 12.0
    hum = looped_noise(seconds, lambda f: 1.0 / (1.0 + (f / 160.0) ** 2.2) + 0.03 * band(f, 1500.0, 1200.0))
    hum /= np.abs(hum).max()
    t = time(seconds)
    swell = 1.0 + 0.3 * np.sin(2 * np.pi * t / seconds) + 0.2 * np.sin(2 * np.pi * t * 3 / seconds + 1.0)
    wind = looped_noise(seconds, lambda f: band(f, 500.0, 350.0))
    wind = wind / np.abs(wind).max() * (0.5 + 0.5 * np.sin(2 * np.pi * t * 2 / seconds + 2.0)) * 0.25
    save("city", hum * swell + wind, 0.5)


def rain():
    """Rain heard from the cab: a soft hiss of drops on the roof and glass, with single heavier drops ticking."""
    seconds = 8.0
    hiss = looped_noise(seconds, lambda f: band(f, 2500.0, 1800.0) + 0.5 * band(f, 6000.0, 2500.0) + 0.3 / (1.0 + (f / 300.0) ** 2))
    hiss /= np.abs(hiss).max()
    t = time(seconds)
    out = hiss * (0.8 + 0.2 * np.sin(2 * np.pi * t * 3 / seconds))
    for start in rng.uniform(0.0, seconds - 0.05, 260):
        tick_t = t - start
        pitch = rng.uniform(1800.0, 4200.0)
        out += np.where((tick_t >= 0.0) & (tick_t < 0.03), np.exp(-tick_t * 260.0) * np.sin(2 * np.pi * pitch * tick_t), 0.0) * rng.uniform(0.3, 1.0)
    save("rain_roof", out, 0.5)


def traffic():
    """Cars going by: tyres on asphalt, a broad rush with a low engine hum; the game raises it with the cars
    near the tram, and the wet-road hiss comes from pitching it up."""
    seconds = 6.0
    rush = looped_noise(seconds, lambda f: band(f, 700.0, 500.0) + 0.6 * band(f, 2200.0, 1200.0) + 0.5 / (1.0 + (f / 120.0) ** 2))
    rush /= np.abs(rush).max()
    t = time(seconds)
    out = rush * (0.85 + 0.15 * np.sin(2 * np.pi * t * 2 / seconds))
    save("traffic", out, 0.55)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    motor()
    roll()
    squeal()
    bell()
    brake()
    door_chime()
    door_move()
    city()
    rain()
    traffic()


if __name__ == "__main__":
    main()
