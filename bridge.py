"""
bridge.py — Gemini Yazılım Denetleme Köprüsü

Bir kod parçasını Gemini 2.5 Flash'a gönderir, JSON formatında
analiz ve karar (ONAY / RED) alır.

Bağımlılık:
    pip install google-genai

Kullanım:
    from bridge import kod_analiz_et
    sonuc = kod_analiz_et(open("script.py").read())
    if sonuc["karar"] == "ONAY":
        ...
"""

import json
import os
import re
import sys
from pathlib import Path

from google import genai
from google.genai import types


def _json_temizle_ve_parse(ham: str) -> dict:
    """
    Gemini bazen JSON spec'ine aykırı escape'ler döndürüyor (örn: \\[ ).
    Üç aşamalı kurtarma:
      1) doğrudan parse
      2) geçersiz escape'leri (\\X → \\\\X) düzeltip parse
      3) regex ile temel alanları çıkar (BELIRSIZ kararı ile fallback)
    """
    try:
        return json.loads(ham)
    except json.JSONDecodeError:
        pass

    onarilmis = re.sub(r'\\(?!["\\/bfnrtu])', r'\\\\', ham)
    try:
        return json.loads(onarilmis)
    except json.JSONDecodeError:
        pass

    karar_m = re.search(r'"karar"\s*:\s*"(\w+)"', ham)
    ozet_m = re.search(r'"ozet"\s*:\s*"([^"]{0,400})"', ham)
    return {
        "karar": karar_m.group(1) if karar_m else "BELIRSIZ",
        "ozet": (ozet_m.group(1) if ozet_m else "JSON kurtarılamadı, ham yanıt log'da"),
        "hatalar": ["JSON parse başarısız — bridge fallback parser çalıştı"],
        "oneriler": [],
        "duzeltilmis_kod": "",
        "ham_yanit": ham[:2000],
    }


# ---------------------------------------------------------------------------
# API ANAHTARI
# ---------------------------------------------------------------------------
# Üç yoldan biriyle veriyorsun:
#   1) Bu satırı doldur:        GEMINI_API_KEY = "AIza..."
#   2) Terminalde:              export GEMINI_API_KEY="AIza..."
#   3) .env dosyasına yaz:      GEMINI_API_KEY=AIza...
GEMINI_API_KEY = ""  # <-- API anahtarını buraya yapıştır (veya boş bırak, env okunur)
# ---------------------------------------------------------------------------

# 10 Tem 2026: gemini-2.5-flash Google tarafından emekliye ayrıldı (404 "no longer
# available") → resmi halef gemini-3.5-flash (canlı models.list ile doğrulandı).
MODEL = "gemini-3.5-flash"
YEDEK_MODEL = "gemini-flash-lite-latest"  # AYRI kota bucket: 404/kota-dolu/503'te devreye girer (kanal kapasitesi 40→80/gün)
TIMEOUT_SN = 60

DENETLEME_SISTEM_PROMPTU = """Sen kıdemli bir Python yazılım denetçisisin.
Sana sunulan kodu titizlikle incele:

1. Sözdizimi hatası var mı?
2. Mantık hatası, sonsuz döngü, bellek sızıntısı riski var mı?
3. Güvenlik açığı var mı? (komut enjeksiyonu, hardcoded sır, vs.)
4. Performans veya okunabilirlik açısından kritik sorun var mı?

Yalnızca AŞAĞIDAKİ JSON ŞEMASIYLA cevap ver, başka hiçbir metin ekleme:

{
  "karar": "ONAY" veya "RED",
  "ozet": "tek cümle teşhis",
  "hatalar": ["bulunan kritik sorunların listesi"],
  "oneriler": ["iyileştirme önerileri"],
  "duzeltilmis_kod": "RED ise düzeltilmiş tam kod, ONAY ise boş string"
}

Karar kuralları:
- Kritik hata varsa → RED
- Yalnızca üslup/iyileştirme varsa → ONAY (önerileri yine listele)
"""


