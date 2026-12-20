"""
haberci.py — YouTube Shorts için Akasha (spiritüel/Jung) Konu Çekici

Son 24-48 saatin en popüler spiritüel/farkındalık gündemini getirir.

Kaynaklar (hepsi RESMİ API, scraping yok, ban riski sıfır):
    1) Reddit r/Jung, r/spirituality, r/awakened, r/sufism, r/taoism, r/ACIM → "ups" metriği ile popülerlik

# 19 Ara: konu sırası artık manuel kuyruk → konu_havuzu.json (elle derlenmiş, kaynağı
# bilinen konular; Gemini çağrısı yok) → Gemini (tek çağrı) → evergreen. Tekrar koruması
# konu_defteri.py (düşünür+tema+kalıp, Türkçe-güvenli), kaynak doğrulaması olgu_kaynak.py.
# haberler.json öğesine eklenen alanlar: dusunur, dusunur_adi, gelenek, temalar,
# baslik_kalibi, kaynak_metin, atif, atif_kurali, url_dogrulandi, anahtar.

Çıktı: JSON dosyası ve konsol özeti
    {
      "uretim_zamani": "...",
      "haberler": [
        {"baslik": "...", "url": "...", "kaynak": "HN", "skor": 1234, "yas_saat": 8.2},
        ...
      ]
    }
"""

import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import requests


# NİŞ: SPİRİTÜEL/JUNG/TASAVVUF FARKINDALIK (Akasha — Türkçe çıktı)
# Kaynaklar: Jung/spiritüellik/uyanış/sufizm/taoizm/Mucizeler Kursu odaklı,
# telif riski sıfır subreddit'ler.
REDDIT_URLS = [
    "https://www.reddit.com/r/Jung/top.json?t=day&limit=25",
    "https://www.reddit.com/r/spirituality/top.json?t=day&limit=25",
    "https://www.reddit.com/r/awakened/top.json?t=day&limit=25",
    "https://www.reddit.com/r/sufism/top.json?t=day&limit=25",
    "https://www.reddit.com/r/taoism/top.json?t=day&limit=25",
    "https://www.reddit.com/r/ACIM/top.json?t=week&limit=25",
]
KULLANICI_AJANI = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15"

# Eski HN/r/technology sabitleri (geçici — referans/import kırılmasın diye)
HN_TOP_URL = ""
HN_ITEM_URL = ""
HN_TARANACAK_ADET = 0
REDDIT_URL = REDDIT_URLS[0]

ZAMAN_PENCERESI_SAAT = 48  # niş içerikte gün gün taze değil, "viral son 2 gün"
ISTEK_ZAMAN_ASIMI = 10
ISTEKLER_ARASI_GECIKME = 0.05

CIKTI_DOSYASI = Path(__file__).parent / "haberler.json"
GECMIS_DOSYASI = Path(__file__).parent / "haber_gecmisi.json"
GECMIS_AZAMI_KAYIT = 1000  # eski kayıtlar bu sayının üzerine çıkınca budanır

# ── 19 Ara: KONU DEFTERİ + KONU HAVUZU + OLGU KAYNAĞI ───────────────────────
# Ölçüm (1-18 Ara, 72 koşu + yuklemeler.json son 150 başlık):
#   - başlıkların %49'u aynı temanın tekrarı, %77'si "X'e göre ...", soru işaretli 0
#   - URL geçmişi doymuştu (874 adres): 36/72 koşuda "2. tur = geçmiş bypass" çalıştı,
#     yani tekrar koruması fiilen kapalıydı ve konu başına 2-4 Gemini çağrısı gidiyordu
#   - eski başlık süzgeci r"[a-z]{3,}" ile Türkçe harfte kelimeyi bölüyordu
#     ("çamurlu" → "amurlu"); adlandırılmış 10 gerçek tekrar çiftinin 5'ini kaçırdı
# Yeni sıra: manuel kuyruk → konu_havuzu.json (0 Gemini) → Gemini (TEK çağrı) →
#            havuz (gevşek pencere) → evergreen. Üç modül de yüklenemezse eski akış çalışır.
YUKLEMELER_DOSYASI = Path(__file__).parent / "yuklemeler.json"
HAVUZ_DOSYASI = Path(__file__).parent / "konu_havuzu.json"
VIRAL_PATTERNS_DOSYASI = Path(__file__).parent / "viral_patterns.json"
OGRENME_AZAMI_YAS_GUN = 14   # bundan eski öğrenme çıktısı prompt'a/puanlamaya GİRMEZ
GEMINI_ADAY_ADET = 6         # tek çağrıda istenen aday (eski: 15 aday × en çok 4 çağrı)
GEMINI_CAGRI_SAYISI = 0      # bu koşuda konu için yapılan Gemini çağrısı (logda raporlanır)

try:
    import konu_defteri as _kd
except Exception as _h:  # fail-soft: modül yoksa/bozuksa eski süzgeçle devam
    _kd = None
    print(f"[haberci] konu_defteri yüklenemedi → eski süzgeçle devam: {str(_h)[:100]}")
try:
    import olgu_kaynak as _ok
except Exception as _h:
    _ok = None
    print(f"[haberci] olgu_kaynak yüklenemedi → kaynak doğrulaması atlanır: {str(_h)[:100]}")


def _simdi_utc() -> datetime:
    return datetime.now(timezone.utc)


def _yas_saat(unix_zaman: int) -> float:
    fark = _simdi_utc() - datetime.fromtimestamp(unix_zaman, tz=timezone.utc)
    return fark.total_seconds() / 3600


def hackernews_haberleri() -> list[dict]:
    """KAPATILDI — nişten çıkarıldı. Geri uyumluluk için boş döner."""
    return []


def _praw_clienti():
    """Reddit OAuth client (PRAW). Eğer credentials yoksa None döner ve
    anonim JSON fallback'e geçer."""
    import os
    cid = os.environ.get("REDDIT_CLIENT_ID")
    csec = os.environ.get("REDDIT_CLIENT_SECRET")
    if not (cid and csec):
        return None
    try:
        import praw
    except ImportError:
        print("[haberci] praw yok — anonim fallback")
        return None
    try:
        r = praw.Reddit(
            client_id=cid,
            client_secret=csec,
            user_agent="Akasha/1.0 by /u/akasha_bot",
            read_only=True,
        )
        # Test
        _ = r.subreddit("test").display_name
        return r
    except Exception as h:
        print(f"[haberci] PRAW client başarısız: {h}")
        return None


def _reddit_praw_fetch(reddit, sub_name: str) -> list[dict]:
    """PRAW ile bir subreddit'in günlük top postlarını çek."""
    out = []
    try:
        for post in reddit.subreddit(sub_name).top(time_filter="day", limit=25):
            if post.stickied or post.over_18: continue
            url = post.url or ""
            if not (url and post.title and post.created_utc): continue
            yas = _yas_saat(int(post.created_utc))
            if yas > ZAMAN_PENCERESI_SAAT: continue
            out.append({
                "baslik": post.title,
                "url": url,
                "kaynak": f"r/{sub_name}",
                "skor": int(post.ups or 0),
                "yas_saat": round(yas, 1),
                "yorum_sayisi": int(post.num_comments or 0),
            })
    except Exception as h:
        print(f"[haberci] PRAW r/{sub_name}: {h}")
    return out


