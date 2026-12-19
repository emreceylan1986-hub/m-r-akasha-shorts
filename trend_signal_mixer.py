"""
trend_signal_mixer.py — Çok kaynaklı trend sinyal birleştirici.

Reddit (PRAW), Google Trends (pytrends), YouTube autocomplete, ve
competitor_signals.json'ı tek bir "sıcak" konu listesinde birleştirir.

Çıktı: trend_signals.json — haberci.py'nin Gemini prompt'una seed olur.

Kullanım:
    python trend_signal_mixer.py

# 19 Ara: DURUM — bu betik iş akışında ÇALIŞMIYOR (11 Tem'de main.yml'den çıkarıldı) ve
# çıktısı trend_signals.json'ı repoda OKUYAN kod yok (haberci.py dahil). Ölü döngü.
#   - pytrends çağrısı kaldırıldı: Google bu ucu kapattı, 1-18 Ara loglarında haberci'deki
#     aynı çağrı 72/72 koşuda 404 verdi; ABD arama trendi Türkçe tasavvuf/felsefe nişiyle
#     zaten ilgisizdi.
#   - YouTube otomatik tamamlama kısmı duruyor ama tohum sözcükler İngilizce; yeniden
#     bağlanacaksa önce Türkçe tohum + tazelik (≤14 gün) kapısı gerekir.
"""
import json, time, urllib.parse
from datetime import datetime
from pathlib import Path
import requests

PANEL_KOK = Path(__file__).parent
CIKTI = PANEL_KOK / "trend_signals.json"

# Niş seed kelimeleri — autocomplete sorgu temeli
SEED_TERIMLERI = [
    "carl jung shadow work", "spiritual awakening", "subconscious mind",
    "sufi wisdom", "synchronicity", "inner peace meditation",
    "ego death", "dream meaning", "self discovery",
]


def google_trends_yukselen() -> list[str]:
    # 19 Ara: KAPALI (ölü çağrı — yukarıdaki not). İmza korunur, ağ çağrısı yapılmaz.
    return []


def _google_trends_yukselen_eski() -> list[str]:
    """11 Tem öncesi sürüm — kurumsal hafıza için duruyor, ÇAĞRILMIYOR."""
    try:
        from pytrends.request import TrendReq
        py = TrendReq(hl="en-US", tz=360)
        out = []
        for seed in SEED_TERIMLERI[:5]:
            try:
                py.build_payload([seed], cat=0, timeframe="now 1-d", geo="")
                rel = py.related_queries()
                rising = rel.get(seed, {}).get("rising")
                if rising is not None:
                    for row in rising.head(5).itertuples():
                        out.append(str(row.query))
                time.sleep(1)
            except Exception as h:
                print(f"  pytrends {seed}: {h}")
        return out
    except ImportError:
        print("[trend] pytrends yok"); return []
    except Exception as h:
        print(f"[trend] pytrends genel: {h}"); return []


def youtube_autocomplete(seed: str) -> list[str]:
    """YouTube'un public suggest endpoint'i (auth yok)."""
    try:
        r = requests.get(
            "https://suggestqueries-clients6.youtube.com/complete/search",
            params={"client": "youtube", "ds": "yt", "q": seed},
            timeout=10,
        )
        # JSONP cevap → çevir
        txt = r.text
        if txt.startswith("window."): txt = txt.split("(", 1)[1].rsplit(")", 1)[0]
        data = json.loads(txt)
        # data[1] = [[suggestion, ...], ...]
        return [s[0] for s in data[1][:8]]
    except Exception as h:
        print(f"  yt-autocomplete {seed}: {h}"); return []


def competitor_ipuclari() -> list[str]:
    f = PANEL_KOK / "competitor_signals.json"
    if not f.exists(): return []
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        # 19 Ara: 14 günden eski rakip sinyali "sıcak konu" diye taşınmaz
        try:
            uretim = datetime.fromisoformat(str(d.get("uretim", "")).replace("Z", "+00:00"))
            if (datetime.now(uretim.tzinfo) - uretim).days > 14:
                return []
        except (ValueError, TypeError):
            return []
        return d.get("ipucu_konular", [])
    except Exception:
        return []


def main():
    rapor = {
        "uretim": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "kaynaklar": {},
    }

    print("[trend] Google Trends rising queries...")
    gt = google_trends_yukselen()
    rapor["kaynaklar"]["google_trends_rising"] = gt
    print(f"  {len(gt)} sorgu")

    print("[trend] YouTube autocomplete...")
    yt_sug = []
    for seed in SEED_TERIMLERI:
        sug = youtube_autocomplete(seed)
        yt_sug.extend(sug)
        time.sleep(0.3)
    rapor["kaynaklar"]["youtube_autocomplete"] = list(dict.fromkeys(yt_sug))[:30]
    print(f"  {len(rapor['kaynaklar']['youtube_autocomplete'])} öneri")

    print("[trend] Competitor son 24h ipuçları...")
    comp = competitor_ipuclari()
    rapor["kaynaklar"]["competitor"] = comp
    print(f"  {len(comp)} başlık")

    # Birleşik prompt seed — top 20
    birlesik = []
    for k in ["competitor", "youtube_autocomplete", "google_trends_rising"]:
        for item in rapor["kaynaklar"].get(k, [])[:10]:
            if item and item not in birlesik:
                birlesik.append(item)
    rapor["birlesik_seed"] = birlesik[:25]

    CIKTI.write_text(json.dumps(rapor, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[trend] Yazıldı: {CIKTI} ({len(birlesik)} seed)")


if __name__ == "__main__":
    main()
