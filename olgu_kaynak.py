# -*- coding: utf-8 -*-
"""
olgu_kaynak.py — Konu öğesinin KAYNAK DOĞRULUĞU (Gemini YOK).

# 19 Ara: NEDEN VAR (ölçüm: 1-18 Ara 72 koşu logu + haber_gecmisi.json)
#   - Senaryo yazarına yalnız başlık + URL metni gidiyordu; kaynak METNİ hiç verilmiyordu.
#   - haber_gecmisi.json'daki son 100 tr.wikipedia adresinin 52'si sayfa olarak çözülmüyor
#     (ör. 'Bilinçdçı_keşfi', 'REM_Uykusu', 'wiki_Kontrol') — adresleri model uyduruyor.
#   - "Mucizeler Kursu 56. Ders" 8 günde 5 videoda 5 FARKLI mesajla anlatıldı; gerçekte
#     56. ders 26-30. derslerin tekrarı. "Ders 137", "59. ders", "61. ders" de yanlış içerikle
#     geçti. Tao bölümleri (9/15/16/17/56) ise doğru çıktı.
#   Bu modül üç iş yapar, üçü de patlarsa konu ESKİSİ GİBİ (başlık + url) kalır:
#     1) atif_temizle: doğrulanmış tabloda olmayan ders/bölüm numarasını ve yılı başlıktan atar
#     2) vikipedi_dogrula: adresi Vikipedi REST ile yoklar (zaman aşımlı); yoksa URL boş kalır,
#        varsa sayfanın gerçek özetini döndürür
#     3) kb_parcasi_bul: repodaki bilgi bankasından (ARKETIPLER_KB.md, RUHUN_HARITASI_KB.md)
#        konuya uyan bölümü "kaynak_metin" olarak verir
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

KOK = Path(__file__).parent
KB_DOSYALARI = [KOK / "ARKETIPLER_KB.md", KOK / "RUHUN_HARITASI_KB.md"]

AG_ZAMAN_ASIMI = 6  # sn — Vikipedi yanıt vermezse koşu beklemesin
# Wikimedia kimliksiz istemcileri reddedebiliyor; kişisel bilgi içermeyen genel bir ad.
KULLANICI_AJANI = "konu-kaynak-dogrulama/1.0 (python-requests)"

# ── Doğrulanmış atıf tablosu ────────────────────────────────────────────────
# Yalnız burada OLAN numara konu başlığında/alanında kalabilir. Tao Te Ching bölümleri
# yaygın çevirilerde ortak olan ana imgeleriyle yazıldı (19 Ara teşhisinde 9/15/16/17/56
# logdaki kullanımlarıyla doğru bulundu). Mucizeler Kursu için tablo BİLEREK boş:
# ders numarası doğrulanmadan yazılmaz; fikir numarasız anlatılır.
DOGRULANMIS_ATIF: dict[str, dict] = {
    "lao-tzu": {
        "eser": "Tao Te Ching",
        "birim": "bölüm",
        "liste": {
            1: "adlandırılabilen yol kalıcı yol değildir",
            8: "en yüksek iyilik su gibidir; herkese yarar, alçak yerde durur",
            9: "kabı ağzına kadar doldurmaktansa zamanında durmak; iş bitince geri çekilmek",
            11: "tekerleği, çömleği, odayı işe yarar kılan içlerindeki boşluktur",
            12: "beş renk gözü kör eder, beş ses kulağı sağır eder",
            15: "çamurlu su durulana kadar kim bekleyebilir",
            16: "boşluğa var, dinginliği koru; her şey köküne döner",
            17: "en iyi yönetici, varlığı zar zor bilinendir",
            22: "eğilen bütün kalır, bükülen doğrulur",
            24: "parmak ucunda duran sağlam duramaz",
            33: "başkasını bilen akıllıdır, kendini bilen aydınlanmıştır",
            43: "dünyanın en yumuşağı en sertini aşar",
            44: "yetinmeyi bilen utanç görmez, durmayı bilen tehlikeye düşmez",
            48: "öğrenmede her gün eklenir, Tao'da her gün bırakılır",
            56: "bilen konuşmaz, konuşan bilmez",
            63: "zor işe kolayken, büyük işe küçükken başla",
            64: "bin fersahlık yolculuk ayağının altındaki yerden başlar",
            66: "nehirler ve denizler aşağıda durdukları için vadilerin kralıdır",
            67: "üç hazine: şefkat, tutumluluk, öne geçmeye cüret etmemek",
            76: "canlı olan yumuşak ve esnektir, ölü olan katı ve serttir",
            78: "sudan yumuşak bir şey yoktur ama serti aşındırmada onu geçen olmaz",
            81: "doğru sözler süslü değildir, süslü sözler doğru değildir",
        },
    },
}

# "56. Ders", "15. Bölümü", "16. Bölüm'ün" — sıra noktası ŞART ("hayatın 3 dersi" liste
# başlığıdır, atıf değildir; ona dokunulmaz).
_NO_ONCE = re.compile(r"\b(\d{1,3})\s*\.\s*(ders|bölüm|sure|ayet|kitap|kitab)\w*(['’]\w+)?",
                      re.IGNORECASE)
_NO_SONRA = re.compile(r"\b(ders|bölüm|lesson|chapter)\s*(\d{1,3})\b", re.IGNORECASE)
_YIL = re.compile(r"\b(1[0-9]{3}|20[0-2][0-9])\s*(['’]\w+|yılında|yılı|tarihli|yılındaki)?", re.IGNORECASE)


def atif_temizle(baslik: str, dusunur: str = "") -> tuple[str, dict | None, bool]:
    """Başlıktaki ders/bölüm numarası ve yıl doğrulanmış tabloda yoksa ATILIR.

    Döner: (temiz başlık, doğrulanmış atıf | None, değişti mi)
      "Mucizeler Kursu 56. Ders: zihni özgürleştirir" → "Mucizeler Kursu: zihni özgürleştirir"
      "Tao Te Ching'in 15. Bölümü: durgunluğun gücü"  → aynen kalır + atıf {bolum: 15, ...}
    """
    if not baslik:
        return baslik, None, False
    tablo = DOGRULANMIS_ATIF.get(dusunur or "", {})
    atif = None
    yeni = baslik

    def _degerlendir(m: re.Match, no: int) -> str:
        nonlocal atif
        if no in tablo.get("liste", {}):
            atif = {"eser": tablo["eser"], "birim": tablo["birim"], "no": no,
                    "ana_imge": tablo["liste"][no]}
            return m.group(0)
        return ""

    yeni = _NO_ONCE.sub(lambda m: _degerlendir(m, int(m.group(1))), yeni)
    yeni = _NO_SONRA.sub(lambda m: _degerlendir(m, int(m.group(2))), yeni)
    yeni = _YIL.sub("", yeni)   # yıl hiçbir tabloyla doğrulanmıyor → başlıkta durmaz
    if yeni != baslik:
        yeni = re.sub(r"['’](in|ın|un|ün|nin|nın|nun|nün)\s*(?=[:\-–—,]|$)", "", yeni)
        yeni = re.sub(r"\s+(ve|ile|de|da)\s*(?=[:\-–—,])", "", yeni)
        yeni = re.sub(r"\s{2,}", " ", yeni)
        yeni = re.sub(r"\s+([:,.;?!])", r"\1", yeni)
        yeni = re.sub(r"^[\s:,\-–—]+|[\s:,\-–—]+$", "", yeni)
        yeni = re.sub(r":\s*:", ":", yeni)
    return yeni, atif, yeni != baslik


# ── Vikipedi doğrulama ──────────────────────────────────────────────────────
def _vikipedi_parcala(url: str) -> tuple[str, str] | None:
    """URL → (dil, sayfa başlığı). Vikipedi adresi değilse ya da bozuksa None."""
    if not url:
        return None
    if "://" not in url:
        url = "https://" + url
    try:
        p = urlparse(url)
    except ValueError:
        return None
    m = re.match(r"^([a-z]{2,3})\.(?:m\.)?wikipedia\.org$", (p.netloc or "").lower())
    if not m or not p.path.startswith("/wiki/"):
        return None
    baslik = unquote(p.path[len("/wiki/"):]).strip()
    if not baslik or baslik.startswith(("Special:", "Özel:")):
        return None
    return m.group(1), baslik


def vikipedi_dogrula(url: str, zaman_asimi: float = AG_ZAMAN_ASIMI, oturum=None) -> dict:
    """Adresi Vikipedi REST özet ucuyla yokla.

    Döner: {"durum": "var" | "yok" | "ag-hatasi" | "vikipedi-degil", "url": str, "ozet": str}
      var        → url = sayfanın kanonik adresi, ozet = sayfanın gerçek ilk paragrafı
      yok        → sayfa yok / anlam ayrımı sayfası → url boş
      ag-hatasi  → doğrulanamadı (zaman aşımı vb.) → url boş (karar çağırana ait)
    """
    parca = _vikipedi_parcala(url)
    if not parca:
        return {"durum": "vikipedi-degil" if url and "wikipedia" not in url else "yok",
                "url": "", "ozet": ""}
    dil, baslik = parca
    uc = (f"https://{dil}.wikipedia.org/api/rest_v1/page/summary/"
          f"{quote(baslik.replace(' ', '_'), safe='')}?redirect=true")
    try:
        if oturum is None:
            import requests as oturum  # yerel ad: test stub'ı da aynı arayüzü verir
        yanit = oturum.get(uc, timeout=zaman_asimi,
                           headers={"User-Agent": KULLANICI_AJANI, "Accept": "application/json"})
        kod = getattr(yanit, "status_code", 0)
        if kod == 404:
            return {"durum": "yok", "url": "", "ozet": ""}
        if kod != 200:
            return {"durum": "ag-hatasi", "url": "", "ozet": ""}
        veri = yanit.json()
    except Exception:
        return {"durum": "ag-hatasi", "url": "", "ozet": ""}
    if not isinstance(veri, dict) or veri.get("type") in ("disambiguation", "no-extract") \
            or "not_found" in str(veri.get("type", "")):
        return {"durum": "yok", "url": "", "ozet": ""}
    kanonik = ((veri.get("content_urls") or {}).get("desktop") or {}).get("page") \
        or f"https://{dil}.wikipedia.org/wiki/{quote(baslik.replace(' ', '_'))}"
    ozet = re.sub(r"\s+", " ", (veri.get("extract") or "")).strip()
    return {"durum": "var", "url": kanonik, "ozet": ozet[:600]}


# ── Bilgi bankası (repodaki .md dosyaları) ──────────────────────────────────
_kb_onbellek: list[dict] | None = None


def kb_parcalari() -> list[dict]:
    """KB dosyalarını bölüm ve numaralı konu parçalarına ayır: [{baslik, metin, dosya}]."""
    global _kb_onbellek
    if _kb_onbellek is not None:
        return _kb_onbellek
    parcalar: list[dict] = []
    for yol in KB_DOSYALARI:
        try:
            satirlar = yol.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        baslik, govde = "", []

        def _kapat():
            metin = " ".join(x.strip() for x in govde if x.strip())
            if baslik and len(metin) > 60:
                parcalar.append({"baslik": baslik, "metin": metin, "dosya": yol.name})

        for s in satirlar:
            m_bolum = re.match(r"^#{2,3}\s+(.*)", s)
            m_konu = re.match(r"^\d+\.\s+\*\*(.+?)\*\*\s*[—-]\s*(.*)", s)
            if m_bolum:
                _kapat()
                baslik, govde = m_bolum.group(1).strip(), []
            elif m_konu:
                metin = re.sub(r"\(Çerçeve:[^)]*\)", "", m_konu.group(2)).strip()
                parcalar.append({"baslik": m_konu.group(1).strip(), "metin": metin,
                                 "dosya": yol.name})
            elif baslik and not s.startswith("#") and not s.startswith("_") \
                    and not s.lower().startswith(("ana kavramlar:", "kaynak:")):
                govde.append(s)
        _kapat()
    _kb_onbellek = parcalar
    return parcalar


_KB_KAVRAMLAR = ("gölge", "persona", "maske", "anima", "animus", "arketip", "mandala", "kompleks",
                 "bireyleşme", "kendilik", "benlik", "rüya", "senkronisite", "eşzamanlılık",
                 "sinkronisite", "libido", "bilinçdışı", "yansıtma")


def kb_parcasi_bul(sorgu: str, azami: int = 700, asgari_ortak: int = 2, adet: int = 2) -> str:
    """Sorguya (başlık + varsa kaynak metni) en çok uyan en fazla `adet` KB parçası;
    yeterince uymuyorsa ''. Eşleşme Türkçe-güvenli köklerle (konu_defteri.kokler).
    Kavram adı (gölge, persona, mandala…) hem sorguda hem parça başlığında geçiyorsa öne alınır."""
    try:
        import konu_defteri as kd
    except Exception:
        return ""
    kavram = {kd._kok(w) for k in _KB_KAVRAMLAR for w in kd.sozcukler(k)}
    sk = set(kd.kokler(sorgu)) | ({kd._kok(w) for w in kd.sozcukler(sorgu)} & kavram)
    if not sk:
        return ""
    es = {"sink", "eşza", "senk"}          # sinkronisite = eşzamanlılık = senkronisite
    if sk & es:
        sk |= es
    puanli = []
    for sira, p in enumerate(kb_parcalari()):
        bk = set(kd.kokler(p["baslik"])) | ({kd._kok(w) for w in kd.sozcukler(p["baslik"])} & kavram)
        mk = set(kd.kokler(p["metin"])) | ({kd._kok(w) for w in kd.sozcukler(p["metin"])} & kavram)
        ortak_b, ortak_m = sk & bk, sk & mk
        if len(ortak_b | ortak_m) < asgari_ortak:
            continue
        puan = 3.0 * len(ortak_b & kavram) + 2.0 * len(ortak_b) + len(ortak_m) + len(ortak_m & kavram)
        puanli.append((-puan, sira, p))
    if not puanli:
        return ""
    puanli.sort(key=lambda x: x[:2])
    secilen, toplam = [], 0
    for _puan, _sira, p in puanli[:adet]:
        metin = f"{p['baslik']}: {p['metin']}"
        if secilen and toplam + len(metin) > azami:
            break
        if len(metin) > azami:
            metin = metin[:azami].rsplit(" ", 1)[0] + "…"
        secilen.append(metin)
        toplam += len(metin)
    return " ".join(secilen)


ATIF_KURALI = ("Yıl, eser adı, ders/bölüm numarası ve alıntı YALNIZ 'kaynak_metin' alanında "
               "geçiyorsa kullanılabilir; orada yoksa yazılmaz, fikir atıfsız anlatılır.")


def zenginlestir(haber: dict, ag: bool = True, oturum=None) -> dict:
    """Konu öğesine kaynak alanlarını ekle. Her adım ayrı ayrı fail-soft; hata olursa
    öğe o adım uygulanmamış haliyle döner. 'baslik' ve 'url' anahtarları HER ZAMAN kalır
    (seslendirici haber['url'] okuyor; boş dize geçerli)."""
    h = dict(haber)
    h.setdefault("url", "")
    try:
        import konu_defteri as kd
        if not h.get("dusunur"):
            d, g = kd.dusunur_bul(h.get("baslik", ""))
            h["dusunur"], h["gelenek"] = d, h.get("gelenek") or g
        if not h.get("temalar"):
            h["temalar"] = sorted(kd.tema_bul(h.get("baslik", "") + " " + str(h.get("ozet", ""))))
        if not h.get("baslik_kalibi"):
            h["baslik_kalibi"] = kd.kalip_bul(h.get("baslik", ""))
    except Exception as hata:
        print(f"[olgu] düşünür/tema tespiti atlandı: {str(hata)[:80]}")

    # 1) Doğrulanmamış ders/bölüm numarası ve yıl başlıkta kalmaz
    #    Ham değerler `_ham` SÖZLÜĞÜNDE saklanır (dize alanı DEĞİL): seslendirici
    #    haberler.json öğesinin dize alanlarını "güvenilir konu verisi" sayıyor; ham
    #    başlık dize olarak dursaydı atılan numara yeniden meşrulaşırdı.
    try:
        if h.get("kaynak") != "konu-havuzu":
            temiz, atif, degisti = atif_temizle(h.get("baslik", ""), h.get("dusunur", ""))
            if degisti and len(temiz) >= 12:
                print(f"[olgu] doğrulanmamış numara/yıl başlıktan çıkarıldı: "
                      f"{h['baslik'][:60]} → {temiz[:60]}")
                h.setdefault("_ham", {})["baslik"] = h["baslik"]
                h["baslik"] = temiz
            if atif and not h.get("atif"):
                h["atif"] = atif
                # Doğrulanmış numara senaryoya kaynak_metin üzerinden gider
                satir = f"{atif['eser']} {atif['no']}. {atif['birim']}: {atif['ana_imge']}."
                if satir not in str(h.get("kaynak_metin", "")):
                    h["kaynak_metin"] = (str(h.get("kaynak_metin", "")).strip() + " " + satir).strip()
    except Exception as hata:
        print(f"[olgu] atıf temizliği atlandı: {str(hata)[:80]}")

    # 2) Bilgi bankası parçası (Jung konuları ve manuel kuyruk konuları için)
    #    Modelin yazdığı "ozet" kaynak_metin YAPILMAZ: modelin hafızası kaynak değildir.
    try:
        sorgu = f"{h.get('baslik', '')} {h.get('ozet', '')} {str(h.get('kaynak_metin', ''))[:400]}"
        jung_mu = h.get("dusunur") == "jung" or str(h.get("kaynak", "")).startswith("manuel-")
        if jung_mu:
            kb = kb_parcasi_bul(sorgu)
            if kb and kb not in str(h.get("kaynak_metin", "")):
                h["kaynak_metin"] = (str(h.get("kaynak_metin", "")).strip() + " " + kb).strip()
                h["kaynak_metin_kb"] = True
    except Exception as hata:
        print(f"[olgu] bilgi bankası eşlemesi atlandı: {str(hata)[:80]}")

    # 3) Vikipedi adresi: var mı? Yoksa URL'siz bırak; varsa gerçek özeti ekle.
    #    Havuz konularının adresi havuz yazılırken doğrulandı → koşuda yeniden yoklanmaz
    #    (gereksiz ağ çağrısı; Vikipedi sık istekte 429 veriyor).
    try:
        havuzdan = h.get("kaynak") == "konu-havuzu" and bool(h.get("url_dogrulandi"))
        if ag and h.get("url") and not havuzdan:
            sonuc = vikipedi_dogrula(h["url"], oturum=oturum)
            if sonuc["durum"] == "var":
                h["url"], h["url_dogrulandi"] = sonuc["url"], True
                if sonuc["ozet"]:
                    # 19 Ara (denetim): özet artık kaynak_metin'e YAZILMAZ. Biyografi girişi
                    # ("Mevlânâ … 13. yüzyılda yaşamış …") seslendiricide "düşünceyi buradan
                    # al" diye veriliyordu, oysa başlıktaki fikir orada yok. Yalnız
                    # 'vikipedi_ozet' alanında kalır; seslendirici onu ARKA PLAN diye verir.
                    h["vikipedi_ozet"] = sonuc["ozet"]
            elif sonuc["durum"] in ("yok", "ag-hatasi"):
                # yok → sayfa yok; ag-hatasi → doğrulanamadı. İkisinde de model üretimi
                # adres "kaynak" diye verilmez.
                neden = "Vikipedi'de yok" if sonuc["durum"] == "yok" else "Vikipedi yoklanamadı"
                print(f"[olgu] {neden} → URL'siz bırakıldı: {h['url'][:90]}")
                h.setdefault("_ham", {})["url"] = h["url"]
                h["url"], h["url_dogrulandi"] = "", False
            elif sonuc["durum"] == "vikipedi-degil":
                h["url_dogrulandi"] = False
        elif not h.get("url"):
            h["url_dogrulandi"] = False
    except Exception as hata:
        print(f"[olgu] URL doğrulaması atlandı: {str(hata)[:80]}")

    try:
        if h.get("dusunur") and not h.get("dusunur_adi"):
            import konu_defteri as kd
            h["dusunur_adi"] = kd.dusunur_adi(h["dusunur"])
    except Exception:
        pass
    h["atif_kurali"] = ATIF_KURALI
    return h
