"""
competitor_scan.py — Rakip kanal trend tarayıcısı.

YouTube Data API ile hayvan/doğa nişindeki top kanalların son 7 günlük
yayınlarını çeker, izlenme + başlık paterni analizi yapar.

Çıktı: competitor_signals.json — haberci.py'nin Gemini fallback'ine ek seed.

Kullanım:
    RAKIP_TARAMA=1 python competitor_scan.py

# 19 Ara: VARSAYILAN KAPALI + NİŞ/SHORTS SÜZGECİ
#   Ölçüm/tespit: (a) betik 11 Tem'den beri iş akışında yok, çıktısını artık haberci de
#   okumuyor; (b) kanal listesi İngilizce genel-psikoloji kanalları (şablondan kalma) —
#   Türkçe tasavvuf/felsefe kanalının rakibi değil; (c) süre süzgeci yoktu: kanalın son
#   20 yüklemesi uzun/kısa ayrımı yapılmadan "10K+ view psychology shorts" başlığıyla
#   konu prompt'una girecek biçimde yazılmıştı.
#   - RAKIP_TARAMA=1 verilmeden çalışmaz (yanlışlıkla YouTube kotası yakmasın).
#   - Açılırsa: yalnız ≤90 sn (Shorts) VE nişe uyan başlıklar rapora girer.
#   - Doğru Türkçe niş kanal listesi elle doğrulanmadan EKLENMEDİ (tahminle kanal adı
#     yazılmaz); liste doğrulanıp güncellenene kadar betik kapalı kalmalı.
#   - google kütüphaneleri fonksiyon içinde yüklenir.
"""
import json, os, re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from collections import Counter

PANEL_KOK = Path(__file__).parent
TOKEN = PANEL_KOK / "token.json"
SCOPES = ["https://www.googleapis.com/auth/youtube"]
CIKTI = PANEL_KOK / "competitor_signals.json"

# Psikoloji/zihin niş kanalları + CROSS-NİŞ besleyiciler (yan nişlerin viral fikirleri)
# Erkan Kolcu yöntemi: yan nişlerin kanıtlı viral fikirlerini psikolojiye uyarla.
RAKIP_KANALLAR = [
    {"name": "Psych2Go", "handle": "@Psych2go"},
    {"name": "Better Ideas", "handle": "@betterideas"},
    {"name": "The School of Life", "handle": "@theschooloflifetv"},
    {"name": "Charisma on Command", "handle": "@CharismaOnCommand"},
    {"name": "Improvement Pill", "handle": "@ImprovementPill"},
    {"name": "Sprouts", "handle": "@SproutsSchools"},
    {"name": "Practical Psychology", "handle": "@PracticalPie"},
    {"name": "TheraminTrees", "handle": "@TheraminTrees"},
]

STOPWORDS = set("a an the of in on at to for from with by and or but it is are was were be has have had do does did this that these those i you we they he she his her their our its as not no yes if then so than which what who when where why how can will would could should may might must about into over under between among up down out off across after before above below behind through during without within against own".split())


# 19 Ara: niş süzgeci — başlıkta bunlardan biri yoksa rakip sinyali sayılmaz
NIS_SOZCUKLERI = (
    "jung", "gölge", "shadow", "tasavvuf", "sufi", "mevlana", "rumi", "yunus emre", "tao",
    "lao tzu", "zen", "buda", "buddha", "stoa", "stoic", "marcus aurelius", "epiktetos",
    "epictetus", "seneca", "bilgelik", "wisdom", "farkındalık", "meditasyon", "meditation",
    "ruh", "soul", "ego", "bilinçaltı", "bilinçdışı", "subconscious", "felsefe", "philosophy",
)
SHORTS_AZAMI_SN = 90


def sure_sn(iso: str) -> int:
    """ISO 8601 süre (PT1M5S) → saniye. Çözülemezse 0."""
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    s, d, sn = (int(x) if x else 0 for x in m.groups())
    return s * 3600 + d * 60 + sn


def nis_ve_shorts_mu(baslik: str, sure: int) -> bool:
    """Rakip videosu sinyale girsin mi: Shorts (0 < süre ≤ 90 sn) VE nişe uyan başlık."""
    if not (0 < sure <= SHORTS_AZAMI_SN):
        return False
    b = (baslik or "").replace("İ", "i").replace("I", "ı").lower()
    return any(s in b for s in NIS_SOZCUKLERI)


