"""
hafta_rapor.py — Haftalık kanal performans raporu (Pazar gece).

Çıktı: hafta_rapor.md (markdown, repo'ya commit edilir, GitHub Issue açılır).

Metrikler:
  - Abone delta (geçen haftaya göre)
  - Toplam view (son 7 gün)
  - Top 3 video + alt 3 video
  - Pattern analizi (hangi başlık kalıbı ne kadar tuttu)
  - 0/<50 view video sayısı
  (19 Ara: hepsi yalnız HERKESE AÇIK Shorts üzerinden; gizli ve ≥3 dk videolar ayrı satırda)

Kullanım:
  python3 hafta_rapor.py                # rapor üret + repo'ya yaz
  python3 hafta_rapor.py --print-only   # sadece stdout
"""
import argparse
import json
import re
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

PANEL_KOK = Path(__file__).parent
TOKEN = PANEL_KOK / "token.json"
RAPOR = PANEL_KOK / "hafta_rapor.md"
GECMIS = PANEL_KOK / "hafta_rapor_gecmis.json"

SCOPES = ["https://www.googleapis.com/auth/youtube"]


def yt_istemci():
    creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


UZUN_VIDEO_SN = 180   # ≥3 dk = Shorts değil (YouTube Shorts üst sınırı 3 dk)
# 19 Ara (denetim): yaş sınırları ve kayıt dosyası
GENC_SAAT = 48        # Top/Alt/'<50'/medyan sayımına girmek için en az yaş
KIRILIM_SAAT = 72     # kalıp/iskelet tablosu: en az 3 günlük videolar
AZ_ORNEK = 5          # bu n'nin altı 'örnek az'
AZAMI_VIDEO = 200     # kalıp tablosu için taranan son yükleme sayısı (4 sayfa)
YUKLEMELER = PANEL_KOK / "yuklemeler.json"
_SURE_RE = re.compile(r"^P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")


def _sure_sn(iso: str) -> int:
    """ISO-8601 süre ('PT35S', 'PT10M35S', 'PT1H2M') → saniye. Okunamazsa 0."""
    m = _SURE_RE.match(iso or "")
    if not m:
        return 0
    g, sa, dk, sn = (int(x or 0) for x in m.groups())
    return g * 86400 + sa * 3600 + dk * 60 + sn