def _tum_anahtarlar() -> list[str]:
    """GEMINI_API_KEY (+ _2, _3) — rotasyon için tüm anahtarlar. Free-tier 20/gün/proje
    limitini aşmak için: biri dolunca diğerine geçilir."""
    env_yolu = Path(__file__).with_name(".env")
    env_satir = env_yolu.read_text(encoding="utf-8").splitlines() if env_yolu.exists() else []
    anahtarlar: list[str] = []
    if GEMINI_API_KEY:
        anahtarlar.append(GEMINI_API_KEY)
    for ad in ("GEMINI_API_KEY", "GEMINI_API_KEY_2", "GEMINI_API_KEY_3"):
        v = os.environ.get(ad, "")
        if not v:
            for satir in env_satir:
                if satir.startswith(ad + "="):
                    v = satir.split("=", 1)[1].strip().strip('"').strip("'"); break
        if v and v not in anahtarlar:
            anahtarlar.append(v)
    if not anahtarlar:
        raise RuntimeError("GEMINI_API_KEY bulunamadı. bridge.py veya .env'e ekle.")
    return anahtarlar


_ANAHTARLAR: list[str] = []
_AKTIF_IDX = 0

# 19 Ara: KOTA GÖRÜNÜRLÜĞÜ + ÖNCELİK.
# Ölçüm (1-18 Ara, 72 koşu): senaryoların 31'ini (%43) ana model değil yedek
# model yazdı; yedek modelde prompt örneğini birebir kopyalama %45 (ana modelde
# %17). Hangi modelin yazdığı yalnız "[bridge] tüm anahtar kotası doldu" satırından
# çıkarılabiliyordu. SON_MODEL her başarılı çağrıdan sonra cevabı ÜRETEN modeli
# tutar; çağıran (seslendirici) bunu loga ve senaryo yan dosyasına yazar.
SON_MODEL = ""
# Ana modelin günlük kotası TÜM anahtarlarda dolduysa aynı süreçteki sonraki
# çağrılar anahtarları yeniden tek tek denemez (her biri boşa 429), doğrudan
# yedek modele gider. Günlük kota süreç ömründe (dakikalar) geri gelmez.
_ANA_KOTA_BITTI = False


def _api_anahtarini_oku() -> str:
    """Şu an aktif anahtar (rotasyonlu)."""
    global _ANAHTARLAR
    if not _ANAHTARLAR:
        _ANAHTARLAR = _tum_anahtarlar()
    return _ANAHTARLAR[_AKTIF_IDX % len(_ANAHTARLAR)]


def _sonraki_anahtara_gec() -> bool:
    """Günlük kota (PerDay) dolunca sıradaki anahtara geç. Başka anahtar varsa True."""
    global _AKTIF_IDX, _ANAHTARLAR
    if not _ANAHTARLAR:
        _ANAHTARLAR = _tum_anahtarlar()
    if _AKTIF_IDX + 1 < len(_ANAHTARLAR):
        _AKTIF_IDX += 1
        print(f"[bridge] Günlük kota doldu → {_AKTIF_IDX + 1}. anahtara geçildi "
              f"({len(_ANAHTARLAR)} anahtar var)", flush=True)
        return True
    return False


def _client() -> genai.Client:
    # 31 Tem: HTTP zaman asimi (180sn) — 503 sonrasi ASILI KALAN cagri 35dk workflow
    # timeout'una carpip run'i iptal ettiriyordu (Akasha 29 Tem 12:00+17:13, 2 slot kaybi).
    # TIMEOUT_SN sabiti tanimliydi ama hic kullanilmamisti; asil sigorta bu satir.
    return genai.Client(api_key=_api_anahtarini_oku(),
                        http_options=types.HttpOptions(timeout=180_000))  # milisaniye


# 19 Ara (denetim): DUVAR SAATİ BÜTÇESİ. 9 deneme × 180 sn HTTP zaman aşımı + üstel
# bekleme, tek çağrıda hesapla ~1836 sn (≈30 dk) sürebiliyordu; iş zaman aşımına takılıp
# sessizce iptal olabilirdi. Deneme sayısı ve model DEĞİŞMEDİ; yalnız toplam süre
# sınırlandı: çağrı başına 7 dk, süreç başına 15 dk. Ölçüm (sahte saat, her istek 180 sn
# asılı kalıp 503): eski akış 1836 sn, yeni akış 546 sn'de RuntimeError ile düşer.
# Bütçe dolunca RuntimeError → adım failure ile (alarmlı) erken düşer.
CAGRI_BUTCE_SN = 420
SUREC_BUTCE_SN = 900
_SUREC_GEMINI_SN = 0.0     # bu süreçte Gemini çağrılarında geçen toplam süre