def reddit_haberleri() -> list[dict]:
    """4 viral subreddit'ten son 48 saatin top postları (psikoloji/zihin/ilginç).

    Önce PRAW (OAuth) dener — GitHub Actions IP'lerinden 403 alma riskini
    sıfırlar. Credentials yoksa anonim JSON fallback'e döner."""
    reddit = _praw_clienti()
    if reddit is not None:
        print("[haberci] Reddit PRAW (OAuth) modunda")
        haberler = []
        for url in REDDIT_URLS:
            sub = url.split("/r/")[1].split("/")[0]
            haberler.extend(_reddit_praw_fetch(reddit, sub))
            time.sleep(0.5)
        return haberler

    # Anonim JSON fallback
    haberler: list[dict] = []
    for url in REDDIT_URLS:
        sub = url.split("/r/")[1].split("/")[0]
        try:
            yanit = requests.get(
                url,
                timeout=ISTEK_ZAMAN_ASIMI,
                headers={"User-Agent": KULLANICI_AJANI},
            )
            yanit.raise_for_status()
            gonderiler = yanit.json().get("data", {}).get("children", [])
        except requests.RequestException as hata:
            print(f"[haberci] r/{sub} alınamadı: {hata}")
            continue

        for g in gonderiler:
            veri = g.get("data", {})
            if veri.get("stickied") or veri.get("over_18"):
                continue
            url_h = veri.get("url_overridden_by_dest") or veri.get("url")
            baslik = veri.get("title")
            olusturma = veri.get("created_utc")
            if not (url_h and baslik and olusturma):
                continue
            yas = _yas_saat(int(olusturma))
            if yas > ZAMAN_PENCERESI_SAAT:
                continue
            haberler.append(
                {
                    "baslik": baslik,
                    "url": url_h,
                    "kaynak": f"r/{sub}",
                    "skor": int(veri.get("ups", 0)),
                    "yas_saat": round(yas, 1),
                    "yorum_sayisi": int(veri.get("num_comments", 0)),
                }
            )
        time.sleep(ISTEKLER_ARASI_GECIKME * 5)  # subreddit'ler arası nezaket

    return haberler


def _tekrarlari_ele(haberler: Iterable[dict]) -> list[dict]:
    gorulen: dict[str, dict] = {}
    for h in haberler:
        anahtar = h["url"].split("?")[0].rstrip("/")
        if anahtar not in gorulen or h["skor"] > gorulen[anahtar]["skor"]:
            gorulen[anahtar] = h
    return list(gorulen.values())


def _normalize_url(url: str) -> str:
    return url.split("?")[0].rstrip("/").lower()


def gunun_trend_seedleri() -> list[str]:
    """
    Google Trends (pytrends) — günün US trending searches'inden seed çek.
    Gemini fallback'e "şu konular şu an viral" ipucu olarak verilir.
    Fail-safe: pytrends hata verirse boş döner, ana akış bozulmaz.

    # 19 Ara: KAPATILDI. Ölçüm: 1-18 Ara 72 koşunun 72'sinde 404 (Google bu ucu
    # kapattı); her koşuda ölü bir ağ çağrısıydı. ABD arama trendi zaten Türkçe
    # tasavvuf/felsefe nişiyle ilgisizdi. İmza korunur, ağ çağrısı yapılmaz.
    """
    return []


GEMINI_KONU_SISTEM = """Viral YouTube Shorts KONULARI üret — Türkçe spiritüel / mistik motivasyon
kanalı **Aydınlanmanın Doruk Noktası** (@akashainme) için. ÇIKTI: yalnızca istenen sayıda
nesneden oluşan JSON DİZİ.

Her konu = derin, içe dönük, kişisel bir farkındalık anı.
İzleyici "vay bu beni anlatıyor" hissi yaşamalı.

═══ KAYNAK HAVUZLARI (kullanılabilir konular) ═══
1) **Tasavvuf** — Mevlânâ (Mesnevî kıssaları), Yunus Emre, Gazâlî, İbn Arabî,
   Hacı Bektâş-ı Velî, Niyâzî-i Mısrî, Attâr
2) **Doğu bilgeliği** — Lao Tzu (Tao Te Ching), Chuang Tzu, Buda (Dhammapada, sutta
   benzetmeleri), Zen öyküleri, Bhagavad Gita, Konfüçyüs
3) **Stoacılık ve Batı felsefesi** — Marcus Aurelius, Epiktetos, Seneca, Sokrates,
   Platon, Pascal, Kierkegaard, Schopenhauer, Nietzsche, Camus
4) **Carl Jung** — gölge, persona, yansıtma, bireyleşme, eşzamanlılık, arketipler
5) **Psikoloji** — YALNIZ iyi bilinen, adı konmuş, kaynağı gösterilebilir kavramlar
   (ör. Zeigarnik etkisi, bilişsel çelişki, öğrenilmiş çaresizlik, spot ışığı etkisi)
6) **Mucizeler Kursu (A Course in Miracles)** — affedicilik, ego, iç huzur
7) **Edebiyat** — Dostoyevski, Tolstoy, Rilke, Halil Cibran, Hesse
8) **Çakralar** — yoga geleneğinin SİMGESEL dili olarak (sağlık ya da bilim iddiası yok)

═══ VALUE-EQUATION (her başlık 2-3 kol vurmalı) ═══
  • DERİN RÜYA → izleyici kendini görsün ("sen", "senin")
  • MERAK/PAYOFF → net içsel kazanım ("gerçek sebep", "fark eder") — tutulamayacak vaat YOK
  • SOMUTLUK → gündelik, tanıdık bir an (gece akla gelen iş, gönderilmeyen mesaj)
  • DÜŞÜK ÇABA → tek cümlede anlaşılır

═══ BAŞLIK KALIPLARI (19 Ara: son 150 başlığın %77'si "X'e göre ..." idi — izleyici
aynı cümleyi 115 kez gördü. Artık kalıbı KULLANICI MESAJI söyler; ona uy) ═══
  soru      → "Yarım bıraktığın işler gece neden aklına geliyor?"
  olunca    → "Sana çarpan kayığın boş olduğunu görünce öfken nereye gider?"
  seslenme  → "İlk ok hayattan gelir, ikincisini sen atarsın"
  kissa     → "Karanlıktaki fil öyküsü: herkes haklıydı, kimse bilmiyordu"
  sonda     → "Ömür kısa değil, biz onu boşa harcıyoruz (Seneca)"
  liste     → "Tolstoy'un üç sorusu: en önemli zaman, en önemli insan, en önemli iş"
              (YALNIZ kaynakta gerçekten sayılan maddeler için)
  gore      → "Epiktetos'a göre huzurun ilk adımı: elinde olanla olmayanı ayırmak"
              (yalnız kullanıcı mesajındaki plan izin verirse; 19 Ara denetim: kanalın
              en çok izlenen kalıbı, hedef payı %35-45 — plan bunu kendisi ayarlar)
Başlık "-dır/-dir" ile biten bir TANIM cümlesi olmasın ("Sabır ... güçtür" gibi).

═══ ZORUNLU KURAL — KAYNAK DOĞRULUĞU (19 Ara) ═══
Eski "her gün Ders X / Bölüm X serisi" kuralı KALDIRILDI: seri kaydı hiçbir yerde
tutulmuyordu, model numarayı uyduruyordu ("Mucizeler Kursu 56. Ders" 8 günde 5 videoda
5 farklı mesajla çıktı).
  → Başlıkta ve alanlarda ders numarası, bölüm numarası, ayet numarası, YIL, "700 yıl
    önce" gibi süre YAZMA. Fikri numarasız anlat.
  → Bir düşünüre, o düşünürün GERÇEKTEN söylediği/yazdığı bilinen bir fikri bağla.
    Emin değilsen o konuyu üretme.
  → "Bilim kanıtladı", "kuantum", "%90'ı bilmiyor", "hayatın değişecek" gibi
    kanıtlanamayan ya da tutulamayacak iddia YOK.

⚖️ DENGE KURALI (ÇOK ÖNEMLİ — Emre geri bildirimi): Jung havuzdaki kaynaklardan SADECE
BİRİ; izleyici Jung'a boğuldu. 3 konunun EN FAZLA 1'i Jung olsun (çoğu gün HİÇ Jung olmasın).
Çoğunluğu DİĞER kaynaklardan seç: Tasavvuf/Mevlana/Yunus, Tao, ACIM, çakra/enerji/frekans,
meditasyon/nefes, kadim bilgelik, Stoa, sezgi, rüyalar, şükür/niyet. Her gün farklı kaynak karışımı.
(19 Ara: hangi kaynakların kullanılacağını artık kullanıcı mesajı söyler — kod, en uzun
süredir işlenmeyenleri seçer. O listeye uy.)

═══ TON ═══
- Sakin, mistik, bilge — bağırmayan
- Edebi: Yunus Emre, Mevlana alıntıları yerinde
- Felsefi DERİNLİK — yüzeysel motivasyon DEĞİL
- "Sen" hitabı (3. tekil değil)

═══ YASAK ═══
  ❌ "Did you know" / "Biliyor muydun" başlangıçları
  ❌ Yüzeysel klişe ("hayat bir yolculuktur")
  ❌ Pop-bilim ("beynimizin %10'unu kullanırız")
  ❌ Reklamcı dilbilim ("Şimdi sana harika bir sır vereceğim")
  ❌ Hayvan/uzay/teknoloji (diğer kanallar — bu spiritüel)

Her nesne:
- "baslik": Türkçe başlık, en çok 75 karakter, istenen kalıpta
- "kalip": kullandığın kalıbın adı (soru | olunca | seslenme | kissa | sonda | liste | gore)
- "dusunur": fikrin ait olduğu düşünür/eser adı
- "url": o düşünürün ya da kavramın Türkçe Vikipedi adresi; emin değilsen "" bırak
  (uydurma adres yazma — adresler yayından önce Vikipedi'den yoklanıyor)

ANTI-DUPLICATE: YASAK BAŞLIKLAR ve BUGÜN İŞLENEN TEMALAR listesindeki konuları üretme.
"""


