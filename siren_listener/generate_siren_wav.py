"""Generate realistic emergency/police siren WAV files (pure stdlib)."""

import argparse
import math
from pathlib import Path
import struct
import wave


def _police_yelp_freq(t: float, cycle_seconds: float) -> float:
    """Fast, urgent police cruiser 'wee-woo' yelp sweep (720 Hz <-> 1620 Hz)."""
    u = (t % cycle_seconds) / cycle_seconds
    # Asymmetric rise (0..0.42) and fall (0.42..1.0) like a Whelen/Federal Signal siren
    if u < 0.42:
        lfo = 0.5 * (1.0 - math.cos(math.pi * (u / 0.42)))
    else:
        lfo = 0.5 * (1.0 + math.cos(math.pi * ((u - 0.42) / 0.58)))
    return 720.0 + (1620.0 - 720.0) * lfo


def _police_hilo_freq(t: float, cycle_seconds: float) -> float:
    """Classic two-tone European/UK police 'nee-naw' (980 Hz / 735 Hz) with smooth 25 ms glides."""
    half = cycle_seconds * 0.5
    u = t % cycle_seconds
    glide = 0.025
    f_hi, f_lo = 980.0, 735.0
    if u < half - glide:
        return f_hi
    if u < half:
        k = (u - (half - glide)) / glide
        return f_hi + (f_lo - f_hi) * k
    if u < cycle_seconds - glide:
        return f_lo
    k = (u - (cycle_seconds - glide)) / glide
    return f_lo + (f_hi - f_lo) * k


def generate_siren_wav(
    output_path: Path,
    style: str = "police-yelp",
    cycles: int = 4,
    cycle_seconds: float = 0.68,
) -> Path:
    """
    Synthesize a piercing police siren WAV (44.1 kHz, 16-bit mono).
    Uses continuous phase accumulation and megaphone-style harmonic saturation
    so SND_LOOP / SoundPlayer.PlayLooping() loops seamlessly without clicks.
    """
    sample_rate = 44100
    if style == "police-hilo" and cycle_seconds == 0.68:
        cycle_seconds = 0.80
    total_seconds = cycles * cycle_seconds
    total_samples = int(sample_rate * total_seconds)

    amplitude = 29500
    phase = 0.0
    frames = bytearray()
    fade_samples = int(0.005 * sample_rate)

    for i in range(total_samples):
        t = i / sample_rate
        if style == "police-hilo":
            freq = _police_hilo_freq(t, cycle_seconds)
        else:
            freq = _police_yelp_freq(t, cycle_seconds)

        phase += 2.0 * math.pi * freq / sample_rate

        # Brassy police horn/speaker harmonics + soft saturation
        raw = (
            0.60 * math.sin(phase)
            + 0.28 * math.sin(2.0 * phase)
            + 0.22 * math.sin(3.0 * phase)
            + 0.12 * math.sin(4.0 * phase)
            + 0.08 * math.sin(5.0 * phase)
        )
        shaped = math.tanh(1.55 * raw) / math.tanh(1.55)

        env = 1.0
        if i < fade_samples:
            env = i / fade_samples
        elif i >= total_samples - fade_samples:
            env = (total_samples - 1 - i) / fade_samples

        sample_val = max(-32767, min(32767, int(amplitude * env * shaped)))
        frames.extend(struct.pack("<h", sample_val))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))

    return output_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate police siren WAV")
    parser.add_argument(
        "--style",
        choices=["police-yelp", "police-hilo"],
        default="police-yelp",
        help="Siren style: police-yelp (fast cruiser wee-woo) or police-hilo (two-tone nee-naw)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parent / "siren.wav",
        help="Output WAV path",
    )
    args = parser.parse_args()

    out = generate_siren_wav(args.output, style=args.style)
    print(f"Generated {out} [{args.style}] ({out.stat().st_size:,} bytes)")