def ozet_hesapla(items: list, now: datetime) -> dict:
    """
    19 Ara — HAFTALIK SAYIM YALNIZ HERKESE AÇIK SHORTS ÜZERİNDEN.
    Eski sürüm son 30 yüklemeyi gizlilik ve süre süzmeden sayıyordu. Ölçüm (14 Ara
    raporu): "<50 izlenme 10/30"un içinde o haftanın 7 PRIVATE videosu (0 izlenme —
    kimseye gösterilmedi) ve 635 sn'lik bir uzun video vardı; "Alt 3"ün ikisi private
    (T5858t-2Uow, xU7F4sl4PUw), biri uzun videoydu (1qcCMwTOeoU). Yani rapor kanalın
    en kötü videoları diye hiç yayınlanmamış videoları gösteriyordu.
    Artık: privacyStatus != public olanlar ve ≥180 sn olanlar Top/Alt/ortalama/"<50"
    sayımına girmez; ayrı listelenir. `items` = videos().list öğeleri (stub'lanabilir).
    """
    vlist, gizli, uzun = [], [], []
    for it in items or []:
        try:
            pub = datetime.fromisoformat(it["snippet"]["publishedAt"].replace("Z", "+00:00"))
            st = it.get("statistics", {})
            v = {
                "id": it["id"],
                "title": it["snippet"]["title"],
                "views": int(st.get("viewCount", 0)),
                "likes": int(st.get("likeCount", 0)),
                "comments": int(st.get("commentCount", 0)),
                "age_h": (now - pub).total_seconds() / 3600,
                "sure_sn": _sure_sn((it.get("contentDetails") or {}).get("duration", "")),
                "gizlilik": (it.get("status") or {}).get("privacyStatus", "public"),
            }
        except Exception:
            continue
        if v["gizlilik"] != "public":
            gizli.append(v)
        elif v["sure_sn"] >= UZUN_VIDEO_SN:
            uzun.append(v)
        else:
            vlist.append(v)
    son7 = [v for v in vlist if v["age_h"] < 168]
    # 19 Ara (denetim): rapor Pazar 22:00 UTC'de, o günün 17-21 UTC videolarından 1-5 saat
    # sonra koşuyor; bu videolar Top/Alt/'<50'/medyana girince '<50'yi şişiriyordu
    # (ozet_hesapla testi: 5 saatlik video '<50'de). Artık bu sayımlar ≥48 saatlik
    # videolardan; daha genç olanlar ayrı satırda. Toplam izlenme hâlâ tüm son 7 gün.
    olgun = [v for v in son7 if v["age_h"] >= GENC_SAAT]
    genc = [v for v in son7 if v["age_h"] < GENC_SAAT]
    izl = sorted(v["views"] for v in olgun)
    toplam = sum(v["views"] for v in son7)
    return {
        "son7": son7,
        "olgun7": olgun,
        "genc7": genc,
        "top": sorted(olgun, key=lambda x: -x["views"])[:3],
        "bot": sorted(olgun, key=lambda x: x["views"])[:3],
        "toplam_view": toplam,
        "ort_view": sum(izl) // max(1, len(olgun)),
        "medyan_view": _medyan(izl),
        "alt50": sum(1 for x in izl if x < 50),
        "gizli7": [v for v in gizli if v["age_h"] < 168],
        "uzun7": [v for v in uzun if v["age_h"] < 168],
        # kalıp/iskelet tablosu için: tüm pencere (≥3 gün), herkese açık Shorts
        "kirilim_havuzu": [v for v in vlist if v["age_h"] >= KIRILIM_SAAT],
        "kirilim_gizli": sum(1 for v in gizli if v["age_h"] >= KIRILIM_SAAT),
        "kirilim_uzun": sum(1 for v in uzun if v["age_h"] >= KIRILIM_SAAT),
    }


def _medyan(sirali: list) -> float:
    """Gerçek medyan (çift adette ortadaki ikisinin ortalaması). Boş → 0."""
    n = len(sirali)
    if not n:
        return 0
    s = sorted(sirali)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def _kalip(baslik: str) -> str:
    try:
        import konu_defteri
        return str(konu_defteri.kalip_bul(baslik) or "duz")
    except Exception:
        return "?"


def kayit_haritasi(yol: Path | None = None) -> dict:
    """yuklemeler.json → {video_id: kayıt}. Yok/bozuk → {}."""
    try:
        d = json.loads((yol or YUKLEMELER).read_text(encoding="utf-8"))
        kayitlar = d if isinstance(d, list) else d.get("yuklemeler", [])
        return {k["video_id"]: k for k in kayitlar if isinstance(k, dict) and k.get("video_id")}
    except Exception:
        return {}


def kirilim_tablosu(videolar: list, kayitlar: dict) -> dict:
    """
    19 Ara (yönetici kararı) — BAŞLIK KALIBI ve ANLATI İSKELETİ başına n + medyan izlenme.
    Girdi: herkese açık, <3 dk, ≥3 günlük videolar (ozet_hesapla 'kirilim_havuzu').
    Kalıp YAYINLANAN başlıktan hesaplanır (konu_defteri.kalip_bul; kayıttaki alana
    güvenilmez). İskelet yuklemeler.json kaydındaki senaryo.iskelet'ten; kaydı olmayan
    (19 Ara öncesi) video 'kayıt yok' satırına düşer. Ek YouTube kotası yok.
    Dönüş: {"kalip": [(ad, n, medyan), ...], "iskelet": [...]} (medyana göre azalan).
    """
    gruplar = {"kalip": {}, "iskelet": {}}
    for v in videolar or []:
        k = kayitlar.get(v["id"]) or {}
        gruplar["kalip"].setdefault(_kalip(v["title"]), []).append(v["views"])
        sen = k.get("senaryo") if isinstance(k.get("senaryo"), dict) else {}
        isk = sen.get("iskelet") if sen else None
        ad = str(isk) if isk else ("(özel varyant)" if sen else "(kayıt yok — 19 Ara öncesi)")
        gruplar["iskelet"].setdefault(ad, []).append(v["views"])
    return {g: sorted(((ad, len(l), _medyan(l)) for ad, l in d.items()),
                      key=lambda x: (-x[2], -x[1]))
            for g, d in gruplar.items()}


