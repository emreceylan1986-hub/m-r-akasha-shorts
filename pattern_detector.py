"""
pattern_detector.py — Viral video pattern öğrenici.

Tüm yayınları izlenmeye göre bucketle (viral/orta/dip), her bucket için ortak
keyword + başlık şablonu + uzunluk + kategori istatistiği çıkar.

Çıktı: viral_patterns.json — seslendirici + yukleyici prompt'larında kullanılır.

Kullanım:
    python pattern_detector.py [--esik 500]

# 19 Ara: ÖĞRENME DÖNGÜSÜ ONARIMI (ölçüm: viral_patterns.json 26 Haz'dan beri aynı;
# "top_kelimeler" içinde 'ger', 'bilin', 'lman', 'kapal' gibi kırık parçalar vardı)
#   1) kelime_cikar Türkçe-güvenli: eski r"[A-Za-z]{3,}" ç/ğ/ı/ö/ş/ü'de kelimeyi bölüyordu
#      ("gerçek"→"ger", "bilinçdışı"→"bilin"); stopword listesi yalnız İngilizceydi.
#   2) Yeni alanlar: kalip_istatistik / dusunur_istatistik / genel_medyan_izlenme —
#      başlık kalıbı (soru, seslenme, "X'e göre"…) ve düşünür başına ADET + MEDYAN izlenme.
#      haberci.py bunları yalnız dosya ≤14 günlükse ve örnek sayısı yeterliyse kullanır.
#   3) google kütüphaneleri fonksiyon içinde yüklenir (analiz kısmı ağsız sınanabilsin).
#   NOT: bu dosyanın çıktısı state_push.sh tarafından commit EDİLMİYOR; edilmedikçe bir
#   sonraki koşu yine eski dosyayı görür (istek yayın paketine yazıldı).
"""
import argparse, json, re
from collections import Counter
from pathlib import Path
from datetime import datetime, timezone

PANEL_KOK = Path(__file__).parent
TOKEN = PANEL_KOK / "token.json"
SCOPES = ["https://www.googleapis.com/auth/youtube"]
CIKTI = PANEL_KOK / "viral_patterns.json"

# İngilizce stopword — analizi gürültüden temizler
STOPWORDS = set("""a an the of in on at to for from with by and or but it is are was
were be been being has have had do does did this that these those i you we they
he she his her their our its as not no yes if then so than which what who whose
when where why how can will would could should may might must shall about into
over under between among up down out off across after before above below behind
through during without within against own""".split())


# 19 Ara: Türkçe işlev sözcükleri (başlıklarda konu taşımayanlar)
STOPWORDS_TR = set("""ve veya ile ama fakat ancak için gibi kadar göre daha çok bir bu şu o
de da ki mi mı mu mü ne neden nasıl niçin her hiç en ise değil olan olarak olur oldu
ben sen biz siz onlar bana sana senin benim kendi kendini kendine şey sonra önce
aslında gerçek gerçekten sadece bile hem ya""".split())


def _tr_kucult(metin: str) -> str:
    return (metin or "").replace("İ", "i").replace("I", "ı").lower()


def kelime_cikar(metin: str) -> list[str]:
    """Başlıktaki anlamlı kelimeler. Türkçe harfler korunur, kesme işaretinden sonraki
    ek atılır ("Jung'a" → "jung")."""
    s = re.sub(r"['’`][a-zçğıöşü]+", " ", _tr_kucult(metin))
    return [w for w in re.findall(r"[a-zçğıöşüâîû]{3,}", s)
            if w not in STOPWORDS and w not in STOPWORDS_TR]


