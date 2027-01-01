"""Telegram paneli: sohbete sabitlenen mesaj, alttaki kalıcı tuş takımı ve komutlar.

Tuşlar ve /komutlar düz YAZI gönderir. Telegram yazıyı 24 saat saklar (buton basışını yalnızca 150 sn);
bu yüzden dinleyici o an çalışmıyor olsa bile hiçbir basış kaybolmaz.
Sabit mesaj, içeriği değiştikçe (sıradaki tür, bekleyen şarkı) yerinde güncellenir.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta

from . import catchup, github, state, telegram, writer

log = logging.getLogger("musicai.panel")
VERSION = 1  # tuşlar ya da menü değişince artır: panel yeniden kurulur
DAYS = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
MONTHS = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
STUCK_MINUTES = 260  # söz + kayıt + bitirme işlerinin sınırları toplamı

KEYBOARD = [["✅ Yayınla", "❌ Atla"], ["🎤 Tekrar söylet", "🎵 Yeni şarkı"], ["🎸 Türü değiştir", "📊 Durum"],
            ["🛠️ Sistemi düzelt"]]
MENU = [("yayinla", "Bekleyen şarkıyı YouTube'a yükle"), ("atla", "Bekleyen şarkıyı yayınlama"),
        ("tekrar", "Aynı sözleri yeniden söylet"), ("yenisarki", "Şimdi yeni şarkı üret"),
        ("tur", "Sıradaki şarkının türünü seç"), ("durum", "Sistem ne yapıyor?"),
        ("onar", "Acil: kontrol et ve düzelt")]
WORDS = {"yayinla": "pub", "atla": "skip", "tekrar": "resing", "tekrarsoylet": "resing", "yenisarki": "new",
         "tur": "styles", "turudegistir": "styles", "durum": "status", "onar": "fix", "sistemiduzelt": "fix",
         "start": "panel", "panel": "panel", "yardim": "panel"}
FOLD = str.maketrans("çğıöşüâîû", "cgiosuaiu")


def parse(text: str) -> str | None:
    """Mesajı komuta çevirir: "✅ Yayınla", "/yayinla", "yayınla" -> pub · "/t_drift_phonk" -> style:drift-phonk"""
    t = text.replace("I", "ı").replace("İ", "i").lower().strip().translate(FOLD).split("@")[0]
    m = re.fullmatch(r"/t_([a-z0-9_]+)", t)
    if m:
        sid = m.group(1).replace("_", "-")
        return f"style:{sid}" if any(s["id"] == sid for s in writer.STYLES) else None
    return WORDS.get(re.sub(r"[^a-z0-9]", "", t))


# ---------------------------------------------------------------- sabit mesaj
def next_slot(now: datetime | None = None) -> datetime:
    """Sıradaki otomatik üretim günü (TR). Bugünün şarkısı çıktıysa bir sonraki gün."""
    now = now or catchup.tr_now()
    d = now
    while d.weekday() not in catchup.PRODUCE_DAYS or (d.date() == now.date() and catchup.last_song_day() == now.strftime("%Y-%m-%d")):
        d += timedelta(days=1)
    return d


def _date(d: datetime) -> str:
    return f"{d.day} {MONTHS[d.month - 1]} {DAYS[d.weekday()]}"


def _style(sid: str) -> dict:
    return next((s for s in writer.STYLES if s["id"] == sid), {"id": sid, "label": sid})


def plan() -> str:
    """Sıradaki tür her zaman belli olsun: kuyruk boşsa şimdiden seçip kuyruğa koyar."""
    q = [s for s in state.queue() if any(x["id"] == s for x in writer.STYLES)]
    if not q:
        q = [writer.pick_style(state.load())["id"]]
        state.set_queue(q)
    return q[0]


def text() -> str:
    nxt = _style(plan())
    pend = state.pending()
    wait = f"🔔 Kararını bekleyen: {pend[sorted(pend)[-1]]['title']}\n" if pend else "👌 Kararını bekleyen şarkı yok\n"
    return f"""📌 MUSİCAİ PANELİ