def kirilim_md(tablo: dict, gizli_n: int, uzun_n: int, havuz_n: int) -> list:
    satirlar = ["", f"## 🧩 Başlık kalıbı / anlatı iskeleti → medyan izlenme "
                    f"(herkese açık Shorts, ≥3 günlük, n={havuz_n})",
                f"_Ayrı sayıldı (tabloya girmedi): gizli {gizli_n} · ≥3 dk {uzun_n}. "
                f"n<{AZ_ORNEK} satırları 'örnek az' — karar için yetersiz._"]
    for g, baslik in (("kalip", "Başlık kalıbı"), ("iskelet", "Anlatı iskeleti")):
        satirlar += ["", f"| {baslik} | n | medyan izl |", "|---|---:|---:|"]
        for ad, n, med in tablo.get(g, []):
            not_ = " _(örnek az)_" if n < AZ_ORNEK else ""
            satirlar.append(f"| {ad}{not_} | {n} | {med:g} |")
    return satirlar


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--print-only", action="store_true")
    args = p.parse_args()

    yt = yt_istemci()
    now = datetime.now(timezone.utc)

    # Kanal istatistik
    ch = yt.channels().list(part="snippet,statistics,contentDetails", mine=True).execute()["items"][0]
    st = ch["statistics"]
    kanal_adi = ch["snippet"]["title"]
    abone = int(st.get("subscriberCount", 0))
    toplam_view = int(st.get("viewCount", 0))
    toplam_video = int(st.get("videoCount", 0))

    # Geçen hafta karşılaştırma
    gecmis = []
    if GECMIS.exists():
        try:
            gecmis = json.loads(GECMIS.read_text())
        except Exception:
            gecmis = []
    onceki = gecmis[-1] if gecmis else None
    abone_delta = abone - onceki["abone"] if onceki else 0
    view_delta = toplam_view - onceki["toplam_view"] if onceki else 0

    # Son 50 yükleme (haftalık pencere: son 7 gün; günde 4 video = ~28)
    # 19 Ara: maxResults 30→50 (aynı kota: 1 birim). 30 ile 7 günlük pencere (28 video)
    # + gizli/uzun videolar sığmıyordu.
    uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    # 19 Ara (denetim): kalıp/iskelet tablosu ≥3 günlük örnek ister; 50 yükleme ~12 gün.
    # Sayfalanarak en çok AZAMI_VIDEO (200 = ~7 sayfa birimi daha, 10.000'lik kotada önemsiz).
    ids, sayfa = [], None
    while len(ids) < AZAMI_VIDEO:
        pi = yt.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=50,
                                     pageToken=sayfa).execute()
        ids += [it["contentDetails"]["videoId"] for it in pi.get("items", [])]
        sayfa = pi.get("nextPageToken")
        if not sayfa:
            break
    ids = ids[:AZAMI_VIDEO]
    ham = []
    for i in range(0, len(ids), 50):
        r = yt.videos().list(part="snippet,statistics,status,contentDetails",
                             id=",".join(ids[i:i+50])).execute()
        ham.extend(r.get("items", []))
    o = ozet_hesapla(ham, now)
    son7, s7_top, s7_bot = o["son7"], o["top"], o["bot"]
    s7_toplam_view, s7_ort_view, s7_sifir = o["toplam_view"], o["ort_view"], o["alt50"]

    md = [f"# 📊 {kanal_adi} — Haftalık Rapor",
          f"_{now.isoformat(timespec='minutes')}_\n",
          "## Özet",
          f"- **Abone:** {abone:,} ({abone_delta:+d} bu hafta)",
          f"- **Toplam view:** {toplam_view:,} ({view_delta:+,} bu hafta)",
          f"- **Toplam video:** {toplam_video}",
          f"- **Son 7 gün (yalnız HERKESE AÇIK Shorts):** {len(son7)} video, "
          f"{s7_toplam_view:,} izl · ≥48 sa olanlarda ort {s7_ort_view}/video, medyan {o['medyan_view']:g}",
          f"- **<50 izl video sayısı (≥48 sa olanlar):** {s7_sifir}/{len(o['olgun7'])} · "
          f"medyan/ort/Top/Alt da ≥48 saatlik {len(o['olgun7'])} videodan; "
          f"{len(o['genc7'])} video 48 saatten genç — sayılmadı",
          f"- **Gizli kalan (son 7 gün):** {len(o['gizli7'])} video — sayımlara KATILMADI"
          + (": " + ", ".join(f"`{v['id']}`" for v in o["gizli7"][:12]) if o["gizli7"] else ""),
          f"- **Uzun video (≥3 dk, son 7 gün):** {len(o['uzun7'])} — sayımlara KATILMADI"
          + (": " + ", ".join(f"{v['title'][:40]} ({v['views']} izl)" for v in o["uzun7"][:5])
             if o["uzun7"] else ""),
          "- _Not: izlenme = YouTube'un herkese açık sayacı (Shorts'ta ilk kareden sayılır); "
          "ilk saniyeleri geçen 'nitelikli izlenme' bundan düşüktür._",
          "",
          "## 🚀 Top 3 (son 7 gün, herkese açık Shorts)"]
    for v in s7_top:
        md.append(f"- **{v['views']:,}v** · {v['likes']}👍 · {v['comments']}💬 — {v['title']}")
    md.append("\n## 🪦 Alt 3 (son 7 gün, herkese açık Shorts)")
    for v in s7_bot:
        md.append(f"- **{v['views']:,}v** · {v['likes']}👍 · {v['comments']}💬 — {v['title']}")
    try:
        _tablo = kirilim_tablosu(o["kirilim_havuzu"], kayit_haritasi())
        md += kirilim_md(_tablo, o["kirilim_gizli"], o["kirilim_uzun"], len(o["kirilim_havuzu"]))
    except Exception as _h:      # tablo düşerse rapor yine çıksın
        _tablo = {}
        md.append(f"\n_(kalıp/iskelet tablosu üretilemedi: {str(_h)[:80]})_")
    md.append("")
    md.append("## Karar verileri")
    md.append(f"- Faz 1 hedef: 500+ abone + günde 1000+ ort view → şu an: **{abone} abone / {s7_ort_view} ort**")
    md.append(f"- Aşıldı mı: {'✅ AŞILDI — Faz 2' if abone >= 500 and s7_ort_view >= 1000 else '❌ Henüz aşılmadı'}")

    rapor = "\n".join(md)
    print(rapor)

    if not args.print_only:
        RAPOR.write_text(rapor, encoding="utf-8")
        gecmis.append({
            "tarih": now.isoformat(timespec="minutes"),
            "abone": abone, "toplam_view": toplam_view, "toplam_video": toplam_video,
            "son7_view": s7_toplam_view, "son7_ort": s7_ort_view,
            # 19 Ara: son7_* artık yalnız herkese açık Shorts; önceki satırlarla
            # birebir kıyaslanmaz (onlarda gizli + uzun videolar da vardı).
            "son7_public_shorts": len(son7), "son7_medyan": o["medyan_view"],
            "son7_gizli": len(o["gizli7"]), "son7_uzun": len(o["uzun7"]),
            "sayim": "public-shorts",
            # 19 Ara (denetim): medyan/<50 artık ≥48 sa videolardan; kalıp/iskelet tablosu
            "sayim_yas": "48sa+", "kalip_medyan": {a: [n, m] for a, n, m in _tablo.get("kalip", [])},
            "iskelet_medyan": {a: [n, m] for a, n, m in _tablo.get("iskelet", [])},
        })
        GECMIS.write_text(json.dumps(gecmis, ensure_ascii=False, indent=2))
        print(f"\n[hafta_rapor] {RAPOR.name} ve {GECMIS.name} güncellendi.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
