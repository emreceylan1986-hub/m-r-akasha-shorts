"""
gorsel_kaynak.py — Klip ADAYI toplama + klip hafızası + yedek sorgular (19 Ara 2026).

NEDEN AYRI DOSYA
  montajci.py eskiden her arama kelimesi için Pexels'in İLK uygun videosunu
  indirip SONRA tek tek Gemini Vision'a soruyordu (klip başına 1 çağrı) ve
  reddedilen klibin yerine Wikimedia çizimi ya da "son çare" diye reddedilen
  klibin kendisi giriyordu. Ölçüm (29 Kas–19 Ara, 79 video / 237 klip):
  Wikimedia foto 32, QC-red zorla 18, denetimsiz 26; 19 videonun 10'unda en az
  bir kusurlu klip. Ayrıca kullanılan klibin hafızası yoktu: aynı siyah-beyaz
  gövde klibi 12 ve 13 Ara videolarının ikisini de açıyordu.

BU DOSYA NE YAPAR
  1) pexels_adaylar(): bir sorgu için ADAY LİSTESİ döndürür (indirme YOK).
     Her adayın Pexels'in verdiği önizleme karesi (`image`) var — kare küçük bir
     JPEG, CDN'de herkese açık. Vision QC videoyu indirmeden bu kareyle yapılır.
  2) Klip hafızası: video içi tekrar süzgeci (CB montajci.py'deki
     _KULLANILAN_PEXELS_IDLER mantığı) + videolar arası hafıza
     (kullanilan_klipler.json: son 200 klip kimliği, 30 gün).
  3) Yedek sorgular: sadeleştirilmiş sorgu + konuya uygun genel "atmosfer"
     sorguları (insan yakın plan / doğa / ışık).

FAIL-SOFT: bu dosyadaki her yol patlarsa çağıran (montajci) eski tek-klip
yoluna düşer; hafıza dosyası bozuksa boş hafızayla devam edilir.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

PANEL_KOK = Path(__file__).parent

PEXELS_ARAMA_URL = "https://api.pexels.com/videos/search"
HEDEF_YUKSEKLIK = 1920
AZAMI_YUKSEKLIK = 2560          # 24 Ağu dersi: 4K rendition koşuyu 35 dk'ya çarptırıyor
ADAY_SAYFA = 15                 # eski per_page=8; aday havuzu genişledi (indirme değil, liste)

# --- Klip hafızası ----------------------------------------------------------
HAFIZA_DOSYA = PANEL_KOK / "kullanilan_klipler.json"
HAFIZA_AZAMI = 200              # son ~200 klip kimliği tutulur
HAFIZA_GUN = 30                 # aynı klip 30 gün içinde yeniden seçilmez
_VIDEO_ICI: set[str] = set()    # bu koşuda (bu videoda) kullanılan klip kimlikleri


def _simdi() -> datetime:
    return datetime.now(timezone.utc)


def hafiza_oku() -> dict[str, str]:
    """{klip_kimligi: son_kullanim_iso}. Dosya yok/bozuksa boş sözlük."""
    try:
        if not HAFIZA_DOSYA.exists():
            return {}
        ham = json.loads(HAFIZA_DOSYA.read_text(encoding="utf-8"))
        kayitlar = ham.get("klipler", []) if isinstance(ham, dict) else ham
        sonuc: dict[str, str] = {}
        for k in kayitlar or []:
            if isinstance(k, dict) and k.get("id"):
                sonuc[str(k["id"])] = str(k.get("t", ""))
        return sonuc
    except Exception as h:
        print(f"  [hafıza] okunamadı ({str(h)[:60]}) — boş hafızayla devam", flush=True)
        return {}


def hafizada_taze_mi(kimlik: str, hafiza: dict[str, str], gun: int = HAFIZA_GUN) -> bool:
    """Klip son `gun` gün içinde kullanıldıysa True."""
    t = hafiza.get(kimlik)
    if t is None:
        return False
    try:
        zaman = datetime.fromisoformat(t)
        if zaman.tzinfo is None:
            zaman = zaman.replace(tzinfo=timezone.utc)
        return (_simdi() - zaman) < timedelta(days=gun)
    except Exception:
        return True   # tarih okunamıyorsa temkinli ol: taze say


def hafizaya_yaz(kimlikler: list[str], ek: dict | None = None) -> int:
    """Bu videoda kullanılan klipleri hafızaya ekler (atomik yazım). Hata olursa
    sessizce 0 döner — hafıza yazılamadı diye video kaybedilmez."""
    try:
        hafiza = hafiza_oku()
        an = _simdi().isoformat(timespec="seconds")
        for k in kimlikler:
            if k:
                hafiza.pop(k, None)      # sona taşı (en yeni en sonda)
                hafiza[k] = an
        kayitlar = [{"id": k, "t": t} for k, t in hafiza.items()][-HAFIZA_AZAMI:]
        govde = {"aciklama": "montajci.py klip hafizasi — son 200 klip, 30 gun tekrar yok",
                 "klipler": kayitlar}
        if ek:
            govde.update(ek)
        gecici = HAFIZA_DOSYA.with_suffix(".json.tmp")
        gecici.write_text(json.dumps(govde, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(gecici, HAFIZA_DOSYA)
        return len(kayitlar)
    except Exception as h:
        print(f"  [hafıza] yazılamadı ({str(h)[:60]})", flush=True)
        return 0


def video_ici_isaretle(kimlik: str) -> None:
    if kimlik:
        _VIDEO_ICI.add(kimlik)


def video_ici_kullanildi_mi(kimlik: str) -> bool:
    return kimlik in _VIDEO_ICI


# --- Pexels aday listesi ----------------------------------------------------
def _rendition(v: dict) -> dict | None:
    """1080×1920'yi KARŞILAYAN EN KÜÇÜK dikey dosya; yoksa eldeki en büyüğü
    (24 Ağu kuralı — montajci.pexels_video_indir ile aynı)."""
    portre = [f for f in v.get("video_files", [])
              if f.get("width", 0) < f.get("height", 0) and f.get("link")]
    if not portre:
        return None
    yeterli = [f for f in portre if f.get("height", 0) >= HEDEF_YUKSEKLIK]
    return (min(yeterli, key=lambda f: f.get("height", 0)) if yeterli
            else max(portre, key=lambda f: f.get("height", 0)))


def _onizleme_url(v: dict) -> str:
    """Pexels'in videoyla birlikte verdiği önizleme karesi. `image` alanındaki
    sorgu dizgisi yatay kırpma ister (w=1200&h=630); onu atıp dikey küçük boy
    istiyoruz. Canlı deneme (19 Ara): images.pexels.com/videos/<id>/...jpg
    anahtarsız 200 dönüyor."""
    url = str(v.get("image") or "")
    if not url:
        resimler = v.get("video_pictures") or []
        if resimler:
            url = str(resimler[0].get("picture") or "")
    if not url:
        return ""
    taban = url.split("?", 1)[0]
    return taban + "?auto=compress&cs=tinysrgb&h=640"


def pexels_adaylar(sorgu: str, api_key: str, istek_yap, zaman_asimi: int = 30,
                   sayfa: int = ADAY_SAYFA) -> list[dict]:
    """Sorgu için Pexels aday listesi (ALAKA SIRASIYLA, indirme yok).
    `istek_yap` montajci'nin geçici-hata yeniden denemeli GET'idir.
    Dönen her aday: kimlik, link, boyut, sure, yazar, onizleme, sorgu, dev(4K mı)."""
    yanit = istek_yap(
        PEXELS_ARAMA_URL,
        params={"query": sorgu, "orientation": "portrait", "size": "medium",
                "per_page": sayfa},
        headers={"Authorization": api_key},
        timeout=zaman_asimi,
    )
    yanit.raise_for_status()
    adaylar: list[dict] = []
    for v in (yanit.json() or {}).get("videos") or []:
        secim = _rendition(v)
        if not secim or v.get("id") is None:
            continue
        adaylar.append({
            "kimlik": f"pexels:{v['id']}",
            "link": secim["link"],
            "boyut": (secim.get("width"), secim.get("height")),
            "sure": float(v.get("duration") or 0),
            "yazar": (v.get("user") or {}).get("name", "?"),
            "onizleme": _onizleme_url(v),
            "sorgu": sorgu,
            "dev": secim.get("height", 0) > AZAMI_YUKSEKLIK,
        })
    return adaylar


def adaylari_sirala(adaylar: list[dict], hafiza: dict[str, str],
                    asgari_sure: float = 0.0) -> tuple[list[dict], list[dict]]:
    """(taze, bayat) döndürür.
    taze  = bu videoda kullanılmamış + son 30 günde kullanılmamış adaylar,
            Pexels alaka sırası korunur; kısa (slot süresinden kısa → döngüye
            girer) ve 4K-only adaylar sona itilir.
    bayat = 30 gün içinde kullanılmış adaylar (aday kalmazsa yine kullanılır,
            en eski kullanılan önce). Bu videoda zaten kullanılan aday HİÇBİR
            listeye girmez."""
    taze, bayat = [], []
    for a in adaylar:
        if video_ici_kullanildi_mi(a["kimlik"]):
            continue
        (bayat if hafizada_taze_mi(a["kimlik"], hafiza) else taze).append(a)
    taze.sort(key=lambda a: (bool(a.get("dev")),
                             0 if a.get("sure", 0) >= asgari_sure else 1))
    bayat.sort(key=lambda a: hafiza.get(a["kimlik"], ""))
    return taze, bayat


# 19 Ara (denetim) — ÖNİZLEME DEVRE KESİCİSİ. Ölçüm (d_butce.py, sanal saat):
# önizleme CDN'i asılı kalınca aday başına 2×20 sn + 3 sn, 24 aday = ~17 dk.
# Art arda ONIZLEME_COKUK_ESIGI ağ hatasından sonra kalan önizlemeler atlanır
# (adaylar 'QC ölçülemedi' ile devam eder); bağlantı/okuma zaman aşımı (5, 15).
ONIZLEME_COKUK_ESIGI = 3
_ONIZLEME_ARDISIK_HATA = 0


def onizleme_sifirla() -> None:
    global _ONIZLEME_ARDISIK_HATA
    _ONIZLEME_ARDISIK_HATA = 0


def onizleme_indir(aday: dict, hedef: Path, istek_yap, zaman_asimi=(5, 15)) -> bool:
    """Adayın önizleme karesini indirir. Olmazsa False (aday yine kullanılabilir,
    yalnız vision/parlaklık ölçümü yapılamaz)."""
    global _ONIZLEME_ARDISIK_HATA
    url = aday.get("onizleme") or ""
    if not url:
        return False
    if _ONIZLEME_ARDISIK_HATA >= ONIZLEME_COKUK_ESIGI:
        return False
    try:
        y = istek_yap(url, timeout=zaman_asimi, _denemeler=2)
        y.raise_for_status()
        veri = y.content
        _ONIZLEME_ARDISIK_HATA = 0
        if not veri or len(veri) < 1500:
            return False
        hedef.write_bytes(veri)
        return True
    except Exception as h:
        try:
            import requests as _rq
            asili = isinstance(h, (_rq.Timeout, _rq.ConnectionError))
        except Exception:
            asili = True
        if not asili:       # 403/404 gibi kalıcı yanıt: CDN asılı değil, sayaç artmaz
            print(f"   ↳ önizleme alınamadı ({str(h)[:60]})", flush=True)
            return False
        _ONIZLEME_ARDISIK_HATA += 1
        print(f"   ↳ önizleme alınamadı ({str(h)[:60]})"
              + (f" → art arda {ONIZLEME_COKUK_ESIGI} hata, kalan önizlemeler atlanıyor"
                 if _ONIZLEME_ARDISIK_HATA == ONIZLEME_COKUK_ESIGI else ""), flush=True)
        return False


# --- Yedek sorgular ---------------------------------------------------------
_DOLGU = {
    "slow", "slowly", "motion", "slowmotion", "closeup", "close", "up", "close-up",
    "cinematic", "4k", "hd", "footage", "video", "shot", "of", "the", "a", "an",
    "in", "on", "at", "with", "and", "through", "over", "under", "into", "from",
    "soft", "gentle", "beautiful", "aerial", "timelapse", "time", "lapse", "macro",
    "vertical", "background", "scene", "view",
}


def sorgu_sadelestir(sorgu: str) -> str:
    """'tea cup steam slow' → 'tea cup'. Dolgu kelimeleri atılır, ilk iki içerik
    kelimesi kalır. Sonuç asıl sorguyla aynıysa boş döner (boşa arama olmasın)."""
    kelimeler = [k for k in re.split(r"[^A-Za-z]+", sorgu.lower()) if k]
    icerik = [k for k in kelimeler if k not in _DOLGU]
    sade = " ".join(icerik[:2]) if len(icerik) >= 2 else " ".join(icerik)
    if not sade or sade == " ".join(kelimeler):
        return ""
    return sade


# Konuya uygun genel "atmosfer" sorguları. Hepsi Pexels'in dikey video havuzunda
# bol sonuç veren, sakin/spiritüel bir videoda yadırgatmayan gerçek çekimler.
ATMOSFER = {
    "insan": ["woman face closeup calm", "man eyes closed portrait",
              "hands praying closeup", "person walking alone nature",
              "woman looking at horizon"],
    "doga": ["sunlight through trees", "calm lake morning mist", "ocean waves slow",
             "clouds moving sky", "mountain sunrise", "river flowing forest"],
    "isik": ["candle flame", "light rays window", "golden hour leaves",
             "sun reflection water", "lantern light night"],
}
_INSAN_IPUCU = {"man", "woman", "person", "people", "face", "eyes", "hand", "hands",
                "girl", "boy", "child", "monk", "dervish", "portrait", "silhouette",
                "walking", "sitting", "praying", "meditation", "meditating", "yoga",
                "crying", "smiling", "looking", "breathing", "sleeping", "waking"}
_ISIK_IPUCU = {"light", "candle", "flame", "fire", "sun", "sunrise", "sunset", "glow",
               "lantern", "lamp", "rays", "beam", "golden", "star", "stars", "moon"}


def atmosfer_sorgulari(sorgu: str, sira: int, hook: bool = False, adet: int = 2) -> list[str]:
    """Slot için `adet` genel atmosfer sorgusu. Hook'ta insan yakın planı önce
    (ölçüm: en çok izlenen 5 videonun 4'ü gerçek insanla açılıyor). Diğerlerinde
    asıl sorgunun türüne göre (insan / ışık / doğa), slot sırasıyla döndürülür —
    aynı videoda iki slot aynı atmosfer sorgusuna düşmesin."""
    kelimeler = set(re.split(r"[^a-z]+", sorgu.lower()))
    if hook or (kelimeler & _INSAN_IPUCU):
        tur = ["insan", "doga", "isik"]
    elif kelimeler & _ISIK_IPUCU:
        tur = ["isik", "doga", "insan"]
    else:
        tur = ["doga", "isik", "insan"]
    secilen: list[str] = []
    for i in range(adet):
        liste = ATMOSFER[tur[i % len(tur)]]
        secilen.append(liste[(sira + i) % len(liste)])
    return secilen


def gecici_jpg(onek: str = "aday_") -> Path:
    fd, yol = tempfile.mkstemp(prefix=onek, suffix=".jpg")
    os.close(fd)
    return Path(yol)