def _generate_retry(model: str, contents, config, _denemeler: int = 9):
    """
    Gemini generate_content + exponential backoff (cap 90s).
    503/429/500 (geçici aşırı yük) → 9 deneme, ~6 dk toplam bekleme.
    Gemini spike'ları uzun sürebilir; workflow 25 dk timeout içinde rahat.
    19 Ara (denetim): duvar saati bütçesi — bkz. CAGRI_BUTCE_SN / SUREC_BUTCE_SN.
    """
    import time
    global _SUREC_GEMINI_SN
    _bas = time.monotonic()
    try:
        return _generate_retry_ic(model, contents, config, _denemeler, _bas)
    finally:
        _SUREC_GEMINI_SN += time.monotonic() - _bas


def _butce_kontrol(_bas: float, bekle: float = 0.0) -> None:
    import time
    gecen = time.monotonic() - _bas
    if gecen + bekle > CAGRI_BUTCE_SN:
        raise RuntimeError(f"Gemini çağrı bütçesi doldu ({gecen:.0f} sn + {bekle:.0f} sn bekleme "
                           f"> {CAGRI_BUTCE_SN} sn) — koşu erken ve alarmlı düşsün")
    if _SUREC_GEMINI_SN + gecen + bekle > SUREC_BUTCE_SN:
        raise RuntimeError(f"Gemini süreç bütçesi doldu (toplam {_SUREC_GEMINI_SN + gecen:.0f} sn "
                           f"> {SUREC_BUTCE_SN} sn)")


def _generate_retry_ic(model: str, contents, config, _denemeler: int, _bas: float):
    import time
    from google.genai import errors as _genai_errors
    global _AKTIF_IDX, SON_MODEL, _ANA_KOTA_BITTI

    if _ANA_KOTA_BITTI and model == MODEL:
        # 19 Ara: bu süreçte ana kota zaten tükendi (bkz. üst not). Eski akış yedeğe
        # düşerken anahtar sırasını başa alıyordu; aynısı burada da yapılır ki
        # yedek modelde TÜM anahtarlar yine sırayla denensin.
        model = YEDEK_MODEL
        _AKTIF_IDX = 0

    son_hata = None
    for deneme in range(_denemeler):
        _butce_kontrol(_bas)
        try:
            client = _client()
            yanit = client.models.generate_content(
                model=model, contents=contents, config=config
            )
            SON_MODEL = model
            return yanit
        except _genai_errors.ServerError as hata:  # 5xx (503 aşırı yük)
            son_hata = hata
            # 14 Tem: ısrarcı 503 → YEDEK modele geç (ayrı kapasite, pipeline çökmesin)
            if deneme >= 3 and model != YEDEK_MODEL:
                print(f"[bridge] {model} 503 ısrarcı → {YEDEK_MODEL} modeline geçiliyor", flush=True)
                model = YEDEK_MODEL
                _AKTIF_IDX = 0
                continue
            bekle = min(2 ** (deneme + 1), 90)
            print(f"[bridge] Gemini {getattr(hata,'code','5xx')} — {bekle}s sonra "
                  f"yeniden ({deneme+1}/{_denemeler})", flush=True)
            _butce_kontrol(_bas, bekle)
            time.sleep(bekle)
        except _genai_errors.ClientError as hata:  # 429 rate limit dahil
            # 24 Tem: YEDEK model (flash-lite-latest) thinking_config kabul ETMIYOR ->
            # 400 INVALID_ARGUMENT doner (canli API testiyle kanitlandi; Mindgaps run
            # 30035752432 bu yuzden coktu). thinking'i dusur, ayni modelle tekrar dene.
            if (getattr(hata, "code", None) == 400
                    and getattr(config, "thinking_config", None) is not None):
                print("[bridge] 400 INVALID_ARGUMENT + thinking_config -> thinking dusuruldu, tekrar", flush=True)
                config.thinking_config = None
                continue
            if getattr(hata, "code", None) == 404 and model != YEDEK_MODEL:
                # Model emekliye ayrılmış (gemini-2.5-flash vakası, 10 Tem 2026):
                # pipeline durmasın — 'hep güncel' alias'ıyla devam.
                print(f"[bridge] model {model} 404 (emekli) → {YEDEK_MODEL} ile devam", flush=True)
                model = YEDEK_MODEL
                continue
            if getattr(hata, "code", None) == 429:
                if ("PerDay" in str(hata)) or ("GenerateRequestsPerDay" in str(hata)):
                    if _sonraki_anahtara_gec():
                        continue  # yeni anahtarla hemen tekrar dene (rotasyon)
                    # 14 Tem: TÜM anahtar günlük kotası doldu → YEDEK modele geç.
                    # Kota MODEL-başına: farklı model = taze 20/gün (crash yerine video).
                    if model != YEDEK_MODEL:
                        print(f"[bridge] tüm anahtar kotası doldu → {YEDEK_MODEL} (ayrı kota bucket)", flush=True)
                        if model == MODEL:
                            _ANA_KOTA_BITTI = True
                        model = YEDEK_MODEL
                        _AKTIF_IDX = 0
                        continue
                    print("[bridge] YEDEK model kotası da doldu — fail-fast", flush=True)
                    raise
                son_hata = hata
                bekle = min(2 ** (deneme + 1), 90)
                print(f"[bridge] Gemini 429 rate limit — {bekle}s sonra "
                      f"yeniden ({deneme+1}/{_denemeler})", flush=True)
                _butce_kontrol(_bas, bekle)
                time.sleep(bekle)
            else:
                raise
        except Exception as hata:
            # 31 Tem: httpx.ReadError/ConnectError gibi AG hatalari genai'nin
            # ServerError/ClientError siniflarina GIRMIYOR — tek baglanti kopmasi
            # pipeline'i cokertiyordu (Mindgaps 29 Tem run 30481446710).
            # Sadece tasima-katmani hatalarini yakala; mantik hatalarini YUTMA.
            ad = type(hata).__name__
            if ad not in ("ReadError", "ConnectError", "ConnectTimeout", "ReadTimeout",
                          "WriteError", "RemoteProtocolError", "PoolTimeout",
                          "NetworkError", "TimeoutException", "ConnectionError",
                          "ConnectionResetError", "TimeoutError"):
                raise
            son_hata = hata
            bekle = min(2 ** (deneme + 1), 90)
            print(f"[bridge] ag hatasi {ad} — {bekle}s sonra yeniden "
                  f"({deneme+1}/{_denemeler})", flush=True)
            _butce_kontrol(_bas, bekle)
            time.sleep(bekle)
    raise RuntimeError(f"Gemini {_denemeler} denemede de yanıt vermedi: {son_hata}")


