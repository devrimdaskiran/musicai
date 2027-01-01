"""Günlük üretim: tarz -> sözler (kural denetimli) -> şarkı (ACE-Step) -> kapak -> videolar -> Telegram onayı.

Kullanım:
  python -m musicai.main --stage write    # 1. iş: sözler -> out/song.json
  python -m musicai.take record sft-1     # 2. iş (3 makinede aynı anda): kayıt + dinleme
  python -m musicai.main --stage finish   # 3. iş: en temiz kayıt -> kapak, video, Telegram
  python -m musicai.main --song paket.json --fake-audio --dry   # yerel deneme (model ve Telegram yok)
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from . import catchup, checks, cover, panel, publish, state, telegram, trends, video, writer

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out"
BUNDLE = OUT / "song.json"  # söz işinden kayıt ve bitirme işlerine geçen paket
log = logging.getLogger("musicai")


def slug(s: str) -> str:
    tr = str.maketrans("çğıöşüÇĞİÖŞÜâîû", "cgiosuCGIOSUaiu")
    return re.sub(r"[^a-z0-9]+", "-", s.translate(tr).lower()).strip("-")[:40]


def package_text(song: dict) -> str:
    """Bizim standart 5 bölümlük çıktı formatımız (Telegram'a dosya olarak da gider)."""
    return f"""🎵 {writer.full_title(song)}

1) KONSEPT VE TREND ANALİZİ
{song.get('concept', '')}

2) MÜZİK ÜRETİM PROMPTU (EN)
{song['caption']}
BPM: {song.get('bpm')} · Key: {song.get('keyscale', '')} · Vokal: {song.get('vocal')} · Süre: {song.get('duration')} sn

3) ŞARKI SÖZLERİ
{song['lyrics']}

4) KAPAK VE VİDEO BAŞLIĞI
{writer.full_title(song)}

5) YOUTUBE / TIKTOK / REELS AÇIKLAMA METNİ
{writer.description(song)}

— Hece dökümü —
{checks.syllable_report(song['lyrics'])}
"""


def ear_note(heard: dict | None) -> str:
    """Telegram'daki kayıt notu: anlaşılırlık ve kulağın şüphelendiği satırlar."""
    if not heard:
        return ""
    weak = sorted((x for x in heard["lines"] if x["score"] < 0.6), key=lambda x: x["score"])
    seen = list(dict.fromkeys(x["line"] for x in weak))[:4]
    note = f"\n👂 Otomatik dinleme: sözlerin %{heard['score'] * 100:.0f}'i anlaşıldı ({heard.get('takes', 1)} kaydın en iyisi)"
    return note + ("\nKulak ver:\n" + "\n".join(f"• {ln}" for ln in seen) if seen else "")


def fake_audio(path: Path, seconds: int) -> Path:
    """Model olmadan deneme: basit bir akor dizisi sentezler."""
    expr = "0.2*sin(2*PI*220*t)+0.15*sin(2*PI*277*t)*gt(mod(t\\,2)\\,1)+0.1*sin(2*PI*330*t)*(1+sin(t/4))"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"aevalsrc={expr}:s=44100:d={seconds}",
                    "-ac", "2", str(path)], check=True)
    return path


