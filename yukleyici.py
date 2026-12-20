import argparse
import json
import os
import re
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

import bridge


PANEL_KOK = Path(__file__).parent
SHORTS_KLASORU = PANEL_KOK / "shorts_ciktilari"
SES_KLASORU = PANEL_KOK / "ses_ciktilari"
CLIENT_SECRET = PANEL_KOK / "client_secret.json"
TOKEN_DOSYASI = PANEL_KOK / "token.json"
YUKLEME_LOGU = PANEL_KOK / "yuklemeler.json"
DENETIM_UYARI_FLAG = PANEL_KOK / ".denetim_uyari"   # workflow şüpheli içerik issue tetikleyici
BASARI_BILDIRIM_FLAG = PANEL_KOK / ".basarili_yayin" # workflow başarılı yayın issue tetikleyici

# 19 Ara — HOOK QC DÜŞÜKSE YÜKLEME YOK (eski davranış: PRIVATE yükle).
# Ölçüm: 5-18 Ara 56 kayıttan 12'si private (%21), 30 Kas'tan beri 17 video hâlâ gizli;
# hepsi "hook skor <5 → PRIVATE" yolundan. Gizli video kimseye gösterilmiyor ama
# yuklemeler.json'a yazıldığı için slot_kapisi onu günlük adede sayıyordu: 2, 4, 7, 12,
# 14, 16 Ara'da günde yalnız 2 public video çıktı. Yeni davranış: eşik altı video
# YÜKLENMEZ ve yuklemeler.json'a YAZILMAZ (slot sayımı o dosyadan — slot_kapisi.py'ye
# dokunulmadı), sonraki tetik yeni konuyla dener. Kota koruması: aynı UTC gününde en çok
# HOOK_RET_GUNLUK_AZAMI ret; sonrasında eski davranışa (private yükleme) dönülür ki
# tetikleyiciler bütün gün boşa senaryo/TTS/montaj yakmasın. Sayaç hook_ret.json'da
# (main.yml "Ek durum dosyalarını commit et" adımı kalıcı kılar; o adım push edemezse
# sayaç o koşu için kaybolur ve tavan bir ret gevşer); dosyaya YAZILAMAZSA ret yapılmaz,
# eski davranış uygulanır.
HOOK_ESIK = 5
HOOK_RET_GUNLUK_AZAMI = 2
HOOK_RET_DOSYASI = PANEL_KOK / "hook_ret.json"
HOOK_RET_FLAG = PANEL_KOK / ".hook_ret"               # workflow "video yüklenmedi" issue tetikleyici
YUKLEME_TAMAM_FLAG = PANEL_KOK / ".yukleme_tamam"     # workflow: bu koşuda YouTube'a video çıktı
MUZIK_GECMIS_DOSYASI = PANEL_KOK / "muzik_gecmisi.json"   # montajci yazar (son kayıt = bu videonun müziği)

YOUTUBE_SCOPES = [
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl",  # comment+caption upload
]
# yt-analytics.readonly scope ayrı bir OAuth flow gerektirir; analytics.py
# kendi token'ını yönetir (token_analytics.json). yukleyici stabil kalır.
YOUTUBE_KATEGORI_NEWS = "25"        # News & Politics
YOUTUBE_KATEGORI_TECH = "28"        # Science & Technology
YOUTUBE_KATEGORI_ANIMALS = "15"     # Pets & Animals
YOUTUBE_KATEGORI_EDU = "27"         # Education
YOUTUBE_KATEGORI_PEOPLE = "22"      # People & Blogs (Akasha — kişisel/spiritüel blog varsayılanı)

# 19 Ara — PROMPT DÜZELTMELERİ (ölçüm + diğer paketlerin isteği):
#  · "Carl Jung 1916'da gölge kavramını ortaya attı" örneği ve "SATIR 2-3: somut bir
#    referans (yıl, yazar, kitap, ders no)" talimatı KALDIRILDI: senaryodan temizlenen
#    uydurma atıf (yıl/ders no) başlık ve açıklamadan geri giriyordu.
#  · "Title ... soru değil, hisli ifade" satırı KALDIRILDI: tek kalıba zorluyordu.
#    Ölçüm (yuklemeler.json son 80 başlık): 62'si "X'e göre ..." kalıbı. Başlık artık
#    haberci'nin seçtiği başlıktır (haberler[0].baslik + baslik_kalibi); bu prompt yalnız
#    açıklama + etiket üretir, başlık yoksa kalıbı kullanıcı mesajından alır.
METADATA_SISTEM_PROMPTU = """YouTube Shorts metadata üret — STRICT JSON.

DİL: TÜM çıktı (title, description, tags) **TÜRKÇE**. Kanal: Aydınlanmanın
Doruk Noktası (@akashainme) — Türkiye odaklı spiritüel / Jung-vari kanal.

Schema:
{
  "title": "60-95 karakter. Ana anahtar kelime ilk 50 karakterde olmalı (SEO).
            Emoji yok. TAMAMI BÜYÜK HARF yazma (ALL CAPS yasak) — ama normal
            Türkçe yazım kuralları GEÇERLİ: cümle büyük harfle başlar, özel
            adlar (Mevlânâ, Mesnevi, Yunus Emre, İbn Arabî, Carl Jung, Kur'an)
            büyük harfle yazılır, özel ada gelen ek kesme işaretiyle ayrılır
            (Mesnevi'nin, Jung'un). Şapkalı harfler korunur (âlem-i misal).
            YASAK klişe sözcükler: 'şok edici',
            'inanamayacaksın', 'bunu kimse söylemez', 'gerçek perde arkası',
            'aklını başından alacak', 'çılgın', 'inanılmaz'. Başlık sakin,
            edebi, doğrudan olsun.",
  "description": "200-400 karakter. Türkçe yazım/imla kurallarına UY: cümle
    büyük harfle başlar, özel adlar büyük, özel ada gelen ek kesme işaretiyle
    ayrılır, noktalama öncesi boşluk yok. Yapı:
    - SATIR 1 (en önemli, ilk 100 karakter): izleyicinin bu videodan alacağı
      fikri tek cümlede ver; başlığı TEKRAR ETME, ona bir şey ekle.
      Örnek: 'Bulanık suyu durultmanın yolu onu karıştırmayı bırakmaktır;
      zihin için de aynısı geçerli.'
      Anahtar kelime ilk 80 karakterde geçsin.
      YASAK açılışlar: 'Biliyor muydun', 'Hiç düşündün mü', 'Bir zaman',
      'Şimdi sana harika bir sır vereceğim'. Sakin doğal cümleyle başla.
    - SATIR 2-3: fikri gündelik hayata bağlayan 1-2 sade cümle. Senaryoda ya da
      KAYNAK NOTU'nda GEÇMEYEN hiçbir yıl, eser/kitap adı, ders/bölüm numarası
      YAZMA; emin değilsen düşünürün yalnız adını an.
    - SON SATIR: 4-6 hashtag. Mutlaka #Shorts + 3-5 niş:
      #spiritüelyolculuk #içyolculuk #özsevgi #ruhsalgelişim #mucizelerkursu
      #carljung #taoteching #yunusemre #farkındalık #mindfulness
    Dış link YOK. 'Abone ol' / 'beğen' YOK (description'da).",
  "tags": ["8-12 küçük harf tag, '#' yok, tek tag içinde boşluk yok. Karışım:
            - 3 geniş: 'spiritüellik', 'ruhsalgelişim', 'içsel yolculuk',
              'farkındalık', 'mindfulness'
            - 5 spesifik: konuya özel ('carl jung', 'gölge', 'mucizeler kursu',
              'tao te jing', 'persona', 'bireyleşme', 'akashic', 'sufi', 'yunus emre')
            - 2 trend: 'shorts', 'türkçe', 'motivasyon', 'felsefe'"]
}

Kurallar:
- KAYNAK SADAKATI (en üst): title + description, senaryo + kaynağa %100 sadık.
  Sahte alıntı, uydurma yıl, abartı çıkarım YOK.
- Kullanıcı mesajında "SABİT BAŞLIK" varsa title alanına onu HARFİ HARFİNE yaz.
- "SABİT BAŞLIK" yoksa: doğal Türkçe merak/çelişki; "BAŞLIK KALIBI" verilmişse o
  kalıpta yaz. "X'e göre ..." kalıbını yalnız BAŞLIK KALIBI bunu istiyorsa kullan.
- Description sade Türkçe, edebi ton
- Hashtag son satır, max 4-6
- Tags arama eşleştirme — spesifik kalsın
- ÇIKTI: yalnızca JSON nesnesi, başka şey yok
"""


def _adim(n, m: str) -> None:
    print(f"\n[yukleyici · adım {n}] {m}", flush=True)


def _alt(m: str) -> None:
    print(f"   ↳ {m}", flush=True)


# ---------------------------------------------------------------------------
# Dosya seçimi
# ---------------------------------------------------------------------------
_DAMGA_RE = re.compile(r"_(\d{8}_\d{6})\.")


def _en_son(klasor: Path, desen: str) -> Path:
    adaylar = sorted(klasor.glob(desen), key=lambda p: p.stat().st_mtime, reverse=True)
    if not adaylar:
        raise FileNotFoundError(f"Bulunamadı: {klasor}/{desen}")
    return adaylar[0]


def _damga(yol: Path) -> str:
    e = _DAMGA_RE.search(yol.name)
    if not e:
        raise RuntimeError(f"Dosya adında zaman damgası yok: {yol.name}")
    return e.group(1)


