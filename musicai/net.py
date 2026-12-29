"""Ağ isteği: geçici kopmalarda (Connection reset, zaman aşımı, 429, 5xx) tekrar dener.

GitHub makinelerinden Telegram'a giden bağlantı ara sıra kopuyor; tek denemede pes etmek işi çökertiyordu.
DİKKAT: YouTube'a gönderi açan istek bununla YAPILMAZ (kopan istek işlenmiş olabilir, video iki kez yüklenir).
"""
from __future__ import annotations

import logging
import time

import requests

log = logging.getLogger(__name__)
TRIES = 5


def request(method: str, url: str, what: str, tries: int = TRIES, before=None, retry_timeout: bool = True,
            **kw) -> requests.Response:
    """before: her denemeden önce çağrılır (ör. dosyayı başa sarmak için).

    retry_timeout=False: cevap beklerken zaman aşımı olursa yeniden denemez (dosya alınmış olabilir, çift gitmesin).
    """
    for n in range(1, tries + 1):
        wait = min(30, 2 ** n)
        try:
            if before:
                before()
            r = requests.request(method, url, **kw)
            if r.status_code != 429 and r.status_code < 500:
                return r
            if n == tries:
                return r
            if r.status_code == 429:
                try:
                    wait = min(60, int(r.json()["parameters"]["retry_after"]) + 1)
                except Exception:
                    pass
            reason = f"HTTP {r.status_code}"
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            timed_out = isinstance(e, requests.exceptions.ReadTimeout) and not retry_timeout
            if n == tries or timed_out:
                # adreste bot token'ı var; hata metnine adresi yazma
                raise ConnectionError(f"{what}: {n}. denemede bağlantı kurulamadı ({type(e).__name__})") from None
            reason = type(e).__name__
        log.warning("%s: %s, %d sn sonra tekrar (%d/%d)", what, reason, wait, n, tries)
        time.sleep(wait)
    raise AssertionError