🎶 Sıradaki şarkı: {nxt['label']}
📅 {_date(next_slot())}, 16:00'da başlar, akşam üstü gelir
{wait}
Dokunman yeterli, yazmana gerek yok:
/yayinla · YouTube'a yükle
/atla · yayınlama
/tekrar · kelime yuttuysa yeniden söylet
/yenisarki · beklemeden yeni şarkı üret
/tur · sıradaki türü sen seç

🆘 Olağanüstü durum
/durum · sistem ne yapıyor?
/onar · takıldıysa kontrol et ve düzelt

⏱️ Karar bekleyen şarkı varken cevap saniyeler içinde gelir. Diğer zamanlarda 15 dakikayı bulabilir; basışın kaybolmaz, bir kez bas."""


def refresh(force: bool = False) -> None:
    """Sabit mesajı günceller; yoksa kurar. Hata olursa yayın işini durdurmaz."""
    try:
        t = state.tg()
        body = text()
        if force or t.get("panel_version") != VERSION or not t.get("panel_id"):
            telegram.call("setMyCommands", commands=json.dumps([{"command": c, "description": d} for c, d in MENU]))
            telegram.call("sendMessage", chat_id=telegram.chat_id(),
                          text="👇 Tuşların hazır. Kapanırsa yazı kutusunun yanındaki kare simgeden açılır.",
                          reply_markup=json.dumps({"keyboard": [[{"text": b} for b in row] for row in KEYBOARD],
                                                   "resize_keyboard": True, "is_persistent": True}))
            old = t.get("panel_id")
            t["panel_id"] = telegram.call("sendMessage", chat_id=telegram.chat_id(), text=body)["message_id"]
            t["panel_version"], t["panel_text"] = VERSION, body
            state.save_tg(t)
            if old:
                _quiet("unpinChatMessage", message_id=old)
            _quiet("pinChatMessage", message_id=t["panel_id"], disable_notification="true")
        elif t.get("panel_text") != body:
            try:
                telegram.call("editMessageText", chat_id=telegram.chat_id(), message_id=t["panel_id"], text=body)
            except telegram.TelegramError as e:
                if "not modified" not in str(e):
                    log.warning("Panel düzenlenemedi, yeniden kurulacak: %s", e)
                    t.pop("panel_id")
                    state.save_tg(t)
                    return refresh()
            t["panel_text"] = body
            state.save_tg(t)
    except Exception as e:
        log.warning("Panel güncellenemedi: %s", e)


def _quiet(method: str, **kw) -> None:
    try:
        telegram.call(method, chat_id=telegram.chat_id(), **kw)
    except Exception as e:
        log.warning("%s: %s", method, e)


# ---------------------------------------------------------------- komutlar
def _produce(reply_ok: str, **inputs) -> None:
    busy = github.active("produce.yml")
    if busy or _produce.started:
        mins = f" ({github.age_minutes(busy[0]):.0f} dakikadır çalışıyor)" if busy else ""
        telegram.send_text(f"⏳ Zaten bir şarkı üretiliyor{mins}. Bitince buraya düşecek.")
        return
    github.start("produce.yml", **inputs)
    _produce.started = True
    telegram.send_text(reply_ok)


_produce.started = False


def _status() -> str:
    out = ["📊 DURUM"]
    busy = github.active("produce.yml")
    last = next((r for r in github.runs("produce.yml") if r["status"] == "completed"), None)
    if busy:
        out.append(f"🎼 Şu an şarkı üretiliyor ({github.age_minutes(busy[0]):.0f} dk oldu)")
    elif last and last["conclusion"] != "success":
        out.append("⚠️ Son üretim yarım kaldı. /onar yeniden dener.")
    else:
        out.append("✅ Üretim sorunsuz, şu an boşta")
    pend = state.pending()
    out += [f"🔔 Karar bekliyor: {p['title']}" for p in pend.values()] or ["👌 Karar bekleyen şarkı yok"]
    songs = [s for s in state.songs() if s.get("date")]
    if songs:
        out.append(f"💿 Son şarkı: {songs[-1]['title']}")
    out.append(f"🎶 Sıradaki: {_style(plan())['label']} · {_date(next_slot())}")
    if missed_song():
        out.append("⚠️ Son üretim gününün şarkısı çıkmamış. /onar başlatır.")
    return "\n".join(out)


def missed_song(now: datetime | None = None) -> bool:
    """Son üretim günü (Salı/Cuma 16:00) geçti ama o günden beri şarkı yok mu?"""
    now = now or catchup.tr_now()
    d = now
    while d.weekday() not in catchup.PRODUCE_DAYS or (d.date() == now.date() and now.hour < catchup.START_HOUR):
        d -= timedelta(days=1)
    return catchup.last_song_day() < d.strftime("%Y-%m-%d")


def _fix() -> str:
    out, bad = ["🛠️ KONTROL BİTTİ"], False
    busy = github.active("produce.yml")
    stuck = [r for r in busy if github.age_minutes(r) > STUCK_MINUTES]
    for r in stuck:
        github.cancel(r["id"])
        out.append("• Takılan üretimi durdurdum")
    if busy and not stuck:
        out.append(f"• Şarkı üretimi sürüyor ({github.age_minutes(busy[0]):.0f} dk), dokunmadım")
    elif missed_song() and not _produce.started:
        github.start("produce.yml")
        _produce.started = True
        out.append("• Eksik şarkıyı yeniden başlattım, yaklaşık 1,5 saate gelir")
    elif stuck:
        out.append("• Eksik şarkı yok, yeniden üretim gerekmedi")
    else:
        out.append("• Üretim tarafı sağlam")
    if telegram.webhook_info().get("url"):
        bad = True
        out.append("• ⚠️ Bota başka bir sistem bağlanmış, tuşlar bu yüzden aksayabilir. Bunu Claude'a yaz.")
    for key, p in state.pending().items():
        m = telegram.call("sendMessage", chat_id=telegram.chat_id(), text=f"🔔 Kararını bekliyor:\n{p['title']}",
                          reply_markup=telegram._buttons(key))
        p["message_id"] = m["message_id"]
        state.add_pending(key, p)
        out.append(f"• {p['title']} için butonları yeniden gönderdim")
    refresh(force=True)
    out.append("• Paneli ve tuşları yeniledim")
    out.append("" if bad else "\nHer şey yolunda 👍")
    return "\n".join(out).strip()


def _styles() -> str:
    names: dict[str, list[str]] = {}
    for s in writer.STYLES:
        names.setdefault(s["family"], []).append(f"/t_{s['id'].replace('-', '_')} · {s['label']}")
    return ("🎸 Sıradaki şarkı hangi tür olsun? Birine dokun:\n\n" + "\n\n".join("\n".join(v) for v in names.values())
            + f"\n\nŞu an sırada: {_style(plan())['label']}")


def run(cmd: str) -> bool:
    """Yayınla/Atla dışındaki komutlar."""
    try:
        if cmd == "panel":
            refresh(force=True)
        elif cmd == "status":
            telegram.send_text(_status())
        elif cmd == "fix":
            telegram.send_text(_fix())
        elif cmd == "new":
            _produce(f"🎵 Tamam, yeni şarkı başladı: {_style(plan())['label']}\nyaklaşık 1,5 saate buraya düşer.")
        elif cmd == "resing":
            pend = state.pending()
            if not pend:
                telegram.send_text("Kararını bekleyen şarkı yok, yeniden söyletecek bir şey bulamadım.")
                return False
            key = sorted(pend)[-1]
            _produce(f"🎤 Aynı sözleri yeniden söyletiyorum:\n{pend[key]['title']}\nyaklaşık 1,5 saate gelir. "
                     "Bu kayıt da duruyor; yenisi gelince beğendiğini seçersin.", resing=key)
        elif cmd == "styles":
            telegram.send_text(_styles())
        elif cmd.startswith("style:"):
            sid = cmd.split(":", 1)[1]
            if github.active("produce.yml"):
                telegram.send_text("⏳ Şu an bir şarkı üretiliyor. O bitince türü seç, yoksa seçimin karışabilir.")
                return False
            state.set_queue([sid] + [s for s in state.queue() if s != sid])
            telegram.send_text(f"👌 Sıradaki şarkı: {_style(sid)['label']}")
        return True
    except Exception as e:
        log.error("Komut başarısız (%s): %s", cmd, e)
        telegram.send_text("⚠️ Bu komut şu an çalışmadı, birkaç dakika sonra tekrar dene. Yine olmazsa Claude'a yaz.")
        return False
