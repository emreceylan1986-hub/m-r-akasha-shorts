"""
montajci.py — Shorts Video Montaj Üreticisi

Akış (her adım terminale yazılır):
    1) En son MP3 + senaryo TXT bulunur (ses_ciktilari/)
    2) MP3 süresi mutagen ile okunur
    3) Senaryo Gemini'ye verilir → 3 görsel arama anahtar kelimesi çıkarılır
    4) Pexels Videos API'den her keyword için 9:16 portrait HD klip indirilir
    5) Her klip MP3 süresinin 1/3'üne ffmpeg ile kırpılır + 1080×1920'a normalize
    6) ffmpeg concat ile birleştirilir
    7) MP3 ses parçası ffmpeg ile mux'lenir → final 1080×1920 MP4

Çıktı: sorts_ciktilari/shorts_<damga>.mp4

19 Ara — YUKARIDAKİ AKIŞ ESKİ YOLDUR (yeni yol düşerse aynen çalışır). Yeni yol:
    3) klip_plani: video süresine göre 5-8 klip (ilk klip = kanca ≤3 sn,
       sonrakiler ~4-5 sn; kesmeler cümle/kelime sınırına oturur)
       + sahne_sorgulari_uret: TEK Gemini çağrısıyla her klibe kendi cümlesinin
       sahne sorgusu ve ekran kancası
    4) klipleri_topla: Pexels adaylarının ÖNİZLEME kareleri tek vision çağrısında
       puanlanır (video başına en çok 2 çağrı); reddedilen klip zorla kullanılmaz
       (yedek sorgu → onaylı klibin başka bölümü → en son QC-red); klip hafızası
       gorsel_kaynak.py (kullanilan_klipler.json)
    5-6) değişken süreli klipler, 0,18 sn geçiş
    7) altyazı fonts/ klasöründeki Anton ile yakılır; üstte güvenli bölgede kanca
    8-9) müzik geçmişi (muzik_gecmisi.json) + ses: anlatıcı kısılmaz, müzik
       konuşurken kısılır, çıkış -14 LUFS / -1,5 dBTP
"""

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import imageio_ffmpeg
import requests
from mutagen.mp3 import MP3

# 🔴 2 Eki — GEÇİCİ SUNUCU HATASI KOŞUYU ÇÖKERTİYORDU. 1 Eki 17:10 koşusu:
#   Pexels  → 500 Internal Server Error
#   Wikimedia → 429 Too Many Requests
# İkisi de GEÇİCİ hata; zincirde yeniden deneme olmadığı için ikisi aynı anda
# düşünce "ne Pexels ne Wikimedia bulundu" deyip tüm koşu iptal oldu (exit 4).
# 429/5xx kalıcı değildir — birkaç saniye bekleyip tekrar denemek çözer.
_GECICI_KODLAR = (429, 500, 502, 503, 504)


def istek_yap(*a, _denemeler: int = 4, **kw):
    """requests.get + geçici hatalarda artan bekleme (3·6·12·20 sn).
    Kalıcı hatada (404, 401…) beklemeden döner. Denemeler bitince son yanıtı
    OLDUĞU GİBİ döndürür — çağıran raise_for_status() ile kendi hatasını üretir,
    yani mevcut akış değişmez, araya yalnız yeniden denemeler girer."""
    import time as _t
    son = None
    for d in range(_denemeler):
        try:
            y = requests.get(*a, **kw)
            if y.status_code in _GECICI_KODLAR:
                son = requests.HTTPError(f"{y.status_code} geçici", response=y)
                if d < _denemeler - 1:
                    bekle = min(2 ** d * 3, 20)
                    print(f"  [istek] {y.status_code} geçici — {bekle}sn sonra yeniden "
                          f"({d + 1}/{_denemeler})", flush=True)
                    _t.sleep(bekle)
                    continue
            return y
        except requests.RequestException as h:   # ağ kopması da geçicidir
            son = h
            if d < _denemeler - 1:
                bekle = min(2 ** d * 3, 20)
                print(f"  [istek] ağ hatası ({str(h)[:50]}) — {bekle}sn sonra yeniden "
                      f"({d + 1}/{_denemeler})", flush=True)
                _t.sleep(bekle)
    raise son


import bridge
import gorsel_kaynak


PANEL_KOK = Path(__file__).parent
SES_KLASORU = PANEL_KOK / "ses_ciktilari"
GECICI_KLASOR = PANEL_KOK / "gecici_video"
CIKTI_KLASOR = PANEL_KOK / "shorts_ciktilari"

PEXELS_ARAMA_URL = "https://api.pexels.com/videos/search"
HEDEF_GENISLIK = 1080
HEDEF_YUKSEKLIK = 1920
# 7 Eki: CB'de 15 Eyl'den beri olan kapı Akasha'ya taşındı. Akasha'da yoktu;
# canlı denemede Wikimedia 706×834'lük bir görsel döndürdü — 1080×1920'a
# şişince bulanıklaşıyor, zoom 1.35'te iyice dağılıyor.
ASGARI_GORSEL_GENISLIK = 800
ASGARI_GORSEL_YUKSEKLIK = 1000
KLIP_SAYISI = 3          # 5→3: tutarlılık (viral referans tek-özne mantığı)
# 19 Ara — TEMPO. Yukarıdaki sabit 3 artık yalnız ESKİ YOL (yedek / trailer) için.
# ÖLÇÜM (19 tamamlanan koşu): video medyan 34,6 sn, klip başına medyan 11,8 sn,
# yalnız 2 geçiş; ffmpeg scene>0,3 ile 6 videonun 5'inde 0 kesme. İzleyici
# ortalama 4,6 sn izleyip çıkıyor (680 dk / 8847 izlenme) — yani ortalama
# izleyici videonun İKİNCİ görüntüsünü hiç görmüyor.
# Yeni kural: klip sayısı SÜREYE göre (klip başına ~4-5 sn; en az 5, en çok 8),
# ilk klip = hook, en çok 3 sn. Klip sınırları cümle/yan cümle sınırına yaslanır
# ve her klibin arama kelimesi O ANDA SÖYLENEN sözden üretilir (bkz klip_plani,
# sahne_sorgulari_uret). Video süresi DEĞİŞMEZ (ses belirler, ~30-35 sn).
KLIP_ASGARI = 5
KLIP_AZAMI = 8
KLIP_HEDEF_SN = 4.6           # 34,6 sn → 8 klip · 30 sn → 7 klip · 24 sn → 5 klip
HOOK_KLIP_ASGARI_SN = 2.2
HOOK_KLIP_AZAMI_SN = 3.0
SLOT_ASGARI_SN = 2.8          # hook dışı klip bundan kısa olmasın (göz yorulur)
SLOT_AZAMI_SN = 6.5
ISTEK_ZAMAN_ASIMI = 30
INDIRME_ZAMAN_ASIMI = 90

# 26 Haz kalite paketi:
CROSSFADE_SN = 0.45      # klipler arası yumuşak geçiş (meditatif akış)
# 19 Ara: 0,45 → 0,18. 0,45 sn'lik erime 12 sn'lik klipte %4'tü; 4,5 sn'lik
# klipte %10'u eder ve her geçiş "çift pozlama" gibi görünür. 0,18 sn hâlâ
# yumuşak (sert kesme değil, kanalın sakin tonu korunur) ama göz bunu KESME
# olarak algılar. Yukarıdaki satır tarihçe için duruyor; geçerli değer bu.
CROSSFADE_SN = 0.18
VIDEO_CRF = "20"         # 23→20: daha net kaynak (YouTube yeniden-kodlamasına dayanıklı)
# Sinematik/mistik renk grade + vignette + çok hafif film grain (spiritüel atmosfer).
# ffmpeg yerleşik filtreler — font/dış bağımlılık yok, GH Actions'ta güvenli.
CINEMATIC_GRADE = (
    "eq=contrast=1.05:saturation=1.10:gamma=0.98,"
    "colorbalance=rm=0.04:bm=-0.04:rs=0.02:bs=-0.03,"
    "vignette=PI/5,"
    "noise=alls=4:allf=t"
)

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

# Altyazı artık ASS dosyasında stilli geliyor (sarı keyword highlight).
# force_style GEREKMİYOR — ASS kendi [V4+ Styles] bloğunu taşır.

KEYWORD_SISTEM_PROMPTU = """You output ONLY a JSON array of exactly 3 short
visual stock-footage search queries (1–4 English words each) for a viral
YouTube Short in the SPIRITUAL / JUNG / SUFI / MYSTICAL / MEDITATION niche
(Turkish channel "Aydınlanmanın Doruk Noktası"), IN NARRATIVE ORDER.

═══ TEMA EVRENİ (ZORUNLU) ═══
Bu kanalın görsel dünyası: meditasyon, doğa, gökyüzü, yıldız, ay, gün doğumu/
batımı, mum ışığı, sis, dağ silüeti, sakin deniz/göl, yapraklar, kuş uçuşu,
gölge, ışık huzmesi, eski kitap, Buddha/derviş silüeti, sema/sufi figürü,
yoga/lotus pozu, kapalı göz/yüz, su damlası, dua eli, mandala, kristal,
karanlık → ışık geçişi, orman güneşi, çay/buhar.

═══ HARD RULE — TEMA SADAKATİ ═══
Her senaryo bir KAVRAM anlatır (ego, gölge, anlam, teslimiyet, bireyleşme,
çakra, sinkroniste, vd.). Bu kavramı bilinçaltı görsel metaforla bağla.

- Query 1 = ana DUYGU/AKSİYON görseli (meditasyon, dua, düşünen yüz, kapalı
  göz, lotus pose). Soyut kavram (ego, gölge) değil — onu temsil eden HUMAN
  veya DOĞA görseli.
- Query 2 = ATMOSFER/DOĞA (gün doğumu, sis, dağ silüeti, yıldızlı gökyüzü,
  mum, ay, sakin deniz, orman güneşi).
- Query 3 = SEMBOL/DETAY (mandala kapatma, su damlası, ışık huzmesi, eski
  kitap sayfası, çay buharı, mum alevi, yaprak düşüşü).

═══ YASAKLAR ═══
- ASLA: ofis, laptop, beyaz tahta, post-it, plaza, takım elbise, market,
  AVM, telefon ekranı, çocuk oyuncağı, sanat stüdyosu, boş oda, mutfak,
  spor, kahve dükkanı, dans kulübü.
- ASLA Query 1 olarak "blank canvas" / "empty room" / "abstract texture" /
  "fresh perspective" gibi soyut/zayıf eşleşmeler.
- Yakın çekim insan yüzü > geniş peyzaj. Hareket > durağan.

═══ KOMBİNASYON ÖRNEKLERİ ═══
- Mucizeler Kursu — anlam:
  ["woman meditation eyes closed", "golden sunrise mountain", "candle flame slow"]
- Carl Jung — gölge:
  ["man silhouette mirror", "dark forest light beam", "shadow on wall flicker"]
- Tao — boşluk:
  ["lotus position water", "still mountain lake", "single leaf falling"]
- Sufi — teslimiyet:
  ["whirling dervish slow", "stars night sky", "hand reaching light"]
- Çakra — enerji:
  ["yoga lotus sunrise", "energy light spine", "mandala painting closeup"]

İngilizce yaz (Pexels EN arar) ama TEMA spiritüel/mistik olsun.
"""


# ---------------------------------------------------------------------------
# Yardımcılar
# ---------------------------------------------------------------------------
def _adim(numara: int, mesaj: str) -> None:
    print(f"\n[montajcı · adım {numara}] {mesaj}", flush=True)


def _alt(mesaj: str) -> None:
    print(f"   ↳ {mesaj}", flush=True)


def _jamendo_anahtarini_oku() -> str:
    """Jamendo client_id — varsa müzik devreye girer, yoksa graceful skip.
    SADECE JAMENDO_CLIENT_ID arar. Pixabay key Jamendo'da geçersiz."""
    if os.environ.get("JAMENDO_CLIENT_ID"):
        return os.environ["JAMENDO_CLIENT_ID"]
    env = PANEL_KOK / ".env"
    if env.exists():
        for satir in env.read_text(encoding="utf-8").splitlines():
            if satir.startswith("JAMENDO_CLIENT_ID="):
                return satir.split("=", 1)[1].strip().strip('"').strip("'")
    return ""  # yoksa müzik atlanır


JAMENDO_URL = "https://api.jamendo.com/v3.0/tracks/"
MUZIK_SES_DB = "-22dB"  # arka plan TTS'in altında kalsın (yalnız ESKİ karışım yolu)
# 19 Ara — SES KARIŞIMI. Eski zincir: volume=-22dB + amix (normalize açık).
# ÖLÇÜM: amix varsayılanı iki girdiyi de 1/2'ye böler → anlatıcı 6,1 dB kısılıyor
# (sentetik: -31,5 → -37,6 dB); yayındaki 6 video -19,6 ile -26,1 LUFS arası
# (6,5 LU fark), müzik konuşmanın 20-25 dB altında yani pratikte duyulmuyor.
# Yeni zincir (ses_mux): anlatıcıya DOKUNULMAZ (amix normalize=0), müzik
# anlatıcının ölçülen seviyesine göre ayarlanır + konuşurken kısılır
# (sidechaincompress), çıkış iki geçişli loudnorm ile -14 LUFS / -1,5 dBTP.
CIKIS_LUFS = -14.0
CIKIS_TP = -1.5
CIKIS_LRA = 11.0
MUZIK_ALT_LU = 11.0      # müzik yatağı anlatıcının 11 LU altında (sus payında)
                         # + konuşma sırasında sidechain ~6 dB daha kısar.
                         # ÖLÇÜM (gerçek Leda sesi + 28 sn'lik ped): konuşurken
                         # anlatıcı − müzik ≈ 17-18 dB, sus payında ≈ 11 dB.
                         # 15 LU denendi: konuşurken 21,7 dB çıktı = eski
                         # zincirdeki "duyulmuyor" seviyesi; o yüzden 11.

# 7 Ağu 2026 — EMRE TALİMATI: "hareketli müzik koyma, mistik ya da ney olsun".
# Eskiden arama görsel anahtar kelimesinden türetiliyordu ("prayer ambient" gibi)
# ve tempolu parçalar gelebiliyordu. Artık SABİT mistik havuz + speed=verylow.
# Havuz canlı Jamendo testiyle doğrulandı (CC-BY + verylow filtresinde sonuç veren
# terimler; "ney"/"sufi"/"tibetan bowl" CC-BY havuzunda sonuç DÖNDÜRMÜYOR).
# Havuz canlı ölçümle seçildi: her terim için "verylow tempo + ticari kullanıma
# açık (ccnc=false)" parça sayısı sayıldı, sonuç VERENLER alındı. Çok sonuç veren
# terimler başta (çeşitlilik). NOT: "ney"/"sufi"/"tibetan bowl" Jamendo'nun
# ticari-uygun havuzunda parça DÖNDÜRMÜYOR — mistik/drone tonu bunların yerini tutuyor.
MISTIK_ARAMALAR = [
    "drone ambient",      # 8 parça / 5 sanatçı — en zengin
    "meditation ambient", # 6 parça
    "yoga ambient",       # 3 parça
    "sacred ambient",     # 2 parça
    "calm drone",         # 2 parça
    "spiritual ambient", "mystical", "zen meditation", "healing ambient",
]
# 20 Tem telif dersi: bu parça (Adrev claim) Akasha videosunu dünya genelinde
# bloklatmıştı ve HÂLÂ arama sonuçlarında ilk sırada çıkıyor — asla seçilmesin.
MUZIK_KARA_LISTE = ("heart chakra", "macroform")

# 19 Ara — MÜZİK ÇEŞİTLİLİĞİ. ÖLÇÜM (29 Kas–19 Ara, müzikli 67 video):
# 'Blissful Sky — AudioSphere' 42/67 (%63); son 19 koşuda 13. Sebep: her arama
# terimi `order=relevance` + sabit `tags=meditation+ambient` ile AYNI ilk 5
# parçayı döndürüyor, seçim de o ilk 5'ten yapılıyordu; daha önce ne
# kullanıldığı hiçbir yerde tutulmuyordu.
# Düzeltme: (1) muzik_gecmisi.json — son MUZIK_TEKRAR_YASAK videoda kullanılan
# parça seçilmez; (2) havuz ilk 5 değil, lisans süzgecinden geçen TÜM sonuçlar;
# (3) dar etiket az taze parça verirse `fuzzytags` (VEYA'lı etiket) ile havuz
# genişletilir; (4) ccnd=true (türev yasak) parça ARTIK HİÇ seçilmez — müziği
# videoya döşemek türev eserdir; 19 koşunun 3'ünde 'Mystical Sphere' (ccnd=true)
# kullanılmıştı.
# Aşağıdaki ek terimler Jamendo'da CANLI SAYILAMADI (yerelde client_id yok);
# sonuç vermezse döngü sıradaki terime geçer, eski terimler aynen duruyor.
MISTIK_ARAMALAR_EK = ["ambient piano", "calm piano", "relaxing flute",
                      "oriental ambient", "new age relaxation", "soft pads"]
# ("chillout" bilerek YOK: vuruşlu parça getirebilir; 7 Ağu talimatı "hareketli
#  müzik koyma". speed=verylow süzgeci geniş etikette de aynen duruyor.)
MUZIK_GENIS_ETIKET = "meditation+ambient+relaxation+newage+piano+flute"
MUZIK_GECMIS_DOSYA = PANEL_KOK / "muzik_gecmisi.json"
MUZIK_TEKRAR_YASAK = 10      # son 10 videonun parçası yeniden seçilmez
MUZIK_GECMIS_AZAMI = 40
_SON_MUZIK: dict = {}        # jamendo_muzik_indir'in son seçtiği parça (main yazar)


def muzik_gecmisi_oku() -> list[dict]:
    """Son kullanılan parçalar (eski → yeni). Dosya yok/bozuksa boş liste."""
    try:
        if not MUZIK_GECMIS_DOSYA.exists():
            return []
        ham = json.loads(MUZIK_GECMIS_DOSYA.read_text(encoding="utf-8"))
        liste = ham.get("parcalar", []) if isinstance(ham, dict) else ham
        return [k for k in (liste or []) if isinstance(k, dict) and k.get("id")]
    except Exception as h:
        print(f"   ↳ müzik geçmişi okunamadı ({str(h)[:60]}) — boş sayıldı")
        return []