def en_son_video_ve_senaryo() -> tuple[Path, str]:
    """
    En son MP4 alınır. Senaryo TXT, en son MP3 ile aynı damgadan okunur
    (TXT ↔ MP3 üretimde birlikte yazılır; MP4 sonradan başka bir damgayla
    montajlanmış olabilir).
    """
    mp4 = _en_son(SHORTS_KLASORU, "shorts_*.mp4")
    mp3 = _en_son(SES_KLASORU, "seslendirme_*.mp3")
    damga = _damga(mp3)
    txt = SES_KLASORU / f"senaryo_{damga}.txt"
    if not txt.exists():
        raise FileNotFoundError(f"MP3 ile eşleşen senaryo yok: {txt.name}")
    return mp4, txt.read_text(encoding="utf-8").strip()


# ---------------------------------------------------------------------------
# Metadata üretimi + denetimi
# ---------------------------------------------------------------------------

# 19 Ara: başlık kesme. Eski sürüm 100 karakteri aşan başlığı [:97]+"..." ile
# KELİME ORTASINDAN kesiyordu. Son 80 başlıkta en uzun 80 karakterdi (yani hiç
# tetiklenmedi) ama tetiklendiğinde yarım kelime + üç nokta bırakırdı.
def _baslik_kisalt(baslik: str, azami: int = 100) -> str:
    baslik = re.sub(r"\s+", " ", baslik or "").strip()
    if len(baslik) <= azami:
        return baslik
    kesik = baslik[:azami - 1]
    if " " in kesik[20:]:
        kesik = kesik[:kesik.rindex(" ")]
    return kesik.rstrip(" ,;:-–—") + "…"


def _etiket_temizle(etiketler) -> list:
    """Etiket listesini YouTube'un kabul edeceği hale getir: metin, '#'/'<>' yok,
    tekrar yok, toplam ≤ 450 karakter (API sınırı 500; aşılırsa invalidTags → yükleme
    ölür). Liste değilse boş liste."""
    # 19 Ara (denetim): Gemini 'tags' alanını bazen tek dize veriyor ('rüya, jung, gölge');
    # eskiden bu 0 etiket demekti (t9_cesitli C: dize → 0). Dize artık virgülden bölünür.
    if isinstance(etiketler, str):
        etiketler = etiketler.split(",")
    if not isinstance(etiketler, (list, tuple)):
        return []
    out, gorulen, toplam = [], set(), 0
    for e in etiketler:
        t = re.sub(r"\s+", " ", str(e or "")).strip().lstrip("#").replace("<", "").replace(">", "")
        t = t.replace(",", " ").strip()[:60]
        if not t or t.lower() in gorulen:
            continue
        maliyet = len(t) + (2 if " " in t else 0) + 1   # boşluklu etiket tırnakla sayılır
        if toplam + maliyet > 450:
            break
        gorulen.add(t.lower()); out.append(t); toplam += maliyet
    return out


def _metadata_dogrula(veri: dict) -> dict:
    """Metadata alanlarını YouTube gereksinimlerine göre doğrular ve düzeltir."""
    # YouTube API title/description'da < ve > kabul etmiyor (XSS güvenliği).
    # Gemini bazen kaynaktaki HTML tag adlarını (örn '<dl>') başlığa olduğu
    # gibi taşıyor → 'invalidTitle' 400. Tag karakterlerini güvenli formata çevir.
    for alan in ("title", "description"):
        if not isinstance(veri.get(alan), str):
            veri[alan] = str(veri.get(alan) or "")
        veri[alan] = veri[alan].replace("<", "(").replace(">", ")").strip()
    veri["tags"] = _etiket_temizle(veri.get("tags"))
    # Boş title — YouTube reddi; basit fallback (denetim sonrası fark edilirse)
    # 2 Tem: Q/A-şablon sızıntısı — başlık "Q:"/"A:"/"Soru:" önekiyle başlamasın
    # (metadata fallback senaryonun ilk satırını alınca "A: ..." başlık oluyordu)
    if isinstance(veri.get("title"), str):
        veri["title"] = re.sub(
            r'^\s*(?:[QA]|Soru|Cevap|Question|Answer)\s*[:\-–.]\s*',
            "", veri["title"], flags=re.I).strip().strip('"').strip()
    if not veri.get("title"):
        # 19 Ara: eski yedek "Tech News Update" idi (başka kanalın şablonundan kalma,
        # İngilizce). Türkçe kanalda İngilizce haber başlığı çıkmasın.
        veri["title"] = "Bugün için bir farkındalık"
    veri["title"] = _baslik_kisalt(veri["title"], 100)
    if "#Shorts" not in veri["description"]:
        veri["description"] = veri["description"].rstrip() + "\n\n#Shorts"
    # 31 Tem: SHORTS→LONG-FORM KÖPRÜSÜ — günlük ~1K Shorts izleyicisini long-form'a
    # taşıyan tek dağıtım kanalı (long-form korpus analizi: 4 video, 13 izlenme —
    # sorun kalite değil KEŞFEDİLEMEME). long_form_son.json'u long_form_uretici yazar.
    try:
        _lf = json.loads((PANEL_KOK / "long_form_son.json").read_text(encoding="utf-8"))
        # 19 Ara: bu işlev aynı veriyle İKİ kez çağrılabiliyor (metadata_uret + denetim
        # revizesi); korumasızken köprü satırı açıklamaya ikinci kez ekleniyordu.
        if _lf.get("video_id") and f"youtu.be/{_lf['video_id']}" not in veri["description"]:
            veri["description"] = (veri["description"].rstrip() +
                f"\n\n🎬 {_lf.get('etiket','Uzun video')}: https://youtu.be/{_lf['video_id']}")
    except Exception:
        pass  # köprü dosyası yoksa sessiz devam
    # 20 Haz: CTA + Playlist sonek (abone toplama + iç trafik)
    # NOT: @mindgaps handle Emre Studio'da kesinleşince doğrula; playlist ID'leri
    # kanal açılıp ilk playlist'ler oluşunca eklenecek (şimdilik sadece subscribe).
    cta_sonek = (
        "\n\n━━━━━━━━━━━━━━━━━━━━\n"
        "🕯️ Yolun aydın olsun — abone ol:\n"
        "https://youtube.com/@akashainme?sub_confirmation=1\n\n"
        "Her gün içine biraz daha derin in."
    )
    if "sub_confirmation" not in veri["description"]:
        veri["description"] = veri["description"].rstrip() + cta_sonek
    return veri


def _son_basliklar(adet: int = 12) -> list[str]:
    """Son yüklenen başlıklar — yeni başlık bunlardan FARKLI olsun."""
    try:
        d = json.loads(YUKLEME_LOGU.read_text(encoding="utf-8"))
        kayitlar = d if isinstance(d, list) else d.get("yuklemeler", [])
        return [k.get("title", "") for k in kayitlar[-adet:] if k.get("title")]
    except Exception:
        return []


def _onceki_aciklamalar() -> set:
    """Geçmiş videoların açıklama ilk satırları (sadeleştirilmiş, ilk 120 karakter)."""
    try:
        d = json.loads(YUKLEME_LOGU.read_text(encoding="utf-8"))
        kayitlar = d if isinstance(d, list) else d.get("yuklemeler", [])
        return {_sade_anahtar(str(k.get("aciklama_ilk_satir") or ""))[:120]
                for k in kayitlar if isinstance(k, dict) and k.get("aciklama_ilk_satir")}
    except Exception:
        return set()


# 19 Ara: yedek etiketler İngilizceydi ('jung','psychology',...) — Türkçe kanal.
_METADATA_YEDEK = ['spiritüellik', 'farkındalık', 'içselyolculuk', 'ruhsalgelişim',
                   'felsefe', 'psikoloji', 'shorts', 'türkçe']


# ---------------------------------------------------------------------------
# 19 Ara — KONU KAYDI (haberci) + SENARYO YAN DOSYASI (seslendirici)
# ---------------------------------------------------------------------------
def _konu_oku() -> dict:
    """haberler.json → haberler[0] (bu videonun konusu). Yoksa/bozuksa boş sözlük."""
    try:
        h = json.loads((PANEL_KOK / "haberler.json").read_text(encoding="utf-8"))
        ilk = (h.get("haberler") or [None])[0]
        return ilk if isinstance(ilk, dict) else {}
    except Exception:
        return {}


def _senaryo_meta_oku() -> dict:
    """ses_ciktilari/senaryo_<damga>.json (en son MP3'ün damgası). Yoksa boş sözlük."""
    try:
        mp3 = _en_son(SES_KLASORU, "seslendirme_*.mp3")
        yol = SES_KLASORU / f"senaryo_{_damga(mp3)}.json"
        veri = json.loads(yol.read_text(encoding="utf-8"))
        return veri if isinstance(veri, dict) else {}
    except Exception:
        return {}


_META_ALANLARI = ("model", "senaryo_cagrisi", "kapi_tutmadi", "metin_denetimi",
                  "ses_yedege_dustu", "sure_sn", "iskelet")


def _sade_anahtar(metin: str) -> str:
    return re.sub(r"[\W_]+", "", (metin or "").replace("İ", "i").replace("I", "ı").lower())


def _sabit_baslik(konu: dict, son_basliklar: list) -> str:
    """haberci'nin seçtiği başlık YouTube başlığı olmaya uygunsa onu döndür.
    Uygun değil (boş, çok kısa/uzun, son 12 başlıktan biriyle aynı) → '' (Gemini üretir)."""
    b = re.sub(r"\s+", " ", str((konu or {}).get("baslik") or "")).strip().strip('"').strip()
    if not (12 <= len(b) <= 100):
        return ""
    if _sade_anahtar(b) in {_sade_anahtar(x) for x in (son_basliklar or [])}:
        return ""
    return b


def _baslik_kalibi(konu: dict, baslik: str = "") -> str:
    """haberci'nin kalıbı; yoksa konu_defteri.kalip_bul(başlık); o da yoksa ''."""
    kalip = str((konu or {}).get("baslik_kalibi") or "").strip()
    if kalip:
        return kalip
    try:
        import konu_defteri
        return str(konu_defteri.kalip_bul(baslik or (konu or {}).get("baslik", "")) or "")
    except Exception:
        return ""