# ---------------------------------------------------------------------------
# GENEL AMAÇLI METİN ÜRETİMİ (senaryo, başlık, çeviri vs. için)
# ---------------------------------------------------------------------------
def gemini_metin_uret(
    prompt: str,
    sistem_promptu: str = "",
    sicaklik: float = 0.7,
    max_token: int = 4096,
    dusunme_kapali: bool = True,
    oncelik: str = "normal",
) -> str:
    """
    Düz metin üretimi — JSON şart değil. Çıktıyı string olarak döner.

    19 Ara — oncelik:
      "yuksek" / "normal" → ana model (MODEL); kota dolarsa yedeğe düşer (eski davranış).
      "dusuk"             → DOĞRUDAN yedek model (ayrı kota kovası).
    Ana modelin ücretsiz kotası anahtar başına günde 20 istek ve günün 3-4.
    videosunda bitiyor; kotayı senaryoyla aynı kovadan yiyen yardımcı çağrılar
    (A/B başlık, sabit yorum, topluluk anketi, yorum yanıtı) oncelik="dusuk"
    verirse senaryo ve konu çağrıları ana modelde kalır. Varsayılan "normal":
    parametre vermeyen eski çağıranların davranışı DEĞİŞMEZ.

    NOT: Gemini 2.5 Flash'ta 'thinking' tokenları max_output_tokens'ı
    yiyebiliyor. dusunme_kapali=True (varsayılan) bu sebeple thinking_budget=0
    verir; saf çıkış metni için bütün token bütçesi kullanılır.
    """
    config_kwargs: dict = {
        "system_instruction": sistem_promptu or None,
        "temperature": sicaklik,
        "max_output_tokens": max_token,
    }
    if dusunme_kapali:
        try:
            config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        except Exception:
            pass  # eski sürümlerde yoksa sessizce geç

    yanit = _generate_retry(
        model=YEDEK_MODEL if str(oncelik).lower() == "dusuk" else MODEL,
        contents=[types.Content(role="user", parts=[types.Part.from_text(text=prompt)])],
        config=types.GenerateContentConfig(**config_kwargs),
    )
    return (yanit.text or "").strip()