def _medyan(sayilar: list) -> float:
    s = sorted(sayilar)
    if not s:
        return 0.0
    n = len(s)
    return float(s[n // 2]) if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def ogrenme_istatistigi(videolar: list[dict], simdi: datetime | None = None,
                        son_adet: int = 200, asgari_yas_saat: float = 48.0) -> dict:
    """Başlık kalıbı ve düşünür başına adet + medyan izlenme (ağ çağrısı yok).

    videolar: [{"title", "views", "zaman"(ISO, opsiyonel)}]
    - Yalnız son `son_adet` video (kanalın güncel dönemi).
    - 48 saatten genç videolar SAYILMAZ (izlenmesi henüz oturmadı; yeni kalıbı haksız
      yere düşük gösterirdi).
    - Medyan kullanılır: tek bir patlayan video ortalamayı bozmasın.
    konu_defteri yüklenemezse boş sözlük döner (rapor eskisi gibi yazılır)."""
    try:
        import konu_defteri as kd
    except Exception:
        return {}
    simdi = simdi or datetime.now(timezone.utc)
    kalip, dusunur, hepsi = {}, {}, []
    for v in videolar[-son_adet:]:
        baslik = v.get("title") or ""
        if not baslik:
            continue
        z = v.get("zaman")
        if z:
            try:
                zd = datetime.fromisoformat(str(z).replace("Z", "+00:00"))
                if zd.tzinfo is None:
                    zd = zd.replace(tzinfo=timezone.utc)
                if (simdi - zd).total_seconds() < asgari_yas_saat * 3600:
                    continue
            except ValueError:
                pass
        izl = int(v.get("views", 0) or 0)
        hepsi.append(izl)
        kalip.setdefault(kd.kalip_bul(baslik), []).append(izl)
        d, _g = kd.dusunur_bul(baslik)
        if d:
            dusunur.setdefault(d, []).append(izl)
    ozet = lambda sozluk: {k: {"adet": len(v), "medyan_izlenme": round(_medyan(v), 1)}  # noqa: E731
                           for k, v in sorted(sozluk.items(), key=lambda x: -len(x[1]))}
    return {"kalip_istatistik": ozet(kalip), "dusunur_istatistik": ozet(dusunur),
            "genel_medyan_izlenme": round(_medyan(hepsi), 1), "istatistik_video_sayisi": len(hepsi)}


def yt_istemci():
    # 19 Ara: içe aktarma burada — modül google kütüphaneleri olmadan da yüklenebilsin
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
    if creds.expired and creds.refresh_token: creds.refresh(Request())
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--esik", type=int, default=500,
                   help="Viral eşiği (izlenme). Üstü viral, altı orta/dip.")
    args = p.parse_args()

    yj = json.loads((PANEL_KOK / "yuklemeler.json").read_text(encoding="utf-8"))
    yt = yt_istemci()
    ids = [v["video_id"] for v in yj if v.get("video_id")]

    # Stats çek (50'şer)
    print(f"[pattern] {len(ids)} video stats çekiliyor...")
    stats = {}
    for i in range(0, len(ids), 50):
        r = yt.videos().list(part="statistics,snippet,status", id=",".join(ids[i:i+50])).execute()
        for it in r.get("items", []):
            stats[it["id"]] = {
                "views": int(it["statistics"].get("viewCount", 0)),
                "likes": int(it["statistics"].get("likeCount", 0)),
                "comments": int(it["statistics"].get("commentCount", 0)),
                "title": it["snippet"]["title"],
                "tags": it["snippet"].get("tags", []),
                "privacy": it["status"]["privacyStatus"],
            }

    public = {k: v for k, v in stats.items() if v["privacy"] == "public"}
    print(f"[pattern] Public: {len(public)} video")

    viral = {k: v for k, v in public.items() if v["views"] >= args.esik}
    orta  = {k: v for k, v in public.items() if 50 <= v["views"] < args.esik}
    dip   = {k: v for k, v in public.items() if v["views"] < 50}

    print(f"[pattern] Viral (>={args.esik}): {len(viral)} | Orta: {len(orta)} | Dip: {len(dip)}")

    def kovacik_analiz(kova: dict, ad: str) -> dict:
        if not kova: return {"video_sayisi": 0}
        baslik_kelimeleri = Counter()
        tag_kelimeleri = Counter()
        baslik_uzunluklari = []
        for v in kova.values():
            baslik_kelimeleri.update(kelime_cikar(v["title"]))
            tag_kelimeleri.update([t.lower() for t in v["tags"]])
            baslik_uzunluklari.append(len(v["title"]))
        ort_uz = sum(baslik_uzunluklari) / len(baslik_uzunluklari) if baslik_uzunluklari else 0
        return {
            "video_sayisi": len(kova),
            "ortalama_izlenme": sum(v["views"] for v in kova.values()) / len(kova),
            "ortalama_baslik_uzunluk": round(ort_uz, 1),
            "top_kelimeler": baslik_kelimeleri.most_common(20),
            "top_tagler": tag_kelimeleri.most_common(15),
            "ornek_basliklar": [v["title"] for v in sorted(kova.values(), key=lambda x: -x["views"])[:5]],
        }

    rapor = {
        "uretim": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "esik_izlenme": args.esik,
        "viral": kovacik_analiz(viral, "VIRAL"),
        "orta": kovacik_analiz(orta, "ORTA"),
        "dip": kovacik_analiz(dip, "DIP"),
    }

    # 19 Ara: kalıp/düşünür başına medyan izlenme (haberci'nin başlık rotasyonu için).
    # Patlarsa rapor eski alanlarıyla yine yazılır.
    try:
        zaman = {v.get("video_id"): v.get("zaman") for v in yj if v.get("video_id")}
        sirali = [{"title": public[i]["title"], "views": public[i]["views"], "zaman": zaman.get(i)}
                  for i in ids if i in public]
        rapor.update(ogrenme_istatistigi(sirali))
    except Exception as hata:
        print(f"[pattern] kalıp/düşünür istatistiği atlandı: {str(hata)[:100]}")

    # VIRAL ÜZERİNDE OLAN KELİMELER (dip'te az olan ama viral'de çok olan)
    if viral and dip:
        viral_w = dict(rapor["viral"]["top_kelimeler"])
        dip_w = dict(rapor["dip"]["top_kelimeler"])
        ozel_viral = []
        for w, cnt in viral_w.items():
            dip_cnt = dip_w.get(w, 0)
            # Viral'de >= 2 görünmüş AND dip'te <= 1 görünmüş
            if cnt >= 2 and dip_cnt <= 1:
                ozel_viral.append((w, cnt, dip_cnt))
        ozel_viral.sort(key=lambda x: -x[1])
        rapor["viral_ozel_kelimeler"] = ozel_viral[:15]

    CIKTI.write_text(json.dumps(rapor, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[pattern] Yazıldı: {CIKTI}")
    if rapor.get("kalip_istatistik"):
        print(f"\n  📐 BAŞLIK KALIBI (adet · medyan izlenme) — genel medyan {rapor.get('genel_medyan_izlenme')}:")
        for k, v in rapor["kalip_istatistik"].items():
            print(f"    {k:>10}  {v['adet']:>4} video  medyan {v['medyan_izlenme']}")

    # Konsol özet
    print(f"\n  🏆 VİRAL ÖZEL KELİMELER (viral'de çok, dip'te az):")
    for w, vc, dc in rapor.get("viral_ozel_kelimeler", [])[:10]:
        print(f"    {w:>15}  viral={vc}  dip={dc}")
    print(f"\n  🏆 VIRAL TOP 5 BAŞLIK:")
    for t in rapor["viral"].get("ornek_basliklar", [])[:5]:
        print(f"    - {t}")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