_GELENEK_ETIKET = {"dogu": "doğu felsefesi", "bati": "batı felsefesi", "psikoloji": "psikoloji",
                   "tasavvuf": "tasavvuf", "modern": "felsefe", "yoga": "yoga"}
_SAPKA = str.maketrans("âîûÂÎÛ", "aiuAİU")


_TR_HARF = set("çğıöşüÇĞÖŞÜâîûÂÎÛ")


def _hashtag(ad: str) -> str:
    """'Hacı Bektâş-ı Velî' → 'hacıbektaşveli' (harf dışı her şey atılır).
    19 Ara (denetim): t2_havuz_tumu dökümünde '#sadiişirazi', '#niyaziimısri',
    '#clanceveımes', '#brickmanvecampbell' çıkıyordu. (1) Farsça izafet eki '-i/-ı'
    atılır (Sâdî-i Şîrâzî → sadişirazi). (2) İki kişilik adlarda ('X ve Y') yalnız ilki.
    (3) 'I' yalnız sözcükte Türkçe harf varsa 'ı' olur (Imes → imes; Işık → ışık)."""
    ad = (ad or "").translate(_SAPKA)
    ad = re.split(r"\s+(?:ve|and|&)\s+", ad, maxsplit=1)[0]
    ad = re.sub(r"-[ıiIİ](?=\s|$)", "", ad)
    sozcukler = []
    for s in ad.split():
        turkce = any(h in _TR_HARF for h in s)
        s = s.replace("İ", "i").replace("I", "ı" if turkce else "i")
        sozcukler.append(s.lower())
    return re.sub(r"[^a-zçğıöşü0-9]", "", "".join(sozcukler))


def _ilk_cumleler(metin: str, adet: int = 2, azami: int = 320) -> str:
    cumleler = re.split(r"(?<=[.!?…])\s+", (metin or "").strip())
    out = ""
    for c in cumleler[:adet]:
        if len(out) + len(c) + 1 > azami:
            break
        out = (out + " " + c).strip()
    return out or (metin or "").strip()[:azami]


def _havuz_metadata(konu: dict, baslik: str, senaryo: str) -> dict | None:
    """
    19 Ara — GEMINI'SİZ METADATA (konu havuzundan gelen konular için).
    Havuzdaki her konunun elle derlenmiş, kaynağı belli bir `kaynak_metin`i var
    (örn. "Tao Te Ching'in 15. bölümünde şu soru sorulur: ..."). Açıklamanın ilk satırı
    için bundan iyisi yok: izleyiciye fikrin NEREDEN geldiğini söyler ve uydurma içermez.
    Eski yol bu videolar için de Gemini'ye açıklama yazdırıyordu (video başına 1 ana
    model çağrısı; kota günün 3-4. videosunda bitiyor) ve prompt "yıl, kitap, ders no"
    istediği için uydurma atıf üretiyordu. Koşul tutmazsa None → eski (Gemini) yol.
    """
    try:
        if not baslik or (konu or {}).get("kaynak") != "konu-havuzu":
            return None
        kaynak_metin = re.sub(r"\s+", " ", str(konu.get("kaynak_metin") or "")).strip()
        if len(kaynak_metin) < 60:
            return None
        # Havuz 123 konu; günde 4 videoyla ~1 ayda ikinci tura girer. Aynı kaynak metni
        # daha önce bir videonun açıklaması olduysa (kayıttaki aciklama_ilk_satir) aynı
        # açıklama ikinci kez yayınlanmaz → None (Gemini, KAYNAK NOTU ile yenisini yazar).
        if _sade_anahtar(kaynak_metin)[:120] in _onceki_aciklamalar():
            print("[yukleyici] bu kaynak metni daha önce açıklama oldu → açıklamayı Gemini yazacak", flush=True)
            return None
        dusunur = str(konu.get("dusunur_adi") or "").strip()
        gelenek = _GELENEK_ETIKET.get(str(konu.get("gelenek") or ""), "")
        etiketler = ["#Shorts"]
        for h in (_hashtag(dusunur), _hashtag(gelenek), "farkındalık", "içyolculuk"):
            if h and f"#{h}" not in etiketler:
                etiketler.append(f"#{h}")
        tags = [t for t in (dusunur.lower(), gelenek) if t] + list(_METADATA_YEDEK)
        return {"title": baslik,
                "description": kaynak_metin + "\n\n" + " ".join(etiketler[:6]),
                "tags": tags}
    except Exception:
        return None


def _atif_suz(veri: dict, kaynak: str, senaryo: str, baslik_sabit: bool) -> list:
    """
    19 Ara — AÇIKLAMA/BAŞLIK ATIF KAPISI (deterministik, kota yakmaz).
    Senaryo, seslendirici'de kaynağa göre süzülüyor; ama başlık+açıklamayı AYRI bir
    Gemini çağrısı yazıyor ve temizlenen atıf buradan geri giriyordu. `kaynak` içinde
    (konu kaynak_metni + senaryo) geçmeyen yıl / ders-bölüm numarası / eser adı
    hook_predictor.atif_kapisi ile bulunur; açıklamada o CÜMLE bütünüyle atılır
    (başlıkta atif_temizle denenir). Açıklama gövdesi çok kısalırsa senaryonun atıfsız
    ilk iki cümlesi konur. Dönen liste = temizlenen ifadeler (kayda geçer).
    Hata olursa hiçbir şeye dokunmaz (fail-soft).
    """
    try:
        import hook_predictor as _hp
    except Exception:
        return []
    temizlenen = []
    try:
        satirlar = str(veri.get("description") or "").split("\n")
        yeni_satirlar = []
        for satir in satirlar:
            # etiket satırı, bağlantı ve CTA/köprü/müzik satırları atıf taramasına girmez
            if (not satir.strip() or satir.lstrip().startswith(("#", "━", "🕯️", "🎬", "🎵"))
                    or "http" in satir):
                yeni_satirlar.append(satir)
                continue
            kalan = _hp.atif_kapisi(satir, kaynak)
            if not kalan:
                yeni_satirlar.append(satir)
                continue
            temizlenen += [a["ifade"] for a in kalan]
            # Açıklamada atıflı CÜMLE bütünüyle atılır. (atif_temizle yalnız ifadeyi
            # söküyor: "Mucizeler Kursu'nun 137. dersi de aynı şeyi söyler" →
            # "Mucizeler Kursu de aynı şeyi söyler" — bozuk ve hâlâ doğrulanmamış iddia.)
            yeni = " ".join(c for c in _hp.cumlelere_bol(satir)
                            if not _hp.atif_kapisi(c, kaynak))
            if yeni.strip():
                yeni_satirlar.append(yeni.strip())
        def _govde_mi(x: str) -> bool:
            return bool(x.strip()) and not x.lstrip().startswith(("#", "━", "🕯️", "🎬", "🎵")) \
                and "http" not in x
        govde = " ".join(x for x in yeni_satirlar if _govde_mi(x)).strip()
        if temizlenen:
            if len(govde) < 40:
                diger = [x for x in yeni_satirlar if not _govde_mi(x)]
                while diger and not diger[0].strip():
                    diger.pop(0)
                yedek = " ".join(c for c in re.split(r"(?<=[.!?…])\s+", (senaryo or "").strip())
                                 if c and not _hp.atif_kapisi(c, kaynak))
                yeni_satirlar = [_ilk_cumleler(yedek or senaryo)] + ([""] + diger if diger else [])
            veri["description"] = re.sub(r"\n{3,}", "\n\n", "\n".join(yeni_satirlar)).strip()
        if not baslik_sabit:
            kalan_b = _hp.atif_kapisi(veri.get("title", ""), kaynak)
            if kalan_b:
                yeni_b, k2 = _hp.atif_temizle(veri["title"], kaynak)
                if not k2 and len(yeni_b.strip()) >= 12:
                    temizlenen += [a["ifade"] for a in kalan_b]
                    veri["title"] = yeni_b.strip()
                else:
                    temizlenen += [f"BAŞLIKTA KALDI: {a['ifade']}" for a in kalan_b]
    except Exception as h:
        print(f"[yukleyici] atıf kapısı atlandı ({str(h)[:80]})", flush=True)
    return list(dict.fromkeys(temizlenen))


