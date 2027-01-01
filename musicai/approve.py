"""Onay: Telegram'daki "✅ Yayınla / ❌ Atla" butonlarını işler.

Karar bekleyen şarkı yoksa birkaç saniyede biter. Varsa sürekli dinler, basış saniyeler içinde işlenir.
Yayınla -> tam şarkı videosu (kapak görseliyle) + 40 sn'lik Short, YouTube'a aynı başlıkla yüklenir.
"""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timedelta, timezone

import requests

from . import panel, publish, state, telegram

log = logging.getLogger("musicai.approve")
LISTEN_MINUTES = 50  # bir iş en fazla bu kadar dinler, sonra nöbeti yenisine devreder
CHAT_MINUTES = 5     # komuttan sonra bu kadar daha dinle
LISTEN_HOURS = 48    # şarkı bu kadar süre karar beklerse sürekli dinleme biter (yazılı "yayınla" yine çalışır)


def handle(action: str, key: str, msg_id: int | None, cb_id: str | None) -> bool:
    item = state.pending().get(key)
    if not item:
        if cb_id:
            known = any(state.HISTORY.glob(f"*-{key}.json"))
            telegram.answer_callback(cb_id, "Bu şarkı zaten işlendi." if known
                                     else "Şarkının kaydı hazırlanıyor, 1-2 dk sonra tekrar bas.")
        return False
    msg_id = msg_id or item.get("message_id")
    if action == "skip":
        if cb_id:
            telegram.answer_callback(cb_id, "Atlandı")
        telegram.set_buttons(msg_id, "❌ Atlandı")
        state.remove_pending(key)
        state.add_history({"key": key, "title": item["title"], "status": "skipped", "date": state.now()})
        return True
    if action != "pub":
        return False
    if cb_id:
        telegram.answer_callback(cb_id, "Yükleniyor…")
    telegram.set_buttons(msg_id, "⏳ YouTube'a yükleniyor…")
    urls = {}
    try:
        if not item.get("full_done"):
            r = publish.post_youtube(item["full_url"], item["title"], item["description"], item["tags"],
                                     thumb_url=item.get("thumb_url"))
            urls["full"] = publish.post_url(r)
            item["full_done"] = True
            state.add_pending(key, item)  # Short başarısız olursa tam şarkı tekrar yüklenmesin
        r = publish.post_youtube(item["short_url"], item["title"], item["short_description"], item["tags"])
        urls["short"] = publish.post_url(r)
    except Exception as e:
        log.error("Yükleme başarısız: %s", e)
        telegram.set_buttons(msg_id, None, key=key)  # butonlar geri gelsin ki tekrar basılabilsin
        unsure = isinstance(e, (requests.exceptions.ConnectionError, requests.exceptions.Timeout))
        telegram.send_text(
            "⚠️ Yükleme sırasında bağlantı koptu, video yine de çıkmış olabilir. Önce kanala bak; "
            "yoksa ✅ Yayınla'ya tekrar bas." if unsure else
            f"⚠️ Yüklenemedi: {e}\n\nButonları geri koydum, tekrar ✅ Yayınla'ya basabilirsin.", msg_id)
        return False
    telegram.set_buttons(msg_id, "✅ YouTube'da yayında")
    telegram.send_text("✅ Yayında: " + item["title"] + "".join(f"\n{u}" for u in urls.values() if u), msg_id)
    state.remove_pending(key)
    for k, p in state.pending().items():  # aynı şarkının öteki kaydı da yayınlanmasın
        if p.get("song_id") and p["song_id"] == item.get("song_id"):
            telegram.set_buttons(p.get("message_id"), "Diğer kaydı yayınlandı")
            state.remove_pending(k)
            state.add_history({"key": k, "title": p["title"], "status": "other_take", "date": state.now()})
    state.add_history({"key": key, "title": item["title"], "status": "published", "urls": urls, "date": state.now()})
    return True


def _text_command(u: dict) -> str | None:
    """Tuş takımı, /komut ya da elle yazılan komut; yalnızca sahibinin sohbetinden (Telegram yazıyı 24 saat saklar)."""
    msg = u.get("message") or {}
    if str(msg.get("chat", {}).get("id")) != telegram.chat_id():
        return None
    return panel.parse(msg.get("text", ""))