# 🔮 SEDA MODU konu prompt'u — oracle/etkileşim/farkındalık (@sedademirdogenn tarzı).
GEMINI_KONU_SISTEM_SEDA = """Türkçe spiritüel/farkındalık + ORACLE tarzı kısa video
KONULARI üret — kanal **Aydınlanmanın Doruk Noktası** (@akashainme), günde 1 EK
etkileşimli paylaşım için. ÇIKTI: yalnızca 3 nesneli JSON DİZİ.

Her konu = izleyiciyle DOĞRUDAN konuşan, "bu bana mı?" dedirten, yoruma çeken bir an.
Tema havuzu: sezgi, bilinçaltı, enerji alanı, sinkronisite (anlamlı tesadüf),
kehanet/gelecek hissi, gölge, özsevgi, ilişkiler, dijital/enerji detoks, frekans.

Stil — ETKİLEŞİMLİ/ORACLE:
- "Bu videoyu tesadüfen görmüyorsun" tipi kader-kancası
- "İçinden bir sayı/renk/kelime geçir" tipi katılım
- "Hangisini seçtin?" / "Sezgilerine güvenir misin?" tipi seçim
- "Bilinçaltın bugün ne fısıldıyor?" tipi içe dönüş

Her nesne: {"baslik": "<çarpıcı etkileşim/oracle başlığı, Türkçe, emoji opsiyonel>",
"url": "https://tr.wikipedia.org/wiki/<ilgili kavram>", "ozet": "<1 cümle>"}.
Klişe YOK, uydurma YOK. ANTI-DUPLICATE: BLOCKED başlıkları üretme.
"""

import os as _os_haberci
AKTIF_KONU_PROMPT = (GEMINI_KONU_SISTEM_SEDA
                     if _os_haberci.environ.get("MOD_SEDA") else GEMINI_KONU_SISTEM)


def _basit_baslik_kelimeleri(b: str) -> set[str]:
    """Başlığın anlamlı kelimelerini set olarak döner (stopword'leri at).

    # 19 Ara: Türkçe-güvenli. Eski sürüm r"[a-z]{3,}" kullanıyordu; ç/ğ/ı/ö/ş/ü
    # kelimeyi bölüyordu ("çamurlu"→"amurlu", "gölge"→"lge"), aynı konu iki ayrı
    # yazımla süzgeçten geçiyordu. Artık konu_defteri'nin kökleri (4 harf, ek/kesme
    # atılmış) kullanılır; modül yoksa aynı mantığın sade hali."""
    if _kd is not None:
        try:
            return set(_kd.kokler(b))
        except Exception:
            pass
    import re as _re
    ATIL = {
        "a","an","the","is","are","was","were","of","in","on","at","to","for",
        "and","or","but","with","as","by","be","has","have","had","do","does",
        "did","this","that","these","those","it","its","i","you","we","they",
        "their","what","why","how","when","known","called","group","fact",
        "göre", "için", "gibi", "ile", "ama", "bir", "çok", "daha", "nasıl", "neden",
        "olan", "olur", "değil", "her", "kadar", "sonra", "önce",
    }
    s = b.replace("İ", "i").replace("I", "ı").lower()
    s = _re.sub(r"['’][a-zçğıöşü]+", " ", s)
    kelimeler = _re.findall(r"[a-zçğıöşü]{3,}", s)
    return {k[:4] for k in kelimeler if k not in ATIL}


def _baslik_benzer_mi(yeni: str, eski_setleri: list[set[str]], esik: float = 0.4) -> bool:
    """Yeni başlık eski setlerden biriyle %esik üstü kelime overlap'ı varsa True."""
    y = _basit_baslik_kelimeleri(yeni)
    if not y:
        return False
    for s in eski_setleri:
        if not s:
            continue
        kesisim = len(y & s)
        oran = kesisim / max(len(y), 1)
        if oran >= esik:
            return True
    return False