def metadata_uret(senaryo: str, konu: dict | None = None) -> dict:
    """
    Başlık + açıklama + etiket.
    19 Ara: (1) başlık haberci'nin seçtiği başlıktır (konu["baslik"]); Gemini'den
    başlık yalnız o yoksa/uygunsuzsa istenir, o zaman da konu["baslik_kalibi"] verilir.
    (2) havuz konularında açıklama+etiket Gemini'siz kurulur (_havuz_metadata).
    (3) açıklama/başlık atıf kapısından geçer (_atif_suz).
    Dönen sözlükte ek alanlar: _baslik_kaynagi, _baslik_kalibi, _metadata_yolu,
    _atif_temizlendi (yüklemeye gitmez; kayıt için).
    """
    konu = konu if isinstance(konu, dict) else {}
    son = _son_basliklar()
    # Sabit başlık için bakılan pencere BÜTÜN geçmiş: haberci'nin sabit (evergreen)
    # listesi ya da havuzun ikinci turu aynı başlığı aylar sonra yeniden verebilir;
    # daha önce yayınlanmış başlık aynen kullanılmaz, o durumda Gemini yenisini yazar.
    sabit = _sabit_baslik(konu, _son_basliklar(adet=100000) or son)
    kalip = _baslik_kalibi(konu, sabit)
    kaynak = "\n".join(x for x in (str(konu.get("kaynak_metin") or ""), senaryo or "",
                                    str(konu.get("baslik") or "")) if x)

    def _bitir(veri: dict, yol: str, baslik_kaynagi: str) -> dict:
        if sabit:
            veri["title"] = sabit
        # Açıklama gövdesi boş/çok kısa geldiyse (Gemini boş alan döndürdü) ilk satır
        # etiket yığını olmasın: senaryonun ilk iki tam cümlesi gövde olur.
        try:
            _satirlar = str(veri.get("description") or "").split("\n")
            _govde = " ".join(x.strip() for x in _satirlar if x.strip() and not x.lstrip().startswith("#"))
            if len(_govde) < 20:
                _etiket = [x for x in _satirlar if x.lstrip().startswith("#")]
                veri["description"] = "\n\n".join([_ilk_cumleler(senaryo)] + _etiket).strip()
        except Exception:
            pass
        temizlenen = _atif_suz(veri, kaynak, senaryo, baslik_sabit=bool(sabit))
        veri = _metadata_dogrula(veri)
        # 19 Ara (denetim): Gemini etiket vermezse / dize / tek etiket verirse video 0-1
        # etiketle gidiyordu (t9_cesitli C). 5'ten azsa düşünür + gelenek + yedek listeyle
        # tamamlanır (Gemini çağrısı yok).
        try:
            if len(veri.get("tags") or []) < 5:
                _ek = [str(konu.get("dusunur_adi") or "").strip().lower(),
                       _GELENEK_ETIKET.get(str(konu.get("gelenek") or ""), "")]
                veri["tags"] = _etiket_temizle(list(veri.get("tags") or []) + _ek + list(_METADATA_YEDEK))
        except Exception:
            pass
        veri["_baslik_kaynagi"] = "haberci" if sabit else baslik_kaynagi
        # 19 Ara (denetim): kayıttaki kalıp eskiden konu başlığından (ya da haberci'nin
        # istediği kalıptan) yazılıyordu; başlığı Gemini/yedek yazınca yanlıştı
        # (t9_cesitli A: kayıt 'gore', gerçek 'soru'). Artık NİHAİ başlıktan hesaplanır;
        # haberci'nin istediği ayrı alanda.
        veri["_baslik_kalibi"] = _baslik_kalibi({}, veri.get("title", ""))
        veri["_istenen_kalip"] = kalip
        veri["_metadata_yolu"] = yol
        veri["_atif_temizlendi"] = temizlenen
        return veri

    hazir = _havuz_metadata(konu, sabit, senaryo)
    if hazir:
        print("[yukleyici] metadata: konu havuzu kaydından kuruldu (Gemini çağrısı YOK)", flush=True)
        return _bitir(hazir, "havuz-deterministik", "haberci")

    try:
        kacin = ""
        if sabit:
            kacin = (f"\n\nSABİT BAŞLIK (title alanına HARFİ HARFİNE bunu yaz, değiştirme):\n{sabit}"
                     "\nAçıklama ve etiketleri bu başlığa ve senaryoya göre üret.")
        else:
            if kalip:
                try:
                    import konu_defteri as _kd
                    tarif = _kd.KALIP_ACIKLAMA.get(kalip, "")
                except Exception:
                    tarif = ""
                if tarif:
                    kacin += f"\n\nBAŞLIK KALIBI: {kalip} — {tarif}"
            if son:
                liste = "\n".join(f"- {b}" for b in son)
                kacin += (f"\n\nBU SON BAŞLIKLARDAN FARKLI, ÖZGÜN bir başlık üret "
                          f"(kalıp/kelime tekrarı yapma, aynı başlığı ASLA verme):\n{liste}")
        if konu.get("kaynak_metin"):
            kacin += f"\n\nKAYNAK NOTU (atıf yalnız buradaki bilgiyle yapılabilir):\n{konu['kaynak_metin']}"
        yanit = bridge.gemini_metin_uret(
            prompt=f"Script:\n{senaryo}{kacin}",
            sistem_promptu=METADATA_SISTEM_PROMPTU,
            sicaklik=0.7,
            max_token=2048,
        )
        eslesme = re.search(r"\{.*\}", yanit, re.DOTALL)
        if not eslesme:
            raise RuntimeError(f"Metadata JSON çıkmadı:\n{yanit}")
        veri = json.loads(eslesme.group(0))
        veri.setdefault("title", "")
        veri.setdefault("description", "")
        veri.setdefault("tags", [])
        return _bitir(veri, "gemini", "gemini")
    except Exception as _h:
        print(f"[yukleyici] metadata Gemini düştü ({str(_h)[:90]}) → senaryodan basit metadata", flush=True)
        # 19 Ara: yedek başlık "Did You Know?" (İngilizce) idi; açıklama senaryonun ilk
        # 400 karakterini cümle ortasından kesiyordu. Artık: haberci başlığı (varsa),
        # açıklama = senaryonun ilk iki TAM cümlesi.
        return _bitir({"title": sabit or _yedek_baslik(konu, senaryo),
                       "description": _ilk_cumleler(senaryo),
                       "tags": list(_METADATA_YEDEK)}, "yedek-senaryo", "yedek")


def _yedek_baslik(konu: dict, senaryo: str) -> str:
    """
    19 Ara (denetim): Gemini'siz yedek başlık. Eskiden senaryonun İLK cümlesiydi:
    'Dur.' (4 krk) ya da 95. karakterden kelime ortasında kesik başlık public çıktı
    (t9_cesitli B). Sıra: (1) haberci'nin başlığı 12-100 karakterse — daha önce
    yayınlanmış olsa da (aynı başlık, 4 harflik başlıktan iyidir); (2) senaryonun
    cümleleri en az 20 karaktere ulaşana dek eklenir, 95'i aşan kısım kelime
    sınırında kesilir. Hata → eski davranış (ilk satır).
    """
    try:
        b = re.sub(r"\s+", " ", str((konu or {}).get("baslik") or "")).strip().strip('"').strip()
        if 12 <= len(b) <= 100:
            return b
        out = ""
        for c in re.split(r"(?<=[.!?…])\s+", re.sub(r"\s+", " ", (senaryo or "").strip())):
            if not c:
                continue
            out = (out + " " + c).strip()
            if len(out) >= 20:
                break
        return _baslik_kisalt(out, 95) if out else ""
    except Exception:
        return _baslik_kisalt((senaryo or "").strip().split("\n")[0].strip(), 95)


def metadatayi_denetlet(veri: dict, senaryo: str) -> dict:
    metin_paketi = (
        f"TITLE: {veri['title']}\n\n"
        f"DESCRIPTION:\n{veri['description']}\n\n"
        f"TAGS: {', '.join(veri['tags'])}"
    )
    baglam = (
        "Bu bir YouTube Shorts metadata paketi (başlık + açıklama + etiketler). "
        "Senaryoya sadık, dürüst ve ilgi çekici olmalı. Clickbait, abartı, "
        "yanıltıcı vaatler kabul edilmez.\n\n"
        f"Senaryo:\n{senaryo}"
    )
    try:
        rapor = bridge.metin_onay_iste(metin_paketi, baglam=baglam)
    except Exception as _mh:  # 3 Tem: Gemini kota (429) → opsiyonel revizeyi atla, çökme
        print(f"   ↳ Metin denetimi atlandı (Gemini kota/hata: {str(_mh)[:70]})", flush=True)
        return veri
    print(f"   ↳ Metin denetimi → {rapor['karar']}: {rapor['ozet']}")
    if rapor["karar"] != "REVIZE":
        return veri

    yeni = rapor.get("revize_metin", "")

    # Gemini bazen revize_metin alanını dict (yapılandırılmış) olarak döndürüyor.
    # Bu durumda doğrudan title/description/tags alanlarını çekmeyi dene;
    # değilse JSON'a serialize edip regex parser'a düş.
    if isinstance(yeni, dict):
        if any(k in yeni for k in ("title", "description", "tags")):
            if yeni.get("title"):
                veri["title"] = str(yeni["title"]).strip()
            if yeni.get("description"):
                veri["description"] = str(yeni["description"]).strip()
            tags = yeni.get("tags")
            if isinstance(tags, list) and tags:
                veri["tags"] = [str(t).strip() for t in tags if str(t).strip()]
            return _metadata_dogrula(veri)
        yeni = json.dumps(yeni, ensure_ascii=False)
    elif not isinstance(yeni, str):
        yeni = str(yeni)

    # Daha sağlam, bağımsız regex'ler kullanın
    # Başlık: TITLE: ile başlayan ve bir sonraki satıra veya dizenin sonuna kadar olan her şeyi arayın
    yt_match = re.search(r"TITLE:\s*(.+?)(?:\n|$)", yeni)
    if yt_match:
        veri["title"] = yt_match.group(1).strip()

    # Açıklama: DESCRIPTION: ile başlayan ve TAGS: veya dizenin sonuna kadar olan her şeyi arayın
    # Yeni satırları eşleştirmek için re.DOTALL kullanın
    yd_match = re.search(r"DESCRIPTION:\s*(.*?)(?=\n\nTAGS:|$)", yeni, re.DOTALL)
    if yd_match:
        veri["description"] = yd_match.group(1).strip()

    # Etiketler: TAGS: ile başlayan ve bir sonraki satıra veya dizenin sonuna kadar olan her şeyi arayın
    yg_match = re.search(r"TAGS:\s*(.+?)(?:\n|$)", yeni)
    if yg_match:
        veri["tags"] = [t.strip() for t in yg_match.group(1).split(",") if t.strip()]
    
    # Revize edilmiş metin üzerinde doğrulamayı yeniden uygulayın
    return _metadata_dogrula(veri)


