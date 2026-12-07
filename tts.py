"""edge-tts ile Türkçe seslendirme.

Her bölüm (kanca, maddeler, kapanış) ayrı seslendirilir; böylece her bölümün videoda
tam olarak ne zaman başladığını biliriz. Kelime zamanları altyazı için döner.
"""
from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import edge_tts

VOICE = "tr-TR-AhmetNeural"  # kadın sesi için: tr-TR-EmelNeural
RATE = "+8%"                 # kısa video için biraz hızlı
GAP = 0.35                   # bölümler arası sessizlik (sn)


async def _speak(text: str, out: Path) -> list[dict]:
    com = edge_tts.Communicate(text, VOICE, rate=RATE, boundary="WordBoundary")
    words = []
    with open(out, "wb") as f:
        async for chunk in com.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / 1e7
                words.append({"text": chunk["text"], "start": start, "end": start + chunk["duration"] / 1e7})
    return words


def duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    return float(out.strip())


def narrate(segments: list[str], workdir: Path) -> dict:
    """segments: sırayla okunacak metinler.
    Döner: {"audio": Path, "duration": float, "segments": [{"start","end","words":[...]}]}"""
    workdir.mkdir(parents=True, exist_ok=True)
    parts, info, t = [], [], 0.0
    for i, text in enumerate(segments):
        p = workdir / f"seg{i}.mp3"
        raw = workdir / f"seg{i}_raw.mp3"
        words = asyncio.run(_speak(text, raw))
        d = duration(raw)
        if words:  # edge-tts sonda ~1 sn sessizlik bırakıyor: son kelimeden 0.25 sn sonra kes
            d = min(d, words[-1]["end"] + 0.25)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(raw), "-t", f"{d:.3f}",
                        "-ar", "24000", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "64k", str(p)], check=True)
        d = duration(p)
        info.append({
            "start": t, "end": t + d,
            "words": [{**w, "start": w["start"] + t, "end": w["end"] + t} for w in words],
        })
        parts.append(p)
        t += d + GAP

    # bölümleri aralarına sessizlik koyarak birleştir
    silence = workdir / "gap.mp3"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                    "-t", str(GAP), "-c:a", "libmp3lame", "-b:a", "48k", str(silence)], check=True)
    lst = workdir / "list.txt"
    lines = []
    for i, p in enumerate(parts):
        lines.append(f"file '{p.resolve().as_posix()}'")
        if i < len(parts) - 1:
            lines.append(f"file '{silence.resolve().as_posix()}'")
    lst.write_text("\n".join(lines), encoding="utf-8")
    audio = workdir / "voice.mp3"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "128k", str(audio)], check=True)
    return {"audio": audio, "duration": duration(audio), "segments": info}