# FAZ 4: Daily Theme — kanal kimliği için günün haftasının teması
# 19 Ara: ARTIK PROMPT'A GİRMİYOR. "STRONGLY prefer" talimatı her perşembeyi Tao,
# her pazartesiyi Jung yapıyordu; aynı gün aynı temadan 2-3 video çıkmasının iki
# kökünden biriydi (diğeri doymuş URL geçmişi). Sözlük kurumsal hafıza olarak duruyor;
# kaynak seçimini konu_defteri.dusunur_onerisi yapıyor (en uzun süredir işlenmeyen,
# farklı geleneklerden).
DAILY_THEMES = {
    # Akasha spiritüel/Jung rotasyonu (kanal kimliği: Yunus Emre/Mevlana tonu)
    0: "Carl Jung — gölge (shadow), persona, bireyleşme (individuation) kavramları",
    1: "tasavvuf & sufi bilgeliği — Yunus Emre, Mevlana sözleri ve derin anlamları",
    2: "Mucizeler Kursu (A Course in Miracles) — ego, af, iç huzur",
    3: "Tao Te Ching — Taocu bilgelik, denge, akışta olma (wu wei)",
    4: "rüyalar & bilinçdışı — Jungcu rüya sembolleri, arketipler",
    5: "çakralar & enerji farkındalığı — beden-zihin bağlantısı",
    6: "sinkronisite & anlam — tesadüf, kader, varoluşsal derinlik",
}


def _olaylar() -> list[dict]:
    """Yayın + konu defteri geçmişi (zaman sıralı). Hata → boş liste (süzgeç devre dışı)."""
    if _kd is None:
        return []
    try:
        return _kd.olaylari_yukle(YUKLEMELER_DOSYASI, GECMIS_DOSYASI)
    except Exception as hata:
        print(f"[haberci] geçmiş okunamadı → tekrar süzgeci bu koşuda kapalı: {str(hata)[:100]}")
        return []


def _ogrenilen_sinyal() -> dict:
    """viral_patterns.json TAZE ise (≤ OGRENME_AZAMI_YAS_GUN) ölçülen kalıp/düşünür
    medyanlarını döndür; bayatsa ya da yoksa {}.

    # 19 Ara: dosya 26 Haz'dan beri güncellenmiyordu (state_push.sh commit etmiyor) ve
    # içindeki İngilizce "Why Your Brain Confuses Adrenaline with Attraction" başlığı
    # ~6 aydır Gemini'ye giden her konu isteğinde "kendi viral videon, devamını yap"
    # diye prompt'a giriyordu.
    # Tazelik kapısı: bayat veri hiçbir yere girmez."""
    global _OGRENILEN_ONBELLEK
    try:   # aynı koşuda dosya bir kez okunur/loglanır (dosya değişirse yeniden)
        imza = (str(VIRAL_PATTERNS_DOSYASI), VIRAL_PATTERNS_DOSYASI.stat().st_mtime_ns)
        if _OGRENILEN_ONBELLEK and _OGRENILEN_ONBELLEK[0] == imza:
            return dict(_OGRENILEN_ONBELLEK[1])
    except OSError:
        return {}
    sonuc = _ogrenilen_sinyal_oku()
    _OGRENILEN_ONBELLEK = (imza, sonuc)
    return dict(sonuc)


_OGRENILEN_ONBELLEK = None


def _ogrenilen_sinyal_oku() -> dict:
    try:
        d = json.loads(VIRAL_PATTERNS_DOSYASI.read_text(encoding="utf-8"))
        uretim = datetime.fromisoformat(str(d.get("uretim", "")).replace("Z", "+00:00"))
        if uretim.tzinfo is None:
            uretim = uretim.replace(tzinfo=timezone.utc)
        yas = (_simdi_utc() - uretim).total_seconds() / 86400
        if yas > OGRENME_AZAMI_YAS_GUN or yas < -1:
            print(f"[haberci] viral_patterns.json {yas:.0f} günlük → bayat, kullanılmıyor", flush=True)
            return {}
        kalip = {k: float(v.get("medyan_izlenme", 0))
                 for k, v in (d.get("kalip_istatistik") or {}).items()
                 if isinstance(v, dict) and int(v.get("adet", 0)) >= 5}
        genel = float(d.get("genel_medyan_izlenme") or 0)
        dusunur = {}
        if genel > 0:
            for k, v in (d.get("dusunur_istatistik") or {}).items():
                if isinstance(v, dict) and int(v.get("adet", 0)) >= 3:
                    oran = float(v.get("medyan_izlenme", 0)) / genel - 1.0
                    dusunur[k] = max(-8.0, min(8.0, 8.0 * oran))   # en çok ±8 puan
        return {"kalip": kalip, "dusunur": dusunur, "yas_gun": round(yas, 1)}
    except Exception:
        return {}


def _havuz_konusu(azami_seviye: int = 2) -> dict | None:
    """konu_havuzu.json'dan kurallardan geçen bir konu seç (Gemini çağrısı YOK).
    SEDA modunda ya da KONU_KAYNAK=gemini iken devre dışı. Her hata → None."""
    if _kd is None or _os_haberci.environ.get("MOD_SEDA"):
        return None
    if (_os_haberci.environ.get("KONU_KAYNAK") or "").strip().lower() == "gemini":
        return None
    try:
        havuz = _kd.havuz_oku(HAVUZ_DOSYASI)
        if not havuz:
            return None
        olaylar = _olaylar()
        # 19 Ara (denetim): havuz tükenmesi görünür olsun (eskiden log yoktu; havuz 30
        # günde aynen başa sarıyordu). Uyarı yalnız log — akışı değiştirmez.
        try:
            bos = _kd.havuz_durumu(havuz, olaylar, _simdi_utc(), 30)
            uyari = getattr(_kd, "HAVUZ_AZ_UYARI", 20)
            print(f"[haberci] havuz: {len(havuz)} konu · son 30 günde kullanılmamış {bos}"
                  + (f"  ⚠️ {uyari}'nin altında — havuza yeni konu eklenmeli" if bos < uyari else ""),
                  flush=True)
        except Exception:
            pass
        secim = _kd.havuzdan_sec(havuz, olaylar, _simdi_utc(),
                                 ogrenilen=_ogrenilen_sinyal(), azami_seviye=azami_seviye)
        if secim:
            print(f"[haberci] 📚 KONU HAVUZU ({len(havuz)} konu) → {secim['anahtar']} · "
                  f"{secim['dusunur_adi']} · kalıp={secim['baslik_kalibi']} · "
                  f"gevşeme seviyesi={secim['secim_seviyesi']}", flush=True)
        else:
            print(f"[haberci] konu havuzunda seviye ≤{azami_seviye} ile uygun konu yok", flush=True)
        return secim
    except Exception as hata:
        print(f"[haberci] konu havuzu okunamadı → Gemini yoluna geçiliyor: {str(hata)[:120]}", flush=True)
        return None


def _son_basliklar(adet: int = 40) -> list[str]:
    try:
        if YUKLEMELER_DOSYASI.exists():
            kayitlar = json.loads(YUKLEMELER_DOSYASI.read_text(encoding="utf-8"))
            kayitlar = kayitlar if isinstance(kayitlar, list) else kayitlar.get("yuklemeler", [])
            return [k.get("title", "") for k in kayitlar[-adet:] if k.get("title")]
    except (OSError, json.JSONDecodeError, AttributeError):
        pass
    return []