# ---------------------------------------------------------------------------
# OAuth + YouTube istemcisi
# ---------------------------------------------------------------------------
def youtube_istemcisi():
    if not CLIENT_SECRET.exists():
        raise FileNotFoundError(
            f"client_secret.json yok: {CLIENT_SECRET}. "
            "Google Cloud Console'dan OAuth Desktop client oluştur, indir ve buraya koy."
        )
    creds = None
    if TOKEN_DOSYASI.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_DOSYASI), YOUTUBE_SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            _alt("OAuth token süresi dolmuş, refresh ediliyor...")
            creds.refresh(Request())
        else:
            _alt("İlk OAuth açılışı: tarayıcı pencerelenecek, izin ver...")
            flow = InstalledAppFlow.from_client_secrets_file(
                str(CLIENT_SECRET), YOUTUBE_SCOPES
            )
            creds = flow.run_local_server(port=0, prompt="consent", open_browser=True)
        TOKEN_DOSYASI.write_text(creds.to_json(), encoding="utf-8")
        _alt(f"Token kaydedildi: {TOKEN_DOSYASI.name}")
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


# ---------------------------------------------------------------------------
# Yükleme
# ---------------------------------------------------------------------------
def videoyu_yukle(
    youtube,
    video_yolu: Path,
    veri: dict,
    gizlilik: str,
    cocuk_icerikli: bool,
    kategori_id: str,
) -> str:
    body = {
        "snippet": {
            "title": veri["title"],
            "description": veri["description"],
            "tags": veri["tags"],
            "categoryId": kategori_id,
            "defaultLanguage": "tr",
            "defaultAudioLanguage": "tr",
        },
        "status": {
            "privacyStatus": gizlilik,
            "selfDeclaredMadeForKids": cocuk_icerikli,
            "embeddable": True,
        },
    }
    medya = MediaFileUpload(
        str(video_yolu),
        mimetype="video/mp4",
        chunksize=1024 * 1024,
        resumable=True,
    )
    istek = youtube.videos().insert(part="snippet,status", body=body, media_body=medya)

    yanit = None
    son_yuzde = -1
    while yanit is None:
        durum, yanit = istek.next_chunk()
        if durum:
            yuzde = int(durum.progress() * 100)
            if yuzde != son_yuzde:
                _alt(f"Yükleniyor: %{yuzde}")
                son_yuzde = yuzde
    return yanit["id"]