def yt_istemci():
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
    if creds.expired and creds.refresh_token: creds.refresh(Request())
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def kanal_id_ve_uploads(yt, handle: str) -> tuple[str, str] | None:
    """Handle → (channel_id, uploads_playlist_id). 1 unit quota."""
    try:
        r = yt.channels().list(part="id,contentDetails", forHandle=handle).execute()
        if not r.get("items"):
            return None
        ch = r["items"][0]
        return (ch["id"], ch["contentDetails"]["relatedPlaylists"]["uploads"])
    except Exception:
        return None


def son_yayinlar(yt, uploads_pl: str, gun: int = 7) -> list[dict]:
    """uploads playlist → 1 unit (search.list 100 unit yerine). Tarih client-side filtre."""
    after_dt = datetime.now(timezone.utc) - timedelta(days=gun)
    out = []
    try:
        r = yt.playlistItems().list(
            part="snippet,contentDetails",
            playlistId=uploads_pl,
            maxResults=20,
        ).execute()
        for it in r.get("items", []):
            pub = it["contentDetails"].get("videoPublishedAt") or it["snippet"]["publishedAt"]
            try:
                pub_dt = datetime.fromisoformat(pub.replace("Z", "+00:00"))
            except ValueError:
                continue
            if pub_dt < after_dt:
                continue
            out.append({
                "id": it["contentDetails"]["videoId"],
                "title": it["snippet"]["title"],
                "published": pub[:10],
            })
    except Exception as h:
        print(f"  playlistItems hata: {h}")
    return out


def main():
    # 19 Ara: açıkça istenmedikçe çalışma (yanlış niş + kimse okumuyor + YouTube kotası)
    if os.environ.get("RAKIP_TARAMA") != "1":
        print("[competitor] KAPALI (RAKIP_TARAMA=1 ile açılır) — kanal listesi nişe uymuyor, "
              "çıktıyı okuyan kod yok.")
        return
    # KOTA KORUMA: 24h cache
    if CIKTI.exists():
        yas_saat = (datetime.now(timezone.utc).timestamp() - CIKTI.stat().st_mtime) / 3600
        if yas_saat < 24:
            print(f"[competitor] cikti {yas_saat:.1f}h yaşında — 24h cache geçerli, skip.")
            return

    yt = yt_istemci()
    print(f"[competitor] {len(RAKIP_KANALLAR)} kanal taranıyor...")

    tum_video_ids = []
    kanal_yayinlari = {}
    for k in RAKIP_KANALLAR:
        info = kanal_id_ve_uploads(yt, k["handle"])
        if not info:
            print(f"  {k['name']} ID bulunamadı"); continue
        cid, uploads = info
        vids = son_yayinlar(yt, uploads, gun=7)
        kanal_yayinlari[k["name"]] = vids
        tum_video_ids.extend(v["id"] for v in vids)
        print(f"  {k['name']}: {len(vids)} yayın (7g)")

    # Stats batch
    stats = {}
    for i in range(0, len(tum_video_ids), 50):
        r = yt.videos().list(part="statistics,snippet,contentDetails", id=",".join(tum_video_ids[i:i+50])).execute()
        for it in r.get("items", []):
            # 19 Ara: yalnız Shorts + niş başlık (uzun video / niş dışı sinyal olmaz)
            if not nis_ve_shorts_mu(it["snippet"]["title"],
                                    sure_sn(it.get("contentDetails", {}).get("duration", ""))):
                continue
            stats[it["id"]] = {
                "views": int(it["statistics"].get("viewCount", 0)),
                "title": it["snippet"]["title"],
            }

    # En çok izlenen 30
    sirali = sorted(stats.values(), key=lambda v: -v["views"])
    top30 = sirali[:30]

    # Başlık kelime analizi
    kelime_sayaci = Counter()
    for v in top30:
        for w in re.findall(r"[a-zçğıöşü]{3,}", v["title"].replace("İ", "i").replace("I", "ı").lower()):
            if w not in STOPWORDS:
                kelime_sayaci[w] += 1

    rapor = {
        "uretim": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "kanal_sayisi": len([k for k, v in kanal_yayinlari.items() if v]),
        "toplam_yayin_7g": len(tum_video_ids),
        "rakip_top_30_izlenme": [{"title": v["title"][:80], "views": v["views"]} for v in top30],
        "rakiplerden_top_kelimeler": kelime_sayaci.most_common(20),
        # Gemini fallback prompt'a sokulacak — taze + 'sıcak' başlık ipucu
        "ipucu_konular": [v["title"][:120] for v in top30[:10]],
    }

    CIKTI.write_text(json.dumps(rapor, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[competitor] Yazıldı: {CIKTI}")
    print(f"  Top 5 rakip yayın:")
    for v in top30[:5]:
        print(f"    {v['views']:>8} izl | {v['title'][:60]}")


if __name__ == "__main__":
    main()