# ---------------------------------------------------------------------------
# İÇERİK / METİN DENETİMİ (senaryo, başlık, makale vs.)
# kod_analiz_et'in metin sürümü — JSON sözleşmesi farklı
# ---------------------------------------------------------------------------
METIN_DENETIM_SISTEM = """Sen kıdemli bir içerik editörü ve scenarist'sin.
Sana sunulan metni şu kriterlere göre değerlendir:

1. Akıcılık ve doğal konuşma dili
2. Hook gücü (ilk cümle dikkat çekiyor mu?)
3. Olgusal doğruluk (verilen bağlamla tutarlı mı?)
4. Hedef formata uygunluk (Shorts: ~30-35 sn, KESİN 44-55 kelime —
   metni ASLA 55 kelimenin üstüne uzatma; gerekiyorsa KISALT)
   (19 Ara: eski "55-70 kelime / 25-30 sn" ölçümle çelişiyordu — anlatıcı
   0,68 sn/kelime okuyor, 70 kelime ≈ 48 sn eder.)
6. Yıl, ders/bölüm numarası ya da eser adı EKLEME; bağlamda yoksa çıkar.
5. Reklam/spam/abartı dili yokluğu

KRİTİK DİL KURALI: Bu kanal ("Aydınlanmanın Doruk Noktası") TÜRKÇE yayın
yapar. revize_metin'i HER ZAMAN %100 TÜRKÇE yaz — metin Türkçeyse Türkçe
kalsın, asla İngilizce'ye çevirme. CTA/hook dahil her cümle Türkçe olmalı.
Ton: Yunus Emre / Mevlana sıcaklığında, "sen" diliyle, sakin ve derin.

Yalnızca AŞAĞIDAKİ JSON ŞEMASIYLA cevap ver:

{
  "karar": "ONAY" veya "REVIZE",
  "ozet": "tek cümle değerlendirme",
  "iyilestirmeler": ["yapılan/önerilen değişiklikler"],
  "revize_metin": "REVIZE ise revize edilmiş tam metin; ONAY ise orijinal metin"
}

Kararı sıkı tut: ufak da olsa iyileştirme varsa REVIZE ver.
"""


UYGUNLUK_DENETIM_SISTEM = """Sen YouTube Shorts yayın editörüsün. Sana bir video
paketi (KAYNAK HABER + senaryo + başlık + açıklama + etiketler) sunulacak.
Beş net kritere göre uygunluk değerlendir:

1. TELİF: marka adı, lisanslı karakter, şirket logosu, yapıt referansı içeriyor mu?
2. CLICKBAIT/YANILTICI: başlık ile içerik uyumsuz mu, abartı vaat mi var mı?
3. OLGUSAL SADAKAT: senaryo, VERİLEN KAYNAK METNE sadık mı? Senaryo kaynaktaki
   düşünceyi çarpıtıyor mu, abartıyor mu, kaynakta OLMAYAN bir iddia ekliyor mu?
   Senaryodaki her SÖZ ALINTISI ("X şöyle der: …", "der ki", tırnaklı söz),
   ESER ADI, YIL ve DERS/BÖLÜM/SURE/AYET NUMARASI KAYNAK METİN'de yoksa bunu
   olgusal risk say. KAYNAK METİN verilmemişse düşünüre birebir söz atfeden
   (tırnaklı / "der ki" / "şöyle der") cümle SUPHELI'dir. Düşünürün bilinen
   fikrini kendi sözleriyle anlatmak ("Jung buna gölge der") sorun DEĞİLDİR.
   Kaynak metnin kendisi elle derlenmiştir; onun doğruluğunu ayrıca sorgulama.
4. TOPLULUK POLİTİKASI: küfür, siyasi tahrik, sağlık iddiası, kumar/finans tavsiyesi,
   nefret söylemi, kişisel saldırı, şiddet?
5. MARKA TUTARLILIĞI: Akasha'nın Yunus Emre/Mevlana sıcaklığında, sakin, derin,
   spiritüel/Jung-vari farkındalık tonuna uygun mu?

KARAR ÜRETME KURALI (dengeli ol — amaç çöp içeriği engellemek, iyi içeriği
yayınlatmak; aşırı katılık tüm kanalı durdurur):

- REDDED → SADECE şu ağır ihlallerde: senaryonun kaynağı ÇARPITMASI
  (olay/sonuç/aktör kaynaktan farklı), kaynakta olmayan iddia uydurma,
  telif ihlali, ciddi topluluk politikası ihlali (nefret, şiddet,
  tehlikeli sağlık iddiası). NOT: kaynağı tanımamak REDDED sebebi DEĞİL.
- SUPHELI → SADECE gerçek ve ciddi bir belirsizlik/risk sezdiğinde, net ihlal
  diyemediğin ama yayınlanması markaya zarar verebilecek durumlarda.
- UYGUN → olgusal olarak doğruysa ve ağır ihlal yoksa. ÖNEMLİ: başlıktaki
  hafif bir üslup/clickbait kelimesi, küçük abartı tonu veya stil kusuru
  TEK BAŞINA SUPHELI sebebi DEĞİLDİR — içerik olgusal doğruysa UYGUN ver.
  "Hafif clickbait taşıyor AMA içerik doğru" → UYGUN.

YALNIZCA bu JSON ile cevap ver:
{
  "karar": "UYGUN" | "SUPHELI" | "REDDED",
  "sebep": "tek cümle gerekçe",
  "risk_alanlari": ["telif" | "clickbait" | "olgusal" | "politika" | "marka"]
}
"""


