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


def align(lyrics: str, heard: str) -> dict:
    """Söz kelimelerini duyulanlarla sırayı bozmadan eşler; her kelimenin en iyi benzerliğini döndürür."""
    lines = checks.lyric_lines(lyrics)
    ref = [(w, i) for i, ln in enumerate(lines) for w in norm(ln)]
    hyp = norm(heard)
    n, m = len(ref), len(hyp)
    if not n:
        return {"score": 0.0, "missed": [], "lines": []}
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
    per = []
    for k, ln in enumerate(lines):
        idx = [x for x, (_, li) in enumerate(ref) if li == k]
        if idx:
            per.append({"line": ln, "score": round(sum(got[x] for x in idx) / len(idx), 2),
                        "missed": [ref[x][0] for x in idx if got[x] < HEARD]})
    return {"score": round(sum(got) / n, 3), "missed": [ref[x][0] for x in range(n) if got[x] < HEARD], "lines": per}


def _vocals(wav: Path):
    """Vokali ayırır; 16 kHz mono dizi döndürür. Olmazsa karışık sesi verir."""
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
        x, sr = out[_demucs.sources.index("vocals")] * std + mean, _demucs.samplerate
    except Exception as e:
        log.warning("Vokal ayrılamadı, karışık ses dinleniyor: %s", e)
    return AF.resample(x.mean(0), sr, 16000).numpy()


def transcribe(wav: Path) -> str:
    global _whisper
    from faster_whisper import WhisperModel
    if _whisper is None:
        _whisper = WhisperModel(os.environ.get("MUSICAI_WHISPER", "large-v3"), device="cpu", compute_type="int8",
                                cpu_threads=max(1, (os.cpu_count() or 4) - 1))
    segs, _ = _whisper.transcribe(_vocals(wav), language="tr", beam_size=5, condition_on_previous_text=False,
                                  vad_filter=False, no_speech_threshold=0.8)
    return " ".join(s.text.strip() for s in segs)


def score(wav: Path, lyrics: str) -> dict:
    t0 = time.time()
    heard = transcribe(wav)
    res = align(lyrics, heard) | {"heard": heard}
    log.info("Kulak: anlaşılırlık %%%d, duyulmayan %d kelime (%.0f sn)", res["score"] * 100, len(res["missed"]), time.time() - t0)
    return res