def _gemini_aday_degerlendir(kayitlar: list, olaylar: list[dict], simdi: datetime,
                             sira: list[str], eski_set_listesi: list[set[str]]) -> list[dict]:
    """Gemini'nin döndürdüğü adayları deterministik süz ve sırala (ağ/model çağrısı yok).
    Sıra: en az gevşeme gerektiren → istenen kalıpta olan → modelin verdiği sıra."""
    sonuc = []
    for i, k in enumerate(kayitlar):
        if not isinstance(k, dict) or not k.get("baslik"):
            continue
        baslik = str(k["baslik"]).strip()
        url = str(k.get("url") or "").strip()
        oge = {"baslik": baslik, "url": url, "kaynak": "gemini-fallback",
               "skor": 1000 - i, "yas_saat": 0, "yorum_sayisi": 0}
        if _kd is None:
            # Modül yok → eski davranış: yalnız başlık benzerliği (Türkçe-güvenli kelimelerle)
            if _baslik_benzer_mi(baslik, eski_set_listesi):
                print(f"[haberci] Gemini başlığı '{baslik[:40]}…' eski bir konuya çok benzer → atlandı")
                continue
            sonuc.append((0, 0, i, oge))
            continue
        try:
            d, g = _kd.dusunur_bul(baslik)
            if not d and k.get("dusunur"):
                d, g = _kd.dusunur_bul(str(k["dusunur"]))
            if _ok is not None:
                temiz, _atif, degisti = _ok.atif_temizle(baslik, d)
                if degisti and len(temiz) >= 12:
                    print(f"[haberci] doğrulanmamış numara/yıl başlıktan çıkarıldı: {baslik[:50]} → {temiz[:50]}")
                    baslik = temiz
            # 19 Ara (denetim — yayın paketinin isteği): haberler[0].baslik DOĞRUDAN
            # YouTube başlığı olur; 12-100 karakter olmalı ve daha önce AYNEN
            # yayınlanmamış olmalı. Tutmazsa yukleyici +1 ana model çağrısıyla başlık
            # yazdırıyor — o yüzden böyle aday en sona itilir (yine de atılmaz).
            baslik_uygun = 12 <= len(baslik) <= 100 and not (
                hasattr(_kd, "_tum_yayin_basliklari")
                and _kd._baslik_anahtar(baslik) in _kd._tum_yayin_basliklari(YUKLEMELER_DOSYASI))
            kalip = _kd.kalip_bul(baslik)
            if kalip not in sira and kalip == "gore":
                cevrik = _kd.gore_cevir(baslik)      # "X'e göre Y" → "Y (X)"
                if cevrik:
                    baslik, kalip = cevrik, _kd.kalip_bul(cevrik)
            temalar = _kd.tema_bul(baslik)
            aday = {"baslik": baslik, "dusunur": d, "temalar": temalar}
            seviye, gerekce = None, ""
            for s in (0, 1, 2):
                gerekce = _kd.engel(aday, olaylar, simdi, s)
                if not gerekce:
                    seviye = s
                    break
            if seviye is None:
                print(f"[haberci] Gemini adayı elendi ({gerekce}): {baslik[:60]}")
                continue
            oge.update({"baslik": baslik, "dusunur": d, "dusunur_adi": _kd.dusunur_adi(d) if d else "",
                        "gelenek": g, "temalar": sorted(temalar), "baslik_kalibi": kalip,
                        "secim_seviyesi": seviye})
            kalip_ceza = sira.index(kalip) if kalip in sira else len(sira) + 3
            if not baslik_uygun:
                kalip_ceza += 50
            sonuc.append((seviye, kalip_ceza, i, oge))
        except Exception as hata:   # tek adayın hatası diğerlerini düşürmesin
            print(f"[haberci] aday değerlendirilemedi ({str(hata)[:60]}) → süzgeçsiz eklendi")
            sonuc.append((3, 99, i, oge))
    sonuc.sort(key=lambda x: x[:3])
    return [x[3] for x in sonuc]