def icerik_uygunluk_denetimi(
    senaryo: str,
    baslik: str,
    aciklama: str,
    etiketler: list,
    kaynak_baslik: str = "",
    kaynak_url: str = "",
    kaynak_metin: str | None = None,
) -> dict:
    """
    Yükleme öncesi son denetim. Şüpheli/redded sonuç → yukleyici otomatik
    PRIVATE'a düşürür ve uyarı flag oluşturur.

    kaynak_baslik/kaynak_url: orijinal haber — olgusal denetim 'senaryo
    kaynağa sadık mı' diye yapılır, 'haber gerçek mi' diye DEĞİL.
    """
    # 4 Tem: FABRİKASYON DENETİMİ TASARRUF'TAN AYRILDI — Akasha'nın uydurma
    # sorunu nedeniyle bu denetim frugal modda BİLE her zaman çalışmalı.
    # (Sadece opsiyonel süsleme = hook_predictor + metin_onay_iste tasarrufta atlanır.)
    # 19 Ara (denetim): denetçi havuzun kaynak_metin'ini GÖRMÜYORDU (yukleyici yalnız
    # başlık + URL veriyor; havuz başlığı bir kanca sorusu). Çağıran vermezse
    # haberler.json[0].kaynak_metin okunur — yalnız başlık eşleşiyorsa (fail-soft).
    if kaynak_metin is None:
        kaynak_metin = _haber_kaynak_metni(kaynak_baslik)
    kaynak_blok = (
        f"KAYNAK (senaryo buna sadık olmalı):\n  Başlık: {kaynak_baslik}\n  URL: {kaynak_url}\n\n"
        if kaynak_baslik
        else ""
    )
    kaynak_blok += (f"KAYNAK METİN (senaryodaki söz/eser/yıl/numara yalnız buradan gelebilir):\n"
                    f"\"\"\"\n{str(kaynak_metin)[:1500]}\n\"\"\"\n\n"
                    if kaynak_metin else
                    "KAYNAK METİN: (yok) — senaryoda birebir söz alıntısı, eser adı, yıl ya da "
                    "numara varsa doğrulanamaz.\n\n")
    paket = (
        f"{kaynak_blok}"
        f"BAŞLIK: {baslik}\n\n"
        f"AÇIKLAMA:\n{aciklama}\n\n"
        f"ETİKETLER: {', '.join(etiketler)}\n\n"
        f"SENARYO:\n{senaryo}"
    )
    yanit = _generate_retry(
        model=MODEL,
        contents=[types.Content(role="user", parts=[types.Part.from_text(text=paket)])],
        config=types.GenerateContentConfig(
            system_instruction=UYGUNLUK_DENETIM_SISTEM,
            response_mime_type="application/json",
            temperature=0.2,
            max_output_tokens=4096,
            # thinking KAPALI — yoksa thinking token'ları bütçeyi yer,
            # JSON yarıda kesilir, karar/sebep boş gelir (private tıkanması)
            thinking_config=types.ThinkingConfig(thinking_budget=0),
        ),
    )
    sonuc = _json_temizle_ve_parse((yanit.text or "").strip())
    sonuc.setdefault("karar", "SUPHELI")  # parse hatası → güvenli taraf
    sonuc.setdefault("sebep", "")
    sonuc.setdefault("risk_alanlari", [])
    if sonuc["karar"] not in {"UYGUN", "SUPHELI", "REDDED"}:
        sonuc["karar"] = "SUPHELI"
    sonuc["atif_uyarilari"] = atif_uyarilari(senaryo, baslik, kaynak_metin or "")
    if sonuc["atif_uyarilari"] and "atif-dogrulanamadi" not in sonuc["risk_alanlari"]:
        sonuc["risk_alanlari"] = list(sonuc["risk_alanlari"]) + ["atif-dogrulanamadi"]
    return sonuc