def muzik_gecmisine_yaz(parca: dict) -> None:
    """Seçilen parçayı geçmişe ekler (atomik). Hata videoyu durdurmaz."""
    try:
        if not parca or not parca.get("id"):
            return
        liste = [k for k in muzik_gecmisi_oku() if str(k.get("id")) != str(parca["id"])]
        liste.append({**parca, "t": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        govde = {"aciklama": "montajci.py muzik gecmisi — son 10 parca tekrar secilmez; "
                             "son kayit = son videonun muzigi (atif icin)",
                 "parcalar": liste[-MUZIK_GECMIS_AZAMI:]}
        gecici = MUZIK_GECMIS_DOSYA.with_suffix(".json.tmp")
        gecici.write_text(json.dumps(govde, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(gecici, MUZIK_GECMIS_DOSYA)
    except Exception as h:
        print(f"   ↳ müzik geçmişi yazılamadı ({str(h)[:60]})")


def _muzik_kimlik(tr: dict) -> str:
    return f"jamendo:{tr.get('id')}"


def jamendo_muzik_indir(arama: str, hedef_mp3: Path, client_id: str,
                        tekrar_serbest: bool = False) -> bool:
    """
    Jamendo'dan arka plan müziği indir — MİSTİK, YAVAŞ, TİCARİ KULLANIMA AÇIK.

    7 Ağu 2026 — üç ayrı kök sorun düzeltildi (hepsi canlı API testiyle kanıtlı):
    1) Emre talimatı: "hareketli müzik koyma, mistik/ney olsun" → `speed=verylow`
       + sabit MISTIK_ARAMALAR havuzu (eskiden görsel anahtar kelimesinden
       türetiliyordu, "prayer ambient" gibi tempolu parça getirebiliyordu).
    2) 🔴 `license_ccby` ve `duration_between` parametreleri Jamendo tarafından
       TANINMIYOR — API "not recognized" uyarısı döndürüyor. Yani 20 Tem'de telif
       koruması diye eklenen filtre AYLARDIR HİÇ ÇALIŞMAMIŞ. Doğru yazım
       `durationbetween`; lisans filtresi ise API'de yok → sonuç KOD İÇİNDE süzülüyor.
    3) Lisans gerçeği: parçaların çoğu `ccnc=true` (ticari kullanım YASAK). Kanal
       monetize hedeflediği için bunlar kullanılamaz. Artık yalnız ccnc=false
       (ticari serbest) parçalar kabul ediliyor; ccnd=false tercih ediliyor.
    """
    if not client_id:
        return False

    def _sorgu(tags: str | None, fuzzy: str | None = None):
        p = {
            "client_id": client_id, "format": "json", "limit": 30,
            "audioformat": "mp31", "search": arama,
            "durationbetween": "25_180",          # DİKKAT: alt çizgisiz (API böyle istiyor)
            "include": "musicinfo+licenses",      # lisans süzmek için şart
            "order": "relevance",                 # "random" GEÇERSİZ (20 Tem dersi)
            "speed": "verylow",                   # 7 Ağu: hareketli müzik YASAK
        }
        if tags:
            p["tags"] = tags
        if fuzzy:
            p["fuzzytags"] = fuzzy            # 19 Ara: VEYA'lı etiket (havuz genişler)
        r = requests.get(JAMENDO_URL, params=p, timeout=ISTEK_ZAMAN_ASIMI)
        r.raise_for_status()
        return (r.json() or {}).get("results") or []

    def _uygun(tracks):
        """Ticari kullanıma açık + kara listede olmayan parçalar."""
        temiz = []
        for tr in tracks:
            ad = f"{tr.get('name','')} {tr.get('artist_name','')}".lower()
            if any(k in ad for k in MUZIK_KARA_LISTE):
                continue
            lic = tr.get("licenses") or {}
            # 19 Ara (denetim): KAPALI-VARSAYILAN lisans süzgeci. Ölçüm: 'licenses'
            # alanı boş gelen parça ve ccsa=true (ShareAlike — videonun da aynı
            # lisansla paylaşılmasını ister) parça SEÇİLİYORDU; d_e2e muzikli
            # koşusunda BY-SA parça videoya döşendi. Artık: lisans sözlüğü yoksa
            # ya da ccnc/ccnd anahtarı eksikse RED; ccsa=true RED; license_ccurl
            # varsa yalnız '/licenses/by/' (CC BY) kabul.
            if not isinstance(lic, dict) or "ccnc" not in lic or "ccnd" not in lic:
                continue
            # ccnc=true → NonCommercial → monetize edilen kanalda KULLANILAMAZ
            if str(lic.get("ccnc", "")).lower() != "false":
                continue
            # 19 Ara: ccnd=true → NoDerivatives. Müziği videoya döşemek türev
            # eserdir; eskiden yalnız "tercih edilmiyordu", artık hiç seçilmez.
            if str(lic.get("ccnd", "")).lower() != "false":
                continue
            if str(lic.get("ccsa", "")).lower() == "true":
                continue
            _url = str(tr.get("license_ccurl") or "").lower()
            if _url and "/licenses/by/" not in _url:
                continue
            if not (tr.get("audio") or tr.get("audiodownload")):
                continue
            temiz.append(tr)
        return temiz

    try:
        # 1) dar (mistik tag'li) → 2) gevşek (tag'siz) — ikisi de lisans süzgecinden geçer
        # (19 Ara öncesi seçim notu, tarihçe için:)
        # ccnd=false (türev serbest) olanlar öncelikli; tekdüzelik olmasın diye ilk 5'ten rastgele
        # 19 Ara: araya 1b) geniş VEYA'lı etiket girdi; seçim artık "ilk 5'ten
        # rastgele" değil, GEÇMİŞTE OLMAYAN tüm uygun parçalardan rastgele.
        import random as _random
        gecmis = muzik_gecmisi_oku()
        yasak = {str(k.get("id")) for k in gecmis[-MUZIK_TEKRAR_YASAK:]}

        def _taze(liste):
            return [a for a in liste if _muzik_kimlik(a) not in yasak]

        adaylar = _uygun(_sorgu("meditation+ambient"))
        if len(_taze(adaylar)) < 3:
            try:
                gorulen = {a.get("id") for a in adaylar}
                adaylar += [a for a in _uygun(_sorgu(None, MUZIK_GENIS_ETIKET))
                            if a.get("id") not in gorulen]
            except (requests.RequestException, ValueError) as _h:
                print(f"   ↳ Jamendo geniş etiket atlandı: {str(_h)[:60]}")
        if not adaylar:
            adaylar = _uygun(_sorgu(None))
        if not adaylar:
            print(f"   ↳ Jamendo: '{arama}' için ticari-uygun mistik parça bulunamadı")
            return False

        havuz = _taze(adaylar)
        if not havuz:
            if not tekrar_serbest:
                # Bu terimin tüm parçaları son videolarda kullanılmış → çağıran
                # sıradaki terimi denesin (tek parçaya yığılma böyle kırılıyor).
                print(f"   ↳ Jamendo: '{arama}' → {len(adaylar)} uygun parçanın hepsi "
                      f"son {MUZIK_TEKRAR_YASAK} videoda kullanılmış, sıradaki terim")
                return False
            # Son tur: hiçbir terim taze parça vermedi → EN ESKİ kullanılanı al
            # (müziksiz video, tekrar eden müzikten kötü).
            sira = {str(k.get("id")): i for i, k in enumerate(gecmis)}
            havuz = sorted(adaylar, key=lambda a: sira.get(_muzik_kimlik(a), -1))[:1]
            print(f"   ↳ Jamendo: taze parça yok → en eski kullanılan yeniden seçildi")
        sec = _random.choice(havuz)

        mp3_url = sec.get("audio") or sec.get("audiodownload")
        indir = istek_yap(mp3_url, stream=True, timeout=INDIRME_ZAMAN_ASIMI)
        indir.raise_for_status()
        with open(hedef_mp3, "wb") as f_out:
            for parca in indir.iter_content(chunk_size=1 << 15):
                f_out.write(parca)
        lic = sec.get("licenses") or {}
        print(f"   ↳ Müzik: '{sec.get('name','?')[:40]}' — {sec.get('artist_name','?')[:20]} "
              f"(ticari:✓ ccnd={lic.get('ccnd')}) · havuz {len(havuz)} taze / {len(adaylar)} uygun")
        _SON_MUZIK.clear()
        _SON_MUZIK.update({
            "id": _muzik_kimlik(sec), "ad": str(sec.get("name", ""))[:80],
            "sanatci": str(sec.get("artist_name", ""))[:60],
            "lisans": str(sec.get("license_ccurl", ""))[:120],
            "url": str(sec.get("shareurl", ""))[:160], "arama": arama,
        })
        return True
    except (requests.RequestException, KeyError, ValueError, OSError) as e:
        print(f"   ↳ Jamendo müzik indirilemedi: {e}")
        return False


# Geriye-uyum alias'ları (eski çağrılar kırılmasın)
_pixabay_anahtarini_oku = _jamendo_anahtarini_oku
pixabay_muzik_indir = jamendo_muzik_indir


def _pexels_anahtarini_oku() -> str:
    if os.environ.get("PEXELS_API_KEY"):
        return os.environ["PEXELS_API_KEY"]
    env = PANEL_KOK / ".env"
    if env.exists():
        for satir in env.read_text(encoding="utf-8").splitlines():
            if satir.startswith("PEXELS_API_KEY="):
                return satir.split("=", 1)[1].strip().strip('"').strip("'")
    raise RuntimeError(
        "PEXELS_API_KEY .env dosyasında veya environment'ta yok. "
        "https://www.pexels.com/api adresinden ücretsiz al."
    )


def _en_son_dosya(klasor: Path, desen: str) -> Path:
    adaylar = sorted(klasor.glob(desen), key=lambda p: p.stat().st_mtime, reverse=True)
    if not adaylar:
        raise FileNotFoundError(f"Bulunamadı: {klasor}/{desen}")
    return adaylar[0]


def _ffmpeg_calistir(args: list[str], cwd: str | None = None) -> None:
    sonuc = subprocess.run(
        [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *args],
        capture_output=True,
        text=True,
        cwd=cwd,
    )
    if sonuc.returncode != 0:
        raise RuntimeError(f"ffmpeg hata: {sonuc.stderr.strip()}")

# --- 29 Eki: HOOK PARLAKLIGI -------------------------------------------------
# OLCUM (31 Akasha videosu, kucuk resim YAVG'si x hook QC skoru):
#     skor <=4 (hepsi PRIVATE): medyan 40  araligi   5-58
#     skor  =5                : medyan 128 araligi  69-172
#     skor >=6                : medyan 128 araligi  69-158
# TEK BIR ORTUSME YOK: dusen her videonun karesi 59'un ALTINDA, gecen her
# videonunki 69'un USTUNDE. Hook QC'nin "dark / dimly lit / lacks visual
# intrigue" gerekcesi olculebilir bir buyuklukmus.
HOOK_PARLAKLIK_TABANI = 75.0   # bu YAVG'nin altindaki hook yukseltilir
HOOK_PARLAKLIK_AZAMI_ARTIS = 0.20   # eq=brightness tavani (~51 seviye)
# 19 Ara: hook disi klipler icin taban + secim asamasi karanlik kapisi.
DIGER_PARLAKLIK_TABANI = 55.0   # hook disi klip bunun altindaysa yukseltilir
ADAY_KARANLIK_RED = 30.0        # onizleme karesi bunun altindaki aday secilmez
ADAY_KARANLIK_RED_HOOK = 45.0   # hook adayi icin daha siki (29 Eki olcumu: dusen
                                # her hook karesi 59'un altindaydi)


def _klip_parlaklik(klip: Path, sure: float = 2.0, baslangic: float = 0.0) -> float:
    """Klibin ilk saniyelerinin ortalama YAVG'si (0-255). Olculemezse -1.
    19 Ara: `baslangic` — klibin kullanilan bolumu 0'dan baslamiyorsa (ayni
    klibin farkli bolumu) olcum o bolumden alinir."""
    try:
        sonuc = subprocess.run(
            [FFMPEG, "-hide_banner", "-loglevel", "info",
             *(["-ss", f"{baslangic:.2f}"] if baslangic > 0.05 else []),
             "-t", f"{sure:.1f}",
             "-i", str(klip), "-vf",
             "scale=240:-2,format=yuv420p,signalstats,"
             "metadata=print:key=lavfi.signalstats.YAVG",
             "-f", "null", "-"],
            capture_output=True, text=True, timeout=60)
        degerler = [float(p.split("=")[1]) for p in sonuc.stderr.split()
                    if p.startswith("lavfi.signalstats.YAVG=")]
        return sum(degerler) / len(degerler) if degerler else -1.0
    except Exception:
        return -1.0


def _grade(hook: bool, olculen_parlaklik: float = -1.0) -> str:
    """Hook klibi icin vignette'siz + gerekirse parlaklik yukseltilmis grade.

    OLCUM (duz gri kaynak, 29 Eki): tam grade parlakligin ~%22'sini yiyor ve
    bunun neredeyse tamami VIGNETTE. 85 YAVG'lik bir klip grade sonrasi 66,5'e
    dusuyor — yani hook QC'nin dusurdugu banda. Vignette'siz 81,4'te kaliyor.
    Mistik ton 2. ve 3. klipte aynen kaliyor; yalniz ILK klip korunuyor.
    """
    if not hook:
        # 19 Ara — HOOK DISI KARANLIK KLIP. Parlaklik tabani yalniz 1. klibe
        # uygulaniyordu; 2. ve sonraki kliplere vignette (parlakligin ~%22'si)
        # biniyordu. OLCUM: hook disi 38 klibin 6'si ham <40/255 (kosu
        # 50398915928 #3 = 18/255); BEAs34ngWk4'te karelerin %33'u YAVG<25,
        # video neredeyse siyah karede bitiyor. Artik hook disi klip
        # DIGER_PARLAKLIK_TABANI altindaysa vignette kalkar + parlaklik
        # yukseltilir. Taban hook'tan dusuk: mistik ton korunur, siyah ekran
        # olmaz. (Asil onlem secimde: karanlik aday hic indirilmez.)
        if 0 <= olculen_parlaklik < DIGER_PARLAKLIK_TABANI:
            grade = CINEMATIC_GRADE.replace("vignette=PI/5,", "")
            eksik = (DIGER_PARLAKLIK_TABANI - olculen_parlaklik * 0.96) / 255.0
            artis = max(0.0, min(HOOK_PARLAKLIK_AZAMI_ARTIS, eksik))
            if artis > 0.005:
                grade = f"eq=brightness={artis:.3f},{grade}"
            return grade
        return CINEMATIC_GRADE
    grade = CINEMATIC_GRADE.replace("vignette=PI/5,", "")
    if 0 <= olculen_parlaklik < HOOK_PARLAKLIK_TABANI:
        # Vignette'siz grade parlakligin ~%4'unu aliyor; hedefe ona gore bas.
        eksik = (HOOK_PARLAKLIK_TABANI - olculen_parlaklik * 0.96) / 255.0
        artis = max(0.0, min(HOOK_PARLAKLIK_AZAMI_ARTIS, eksik))
        if artis > 0.005:
            grade = f"eq=brightness={artis:.3f},{grade}"
    return grade



# ---------------------------------------------------------------------------
# Adımlar
# ---------------------------------------------------------------------------
_DAMGA_RE = re.compile(r"_(\d{8}_\d{6})\.")


def _damga(yol: Path) -> str:
    eslesme = _DAMGA_RE.search(yol.name)
    if not eslesme:
        raise RuntimeError(f"Dosya adında zaman damgası yok: {yol.name}")
    return eslesme.group(1)


def en_son_seslendirmeyi_al() -> tuple[Path, Path, Path, float]:
    """En son MP3'ü + AYNI damgalı senaryo TXT + altyazı SRT eşleştirir."""
    mp3 = _en_son_dosya(SES_KLASORU, "seslendirme_*.mp3")
    damga = _damga(mp3)
    txt = SES_KLASORU / f"senaryo_{damga}.txt"
    ass = SES_KLASORU / f"altyazi_{damga}.ass"
    if not txt.exists():
        raise FileNotFoundError(
            f"MP3 ile eşleşen senaryo yok: {txt.name} (damga {damga})"
        )
    if not ass.exists():
        raise FileNotFoundError(
            f"MP3 ile eşleşen ASS altyazı yok: {ass.name} (damga {damga})"
        )
    sure = MP3(mp3).info.length
    return mp3, txt, ass, sure


_KEYWORD_YEDEK = ['misty mountain at dawn', 'candle flame in darkness', 'starry night sky', 'calm ocean reflection', 'sunlight through forest', 'golden abstract bokeh', 'flowing water meditation', 'sacred geometry mandala', 'fog over mountains', 'soft clouds time lapse']


def keywordleri_uret(senaryo: str) -> list[str]:
    try:
        # (Kaldırılan satırın eski notu, tarihçe için:)
        # Her videoda FARKLI görsel açıya yönlendir → Pexels'te aynı klipler tekrar etmesin
        # 19 Ara: senaryodan BAĞIMSIZ rastgele "görsel açı" dayatması KALDIRILDI
        # ("bu sefer görselleri 'su ve yansımalar' yönüne kaydır" gibi 12 açıdan
        # biri random.choice ile seçiliyordu). ÖLÇÜM: 57 arama kelimesinin 22'si
        # su temalı; görsel anlatılan cümleyle bağını kaybediyordu. Bu işlev
        # artık yalnız ESKİ YOL (yedek); asıl yol sahne_sorgulari_uret().
        yanit = bridge.gemini_metin_uret(
            prompt=(f"Script:\n{senaryo}\n\nHer 3 keyword birbirinden farklı olsun ve "
                    f"senaryoda SÖYLENEN şeyi göstersin (sırayla: açılış, orta, kapanış)."),
            sistem_promptu=KEYWORD_SISTEM_PROMPTU,
            sicaklik=0.6,
            max_token=512,
        )
        eslesme = re.search(r"\[.*?\]", yanit, re.DOTALL)
        if not eslesme:
            raise RuntimeError(f"Keyword çıkışı JSON dizi değil:\n{yanit}")
        keywords = json.loads(eslesme.group(0))
        if not isinstance(keywords, list) or len(keywords) != KLIP_SAYISI:
            raise RuntimeError(
                f"Tam {KLIP_SAYISI} keyword bekleniyordu, gelen: {keywords!r}"
            )
        return [str(k).strip() for k in keywords]
    except Exception as _h:
        import random as _r
        print(f"[montajci] keyword Gemini düştü ({str(_h)[:90]}) → niş yedek keyword", flush=True)
        return _r.sample(_KEYWORD_YEDEK, KLIP_SAYISI)


# ---------------------------------------------------------------------------
# 19 Ara — KLİP PLANI: süreye göre klip sayısı + cümleye bağlı arama kelimeleri
# ---------------------------------------------------------------------------
SAHNE_SISTEM_PROMPTU = """You plan the stock footage for a Turkish YouTube Short
in the SPIRITUAL / PHILOSOPHY / PSYCHOLOGY niche (channel "Aydınlanmanın Doruk
Noktası"). You receive the full narration and a numbered list of SEGMENTS: the
exact words spoken while ONE clip is on screen, in order.

Return ONLY one JSON object, nothing else:
{"kanca": "<Turkish on-screen hook, 2-5 words>", "sorgular": ["<query 1>", "<query 2>", ...]}

═══ "sorgular" ═══
Exactly one English Pexels video search query (2-4 words) per segment, IN ORDER.
- Each query must PICTURE WHAT IS BEING SAID IN ITS OWN SEGMENT: the concrete
  person, action, object or nature image named or clearly implied by those
  words. If the segment is abstract, use the visual metaphor the sentence itself
  uses (muddy water, a mask, a mirror, a door). Only if there is none: a calm
  nature / light image that fits the FEELING of that segment.
- Query 1 is the HOOK: a CLOSE-UP of a REAL PERSON doing or feeling what the
  first words say (waking up in bed, hand on chest, eyes opening, a face deep
  in thought, hands trembling). Bright, clear subject. NEVER a landscape, NEVER
  abstract, NEVER an object.
- All queries must be DIFFERENT from each other (different subject, not the
  same scene reworded). Two segments of the same sentence get two different
  images of the same idea.
- Only things a camera can really film. Prefer people (faces, hands, walking,
  sitting, breathing) and movement (water flowing, leaves, flame, clouds, rain)
  over static scenery.
- Named thinkers and books (Jung, Lao Tzu, Rumi, Marcus Aurelius, A Course in
  Miracles…) do not exist as stock video: picture the IDEA, not the person.
  No statues, busts, book pages, manuscripts, paintings.
- FORBIDDEN: office, laptop, phone or computer screen, whiteboard, suit,
  shopping, kitchen, sport, party, toys, cartoons, animation, text, logos,
  abstract 3D shapes, "blank canvas", "empty room", "abstract texture".
- The world of this channel: quiet faces, closed eyes, hands, prayer, walking
  alone, water, rain on glass, mist, forest light, sunrise, candle, stars,
  moon, mountains, old doors, windows, tea steam, birds.

═══ "kanca" ═══
A 2-5 word TURKISH phrase shown big on the first frame for ~2.5 seconds.
- It must make the viewer curious about THIS script and speak to the viewer
  ("sen" dili).
- It must NOT be the opening words of the narration (subtitles already show
  them) — say the promise or the question behind the script instead.
- No name of a person or book, no numbers, no quotation marks, no emoji, no
  hashtag, no final period. Correct Turkish spelling with Turkish letters.
- Example: narration opens "Sabah uyandığında unuttuğunu sandığın rüyalar…"
  → kanca "Rüyaların seni bekliyor".
"""

_CUMLE_BOL_RE = re.compile(r"(?<=[.!?…])\s+")
_YAN_CUMLE_SON = (",", ";", ":", "—", "–")


def _cumlelere_bol(senaryo: str) -> list[str]:
    return [c.strip() for c in _CUMLE_BOL_RE.split(senaryo.strip()) if c.strip()]


def _ass_sn(t: str) -> float:
    saat, dk, sn = t.strip().split(":")
    return int(saat) * 3600 + int(dk) * 60 + float(sn)


def ass_kelime_zamanlari(ass_yolu: Path) -> list[tuple[float, float]]:
    """ASS'teki her altyazı kelimesinin (başlangıç, bitiş) saniyesi. Bir
    Dialogue satırının süresi içindeki kelimelere eşit bölünür (seslendirici de
    blok içini böyle dağıtıyor). Üst-orta hook satırı (\\an8) sayılmaz."""
    zamanlar: list[tuple[float, float]] = []
    for satir in Path(ass_yolu).read_text(encoding="utf-8", errors="replace").splitlines():
        if not satir.startswith("Dialogue:"):
            continue
        parca = satir.split(",", 9)
        if len(parca) < 10 or "\\an8" in parca[9]:
            continue
        try:
            bas, bit = _ass_sn(parca[1]), _ass_sn(parca[2])
        except (ValueError, IndexError):
            continue
        metin = re.sub(r"\{[^}]*\}", "", parca[9]).replace("\\N", " ").replace("\\n", " ")
        kelimeler = metin.split()
        if not kelimeler or bit <= bas:
            continue
        adim = (bit - bas) / len(kelimeler)
        for i in range(len(kelimeler)):
            zamanlar.append((bas + i * adim, bas + (i + 1) * adim))
    zamanlar.sort()
    return zamanlar


def senaryo_kelime_zamanlari(senaryo: str, ass_yolu: Path | None,
                             sure_sn: float) -> tuple[list[str], list[tuple[float, float]]]:
    """Senaryodaki her kelimenin söylendiği an. Önce ASS'ten (gerçek altyazı
    zamanları); ASS okunamazsa ya da kelime sayısı tutmuyorsa (ör. altyazı
    biçimi değişti) harf sayısıyla orantılı dağıtım — asla istisna yükseltmez."""
    kelimeler = senaryo.split()
    n = len(kelimeler)
    if n == 0:
        return [], []
    az: list[tuple[float, float]] = []
    try:
        if ass_yolu is not None:
            az = ass_kelime_zamanlari(ass_yolu)
    except Exception as h:
        print(f"[montajci] ASS zamanları okunamadı ({str(h)[:70]}) → orantılı dağıtım", flush=True)
        az = []
    if az and 0.7 * n <= len(az) <= 1.4 * n and az[-1][1] <= sure_sn + 3.0:
        m = len(az)
        return kelimeler, [az[min(m - 1, int(i * m / n))] for i in range(n)]
    # Yedek: harf sayısıyla orantılı (noktalama sonrası küçük duraklama payı)
    agirlik = [len(k) + (4 if k[-1:] in ".!?…" else 2 if k[-1:] in _YAN_CUMLE_SON else 0) + 1
               for k in kelimeler]
    toplam = float(sum(agirlik)) or 1.0
    zam, t = [], 0.0
    for a in agirlik:
        d = sure_sn * a / toplam
        zam.append((t, t + d))
        t += d
    return kelimeler, zam


def klip_plani(senaryo: str, ass_yolu: Path | None, sure_sn: float) -> list[dict]:
    """Videoyu kliplere böler. Döner: [{bas, bit, sure, metin, cumle}, ...]

    - Klip sayısı = süre / KLIP_HEDEF_SN, [KLIP_ASGARI, KLIP_AZAMI] aralığında.
    - İlk klip = HOOK: en çok HOOK_KLIP_AZAMI_SN; 2,2-3,0 sn arasına düşen ilk
      cümle/yan cümle sınırı varsa orada kesilir.
    - Kalan kesimler eşit aralığa en yakın CÜMLE sınırına (±1,3 sn), yoksa yan
      cümle sınırına (±1,0), yoksa kelime sınırına yaslanır; klip
      SLOT_ASGARI_SN..SLOT_AZAMI_SN dışına çıkacaksa eşit aralıkta kalır.
    - `metin` = o klip ekrandayken söylenen kelimeler; `cumle` = klibin
      ortasındaki kelimenin ait olduğu tam cümle (QC ve arama için bağlam)."""
    kelimeler, zam = senaryo_kelime_zamanlari(senaryo, ass_yolu, sure_sn)
    n = int(max(KLIP_ASGARI, min(KLIP_AZAMI, round(sure_sn / KLIP_HEDEF_SN))))
    if sure_sn < KLIP_ASGARI * 2.0 or not kelimeler:
        # Çok kısa ses / boş metin: klip başına en az ~2 sn kalsın
        n = int(max(1, min(n, sure_sn // 2.0 or 1)))

    # cümle sınırları (kelime indeksinden zamana)
    cumle_no: list[int] = []
    cumleler = _cumlelere_bol(senaryo) or [senaryo]
    for ci, c in enumerate(cumleler):
        cumle_no += [ci] * len(c.split())
    cumle_no = (cumle_no + [len(cumleler) - 1] * len(kelimeler))[:len(kelimeler)]
    cumle_sinir = [zam[i][0] for i in range(1, len(kelimeler)) if cumle_no[i] != cumle_no[i - 1]]
    yan_sinir = [zam[i][1] for i, k in enumerate(kelimeler[:-1]) if k[-1:] in _YAN_CUMLE_SON]

    kesim = [0.0]
    if n >= 2:
        hook = next((t for t in sorted(cumle_sinir + yan_sinir)
                     if HOOK_KLIP_ASGARI_SN <= t <= HOOK_KLIP_AZAMI_SN), None)
        if hook is None:
            hook = min(HOOK_KLIP_AZAMI_SN, max(HOOK_KLIP_ASGARI_SN, 2.8))
        hook = min(hook, sure_sn / n)          # çok kısa seste hook ortalamayı aşmasın
        kesim.append(hook)
        kelime_sinir = [z_[0] for z_ in zam[1:]]

        def _uygun(t: float, kalan_slot: int) -> bool:
            kalan_ort = (sure_sn - t) / max(1, kalan_slot - 1)
            return (SLOT_ASGARI_SN <= t - kesim[-1] <= SLOT_AZAMI_SN
                    and SLOT_ASGARI_SN <= kalan_ort <= SLOT_AZAMI_SN)

        for k in range(1, n - 1):
            kalan_slot = n - k                 # bu kesimle biten slot dahil kalan slot
            # ideal her adımda YENİDEN hesaplanır: bir kesim cümle sınırına
            # kayınca sonraki klipler kalan süreyi eşit paylaşır.
            ideal = kesim[-1] + (sure_sn - kesim[-1]) / kalan_slot
            t = None
            # öncelik: cümle sınırı (±1,3 sn) → yan cümle sınırı (±1,0) → kelime sınırı
            for adaylar_, pencere in ((cumle_sinir, 1.3), (yan_sinir, 1.0), (kelime_sinir, 0.6)):
                yakin = min(adaylar_, key=lambda x: abs(x - ideal), default=None)
                if yakin is not None and abs(yakin - ideal) <= pencere and _uygun(yakin, kalan_slot):
                    t = yakin
                    break
            if t is None:
                t = ideal
            if t - kesim[-1] < 1.5:            # emniyet: kesimler asla üst üste binmesin
                t = kesim[-1] + max(1.5, (sure_sn - kesim[-1]) / kalan_slot)
            kesim.append(t)
    kesim.append(sure_sn)

    plan: list[dict] = []
    for i in range(len(kesim) - 1):
        bas, bit = kesim[i], kesim[i + 1]
        idx = [j for j, (a, b) in enumerate(zam) if bas <= (a + b) / 2 < bit]
        metin = " ".join(kelimeler[j] for j in idx)
        orta = idx[len(idx) // 2] if idx else None
        cumle = cumleler[cumle_no[orta]] if orta is not None else ""
        plan.append({"bas": round(bas, 3), "bit": round(bit, 3),
                     "sure": round(bit - bas, 3), "metin": metin, "cumle": cumle})
    return plan


def _tr_buyuk(metin: str) -> str:
    """Türkçe duyarlı büyük harf: Python 'i'.upper() = 'I' (ZIHNIN hatası)."""
    return metin.replace("i", "İ").replace("ı", "I").upper()


def _tr_kucuk(metin: str) -> str:
    return metin.replace("İ", "i").replace("I", "ı").lower()


def _sade(metin: str) -> list[str]:
    return [k for k in re.split(r"[^0-9a-zçğıöşüâîû]+", _tr_kucuk(metin)) if k]


def kanca_gecerli_mi(kanca: str, senaryo: str) -> bool:
    """Ekrana basılacak kanca yazısı kuralları (deterministik, Gemini'siz):
    2-6 kelime, en çok 38 karakter, rakam/tırnak/emoji yok ve senaryonun açılış
    sözlerinin BİREBİR tekrarı değil (altyazı aynı anda onları gösteriyor)."""
    k = " ".join(str(kanca or "").split()).strip(" .")
    if not k or len(k) > 38:
        return False
    sozcuk = k.split()
    if not 2 <= len(sozcuk) <= 6:
        return False
    if re.search(r"[0-9\"“”«»#@{}\\\[\]<>|_*]", k):
        return False
    if not re.fullmatch(r"[A-Za-zÇĞİÖŞÜçğıöşüÂÎÛâîû'’ ,?!…\-]+", k):
        return False
    ks, ss = _sade(k), _sade(senaryo)
    if not ks:
        return False
    if ss[:len(ks)] == ks:                      # açılışın birebir tekrarı
        return False
    return True


def sahne_sorgulari_uret(senaryo: str, plan: list[dict]) -> tuple[list[str], str]:
    """TEK Gemini çağrısında: her klip için 1 arama kelimesi (sırayla) + ekran
    kancası. Döner (sorgular, kanca); kanca geçersizse "" (overlay basılmaz).

    Eskisi (keywordleri_uret) senaryodan BAĞIMSIZ rastgele bir "görsel açı"
    dayatıyordu ('su ve yansımalar', 'mum/ateş'...). ÖLÇÜM: 57 arama kelimesinin
    22'si su temalı; Yunus Emre videosunda Aztek el yazması, Marcus Aurelius
    videosunda oyuncak araba; izlenmesi en yüksek 5 videonun 4'ü ise ilk
    cümleyle birebir örtüşen gerçek insan yakın planıyla açılıyor.
    Çağrı sayısı DEĞİŞMEDİ (video başına 1). Hata/eksik yanıt → yedek kelimeler."""
    n = len(plan)
    import random as _r
    sorgular: list[str] = []
    kanca = ""
    try:
        satirlar = "\n".join(f"{i}. {p['metin'] or p['cumle']}" for i, p in enumerate(plan, 1))
        yanit = bridge.gemini_metin_uret(
            prompt=(f"FULL NARRATION (Turkish):\n{senaryo}\n\n"
                    f"SEGMENTS ({n} clips, in order — one query per segment):\n{satirlar}\n\n"
                    f"Return the JSON object with \"kanca\" and exactly {n} \"sorgular\"."),
            sistem_promptu=SAHNE_SISTEM_PROMPTU,
            sicaklik=0.6,
            max_token=700,
        )
        veri = None
        m = re.search(r"\{.*\}", yanit, re.DOTALL)
        if m:
            try:
                veri = json.loads(m.group(0))
            except json.JSONDecodeError:
                veri = None
        if isinstance(veri, dict):
            ham = veri.get("sorgular") or veri.get("queries") or []
            kanca = str(veri.get("kanca") or "").strip()
        else:
            m2 = re.search(r"\[.*?\]", yanit, re.DOTALL)
            ham = json.loads(m2.group(0)) if m2 else []
        gorulen: set[str] = set()
        for k in ham if isinstance(ham, list) else []:
            k = " ".join(str(k).split())[:60]
            if k and k.lower() not in gorulen:
                gorulen.add(k.lower())
                sorgular.append(k)
        if not sorgular:
            raise RuntimeError(f"sorgu listesi boş: {yanit[:120]!r}")
    except Exception as _h:
        print(f"[montajci] sahne sorguları Gemini düştü ({str(_h)[:90]}) → niş yedek keyword",
              flush=True)
    if not sorgular and n > 0:
        # 19 Ara (denetim): Gemini tümden düşünce 1. (hook) sorgu da rastgele
        # manzaraya düşüyordu ('starry night sky', 'golden abstract bokeh');
        # istemin kuralı 'Query 1 = gerçek insan yakın planı, ASLA peyzaj' ve
        # 17 Kas ölçümü (peyzaj açılışında gizlenme %67) ile çelişiyordu. Hook
        # yedeği artık insan yakın planı havuzundan (ek çağrı yok).
        try:
            sorgular.append(_r.choice(gorsel_kaynak.ATMOSFER["insan"]))
        except Exception:
            pass
    if len(sorgular) != n:
        if sorgular:
            print(f"[montajci] {n} sorgu bekleniyordu, {len(sorgular)} geldi → "
                  f"eksikler yedekle tamamlandı / fazlası atıldı", flush=True)
        yedek = [y for y in _r.sample(_KEYWORD_YEDEK, len(_KEYWORD_YEDEK))
                 if y.lower() not in {s.lower() for s in sorgular}]
        while len(sorgular) < n:
            sorgular.append(yedek.pop() if yedek else _r.choice(_KEYWORD_YEDEK))
        sorgular = sorgular[:n]
    if kanca and not kanca_gecerli_mi(kanca, senaryo):
        print(f"[montajci] kanca kural dışı, basılmayacak: {kanca[:50]!r}", flush=True)
        kanca = ""
    return sorgular, " ".join(kanca.split()).strip(" .")


WIKIMEDIA_API = "https://commons.wikimedia.org/w/api.php"


# 20 Ara (son doğrulama): bu koşuda indirilen, ATIF İSTEYEN Wikimedia görselleri.
# Final MP4'ün yanına shorts_<damga>.atif.json olarak yazılır; yukleyici açıklamaya
# ekler (P1 koşusu: CC BY 2.0 görsel videoda vardı, açıklamada atıf yoktu).
# Kullanılmayan aday da listede olabilir: fazla atıf zararsız, eksik atıf lisans ihlali.
_GORSEL_ATIFLAR: list = []


def wikimedia_foto_indir(keyword: str, foto_hedef: Path) -> dict:
    """Wikimedia Commons'tan keyword için en alakalı portrait fotoğrafı indir."""
    # 19 Ara (denetim): Commons arama motoru yoğunken HTTP 200 + gövdede
    # {'error': {'code': 'cirrussearch-too-busy-error'}} döndürüyor (canlı curl:
    # 4 sorgunun 3'ü). Kod bunu 'foto yok' sanıp RuntimeError veriyordu (kos.py
    # C: çıkış 4). Gövdedeki 'error' artık GEÇİCİ hata: 2,5 sn arayla en çok 2
    # kez yeniden denenir. Lisans için iiprop'a extmetadata eklendi (aşağıda).
    import time as _t
    global _WIKI_ARDISIK_HATA
    if _WIKI_ARDISIK_HATA >= WIKI_COKUK_ESIGI:
        raise RuntimeError("Wikimedia bu koşuda yanıt vermiyor — atlandı")
    veri: dict = {}
    for _deneme in range(3):
        try:
            sonuc = istek_yap(
                WIKIMEDIA_API,
                params={
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": f"{keyword} filetype:bitmap",
                    "gsrnamespace": "6",
                    "gsrlimit": 20,   # 7 Eki: çözünürlük kapısı eklendi, havuz 8 ise hepsi elenebiliyor
                    "prop": "imageinfo",
                    "iiprop": "url|size|mime|extmetadata",
                    "iiextmetadatafilter": "LicenseShortName|Artist|AttributionRequired",
                    "iiurlwidth": "1080",
                },
                headers={"User-Agent": "MR-Studio-Montajci/1.0 (https://urunya.com)"},
                timeout=ISTEK_ZAMAN_ASIMI,
                )
            sonuc.raise_for_status()
        except requests.RequestException:
            _WIKI_ARDISIK_HATA += 1
            raise
        _WIKI_ARDISIK_HATA = 0
        veri = sonuc.json() or {}
        hata = veri.get("error") if isinstance(veri, dict) else None
        if not hata:
            break
        kod = str((hata or {}).get("code", "?"))
        if _deneme < 2:
            print(f"   ↳ Wikimedia geçici hata ({kod}) → 2,5 sn sonra yeniden "
                  f"({_deneme + 1}/2)", flush=True)
            _t.sleep(2.5)
        else:
            _WIKI_ARDISIK_HATA += 1
            raise requests.HTTPError(f"Wikimedia API hatası: {kod}")
    sayfalar = (veri.get("query") or {}).get("pages") or {}
    # 7 Eki — SEÇİM: ALAKA SIRASI ESAS, KALİTE KAPISI SÜZGEÇ.
    # Anahtar kelimeler Pexels için İNGİLİZCE üretiliyor; aynı kelime Wikimedia'ya
    # da gidiyor. Ölçüm ("Rumi", 20 sonuç): en alakalı 4 sonuç alakalı ama küçük
    # (320×495), #5 Mevlânâ'nın türbesi 4032×3024 (alakalı, yatay), ilk DİKEY
    # büyük sonuç ise Hindistan'daki Rumi Darwaza. "En büyüğü seç" ya da kademeli
    # seçim alakayı eziyor ve yanlış şehrin kapısını getiriyordu.
    # Doğrusu: arama sırasında ilerle, kalite kapısını geçen İLK adayı al.
    # Kapı: dikey ise ASGARI_GORSEL_*, yatay ise h >= HEDEF_YUKSEKLIK (merkez
    # crop'ta tam çözünürlük kalır; scale+crop zaten dikeye çeviriyor).
    aday = None
    ilk_alakali = None
    for s_ in sorted(sayfalar.values(), key=lambda x: x.get("index", 9999)):
        ii = (s_.get("imageinfo") or [{}])[0]
        if not ii or not ii.get("mime", "").startswith("image/"):
            continue
        w, h = ii.get("width", 0), ii.get("height", 0)
        if not w or not h:
            continue
        _em = ii.get("extmetadata") or {}
        _lis = str((_em.get("LicenseShortName") or {}).get("value", "")).strip()
        _atif = str((_em.get("AttributionRequired") or {}).get("value", "")).strip().lower()
        kayit = {"url": ii.get("thumburl") or ii.get("url"), "w": w, "h": h,
                 "title": s_.get("title", ""), "lisans": _lis,
                 "atif_gerekli": _atif != "false",
                 "yazar": re.sub(r"<[^>]+>", "", str((_em.get("Artist") or {}).get("value", "")))[:80]}
        ilk_alakali = ilk_alakali or kayit
        yeterli = (w >= ASGARI_GORSEL_GENISLIK and h >= ASGARI_GORSEL_YUKSEKLIK
                   if h > w else h >= HEDEF_YUKSEKLIK)
        if yeterli:
            aday = kayit
            break
    if aday is None:
        if ilk_alakali is None:
            raise RuntimeError(f"'{keyword}' için Wikimedia foto yok.")
        # Kapıyı geçen yok: üretimi DURDURMA, en alakalıyı al ama görünür yaz.
        aday = ilk_alakali
        print(f"[montajci] ⚠️ '{keyword}': {aday['w']}×{aday['h']} — çözünürlük kapısının "
              f"altında, bulanık olabilir (20 adayın hiçbiri geçmedi)")
    indirme = istek_yap(
        aday["url"], stream=True, timeout=INDIRME_ZAMAN_ASIMI,
        headers={"User-Agent": "MR-Studio-Montajci/1.0"},
    )
    indirme.raise_for_status()
    with open(foto_hedef, "wb") as f:
        for parca in indirme.iter_content(chunk_size=1 << 15):
            f.write(parca)
    # 19 Ara (denetim): Commons görsellerinin çoğu atıf ister; açıklamaya atıf
    # yazan kod (yayın paketi) yok. En azından görünür log + kayıt alanı.
    if aday.get("atif_gerekli"):
        try:
            _k = {"title": str(aday.get("title", "")), "lisans": str(aday.get("lisans", "")),
                  "yazar": str(aday.get("yazar", "")).strip()}
            if _k not in _GORSEL_ATIFLAR:
                _GORSEL_ATIFLAR.append(_k)
        except Exception:
            pass
        print(f"   ↳ ⚠️ Wikimedia görseli ATIF İSTİYOR: '{aday['title'][:50]}' · "
              f"{aday.get('lisans') or 'lisans ?'} · {aday.get('yazar') or 'yazar ?'}",
              flush=True)
    return {"keyword": keyword, "url": aday["url"], "boyut": (aday["w"], aday["h"]), "kaynak": "wikimedia", "title": aday["title"],
            "lisans": aday.get("lisans", ""), "yazar": aday.get("yazar", ""),
            "atif_gerekli": bool(aday.get("atif_gerekli"))}


def foto_video_yap(foto: Path, hedef: Path, sure_sn: float, hareket: int = 0) -> None:
    """Tek foto → Ken Burns hareketli video (Pexels alternatifi).

    `hareket` klip sırasına göre yön değiştirir: 0 = içe zoom, 1 = dışa zoom,
    2 = yukarı kaydırma (art arda iki foto klibi aynı hareketi yapmasın)."""
    kare = max(2, int(round(sure_sn * 30)))
    son = kare - 1
    # Zoom aralığı klibin TAMAMINA yayılır: saniyede ~%3, en çok %22.
    aralik = min(0.22, max(0.08, 0.032 * sure_sn))
    merkez_x, merkez_y = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if hareket % 3 == 1:
        z, x, y = f"{1 + aralik:.4f}-{aralik:.4f}*on/{son}", merkez_x, merkez_y
    elif hareket % 3 == 2:
        z, x, y = f"{1 + aralik:.4f}", merkez_x, f"(ih-ih/zoom)*(1-on/{son})"
    else:
        z, x, y = f"1+{aralik:.4f}*on/{son}", merkez_x, merkez_y
    on_filtre = (
        f"scale={HEDEF_GENISLIK*2}:{HEDEF_YUKSEKLIK*2}:force_original_aspect_ratio=increase,"
        f"crop={HEDEF_GENISLIK*2}:{HEDEF_YUKSEKLIK*2},"
    )
    # 19 Ara: JPEG tam aralıklı (yuvj/pc) gelir; `-pix_fmt yuv420p` aralık
    # etiketini DEĞİŞTİRMİYOR → foto klibi "yuvj420p(pc)" çıkıyor, video
    # kliplerle (tv) karışınca final dosyanın aralık etiketi kaynağa göre
    # değişiyordu (ölçüm: 8 foto klipli final = yuvj420p(pc, bt470bg)).
    # Çıkış TV aralığına çevrilir; eski ffmpeg bu seçenekleri tanımazsa
    # aşağıdaki döngülü yol (eski davranış) devreye girer.
    aralik_filtre = ",scale=in_range=full:out_range=tv,format=yuv420p"
    try:
        _ffmpeg_calistir(
            [
                # 19 Ara — GERÇEK KÖK SEBEP: FOTO KLİBİ TAMAMEN DONUKTU.
                # Eski girdi `-loop 1` (her saniye 25 YENİ girdi karesi) + d=1 idi.
                # zoompan'da `zoom` değişkeni yalnız AYNI girdi karesinin çıktı
                # kareleri arasında birikir; her yeni girdi karesinde 1'e döner.
                # d=1 → her girdi karesi tek çıktı → zoom hep 1,0022'de kalıyordu.
                # ÖLÇÜM (ffmpeg 7.1, aynı foto, 4,5 sn): eski ifade 311 kb/s ve
                # 0/1/2/3/4 sn kareleri arası PSNR = inf (birebir aynı kare).
                # 7 Eki notu (aşağıda) sorunu "hız düşük" sanmıştı; hız değil,
                # birikmeme. Düzeltme: foto TEK kare olarak girer (-loop yok),
                # d = klibin toplam kare sayısı, zoom çıktı kare numarasından
                # (`on`) hesaplanır → hareket klibin tamamına eşit yayılır.
                "-i", str(foto),
                "-vf",
                on_filtre +
                f"zoompan=z='{z}':d={kare}:x='{x}':y='{y}':"
                f"s={HEDEF_GENISLIK}x{HEDEF_YUKSEKLIK}:fps=30,setsar=1,"
                f"{CINEMATIC_GRADE}" + aralik_filtre,
                "-frames:v", str(kare),
                "-r", "30", "-an",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", VIDEO_CRF,
                "-pix_fmt", "yuv420p",
                str(hedef),
            ]
        )
        return
    except RuntimeError as h:
        print(f"   ↳ Ken Burns (yeni) düştü ({str(h)[:80]}) → döngülü yol", flush=True)
    _ffmpeg_calistir(
        [
            "-loop", "1",
            "-i", str(foto),
            "-t", f"{sure_sn:.3f}",
            "-vf",
            on_filtre +
            # 7 Eki KÖK SEBEP: 15 Eyl'de çift zoom kaldırılınca (kadraj düzeltmesi)
            # Akasha'nın TEK kalan zoomu 0,0007 idi — saniyede %2,1, gözle fark
            # edilmiyor, foto DONMUŞ görünüyor. CB'de bu 14 Eyl'de 0,0022'ye
            # çıkarılmıştı ama Akasha'ya taşınmamıştı. Sonuç: 18 Eyl-3 Eki'de
            # CB +%43, Akasha -%66 izlenme (tutma %55'e ÇIKTIĞI hâlde) — yani
            # kusur içerikte değil, Shorts akışının hareketsiz kareyi kesmesinde.
            # 19 Ara: bu yol artık YEDEK; `zoom` yerine `max(zoom,pzoom)` ile
            # döngülü girdide de birikir (pzoom = önceki girdi karesinin zoomu).
            f"zoompan=z='min(max(zoom,pzoom)+0.0022,1.35)':d=1:"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"s={HEDEF_GENISLIK}x{HEDEF_YUKSEKLIK}:fps=30,setsar=1,"
            f"{CINEMATIC_GRADE}",
            "-r", "30", "-an",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", VIDEO_CRF,
            "-pix_fmt", "yuv420p",
            str(hedef),
        ]
    )


# 11 Eki — CB'de 14 Eyl'den beri olan eşik ayrımı Akasha'ya taşındı. Akasha'da
# eşik sabit 7 idi (CB'den sert): Pexels videosu elenip Wikimedia çizimine
# düşüyor, o çizim HOOK'a geliyor ve hook QC'si videoyu PRIVATE'a atıyordu.
# Hook'ta HAREKET alakadan önemli → eşik gevşek; sonraki kliplerde özne sadakati.
QC_ESIK_HOOK = 4
QC_ESIK_DIGER = 6

# 19 Ara — YEDEK ZİNCİRİ BAYRAKLARI (ikisi de varsayılan KAPALI, kod duruyor).
# AI görsel: 19 koşuda 14 deneme, 14'ü 429 RESOURCE_EXHAUSTED, 0 başarı
# (tüm dönemde 106 hata satırı, 'AI özgün görsel üretildi' 0) — yalnız kota
# yiyor. Açmak için ortam değişkeni AK_AI_GORSEL=1.
# Wikimedia: serbest metin araması İngilizce stok kelimesiyle taranmış kitap
# sayfası / tarihî çizim getiriyor ('tea cup steam slow' → 'Cook book - recipes…',
# 'man taking off armor' → 'America's war for humanit…'); 79 videoda 32 klip,
# vision QC'siz. Açmak için AK_WIKIMEDIA=1. Kapalıyken yalnız HİÇBİR klip
# bulunamazsa (Pexels tamamen düşmüş) son çare olarak denenir.
AI_GORSEL_ACIK = os.environ.get("AK_AI_GORSEL", "0") == "1"
WIKIMEDIA_ACIK = os.environ.get("AK_WIKIMEDIA", "0") == "1"
ADAY_SLOT_BASINA = 3      # 1. tur: her klip için puanlanacak Pexels adayı
# Pexels ARDIŞIK kaç aramada ağ/HTTP hatası verirse "çökük" sayılıp kalan
# aramalar atlanır. Sebep: istek_yap her aramada 3+6+12 sn bekleyerek 4 kez
# dener (~21 sn); 8 klip × (asıl + 3 yedek sorgu) + eski yol = 60+ arama →
# Pexels düşükken koşu 20 dk bekleyip 35 dk'lık iş zaman aşımına çarpardı.
PEXELS_COKUK_ESIGI = 3
_PEXELS_ARDISIK_HATA = 0


def _pexels_cokuk() -> bool:
    return _PEXELS_ARDISIK_HATA >= PEXELS_COKUK_ESIGI


def _pexels_sonuc(basarili: bool) -> None:
    global _PEXELS_ARDISIK_HATA
    _PEXELS_ARDISIK_HATA = 0 if basarili else _PEXELS_ARDISIK_HATA + 1
    if not basarili and _PEXELS_ARDISIK_HATA == PEXELS_COKUK_ESIGI:
        print(f"   ↳ ⚠️ Pexels art arda {PEXELS_COKUK_ESIGI} aramada hata verdi → "
              f"bu koşuda kalan Pexels aramaları atlanıyor", flush=True)
ADAY_YEDEK_BASINA = 2     # 2. tur: yedek sorgu başına aday
VISION_AZAMI_KARE = 30    # tek vision çağrısındaki en çok kare

# 19 Ara (denetim) — TEKRAR TAVANI + ARA KADEME + BİRLEŞTİRME.
# Ölçüm (d_e2e_tek.py): vision yalnız 1 sorguyu onaylayınca 8 slotun 7'si aynı
# 8 sn'lik klibin 2,0-3,4 sn ofsetli AYNALI kopyasıyla doluyordu (ters yazı:
# '80K'); qc_iki_onay'da 2 klip 4'er kez. Artık bir onaylı klip en çok
# VERICI_AZAMI kez başka slota verilir, aynalama (hflip) YOK; önce puanı
# ARA_KADEME_ESIK..eşik arası aday ('would not confuse the viewer'), sonra boş
# slot komşu klibe katılır (daha az ama daha uzun kesme), en son tekrar.
ARA_KADEME_ESIK = 4
VERICI_AZAMI = 2
BIRLESIK_AZAMI_SN = 9.0
# 19 Ara (denetim) — AĞ BÜTÇESİ. Ölçüm (d_butce.py, sanal saat): arama API'si
# yanıt verip önizleme + video CDN'i asılı kalınca bekleme 191 dk'ya çıkıyordu
# (iş zaman aşımı 35 dk). Klip toplamanın toplam ağ süresi tavanı; aşılınca
# eldeki kliplerle devam edilir (boş slotlar 4. adımla dolar).
AG_BUTCE_SN = 480
INDIRME_ZAMAN_ASIMI_CIFT = (10, 45)   # (bağlantı, okuma) — aday indirmesi
INDIRME_AZAMI_SN = 150                # tek indirmenin toplam süresi
_AG_BITIS: float | None = None
# 19 Ara (denetim): toplu turda vision yok saptanırsa eski tek-kare QC de denenmez
_VISION_YOK = False
VISION_KLIP_TAVANI = 1                # eski tek-klip yolunda klip başına en çok vision
HOOK_HAREKET_ESIK = 0.25              # ardışık kare farkı YAVG (durağan kare ≈0,00)


# Art arda bu kadar indirme ağ hatası (zaman aşımı / bağlantı kopması) = video
# CDN'i bu koşuda çökük; kalan indirmeler beklemeden atlanır (eski yol dahil).
INDIRME_COKUK_ESIGI = 3
_INDIRME_ARDISIK_HATA = 0
WIKI_COKUK_ESIGI = 2
_WIKI_ARDISIK_HATA = 0


def _saat() -> float:
    import time as _t
    return _t.monotonic()


def _ag_butcesi_bitti() -> bool:
    return _AG_BITIS is not None and _saat() > _AG_BITIS


def _gorsel_qc_gecer_mi(klip_yolu: Path, keyword: str, baslik: str = "",
                        esik: int = QC_ESIK_DIGER) -> bool:
    """Klibin ilk karesini Gemini Vision'a sor — konuyla eşleşir mi?"""
    try:
        import gorsel_qc
        import imageio_ffmpeg
        import subprocess, tempfile
        ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
        tmp_png = Path(tempfile.mktemp(suffix=".png"))
        # 1. saniyenin karesini al
        subprocess.run(
            [ffmpeg_bin, "-y", "-ss", "1", "-i", str(klip_yolu),
             "-vframes", "1", "-q:v", "2", str(tmp_png)],
            capture_output=True, timeout=20,
        )
        if not tmp_png.exists():
            return True  # frame çıkmazsa kontrolsüz geç
        sonuc = gorsel_qc.gorsel_konuyla_eslesir_mi(tmp_png, keyword, baslik, esik_skor=esik)
        tmp_png.unlink(missing_ok=True)
        return sonuc
    except Exception as h:
        print(f"   ↳ QC atlandı: {str(h)[:80]}")
        return True


def gemini_gorsel_uret(keyword: str, hedef_png: Path, baslik: str = "") -> bool:
    """Spiritüel/mistik temalı ÖZGÜN dikey görsel üret (gemini-2.5-flash-image).
    Pexels uygun klip bulamayınca devreye girer → niş'e %100 uygun görsel."""
    try:
        import bridge
        from google.genai import types as _gt
        client = bridge._client()
    except Exception as h:
        print(f"   ↳ Gemini görsel altyapı yok: {str(h)[:80]}")
        return False
    prompt = (
        f"Cinematic vertical 9:16 spiritual and mystical image for a calm meditation "
        f"video. Theme: {keyword}. Mood: serene, warm golden mystical light, soft "
        f"ethereal mist, Jungian/sufi spiritual atmosphere, peaceful. Photorealistic, "
        f"atmospheric, cinematic color. NO text, NO words, NO watermark, NO logo."
    )
    import time as _t
    gorsel_model = "gemini-2.5-flash-image"  # stil korunur; 404 olursa 3.1 halefine geçer
    for deneme in range(2):
        try:
            r = client.models.generate_content(
                model=gorsel_model, contents=prompt,
                config=_gt.GenerateContentConfig(response_modalities=["IMAGE", "TEXT"]),
            )
            for p in r.candidates[0].content.parts:
                if getattr(p, "inline_data", None) and p.inline_data.data:
                    with open(hedef_png, "wb") as f:
                        f.write(p.inline_data.data)
                    return True
        except Exception as h:
            print(f"   ↳ Gemini görsel hata ({deneme+1}/2): {str(h)[:100]}")
            if "404" in str(h) or "no longer available" in str(h):
                gorsel_model = "gemini-3.1-flash-image"  # 10 Tem: 2.5-image emekli olursa halef
            _t.sleep(3)
    return False


def gorsel_kaynak_indir(keyword: str, hedef: Path, sure_sn: float, api_key: str,
                         baslik: str = "", sira: int = 0, vision: bool = True) -> dict:
    """
    TEK KLİP yolu (ESKİ YOL — trailer ve toplu yol çökerse yedek).
    Önce Pexels video; başarısız olursa Wikimedia foto → Ken Burns video.
    Faz 7: Gemini Vision QC — Pexels klibi konuyla eşleşmiyorsa Wikimedia'ya düş.
    Wikimedia da fail olursa Pexels'i ZORLA kullanır (pipeline'ı koparma).

    19 Ara — sıra değişti: QC reddinde artık aynı sorgunun SIRADAKİ Pexels adayı,
    sonra sadeleştirilmiş sorgu, sonra konuya uygun atmosfer sorgusu denenir;
    AI görsel ve Wikimedia bayrakla kapalı (bkz AI_GORSEL_ACIK / WIKIMEDIA_ACIK).

    19 Ara (denetim) — VISION TAVANI. Deneme listesi 4'e çıkınca eski yol klip
    başına 4 tek-kare vision çağrısına kadar gidiyordu (ölçüm qc_hepsi_red:
    'vision=3 kare=[16, 14, 0]', yeni yol tümden düşerse 12'ye kadar). Artık
    klip başına en çok VISION_KLIP_TAVANI çağrı; `vision=False` (toplu turda
    vision yok saptandı) ise hiç çağrı yok. Hak bitince aday 'QC ölçülemedi'
    olarak kabul edilir (toplu yoldaki kota-yok davranışıyla aynı).
    """
    qc_hakki = VISION_KLIP_TAVANI if (vision and not _VISION_YOK) else 0
    # 1. Pexels deneme (QC ile)
    pexels_bilgi = None
    _esik = QC_ESIK_HOOK if sira == 1 else QC_ESIK_DIGER
    backup = hedef.with_suffix(".pexels_backup.mp4")
    denemeler = [(keyword, True), (keyword, False)]
    _sade = gorsel_kaynak.sorgu_sadelestir(keyword)
    if _sade:
        denemeler.append((_sade, False))
    denemeler += [(q, False) for q in
                  gorsel_kaynak.atmosfer_sorgulari(keyword, sira, hook=(sira == 1), adet=1)]
    for _sorgu, _ilk in denemeler:
        if _pexels_cokuk():
            print(f"   ↳ Pexels bu koşuda yanıt vermiyor → '{_sorgu}' aranmadı")
            break
        try:
            # ilk denemede eski davranış (aday kalmazsa tekrar serbest); sonraki
            # denemeler yalnız HENÜZ DENENMEMİŞ adayı alır, yoksa sıradaki sorgu.
            _bilgi = pexels_video_indir(_sorgu, hedef, api_key, tekrar_serbest=_ilk)
            _pexels_sonuc(True)
        except requests.RequestException as e:
            _pexels_sonuc(False)
            print(f"   ↳ Pexels '{_sorgu}' alınamadı ({str(e)[:80]}) → sıradaki yedek")
            continue
        except RuntimeError as e:
            print(f"   ↳ Pexels '{_sorgu}' bulunamadı ({str(e)[:80]}) → sıradaki yedek")
            continue
        if hedef.exists() and qc_hakki <= 0:
            _bilgi = dict(_bilgi)
            _bilgi["qc_olculmedi"] = True
            print(f"   ↳ '{_sorgu}': vision hakkı yok → QC ölçülmeden kabul", flush=True)
            return _bilgi
        qc_hakki -= 1
        if hedef.exists() and _gorsel_qc_gecer_mi(hedef, _sorgu, baslik, _esik):
            return _bilgi
        print(f"   ↳ Pexels '{_sorgu}' konuyla eşleşmedi (QC red) — sıradaki aday/sorgu denenecek")
        if pexels_bilgi is None and hedef.exists():
            # İLK reddedileni sakla: hiçbir şey bulunamazsa son çare o olacak
            # Backup'a kaydet, sonra zorla geri yüklemek için
            import shutil as _sh
            _sh.copy(str(hedef), str(backup))
            pexels_bilgi = _bilgi
        hedef.unlink(missing_ok=True)

    # 2. AI ÖZGÜN GÖRSEL (gemini-2.5-flash-image) — niş'e %100 uygun, Wikimedia'dan
    #    daha temalı. Pexels QC'den geçemeyince devreye girer.
    #    19 Ara: bayrakla KAPALI (14/14 denemede 429; yalnız kota yiyordu).
    ai_png = hedef.with_suffix(".ai.png")
    try:
        if AI_GORSEL_ACIK and gemini_gorsel_uret(keyword, ai_png, baslik):
            foto_video_yap(ai_png, hedef, sure_sn, hareket=sira)
            ai_png.unlink(missing_ok=True)
            print(f"   ↳ AI özgün görsel üretildi (Gemini) — '{keyword}'")
            return {"sure": sure_sn, "fotograf": f"AI-Gemini: {keyword}",
                    "boyut": (HEDEF_GENISLIK, HEDEF_YUKSEKLIK)}
    except Exception as e:
        print(f"   ↳ AI görsel video'ya çevrilemedi ({str(e)[:80]}) → Wikimedia")

    # 3. Wikimedia deneme — 19 Ara: bayrakla kapalı; kapalıyken yalnız elde
    #    reddedilmiş Pexels klibi BİLE yoksa (Pexels tamamen düşmüş) denenir.
    foto = hedef.with_suffix(".jpg")
    if WIKIMEDIA_ACIK or not backup.exists():
        try:
            bilgi = wikimedia_foto_indir(keyword, foto)
            foto_video_yap(foto, hedef, sure_sn, hareket=sira)
            bilgi["sure"] = sure_sn
            bilgi["fotograf"] = f"Wikimedia: {bilgi.get('title','?')[:30]}"
            return bilgi
        except Exception as e:
            print(f"   ↳ Wikimedia '{keyword}' de fail ({str(e)[:80]})")

    # 3. Son çare: Pexels backup'ı zorla kullan (QC red olsa bile)
    if backup.exists():
        print(f"   ↳ Son çare: Pexels QC-red klibi zorla kullan")
        import shutil as _sh
        _sh.move(str(backup), str(hedef))
        # 18 Eki: pexels_bilgi doluysa QC-red isareti KAYBOLUYORDU; artik her
        # durumda isaretlenir, boylece montaj bu klibi hook'a koymaz.
        _zorla = dict(pexels_bilgi) if pexels_bilgi else {"sure": sure_sn}
        _zorla["fotograf"] = f"Pexels(QC-red): {keyword}"
        _zorla["qc_red"] = True
        _zorla.setdefault("boyut", (HEDEF_GENISLIK, HEDEF_YUKSEKLIK))
        return _zorla

    # 4. Hiç bulunamadıysa exception
    raise RuntimeError(f"'{keyword}' için ne Pexels ne Wikimedia bulundu")


def _aday_indir(aday: dict, hedef: Path) -> None:
    # 19 Ara (denetim): (1) bekleme tavanı — eskiden aday başına 4×90 sn + 21 sn
    # bekleme, tavansız; şimdi 2 deneme, (10, 45) sn bağlantı/okuma, tek indirme
    # en çok INDIRME_AZAMI_SN. (2) İndirilen dosya VİDEO mu: eskiden yalnız boyuta
    # bakılıyordu; 60 KB çöp dosya kabul edilip 5. adımda 'moov atom not found'
    # ile koşuyu çıkış 4'le düşürüyordu (d_e2e_bozuk.py cop). Okunamayan dosya =
    # RuntimeError → çağıranın 'sıradaki aday' döngüsü devreye girer.
    global _INDIRME_ARDISIK_HATA
    if _INDIRME_ARDISIK_HATA >= INDIRME_COKUK_ESIGI:
        raise RuntimeError(f"video indirmesi bu koşuda art arda {INDIRME_COKUK_ESIGI} kez "
                           f"ağ hatası verdi — atlandı: {aday.get('kimlik')}")
    bas = _saat()
    try:
        indirme = istek_yap(aday["link"], stream=True, timeout=INDIRME_ZAMAN_ASIMI_CIFT,
                            _denemeler=2)
        indirme.raise_for_status()
        with open(hedef, "wb") as f:
            for parca in indirme.iter_content(chunk_size=1 << 15):
                f.write(parca)
                if _saat() - bas > INDIRME_AZAMI_SN:
                    raise requests.Timeout(f"indirme {INDIRME_AZAMI_SN} sn'yi aştı: "
                                           f"{aday.get('kimlik')}")
    except (requests.Timeout, requests.ConnectionError,
            requests.exceptions.ChunkedEncodingError):
        _INDIRME_ARDISIK_HATA += 1
        if _INDIRME_ARDISIK_HATA == INDIRME_COKUK_ESIGI:
            print(f"   ↳ ⚠️ video indirmesi art arda {INDIRME_COKUK_ESIGI} kez ağ hatası "
                  f"verdi → bu koşuda kalan indirmeler atlanıyor", flush=True)
        raise
    _INDIRME_ARDISIK_HATA = 0
    if not hedef.exists() or hedef.stat().st_size < 20_000:
        raise RuntimeError(f"indirilen klip boş/çok küçük: {aday.get('kimlik')}")
    if _video_suresi(hedef) < 0.5:
        raise RuntimeError(f"indirilen dosya okunabilir video değil: {aday.get('kimlik')}")


def pexels_video_indir(keyword: str, hedef: Path, api_key: str,
                       tekrar_serbest: bool = True, asgari_sure: float = 0.0) -> dict:
    # 24 Ağu FIX — "en yüksek çözünürlüğü al" kuralı pipeline'ı öldürüyordu.
    # Çıktı zaten 1080×1920; Pexels 4K (2160×3840) rendition sunduğunda o indiriliyor,
    # sonra ffmpeg onu küçültmek için dakikalarca uğraşıyordu. Ölçülen vaka
    # (Akasha run 23 Ağu 20:08): 4K klip → normalize 4+5+6 dk, xfade 5,5 dk,
    # 762 MB ara dosya, altyazı gömme sırasında 35 dk timeout → koşu İPTAL, slot kayıp.
    # Yeni kural: 1080×1920'yi KARŞILAYAN EN KÜÇÜK rendition; yoksa eldeki en büyüğü.
    # (19 Ara: bu kural gorsel_kaynak._rendition + adaylari_sirala'ya taşındı —
    #  4K'dan başka dosyası olmayan aday listenin SONUNA itilir.)
    # Taşınan/değişen satırların eski notları (tarihçe için):
    # Sadece devasa rendition sunan video → yedeğe al, önce başka video dene
    # Aynı keyword her seferinde aynı klibi vermesin → sonuçları karıştır (çeşitlilik)
    #
    # 19 Ara — KLİP HAFIZASI. Eskiden sonuçlar random.shuffle ile karıştırılıyordu
    # ("aynı keyword aynı klibi vermesin") ama neyin kullanıldığı tutulmuyordu:
    # 12 ve 13 Ara videoları aynı siyah-beyaz gövde klibiyle açıldı, mürekkep
    # damlası klibi 17 Ara'da iki videoda, su halkası üç videoda. Artık Pexels'in
    # ALAKA sırası korunur; bu videoda kullanılan (CB'deki
    # _KULLANILAN_PEXELS_IDLER mantığı) ve son 30 günde kullanılan klip atlanır,
    # hiç aday kalmazsa yine de kullanılır (klipsiz kalmaktan iyidir).
    adaylar = gorsel_kaynak.pexels_adaylar(keyword, api_key, istek_yap, ISTEK_ZAMAN_ASIMI)
    if not adaylar:
        raise RuntimeError(f"'{keyword}' için Pexels'te portrait video yok.")
    taze, bayat = gorsel_kaynak.adaylari_sirala(adaylar, gorsel_kaynak.hafiza_oku(),
                                                asgari_sure)
    sirali = taze + bayat
    if not sirali and tekrar_serbest:
        print(f"  [montajcı] '{keyword}' için kullanılmamış klip kalmadı → "
              f"tekrar kaçınılamadı", flush=True)
        sirali = adaylar
    if not sirali:
        raise RuntimeError(f"'{keyword}' için denenmemiş Pexels adayı kalmadı.")
    aday = sirali[0]
    if not taze and bayat:
        print(f"  [montajcı] '{keyword}': taze klip yok → son {gorsel_kaynak.HAFIZA_GUN} "
              f"günde kullanılmış klip yeniden alındı", flush=True)
    if aday.get("dev"):
        print(f"  [montajcı] uygun boyutta klip yok → {aday['boyut'][0]}×"
              f"{aday['boyut'][1]} ile devam (render yavaş olabilir)", flush=True)
    _aday_indir(aday, hedef)
    gorsel_kaynak.video_ici_isaretle(aday["kimlik"])
    return {
        "keyword": keyword,
        "url": aday["link"],
        "boyut": aday["boyut"],
        "sure": aday.get("sure"),
        "fotograf": aday.get("yazar", "?"),
        "kimlik": aday["kimlik"],
    }


# ---------------------------------------------------------------------------
# 19 Ara — TOPLU KLİP TOPLAMA (asıl yol)
# ---------------------------------------------------------------------------
def _kare_parlaklik(jpg: Path) -> float:
    """Önizleme karesinin ortalama parlaklığı (0-255). Ölçülemezse -1."""
    try:
        from PIL import Image, ImageStat
        with Image.open(jpg) as im:
            return float(ImageStat.Stat(im.convert("L")).mean[0])
    except Exception:
        return -1.0


def _video_suresi(yol: Path) -> float:
    """Dosyanın süresi (sn); okunamazsa 0."""
    try:
        r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(yol)],
                           capture_output=True, text=True, timeout=30)
        m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", r.stderr)
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0
    except Exception:
        return 0.0


def _adaylari_hazirla(sorgu: str, slot: dict, sira: int, api_key: str,
                      hafiza: dict, adet: int, gorulen: set) -> list[dict]:
    """Bir sorgunun Pexels adaylarını alır, önizleme karesini indirir, karanlık
    adayı eler. Ağ/HTTP hatası = boş liste (çağıran yedek sorguya geçer).
    `gorulen`: atlanacak klip kimlikleri (aynı turda başka slota aday olmuş /
    seçilmiş / karanlık çıkmış); işlev yeni adayları bu kümeye ekler."""
    if _pexels_cokuk():
        return []
    if _ag_butcesi_bitti():
        # 19 Ara (denetim): toplam ağ süresi tavanı aşıldı → yeni aday aranmaz
        print(f"   ↳ ağ bütçesi ({AG_BUTCE_SN} sn) doldu → '{sorgu}' aranmadı", flush=True)
        return []
    try:
        ham = gorsel_kaynak.pexels_adaylar(sorgu, api_key, istek_yap, ISTEK_ZAMAN_ASIMI)
        _pexels_sonuc(True)
    except (requests.RequestException, RuntimeError, ValueError, KeyError) as e:
        _pexels_sonuc(False)
        print(f"   ↳ Pexels '{sorgu}' alınamadı ({str(e)[:70]})", flush=True)
        return []
    taze, bayat = gorsel_kaynak.adaylari_sirala(ham, hafiza, slot["sure"] + CROSSFADE_SN)
    esik = ADAY_KARANLIK_RED_HOOK if sira == 1 else ADAY_KARANLIK_RED
    liste: list[dict] = []
    for grup, bayat_mi in ((taze, False), (bayat, True)):
        if bayat_mi and liste:
            break                      # taze aday varken 30 gün içinde kullanılana bakma
        for a in grup:
            if a["kimlik"] in gorulen:
                continue
            a = dict(a)
            kare = GECICI_KLASOR / f"aday_{sira}_{a['kimlik'].split(':')[-1]}.jpg"
            if gorsel_kaynak.onizleme_indir(a, kare, istek_yap):
                a["kare"], a["parlaklik"] = kare, _kare_parlaklik(kare)
                if 0 <= a["parlaklik"] < esik:
                    print(f"   ↳ #{sira} karanlık aday elendi ({a['parlaklik']:.0f}/255, "
                          f"'{sorgu}')", flush=True)
                    gorulen.add(a["kimlik"])
                    continue
            else:
                a["kare"], a["parlaklik"] = None, -1.0
            a["bayat"], a["skor"] = bayat_mi, None
            gorulen.add(a["kimlik"])
            liste.append(a)
            if len(liste) >= adet:
                break
    return liste


def _toplu_puanla(adaylar: list[dict], slotlar: list[dict]) -> bool:
    """adaylar[i]['skor'] alanını TEK vision çağrısıyla doldurur. Her aday
    'slot' (0-tabanlı) taşır. Döner: en az bir puan ölçüldüyse True."""
    olculecek = [a for a in adaylar if a.get("kare")][:VISION_AZAMI_KARE]
    if not olculecek:
        return False
    try:
        import gorsel_qc
        puanlar = gorsel_qc.toplu_puanla([
            {"kare": a["kare"], "sorgu": a["sorgu"],
             "cumle": slotlar[a["slot"]].get("cumle") or slotlar[a["slot"]].get("metin", ""),
             "hook": a["slot"] == 0}
            for a in olculecek])
    except Exception as h:
        print(f"   ↳ toplu QC atlandı: {str(h)[:80]}", flush=True)
        return False
    for a, p in zip(olculecek, puanlar):
        a["skor"] = p
    return any(p is not None for p in puanlar)


def _slot_sec(adaylar: list[dict], esik: int, alinan: set) -> tuple[dict | None, bool]:
    """Slotun adaylarından seçimi yapar. Döner (aday, onayli_mi).
    - puanı eşiği geçenlerin EN YÜKSEĞİ (eşitlikte Pexels alaka sırası),
    - hiç puan ölçülemediyse ilk aday ('kontrolsüz kabul' — eski davranış),
    - ölçüldü ama geçen yoksa (None, False)."""
    uygun = [a for a in adaylar if a["kimlik"] not in alinan]
    gecen = [a for a in uygun if a.get("skor") is not None and a["skor"] >= esik]
    if gecen:
        return max(gecen, key=lambda a: a["skor"]), True
    if uygun and all(a.get("skor") is None for a in uygun):
        return uygun[0], True
    return None, False


def klipleri_topla(plan: list[dict], sorgular: list[str], api_key: str,
                   damga: str) -> list[dict]:
    """Her slot için ham klip toplar. Döner (slot sırasıyla):
        [{yol, ofset, ayna, kaynak, foto, qc_red, kimlik, skor, sorgu, boyut}, ...]

    SIRA (19 Ara — reddedilen klip zorla kullanılmasın):
      1) Pexels'te aynı sorgunun ilk ADAY_SLOT_BASINA adayı → hepsi TEK vision
         çağrısında puanlanır, slot başına eşiği geçen en yüksek puanlı alınır.
      2) Geçen aday çıkmayan slotlar için: sadeleştirilmiş sorgu + konuya uygun
         atmosfer sorguları → İKİNCİ (ve son) vision çağrısı.
      3) [Wikimedia · AI görsel: bayrakla kapalı]
      4) Bu videoda ZATEN ONAYLANMIŞ bir klibin FARKLI bölümü (başka ofset).
      5) QC'nin reddettiği klip — yalnız videoda hiç onaylı klip yoksa.
      6) Hiçbir şey yoksa eski tek-klip yolu (Wikimedia son çare dahil).
    Vision çağrısı: video başına en çok 2 (eskiden klip başına 1 = 3, artı AI
    görsel denemeleri).

    19 Ara (denetim) — 4. adım kademelendi (bkz. VERICI_AZAMI notu):
      4a) onaylı klibin HİÇ GÖSTERİLMEMİŞ bölümü (verici başına 1, komşu olmayan
          slota, aynalama yok);
      4b) ara kademe: puanı ARA_KADEME_ESIK..eşik arası aday;
      4c) boş slot komşu klibe KATILIR (plan ve sorgular YERİNDE kısalır);
      4d) tekrar: önce verici başına VERICI_AZAMI, sonra tavansız; aynalama yok,
          'tekrar' alanı + log özeti.
    Ayrıca: 6. adım slot başına korunur (düşen slot başarılı slottan dolar),
    toplam ağ süresi AG_BUTCE_SN, sonunda HOOK SEÇİMİ (_hook_klibi_sec).
    DİKKAT: `plan` ve `sorgular` birleştirmede yerinde değişebilir."""
    import gorsel_qc  # noqa: F401  (yoksa burada patlasın → çağıran eski yola düşer)
    global _AG_BITIS, _VISION_YOK, _INDIRME_ARDISIK_HATA, _WIKI_ARDISIK_HATA
    _AG_BITIS = _saat() + AG_BUTCE_SN
    _VISION_YOK = False
    _INDIRME_ARDISIK_HATA = _WIKI_ARDISIK_HATA = 0
    try:
        gorsel_kaynak.onizleme_sifirla()
    except Exception:
        pass
    n = len(plan)
    hafiza = gorsel_kaynak.hafiza_oku()
    gorulen: set[str] = set()
    esikler = [QC_ESIK_HOOK if i == 0 else QC_ESIK_DIGER for i in range(n)]

    # --- 1. tur --------------------------------------------------------------
    tur1: list[list[dict]] = []
    for i, (slot, sorgu) in enumerate(zip(plan, sorgular)):
        adaylar = _adaylari_hazirla(sorgu, slot, i + 1, api_key, hafiza,
                                    ADAY_SLOT_BASINA, gorulen)
        for a in adaylar:
            a["slot"] = i
        tur1.append(adaylar)
    duz = [a for grup in tur1 for a in grup]
    _alt(f"1. tur: {n} sorgu → {len(duz)} aday (önizleme karesiyle, indirme yok)")
    tur1_olculdu = _toplu_puanla(duz, plan)
    # Kareli aday vardı ama hiçbiri puanlanamadı = vision bu koşuda yok (kota /
    # anahtar). 2. turda yeniden denemek kota + bekleme israfı → denenmez.
    vision_yok = (not tur1_olculdu) and any(a.get("kare") for a in duz)
    _VISION_YOK = vision_yok

    secim: list[dict | None] = [None] * n
    onayli: list[bool] = [False] * n
    alinan: set[str] = set()
    for i in range(n):
        aday, ok = _slot_sec(tur1[i], esikler[i], alinan)
        if aday is not None:
            secim[i], onayli[i] = aday, ok
            alinan.add(aday["kimlik"])

    # --- 2. tur: yedek sorgular ---------------------------------------------
    eksik = [i for i in range(n) if secim[i] is None]
    tur2: dict[int, list[dict]] = {i: [] for i in eksik}
    if eksik:
        # 2. turda yalnız SEÇİLMİŞ klipler ve slotun kendi reddedilen adayları
        # atlanır; 1. turda başka slota aday olup seçilmeyen klip burada
        # yeniden aday olabilir (kendi cümlesine göre yeniden puanlanır).
        gorulen2: set[str] = set(alinan)
        # Tek vision çağrısına VISION_AZAMI_KARE kare sığar; çok slot eksikse
        # her slota düşen aday sayısı kısılır ki HİÇBİR aday puansız kalıp
        # "ölçülemedi → kabul" yolundan geçmesin.
        slot_tavani = max(2, min(3 * ADAY_YEDEK_BASINA, VISION_AZAMI_KARE // len(eksik)))
        for i in eksik:
            gorulen2_i = gorulen2 | {a["kimlik"] for a in tur1[i]}
            yedekler = []
            sade = gorsel_kaynak.sorgu_sadelestir(sorgular[i])
            if sade:
                yedekler.append(sade)
            yedekler += gorsel_kaynak.atmosfer_sorgulari(sorgular[i], i, hook=(i == 0), adet=2)
            for q in yedekler:
                if len(tur2[i]) >= slot_tavani:
                    break
                for a in _adaylari_hazirla(q, plan[i], i + 1, api_key, hafiza,
                                           min(ADAY_YEDEK_BASINA, slot_tavani - len(tur2[i])),
                                           gorulen2_i):
                    a["slot"], a["atmosfer"] = i, (q != sade)
                    tur2[i].append(a)
                    gorulen2.add(a["kimlik"])
        duz2 = [a for i in eksik for a in tur2[i]]
        _alt(f"2. tur: {len(eksik)} klip için yedek sorgular → {len(duz2)} aday "
             f"(#{', #'.join(str(i + 1) for i in eksik)})"
             + (" · vision bu koşuda yok, puanlanmayacak" if vision_yok else ""))
        olculdu = _toplu_puanla(duz2, plan) if (duz2 and not vision_yok) else False
        for i in eksik:
            aday, ok = _slot_sec(tur2[i], esikler[i], alinan)
            if aday is None and not olculdu:
                # 2. tur ölçülemedi (kota): genel atmosfer adayı güvenli sayılır
                kalan = [a for a in tur2[i] if a["kimlik"] not in alinan and a.get("atmosfer")]
                aday, ok = (kalan[0], True) if kalan else (None, False)
            if aday is not None:
                secim[i], onayli[i] = aday, ok
                alinan.add(aday["kimlik"])

    # --- indirme -------------------------------------------------------------
    sonuc: list[dict | None] = [None] * n
    for i in range(n):
        if _ag_butcesi_bitti() and any(sonuc):
            print(f"   ↳ ağ bütçesi doldu → #{i + 1} indirilmedi (boş slot 4. adımla dolacak)",
                  flush=True)
            continue
        ham = GECICI_KLASOR / f"ham_{damga}_{i + 1}.mp4"
        siradakiler = [secim[i]] if secim[i] is not None else []
        # seçilen inmezse/çok karanlıksa: aynı slotun eşiği geçen diğer adayları
        siradakiler += [a for a in sorted(tur1[i] + tur2.get(i, []),
                                          key=lambda a: -(a.get("skor") or -1))
                        if a not in siradakiler and a["kimlik"] not in alinan
                        and a.get("skor") is not None and a["skor"] >= esikler[i]]
        for aday in siradakiler:
            try:
                _aday_indir(aday, ham)
            except (requests.RequestException, RuntimeError, OSError) as e:
                print(f"   ↳ #{i + 1} indirilemedi ({str(e)[:70]}) → sıradaki aday", flush=True)
                continue
            parlak = _klip_parlaklik(ham)
            if i > 0 and 0 <= parlak < ADAY_KARANLIK_RED * 0.75 and aday is not siradakiler[-1]:
                # önizleme karesi aydınlıktı ama klibin ilk saniyeleri siyaha yakın
                print(f"   ↳ #{i + 1} klip karanlık çıktı ({parlak:.0f}/255) → sıradaki aday",
                      flush=True)
                continue
            alinan.add(aday["kimlik"])
            gorsel_kaynak.video_ici_isaretle(aday["kimlik"])
            sonuc[i] = {
                "yol": ham, "ofset": 0.0, "ayna": False, "foto": False, "qc_red": False,
                "parlaklik": parlak,
                "kimlik": aday["kimlik"], "skor": aday.get("skor"), "sorgu": aday["sorgu"],
                "boyut": aday.get("boyut", ("?", "?")), "kaynak_sure": aday.get("sure") or 0.0,
                "kaynak": (f"Pexels · {aday.get('yazar', '?')}"
                           + (" (30 gün içinde kullanılmıştı)" if aday.get("bayat") else "")
                           + ("" if aday.get("skor") is not None else " (QC ölçülemedi)")),
            }
            break

    # --- yedek zincirinin devamı --------------------------------------------
    bos = [i for i in range(n) if sonuc[i] is None]
    for i in bos:
        ham = GECICI_KLASOR / f"ham_{damga}_{i + 1}.mp4"
        # 3) Wikimedia / AI — yalnız bayrak açıksa
        if AI_GORSEL_ACIK:
            ai_png = ham.with_suffix(".ai.png")
            try:
                if gemini_gorsel_uret(sorgular[i], ai_png, plan[i].get("cumle", "")):
                    foto_video_yap(ai_png, ham, plan[i]["sure"] + CROSSFADE_SN, hareket=i)
                    sonuc[i] = {"yol": ham, "ofset": 0.0, "ayna": False, "foto": True,
                                "qc_red": False, "kimlik": None, "skor": None,
                                "sorgu": sorgular[i], "kaynak_sure": 0.0,
                                "boyut": (HEDEF_GENISLIK, HEDEF_YUKSEKLIK),
                                "kaynak": f"AI-Gemini: {sorgular[i]}"}
                    continue
            except Exception as e:
                print(f"   ↳ AI görsel düştü ({str(e)[:70]})", flush=True)
        if WIKIMEDIA_ACIK:
            try:
                foto = ham.with_suffix(".jpg")
                bilgi = wikimedia_foto_indir(sorgular[i], foto)
                foto_video_yap(foto, ham, plan[i]["sure"] + CROSSFADE_SN, hareket=i)
                sonuc[i] = {"yol": ham, "ofset": 0.0, "ayna": False, "foto": True,
                            "qc_red": False, "kimlik": None, "skor": None,
                            "sorgu": sorgular[i], "kaynak_sure": 0.0,
                            "boyut": bilgi.get("boyut", ("?", "?")),
                            "kaynak": f"Wikimedia: {bilgi.get('title', '?')[:30]}"}
                continue
            except Exception as e:
                print(f"   ↳ Wikimedia '{sorgular[i]}' de fail ({str(e)[:70]})", flush=True)

    # 4) Onaylı bir klibin bölümleri — 19 Ara (denetim): KADEMELİ.
    # (Eski kural, tarihçe için: sınırsız verici; bölüm yetmezse 'kısmen örtüşür
    #  → aynala', klip kısaysa 'aynı bölüm, aynalı'. Ölçüm d_e2e_tek.py: 7 slot
    #  aynı klibin aynalı kopyası, yazılar ters.)
    def _gercek(k) -> bool:
        return isinstance(k, dict) and "yol" in k

    def _onayli_verici(j: int) -> bool:
        k = sonuc[j]
        return (_gercek(k) and not k.get("foto") and not k.get("qc_red")
                and k.get("verici") is None and not k.get("ara_kademe"))

    kullanim: dict[int, float] = {}     # verici slot → gösterilen son saniye
    verilen: dict[int, int] = {}        # verici slot → kaç slota verildi
    baslangiclar: dict[int, list[float]] = {}   # verici → kullanılan bölüm başları

    def _uzak_ofset(j: int, gerek: float) -> float:
        """Tekrar zorunluysa: daha önce kullanılan bölüm başlarından EN UZAK ofset
        (aynı 2-3 sn'lik parçanın art arda gelmesi yerine klibin farklı yerleri)."""
        ust = max(0.0, _kaynak_sure(j) - gerek - 0.1)
        kullanilan = baslangiclar.get(j, [float(sonuc[j].get("ofset") or 0.0)])
        adaylar_o = [round(x * 0.25, 2) for x in range(int(ust / 0.25) + 1)] or [0.0]
        return max(adaylar_o, key=lambda o: min(abs(o - u) for u in kullanilan))

    def _kaynak_sure(j: int) -> float:
        if not sonuc[j].get("kaynak_sure"):
            sonuc[j]["kaynak_sure"] = _video_suresi(sonuc[j]["yol"])
        return float(sonuc[j]["kaynak_sure"] or 0.0)

    def _kullanilan(j: int) -> float:
        return kullanim.get(j, float(sonuc[j].get("ofset") or 0.0) + plan[j]["sure"] + CROSSFADE_SN)

    def _bos_bolum(j: int) -> float:
        return _kaynak_sure(j) - _kullanilan(j)

    def _verici_kayit(i: int, j: int, ofset: float, tekrar: int) -> None:
        gerek = plan[i]["sure"] + CROSSFADE_SN
        verilen[j] = verilen.get(j, 0) + 1
        sonuc[j]["verildi"] = verilen[j]
        baslangiclar.setdefault(j, [float(sonuc[j].get("ofset") or 0.0)]).append(ofset)
        kullanim[j] = max(_kullanilan(j), ofset + gerek)
        sonuc[i] = {**sonuc[j], "ofset": round(ofset, 2), "ayna": False, "verici": j,
                    "skor": None, "sorgu": sorgular[i], "tekrar": tekrar, "verildi": 0,
                    "kaynak": (f"onaylı #{j + 1} klibinin "
                               + ("TEKRARI" if tekrar else "gösterilmemiş bölümü")
                               + f" ({ofset:.1f}. sn)")}
        print(f"   ↳ #{i + 1} '{sorgular[i]}' için uygun klip yok → {sonuc[i]['kaynak']}",
              flush=True)

    # 4a) hiç gösterilmemiş bölüm: verici başına 1, komşu olmayan slota
    for i in [j for j in range(n) if sonuc[j] is None]:
        gerek = plan[i]["sure"] + CROSSFADE_SN
        vericiler = [j for j in range(n) if _onayli_verici(j) and verilen.get(j, 0) < 1
                     and abs(j - i) > 1 and _bos_bolum(j) >= gerek + 0.3]
        if vericiler:
            j = max(vericiler, key=_bos_bolum)
            _verici_kayit(i, j, _kullanilan(j) + 0.3, 0)

    # 4b) ara kademe: kendi cümlesine göre puanı ARA_KADEME_ESIK..eşik arası aday
    for i in [j for j in range(n) if sonuc[j] is None]:
        if _ag_butcesi_bitti():
            break
        ham = GECICI_KLASOR / f"ham_{damga}_{i + 1}.mp4"
        ara = sorted((a for a in tur1[i] + tur2.get(i, [])
                      if a["kimlik"] not in alinan and a.get("skor") is not None
                      and ARA_KADEME_ESIK <= a["skor"] < esikler[i]),
                     key=lambda a: -a["skor"])
        for aday in ara:
            try:
                _aday_indir(aday, ham)
            except (requests.RequestException, RuntimeError, OSError) as e:
                print(f"   ↳ #{i + 1} ara kademe indirilemedi ({str(e)[:60]})", flush=True)
                continue
            parlak = _klip_parlaklik(ham)
            if 0 <= parlak < ADAY_KARANLIK_RED * 0.75:
                continue
            alinan.add(aday["kimlik"])
            gorsel_kaynak.video_ici_isaretle(aday["kimlik"])
            sonuc[i] = {
                "yol": ham, "ofset": 0.0, "ayna": False, "foto": False, "qc_red": False,
                "ara_kademe": True, "parlaklik": parlak,
                "kimlik": aday["kimlik"], "skor": aday.get("skor"), "sorgu": aday["sorgu"],
                "boyut": aday.get("boyut", ("?", "?")), "kaynak_sure": aday.get("sure") or 0.0,
                "kaynak": f"Pexels · {aday.get('yazar', '?')} (ara kademe, QC {aday['skor']}/10)",
            }
            print(f"   ↳ #{i + 1} ara kademe aday kullanıldı (QC {aday['skor']}/10, "
                  f"'{aday['sorgu']}')", flush=True)
            break

    # 4c) birleştirme: boş slot komşu (kendi klibi olan) slota katılır →
    #     daha az ama daha uzun kesme. Hook slotu (0) birleşmez / büyütülmez.
    birlesme: list[tuple[int, int]] = []
    emici: set[int] = set()
    for i in [j for j in range(n) if sonuc[j] is None]:
        if i == 0:
            continue
        for j in (i - 1, i + 1):
            if not (1 <= j < n) or j in emici or not _gercek(sonuc[j]):
                continue
            k = sonuc[j]
            if (k.get("foto") or k.get("verici") is not None or verilen.get(j, 0)
                    or k.get("tekrar")):
                continue
            yeni = plan[j]["sure"] + plan[i]["sure"]
            if yeni > BIRLESIK_AZAMI_SN:
                continue
            if _kaynak_sure(j) - float(k.get("ofset") or 0.0) < yeni + CROSSFADE_SN:
                continue
            birlesme.append((i, j))
            emici.add(j)
            sonuc[i] = {"birlesik": j}
            print(f"   ↳ #{i + 1} için uygun klip yok → #{j + 1} klibine katıldı "
                  f"(tek kesme {yeni:.1f} sn)", flush=True)
            break

    # 4d) tekrar: önce verici başına VERICI_AZAMI, sonra tavansız (QC-red yalnız
    #     hiç onaylı klip yoksa kalsın diye). Aynalama YOK; 'tekrar' kaydedilir.
    for tavanli in (True, False):
        for i in [j for j in range(n) if sonuc[j] is None]:
            vericiler = [j for j in range(n) if _onayli_verici(j)
                         and (not tavanli or verilen.get(j, 0) < VERICI_AZAMI)]
            if not vericiler:
                break
            uzak = [j for j in vericiler if abs(j - i) > 1] or vericiler
            j = max(uzak, key=lambda v: (-verilen.get(v, 0), _bos_bolum(v)))
            gerek = plan[i]["sure"] + CROSSFADE_SN
            kaynak_sure, kull = _kaynak_sure(j), _kullanilan(j)
            if kaynak_sure - kull >= gerek + 0.3:
                _verici_kayit(i, j, kull + 0.3, 0)
            else:
                _verici_kayit(i, j, _uzak_ofset(j, gerek), verilen.get(j, 0) + 1)

    # 5) QC-red klip — yalnız hiç onaylı klip yoksa buraya kalır
    for i in [j for j in range(n) if sonuc[j] is None]:
        if _ag_butcesi_bitti() and any(_gercek(k) for k in sonuc):
            break
        ham = GECICI_KLASOR / f"ham_{damga}_{i + 1}.mp4"
        redler = sorted((a for a in tur1[i] + tur2.get(i, []) if a["kimlik"] not in alinan),
                        key=lambda a: -(a.get("skor") or 0))
        for aday in redler:
            try:
                _aday_indir(aday, ham)
            except (requests.RequestException, RuntimeError, OSError):
                continue
            alinan.add(aday["kimlik"])
            gorsel_kaynak.video_ici_isaretle(aday["kimlik"])
            print(f"   ↳ Son çare: Pexels QC-red klibi zorla kullan (#{i + 1}, "
                  f"skor {aday.get('skor')}) — videoda hiç onaylı klip yok", flush=True)
            sonuc[i] = {"yol": ham, "ofset": 0.0, "ayna": False, "foto": False,
                        "qc_red": True, "kimlik": aday["kimlik"], "skor": aday.get("skor"),
                        "sorgu": aday["sorgu"], "boyut": aday.get("boyut", ("?", "?")),
                        "kaynak_sure": aday.get("sure") or 0.0,
                        "kaynak": f"Pexels(QC-red): {aday['sorgu']}"}
            break

    # 6) Hâlâ boş slot: eski tek-klip yolu (Pexels'e hiç ulaşılamadıysa
    #    Wikimedia son çare burada; o da olmazsa eskisi gibi RuntimeError).
    # 19 Ara (denetim): SLOT BAŞINA korunur. Eskiden ilk slotun hatası (ör.
    # Wikimedia 'too busy') tüm klipleri_topla'yı düşürüyor, başarılı slotlar da
    # kayboluyordu (kos.py C: çıkış 4). Düşen slot başarılı bir slotun klibiyle
    # dolar; yalnız HİÇ slot dolmazsa RuntimeError.
    dusen: list[int] = []
    son_hata: Exception | None = None
    for i in [j for j in range(n) if sonuc[j] is None]:
        ham = GECICI_KLASOR / f"ham_{damga}_{i + 1}.mp4"
        if _ag_butcesi_bitti() and any(_gercek(k) for k in sonuc):
            dusen.append(i)
            continue
        try:
            bilgi = gorsel_kaynak_indir(sorgular[i], ham, plan[i]["sure"] + CROSSFADE_SN,
                                        api_key, baslik=plan[i].get("cumle", ""), sira=i + 1,
                                        vision=not _VISION_YOK)
        except Exception as e:
            print(f"   ↳ #{i + 1} eski tek-klip yolu da düştü ({str(e)[:90]})", flush=True)
            dusen.append(i)
            son_hata = e
            continue
        kaynak = str(bilgi.get("fotograf", "?"))
        sonuc[i] = {"yol": ham, "ofset": 0.0, "ayna": False,
                    "foto": kaynak.startswith(("Wikimedia:", "AI-Gemini:")),
                    "qc_red": bool(bilgi.get("qc_red")) or kaynak.startswith("Pexels(QC-red):"),
                    "kimlik": bilgi.get("kimlik"), "skor": None, "sorgu": sorgular[i],
                    "boyut": bilgi.get("boyut", ("?", "?")),
                    "kaynak_sure": bilgi.get("sure") or 0.0, "kaynak": kaynak}
    if dusen:
        dolu = [j for j in range(n) if _gercek(sonuc[j]) and sonuc[j].get("verici") is None]
        if not dolu:
            raise son_hata if isinstance(son_hata, RuntimeError) else RuntimeError(
                f"hiçbir slot için klip bulunamadı ({str(son_hata)[:120]})")
        for i in dusen:
            uzak = [j for j in dolu if abs(j - i) > 1] or dolu
            j = min(uzak, key=lambda v: (verilen.get(v, 0), abs(v - i)))
            gerek = plan[i]["sure"] + CROSSFADE_SN
            kaynak_sure, kull = _kaynak_sure(j), _kullanilan(j)
            if kaynak_sure - kull >= gerek + 0.3:
                _verici_kayit(i, j, kull + 0.3, 0)
            else:
                _verici_kayit(i, j, _uzak_ofset(j, gerek), verilen.get(j, 0) + 1)

    # 7) Birleştirmeleri uygula: plan / sorgular / sonuç YERİNDE kısalır
    if birlesme:
        katil = dict(birlesme)                  # boş slot → emici slot
        eski_yeni: dict[int, int] = {}
        yeni_plan, yeni_sorgu, yeni_sonuc = [], [], []
        for k in range(n):
            if k in katil:
                continue
            p_ = dict(plan[k])
            for i, j in birlesme:
                if j == k:
                    p_["bas"] = round(min(p_["bas"], plan[i]["bas"]), 3)
                    p_["bit"] = round(max(p_["bit"], plan[i]["bit"]), 3)
                    p_["sure"] = round(p_["bit"] - p_["bas"], 3)
                    ilk, ikinci = (plan[i], p_) if i < k else (p_, plan[i])
                    p_["metin"] = " ".join(x for x in (ilk.get("metin"), ikinci.get("metin")) if x)
            eski_yeni[k] = len(yeni_plan)
            yeni_plan.append(p_)
            yeni_sorgu.append(sorgular[k])
            yeni_sonuc.append(sonuc[k])
        for k in yeni_sonuc:
            if k.get("verici") is not None:
                k["verici"] = eski_yeni.get(k["verici"], k["verici"])
        plan[:] = yeni_plan
        sorgular[:] = yeni_sorgu
        sonuc = yeni_sonuc
        n = len(plan)
        _alt(f"Birleştirme: {len(birlesme)} boş slot komşu klibe katıldı → {n} klip")

    # 8) HOOK SEÇİMİ (yönetici kararı, ek Gemini çağrısı YOK)
    try:
        _hook_klibi_sec(sonuc)
    except Exception as h:
        print(f"   ↳ hook seçimi atlandı ({str(h)[:80]})", flush=True)

    _tekrar = sum(1 for k in sonuc if k.get("tekrar"))
    _bolum = sum(1 for k in sonuc if k.get("verici") is not None and not k.get("tekrar"))
    _ara = sum(1 for k in sonuc if k.get("ara_kademe"))
    _alt(f"Klip özeti: {n} klip · özgün {n - _tekrar - _bolum} · aynı klibin gösterilmemiş "
         f"bölümü {_bolum} · TEKRAR {_tekrar} · ara kademe {_ara} · birleştirme {len(birlesme)}")
    return sonuc  # type: ignore[return-value]


def _klip_hareket(klip: Path, baslangic: float = 0.0, sure: float = 2.0) -> float:
    """19 Ara (denetim): ardışık kare farkının ortalama YAVG'si (0-255).
    Durağan kare ≈0,00; ölçülen hareketli test klipleri 0,5-24. Ölçülemezse -1."""
    try:
        sonuc = subprocess.run(
            [FFMPEG, "-hide_banner", "-loglevel", "info",
             *(["-ss", f"{baslangic:.2f}"] if baslangic > 0.05 else []),
             "-t", f"{sure:.1f}", "-i", str(klip), "-vf",
             "scale=160:-2,format=gray,tblend=all_mode=difference,signalstats,"
             "metadata=print:key=lavfi.signalstats.YAVG",
             "-f", "null", "-"],
            capture_output=True, text=True, timeout=60)
        degerler = [float(p.split("=")[1]) for p in sonuc.stderr.split()
                    if p.startswith("lavfi.signalstats.YAVG=")]
        return sum(degerler) / len(degerler) if degerler else -1.0
    except Exception:
        return -1.0


def _hook_klibi_sec(sonuc: list[dict]) -> None:
    """19 Ara (denetim) — YÖNETİCİ KARARI: ilk klip, EN YÜKSEK puanlı + hareketli
    + aydınlık özgün klip olsun (hook QC reddi videoyu yayından atıyor; günde
    en çok 2). Puanlar toplu vision'dan zaten var → ek Gemini çağrısı yok.
    Nitelik: parlaklık ≥ HOOK_PARLAKLIK_TABANI ve hareket ≥ HOOK_HAREKET_ESIK.
    Mevcut ilk klip nitelikliyse ve puanı en iyiden düşük değilse yerinde kalır
    (anlatıyla eşleşme korunur). Başka slota bölüm vermiş klip taşınmaz
    (taşınırsa bölümler örtüşür)."""
    if not sonuc:
        return

    def _ozgun(k) -> bool:
        return (isinstance(k, dict) and "yol" in k and not k.get("foto")
                and not k.get("qc_red") and k.get("verici") is None and not k.get("tekrar"))

    nitelikli: list[int] = []
    for i, k in enumerate(sonuc):
        if not _ozgun(k):
            continue
        ofset = float(k.get("ofset") or 0.0)
        if k.get("parlaklik") is None or ofset > 0.05:
            k["parlaklik"] = _klip_parlaklik(k["yol"], baslangic=ofset)
        k["hareket"] = _klip_hareket(k["yol"], baslangic=ofset)
        if k["parlaklik"] >= HOOK_PARLAKLIK_TABANI and k["hareket"] >= HOOK_HAREKET_ESIK:
            nitelikli.append(i)
    if not nitelikli:
        _alt("Hook seçimi: aydınlık + hareketli özgün klip yok → ilk klip yerinde")
        return

    def _anahtar(i: int):
        s_ = sonuc[i].get("skor")
        return (s_ if s_ is not None else -1, sonuc[i]["hareket"])

    en_iyi = max(nitelikli, key=_anahtar)
    if en_iyi == 0:
        _alt(f"Hook seçimi: ilk klip zaten en iyi (QC {sonuc[0].get('skor')}, parlaklık "
             f"{sonuc[0]['parlaklik']:.0f}, hareket {sonuc[0]['hareket']:.2f})")
        return
    if 0 in nitelikli and _anahtar(0)[0] >= _anahtar(en_iyi)[0]:
        _alt("Hook seçimi: ilk klip nitelikli ve puanı en iyiye eşit → yerinde")
        return
    if sonuc[0].get("verildi"):
        # mevcut ilk klip başka slotlara bölüm vermiş: daha uzun slota taşınırsa
        # gösterdiği bölüm verilen bölümlerle örtüşür → taşınmaz.
        _alt("Hook seçimi: ilk klip başka slota bölüm verdiği için yerinde kaldı")
        return
    sonuc[0], sonuc[en_iyi] = sonuc[en_iyi], sonuc[0]
    _alt(f"Hook seçimi: #{en_iyi + 1} başa alındı (QC {sonuc[0].get('skor')}, parlaklık "
         f"{sonuc[0]['parlaklik']:.0f}, hareket {sonuc[0]['hareket']:.2f}); eski ilk klip "
         f"#{en_iyi + 1}'e geçti")


def klip_kirp_normalize(kaynak: Path, hedef: Path, sure_sn: float,
                        hook: bool = False, olculen_parlaklik: float = -1.0,
                        baslangic_sn: float = 0.0, ayna: bool = False) -> None:
    """
    Kaynağı 1080×1920'a normalize eder + KEN BURNS yavaş içe-zoom (statik
    stok bile sinematik/dinamik görünür → retention). TAM `sure_sn` saniye;
    kaynak yetmezse -stream_loop -1 ile döngüye alınır.

    19 Ara: `baslangic_sn` (klibin kullanılacak bölümünün başı — aynı onaylı
    klibin FARKLI bölümünü kullanmak için) ve `ayna` (yatay çevirme: aynı
    bölüm mecburen tekrar kullanılıyorsa farklı görünsün).
    """
    filtre = (
        f"scale={HEDEF_GENISLIK}:{HEDEF_YUKSEKLIK}:force_original_aspect_ratio=increase,"
        f"crop={HEDEF_GENISLIK}:{HEDEF_YUKSEKLIK},"
        + ("hflip," if ayna else "") +
        # 15 Eyl: ÇİFT ZOOM kaldırıldı — foto_video_yap'ın Ken Burns'ü üstüne
        # buradaki zoompan biniyor, kadrajı gereksiz sıkıyordu (CB'deki "ekrana
        # sığmamış" şikâyetinin sebeplerinden biri). Hareket zaten kaynakta.
        f"fps=30,setsar=1,"
        f"{_grade(hook, olculen_parlaklik)}"
    )
    _ffmpeg_calistir(
        [
            "-stream_loop", "-1",
            *(["-ss", f"{baslangic_sn:.3f}"] if baslangic_sn > 0.05 else []),
            "-i", str(kaynak),
            "-t", f"{sure_sn:.3f}",
            "-vf", filtre,
            "-r", "30",
            "-an",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", VIDEO_CRF,
            "-pix_fmt", "yuv420p",
            str(hedef),
        ]
    )


def klipleri_birlestir(klipler: list[Path], hedef: Path,
                       klip_sure: float | None = None,
                       crossfade: float = CROSSFADE_SN,
                       sureler: list[float] | None = None) -> None:
    """
    Klipleri birleştirir. klip_sure verilirse xfade ile YUMUŞAK GEÇİŞ
    (meditatif akış); yoksa eski sert-kesim concat (geriye-uyum).
    Tüm klipler eşit `klip_sure` uzunlukta (klip_kirp_normalize -t ile sabit).
    Toplam süre korunur: ana akış klip süresini crossfade'e göre uzatır.

    19 Ara: `sureler` — klipler artık EŞİT DEĞİL (hook ≤3 sn, diğerleri cümle
    sınırına göre). Her klibin render edilmiş uzunluğu verilirse xfade ofsetleri
    ona göre hesaplanır. xfade düşerse sert kesim concat'e düşülür (video çıkar).
    """
    n = len(klipler)
    if n == 1:
        shutil.copyfile(klipler[0], hedef)
        return

    def _sert_kesim(kirp: float = 0.0) -> None:
        # Eski yöntem — sert kesim (re-encode yok)
        liste = GECICI_KLASOR / "concat_list.txt"
        # 19 Ara (denetim): xfade yolu için klipler +crossfade payıyla render
        # ediliyor; sert kesime düşülünce bu pay toplanıp videoyu uzatıyordu
        # (ölçüm: xfade 37,60 sn · sert kesim 38,80 sn · ses 37,58 sn → her
        # kesme bir öncekinden 0,18 sn geç, son 1,2 sn '-shortest' ile kırpılır).
        # `kirp` > 0 ise son klip hariç her klip 'outpoint' ile o kadar kısaltılır
        # ve yeniden kodlanır (outpoint akış kopyasında kare-doğru değil). Bu yol
        # düşerse eski kopya-birleştirme aynen çalışır.
        if kirp > 0 and sureler and len(sureler) == n:
            satirlar = []
            for i, p in enumerate(klipler):
                satirlar.append(f"file '{p.resolve()}'")
                if i < n - 1:
                    satirlar.append(f"outpoint {max(0.1, sureler[i] - kirp):.3f}")
            liste.write_text("\n".join(satirlar), encoding="utf-8")
            try:
                _ffmpeg_calistir(["-f", "concat", "-safe", "0", "-i", str(liste),
                                  "-r", "30", "-an", "-c:v", "libx264", "-preset", "veryfast",
                                  "-crf", VIDEO_CRF, "-pix_fmt", "yuv420p", str(hedef)])
                return
            except RuntimeError as h:
                print(f"   ↳ kırpmalı sert kesim düştü ({str(h)[:80]}) → kopya birleştirme",
                      flush=True)
        liste.write_text("\n".join(f"file '{p.resolve()}'" for p in klipler), encoding="utf-8")
        _ffmpeg_calistir(["-f", "concat", "-safe", "0", "-i", str(liste), "-c", "copy", str(hedef)])

    if (not klip_sure and not sureler) or crossfade <= 0:
        _sert_kesim()
        return

    # xfade zinciri: offset_i = i*(L - d)   (eşit klip)
    # 19 Ara, değişken klip: offset_i = Σ_{j<i} (L_j − d)
    d = crossfade
    uzunluk = list(sureler) if sureler else [klip_sure] * n
    if len(uzunluk) != n or min(uzunluk) <= d + 0.05:
        _sert_kesim(kirp=d if (sureler and len(uzunluk) == n) else 0.0)
        return
    girdiler: list[str] = []
    for p in klipler:
        girdiler += ["-i", str(p)]
    onceki = "[0:v]"
    fc: list[str] = []
    birikim = 0.0
    for i in range(1, n):
        cikti = "[vout]" if i == n - 1 else f"[x{i}]"
        birikim += uzunluk[i - 1] - d
        fc.append(f"{onceki}[{i}:v]xfade=transition=fade:duration={d:.3f}:offset={birikim:.3f}{cikti}")
        onceki = cikti
    try:
        _ffmpeg_calistir(
            girdiler + [
                "-filter_complex", ";".join(fc),
                "-map", "[vout]",
                "-r", "30", "-an",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", VIDEO_CRF,
                "-pix_fmt", "yuv420p",
                str(hedef),
            ]
        )
    except RuntimeError as h:
        if not sureler:
            raise
        print(f"   ↳ xfade düştü ({str(h)[:80]}) → sert kesimle birleştiriliyor", flush=True)
        _sert_kesim(kirp=d)


# 19 Ara — HOOK YAZISI: güvenli bölge + yazı tipi
# Shorts arayüzü alt ~%20'yi (başlık, kanal, müzik) ve sağ kenarı (beğen/yorum/
# paylaş düğmeleri) kapatır; üstte de arama/kamera simgeleri var. Yazı üstten
# 300 px (ekranın %16'sı) aşağıda, solda 90 / sağda 190 px boşlukla durur.
HOOK_YAZI_SOL = 90
HOOK_YAZI_SAG = 190
HOOK_YAZI_UST = 300
HOOK_YAZI_AZAMI_PUNTO = 150   # altyazı (seslendirici, 19 Ara) 140 punto; kanca ondan küçük kalmasın
HOOK_YAZI_ASGARI_PUNTO = 72
HOOK_YAZI_TEK_SATIR_PUNTO = 120   # tek satır bu puntoya ulaşıyorsa bölünmez
HOOK_FONT = "Anton"
FONT_KLASOR = PANEL_KOK / "fonts"
# libass "punto"yu em olarak değil, fontun usWinAscent+usWinDescent yüksekliği
# olarak yorumlar. Anton: (2876+674)/2048 = 1,733 em → em = punto × 0,577.
# (Pillow'un getmetrics() değeri hhea tablosundandır = 1,505 em; onunla ölçünce
#  genişlik %15 fazla çıkıyordu. ÖLÇÜM: 128 puntoda 'İÇİNDEKİ SESSİZLİĞİ DİNLE'
#  hhea hesabıyla 800 px bekleniyordu, gerçek karede 708 px.)
ANTON_EM_ORANI = 2048 / 3550


def _ass_yazi_genisligi(metin: str, punto: float) -> float:
    """Anton ile `metin`in ASS'te kaplayacağı genişlik (px). libass punto'yu
    satır yüksekliği (çıkıcı+inici) olarak yorumlar — Pillow'un em ölçüsü ona
    göre ölçeklenir. Ölçülemezse dar font için kaba tahmin."""
    try:
        from PIL import ImageFont
        f = ImageFont.truetype(str(FONT_KLASOR / "Anton-Regular.ttf"), 1000)
        # + harf arası (\\fsp1) + iki yanda dış çizgi (\\bord7)
        return f.getlength(metin) * punto * ANTON_EM_ORANI / 1000.0 + len(metin) + 14
    except Exception:
        return len(metin) * punto * 0.40


def _hook_yazi_yerlestir(metin: str) -> tuple[str, int]:
    """Kanca yazısını en çok 2 satıra, KELİME SINIRINDAN böler ve güvenli
    genişliğe sığan en büyük puntoyu seçer. Döner (ASS metni, punto)."""
    kelimeler = metin.split()
    genislik = (1080 - HOOK_YAZI_SOL - HOOK_YAZI_SAG) * 0.97   # %3 ölçüm payı
    secenekler = [[metin]]
    for i in range(1, len(kelimeler)):
        secenekler.append([" ".join(kelimeler[:i]), " ".join(kelimeler[i:])])

    def _sigan_punto(satirlar: list[str]) -> float:
        punto = float(HOOK_YAZI_AZAMI_PUNTO)
        for _ in range(4):      # genişlik puntoyla tam doğrusal değil (sabit dış çizgi payı)
            en_genis = max(_ass_yazi_genisligi(s_, punto) for s_ in satirlar) or 1.0
            if en_genis <= genislik:
                break
            punto *= genislik / en_genis * 0.995
        return punto

    tek = _sigan_punto([metin])
    if tek >= HOOK_YAZI_TEK_SATIR_PUNTO or len(kelimeler) < 2:
        return metin, int(max(HOOK_YAZI_ASGARI_PUNTO, tek))
    # İki satır: en büyük punto; eşitlikte satır genişlikleri en DENGELİ bölüm
    en_iyi, en_anahtar = [metin], (tek, 0.0)
    for satirlar in secenekler[1:]:
        punto = _sigan_punto(satirlar)
        g = [_ass_yazi_genisligi(s_, 100.0) for s_ in satirlar]
        anahtar = (round(punto), -abs(g[0] - g[1]))
        if anahtar > (round(en_anahtar[0]), en_anahtar[1]) or en_iyi == [metin]:
            en_iyi, en_anahtar = satirlar, (punto, anahtar[1])
    return "\\N".join(en_iyi), int(max(HOOK_YAZI_ASGARI_PUNTO, en_anahtar[0]))


def _hook_ass_satiri(hook_metin: str, kanca: str = "", bitis_sn: float = 2.6,
                     stil: str = "Pop") -> str:
    """Üst-orta büyük başlık (libass — font güvenli).
    Normal: ilk 2.6sn hook. SEDA modu (MOD_SEDA): tüm video boyunca KALICI
    dekoratif GOLD başlık (oracle/etkileşim sorusu) — @sedademirdogenn tarzı."""
    seda = bool(os.environ.get("MOD_SEDA"))
    t = " ".join(hook_metin.replace("{", "").replace("}", "").split())
    if seda:
        # Başlık: ilk cümlenin vurucu kısmı. Virgülden önceki bölüm yeterince
        # uzunsa onu al (daha temiz başlık). Kelime sınırında ~50 char'a kır.
        ham = t.split(".")[0].strip()
        if "," in ham and len(ham.split(",")[0].split()) >= 4:
            ham = ham.split(",")[0].strip()
        if len(ham) > 50:
            ham = ham[:50].rsplit(" ", 1)[0]
        ilk = ham.strip()
        if not ilk:
            return ""
        # an8=üst-orta, KALICI (0→9:59), gold metin + kalın koyu kenar (kutu hissi)
        return (f"Dialogue: 1,0:00:00.00,0:09:59.00,{stil},,0,0,0,,"
                f"{{\\an8\\fs60\\b1\\bord9\\shad3\\1c&H30C8F5&\\3c&H101010&\\fad(300,0)}}{ilk}\n")
    # Normal: ilk cümle / ilk ~7 kelime, max 58 karakter, 2.6sn
    # 19 Ara — YUKARIDAKİ KURAL KALDIRILDI. İlk cümlenin ilk 7 kelimesi alınıp
    # [:58] ile KARAKTERDEN kesiliyordu: 'Sabah uyandığında unuttuğunu sandığın
    # rüyalar aslında hiçb' (kelime ortası), 'Tao Te Jing'in dokuzuncu bölümünde
    # su bardaktan' (yarım cümle) — üstelik aynı sözler aynı anda altyazıda da
    # vardı. Hook QC gerekçeleri: 'incomplete text', 'truncated text and
    # repetitive ca...'. Artık yalnız AYRI, TAM ve KISA bir kanca basılır
    # (seslendiricinin yan dosyası ya da sahne_sorgulari_uret'in kancası;
    # kanca_gecerli_mi ile denetlenir). Kanca yoksa üst yazı HİÇ basılmaz —
    # kesik ve tekrar eden yazı, yazısız kareden kötüdür.
    kanca = " ".join(str(kanca or "").replace("{", "").replace("}", "").split()).strip(" .")
    if not kanca:
        return ""
    metin, punto = _hook_yazi_yerlestir(_tr_buyuk(kanca))
    bitis = max(1.8, min(3.5, bitis_sn))
    return (f"Dialogue: 1,0:00:00.00,{_ass_zaman_sn(bitis)},{stil},,"
            f"{HOOK_YAZI_SOL},{HOOK_YAZI_SAG},{HOOK_YAZI_UST},,"
            f"{{\\an8\\fn{HOOK_FONT}\\fs{punto}\\b0\\fscx100\\fscy100\\fsp1\\bord7\\shad3"
            f"\\1c&H30F5F8&\\3c&H000000&\\q2\\fad(150,350)}}{metin}\n")


def _ass_zaman_sn(sn: float) -> str:
    sn = max(0.0, sn)
    saat, kalan = divmod(sn, 3600)
    dk, s_ = divmod(kalan, 60)
    return f"{int(saat)}:{int(dk):02d}:{s_:05.2f}"


def _ass_ilk_stil(ass_yolu: Path) -> str:
    """ASS'teki ilk stilin adı (hook satırı ona bağlanır). Okunamazsa 'Pop'."""
    try:
        for satir in Path(ass_yolu).read_text(encoding="utf-8", errors="replace").splitlines():
            if satir.startswith("Style:"):
                return satir.split(":", 1)[1].split(",")[0].strip() or "Pop"
    except Exception:
        pass
    return "Pop"


def _ass_font_adlari(ass_yolu: Path) -> list[str]:
    adlar = []
    try:
        for satir in Path(ass_yolu).read_text(encoding="utf-8", errors="replace").splitlines():
            if satir.startswith("Style:"):
                alan = satir.split(":", 1)[1].split(",")
                if len(alan) > 1 and alan[1].strip() not in adlar:
                    adlar.append(alan[1].strip())
    except Exception:
        pass
    return adlar


def _fontlari_hazirla() -> tuple[str, list[str]]:
    """Repo içindeki fonts/ klasörünü geçici klasöre kopyalar. Döner
    (ffmpeg'e verilecek göreli klasör adı ya da "", bulunan font aileleri)."""
    try:
        if not FONT_KLASOR.is_dir():
            return "", []
        dosyalar = [f for f in FONT_KLASOR.iterdir() if f.suffix.lower() in (".ttf", ".otf")]
        if not dosyalar:
            return "", []
        hedef = GECICI_KLASOR / "fonts"
        hedef.mkdir(exist_ok=True)
        aileler: list[str] = []
        for f in dosyalar:
            shutil.copyfile(f, hedef / f.name)
            try:
                from PIL import ImageFont
                aileler.append(ImageFont.truetype(str(f), 20).getname()[0])
            except Exception:
                aileler.append(f.stem.split("-")[0])
        return "fonts", aileler
    except Exception as h:
        print(f"   ↳ fonts/ hazırlanamadı ({str(h)[:60]}) — sistem fontuyla devam", flush=True)
        return "", []


# 19 Ara (denetim) — YAZI TİPİ DOĞRULAMASI. Ölçüm (denet_AK_ci/font_test):
# fontsdir'siz ya da Anton yüklenemeyen yakmada libass HATA VERMEDEN yedek
# fonta düşüyor ('(Anton) -> Helvetica' / Ubuntu'da DejaVu Sans) ve ASS hâlâ
# Anton-140 istediği için 376 karenin 108-122'sinde altyazı kare kenarından
# KESİLİYORDU ('MÜKEMMELİYETÇİLİĞİNDEN'); hiçbir kapı yakalamıyordu. Artık yakma
# '-loglevel verbose' ile koşulur, libass'in 'fontselect: (Anton…) -> X'
# satırı okunur; X Anton değilse ASS yedek yazı tipine (DejaVu Sans Bold) ve
# her satır İÇİN ÖLÇÜLMÜŞ puntoya yeniden yazılıp yeniden yakılır.
YEDEK_FONT_ADI = "DejaVu Sans"
YEDEK_FONT_DOSYALARI = [
    FONT_KLASOR / "DejaVuSans-Bold.ttf",
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"),
]
YEDEK_FONT_KABA_ORAN = 0.5     # ölçüm fontu hiç bulunamazsa punto bu oranla küçülür
_FONTSELECT_RE = re.compile(r"fontselect: \(([^,]+),[^)]*\) -> ([^\n]*)")


def _anton_sapmasi(stderr: str) -> tuple[bool, list[str]]:
    """libass günlüğünde Anton isteği Anton dışı fonta düştü mü?
    Döner (sapma_var, ['istenen -> secilen', ...])."""
    satirlar, sapma = [], False
    for istenen, secilen in _FONTSELECT_RE.findall(stderr or ""):
        istenen = istenen.strip()
        son = secilen.split(",")[-1].strip()
        satirlar.append(f"{istenen} -> {son}")
        if istenen.lower() == HOOK_FONT.lower() and not son.lower().startswith(HOOK_FONT.lower()):
            sapma = True
    return sapma, satirlar


def _ass_yedek_fonta_yaz(ass_metin: str) -> str:
    """ASS'i Anton yerine YEDEK_FONT_ADI (kalın) ile, her satır güvenli
    genişliğe sığacak puntoyla yeniden yazar. Satır genişliği \\fscx ölçekleri
    dahil Pillow ile ölçülür; libass punto = (çıkıcı+inici) yüksekliği."""
    olcer = None
    for yol in YEDEK_FONT_DOSYALARI:
        try:
            if Path(yol).exists():
                from PIL import ImageFont
                olcer = ImageFont.truetype(str(yol), 1000)
                break
        except Exception:
            olcer = None
    em_orani = None
    if olcer is not None:
        try:
            cik, inn = olcer.getmetrics()
            em_orani = 1000.0 / float(cik + inn)
        except Exception:
            olcer = None

    stiller: dict[str, dict] = {}
    cikti: list[str] = []
    for satir in ass_metin.splitlines():
        if satir.startswith("Style:"):
            alan = satir.split(":", 1)[1].split(",")
            if len(alan) >= 23:
                ad = alan[0].strip()
                stiller[ad] = {"punto": float(alan[2]), "kenar": float(alan[16] or 0),
                               "sol": float(alan[19] or 0), "sag": float(alan[20] or 0)}
                if alan[1].strip().lower() == HOOK_FONT.lower():
                    alan[1] = YEDEK_FONT_ADI
                    alan[7] = "1"           # kalın
                satir = "Style:" + ",".join(alan)
            cikti.append(satir)
            continue
        if not satir.startswith("Dialogue:"):
            cikti.append(satir)
            continue
        on, _, alanlar = satir.partition(":")
        par = alanlar.split(",", 9)
        if len(par) < 10:
            cikti.append(satir)
            continue
        stil = stiller.get(par[3].strip(), {"punto": 100.0, "kenar": 8.0, "sol": 150.0, "sag": 150.0})
        metin = par[9]
        m_fs = re.search(r"\\fs(\d+(?:\.\d+)?)", metin)
        punto = float(m_fs.group(1)) if m_fs else stil["punto"]
        sol = float(par[5] or 0) or stil["sol"]
        sag = float(par[6] or 0) or stil["sag"]
        m_bord = re.search(r"\\bord(\d+(?:\.\d+)?)", metin)
        kenar = float(m_bord.group(1)) if m_bord else stil["kenar"]
        uygun = max(200.0, 1080.0 - sol - sag - 2 * kenar) * 0.97
        if olcer is not None and em_orani:
            # satır satır (\\N) genişlik; \\t(...) içi atlanır, \\fscx izlenir
            en_genis = 0.0
            for parca_satir in metin.split("\\N"):
                genislik, olcek = 0.0, 100.0
                for blok, yazi in re.findall(r"(\{[^}]*\})|([^{]+)", parca_satir):
                    if blok:
                        temiz = re.sub(r"\\t\([^)]*\)", "", blok)
                        for d in re.findall(r"\\fscx(\d+(?:\.\d+)?)", temiz):
                            olcek = float(d)
                    elif yazi:
                        genislik += olcer.getlength(yazi) * olcek / 100.0
                en_genis = max(en_genis, genislik)
            px_punto = en_genis * em_orani / 1000.0        # 1 punto başına px
            yeni = min(punto, uygun / px_punto) if px_punto > 0 else punto
        else:
            yeni = punto * YEDEK_FONT_KABA_ORAN
        yeni = max(40.0, int(yeni))
        metin = re.sub(r"\\fn" + HOOK_FONT + r"(?=[\\}])", r"\\fn" + YEDEK_FONT_ADI, metin)
        if m_fs:
            metin = re.sub(r"\\fs\d+(?:\.\d+)?", f"\\\\fs{yeni:g}", metin, count=1)
        else:
            metin = "{\\fs" + f"{yeni:g}" + "\\b1}" + metin
        par[9] = metin
        cikti.append(on + ":" + ",".join(par))
    return "\n".join(cikti) + "\n"


def altyazi_yak(video: Path, ass: Path, hedef: Path, hook_metin: str = "",
                kanca: str = "", hook_bitis_sn: float = 2.6) -> None:
    """
    ASS altyazıyı videoya GÖMER (libass). ASS kendi stilini (sarı keyword
    highlight) taşır — force_style gerekmez. Türkçe/boşluklu path sorununu
    aşmak için dosyalar geçici klasöre ASCII adla kopyalanır.
    hook_metin verilirse ilk 2.6sn üst-orta büyük hook overlay eklenir.
    """
    yerel_ass = GECICI_KLASOR / "altyazi_aktif.ass"
    shutil.copyfile(ass, yerel_ass)
    # Hook satırını ASS'e enjekte et (dosya sonuna; libass layer'a göre çizer)
    if hook_metin:
        hs = _hook_ass_satiri(hook_metin, kanca=kanca, bitis_sn=hook_bitis_sn,
                              stil=_ass_ilk_stil(yerel_ass))
        if hs:
            with open(yerel_ass, "a", encoding="utf-8") as f:
                f.write(hs)
    yerel_video = GECICI_KLASOR / "altyazi_girdi.mp4"
    shutil.copyfile(video, yerel_video)
    yerel_cikti = GECICI_KLASOR / "altyazi_cikti.mp4"

    def _yak(vf: str) -> str:
        # 19 Ara (denetim): '-loglevel verbose' → libass 'fontselect' satırı okunur
        sonuc = subprocess.run(
            [FFMPEG, "-hide_banner", "-loglevel", "verbose", "-nostats", "-y",
             "-i", "altyazi_girdi.mp4",
             "-vf", vf,
             "-c:v", "libx264", "-preset", "medium", "-crf", VIDEO_CRF,
             "-pix_fmt", "yuv420p", "-an",
             "altyazi_cikti.mp4"],
            capture_output=True, text=True, cwd=str(GECICI_KLASOR))
        if sonuc.returncode != 0:
            raise RuntimeError(f"ffmpeg hata: {sonuc.stderr.strip()[-400:]}")
        return sonuc.stderr

    def _yedek_fontla_yak(fontsdir: str) -> None:
        try:
            yedek = _ass_yedek_fonta_yaz(yerel_ass.read_text(encoding="utf-8"))
            (GECICI_KLASOR / "altyazi_yedek.ass").write_text(yedek, encoding="utf-8")
            _vf = "ass=altyazi_yedek.ass" + (f":fontsdir={fontsdir}" if fontsdir else "")
            _, secim = _anton_sapmasi(_yak(_vf))
            print(f"   ↳ ⚠️ altyazı YEDEK yazı tipiyle yeniden yakıldı "
                  f"({YEDEK_FONT_ADI}, satır başına ölçülmüş punto) · libass: "
                  f"{sorted(set(secim))[:4]}", flush=True)
        except Exception as h:
            print(f"   ↳ yedek yazı tipiyle yakma düştü ({str(h)[:80]}) → ilk yakma kalıyor",
                  flush=True)
            if not yerel_cikti.exists():
                raise

    def _denetle(stderr: str, fontsdir: str) -> None:
        sapma, secim = _anton_sapmasi(stderr)
        if not secim:
            print("   ↳ ⚠️ libass yazı tipi seçimi günlükte görünmedi — Anton doğrulanamadı",
                  flush=True)
            return
        if sapma:
            print(f"   ↳ ⚠️ libass Anton'u YÜKLEMEDİ: {sorted(set(secim))[:4]} → 140 punto "
                  f"kenardan taşar, yedek yazı tipine geçiliyor", flush=True)
            _yedek_fontla_yak(fontsdir)
        else:
            _alt(f"Yazı tipi doğrulandı: {sorted(set(secim))[:3]}")

    # 19 Ara — YAZI TİPİ GARANTİSİ. Koşucuda (ubuntu) ASS'in istediği yazı tipi
    # yoktu (main.yml'de font kurulumu yok); libass sessizce DejaVu Sans Bold'a
    # düşüyordu — karelerdeki harfler tasarlanan yazı tipi değildi. Artık repo
    # içindeki fonts/ (Anton, SIL OFL 1.1) libass'e `fontsdir` ile veriliyor;
    # sistemde kurulu olması gerekmiyor. fontsdir'li yol düşerse eski yola dönülür.
    font_dizini, aileler = _fontlari_hazirla()
    if font_dizini:
        eksik = [a for a in _ass_font_adlari(yerel_ass) if a not in aileler]
        if eksik:
            print(f"   ↳ ⚠️ ASS şu yazı tipini istiyor ama fonts/ içinde yok: {eksik} "
                  f"(eldekiler: {aileler}) — libass yedek fonta düşebilir", flush=True)
        try:
            _denetle(_yak(f"ass=altyazi_aktif.ass:fontsdir={font_dizini}"), font_dizini)
        except RuntimeError as h:
            print(f"   ↳ fontsdir'li altyazı düştü ({str(h)[:80]}) → eski yol", flush=True)
            # 19 Ara (denetim): eski yol Anton-140 ASS'i fontsdir'siz yakıyordu
            # (libass yedek fonta düşer → taşma). Artık doğrulanıp gerekirse
            # yedek yazı tipine yeniden yazılır.
            _denetle(_yak("ass=altyazi_aktif.ass"), "")
    else:
        _denetle(_yak("ass=altyazi_aktif.ass"), "")
    shutil.move(str(yerel_cikti), str(hedef))


def _ffmpeg_stderr(args: list[str], zaman_asimi: int = 300) -> str:
    """ffmpeg'i çalıştırıp stderr'i döndürür (ölçüm filtreleri oraya yazar)."""
    sonuc = subprocess.run([FFMPEG, "-hide_banner", "-nostats", "-y", *args],
                           capture_output=True, text=True, timeout=zaman_asimi)
    if sonuc.returncode != 0:
        raise RuntimeError(f"ffmpeg hata: {sonuc.stderr.strip()[-300:]}")
    return sonuc.stderr


def _loudnorm_olc(stderr: str) -> dict:
    """loudnorm print_format=json çıktısındaki SON JSON nesnesini okur."""
    bas = stderr.rfind("{")
    bit = stderr.rfind("}")
    if bas < 0 or bit <= bas:
        raise RuntimeError("loudnorm ölçümü okunamadı")
    veri = json.loads(stderr[bas:bit + 1])
    for alan in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset"):
        deger = float(veri[alan])
        if deger != deger or deger in (float("inf"), float("-inf")):
            raise RuntimeError(f"loudnorm ölçümü geçersiz: {alan}={veri[alan]}")
    return veri


_LN = f"loudnorm=I={CIKIS_LUFS}:TP={CIKIS_TP}:LRA={CIKIS_LRA}"


def _ses_mux_yeni(video: Path, mp3: Path, hedef: Path, muzik: Path | None) -> dict:
    """19 Ara ses zinciri. Döner: ölçüm sözlüğü (log + test için)."""
    try:
        sure = float(MP3(mp3).info.length)
    except Exception:
        sure = _video_suresi(mp3)
    if sure <= 1.0:
        raise RuntimeError("anlatıcı süresi okunamadı")

    # 1) anlatıcının kendi yüksekliği (yalnız ÖLÇÜM — sese işlem yok)
    anlatici = _loudnorm_olc(_ffmpeg_stderr(
        ["-i", str(mp3), "-af", f"{_LN}:print_format=json", "-f", "null", "-"]))
    a_lufs = float(anlatici["input_i"])

    if muzik and Path(muzik).exists():
        # 2) müziğin (baştaki sessizlik atılmış) yüksekliği → kazanç
        sessizlik = "silenceremove=start_periods=1:start_threshold=-50dB"
        m_olcum = _loudnorm_olc(_ffmpeg_stderr(
            ["-t", f"{sure + 20:.1f}", "-i", str(muzik),
             "-af", f"{sessizlik},{_LN}:print_format=json", "-f", "null", "-"]))
        m_lufs = float(m_olcum["input_i"])
        kazanc = max(-40.0, min(12.0, (a_lufs - MUZIK_ALT_LU) - m_lufs))
        # yan zincir: anlatıcının -20 LUFS'a çekilmiş KOPYASI yalnız kısma kararı
        # için kullanılır (çıkışa gitmez) → kısma miktarı her videoda aynı olur.
        yan_kazanc = max(-20.0, min(20.0, -20.0 - a_lufs))
        son_fade = max(0.0, sure - 1.2)
        grafik = (
            "[1:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            "asplit=2[an][yan0];"
            f"[yan0]volume={yan_kazanc:.2f}dB[yan];"
            f"[2:a]{sessizlik},aresample=48000,"
            "aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"aloop=loop=-1:size=2e+09,atrim=0:{sure + 0.5:.3f},"
            f"volume={kazanc:.2f}dB,afade=t=in:st=0:d=0.35,"
            f"afade=t=out:st={son_fade:.3f}:d=1.2[bg];"
            # 19 Ara (denetim): ratio 2.5→2, release 500→1000 ms. Ölçüm: kısma
            # konuşma içinde -9,1..-3,1 dB arası salınıyordu (~100-120 dB/sn);
            # yavaş bırakma kelime aralarında müziğin pompalamasını azaltır.
            # (YALNIZ müziğe uygulanır; anlatıcı yan zincirde yalnız tetikleyici.)
            "[bg][yan]sidechaincompress=threshold=0.035:ratio=2:attack=25:"
            "release=1000:knee=4[bgd];"
            # normalize=0 → amix girdileri 1/2'ye BÖLMEZ (eski 6 dB kaybın sebebi)
            "[an][bgd]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mix]"
        )
        girdiler = ["-i", str(video), "-i", str(mp3), "-i", str(muzik)]
    else:
        m_lufs = kazanc = None
        grafik = ("[1:a]aresample=48000,"
                  "aformat=sample_fmts=fltp:channel_layouts=stereo[mix]")
        girdiler = ["-i", str(video), "-i", str(mp3)]

    # 3) karışımın yüksekliği (1. geçiş)
    olcum = _loudnorm_olc(_ffmpeg_stderr(
        girdiler + ["-filter_complex", f"{grafik};[mix]{_LN}:print_format=json[o]",
                    "-map", "[o]", "-f", "null", "-"]))
    # 4) 2. geçiş: ölçülen değerlerle hedefe (loudnorm çift geçiş)
    # (eski satırın notu, tarihçe için: ln2 = _LN + measured_* + linear=true)
    # 19 Ara (denetim): 2. geçişte loudnorm KALDIRILDI → tek SABİT kazanç.
    # Neden: 'linear=true' istense de loudnorm, doğrusal kazançla tepe sınırı
    # (-1,5 dBTP) aşılacaksa sessizce DYNAMIC kipe geçiyor (zamanla değişen kazanç
    # + tepe sınırlayıcı). Ölçüm: 3 gerçek anlatıcı × 3 karışım = 9/9 koşu
    # 'normalization_type=dynamic'; SsLGFx1QjdE'de kazanç +3,85..+7,43 dB oynadı,
    # sınırlayıcı tepeyi 3,4 dB bastırdı (tepe/RMS 19,8 → 16,7 dB). Yönetici
    # kararı: anlatıcıya tını değiştiren işlem (EQ/sınırlayıcı/sıkıştırma) YOK,
    # yalnız kazanç. Kazanç = min(hedef LUFS − ölçülen I, hedef TP − ölçülen TP):
    # tepe sınırını aşacaksa hedef LUFS'tan VAZGEÇİLİR (ses daha kısık çıkar ama
    # tınısı bozulmaz) ve bu loga yazılır.
    olc_i, olc_tp = float(olcum["input_i"]), float(olcum["input_tp"])
    kazanc_lufs = CIKIS_LUFS - olc_i
    kazanc_tp = CIKIS_TP - olc_tp
    cikis_kazanc = max(-30.0, min(30.0, kazanc_lufs, kazanc_tp))
    _ffmpeg_calistir(
        girdiler + [
            "-filter_complex", f"{grafik};[mix]volume={cikis_kazanc:.2f}dB[aout]",
            "-map", "0:v", "-map", "[aout]",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-shortest",
            "-movflags", "+faststart",
            str(hedef),
        ]
    )
    return {"anlatici_lufs": a_lufs, "muzik_lufs": m_lufs, "muzik_kazanc_db": kazanc,
            "karisim_lufs": olc_i, "karisim_tp": olc_tp,
            "cikis_kazanc_db": cikis_kazanc,
            "beklenen_lufs": olc_i + cikis_kazanc, "beklenen_tp": olc_tp + cikis_kazanc,
            "tp_sinirli": kazanc_tp < kazanc_lufs, "sure": sure}


def ses_mux(video: Path, mp3: Path, hedef: Path, muzik: Path | None = None) -> None:
    """
    Video + TTS sesi (+ varsa arka plan müziği) → final MP4.
    Arka plan müzik TTS'in -22dB altında, aynı süreye kırpılır.

    19 Ara: önce yeni zincir (_ses_mux_yeni: anlatıcı kısılmaz, müzik anlatıcıya
    göre ayarlanır + konuşurken kısılır, çıkış -14 LUFS). Yeni zincir herhangi
    bir sebeple düşerse AŞAĞIDAKİ ESKİ KARIŞIM aynen çalışır (video yine çıkar).
    """
    try:
        o = _ses_mux_yeni(video, mp3, hedef, muzik)
        _alt(f"Ses: anlatıcı {o['anlatici_lufs']:.1f} LUFS"
             + (f" · müzik {o['muzik_lufs']:.1f} LUFS → {o['muzik_kazanc_db']:+.1f} dB"
                if o["muzik_lufs"] is not None else " · müziksiz")
             + f" · karışım {o['karisim_lufs']:.1f} LUFS / {o['karisim_tp']:.1f} dBTP"
             + f" → sabit kazanç {o['cikis_kazanc_db']:+.2f} dB → "
             f"{o['beklenen_lufs']:.1f} LUFS / {o['beklenen_tp']:.1f} dBTP"
             + (f"  ⚠️ tepe sınırı yüzünden hedef {CIKIS_LUFS:.0f} LUFS'a ulaşılamadı "
                f"(sınırlayıcı kullanılmıyor — anlatıcı tınısı korunur)"
                if o["tp_sinirli"] else ""))
        return
    except Exception as h:
        print(f"   ↳ yeni ses zinciri düştü ({str(h)[:120]}) → eski karışım", flush=True)
        try:
            Path(hedef).unlink(missing_ok=True)
        except OSError:
            pass
    if muzik and muzik.exists():
        _ffmpeg_calistir(
            [
                "-i", str(video),
                "-i", str(mp3),
                "-i", str(muzik),
                "-filter_complex",
                f"[2:a]volume={MUZIK_SES_DB},aloop=loop=-1:size=2e+09[bg];"
                "[1:a][bg]amix=inputs=2:duration=first:dropout_transition=2[aout]",
                "-map", "0:v", "-map", "[aout]",
                "-c:v", "copy",
                "-c:a", "aac", "-b:a", "192k",
                "-shortest",
                "-movflags", "+faststart",
                str(hedef),
            ]
        )
    else:
        _ffmpeg_calistir(
            [
                "-i", str(video),
                "-i", str(mp3),
                "-c:v", "copy",
                "-c:a", "aac", "-b:a", "192k",
                "-shortest",
                "-movflags", "+faststart",
                str(hedef),
            ]
        )


# ---------------------------------------------------------------------------
# Ana akış
# ---------------------------------------------------------------------------
def _yan_kanca_oku(damga: str) -> str:
    """Seslendirici senaryoyla birlikte ayrı bir ekran kancası ürettiyse onu
    okur (varsa önceliklidir). Aranan yan dosyalar: kanca_<damga>.txt ya da
    senaryo_<damga>.json / meta_<damga>.json içinde kanca_yazi | kanca."""
    try:
        txt = SES_KLASORU / f"kanca_{damga}.txt"
        if txt.exists():
            return txt.read_text(encoding="utf-8").strip().splitlines()[0].strip()
        for ad in (f"senaryo_{damga}.json", f"meta_{damga}.json"):
            yol = SES_KLASORU / ad
            if yol.exists():
                veri = json.loads(yol.read_text(encoding="utf-8"))
                if isinstance(veri, dict):
                    for alan in ("kanca_yazi", "kanca", "hook_yazi"):
                        if str(veri.get(alan) or "").strip():
                            return str(veri[alan]).strip()
    except Exception as h:
        print(f"   ↳ yan kanca okunamadı ({str(h)[:60]})", flush=True)
    return ""


def _eski_klip_yolu(senaryo: str, sure_sn: float, api_key: str, damga: str,
                    konu: str) -> tuple[list[dict], list[str], list[dict]]:
    """19 Ara öncesi akış: 3 eşit klip, klip başına tek tek QC. Yeni yol
    (klip_plani + klipleri_topla) herhangi bir sebeple düşerse buraya inilir."""
    slot = sure_sn / KLIP_SAYISI
    plan = [{"bas": i * slot, "bit": (i + 1) * slot, "sure": slot, "metin": "", "cumle": konu}
            for i in range(KLIP_SAYISI)]
    keywords = keywordleri_uret(senaryo)
    klipler: list[dict] = []
    for sira, kw in enumerate(keywords, 1):
        ham = GECICI_KLASOR / f"ham_{damga}_{sira}.mp4"
        bilgi = gorsel_kaynak_indir(kw, ham, slot + CROSSFADE_SN, api_key, sira=sira,
                                    baslik=konu, vision=not _VISION_YOK)
        _kaynak = str(bilgi.get("fotograf", ""))
        klipler.append({
            "yol": ham, "ofset": 0.0, "ayna": False,
            "foto": _kaynak.startswith(("Wikimedia:", "AI-Gemini:")),
            "qc_red": bool(bilgi.get("qc_red")) or _kaynak.startswith("Pexels(QC-red):"),
            "kimlik": bilgi.get("kimlik"), "skor": None, "sorgu": kw,
            "boyut": bilgi.get("boyut", ("?", "?")), "kaynak": _kaynak or "?",
            "kaynak_sure": bilgi.get("sure") or 0.0,
        })
    return plan, keywords, klipler


def main() -> int:
    try:
        GECICI_KLASOR.mkdir(exist_ok=True)
        CIKTI_KLASOR.mkdir(exist_ok=True)

        _adim(1, "En son seslendirme bulunuyor...")
        mp3, txt, ass, sure_sn = en_son_seslendirmeyi_al()
        damga = _damga(mp3)  # final MP4 kaynak MP3 ile aynı damgayı taşısın
        _alt(f"MP3:    {mp3.name}")
        _alt(f"TXT:    {txt.name}")
        _alt(f"ASS:    {ass.name}")
        _alt(f"Süre:   {sure_sn:.2f} saniye")

        senaryo = txt.read_text(encoding="utf-8").strip()
        # 18 Eki — KONU BAGLAMI. `baslik` parametresi main()'den HIC gecilmiyordu;
        # vision QC klibi yalniz arama kelimesiyle kiyasliyor, AI gorsel ureteci de
        # konuyu bilmiyordu. Senaryonun ilk cumlesi konu olarak gecirilir.
        # (19 Ara: toplu yolda her klip KENDI cumlesiyle kiyaslanir; _konu yalniz
        #  eski yol icin.)
        _konu = (re.split(r"(?<=[.!?])\s+", senaryo.strip())[0] or senaryo)[:180]

        _adim(2, "Pexels API anahtarı kontrol ediliyor...")
        api_key = _pexels_anahtarini_oku()
        _alt(f"PEXELS_API_KEY uzunluğu: {len(api_key)} karakter ✓")

        try:
            import gorsel_qc as _gqc
            _vision_once = _gqc._sayac_oku().get("kullanildi", 0)
        except Exception:
            _gqc, _vision_once = None, 0

        kanca = ""
        try:
            plan = klip_plani(senaryo, ass, sure_sn)
            _adim(3, f"Klip planı ({len(plan)} klip) + senaryo Gemini'ye → her klip "
                     f"için sahne sorgusu (TEK çağrı)...")
            keywords, kanca = sahne_sorgulari_uret(senaryo, plan)
            for _i, (_p, _k) in enumerate(zip(plan, keywords), 1):
                _alt(f"#{_i} {_p['bas']:5.2f}–{_p['bit']:5.2f} sn ({_p['sure']:.2f}) "
                     f"'{_k}'  ⇐ “{(_p['metin'] or _p['cumle'])[:60]}”")

            _adim(4, "Görsel kaynak: Pexels adayları → toplu vision QC → indirme...")
            klipler = klipleri_topla(plan, keywords, api_key, damga)
        except Exception as _h:
            # FAIL-SOFT: yeni yol hangi sebeple düşerse düşsün eski akış çalışır.
            print(f"[montajcı] ⚠️ yeni klip yolu düştü ({type(_h).__name__}: "
                  f"{str(_h)[:140]}) → ESKİ 3 KLİP YOLU", flush=True)
            _adim(3, "Senaryo Gemini'ye → 3 görsel arama keyword'ü (eski yol)...")
            plan, keywords, klipler = _eski_klip_yolu(senaryo, sure_sn, api_key, damga, _konu)

        n = len(klipler)
        # Crossfade telafisi: her klip biraz uzun → xfade örtüşmesi toplamı korur.
        # toplam = n*L - (n-1)*d = sure_sn  →  L = (sure_sn + (n-1)*d)/n
        # (19 Ara, değişken klip: son klip hariç her klip slot süresi + d render
        #  edilir; Σ(slot) = sure_sn aynen korunur.)
        render_sure = [p["sure"] + (CROSSFADE_SN if i < n - 1 else 0.0)
                       for i, p in enumerate(plan)]

        ham_klipler: list[Path] = [k["yol"] for k in klipler]
        kaynak_foto_mu: list[bool] = [bool(k["foto"]) for k in klipler]
        zayif_hook_mu: list[bool] = [bool(k["foto"] or k["qc_red"]) for k in klipler]
        # 18 Eki: fotograf VEYA QC-red klip
        for sira, (k, kw) in enumerate(zip(klipler, keywords), 1):
            _boyut = k.get("boyut", ("?", "?"))
            _alt(
                f"#{sira} '{k.get('sorgu') or kw}' → {_boyut[0]}×{_boyut[1]}, "
                f"kaynak: {k.get('kaynak','?')}"
                + (f", QC {k['skor']}/10" if k.get("skor") is not None else "")
                + (f" ({Path(k['yol']).stat().st_size/1024:.0f} KB)"
                   if Path(k["yol"]).exists() else "")
            )
        if _gqc is not None:
            try:
                _alt(f"Vision çağrısı (bu video): "
                     f"{_gqc._sayac_oku().get('kullanildi', 0) - _vision_once}")
            except Exception:
                pass

        # 🔴 11 Eki — HOOK HAREKETLİ OLMALI. CB'de 14 Eyl'den beri olan bu kurtarma
        # Akasha'ya taşınmamıştı (zoom hızı gibi — aynı hatanın ikinci tekrarı).
        # Ölçüm: son 40 videonun 6'sı (%15) hook QC'den düşüp PRIVATE kaldı; CB'de
        # bu oran %5. Takılma gerekçesi: "static black-and-white illustration with
        # heavy text overlay lacks visual excitement". Akasha'nın konuları (Jung,
        # çakra, Lao Tzu) stok videoda karşılık bulmayınca Wikimedia çizimine
        # düşüyor ve o çizim HOOK'a geliyor. Anlatı en az bozulsun diye TEK TAKAS.
        # 🔴 18 Eki — HOOK ZAYIFSA TAKAS (eski: yalniz fotograf kontrolu).
        # Olcum: Akasha son 40 videonun 6'si (%15), CB'nin 3'u (%8) hook QC'den
        # (<5) dusup PRIVATE kaldi. Kosu loglarinda iki sebep var:
        #   (a) #1 klip hareketsiz fotograf,
        #   (b) #1 klip vision QC'nin REDDETTIGI ama "son care" diye zorla
        #       kullanilan alakasiz stok klip. 17 Eki 20:10 kosusu:
        #       'underwater light rays sunset' 3/10 red → zorla kullanildi →
        #       hook QC "Background water video is generic and unrelated to
        #       spirituality" 3/10 → PRIVATE.
        # Kapi kendi sorununu uretiyordu: klibi eliyor, sonra basa koyuyordu.
        # 29 Eki: artik "ilk saglam" degil, saglamlar arasindan EN PARLAK secilir.
        parlakliklar = [_klip_parlaklik(k["yol"], baslangic=k.get("ofset", 0.0))
                        for k in klipler]
        for _i, _p in enumerate(parlakliklar, 1):
            _taban = HOOK_PARLAKLIK_TABANI if _i == 1 else DIGER_PARLAKLIK_TABANI
            _alt(f"#{_i} parlaklik: {_p:.0f}/255"
                 + ("  ⚠️ taban altinda" if 0 <= _p < _taban else ""))
        # 17 Kas: KARANLIK TEK BASINA takas sebebi DEGIL. Bu kanalda _grade()
        # hook'u zaten parlaklastiriyor (vignette'siz + eq=brightness); karanlik
        # diye takas yapmak saglam #1'i atip peyzaji basa aliyordu.
        # Takas yalniz #1 GERCEKTEN kullanilamazsa (QC-red / fotograf).
        if zayif_hook_mu and zayif_hook_mu[0]:
            # 17 Kas 2026 OLCUM (AKASHA 29 kosu): takas yapilan kosularda gizlenme
            # 6/9 = %67, takassizlarda 1/20 = %5. Gizlenme gerekceleri KARANLIK degil
            # SIKICI: "Generic bokeh", "Generic beach landscape", "Boring shot of a bird".
            # Sebep: Query 1 = INSAN/duygu, Query 2 = ATMOSFER/DOGA (peyzaj), Query 3 =
            # SEMBOL. "En parlak" secmek peyzaji basa aliyordu — montajci talimatinin
            # ("yakin cekim insan yuzu > genis peyzaj") tam tersi.
            # Artik ALAKA onceligi: taban ustu adaylar arasindan EN DUSUK INDEKS.
            # Hicbiri taban ustu degilse eski davranis (en parlak) korunur.
            _adaylar = [i for i, z in enumerate(zayif_hook_mu) if not z]
            _yeterli = [i for i in _adaylar
                        if parlakliklar[i] >= HOOK_PARLAKLIK_TABANI]
            saglam = (_yeterli[0] if _yeterli
                      else (max(_adaylar, key=lambda i: parlakliklar[i])
                            if _adaylar else None))
            if saglam == 0:
                saglam = None   # zaten en iyisi basta, takasa gerek yok
            if saglam is not None:
                ham_klipler[0], ham_klipler[saglam] = ham_klipler[saglam], ham_klipler[0]
                zayif_hook_mu[0], zayif_hook_mu[saglam] = (
                    zayif_hook_mu[saglam], zayif_hook_mu[0])
                if saglam < len(kaynak_foto_mu):
                    kaynak_foto_mu[0], kaynak_foto_mu[saglam] = (
                        kaynak_foto_mu[saglam], kaynak_foto_mu[0])
                parlakliklar[0], parlakliklar[saglam] = (
                    parlakliklar[saglam], parlakliklar[0])
                # 19 Ara: klip kaydinin tamami (ofset / ayna / kimlik) birlikte yer degistirir
                klipler[0], klipler[saglam] = klipler[saglam], klipler[0]
                _alt(f"🔄 hook kurtarma: #{saglam+1} basa alindi "
                     f"(parlaklik {parlakliklar[0]:.0f})")
            else:
                _alt("⚠️ uygun hook yok — ilk klip kaliyor, parlaklik yukseltilecek")

        _adim(5, f"Her klip 1080×1920'a kırpılıp normalize ediliyor...")
        normal_klipler: list[Path] = []
        for sira, ham in enumerate(ham_klipler, 1):
            normal = GECICI_KLASOR / f"normal_{damga}_{sira}.mp4"
            _k = klipler[sira - 1]
            try:
                klip_kirp_normalize(ham, normal, render_sure[sira - 1], hook=(sira == 1),
                                    olculen_parlaklik=(parlakliklar[sira - 1]
                                                       if sira - 1 < len(parlakliklar)
                                                       else -1.0),
                                    baslangic_sn=float(_k.get("ofset") or 0.0),
                                    ayna=bool(_k.get("ayna")))
            except RuntimeError as _h:
                # 19 Ara (denetim): tek bozuk klip koşuyu düşürmesin (ölçüm
                # d_e2e_bozuk.py cop: 'moov atom not found' → çıkış 4, 7 sağlam
                # klip boşa gitti). Slot, normalize edilebilen BAŞKA bir klibin
                # başıyla dolar; hiçbiri olmazsa hata yükselir (eski davranış).
                print(f"   ↳ #{sira} normalize edilemedi ({str(_h)[:90]}) → başka klip",
                      flush=True)
                _yedekler = sorted((j for j in range(len(ham_klipler)) if j != sira - 1
                                    and ham_klipler[j] != ham),
                                   key=lambda j: (abs(j - (sira - 1)) <= 1, j == 0, j))
                for _j in _yedekler:
                    try:
                        klip_kirp_normalize(ham_klipler[_j], normal, render_sure[sira - 1],
                                            hook=(sira == 1),
                                            olculen_parlaklik=parlakliklar[_j],
                                            baslangic_sn=0.0)
                        klipler[sira - 1] = {**klipler[_j], "ofset": 0.0, "verici": _j,
                                             "tekrar": 1, "kaynak": f"#{_j + 1} klibinin TEKRARI "
                                             f"(#{sira} bozuktu)"}
                        _alt(f"#{sira} ← #{_j + 1} klibi kullanıldı (TEKRAR)")
                        break
                    except RuntimeError:
                        continue
                else:
                    raise
            normal_klipler.append(normal)
            _alt(f"#{sira} → {normal.name} ({normal.stat().st_size/1024:.0f} KB, "
                 f"{render_sure[sira - 1]:.2f} sn)")

        _adim(6, "Klipler xfade ile yumuşak geçişle birleştiriliyor...")
        birlesik = GECICI_KLASOR / f"birlesik_{damga}.mp4"
        klipleri_birlestir(normal_klipler, birlesik, sureler=render_sure)
        _alt(f"birlesik → {birlesik.name} ({birlesik.stat().st_size/1024:.0f} KB)")

        _adim(7, "ASS altyazı (sarı keyword highlight) videoya gömülüyor...")
        altyazili = GECICI_KLASOR / f"altyazili_{damga}.mp4"
        # 19 Ara: ekran kancası — önce seslendiricinin yan dosyası, yoksa sahne
        # sorgusu çağrısından gelen kanca; ikisi de kural denetiminden geçer.
        _yan = _yan_kanca_oku(damga)
        if _yan and kanca_gecerli_mi(_yan, senaryo):
            kanca = " ".join(_yan.split()).strip(" .")
        _alt(f"Ekran kancası: {kanca!r}" if kanca else
             "Ekran kancası yok → üst yazı basılmıyor (kesik/tekrar yazı yerine)")
        altyazi_yak(birlesik, ass, altyazili, hook_metin=senaryo, kanca=kanca,
                    hook_bitis_sn=(plan[0]["sure"] if plan else 2.6))
        _alt(f"altyazılı → {altyazili.name} ({altyazili.stat().st_size/1024:.0f} KB)")

        _adim(8, "Arka plan müzik — önce Suno kütüphane, sonra Jamendo CC fallback...")
        muzik_yolu = GECICI_KLASOR / f"bgm_{damga}.mp3"
        muzik_var = False
        _SON_MUZIK.clear()

        # 1. öncelik: Suno Pro elle üretilmiş kütüphane (suno_tracks/*.mp3)
        try:
            import suno_kutuphane
            suno_yolu = suno_kutuphane.track_sec(keywords[0] if keywords else None)
            if suno_yolu and Path(suno_yolu).exists():
                # NOT: 'shutil' modül seviyesinde import edili — local 'import shutil'
                # kullanma; Python local-scope shadowing modül sonundaki shutil.rmtree'yi
                # bozar (UnboundLocalError).
                import shutil as _shutil
                _shutil.copy(suno_yolu, muzik_yolu)
                muzik_var = True
                _SON_MUZIK.update({"id": f"suno:{Path(suno_yolu).name}",
                                   "ad": Path(suno_yolu).stem, "sanatci": "Suno (kanal)"})
                _alt(f"Müzik (Suno): {Path(suno_yolu).name} → {muzik_yolu.name}")
        except Exception as h:
            _alt(f"Suno kütüphane atlandı: {h}")

        # 2. fallback: Jamendo CC API
        if not muzik_var:
            muzik_key = _jamendo_anahtarini_oku()
            if not muzik_key:
                _alt("Müzik atlandı: Jamendo key yok + Suno kütüphane boş.")
            else:
                # 7 Ağu: görsel anahtar kelimesinden türetme KALDIRILDI
                # (örn "prayer ambient" tempolu parça getirebiliyordu).
                # Ticari-uygun havuz dar; bir terim boş dönerse SIRADAKİNİ dene.
                # 19 Ara: bir terimin tüm parçaları son 10 videoda kullanıldıysa
                # da sıradaki terime geçilir; ilk tur 4 → 6 terim (ölçülmüş eski
                # terimler önce), hiçbiri taze parça vermezse SON TUR: en eski
                # kullanılan parça (müziksiz video çıkmasın).
                import random as _rnd
                _havuz = (_rnd.sample(MISTIK_ARAMALAR, len(MISTIK_ARAMALAR))[:4]
                          + _rnd.sample(MISTIK_ARAMALAR_EK, len(MISTIK_ARAMALAR_EK))[:2])
                muzik_var = False
                for muzik_arama in _havuz:
                    _alt(f"DEBUG: Jamendo arama sorgusu='{muzik_arama}'")
                    if jamendo_muzik_indir(muzik_arama, muzik_yolu, muzik_key):
                        muzik_var = True
                        break
                if not muzik_var:
                    for muzik_arama in _havuz[:3]:
                        _alt(f"DEBUG: Jamendo son tur (tekrar serbest) sorgusu='{muzik_arama}'")
                        if jamendo_muzik_indir(muzik_arama, muzik_yolu, muzik_key,
                                               tekrar_serbest=True):
                            muzik_var = True
                            break
                if muzik_var:
                    _alt(f"Müzik (Jamendo): '{muzik_arama}' → {muzik_yolu.name} ({muzik_yolu.stat().st_size/1024:.0f} KB)")
                else:
                    _alt(f"Müzik atlandı: Jamendo aramasından dosya gelmedi.")

        _adim(9, "TTS + müzik mux'lanıyor → final MP4...")
        final = CIKTI_KLASOR / f"shorts_{damga}.mp4"
        ses_mux(altyazili, mp3, final, muzik_yolu if muzik_var else None)
        boyut_mb = final.stat().st_size / (1024 * 1024)
        _alt(f"FİNAL: {final.name} ({boyut_mb:.2f} MB)")
        # 20 Ara (son doğrulama): Wikimedia atıf yan dosyası (yukleyici açıklamaya yazar).
        try:
            _atif_yol = final.with_suffix(".atif.json")
            if _GORSEL_ATIFLAR:
                _atif_yol.write_text(json.dumps(_GORSEL_ATIFLAR, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
                _alt(f"Görsel atfı: {len(_GORSEL_ATIFLAR)} Wikimedia görseli → {_atif_yol.name}")
        except Exception as h:
            _alt(f"Görsel atfı yazılamadı: {str(h)[:80]}")

        # 19 Ara — HAFIZA: video gerçekten üretildikten SONRA yazılır (yarıda
        # kalan koşu klipleri/parçayı "kullanıldı" diye işaretlemesin).
        try:
            _kimlikler = [str(k["kimlik"]) for k in klipler if k.get("kimlik")]
            _adet = gorsel_kaynak.hafizaya_yaz(list(dict.fromkeys(_kimlikler)))
            _alt(f"Klip hafızası: {len(set(_kimlikler))} klip işlendi → "
                 f"{gorsel_kaynak.HAFIZA_DOSYA.name} ({_adet} kayıt)")
            if muzik_var and _SON_MUZIK.get("id"):
                muzik_gecmisine_yaz(dict(_SON_MUZIK))
                _alt(f"Müzik geçmişi: {_SON_MUZIK.get('ad','?')[:40]} → "
                     f"{MUZIK_GECMIS_DOSYA.name}")
        except Exception as h:
            _alt(f"Hafıza yazımı atlandı: {str(h)[:80]}")

        print(f"\n[montajcı] HAZIR ✓  → {final}")
        return 0

    except FileNotFoundError as hata:
        print(f"[montajcı] Veri eksik: {hata}", file=sys.stderr)
        return 2
    except requests.RequestException as hata:
        print(f"[montajcı] Pexels/HTTP hatası: {hata}", file=sys.stderr)
        return 3
    except RuntimeError as hata:
        print(f"[montajcı] Çalışma hatası: {hata}", file=sys.stderr)
        return 4
    except OSError as hata:
        print(f"[montajcı] Dosya/sistem hatası: {hata}", file=sys.stderr)
        return 5
    finally:
        if GECICI_KLASOR.exists():
            shutil.rmtree(GECICI_KLASOR, ignore_errors=True)
            print(f"[montajcı] Geçici klasör temizlendi: {GECICI_KLASOR.name}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