def process(updates: list[dict]) -> int:
    done = 0
    for u in updates:
        cb = u.get("callback_query")
        if cb:
            data = cb.get("data", "")
            if ":" not in data:
                telegram.answer_callback(cb["id"], "👍")
                continue
            action, key = data.split(":", 1)
            log.info("Buton: %s", data)
            done += handle(action, key, cb.get("message", {}).get("message_id"), cb["id"])
            continue
        action = _text_command(u)
        if action:
            pend = sorted(state.pending())
            log.info("Yazılı komut: %s", action)
            if action not in ("pub", "skip"):
                done += panel.run(action)
                continue
            if pend:
                if handle(action, pend[-1], None, None):
                    done += 1
                    if action == "skip":
                        telegram.send_text("❌ Atlandı, yayınlanmayacak.")
            else:
                telegram.send_text("Bekleyen şarkı yok 👍")
    return done


def _fresh_pending() -> bool:
    """Son LISTEN_HOURS içinde gelmiş, karar bekleyen şarkı var mı?"""
    limit = datetime.now(timezone.utc) - timedelta(hours=LISTEN_HOURS)
    for item in state.pending().values():
        try:
            if datetime.strptime(item["date"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc) > limit:
                return True
        except (KeyError, ValueError):
            continue
    return False


def _someone_waiting() -> bool:
    """Sırada bekleyen başka onay işi var mı? Varsa nöbeti ona devret (elle başlatılan iş beklemesin)."""
    repo, token, me = (os.environ.get(k, "") for k in ("GITHUB_REPOSITORY", "GH_TOKEN", "GITHUB_RUN_ID"))
    if not (repo and token):
        return False
    try:
        r = requests.get(f"https://api.github.com/repos/{repo}/actions/workflows/approve.yml/runs",
                         params={"per_page": 10}, headers={"Authorization": f"Bearer {token}"}, timeout=15)
        return any(str(x["id"]) != me and x["status"] in ("queued", "pending", "waiting", "requested")
                   for x in r.json().get("workflow_runs", []))
    except Exception as e:
        log.warning("Sıra kontrolü yapılamadı: %s", type(e).__name__)
        return False


def _output(name: str, value: str) -> None:
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"{name}={value}\n")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    telegram.set_chat(state.load().get("chat_id"))
    manual = os.environ.get("MUSICAI_PUBLISH", "").strip()
    if manual:  # GitHub'dan elle: "son" = en yeni bekleyen şarkı, ya da şarkı anahtarı
        pend = state.pending()
        key = sorted(pend)[-1] if manual == "son" and pend else manual
        log.info("Elle yayın: %s -> %s", key, "tamam" if handle("pub", key, None, None) else "olmadı")
    if not telegram.enabled():
        log.info("Telegram kapalı")
        return
    info = telegram.webhook_info()
    log.info("Telegram: bekleyen güncelleme=%s, webhook=%s, son hata=%s", info.get("pending_update_count"),
             "VAR" if info.get("url") else "yok", info.get("last_error_message"))
    if info.get("url"):
        log.error("Bu bota bir webhook bağlı; getUpdates çalışmaz. Webhook başka bir sisteme ait olabilir.")

    # Telegram bir buton basışını yalnızca 150 sn saklar. Karar bekleyen şarkı varken bu yüzden sürekli dinlenir.
    end = time.monotonic() + LISTEN_MINUTES * 60
    offset, done, first = state.tg().get("offset"), 0, True
    chat_until = 0.0  # son komuttan sonra kısa süre daha dinle: arka arkaya basınca cevap hemen gelsin
    panel.refresh()
    while True:
        listening = _fresh_pending() or time.monotonic() < chat_until
        try:
            updates = telegram.get_updates(offset, wait=25 if listening and not first else 0)
            if first and not updates and offset and info.get("pending_update_count"):
                log.warning("Kayıtlı offset bekleyen güncellemeleri gizliyor; offset sıfırlanıyor")
                updates = telegram.get_updates(None)
        except ConnectionError as e:  # Telegram'a ulaşılamıyor: iş çökmesin, sonraki tur tekrar bakar
            log.warning("%s", e)
            updates = []
        if updates:
            offset = updates[-1]["update_id"] + 1
            st = state.tg()
            st["offset"] = offset
            state.save_tg(st)
            if process(updates):
                done += 1
                chat_until = time.monotonic() + CHAT_MINUTES * 60
            panel.refresh()
        if first:
            log.info("Gelen güncelleme: %d%s", len(updates), " · şarkı bekliyor, dinleniyor" if _fresh_pending() else "")
        first = False
        if not _fresh_pending() and time.monotonic() >= chat_until:
            break
        if _someone_waiting():
            log.info("Sırada başka onay işi var, nöbet devrediliyor")
            break
        if time.monotonic() > end:
            if _fresh_pending():
                _output("devam", "1")
            log.info("Süre doldu, dinleme yeni işle sürecek")
            break
    log.info("%d basış/komut işlendi", done)


if __name__ == "__main__":
    main()