def gemini_konu_uret(blokli_url: set[str], adet: int = GEMINI_ADAY_ADET) -> list[dict]:
    """Reddit fail olursa fallback — Gemini'den niş konu üretir.
    URL + konu/başlık benzerliği ile çift katmanlı dedup. pytrends seed eklenir.

    # 19 Ara: KOŞU BAŞINA TEK GEMINI ÇAĞRISI (kota darboğazı: ücretsiz kota günün
    # 3-4. videosunda bitiyordu). Ölçüm (stub'lı sayım, test_AK_konu/test_gemini_sayim.py):
    # eski akış konu başına 2-4 çağrı yapabiliyordu (iç 2 tur × "geçmiş bypass" 2. çağrı),
    # 72 koşunun 36'sında 2. çağrı fiilen çalıştı. Yenisi: 1 çağrı, adaylar Python ile
    # süzülür; hiçbiri geçmezse YENİDEN SORULMAZ (havuz/evergreen devralır).
    #   - blokli_url artık süzgeçte kullanılmıyor: 874 adreslik geçmiş doymuştu, bir
    #     düşünürün sayfası (wiki/Carl_Jung) o düşünürün her konusunu engelliyordu;
    #     tekrar koruması düşünür+tema üzerinden konu_defteri.engel ile yapılıyor.
    #   - pytrends, "FAZ 9: viral_radar → viral_targets.json" ve "FAZ 8: Real-Time Trending
    #     Detector → competitor_signals.json" blokları kaldırıldı (ölü ya da yanlış niş:
    #     dosyalar 11 Tem'den beri üretilmiyor, pytrends 404). Eski "2 turlu üretim"
    #     (ilk tur elenirse daha sert uyarıyla yeniden sor) de kaldırıldı: ikinci çağrıydı.
    #   - kaynakları ve başlık kalıplarını kod seçer, model yalnız yazar."""
    global GEMINI_CAGRI_SAYISI
    import bridge
    seda = bool(_os_haberci.environ.get("MOD_SEDA"))
    simdi = _simdi_utc()
    olaylar = _olaylar()
    son_basliklar = _son_basliklar(40)
    baslik_bloklari = "\n".join(f"- {b}" for b in son_basliklar) or "(yok)"
    eski_set_listesi = [_basit_baslik_kelimeleri(b) for b in son_basliklar]

    sira: list[str] = []
    tema_blok = kaynak_blok = kalip_blok = ""
    if _kd is not None:
        try:
            sira = _kd.kalip_sirasi(olaylar, _ogrenilen_sinyal().get("kalip"), simdi)
            bugun = sorted(_kd.bugunun_temalari(olaylar, simdi))
            if bugun:
                tema_blok = ("\nBUGÜN İŞLENEN TEMALAR (bugün bir daha OLMAZ): "
                             + ", ".join(bugun) + "\n")
            if not seda:
                oneriler = _kd.dusunur_onerisi(olaylar, simdi, adet=3)
                if oneriler:
                    kaynak_blok = (
                        "\nKAYNAK SEÇİMİ (kod seçti — en uzun süredir işlenmeyenler; değiştirme):\n"
                        + "\n".join(f"  {n}) {ad} ({gel})" for n, (_k, ad, gel) in enumerate(oneriler, 1))
                        + f"\n  → {adet} konunun her biri bu üç kaynaktan BİRİNE ait olsun; "
                          "her kaynaktan en az bir konu.\n")
                gore_izin = "gore" in sira
                # "liste" modele İSTENMEZ: kaynakta sayılmayan maddeleri uydurma riski
                # ("5 işaret"); liste başlıkları yalnız elle derlenen havuzdan gelir.
                plan = [k for k in sira if k != "liste"] or ["soru", "seslenme"]
                satirlar = [f"  {n}. konu → {plan[(n - 1) % len(plan)]}: "
                            f"{_kd.KALIP_ACIKLAMA.get(plan[(n - 1) % len(plan)], '')}"
                            for n in range(1, adet + 1)]
                kalip_blok = (
                    "\nBAŞLIK KALIPLARI (sırayla uygula, her nesnenin \"kalip\" alanına yaz):\n"
                    + "\n".join(satirlar)
                    + ("\n  → \"X'e göre ...\" kalıbı yalnız yukarıda adı geçen satırda kullanılabilir.\n"
                       if gore_izin else
                       "\n  → \"X'e göre ...\" kalıbı bu turda YASAK (son başlıklarda kullanıldı).\n"))
        except Exception as hata:
            print(f"[haberci] kalıp/kaynak planı kurulamadı → sade istek: {str(hata)[:80]}")

    # FAZ 4: Sequel injection — son haftanın top viral'lerinin DEVAMI
    # 19 Ara: yalnız TAZE (≤14 gün) öğrenme çıktısı varsa ve Türkçe başlıksa girer.
    sequel_blok = ""
    try:
        if _ogrenilen_sinyal():
            vp_data = json.loads(VIRAL_PATTERNS_DOSYASI.read_text(encoding="utf-8"))
            ornek = [t for t in vp_data.get("viral", {}).get("ornek_basliklar", [])
                     if re.search(r"[çğıöşüÇĞİÖŞÜ]", str(t))][:3]
            if ornek:
                sequel_blok = (
                    "\nKANALIN SON DÖNEMDE EN ÇOK İZLENEN BAŞLIKLARI (aynısını üretme; "
                    "komşu ama farklı bir fikre git):\n"
                    + "\n".join(f"  · {t}" for t in ornek) + "\n")
    except Exception:
        pass

    try:
        GEMINI_CAGRI_SAYISI += 1
        yanit = bridge.gemini_metin_uret(
            prompt=(
                f"YASAK BAŞLIKLAR (bunlara anlamca benzeyen konu üretme):\n{baslik_bloklari}\n"
                f"{tema_blok}{kaynak_blok}{kalip_blok}{sequel_blok}\n"
                f"Şimdi tam {adet} yeni konu üret (JSON dizi)."
            ),
            sistem_promptu=AKTIF_KONU_PROMPT,
            sicaklik=0.95,
            max_token=2048,
        )
        m = re.search(r"\[.*\]", yanit or "", re.DOTALL)
        if not m:
            print("[haberci] Gemini yanıtında JSON dizi yok", flush=True)
            return []
        kayitlar = json.loads(m.group(0))
        if not isinstance(kayitlar, list):
            return []
        return _gemini_aday_degerlendir(kayitlar[:adet + 4], olaylar, simdi, sira, eski_set_listesi)[:3]
    except Exception as hata:
        print(f"[haberci] Gemini fallback hatası: {hata}")
        return []


def _gecmisi_oku() -> set[str]:
    if not GECMIS_DOSYASI.exists():
        return set()
    try:
        veri = json.loads(GECMIS_DOSYASI.read_text(encoding="utf-8"))
        return {_normalize_url(u) for u in veri.get("islenen_url", [])}
    except (json.JSONDecodeError, OSError):
        return set()