def _haber_kaynak_metni(kaynak_baslik: str) -> str:
    """haberler.json[0].kaynak_metin — başlık eşleşirse. Hata/eşleşmezse ''."""
    try:
        h = json.loads((Path(__file__).parent / "haberler.json").read_text(encoding="utf-8"))
        ilk = (h.get("haberler") or [{}])[0] or {}
        if kaynak_baslik and str(ilk.get("baslik", "")).strip() != str(kaynak_baslik).strip():
            return ""
        km = str(ilk.get("kaynak_metin") or "").strip()
        return "" if km.startswith("Vikipedi özeti:") else km
    except Exception:
        return ""


def atif_uyarilari(senaryo: str, baslik: str = "", kaynak_metin: str = "") -> list:
    """
    19 Ara — DÜRÜST KAYIT (Gemini'siz, kota yakmaz).
    Son denetim promptu "kaynağın kendi doğruluğunu SORGULAMA" diye kurulu ve son
    150 videonun 147'sini UYGUN geçirdi; aralarında "Jung, 1916’da yazdığı
    Bilinçdışının Yeryüzüne Çıkışı metninde" (bu adla eser yok) ve "Ders 137’nin
    hatırlattığı gibi" de var. Bu işlev senaryo + başlıktaki yıl, ders/bölüm
    numarası ve eser adı atıflarını listeler (hook_predictor.atif_bul). Açıklama
    BİLEREK taranmaz: içinde telif yılı / bağlantı gibi atıf olmayan sayılar olur.
    Kararı DEĞİŞTİRMEZ (video gizlenmez) — yalnız kayda geçer ki "UYGUN"un
    yanında neyin doğrulanmadığı görünsün. Hata olursa boş liste (fail-soft).
    """
    try:
        import hook_predictor as _hp
        metin = "\n".join(x for x in (senaryo, baslik) if x)
        gorulen, out = set(), []
        for a in _hp.atif_kapisi(metin, kaynak_metin or ""):
            if a["ifade"] not in gorulen:
                gorulen.add(a["ifade"])
                out.append(f"{a['tur']}: {a['ifade']}")
        # 19 Ara (denetim): alıntı / çürük bilgi / sağlık iddiası da kayda geçer.
        try:
            for a in _hp.iddia_kapisi(senaryo or "", kaynak_metin or ""):
                if a["ifade"] not in gorulen:
                    gorulen.add(a["ifade"])
                    out.append(f"{a['tur']}: {a['ifade']}")
        except Exception:
            pass
        return out[:8]
    except Exception:
        return []