def run(args) -> dict:
    st = state.load()
    telegram.set_chat(st.get("chat_id"))
    if telegram.enabled() and not args.dry:
        try:
            st["chat_id"] = telegram.chat_id()
        except Exception as e:
            log.warning("%s", e)

    # 1) sözler
    bundle = json.loads(BUNDLE.read_text(encoding="utf-8")) if args.stage == "finish" else None
    old_key = bundle["old_key"] if bundle else args.resing
    old = (state.pending().get(old_key) or {}) if old_key else {}
    if bundle:
        song, sid = bundle["song"], bundle["sid"]
    elif old_key:  # aynı sözler, yeni kayıt
        if not old:
            raise RuntimeError("Yeniden söyletilecek şarkı artık karar beklemiyor.")
        song = state.song(old.get("song_id", old_key))
        song["duration"] = writer.fit_duration(song["lyrics"], song["bpm"])
    elif args.song:
        song = json.loads(Path(args.song).read_text(encoding="utf-8"))
        song.setdefault("style_label", "Test")
    else:
        song = writer.write_song(st, trends.fetch(), args.style or None)
    if not bundle:
        sid = f"{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M')}-{slug(song['title'])}"
    d = OUT / sid
    d.mkdir(parents=True, exist_ok=True)
    (d / "song.json").write_text(json.dumps(song, ensure_ascii=False, indent=1), encoding="utf-8")
    (d / "paket.txt").write_text(package_text(song), encoding="utf-8")
    log.info("Paket hazır: %s", writer.full_title(song))
    if args.stage == "write":  # kayıtlar ayrı makinelerde alınacak
        BUNDLE.write_text(json.dumps({"song": song, "sid": sid, "old_key": old_key,
                                      "song_id": old.get("song_id") or old_key or sid}, ensure_ascii=False), encoding="utf-8")
        telegram.send_text(("🎤 Aynı sözler yeniden söyletiliyor" if old_key else "🎼 Yeni şarkı yazıldı, söyletiliyor")
                           + f" (yaklaşık 1,5 saat; 3 kayıttan en temizi seçilecek):\n{writer.full_title(song)}")
        return {"dir": str(d), "song": song}

    if old_key and not old:
        log.info("Şarkı bu arada yayınlandı ya da atlandı; yeni kayda gerek kalmadı")
        telegram.send_text("🎤 Yeni kayıt hazırdı ama şarkı hakkında bu arada karar verdin, o yüzden göndermedim.")
        return {"dir": str(d), "song": song}

    # 2) müzik
    heard = None
    if args.fake_audio:
        wav = fake_audio(d / "song.wav", int(song.get("duration", 60)))
    else:
        from . import music
        wav, heard = music.pick_best(OUT / "takes")
    from .music import to_mp3
    mp3 = to_mp3(wav, d / f"{slug(song['title'])}.mp3")

    # 3) kapak ve videolar
    cv = cover.make_cover(song, d / "cover.jpg", cover.seed_for(song["title"]))
    art = cv.with_name("cover_art.jpg")
    full = video.full_video(mp3, cv, art, song, d / "full.mp4")
    short = video.short_video(mp3, cv, art, song, d / "short.mp4")
    log.info("Videolar hazır: %s, %s", full.name, short.name)
    if args.dry:
        return {"dir": str(d), "song": song}

    # 4) yayın öncesi: dosyaları Zernio deposuna koy (onay anında hızlı yükleme için)
    key = sid
    item = {"key": key, "title": writer.full_title(song), "description": writer.description(song),
            "short_description": writer.description(song, short=True), "tags": song.get("hashtags", []),
            "date": state.now(), "style": song["style_label"], "song_id": bundle["song_id"] if bundle else sid}
    if publish.enabled():
        try:
            item["full_url"] = publish.upload_file(full, "video/mp4")
            item["short_url"] = publish.upload_file(short, "video/mp4")
            item["thumb_url"] = publish.upload_file(cv, "image/jpeg")
        except Exception as e:
            log.error("Zernio deposuna yüklenemedi: %s", e)
            telegram.send_text(f"⚠️ Zernio deposuna yüklenemedi, otomatik yayın olmayacak: {e}")

    # 5) Telegram: kapak + tam şarkı + paket + butonlu Short önizleme
    auto = bool(item.get("full_url"))
    concept = song.get("concept", "")
    warn = ("⚠️ Kapak servisi yoğundu, yedek desen kullanıldı. Beğenmezsen ❌ deyip üretimi yeniden başlatabilirsin.\n\n"
            if song.get("cover_fallback") else "")
    if auto:  # önce kaydet: Telegram'a gönderim aksarsa bile şarkı kaybolmasın, yayınlanabilsin
        state.add_pending(key, item)

    def send(*a, **kw) -> dict:
        try:
            return telegram.send_file(*a, **kw)
        except Exception as e:  # tek dosya gitmedi diye 40 dakikalık üretim çöpe gitmesin
            log.error("Telegram'a gönderilemedi (%s): %s", a[0], e)
            return {}

    send("sendPhoto", "photo", cv, f"{warn}🎵 {item['title']}\n\n{concept}"[:1024], mime="image/jpeg")
    send("sendAudio", "audio", mp3, "🎧 Tam şarkı" + ear_note(heard), mime="audio/mpeg",
         extra={"title": song["title"], "performer": "MUSİCAİ"})
    send("sendDocument", "document", d / "paket.txt",
         "📋 5 bölümlük paket: sözler, açıklama, hashtag'ler (TikTok/Reels için kopyala)", mime="text/plain")
    if full.stat().st_size < 49 * 1024 * 1024:
        send("sendDocument", "document", full, "🖥️ Tam şarkı videosu (YouTube)", mime="video/mp4")
    cap = (f"📱 Short / TikTok / Reels kesiti\n{item['title']}\n\n"
           + ("Beğendiysen ✅ Yayınla'ya bir kez bas, birkaç saniye içinde \"Yükleniyor\" yazar.\n"
              "Kelime yuttuysa 🎤 /tekrar · Tepki gelmezse /yayinla"
              if auto else "Otomatik yükleme kapalı: videoları buradan indirip elle yükleyebilirsin."))
    sent = send("sendVideo", "video", short, cap, key=key if auto else None, mime="video/mp4",
                extra={"supports_streaming": "true", "width": 1080, "height": 1920})
    if auto and sent:
        item["message_id"] = sent.get("message_id")
        state.add_pending(key, item)
    elif auto:
        telegram.send_text(f"🎵 {item['title']} hazır ama önizleme gönderilemedi. Yayınlamak için /yayinla")

    # 6) hafıza
    if old_key:  # şarkı zaten kayıtlı
        telegram.send_text("🎤 Yeni kayıt geldi, öncekinin butonları da duruyor. Hangisini beğendiysen onun altındaki "
                           "✅'e bas; öteki kendiliğinden kapanır. (/yayinla en yenisini yükler)")
        return {"dir": str(d), "song": song}
    state.add_song(sid, {k: song.get(k) for k in ("title", "style_id", "style_label", "vocal", "lyrics", "caption",
                                                 "bpm", "keyscale", "concept", "hook", "story", "hashtags")}
                   | {"id": sid, "date": state.now(), "full_title": item["title"], "clarity": (heard or {}).get("score"), "model": (heard or {}).get("model")})
    st["recent_styles"] = (st.get("recent_styles", []) + [song["style_id"]])[-12:]
    st["last_vocal"] = song.get("vocal")
    state.pop_queue(song["style_id"])
    state.save(st)
    panel.plan()  # sıradaki tür şimdiden belli olsun (sabit mesajda yazıyor)
    return {"dir": str(d), "song": song}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--style", default=os.environ.get("MUSICAI_STYLE", ""))
    ap.add_argument("--song", default="", help="Hazır paket JSON'u (söz yazımını atlar)")
    ap.add_argument("--stage", choices=["write", "finish"], default=None,
                    help="write: yalnızca sözler · finish: out/takes içindeki kayıtlardan videoları yap ve gönder")
    ap.add_argument("--resing", default=os.environ.get("MUSICAI_RESING", ""), help="Bekleyen şarkıyı yeniden söylet (anahtar)")
    ap.add_argument("--fake-audio", action="store_true", help="Model yerine deneme sesi")
    ap.add_argument("--dry", action="store_true", help="Telegram/Zernio yok, hafızaya yazma")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    auto = os.environ.get("MUSICAI_AUTO") == "1"
    today = catchup.tr_now().strftime("%Y-%m-%d")
    if auto and a.stage != "finish":
        # Zamanlanmış/yedek tetik: gün başarıyla tamamlandıysa ya da 3 deneme dolduysa atla
        st = state.load()
        tries = st.get("auto_tries", {})
        if not catchup.due(st=st):
            log.info("Şu an (%s) üretim zamanı değil, bugünkü şarkı tamam ya da deneme hakkı doldu; atlandı", today)
            return
        st["auto_tries"] = {today: tries.get(today, 0) + 1}
        state.save(st)
    try:
        run(a)
        if a.stage == "write" and os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as f:
                f.write("go=1\n")
        if auto and a.stage != "write":
            st = state.load()
            st["last_auto_date"] = today
            state.save(st)
    except Exception as e:
        log.exception("Üretim başarısız")
        if not a.dry:
            telegram.send_text(f"⚠️ MUSİCAİ üretimi başarısız: {e}\n\nYeniden denemek için: "
                               + ("/tekrar" if a.resing else "/yenisarki"))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
