"""Kulak: üretilen kaydı dinler, söylenen kelimeleri yazıya döker ve şarkı sözleriyle karşılaştırır.

Vokal önce müzikten ayrılır (Demucs), sonra Whisper Türkçe olarak yazıya döker. Whisper'a sözler VERİLMEZ,
yoksa yutulan kelimeyi de duymuş gibi yazar. Puan = sözlerin anlaşılan kısmı (0-1). Şarkıda Whisper da yanılır;
bu yüzden puan mutlak not değil, aynı şarkının kayıtlarını birbiriyle kıyaslamak içindir.
"""
from __future__ import annotations

import logging
import os
import re
import time
from difflib import SequenceMatcher
from pathlib import Path

from . import checks

log = logging.getLogger(__name__)
_whisper = _demucs = None
HEARD = 0.6  # iki kelime bu kadar benziyorsa "duyuldu" sayılır


def norm(text: str) -> list[str]:
    text = text.replace("I", "ı").replace("İ", "i").lower()
    text = text.translate(str.maketrans("âîû", "aiu"))
    return re.findall(r"[a-zçğıöşü0-9]+", re.sub(r"['’]", "", text))


def _sim(a: str, b: str) -> float:
    return 1.0 if a == b else SequenceMatcher(None, a, b, autojunk=False).ratio()


def _match(ref: list[tuple[str, int]], heard: str) -> list[float]:
    """Söz kelimelerini duyulanlarla sırayı bozmadan eşler; her kelimenin benzerliğini döndürür."""
    hyp = norm(heard)
    n, m = len(ref), len(hyp)
    sims = [[_sim(w, h) for h in hyp] for w, _ in ref]
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            s = sims[i - 1][j - 1]
            best[i][j] = max(best[i - 1][j], best[i][j - 1], best[i - 1][j - 1] + (s if s >= HEARD else 0))
    got = [0.0] * n
    i, j = n, m
    while i and j:
        if best[i][j] == best[i - 1][j]:
            i -= 1
        elif best[i][j] == best[i][j - 1]:
            j -= 1
        else:
            got[i - 1] = sims[i - 1][j - 1]
            i, j = i - 1, j - 1
    return got


def align(lyrics: str, *heard: str) -> dict:
    """Birden çok dinleme verilirse bir kelimeyi herhangi biri duyduysa duyulmuş sayar."""
    lines = checks.lyric_lines(lyrics)
    ref = [(w, i) for i, ln in enumerate(lines) for w in norm(ln)]
    n = len(ref)
    if not n:
        return {"score": 0.0, "missed": [], "lines": []}
    got = [max(col) for col in zip(*(_match(ref, h) for h in heard))]
    per = []
    for k, ln in enumerate(lines):
        idx = [x for x, (_, li) in enumerate(ref) if li == k]
        if idx:
            per.append({"line": ln, "score": round(sum(got[x] for x in idx) / len(idx), 2),
                        "missed": [ref[x][0] for x in idx if got[x] < HEARD]})
    return {"score": round(sum(got) / n, 3), "missed": [ref[x][0] for x in range(n) if got[x] < HEARD], "lines": per}


def _ears(wav: Path) -> list:
    """Dinlenecek sesler (16 kHz mono): ayrılmış vokal ve şarkının tamamı. Biri yanılırsa öteki yakalasın."""
    global _demucs
    import numpy as np
    import soundfile as sf
    import torch
    import torchaudio.functional as AF
    torch.set_num_threads(max(1, (os.cpu_count() or 4) - 1))

    data, sr = sf.read(str(wav), dtype="float32", always_2d=True)
    x = torch.from_numpy(np.ascontiguousarray(data.T))
    if x.shape[0] == 1:
        x = x.repeat(2, 1)
    ears = [AF.resample(x.mean(0), sr, 16000).numpy()]
    try:
        from demucs.apply import apply_model
        from demucs.pretrained import get_model
        if _demucs is None:
            _demucs = get_model("htdemucs").eval()
        y = AF.resample(x[:2], sr, _demucs.samplerate)
        ref = y.mean(0)
        mean, std = ref.mean(), ref.std() + 1e-8
        with torch.no_grad():
            out = apply_model(_demucs, ((y - mean) / std)[None], device="cpu", split=True, overlap=0.1, progress=False)[0]
        ears.append(AF.resample((out[_demucs.sources.index("vocals")] * std + mean).mean(0), _demucs.samplerate, 16000).numpy())
    except Exception as e:
        log.warning("Vokal ayrılamadı, yalnızca karışık ses dinleniyor: %s", e)
    return ears


def transcribe(wav: Path) -> list[str]:
    global _whisper
    from faster_whisper import WhisperModel
    if _whisper is None:
        _whisper = WhisperModel(os.environ.get("MUSICAI_WHISPER", "large-v3"), device="cpu", compute_type="int8",
                                cpu_threads=max(1, (os.cpu_count() or 4) - 1))
    out = []
    for audio in _ears(wav):
        segs, _ = _whisper.transcribe(audio, language="tr", beam_size=5, condition_on_previous_text=False,
                                      vad_filter=False, no_speech_threshold=0.8)
        # "Altyazı M.K.": Whisper'ın bir şey duyamayınca uydurduğu kalıp
        out.append(" ".join(s.text.strip() for s in segs if "altyazı" not in s.text.lower()))
    return out


def score(wav: Path, lyrics: str) -> dict:
    t0 = time.time()
    heard = transcribe(wav)
    res = align(lyrics, *heard) | {"heard": heard}
    log.info("Kulak: anlaşılırlık %%%d, duyulmayan %d kelime (%.0f sn)", res["score"] * 100, len(res["missed"]), time.time() - t0)
    return res