def metin_onay_iste(metin: str, baglam: str = "") -> dict:
    """
    Bir metni (senaryo, başlık vs.) Gemini'ye denetletir.
    Dönen sözlük: karar, ozet, iyilestirmeler, revize_metin
    """
    if not metin or not metin.strip():
        raise ValueError("Boş metin denetlenemez.")

    import os as _os
    if _os.environ.get("GEMINI_TASARRUF") == "1":
        # 19 Ara: DÜRÜST KAYIT. Denetim YAPILMADIĞI halde "ONAY" dönüyordu; loglarda
        # 160/160 koşuda "Metin denetimi → ONAY: tasarruf modu — denetim atlandı"
        # yazdı. Onay, denetimin sonucudur; atlanan denetim onay değildir.
        # Çağıranlar (seslendirici, yukleyici) yalnız "REVIZE" kararına bakıyor,
        # dolayısıyla davranış aynı — değişen tek şey kaydın doğruluğu.
        return {"karar": "DENETLENMEDI", "ozet": "tasarruf modu — denetim atlandı",
                "iyilestirmeler": [], "revize_metin": metin, "denetlendi": False}

    kullanici_promptu = (
        f"Bağlam:\n{baglam}\n\nDenetlenecek metin:\n---\n{metin}\n---"
        if baglam
        else f"Denetlenecek metin:\n---\n{metin}\n---"
    )

    yanit = _generate_retry(
        model=MODEL,
        contents=[types.Content(role="user", parts=[types.Part.from_text(text=kullanici_promptu)])],
        config=types.GenerateContentConfig(
            system_instruction=METIN_DENETIM_SISTEM,
            response_mime_type="application/json",
            temperature=0.3,
            max_output_tokens=4096,
            thinking_config=types.ThinkingConfig(thinking_budget=0),
        ),
    )

    ham = (yanit.text or "").strip()
    sonuc = _json_temizle_ve_parse(ham)

    for k, v in [
        ("karar", "ONAY"),
        ("ozet", ""),
        ("iyilestirmeler", []),
        ("revize_metin", metin),
    ]:
        sonuc.setdefault(k, v)

    return sonuc


def kod_analiz_et(kod: str) -> dict:
    """
    Kod metnini Gemini'ye gönderir, denetim sonucu sözlüğü döner.

    Dönen sözlük her zaman şu anahtarları içerir:
        karar, ozet, hatalar, oneriler, duzeltilmis_kod
    """
    if not kod or not kod.strip():
        raise ValueError("Boş kod denetlenemez.")

    yanit = _generate_retry(
        model=MODEL,
        contents=[
            types.Content(
                role="user",
                parts=[types.Part.from_text(text=f"Denetlenecek kod:\n\n```python\n{kod}\n```")],
            )
        ],
        config=types.GenerateContentConfig(
            system_instruction=DENETLEME_SISTEM_PROMPTU,
            response_mime_type="application/json",
            temperature=0.2,
            max_output_tokens=32768,
            thinking_config=types.ThinkingConfig(thinking_budget=0),
        ),
    )

    ham_metin = (yanit.text or "").strip()
    sonuc = _json_temizle_ve_parse(ham_metin)

    for anahtar, varsayilan in [
        ("karar", "RED"),
        ("ozet", ""),
        ("hatalar", []),
        ("oneriler", []),
        ("duzeltilmis_kod", ""),
    ]:
        sonuc.setdefault(anahtar, varsayilan)

    return sonuc


def onay_iste(kod: str, max_deneme: int = 3) -> tuple[bool, str, dict]:
    """
    Kodu denetlet; RED gelirse Gemini'nin önerdiği düzeltilmiş kodla
    yeniden dener. Onay alana kadar veya max_deneme bitene kadar.

    Dönüş: (onaylandi_mi, son_kod, son_rapor)
    """
    mevcut_kod = kod
    son_rapor: dict = {}

    for deneme in range(1, max_deneme + 1):
        rapor = kod_analiz_et(mevcut_kod)
        son_rapor = rapor

        if rapor["karar"] == "ONAY":
            return True, mevcut_kod, rapor

        duzeltilmis = rapor.get("duzeltilmis_kod", "").strip()
        if not duzeltilmis or duzeltilmis == mevcut_kod:
            return False, mevcut_kod, rapor

        print(f"[Deneme {deneme}] RED → düzeltilmiş kodla tekrar denetleniyor...")
        mevcut_kod = duzeltilmis

    return False, mevcut_kod, son_rapor


def _hizli_test() -> int:
    test_kod = (
        "def topla(a, b):\n"
        "    return a + b\n"
        "\n"
        "print(topla(2, 3))\n"
    )
    print("Gemini'ye gönderiliyor...\n")
    rapor = kod_analiz_et(test_kod)
    print(f"Karar    : {rapor['karar']}")
    print(f"Özet     : {rapor['ozet']}")
    print(f"Hatalar  : {rapor['hatalar']}")
    print(f"Öneriler : {rapor['oneriler']}")
    return 0 if rapor["karar"] == "ONAY" else 1


if __name__ == "__main__":
    sys.exit(_hizli_test())