def yukleme_loguna_yaz(kayit: dict) -> None:
    log = []
    if YUKLEME_LOGU.exists():
        try:
            log = json.loads(YUKLEME_LOGU.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            log = []
    log.append(kayit)
    YUKLEME_LOGU.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")


# 19 Ara: imla.duzelt sıra sayısındaki noktayı cümle sonu sanıp sonraki kelimeyi
# büyütüyor: "Tao Te Ching'in 15. bölümünde" → "15. Bölümünde" (ölçüldü). Açıklamanın
# ilk satırı artık konu kaynak metni olduğu için ("…15. bölümünde…", "…137. dersi…")
# bu sık görülür. imla.py bu paketin dosyası değil; burada yalnız imlanın BOZDUĞU
# yer geri alınır: düzeltme öncesi metinde aynı yerde küçük harf varsa küçüğe döner.
_TR_KUCUK = str.maketrans("ABCÇDEFGĞHIİJKLMNOÖPRSŞTUÜVYZQWX", "abcçdefgğhıijklmnoöprsştuüvyzqwx")


def _sira_sayisi_koru(once: str, sonra: str) -> str:
    try:
        def _geri(m):
            kucuk = m.group(1) + m.group(2).translate(_TR_KUCUK) + m.group(3)
            return kucuk if kucuk in once else m.group(0)
        return re.sub(r"(\d+\.\s+)([A-ZÇĞİÖŞÜ])(\w*)", _geri, sonra)
    except Exception:
        return sonra


# ---------------------------------------------------------------------------
# 19 Ara (denetim) — uygunluk denetimi sonucunu normalleştir
# ---------------------------------------------------------------------------
def _denetim_normallestir(denetim: dict, senaryo: str, baslik: str, kaynak_metin: str) -> dict:
    """
    (1) risk_alanlari / atif_uyarilari / sebep tiplerini düzeltir. t11_fuzz: model
        {"risk_alanlari": null} ya da [null] / [{...}] döndürünce ', '.join TypeError
        atıyordu; TypeError main()'in except listesinde yok → senaryo+TTS+montajdan
        SONRA koşu ölüyordu (yükleme yok).
    (2) Okunamayan yanıt: bridge parse edilemeyen yanıtta karar'ı 'SUPHELI', sebep'i ''
        bırakıyor (t5_kayit: yanıt '' ya da yarım JSON → video PRIVATE). Model gerçekten
        şüphe bildirseydi gerekçe yazardı. SUPHELI + boş sebep + atıf dışında risk alanı
        yok → 'DENETLENMEDI' (public kalır, kayıt dürüst). Gerçek SUPHELI/REDDED hâlâ gizler.
    (3) Atıf uyarıları konunun kaynak_metin'iyle süzülür: bridge atif_kapisi'nı BOŞ
        kaynakla çağırıyor; t5_kayit'ta 'Tao Te Ching 15. bölüm' kaynakta yazılı olduğu
        hâlde 'doğrulanmamış atıf' diye kayda/issue'ya geçiyordu. Kaynakta geçen atıf
        listeden düşer; liste boşalırsa 'atif-dogrulanamadi' riski de kalkar.
    Hata olursa girdi (tip düzeltmesi yapılmış hâliyle) döner — fail-soft.
    """
    def _liste(x):
        if not isinstance(x, (list, tuple)):
            return []
        return [str(e) for e in x if isinstance(e, (str, int, float)) and str(e).strip()]
    try:
        denetim = dict(denetim)
        denetim["karar"] = str(denetim.get("karar") or "DENETLENMEDI").strip().upper()
        denetim["sebep"] = str(denetim.get("sebep") or "").strip()
        denetim["risk_alanlari"] = _liste(denetim.get("risk_alanlari"))
        denetim["atif_uyarilari"] = _liste(denetim.get("atif_uyarilari"))
        if denetim["karar"] not in {"UYGUN", "SUPHELI", "REDDED", "DENETLENMEDI"}:
            # okunamayan karar (liste/sözlük/bilinmeyen sözcük) = denetim yapılamadı
            denetim["sebep"] = f"Denetim kararı okunamadı ({denetim['karar'][:40]})"
            denetim["karar"] = "DENETLENMEDI"
            denetim["risk_alanlari"] = denetim["risk_alanlari"] + ["denetim-yapilamadi"]
    except Exception:
        return {"karar": "DENETLENMEDI", "sebep": "Denetim sonucu okunamadı",
                "risk_alanlari": ["denetim-yapilamadi"], "atif_uyarilari": []}
    try:
        if denetim["atif_uyarilari"] and kaynak_metin.strip():
            import hook_predictor as _hp
            metin = "\n".join(x for x in (senaryo, baslik) if x)
            # Yalnız KAYNAKTA DOĞRULANAN atıf düşer (kaynaksız bulunup kaynakla bulunmayan);
            # tanınmayan biçimdeki uyarılar olduğu gibi kalır (temkinli taraf).
            hepsi = {a["ifade"] for a in _hp.atif_kapisi(metin, "")}
            kalan = {a["ifade"] for a in _hp.atif_kapisi(metin, kaynak_metin)}
            dogrulanan = hepsi - kalan
            denetim["atif_uyarilari"] = [u for u in denetim["atif_uyarilari"]
                                         if u.split(": ", 1)[-1] not in dogrulanan]
        if not denetim["atif_uyarilari"]:
            denetim["risk_alanlari"] = [r for r in denetim["risk_alanlari"] if r != "atif-dogrulanamadi"]
    except Exception as h:
        print(f"[yukleyici] atıf süzgeci atlandı ({str(h)[:80]})", flush=True)
    gercek_risk = [r for r in denetim["risk_alanlari"] if r != "atif-dogrulanamadi"]
    if denetim["karar"] == "SUPHELI" and not denetim["sebep"] and not gercek_risk:
        print("[yukleyici] uygunluk denetimi yanıtı okunamadı (SUPHELI, gerekçesiz) → DENETLENMEDI", flush=True)
        denetim["karar"] = "DENETLENMEDI"
        denetim["sebep"] = "Denetim yanıtı okunamadı (boş/yarım) — içerik riski DEĞİL, public kalır"
        denetim["risk_alanlari"] = denetim["risk_alanlari"] + ["denetim-yapilamadi"]
    return denetim


# ---------------------------------------------------------------------------
# 19 Ara — HOOK RET SAYACI (hook_ret.json) + karar
# ---------------------------------------------------------------------------
def _utc_simdi() -> datetime:
    return datetime.now(timezone.utc)


def _hook_retleri_oku() -> list:
    """hook_ret.json → ret kayıtları (eski → yeni). Yok/bozuk → boş liste."""
    try:
        ham = json.loads(HOOK_RET_DOSYASI.read_text(encoding="utf-8"))
        liste = ham.get("retler", []) if isinstance(ham, dict) else ham
        return [k for k in (liste or []) if isinstance(k, dict) and k.get("t")]
    except Exception:
        return []


def _bugunku_hook_ret_sayisi(simdi: datetime | None = None) -> int:
    gun = (simdi or _utc_simdi()).strftime("%Y-%m-%d")
    return sum(1 for k in _hook_retleri_oku() if str(k.get("t", ""))[:10] == gun)


def _hook_ret_yaz(kayit: dict) -> bool:
    """Ret kaydını ekler (atomik). False = yazılamadı → çağıran ret YAPMAZ."""
    try:
        liste = _hook_retleri_oku()
        liste.append(kayit)
        govde = {"aciklama": "yukleyici.py hook QC retleri — gunde en cok "
                             f"{HOOK_RET_GUNLUK_AZAMI} ret (UTC gunu); sonrasi private yukleme",
                 "retler": liste[-60:]}
        gecici = HOOK_RET_DOSYASI.with_suffix(".json.tmp")
        gecici.write_text(json.dumps(govde, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(gecici, HOOK_RET_DOSYASI)
        return True
    except Exception as h:
        print(f"[yukleyici] hook ret sayacı yazılamadı ({str(h)[:80]})", flush=True)
        return False


def hook_karari(hook_skor, istenen_gizlilik: str, bugunku_ret: int) -> str:
    """
    'devam'   → hook yeterli / ölçülemedi / zaten private isteniyor: normal akış
    'ret'     → eşik altı ve bugünkü ret hakkı var: YÜKLEME YOK, slot açık kalır
    'private' → eşik altı ama günlük ret hakkı doldu: eski davranış (PRIVATE yükle)
    Ölçülemeyen skor (None) 18 Tem kuralıyla override ETMEZ.
    """
    if hook_skor is None or hook_skor >= HOOK_ESIK:
        return "devam"
    if istenen_gizlilik == "private":
        return "devam"
    if bugunku_ret < HOOK_RET_GUNLUK_AZAMI:
        return "ret"
    return "private"


# ---------------------------------------------------------------------------
# 19 Ara — MÜZİK ATFI (CC lisansı şartı) + yardımcı Gemini çağrıları için düşük öncelik
# ---------------------------------------------------------------------------
def gorsel_atfi(mp4: Path | None) -> str:
    """20 Ara: montajcının yazdığı shorts_<damga>.atif.json → açıklama satırları.
    Dosya yoksa/bozuksa '' (fail-soft). Biçim: 📷 Görsel: <ad> — <yazar> (<lisans>, Wikimedia Commons)."""
    try:
        if mp4 is None:
            return ""
        yol = Path(mp4).with_suffix(".atif.json")
        if not yol.exists():
            return ""
        liste = json.loads(yol.read_text(encoding="utf-8"))
        satirlar = []
        for k in liste[:8]:
            ad = re.sub(r"^File:", "", str(k.get("title") or "")).rsplit(".", 1)[0].strip()
            yazar = re.sub(r"\s+", " ", str(k.get("yazar") or "")).strip() or "bilinmeyen yazar"
            lisans = str(k.get("lisans") or "").strip() or "lisans belirtilmemiş"
            if ad:
                satirlar.append(f"📷 Görsel: {ad} — {yazar} ({lisans}, Wikimedia Commons)")
        return "\n".join(satirlar)
    except Exception:
        return ""


def muzik_atfi(mp4: Path | None = None, pencere_sn: int = 1800) -> str:
    """
    muzik_gecmisi.json'daki SON kayıt bu videonun müziğiyse atıf satırı döndürür.
    Montajcı kaydı final MP4'ten hemen sonra yazar; kayıt zamanı MP4'ün yazılma
    zamanından `pencere_sn`den uzaksa (müziksiz video → son kayıt ESKİ videonun)
    atıf YAZILMAZ: yanlış parçaya atıf, atıfsızlıktan kötüdür. 'suno:' ile başlayan
    kimlik kendi kütüphanemizdir, atıf gerekmez. Her hata → '' (fail-soft).
    """
    try:
        ham = json.loads(MUZIK_GECMIS_DOSYASI.read_text(encoding="utf-8"))
        liste = ham.get("parcalar", []) if isinstance(ham, dict) else ham
        son = (liste or [None])[-1]
        if not isinstance(son, dict):
            return ""
        kimlik = str(son.get("id") or "")
        ad = re.sub(r"\s+", " ", str(son.get("ad") or "")).strip()
        sanatci = re.sub(r"\s+", " ", str(son.get("sanatci") or "")).strip()
        if not kimlik or kimlik.startswith("suno:") or not ad or not sanatci:
            return ""
        if mp4 is not None:
            t = datetime.fromisoformat(str(son.get("t") or ""))
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone.utc)
            if abs(t.timestamp() - mp4.stat().st_mtime) > pencere_sn:
                return ""
        satir = f"🎵 Müzik: “{ad}” — {sanatci}"
        url = str(son.get("url") or "").strip()
        lisans = str(son.get("lisans") or "").strip()
        if url.startswith("http"):
            satir += f" · {url}"
        if lisans.startswith("http"):
            satir += f" · Lisans: {lisans}"
        return satir.replace("<", "(").replace(">", ")")
    except Exception:
        return ""


@contextmanager
def _gemini_dusuk_oncelik():
    """
    Blok içindeki bridge.gemini_metin_uret çağrıları oncelik="dusuk" ile gider
    (yedek model = ayrı kota kovası). Sabit yorum gibi YARDIMCI çağrılar ana modelin
    günlük 20 isteklik kotasını senaryo/konu çağrılarının önünden yemesin diye.
    pinned_comment.py bu paketin dosyası olmadığından parametre burada sarılarak
    veriliyor; bridge eski sürümse (oncelik parametresi yok) sarmalayıcı devreye girmez.
    """
    asil = getattr(bridge, "gemini_metin_uret", None)
    sarildi = False
    try:
        import inspect
        if asil is not None and "oncelik" in inspect.signature(asil).parameters:
            def _sar(*a, **k):
                k.setdefault("oncelik", "dusuk")
                return asil(*a, **k)
            bridge.gemini_metin_uret = _sar
            sarildi = True
    except Exception:
        sarildi = False
    try:
        yield
    finally:
        if sarildi:
            bridge.gemini_metin_uret = asil


# ---------------------------------------------------------------------------
# Ana akış
# ---------------------------------------------------------------------------
def main() -> int:
    p = argparse.ArgumentParser(description="Gemini denetimli YouTube Shorts yükleyici")
    p.add_argument(
        "--gizlilik", choices=["private", "unlisted", "public"], default="private",
        help="Yayın gizliliği. Varsayılan: private (Studio'da inceleyip yayınla).",
    )
    p.add_argument(
        "--made-for-kids", choices=["yes", "no"], default="no",
        help="COPPA/Made for Kids beyanı. Varsayılan: no (haber içeriği).",
    )
    p.add_argument(
        "--kategori", choices=["news", "tech", "animals", "edu", "people"], default="people",
        help="YouTube kategori: news=25, tech=28, animals=15, edu=27, people=22. Varsayılan: people (Akasha spiritüel).",
    )
    args = p.parse_args()

    try:
        _adim(1, "En son MP4 ve eşleşen senaryo bulunuyor...")
        mp4, senaryo = en_son_video_ve_senaryo()
        boyut_mb = mp4.stat().st_size / (1024 * 1024)
        _alt(f"Video:    {mp4.name} ({boyut_mb:.2f} MB)")
        _alt(f"Senaryo:  {len(senaryo.split())} kelime")
        konu = _konu_oku()
        senaryo_meta = _senaryo_meta_oku()
        # Önceki koşudan kalmış bayraklar bu koşunun sonucunu yanlış göstermesin.
        for _bayrak in (YUKLEME_TAMAM_FLAG, HOOK_RET_FLAG):
            try:
                _bayrak.unlink(missing_ok=True)
            except Exception:
                pass

        # FAZ 7: Pre-publish hook QC (Gemini Vision)
        # 19 Ara: bu kontrol metadata + uygunluk denetiminden ÖNCEYE alındı. Eşik altı
        # video artık yüklenmiyor; reddedilecek video için başlık/açıklama/denetim
        # çağrısı harcamak boşa kotaydı (eski sıra: metadata → denetim → hook QC).
        # QC'ye başlık olarak haberci'nin başlığı verilir (final başlık da odur).
        _adim("1b", "Hook QC (ilk kare, Gemini Vision) — yüklemeden ÖNCE...")
        hook_skor, hook_sebep, hook_uyari, hook_model = None, "", None, ""
        try:
            import pre_publish_qc
            _qc_baslik = str(konu.get("baslik") or "") or _ilk_cumleler(senaryo, adet=1, azami=95)
            _qc_anahtar = str(konu.get("dusunur_adi") or "") or " ".join(konu.get("temalar") or [])
            hook_skor, hook_sebep = pre_publish_qc.hook_qc(mp4, _qc_baslik, _qc_anahtar)
            hook_sebep = str(hook_sebep or "")
            # 19 Ara (denetim): puanı hangi model verdi (kota bitince yedek model verir)
            if hook_skor is not None:
                hook_model = str(getattr(bridge, "SON_MODEL", "") or "")
            # Puan 0-10 dışıysa ölçülemedi say (override yok).
            if hook_skor is not None and not (isinstance(hook_skor, int) and 0 <= hook_skor <= 10):
                hook_sebep = f"geçersiz puan {hook_skor!r}: {hook_sebep}"
                hook_skor = None
            if hook_skor is None:
                # 18 Tem FIX: QC olculemedi (Gemini kota/503/parse hatasi) — eskiden
                # bu durumda skor=10 donup "mukemmel" sayilip hic filtrelenmiyordu.
                # Simdi: override YAPMA, mevcut gizlilik ayari (public) korunur.
                # Zayif hook riski var ama en azindan kalite kapisi YANLIS YONE calismiyor.
                _alt(f"Hook QC ölçülemedi ({hook_sebep[:80]}) — override yok, mevcut gizlilik korunuyor")
            else:
                _alt(f"Hook QC skor: {hook_skor}/10 — {hook_sebep[:80]}")
        except Exception as h:
            hook_skor = None
            _alt(f"Pre-publish QC atlandı: {str(h)[:100]}")

        _bugunku_ret = _bugunku_hook_ret_sayisi()
        _karar = hook_karari(hook_skor, args.gizlilik, _bugunku_ret)
        if _karar == "ret":
            _kayit = {
                "t": _utc_simdi().isoformat(timespec="seconds"),
                "skor": hook_skor, "sebep": hook_sebep[:200],
                "baslik": str(konu.get("baslik") or "")[:120],
                "kaynak_dosya": mp4.name,
            }
            if _hook_ret_yaz(_kayit):
                _mesaj = (f"Hook QC {hook_skor}/10 (eşik {HOOK_ESIK}) — video YÜKLENMEDİ, "
                          f"yuklemeler.json'a yazılmadı (slot açık). Bugünkü ret: "
                          f"{_bugunku_ret + 1}/{HOOK_RET_GUNLUK_AZAMI}.\n"
                          f"Konu: {_kayit['baslik'] or '—'}\nGerekçe: {hook_sebep[:300]}\n"
                          f"Dosya: {mp4.name}")
                try:
                    HOOK_RET_FLAG.write_text(_mesaj, encoding="utf-8")
                except Exception:
                    pass
                print(f"\n[yukleyici] ⛔ HOOK RET ({_bugunku_ret + 1}/{HOOK_RET_GUNLUK_AZAMI}): "
                      f"skor {hook_skor}/10 < {HOOK_ESIK} → yükleme YOK, slot açık kaldı; "
                      f"sonraki tetik yeni konuyla dener.", flush=True)
                return 0
            _karar = "private"    # sayaç yazılamadı → tavan garanti edilemez → eski davranış
        if _karar == "private":
            _alt(f"⚠️ Hook zayıf (skor {hook_skor}) → gizlilik PRIVATE'a override "
                 f"(bugünkü ret hakkı doldu: {_bugunku_ret}/{HOOK_RET_GUNLUK_AZAMI})")
            args.gizlilik = "private"
            hook_uyari = f"Pre-publish QC: hook skor {hook_skor}/10 — {hook_sebep}"

        _adim(2, "Başlık + açıklama + etiketler hazırlanıyor (başlık: haberci; havuz konusunda Gemini yok)...")
        veri = metadata_uret(senaryo, konu)
        _sabit = veri["title"] if veri.get("_baslik_kaynagi") == "haberci" else ""
        _alt(f"Title:    {veri['title']}  [kaynak: {veri.get('_baslik_kaynagi')}, "
             f"kalıp: {veri.get('_baslik_kalibi') or '-'}, yol: {veri.get('_metadata_yolu')}]")
        _alt(f"Tags:     {', '.join(veri['tags'])}")
        if veri.get("_atif_temizlendi"):
            _alt(f"Atıf kapısı açıklama/başlıktan çıkardı: {', '.join(veri['_atif_temizlendi'])[:160]}")

        _adim(3, "Metin paketi içerik denetimine gönderiliyor...")
        _onceki_aciklama = veri["description"]
        veri = metadatayi_denetlet(veri, senaryo)
        if _sabit and veri["title"] != _sabit:
            # denetim revizesi başlığı değiştirdiyse haberci'nin başlığına dön
            # (kalıp dağılımını konu_defteri yönetiyor; burada bozulmasın)
            veri["title"] = _sabit
        if veri["description"] != _onceki_aciklama:
            # denetim açıklamayı yeniden yazdıysa (tasarruf modu kapalıyken olur) atıf
            # kapısı yeniden uygulanır — revize metni de uydurma atıf getirebilir
            _kaynak = "\n".join(x for x in (str(konu.get("kaynak_metin") or ""), senaryo,
                                             str(konu.get("baslik") or "")) if x)
            _ek = _atif_suz(veri, _kaynak, senaryo, baslik_sabit=bool(_sabit))
            if _ek:
                veri["_atif_temizlendi"] = list(veri.get("_atif_temizlendi") or []) + _ek
                _alt(f"Atıf kapısı (denetim revizesi sonrası): {', '.join(_ek)[:140]}")

        # 🔴 16 Eyl — İMLA KAPISI (denetimden SONRA: denetim başlığı revize
        # edebiliyor, son söz imlanın olmalı). Emre: "alt yazılarda ve
        # açıklamalarda yazım ve imla kurallarına uyulsun." Ölçüm: son 10
        # başlığın 10'u küçük harfle başlıyordu, özel adlar küçüktü
        # ("mevlana ve mesnevinin…"). Kök sebep prompttaki "BÜYÜK HARF yok"
        # ifadesiydi — ALL CAPS yasağı kastediliyordu, model hepsini küçülttü.
        # Prompt düzeltildi ama prompt tek başına yetmez (14 Ağu dersi).
        try:
            import imla
            if not imla.SAGLIKLI:
                _alt(f"⚠️ imla kapısı KENDİ TESTİNDEN KALDI, devre dışı: {imla.OZ_TEST_HATALARI[:3]}")
            _onceki = veri["title"]
            _onceki_ack = veri["description"]
            veri["title"] = _sira_sayisi_koru(_onceki, imla.duzelt(veri["title"]))
            veri["description"] = _sira_sayisi_koru(_onceki_ack, imla.duzelt(veri["description"]))
            if veri["title"] != _onceki:
                _alt(f"✍️ imla düzeltti: {_onceki[:40]}… → {veri['title'][:40]}…")
        except Exception as _ih:
            _alt(f"imla kapısı atlandı: {str(_ih)[:70]}")

        _alt(f"Final title: {veri['title']}")

        _adim("3b", "Yayın uygunluk denetimi (telif/clickbait/olgusal/politika/marka)...")
        # Kaynak haberi denetime ver — olgusal denetim 'senaryo kaynağa sadık mı'
        # diye yapılsın, 'haber gerçek mi' diye Gemini'nin bilgisinden DEĞİL.
        kaynak_baslik = str(konu.get("baslik") or "")
        kaynak_url = str(konu.get("url") or "")     # 19 Ara: boş dize olabilir (doğrulanmamış adres yazılmaz)
        try:
            denetim = bridge.icerik_uygunluk_denetimi(
                senaryo=senaryo,
                baslik=veri["title"],
                aciklama=veri["description"],
                etiketler=veri["tags"],
                kaynak_baslik=kaynak_baslik,
                kaynak_url=kaynak_url,
            )
        except Exception as _dh:  # 11 Tem: kota(429)≠içerik riski. Denetim ÇALIŞAMADIYSA
            # videoyu GİZLEME — kendi kontrollü spiritüel prompt'umuz + diğer 3 kanal
            # zaten denetimsiz public yayınlıyor. GERÇEK risk (denetim çalışıp SUPHELI
            # derse) hâlâ PRIVATE'a gider. Bu, Akasha'nın %50 gizli-kalma kökünü çözer.
            # 19 Ara — DÜRÜST KAYIT: karar adı "DENETIM_YOK" yerine bridge/seslendirici ile
            # aynı sözcük: "DENETLENMEDI". Davranış aynı (public kalır); değişen kayıt.
            print(f"[yukleyici] Uygunluk denetimi yapılamadı ({str(_dh)[:90]}) → DENETLENMEDI (public kalır, bayrak atılır)", flush=True)
            denetim = {"karar": "DENETLENMEDI", "sebep": "Denetim yapılamadı (Gemini kota/hata) — içerik riski DEĞİL, public kalır", "risk_alanlari": ["denetim-yapilamadi"]}
        if not isinstance(denetim, dict) or not denetim.get("karar"):
            denetim = {"karar": "DENETLENMEDI", "sebep": "Denetim sonucu okunamadı", "risk_alanlari": ["denetim-yapilamadi"]}
        denetim = _denetim_normallestir(denetim, senaryo, veri.get("title", ""),
                                        str(konu.get("kaynak_metin") or ""))
        if denetim.get("denetlendi") is False and denetim["karar"] == "UYGUN":
            # denetim işlevi "atlandı ama UYGUN" derse (tasarruf kısayolu) kayda UYGUN yazılmaz
            denetim["karar"] = "DENETLENMEDI"
        _alt(f"Karar: {denetim['karar']} — {denetim['sebep']}")
        if denetim.get("risk_alanlari"):
            _alt(f"Risk: {', '.join(denetim['risk_alanlari'])}")
        if denetim.get("atif_uyarilari"):
            _alt(f"Atıf uyarıları (doğrulanmadı): {'; '.join(denetim['atif_uyarilari'])[:200]}")

        denetim_notu = None
        if denetim["karar"] in {"SUPHELI", "REDDED"}:
            denetim_notu = f"{denetim['karar']}: {denetim['sebep']} (risk: {','.join(denetim.get('risk_alanlari', []))})"
            if args.gizlilik != "private":
                _alt(f"⚠️ Şüpheli içerik → gizlilik PRIVATE'a override edildi (orijinal istek: {args.gizlilik})")
                args.gizlilik = "private"
            DENETIM_UYARI_FLAG.write_text(denetim_notu, encoding="utf-8")
        if hook_uyari:
            # 19 Ara: gizliye çevirme gerekçesi artık kayda da geçiyor (eskiden
            # denetim_notu boş kalıyordu; "neden private?" sorusu yanıtsızdı).
            denetim_notu = f"{denetim_notu} | {hook_uyari}" if denetim_notu else hook_uyari
            DENETIM_UYARI_FLAG.write_text(denetim_notu, encoding="utf-8")

        # FAZ 5: Affiliate link açıklama zenginleştirici (env'de tag yoksa no-op)
        try:
            from affiliate_link import aciklama_zenginleştir
            zenginlestirilmis = aciklama_zenginleştir(
                veri["description"], veri["title"], veri.get("tags", [])
            )
            if zenginlestirilmis != veri["description"]:
                _alt("Açıklama affiliate link ile zenginleştirildi")
                veri["description"] = zenginlestirilmis
        except Exception as h:
            _alt(f"Affiliate zenginleştirme atlandı: {h}")

        # 19 Ara: MÜZİK ATFI — Jamendo parçaları CC lisanslı (ad + sanatçı + bağlantı +
        # lisans şart). Montajcı son parçayı muzik_gecmisi.json'a yazıyor; açıklamanın
        # EN SONUNA eklenir ki ilk satırlar izleyiciye kalsın.
        # 20 Ara (son doğrulama): GÖRSEL ATFI — montajcı atıf isteyen Wikimedia
        # görsellerini shorts_<damga>.atif.json'a yazar (CC BY: başlık + yazar + lisans).
        gorsel_atif = gorsel_atfi(mp4)
        if gorsel_atif and gorsel_atif not in veri["description"] \
                and len(veri["description"]) + len(gorsel_atif) < 4800:
            veri["description"] = veri["description"].rstrip() + "\n\n" + gorsel_atif
            _alt(f"Görsel atfı eklendi: {gorsel_atif[:90]}")
        muzik = muzik_atfi(mp4)
        if muzik and muzik not in veri["description"] and len(veri["description"]) + len(muzik) < 4900:
            veri["description"] = veri["description"].rstrip() + "\n\n" + muzik
            _alt(f"Müzik atfı eklendi: {muzik[:90]}")

        _adim(4, "OAuth: kimlik doğrulama / token yenileme...")
        youtube = youtube_istemcisi()
        _alt("YouTube istemcisi hazır ✓")

        kategori_id = {
            "news": YOUTUBE_KATEGORI_NEWS,
            "tech": YOUTUBE_KATEGORI_TECH,
            "animals": YOUTUBE_KATEGORI_ANIMALS,
            "edu": YOUTUBE_KATEGORI_EDU,
            "people": YOUTUBE_KATEGORI_PEOPLE,
        }[args.kategori]
        _adim(
            5,
            f"YouTube'a yükleniyor — gizlilik={args.gizlilik}, "
            f"made_for_kids={args.made_for_kids}, kategori={args.kategori}({kategori_id})...",
        )
        video_id = videoyu_yukle(
            youtube,
            mp4,
            veri,
            gizlilik=args.gizlilik,
            cocuk_icerikli=(args.made_for_kids == "yes"),
            kategori_id=kategori_id,
        )

        watch_url = f"https://youtu.be/{video_id}"
        studio_url = f"https://studio.youtube.com/video/{video_id}/edit"
        _adim(6, "Yükleme tamamlandı ✓")
        _alt(f"Video ID:    {video_id}")
        _alt(f"Watch:       {watch_url}")
        _alt(f"Studio:      {studio_url}")
        try:
            YUKLEME_TAMAM_FLAG.write_text(video_id, encoding="utf-8")
        except Exception:
            pass

        # 19 Ara: "FAZ 4: A/B title test" çağrısı KALDIRILDI. Ölçüm: ab_title_test.py:25
        # Türkçe kanala İNGİLİZCE B başlığı ürettiriyordu ("3 Things Your Forgotten
        # Dreams Mean 🧠"), başlığı değiştiren kod yoktu (yalnız ab_title_test.json'a
        # kayıt; o dosya da commit edilmiyordu) — video başına 1 Gemini çağrısı boşa.

        # FAZ 4: Creator pinned comment (engagement bomba)
        try:
            import pinned_comment
            with _gemini_dusuk_oncelik():      # 19 Ara: yardımcı çağrı yedek modelden
                pinned_comment.creator_comment_at(youtube, video_id, veri["title"], senaryo[:300])
        except Exception as pc_h:
            _alt(f"Creator comment atlandı: {pc_h}")

        # 19 Ara — DÜRÜST KAYIT: karar ne ise o yazılır ("DENETLENMEDI" dahil); yanına
        # senaryo yan dosyasının alanları (hangi model, kaç çağrı, hangi kapı tutmadı,
        # metin denetimi yapıldı mı, yedek sese düşüldü mü, süre), doğrulanmamış atıflar,
        # hook skoru ve başlığın nereden geldiği eklenir. Yeni alanların hepsi
        # isteğe bağlı; eski okuyucular (slot_kapisi, qc_video, konu_defteri) etkilenmez.
        kayit = {
            "zaman": datetime.now().isoformat(timespec="seconds"),
            "video_id": video_id,
            "title": veri["title"],
            "tags": veri["tags"],
            "gizlilik": args.gizlilik,
            "made_for_kids": args.made_for_kids,
            "kategori": args.kategori,
            "kaynak_dosya": mp4.name,
            "boyut_mb": round(boyut_mb, 2),
            "watch_url": watch_url,
            "studio_url": studio_url,
            "denetim_notu": denetim_notu,
            "denetim_karari": denetim["karar"],
        }
        try:
            kayit["hook_skor"] = hook_skor
            kayit["baslik_kaynagi"] = veri.get("_baslik_kaynagi")
            # 19 Ara (denetim): kalıp YAYINLANAN başlıktan (imla/denetim sonrası) yeniden
            # hesaplanır; haberci'nin istediği kalıp ayrı alanda.
            kayit["baslik_kalibi"] = _baslik_kalibi({}, veri["title"]) or veri.get("_baslik_kalibi")
            if veri.get("_istenen_kalip"):
                kayit["istenen_kalip"] = veri["_istenen_kalip"]
            if hook_model:
                kayit["hook_model"] = hook_model
            kayit["metadata_yolu"] = veri.get("_metadata_yolu")
            kayit["aciklama_ilk_satir"] = veri["description"].split("\n")[0][:200]
            if denetim.get("atif_uyarilari"):
                kayit["atif_uyarilari"] = list(denetim["atif_uyarilari"])[:8]
            if veri.get("_atif_temizlendi"):
                kayit["metadata_atif_temizlendi"] = list(veri["_atif_temizlendi"])[:8]
            _sm = {k: senaryo_meta[k] for k in _META_ALANLARI if k in senaryo_meta}
            if _sm:
                kayit["senaryo"] = _sm
            if muzik:
                kayit["muzik_atfi"] = muzik[:300]
        except Exception as _kh:
            _alt(f"ek kayıt alanları atlandı: {str(_kh)[:80]}")
        yukleme_loguna_yaz(kayit)
        _alt(f"Log: {YUKLEME_LOGU.name} güncellendi")

        if args.gizlilik == "private":
            print(
                "\n[yukleyici] HATIRLATMA: Video PRIVATE olarak yüklendi. "
                "YouTube Studio'da incele, hazırsa yayına al."
            )

        # Başarı bildirimi: public/unlisted yayında flag yaz.
        # 19 Ara: eskiden yalnız karar=="UYGUN" iken yazılıyordu ve workflow'daki issue
        # gövdesi sabit "Denetim: UYGUN ✓" diyordu. Artık denetimi YAPILAMAMIŞ public
        # video da bildirilir ve satır gerçeği söyler (denetim_satiri).
        if denetim["karar"] in {"UYGUN", "DENETLENMEDI"} and args.gizlilik in {"public", "unlisted"}:
            if denetim["karar"] == "UYGUN":
                _satir = "UYGUN ✓ (telif/clickbait/olgusal/politika/marka — Gemini denetimi yapıldı)"
            else:
                _satir = "DENETLENMEDİ ⚠️ (uygunluk denetimi çalışamadı; video denetimsiz yayında)"
            _md = senaryo_meta.get("metin_denetimi")
            if _md:
                _satir += f" · senaryo metin denetimi: {_md}"
            if senaryo_meta.get("model"):
                _satir += f" · senaryo modeli: {senaryo_meta['model']}"
            if senaryo_meta.get("ses_yedege_dustu"):
                _satir += " · SES YEDEĞE DÜŞTÜ"
            if denetim.get("atif_uyarilari"):
                _satir += f" · doğrulanmamış atıf: {'; '.join(denetim['atif_uyarilari'])[:160]}"
            BASARI_BILDIRIM_FLAG.write_text(
                json.dumps({
                    "video_id": video_id,
                    "title": veri["title"],
                    "aciklama": veri["description"],
                    "watch_url": watch_url,
                    "studio_url": studio_url,
                    "gizlilik": args.gizlilik,
                    "tag_sayisi": len(veri["tags"]),
                    "aciklama_uzunluk": len(veri["description"]),
                    "denetim_karari": denetim["karar"],
                    "denetim_satiri": _satir,
                    "hook_skor": hook_skor,
                }, ensure_ascii=False),
                encoding="utf-8",
            )
        return 0

    except FileNotFoundError as hata:
        print(f"[yukleyici] Eksik dosya: {hata}", file=sys.stderr)
        return 2
    except HttpError as hata:
        # 4 Tem: YouTube API kota teşhisi — 4 kanal AYNI upload projesini paylaşıyor
        # (client 454632028099). Günlük birim dolarsa sebep anında görünsün.
        if "quotaExceeded" in str(hata) or "uploadLimitExceeded" in str(hata):
            print("[yukleyici] 🔴 YOUTUBE API KOTASI DOLDU (paylaşımlı proje 454632028099) — "
                  "video yarınki kota resetinde yedek_tetik ile kurtarılır. "
                  "Kalıcı çözüm: kanala ayrı OAuth projesi.", flush=True)
        print(f"[yukleyici] YouTube API hatası: {hata}", file=sys.stderr)
        return 3
    except RuntimeError as hata:
        print(f"[yukleyici] Çalışma hatası: {hata}", file=sys.stderr)
        return 4
    except OSError as hata:
        print(f"[yukleyici] Sistem/IO hatası: {hata}", file=sys.stderr)
        return 5




def _gunluk_tavan_kontrolu(tavan: int = 4) -> None:
    """Slot kararı ortak `slot_kapisi` modülünden gelir (tek kaynak).
    Workflow zaten ilk adımda aynı kapıyı çalıştırıyor; bu ikinci kapı,
    elle tetik / kod hatası gibi yollardan gelen fazla basımı da keser."""
    import sys as _sys
    from hedef_saatler import HEDEF_SAATLER
    from slot_kapisi import slot_karari
    acik, mesaj = slot_karari(HEDEF_SAATLER)
    print(mesaj, flush=True)
    if not acik:
        _sys.exit(0)


if __name__ == "__main__":
    _gunluk_tavan_kontrolu()
    sys.exit(main())