def _gecmise_ekle(yeni_urller: list[str]) -> None:
    mevcut: list[str] = []
    if GECMIS_DOSYASI.exists():
        try:
            mevcut = json.loads(GECMIS_DOSYASI.read_text(encoding="utf-8")).get("islenen_url", [])
        except (json.JSONDecodeError, OSError):
            mevcut = []
    birlesim = mevcut + [u for u in yeni_urller if u not in mevcut]
    if len(birlesim) > GECMIS_AZAMI_KAYIT:
        birlesim = birlesim[-GECMIS_AZAMI_KAYIT:]
    GECMIS_DOSYASI.write_text(
        json.dumps({"islenen_url": birlesim}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def en_populer_3() -> list[dict]:
    """17 Haz 2026: Reddit GitHub IP'lerini blokladı (403). Ana kaynak Gemini.
    Reddit kodu kaldırılmadı (geriye uyumluluk için tutuldu) ama
    PRIMARY kaynak artık Gemini + viral_radar (YouTube trending besli).

    # 19 Ara: TEK Gemini çağrısı. Eski "0 geldiyse 2. tur = geçmiş bypass" kaldırıldı:
    # 72 koşunun 36'sında çalışıyor, hem ikinci bir Gemini çağrısı yakıyor hem de tekrar
    # korumasını kapatıyordu. Reddit yedeği yalnız REDDIT_YEDEK=1 ile denenir (1-18 Ara:
    # her koşuda 6 istek, 6'sı da 403 — ölü çağrıydı; İngilizce Reddit başlığı zaten
    # Türkçe kanalın konusu olamaz). Boş dönerse main() havuz/evergreen ile devam eder.
    """
    gecmis = _gecmisi_oku()

    # 1. ÖNCELİK: Gemini direkt konu üretsin
    print("[haberci] Kaynak: Gemini (tek çağrı; Reddit kaldırıldı 17 Haz)", flush=True)
    secilen = gemini_konu_uret(gecmis, adet=GEMINI_ADAY_ADET)
    print(f"[haberci] Gemini'den süzgeçten geçen {len(secilen)} konu geldi", flush=True)

    # 2. Yedek: Reddit (yalnız açıkça istenirse)
    if not secilen and _os_haberci.environ.get("REDDIT_YEDEK") == "1":
        print("[haberci] Gemini boş → Reddit deneniyor (REDDIT_YEDEK=1)...", flush=True)
        try:
            havuz = hackernews_haberleri() + reddit_haberleri()
            benzersiz = _tekrarlari_ele(havuz)
            ekstra = [
                h for h in benzersiz if _normalize_url(h["url"]) not in gecmis
            ]
            ekstra.sort(key=lambda h: h["skor"], reverse=True)
            mevcut_urller = {_normalize_url(h["url"]) for h in secilen}
            for k in ekstra:
                if _normalize_url(k["url"]) not in mevcut_urller:
                    secilen.append(k)
                    mevcut_urller.add(_normalize_url(k["url"]))
            print(f"[haberci] Reddit yedeği sonrası toplam: {len(secilen)}", flush=True)
        except Exception as h:
            print(f"[haberci] Reddit yedek başarısız: {str(h)[:120]}", flush=True)

    return secilen[:3]


MANUEL_KONULAR = Path(__file__).parent / "manuel_konular.json"


def _jung_konu_mu(k) -> bool:
    """Bir kuyruk konusu Jung/arketip temalı mı? (kaynak + anahtar kelime)."""
    if not isinstance(k, dict):
        return False
    if k.get("kaynak", "") in ("manuel-arketipler", "manuel-ruhunharitasi"):
        return True
    metin = json.dumps(k, ensure_ascii=False).lower()
    return any(w in metin for w in (
        "jung", "arketip", "gölge", "persona", "anima", "animus",
        "kolektif bilinç", "sinkron", "psişik", "kompleks"))


def _son_yayinlarda_jung(n: int = 2) -> int:
    """Son n yayınlanan video başlığından kaçı Jung? (throttle için)."""
    try:
        d = json.loads((Path(__file__).parent / "yuklemeler.json").read_text(encoding="utf-8"))
        items = d if isinstance(d, list) else d.get("yuklemeler", [])
        say = 0
        for it in items[-n:]:
            t = (it.get("title") or "").lower()
            if any(w in t for w in ("jung", "arketip", "gölge", "persona", "anima", "kolektif")):
                say += 1
        return say
    except Exception:
        return 0


def _manuel_konu_al() -> dict | None:
    """SEDA modunda DEĞİLSE ve manuel kuyrukta konu varsa al + kuyruktan düş.
    4 Tem JUNG THROTTLE (Emre: 'Jung'a boğulduk'): son 2 yayında Jung varsa,
    kuyruktan JUNG-OLMAYAN ilk konuyu seç (Jung'u atla, sırasını koru). Kuyruk
    Jung ağırlıklı olsa bile bu, videolar arası Jung aralığını GARANTİLER."""
    if _os_haberci.environ.get("MOD_SEDA"):
        return None  # seda modu kendi oracle konularını üretir
    try:
        kuyruk = json.loads(MANUEL_KONULAR.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(kuyruk, list) or not kuyruk:
        return None

    idx = 0
    if _son_yayinlarda_jung(2) >= 1:  # yakında Jung olmuş → Jung-olmayanı öne al
        for i, it in enumerate(kuyruk):
            if not _jung_konu_mu(it):
                idx = i
                break
        # hepsi Jung ise idx=0 kalır (mecbur)
    konu = kuyruk.pop(idx)
    MANUEL_KONULAR.write_text(json.dumps(kuyruk, ensure_ascii=False, indent=2), encoding="utf-8")
    je = "🔴Jung" if _jung_konu_mu(konu) else "çeşitli"
    print(f"[haberci] 📌 MANUEL kuyruktan konu ({je}): {konu.get('baslik','?')} (kalan: {len(kuyruk)})")
    return konu


# 11 Tem 2026 — EVERGREEN YEDEK: Gemini kotası biter + Reddit 403 olursa haberci
# ASLA boş dönmesin (pipeline exit-1 çökme kökü). Footage-bol, niş-özel, kanıtlı konular.
EVERGREEN_KONULAR = [
    {"baslik": 'Şükür, sahip olduklarını yeterli görmenin anahtarıdır', "url": 'https://tr.wikipedia.org/wiki/Minnettarl%C4%B1k', "ozet": 'Her gün üç şeye şükret', "kaynak": "evergreen", "skor": 900, "yas_saat": 0, "yorum_sayisi": 0},
    {"baslik": 'Şimdiki an, sahip olduğun tek gerçek zamandır', "url": 'https://tr.wikipedia.org/wiki/%C5%9Eimdiki_an', "ozet": 'Geçmiş ve gelecek zihindedir', "kaynak": "evergreen", "skor": 900, "yas_saat": 0, "yorum_sayisi": 0},
    {"baslik": 'Gölge, kabul etmediğin yanlarında saklanır', "url": 'https://tr.wikipedia.org/wiki/G%C3%B6lge_(psikoloji)', "ozet": 'Jung: karanlığını aydınlat', "kaynak": "evergreen", "skor": 900, "yas_saat": 0, "yorum_sayisi": 0},
    {"baslik": 'Su, en yumuşak olandır ama en sert kayayı deler', "url": 'https://tr.wikipedia.org/wiki/Tao_Te_King', "ozet": 'Lao Tzu ve suyun bilgeliği', "kaynak": "evergreen", "skor": 900, "yas_saat": 0, "yorum_sayisi": 0},
    {"baslik": 'Nefesin, zihnini şimdiye demirleyen çapadır', "url": 'https://tr.wikipedia.org/wiki/Meditasyon', "ozet": 'Üç derin nefes yeter', "kaynak": "evergreen", "skor": 900, "yas_saat": 0, "yorum_sayisi": 0},
    {"baslik": 'Affetmek, taşıdığın yükü yere bırakmaktır', "url": 'https://tr.wikipedia.org/wiki/Af', "ozet": 'Kendin için bırak', "kaynak": "evergreen", "skor": 900, "yas_saat": 0, "yorum_sayisi": 0},
    {"baslik": 'Sezgin, henüz kelimelere dökülmemiş bilgeliktir', "url": 'https://tr.wikipedia.org/wiki/Sezgi', "ozet": 'İç sesini dinle', "kaynak": "evergreen", "skor": 900, "yas_saat": 0, "yorum_sayisi": 0},
    {"baslik": 'Boşluk, dolmayı bekleyen sonsuz olanaktır', "url": 'https://tr.wikipedia.org/wiki/Zen', "ozet": 'Boş fincan öğretisi', "kaynak": "evergreen", "skor": 900, "yas_saat": 0, "yorum_sayisi": 0},
    {"baslik": 'Korku, geçmediğin kapının ardındaki hayalettir', "url": 'https://tr.wikipedia.org/wiki/Korku', "ozet": 'Üstüne yürüdüğünde kaybolur', "kaynak": "evergreen", "skor": 900, "yas_saat": 0, "yorum_sayisi": 0},
    {"baslik": 'Teslimiyet, akışa direnmeyi bırakmaktır', "url": 'https://tr.wikipedia.org/wiki/Tasavvuf', "ozet": 'Zorlamadan, kabullenerek', "kaynak": "evergreen", "skor": 900, "yas_saat": 0, "yorum_sayisi": 0},
    {"baslik": 'Ego, olduğun şey değil, olduğunu sandığın şeydir', "url": 'https://tr.wikipedia.org/wiki/Ego', "ozet": 'Maskenin ötesine geç', "kaynak": "evergreen", "skor": 900, "yas_saat": 0, "yorum_sayisi": 0},
    {"baslik": 'Sabır, tohumun toprakta beklediği o sessiz güçtür', "url": 'https://tr.wikipedia.org/wiki/Sab%C4%B1r', "ozet": 'Acele etmeden büyü', "kaynak": "evergreen", "skor": 900, "yas_saat": 0, "yorum_sayisi": 0},
    {"baslik": 'Yalnızlık ile yalnız olmak aynı şey değildir', "url": 'https://tr.wikipedia.org/wiki/Yaln%C4%B1zl%C4%B1k', "ozet": 'Kendinle huzur kur', "kaynak": "evergreen", "skor": 900, "yas_saat": 0, "yorum_sayisi": 0},
    {"baslik": 'İçindeki çocuk, görmezden geldiğin ilk sesindir', "url": 'https://tr.wikipedia.org/wiki/%C4%B0%C3%A7_%C3%A7ocuk', "ozet": 'Ona kulak ver', "kaynak": "evergreen", "skor": 900, "yas_saat": 0, "yorum_sayisi": 0},
    {"baslik": 'Kabullenmek, teslim olmak değil, gerçekle barışmaktır', "url": 'https://tr.wikipedia.org/wiki/Kabullenme', "ozet": 'Direnç bitince huzur başlar', "kaynak": "evergreen", "skor": 900, "yas_saat": 0, "yorum_sayisi": 0},
]


def _evergreen_sec(adet: int = 3) -> list:
    """Gemini+Reddit boş dönerse evergreen havuzdan geçmişte-olmayan konu seç.

    # 19 Ara: önce konu defterinin tekrar kurallarından geçenler (aynı gün aynı tema,
    # yakın-kopya başlık vb.); hiçbiri geçmezse eski davranış (rastgele) — ASLA boş dönmez."""
    import random
    try:
        gecmis = _gecmisi_oku()
    except Exception:
        gecmis = set()
    taze = [k for k in EVERGREEN_KONULAR if _normalize_url(k["url"]) not in gecmis]
    havuz = taze if len(taze) >= adet else list(EVERGREEN_KONULAR)
    random.shuffle(havuz)
    if _kd is not None:
        try:
            olaylar, simdi = _olaylar(), _simdi_utc()
            uygun = []
            for k in list(EVERGREEN_KONULAR):
                d, _g = _kd.dusunur_bul(k["baslik"] + " " + k.get("ozet", ""))
                aday = {"baslik": k["baslik"], "dusunur": d,
                        "temalar": _kd.tema_bul(k["baslik"])}
                if not _kd.engel(aday, olaylar, simdi, 2):
                    uygun.append(k)
            if uygun:
                random.shuffle(uygun)
                havuz = uygun + [k for k in havuz if k not in uygun]
        except Exception as hata:
            print(f"[haberci] evergreen süzgeci atlandı: {str(hata)[:80]}")
    return [dict(k) for k in havuz[:adet]]


def _zenginlestir(haber: dict) -> dict:
    """Seçilen konuya kaynak alanlarını ekle (olgu_kaynak). Hata → konu olduğu gibi kalır."""
    if _ok is None or not isinstance(haber, dict):
        return haber
    try:
        ag = _os_haberci.environ.get("KONU_AG", "1") != "0"
        return _ok.zenginlestir(haber, ag=ag)
    except Exception as hata:
        print(f"[haberci] kaynak zenginleştirme atlandı: {str(hata)[:100]}", flush=True)
        return haber


def _defter_satiri(haber: dict) -> str:
    """Seçilen konunun kalıcı kaydı (düşünür+tema+kalıp). Hata → '' (kayıt atlanır)."""
    if _kd is None:
        return ""
    try:
        baslik = haber.get("baslik", "")
        d = haber.get("dusunur")
        g = haber.get("gelenek", "")
        if d is None:
            d, g = _kd.dusunur_bul(baslik)
        temalar = haber.get("temalar") or sorted(_kd.tema_bul(baslik))
        kalip = haber.get("baslik_kalibi") or _kd.kalip_bul(baslik)
        return _kd.defter_satiri(_simdi_utc(), haber.get("anahtar", ""), d or "", temalar, kalip, g or "")
    except Exception as hata:
        print(f"[haberci] konu defteri satırı yazılamadı: {str(hata)[:80]}")
        return ""


def main() -> int:
    print("[haberci] Konu seçimi: manuel kuyruk → konu havuzu → Gemini (tek çağrı) → evergreen\n")
    manuel = _manuel_konu_al()
    # 19 Ara: havuz ÖNCE (0 Gemini çağrısı). Gemini yalnız havuz kuralları gevşetmeden
    # konu veremezse çağrılır; o da boşsa havuz 14 günlük pencereyle yeniden denenir.
    if manuel:
        secilenler = [manuel]
    else:
        havuzdan = _havuz_konusu(azami_seviye=1)
        if havuzdan:
            secilenler = [havuzdan]
        else:
            secilenler = en_populer_3()
            if not secilenler:
                havuzdan = _havuz_konusu(azami_seviye=2)
                if havuzdan:
                    secilenler = [havuzdan]

    if not secilenler:
        print("[haberci] Gemini+Reddit boş → EVERGREEN havuzdan seçiliyor (pipeline korunur)", flush=True)
        secilenler = _evergreen_sec(3)

    if not secilenler:
        print("[haberci] Hiç haber bulunamadı (evergreen de boş?!).")
        return 1

    # 19 Ara: yalnız KULLANILACAK konu (haberler[0]) zenginleştirilir: kaynak_metin,
    # doğrulanmış URL (yoksa boş), düşünür/tema/kalıp. Seslendirici yalnız [0]'ı okuyor.
    secilenler[0] = _zenginlestir(secilenler[0])
    if isinstance(secilenler[0], dict):
        secilenler[0].setdefault("url", "")

    cikti = {
        "uretim_zamani": _simdi_utc().isoformat(),
        "haberler": secilenler,
    }
    CIKTI_DOSYASI.write_text(json.dumps(cikti, ensure_ascii=False, indent=2), encoding="utf-8")
    # 19 Ara: geçmişe yalnız kullanılan konunun adresi + konu defteri satırı yazılır.
    # Eski sürüm 3 adayın 3 adresini de yazıyordu; geçmiş 874 adresle doymuştu.
    try:
        ilk = secilenler[0] if isinstance(secilenler[0], dict) else {}
        _gecmise_ekle([x for x in (ilk.get("url", ""), _defter_satiri(ilk)) if x])
    except Exception as hata:
        print(f"[haberci] geçmiş yazılamadı (koşu sürer): {str(hata)[:100]}", flush=True)

    # Özet print SAVUNMACI: haberler.json zaten yazıldı (yukarıda). Gemini-fallback
    # veya sequel dict'lerinde skor/yas_saat/kaynak olmayabilir — kozmetik bir
    # print YÜZÜNDEN pipeline ÇÖKMESİN (10 Tem: KeyError 'skor' 4 kanalı durdurdu).
    for sira, h in enumerate(secilenler, 1):
        print(f"{sira}. [{h.get('kaynak','?')} · skor {h.get('skor','—')} · {h.get('yas_saat','—')} sa]")
        print(f"   {h.get('baslik','?')}")
        print(f"   {h.get('url','')}\n")
    try:
        ilk = secilenler[0]
        print(f"[haberci] seçilen: düşünür={ilk.get('dusunur') or '-'} · temalar={ilk.get('temalar') or []} · "
              f"kalıp={ilk.get('baslik_kalibi') or '-'} · kaynak_metin={len(str(ilk.get('kaynak_metin') or ''))} karakter · "
              f"url_doğrulandı={ilk.get('url_dogrulandi')}")
    except Exception:
        pass
    print(f"[haberci] konu aşaması Gemini çağrısı: {GEMINI_CAGRI_SAYISI}")

    print(f"[haberci] JSON dosyaya yazıldı: {CIKTI_DOSYASI.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
