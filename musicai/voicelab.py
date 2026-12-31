"""Ses deneyi: eski bir şarkının sözlerini verilen ayarlarla yeniden söyletir ve anlaşılırlığını ölçer. Yayınlamaz."""
import json
import logging
import os
import time
from pathlib import Path

from . import checks, music, state, telegram, writer


def relisten() -> None:
    """Eski deney kayıtlarını (artifacts) yeniden dinler: tam şarkı, ayrılmış vokal ve ikisi birlikte."""
    from . import listen
    for mp3 in sorted(Path(os.environ["LAB_RELISTEN"]).rglob("*.mp3")):
        name = mp3.stem.split("_")[0]
        lyrics = checks.clean_lyrics(json.loads(next(state.SONGS.glob(f"*{name}.json")).read_text(encoding="utf-8"))["lyrics"])
        t0 = time.time()
        h = listen.transcribe(mp3)
        print("LAB", mp3.stem, "tam/vokal", [listen.align(lyrics, x)["score"] for x in h], "birlikte", listen.align(lyrics, *h)["score"],
              f"{time.time() - t0:.0f} sn")
        print("LABMISS", listen.align(lyrics, *h)["missed"])


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if os.environ.get("LAB_RELISTEN"):
        return relisten()
    name, tag, seed = os.environ["LAB_SONG"], os.environ["LAB_TAG"], int(os.environ["LAB_SEED"])
    song = json.loads(next(state.SONGS.glob(f"*{name}.json")).read_text(encoding="utf-8"))
    song["lyrics"] = checks.clean_lyrics(song["lyrics"])
    song["seed"] = seed
    song["duration"] = writer.fit_duration(song["lyrics"], song["bpm"])
    d = Path("out/lab")
    if os.environ.get("LAB_BEST") == "1":  # gerçek üretim zinciri: birkaç kayıt, en temizi
        t0 = time.time()
        wav, res = music.best_take(song, d)
        print("LAB BEST", name, "puan", res and res["score"], "kayıt", res and res["takes"], "shift", res and res["shift"], f"{time.time() - t0:.0f} sn")
        music.to_mp3(wav, d / f"{name}_best_0.mp3")
        from .main import ear_note
        print("LAB NOT", ear_note(res).replace("\n", " / "))
        return
    t0 = time.time()
    wav = music._child("take", song, d)
    gen = time.time() - t0
    t0 = time.time()
    res = json.loads(music._child("listen", song, d, wav).read_text(encoding="utf-8"))
    out = d / f"{name}_{tag}_{seed}"
    music.to_mp3(wav, out.with_suffix(".mp3"))
    wav.unlink()
    out.with_suffix(".json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"LAB {name} {tag} seed={seed} puan={res['score']} yutulan={len(res['missed'])} uretim={gen:.0f} dinleme={time.time()-t0:.0f}")
    if os.environ.get("LAB_SEND") == "1" and telegram.enabled():
        telegram.set_chat(state.load().get("chat_id"))
        telegram.send_file("sendAudio", "audio", out.with_suffix(".mp3"), f"🧪 Ses denemesi {tag} (yayınlanmaz)\n{song['title']}",
                           mime="audio/mpeg", extra={"title": f"{song['title']} · {tag}", "performer": "MUSİCAİ deneme"})
    print("LABMISS", res["missed"])
    print("LABHEARD", res["heard"])


if __name__ == "__main__":
    main()
