"""Ses deneyi: eski bir şarkının sözlerini verilen ayarlarla yeniden söyletir ve anlaşılırlığını ölçer. Yayınlamaz."""
import json
import logging
import os
import time
from pathlib import Path

from . import listen, music, state, writer


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    name, tag, seed = os.environ["LAB_SONG"], os.environ["LAB_TAG"], int(os.environ["LAB_SEED"])
    song = json.loads(next(state.SONGS.glob(f"*{name}.json")).read_text(encoding="utf-8"))
    song["duration"] = writer.fit_duration(song["lyrics"], song["bpm"])
    d = Path("out/lab")
    t0 = time.time()
    wav = music.generate(song, d, seed=seed)
    gen = time.time() - t0
    t0 = time.time()
    res = listen.score(wav, song["lyrics"])
    out = d / f"{name}_{tag}_{seed}"
    music.to_mp3(wav, out.with_suffix(".mp3"))
    wav.unlink()
    out.with_suffix(".json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"LAB {name} {tag} seed={seed} puan={res['score']} yutulan={len(res['missed'])} uretim={gen:.0f} dinleme={time.time()-t0:.0f}")
    print("LABMISS", res["missed"])
    print("LABHEARD", res["heard"])


if __name__ == "__main__":
    main()
