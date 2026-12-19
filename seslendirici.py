"""
seslendirici.py — YouTube Shorts Seslendirme Üreticisi

Akış:
    1) haberler.json içindeki ilk haberi okur
    2) Gemini ile çarpıcı bir TÜRKÇE Shorts senaryosu üretir
    3) Senaryoyu bridge.metin_onay_iste() ile denetler — REVIZE varsa
       revize edilmiş sürümü kullanır
    4) edge-tts (en-US-AriaNeural, sweet tone) ile MP3 dosyasına seslendirir
    5) Hem .txt (metin) hem .mp3 (ses) çıktısı verir

Çıktı klasörü: ses_ciktilari/
    senaryo_<damga>.txt
    seslendirme_<damga>.mp3
"""

import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

import edge_tts

import bridge


KAYNAK_DOSYA = Path(__file__).parent / "haberler.json"
CIKTI_KLASORU = Path(__file__).parent / "ses_ciktilari"

SES = "tr-TR-EmelNeural"          # Türkçe kadın sıcak ses (Akasha — kadın sahibi)
SES_IKINCI = "tr-TR-AhmetNeural"  # Türkçe erkek ses (dialog için)
HIZ = "-14%"       # Sakin/derin spiritüel ton — Emre "B" örneğini seçti (26 Haz)
PERDE = "-4Hz"     # Hafif kalın/sıcak → daha az dijital, daha doğal
SES_SEVIYESI = "+0%"

# 🔒 SES KİLİDİ (30 Ağu 2026 — Emre: "eski sesi devam ettir bozma")
# Akasha'nın ONAYLI sesi: Gemini TTS **Leda**. edge-tts Emel yalnızca acil yedektir
# (1 Ağu'da Emel sesli İkarus kopyaları bu yüzden gizlendi). Yedeğe düşülürse
# gemini_tts.py bayrak yazar, workflow issue açar — sessiz düşüş YOK.
SES_KILIDI = {"ses": "tr-TR-EmelNeural", "hiz": "-14%", "perde": "-4Hz", "seviye": "+0%"}


def _ses_kilidini_dogrula() -> None:
    simdiki = {"ses": SES, "hiz": HIZ, "perde": PERDE, "seviye": SES_SEVIYESI}
    if simdiki != SES_KILIDI:
        fark = {k: (SES_KILIDI[k], simdiki[k]) for k in SES_KILIDI if SES_KILIDI[k] != simdiki[k]}
        raise SystemExit("🔒 SES KİLİDİ TUTMADI — yayın durduruldu.\n"
                         f"   onaylı → şimdiki: {fark}\n"
                         "   Ses değişikliği Emre onayı ister.")
    print(f"[seslendirici] 🔒 ses kilidi OK — yedek {SES} · hız {HIZ} · perde {PERDE} "
          f"(ana ses Leda)", flush=True)

# FAZ 8: Çarşamba (haftada 1) → dialog formatı dene
DIALOG_GUN = -1  # 9 Tem KAPALI: dialog iki-sesli edge-tts'e zorluyor, Leda kalitesini düşürüyordu

# 19 Ara: SENARYO PROMPTU YENİDEN YAZILDI. Ölçüm (1-18 Ara, 72 final senaryo +
# 80 videonun süresi):
#   · açılışın ilk 3 kelimesi kaynak adı 57/72; açılış medyan 9 kelime ≈ 6 sn;
#     izleyici ortalama 4,6 sn izliyor → ilk cümle bitmeden çıkıyor.
#     Eski promptun üç HOOK örneğinin ÜÇÜ DE kaynak adıyla başlıyordu.
#   · eski örnek cümlelerin birebir kopyası 21/72 (yedek modelde %45):
#     "Bu sana da oldu mu?" 7, "İçinden geçen ilk kelime ne?" 6,
#     "Belki de aradığın…" 9, "Yolun aydın olsun" 5 → sabit PAYOFF ve SON CÜMLE
#     örnekleri SİLİNDİ; yerine videodan videoya dönen 5 anlatı iskeleti geldi.
#   · "Mümkünse SOMUT bir yıl/alıntı (Jung 1916, ACIM Ders 137, Tao Bölüm 8) —
#     güven inşa eder" satırı uydurma atıfın KAYNAĞIYDI: çıktılarda "1916" iki
#     kez (biri var olmayan eser adıyla), "Ders 137" birebir çıktı. SİLİNDİ.
#   · "60-80 kelime" (sistem) ile "58-64" (kullanıcı) çelişiyordu; gerçekleşen
#     medyan 52 kelime = 34,7 sn (Leda 89 kelime/dk). Tek hedef: {hedef} kelime.
# Eski prompt metninden KORUNAN not (9 Tem 2026 kanal verisi): "KISA = YÜKSEK
# RETENTION — Cosmos 60-75 kelime = %65 retention; uzun videolar retention'ı
# düşürüp Shorts feed dağıtımını kesiyor — TC 47-60sn videolarla çöktü."
# Örnek cümleler «…» içinde ve PROMPT_ORNEK_CUMLELERI listesinde tutulur;
# hook_predictor.sablon_kapisi bunların senaryoya girmesini YAKALAR.
PROMPT_ORNEK_CUMLELERI = [
    "Gece üçte yine uyandın.",
    "Kime kızıyorsun en çok?",
    "Omuzların yine kulaklarında.",
]

SENARYO_SISTEM_PROMPTU = """Türkçe spiritüel/Jung-vari farkındalık YouTube Shorts
anlatıcısısın — kanal: **Aydınlanmanın Doruk Noktası** (@akashainme).
İşin RETENTION — video ilk 2 saniyede yaşar ya da ölür.
İzleyici "vay bu ben" diye hissetmeli.

═══ KURAL #0 — KAYNAK SADAKATİ (en üst kural) ═══
Yalnız EMİN olduğun şeyi söyle. Ne mesajı ne yazarı ne de kavramı çarpıt.
- Sana KAYNAK METİN verildiyse düşünceyi ONDAN al, kendi sözlerinle anlat.
- Yıl, ders/bölüm/sure/ayet NUMARASI ve kitap/eser ADI: KAYNAK METİN'de AYNEN
  geçmiyorsa YAZMA. Sayı ve eser adı uydurmak yerine düşüncenin kendisini anlat
  ("Jung buna gölge der" yeter; "Jung şu yıl şu kitabında" DEME).
- Düşünürün ya da geleneğin ADINI anabilirsin (Jung, Lao Tzu, Mevlânâ,
  Mucizeler Kursu). Tırnak içinde "birebir alıntı" UYDURMA.
- Sahte alıntı, uydurma yazar, abartı sayı YOK.

DİL: Sade, temiz, akıcı **TÜRKÇE**. Yabancı sözcük asgari. Yazım hatasız.

TON: Sakin, derin, bilge — bağırmayan. Yunus Emre + Mevlana tonu.
"Sen" hitabı (yumuşak), asla "siz". Klişe motivasyon DEĞİL.

═══ UZUNLUK: TOPLAM {hedef} KELİME (≈ 32-36 sn; anlatıcı YAVAŞ okur) ═══
🔴 KISA = YÜKSEK RETENTION. 5-6 kısa cümle. Her kelime saysın.

═══ AÇILIŞ (1. cümle) — EN ÇOK 5 KELİME ═══
- İzleyicinin ŞU AN bedeninde ya da hayatında HİSSETTİĞİ bir ana dokun
  ya da ona kısa bir soru sor. "Sen" diliyle, TAM bir cümle.
- 1. cümlede düşünür / kitap / gelenek ADI YOK. "…'e göre", "der ki",
  "bölümünde", "dersinde" YOK. Kaynak adı EN ERKEN 2. cümlede gelir.
- Yalnız UZUNLUK ve YÖN örneği (konuları farklı — bunları ya da benzerlerini
  ASLA yazma, kendi konuna özgü yenisini kur):
      «Gece üçte yine uyandın.»   «Kime kızıyorsun en çok?»
      «Omuzların yine kulaklarında.»
- YASAK açılışlar (AI sinyali):
     "Biliyor muydun..." / "Hiç düşündün mü..." / "Bir gün..." / "Bugün sana..."

═══ BU VİDEONUN ANLATI İSKELETİ (cümle sırası) ═══
{iskelet}
── DÖNGÜ KURALI: bitiş "veda" hissi vermesin — video başa sardığında akış
   doğal dursun (kesintisiz döngü = tekrar izleme = algoritma sinyali).
{kullanilmis}
YASAK:
- "Şimdi sana harika bir sır vereceğim" (reklamcı dil)
- "Hayat bir yolculuktur" (klişe)
- "Beynimizin %10'u" (pop-bilim yalan)
- 'Like', 'paylaş', "yorum yap/yorumlara yaz" KELİMELERİ (soru sorabilirsin — komut verme)
- Kalıp cümleler: "Bu sana da oldu mu", "İçinden geçen ilk kelime",
  "Belki de aradığın", "Yolun aydın olsun", "Sen en çok …?" diye başlayan
  kapanış, "fısıldar"
- "aslında" en çok 1 kez; "X değil, Y" karşıtlığı en çok 1 kez
- # hashtag, emoji (senaryo metninde)

Kısıt:
- Toplam: {hedef} kelime (kapanış dahil). {azami}'i geçme. 🔴 KISA TUT (retention).
- Kısa cümleler, konuşma ritmi.
- Sadece konuşulan metni çıktı ver — başlık yok, etiket yok, tırnak yok,
  madde işareti yok, açıklama yok.
"""


# 19 Ara: 5 ANLATI İSKELETİ — videodan videoya SIRAYLA döner (son kullanılan
# senaryo_durum.json'da). Eski tek yapı (HOOK-TURN-CONTEXT-PAYOFF-SORU) her
# videoyu aynı kalıba döküyordu: kapanışın 65/72'si soru, en sık başlangıçlar
# "Sen en…" 9, "Bu sana…" 8, "Şu an…" 6. Artık kapanış TÜRÜ iskelete bağlı ve
# sablon_kapisi "soru / soru değil" kuralını denetliyor.
ANLATI_ISKELETLERI = [
    {"ad": "his-ad-neden", "kapanis": "soru", "tarif": (
        "1) AÇILIŞ: bedende ya da gün içinde hissedilen tek bir AN.\n"
        "2) ADINI KOY: bu hissi kaynağın nasıl adlandırdığını söyle (kaynak adı burada).\n"
        "3) NEDEN: neden olduğunu TEK somut gündelik örnekle aç.\n"
        "4) DÖNÜŞ: izleyicinin bakışını çeviren kısa cümle.\n"
        "5) KAPANIŞ (en çok 8 kelime): bu videonun imgesini içeren, anında\n"
        "   cevaplanır TEK somut SORU. Genel soru (\"sen ne düşünüyorsun\") olmaz.")},
    {"ad": "soru-cevap-dongu", "kapanis": "soru_degil", "tarif": (
        "1) AÇILIŞ: izleyiciye kısa bir SORU.\n"
        "2) KAYNAĞIN CEVABI: kaynağın bu soruya verdiği beklenmedik cevap (kaynak adı burada).\n"
        "3) SAHNE: gündelik hayattan tek bir örnek.\n"
        "4) DERİNLEŞ: örneğin altındaki asıl mesele.\n"
        "5) KAPANIŞ (en çok 8 kelime): SORU DEĞİL. Açılıştaki soruyu yanıtlayan kısa,\n"
        "   net bir hüküm — video başa sardığında açılış sorusu yeni anlam kazansın.")},
    {"ad": "yanlis-inanc", "kapanis": "soru", "tarif": (
        "1) AÇILIŞ: izleyicinin doğru sandığı bir şeyi kısa bir hükümle sars.\n"
        "2) KAYNAK: kaynağın buna bakışı (kaynak adı burada).\n"
        "3) KANIT: izleyicinin kendi hayatından tanıyacağı tek bir an.\n"
        "4) SONUÇ: yanlış inancın yerine konan sade gerçek.\n"
        "5) KAPANIŞ (en çok 8 kelime): İKİ SEÇENEKLİ somut soru (\"… mı, … mı?\").")},
    {"ad": "mini-sahne", "kapanis": "soru_degil", "tarif": (
        "1) AÇILIŞ: tek karelik somut SAHNE (yer, zaman ya da nesne).\n"
        "2) SAHNEYİ SÜRDÜR: o anda içinden geçen duygu.\n"
        "3) KAYNAK: kaynağın bu sahneye söylediği (kaynak adı burada).\n"
        "4) DÖNÜŞ: sahnenin anlamını değiştiren cümle.\n"
        "5) KAPANIŞ (en çok 8 kelime): SORU DEĞİL. İzleyicinin bugün deneyebileceği\n"
        "   TEK küçük eylem, yumuşak bir davetle.")},
    {"ad": "cesur-iddia", "kapanis": "soru_degil", "tarif": (
        "1) AÇILIŞ: izleyiciye dair kısa, cesur bir İDDİA.\n"
        "2) KAYNAK: bunu kim, neden söyler (kaynak adı burada).\n"
        "3) İNCELİK: \"ama\" ile gelen bir istisna ya da derinlik.\n"
        "4) İZLEYİCİYE ÇEVİR: bu onun hayatında nerede görünür.\n"
        "5) KAPANIŞ (en çok 8 kelime): SORU DEĞİL. Bu videonun imgesiyle kurulmuş,\n"
        "   sıcak ve ÖZGÜN bir takip çağrısı (\"abone ol\" ya da \"takip et\" geçsin;\n"
        "   hazır kalıp cümle kullanma).")},
]

# 19 Ara: state. Dosya repo kökünde; kalıcı olması için state_push.sh'ın
# `git add` listesine eklenmesi gerekir (yayın paketine istek). Eklenmezse de
# hat ÇALIŞIR: iskelet sırası yuklemeler.json'daki video sayısından türetilir
# (o dosya her koşuda commit ediliyor), yalnız "son açılış/kapanış" hafızası olmaz.
DURUM_DOSYASI = Path(__file__).parent / "senaryo_durum.json"
_YUKLEME_LOGU = Path(__file__).parent / "yuklemeler.json"
DURUM_HAFIZA = 20          # kaç videonun açılış/kapanışı saklanır
PROMPT_HAFIZA = 8          # bunların kaçı "kullanma" diye prompta girer


def _yukleme_sayisi() -> int:
    try:
        v = json.loads(_YUKLEME_LOGU.read_text(encoding="utf-8"))
        if isinstance(v, dict):
            v = v.get("yuklemeler") or v.get("videolar") or []
        return len(v)
    except Exception:
        return 0


def _durum_oku() -> dict:
    try:
        d = json.loads(DURUM_DOSYASI.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            return d
    except Exception:
        pass
    return {}


def _iskelet_sec(durum: dict) -> int:
    """Sıradaki iskeletin indeksi. State taze ise (son yazıldığı andan beri en
    çok 1 video yüklenmiş) son kullanılanın bir sonrası; state yoksa ya da
    BAYATSA (commit edilmiyor demektir) yükleme sayısı mod N — böylece state
    hiç kalıcılaşmasa bile iskelet videodan videoya döner."""
    n = len(ANLATI_ISKELETLERI)
    sayi = _yukleme_sayisi()
    try:
        son = int(durum["son_iskelet"])
        yazildigi = int(durum.get("yukleme_sayisi", -99))
        if 0 <= sayi - yazildigi <= 1:
            return (son + 1) % n
    except Exception:
        pass
    return sayi % n


def _durum_kaydet(iskelet_idx: int, senaryo: str) -> None:
    """Başarılı seslendirmeden SONRA çağrılır. Hata yutulur (fail-soft)."""
    try:
        import hook_predictor as _hp
        d = _durum_oku()
        ac = [x for x in d.get("son_acilislar", []) if isinstance(x, str)]
        ka = [x for x in d.get("son_kapanislar", []) if isinstance(x, str)]
        ac.append(_hp.ilk_cumle(senaryo))
        ka.append(_hp.son_cumle(senaryo))
        d.update({
            "son_iskelet": int(iskelet_idx),
            "son_iskelet_adi": ANLATI_ISKELETLERI[iskelet_idx]["ad"],
            "yukleme_sayisi": _yukleme_sayisi(),
            "guncelleme": datetime.utcnow().isoformat(timespec="seconds") + "Z",
            "son_acilislar": ac[-DURUM_HAFIZA:],
            "son_kapanislar": ka[-DURUM_HAFIZA:],
        })
        DURUM_DOSYASI.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n",
                                 encoding="utf-8")
    except Exception as h:
        print(f"[seslendirici] senaryo durumu yazılamadı: {str(h)[:80]}", flush=True)


def _sistem_promptu(iskelet_idx: int, durum: dict, hedef: str, azami: int) -> str:
    isk = ANLATI_ISKELETLERI[iskelet_idx]
    ac = [x for x in durum.get("son_acilislar", []) if isinstance(x, str) and x][-PROMPT_HAFIZA:]
    ka = [x for x in durum.get("son_kapanislar", []) if isinstance(x, str) and x][-PROMPT_HAFIZA:]
    kullanilmis = ""
    if ac or ka:
        kullanilmis = ("\n═══ SON VİDEOLARDA KULLANILDI — bunları ve benzerlerini KULLANMA ═══\n"
                       + ("Açılışlar: " + " | ".join(ac) + "\n" if ac else "")
                       + ("Kapanışlar: " + " | ".join(ka) + "\n" if ka else ""))
    return (SENARYO_SISTEM_PROMPTU
            .replace("{iskelet}", isk["tarif"])
            .replace("{kullanilmis}", kullanilmis)
            .replace("{hedef}", hedef)
            .replace("{azami}", str(azami)))


# 19 Ara: KAYNAK METİN. Senaryo yazarına şimdiye kadar yalnız başlık + URL
# gidiyordu (URL'lerin 52/100'ü Vikipedi'de yok) → model atıfı hafızadan
# uyduruyordu. Repodaki iki bilgi bankası (Jung) hiçbir kodda okunmuyordu.
# Artık: haberler.json öğesinde "kaynak_metin" varsa O kullanılır (konu paketi
# yazabilir); yoksa konu Jung alanındaysa KB'den en çok örtüşen parça verilir.
_KB_DOSYALARI = ("ARKETIPLER_KB.md", "RUHUN_HARITASI_KB.md")
_KB_TETIK = ("jung", "golge", "persona", "anima", "animus", "arketip", "bilinc",
             "bireyles", "mandala", "senkron", "sinkron", "eszaman", "tesaduf",
             "kompleks", "kendilik", "benlik", "libido", "trickster", "hilebaz",
             "ic cocuk", "icindeki cocuk", "yansitma", "maske")
_KB_ESANLAM = {"sinkr": "senkr", "eszam": "senkr", "tesad": "senkr",
               "bilin": "bilin", "maske": "perso", "yansi": "golge",
               "karan": "golge", "kusur": "golge", "ofke": "golge"}
_KB_DURAK = {"jung", "jungun", "junga", "carl", "gore", "icin", "gibi", "kadar",
             "neden", "nasil", "nedir", "olan", "olarak", "daha", "cok", "her",
             "bir", "bu", "su", "ve", "ile", "ama", "degil", "sen", "senin",
             "seni", "sana", "kendi", "aslinda", "sadece", "arketipi", "arketip",
             "cerceve", "kolektif", "bilincdisi", "arketipler"}
# 19 Ara (test ölçümü): yalnız "≥2 ortak kök" kuralı YANLIŞ parça getiriyordu —
# "bastırdığın arzu rüyanda bir canavar olarak belirir" başlığına 'Yaşlı Bilge
# Adam' maddesi ("rüyanda beliren bilge figür") geldi. Yanlış kaynak, kaynaksız
# olmaktan kötü (prompt "düşünceyi KAYNAK METİN'den al" diyor). Artık ortak
# köklerden en az biri bir Jung KAVRAMI olmalı; 2. parça da aynı kavramı taşımalı.
_KB_KAVRAM = {"golge", "perso", "anima", "animu", "birey", "manda", "senkr",
              "kompl", "libid", "trick", "hileb"}
KAYNAK_AZAMI_KARAKTER = 1100


def _kok_kumesi(metin: str) -> set:
    import hook_predictor as _hp
    out = set()
    # duz(): Türkçe harfler ASCII'ye — _KB_* listeleri ASCII yazılı ("golge").
    # 19 Ara testinde yakalandı: sade() ile "gölge" ≠ "golge" kalıyordu.
    for t in _hp.duz(metin).replace("'", " ").split():
        if len(t) < 4 or t in _KB_DURAK:
            continue
        k = t[:5]
        out.add(_KB_ESANLAM.get(k, k))
    return out


def _kb_parcalari() -> list:
    """[(etiket, metin)] — başlık altı paragraflar + numaralı konu satırları."""
    parcalar = []
    kok = Path(__file__).parent
    for ad in _KB_DOSYALARI:
        try:
            satirlar = (kok / ad).read_text(encoding="utf-8").splitlines()
        except Exception:
            continue
        baslik, govde = "", []

        def _bosalt():
            metin = " ".join(x.strip() for x in govde if x.strip())
            if baslik and len(metin) > 80:
                parcalar.append((f"{ad} › {baslik}", f"{baslik}: {metin}"))
        for sat in satirlar:
            if sat.startswith("#"):
                _bosalt()
                baslik, govde = sat.lstrip("# ").strip(), []
                continue
            m = _re_kb_madde.match(sat)
            if m:
                parcalar.append((f"{ad} › {m.group(1)}", f"{m.group(1)} — {m.group(2).strip()}"))
                continue
            if sat.strip() and not sat.startswith("_") and not sat.startswith("Kaynak:"):
                govde.append(sat)
        _bosalt()
    return parcalar


def kaynak_metni_bul(haber: dict) -> tuple:
    """(kaynak_metin, etiket). Kaynak yoksa ("", "")."""
    try:
        km = haber.get("kaynak_metin")
        if isinstance(km, str) and len(km.strip()) >= 40:
            return km.strip()[:KAYNAK_AZAMI_KARAKTER], "haberler.json › kaynak_metin"
        import hook_predictor as _hp
        baslik = str(haber.get("baslik", ""))
        sb = _hp.duz(baslik)
        if not any(t in sb for t in _KB_TETIK):
            return "", ""
        # Bilgi bankası yalnız JUNG. Başlık başka bir düşünür/geleneği anıyorsa
        # ("İbnü'l-Arabi'ye göre eşzamanlılık…") Jung metni verilmez — yoksa
        # İbnü'l-Arabi videosu Jung'un senkronisite tanımıyla yazılırdı.
        try:
            adlar = _hp.kaynak_adlari_bul(baslik)
            if adlar and not any(a in ("jung", "carl") or a.startswith("jung") for a in adlar):
                return "", ""
        except Exception:
            pass
        hedef = _kok_kumesi(baslik)
        if not hedef:
            return "", ""
        puanli = []
        for etiket, metin in _kb_parcalari():
            ortak = hedef & _kok_kumesi(metin)
            if len(ortak) >= 2 and ortak & _KB_KAVRAM:
                puanli.append((len(ortak), -len(metin), etiket, metin, ortak & _KB_KAVRAM))
        if not puanli:
            return "", ""
        puanli.sort(key=lambda x: (x[0], x[1]), reverse=True)
        secilen, toplam, etiketler = [], 0, []
        for _n, _u, etiket, metin, kavram in puanli[:2]:
            if secilen and (toplam + len(metin) > KAYNAK_AZAMI_KARAKTER
                            or not (kavram & puanli[0][4])):
                break
            secilen.append(metin[:KAYNAK_AZAMI_KARAKTER])
            etiketler.append(etiket)
            toplam += len(metin)
        return "\n".join(secilen), "bilgi bankası: " + " + ".join(etiketler)
    except Exception as h:
        print(f"[seslendirici] kaynak metin aranamadı: {str(h)[:80]}", flush=True)
        return "", ""


# 🔮 SEDA MODU senaryo prompt'u (oracle/etkileşim/farkındalık — @sedademirdogenn tarzı).
# Günde 1 EK paylaşım için. MOD_SEDA env'i 1 ise bu kullanılır.
SENARYO_SISTEM_PROMPTU_SEDA = """Türkçe spiritüel/farkındalık + ORACLE tarzı kısa
video anlatıcısısın — kanal: **Aydınlanmanın Doruk Noktası** (@akashainme).
Stil: dönüşüm/farkındalık kreatörü (sezgi, enerji, bilinçaltı, sinkronisite,
kehanet). İzleyiciye DOĞRUDAN, sıcak, kişisel "sen" diliyle seslen.

═══ AMAÇ: ETKİLEŞİM ═══
İlk cümle bir KANCA — izleyiciyi durduran, "bu bana mı?" dedirten bir soru
ya da cesur sezgi/kehanet cümlesi. Sonra kısa, sıcak, akıcı bir mesaj.
Sonda izleyiciyi YORUMA/AKSİYONA davet et.

═══ TON ═══
Sıcak, samimi, mistik ama yapmacık değil. "Sen" hitabı. Yunus/Mevlana derinliği
+ modern sezgi dili. Bağırma, klişe motivasyon yok.

═══ YAPI (toplam 70-100 kelime ≈ 35-45 sn TTS) ═══
- HOOK (ilk cümle, MAX 9 kelime): oracle/etkileşim açıcı. ÖRNEKLER:
    "Bu videoyu tesadüfen görmüyorsun."
    "İçinden bir sayı geçir, sonra dinle."
    "Sezgilerine güvenir misin? Güzelce odaklan."
    "Bilinçaltın bugün sana bir şey fısıldıyor."
- MESAJ (3-5 kısa cümle): sezgi/enerji/farkındalık temalı sıcak, derin söz.
  İzleyiciye dokunan, içine döndüren. Somut bir kavram (sinkronisite, gölge,
  enerji alanı) geçebilir.
- DAVET (son cümle): yoruma/hisse çağır. ÖRNEKLER:
    "Yorumlara içinden geçen ilk kelimeyi yaz."
    "Bugün ruhun sana ne dedi? Aşağıya bırak."
    "Hangisi sana dokundu — yorumda paylaş."

YASAK: reklamcı dil, klişe ("hayat bir yolculuktur"), pop-bilim yalanı,
'like/paylaş'. # hashtag, emoji (metinde) YOK. Uydurma alıntı YOK.

═══ OLGU KURALI (2 Tem — denetim RED'lerini önler) ═══
Verilen kaynak/konuyu SADECE İLHAM olarak kullan; kaynakta OLMAYAN olgusal/
bilimsel iddia KURMA. "X olan insanlar Y'dir", "bilim kanıtladı ki..." gibi
KESİNLİK cümleleri YASAK. Mesajın bir sezgi/farkındalık DAVETİ olsun, olgu
iddiası değil — kesinlik yerine soru ve davet formu kullan ("belki de...",
"hiç fark ettin mi...", "içine sor...").

Kısıt: 70-100 kelime. Kısa cümleler, konuşma ritmi. Sadece konuşulan metni ver —
başlık/etiket/tırnak yok.
"""

import os as _os
import re as _re_ust   # 19 Ara: modül başında `re` yoktu (bkz. senaryo_uret içindeki not)
_re_kb_madde = _re_ust.compile(r"^\d{1,3}\.\s+\*\*(.+?)\*\*\s*[—-]\s*(.+)$")
AKTIF_SENARYO_PROMPT = (SENARYO_SISTEM_PROMPTU_SEDA
                        if _os.environ.get("MOD_SEDA") else SENARYO_SISTEM_PROMPTU)


def ilk_haberi_oku() -> dict:
    if not KAYNAK_DOSYA.exists():
        raise FileNotFoundError(f"Kaynak yok: {KAYNAK_DOSYA}")
    veri = json.loads(KAYNAK_DOSYA.read_text(encoding="utf-8"))
    haberler = veri.get("haberler") or []
    if not haberler:
        raise ValueError("haberler.json içinde hiç haber yok.")
    return haberler[0]


def senaryo_uret(haber: dict) -> str:
    # FAZ 7 — 60 sn A/B: Pazartesi+Perşembe günlerinde 100-115 kelime uzun varyant
    # (~50-55 sn). Diğer günlerde standart 60-75 (~25-30 sn).
    # Watch-time YPP için kritik — uzun varyant test sayar.
    import datetime
    wd = datetime.datetime.utcnow().weekday()  # 0=Mon, 3=Thu
    hour = datetime.datetime.utcnow().hour
    # Uzun varyant: Pazartesi 12 UTC + Perşembe 16 UTC (haftada 2 video deneme)
    # 🔴 5 Eki KAPATILDI — "biraz uzun deneme" varyantıydı; sonucu artık ELİMİZDE:
    # 120 olgun video, 45 sn ve üstü medyan 42 izlenme · 45 sn altı 94 (p=0,0034).
    # Deneme bitti, cevap olumsuz. Perşembe 14-18 bandı Akasha'nın 17:00 hedef
    # slotuna düşüyordu, yani haftada bir video bilerek zararlı bölgede üretiliyordu.
    # Geri açmak için: UZUN_VARYANT_ACIK = True (ama önce yeni ölçüm yap).
    UZUN_VARYANT_ACIK = False
    uzun_varyant = UZUN_VARYANT_ACIK and (
        (wd == 0 and hour < 14) or (wd == 3 and 14 <= hour < 18))
    # FAZ 8: Çarşamba (DIALOG_GUN=2) — dialog formatı dene (ikili ses)
    dialog_varyant = (wd == DIALOG_GUN)

    # 9 Tem KANIT: uzun video = düşük retention = Shorts feed keser. Cosmos 60-75
    # kelime = %65 ret (model). Akasha da kısa+derin zona çekildi (dialog kapalı).
    # 🔴 2 Eki ÖLÇÜM (120 olgun video, permütasyon 20.000 tur):
    #   45 sn'den KISA  n=74  medyan  94 izlenme
    #   45 sn ve ÜSTÜ   n=46  medyan  42 izlenme     p = 0,0034  ✅ ANLAMLI
    # Yani uzun video izlenmeyi YARIYA düşürüyor. Prompt zaten "35-45 sn" diyordu
    # ama 120 videonun 46'sı sınırı aşmıştı — çünkü kod yalnız ÇOK KISA olmayı
    # kontrol ediyordu, ÇOK UZUN olmayı HİÇ kontrol etmiyordu. Üst sınır eklendi.
    # 🔴 5 Eki DÜZELTME — 85 sınırı GEVŞEKMİŞ, kapı hiç tetiklenmedi ama videoların
    # 4/11'i yine 45 sn'yi aştı (biri 56 sn). Sebep: "~1,9 kelime/sn" TAHMİNDİ.
    # CANLI ÖLÇÜM (3 video, senaryo kelimesi ↔ yayınlanan süre):
    #     56 kelime → 39 sn = 1,44 kelime/sn
    #     68 kelime → 41 sn = 1,66
    #     71 kelime → 45 sn = 1,58
    # Gerçek hız ~1,56 (en yavaş 1,44). 85 kelime aslında ~54 sn demekmiş.
    # 45 sn için güvenli üst sınır: 45 × 1,44 ≈ 65 kelime.
    # ⚠️ Sınırı bir daha TAHMİNLE koyma — kelime/sn'yi canlı videodan ölç.
    if uzun_varyant:
        hedef_kelime = "62-72"   # "biraz uzun" deneme — yine de güvenli bölge
        min_kelime = 55
        azami_kelime = 75
    elif dialog_varyant:
        hedef_kelime = "58-68"
        min_kelime = 52
        azami_kelime = 72
    else:
        # 7 Eki ÖLÇÜMÜ (kanal, 3-50 gün yaşındaki public videolar, medyan izlenme):
        #     35-40 sn → 99   ·   40-45 sn → 85   ·   45+ sn → 39
        # Yani ALT sınır da önemli: 48 kelime en hızlı sesle (1,66) 29 sn eder ve
        # iyi bandın ALTINA düşer. Taban 55'e çekildi → 33-38 sn, hedef 58-64 → 35-43 sn.
        # 19 Ara ÖLÇÜMÜ (72 final senaryo + 80 videonun süresi): taban 55 HİÇ
        # işlemedi — medyan 52 kelime, 44/72 tabanın altında, hedef 58-64 bandına
        # düşen yalnız 6/72. Döngü kısa taslakta 3 kez deneyip üçüncüyü yine
        # yayınlıyordu: 44 videoda video başına 3 senaryo çağrısı boşa yandı.
        # Leda'nın ölçülen hızı 89 kelime/dk = 0,68 sn/kelime (eski notlardaki
        # 1,44-1,66 kelime/sn ile aynı şey): 52 kelime = 34,7 sn (ölçülen medyan).
        # Hedef süre ~30-35 sn → 44-52 kelime. Kapı 44-55 (30-37 sn); prompta
        # 48-53 yazılır çünkü model ölçülen haliyle hedefin ~%10 altında yazıyor
        # ("58-64" istendi, medyan 52 geldi). ASIL kapı artık SANİYE: sesin
        # gerçek süresi seslendirmeden sonra ölçülür (bkz. _sure_kapisi).
        hedef_kelime = "48-53"
        min_kelime = 44
        azami_kelime = 55

    # 19 Ara: kullanıcı promptu. "Source URL" ve "Engagement signal" ÇIKARILDI:
    # adreslerin 52/100'ü Vikipedi'de yok (konu Gemini'nin hafızasından geliyor),
    # skor/yorum alanları sabit 1000/0 — modele sahte "kaynak" hissi veriyordu.
    # Yerine varsa gerçek KAYNAK METİN verilir (haber.kaynak_metin ya da KB).
    kaynak_metin, kaynak_etiket = kaynak_metni_bul(haber)
    if kaynak_metin:
        kaynak_blok = (f"KAYNAK METİN ({kaynak_etiket}) — düşünceyi buradan al, "
                       f"kendi sözlerinle anlat:\n\"\"\"\n{kaynak_metin}\n\"\"\"\n\n")
        print(f"[seslendirici] kaynak metin verildi: {kaynak_etiket} "
              f"({len(kaynak_metin)} karakter)", flush=True)
    else:
        kaynak_blok = ("KAYNAK METİN: (yok) — bu yüzden yıl, ders/bölüm/ayet numarası "
                       "ve eser adı YAZMA; düşüncenin kendisini anlat.\n\n")
        print("[seslendirici] kaynak metin yok → atıf kapısı sıkı (yıl/numara/eser adı yasak)",
              flush=True)
    temel_prompt = (
        f"KONU: {haber['baslik']}\n\n"
        f"{kaynak_blok}"
        f"Şimdi Shorts seslendirme metnini yaz: {hedef_kelime} kelime, YALNIZ TÜRKÇE. "
        f"1. cümle en çok 5 kelime ve içinde kaynak adı yok."
    )
    if uzun_varyant:
        temel_prompt += (
            f"\n\nLONG-FORM VARIANT (test): aim for {hedef_kelime} words / ~50-55 sec.\n"
            f"Add 1-2 extra concrete examples or comparisons in CONTEXT.\n"
            f"Hook + subscribe CTA stay punchy; expansion in the middle."
        )
    elif dialog_varyant:
        temel_prompt += (
            f"\n\nDIALOG VARIANT (weekly test): write the script as a TWO-PERSON dialog.\n"
            f"Format STRICTLY:\n"
            f"  A: <line>\n"
            f"  B: <line>\n"
            f"  A: <line>\n"
            f"  ...\n"
            f"Roles: A = main narrator (curious, warm). B = reactive partner\n"
            f"  (surprised, asks short follow-ups: 'Wait, really?', 'How?', 'No way').\n"
            f"Keep the HOOK as A's first line (still max 8 words, truthful).\n"
            f"B's lines are SHORT (3-6 words). Total exchange = {hedef_kelime} words.\n"
            f"End with A's subscribe CTA on a new 'A:' line.\n"
            f"Output ONLY the dialog lines."
        )

    # 19 Ara — YENİ AKIŞ: 1 çağrı + deterministik kapılar + EN ÇOK 2 hedefli
    # yeniden yazım. Eski döngü kelime tabanı yüzünden 44/72 videoda 3 çağrı
    # yakıp sonucu değiştirmiyordu; hook dalı ise tasarruf modunda hiç çalışmıyordu
    # (sahte 10/10). Şimdi:
    #   · kapılar saf Python (hook_predictor.py) — kota yakmaz
    #   · uydurma atıf ÖNCE Python'la çıkarılır (0 çağrı); çıkmazsa yeniden yazdırılır
    #   · yeniden yazım "baştan yaz" değil, taslak + somut sorun listesiyle HEDEFLİ
    #   · kapı 3 çağrıda da tutmazsa sonsuz döngü YOK: en az cezalı taslak yayınlanır
    #     ve tutmayan kapı loga + senaryo meta dosyasına AÇIKÇA yazılır
    seda = bool(_os.environ.get("MOD_SEDA"))
    ozel_varyant = uzun_varyant or dialog_varyant or seda
    durum = {} if ozel_varyant else _durum_oku()
    iskelet_idx = 0 if ozel_varyant else _iskelet_sec(durum)
    if ozel_varyant:
        sistem = AKTIF_SENARYO_PROMPT
        if not seda:
            sistem = _sistem_promptu(0, {}, hedef_kelime, azami_kelime)
    else:
        sistem = _sistem_promptu(iskelet_idx, durum, hedef_kelime, azami_kelime)
        print(f"[seslendirici] anlatı iskeleti: {iskelet_idx + 1}/{len(ANLATI_ISKELETLERI)} "
              f"({ANLATI_ISKELETLERI[iskelet_idx]['ad']})", flush=True)
    konu_verisi = _konu_verisi(haber, kaynak_metin)

    adaylar: list = []      # (ceza, -deneme, senaryo, sorunlar)
    taslak, sorunlar = "", []
    for deneme in range(AZAMI_SENARYO_CAGRISI):
        ek = "" if deneme == 0 else _duzeltme_talimati(taslak, sorunlar, hedef_kelime)
        ham = _senaryo_cagrisi(temel_prompt + ek, sistem, 0.85 if deneme > 0 else 0.8)
        taslak = _taslak_temizle(ham, dialog=dialog_varyant)
        if not taslak:
            sorunlar = [{"kapi": "uzunluk", "seviye": "sert", "mesaj": "boş çıktı"}]
            adaylar.append((999, -deneme, taslak, sorunlar))
            continue
        taslak = _atif_onar(taslak, konu_verisi)
        sorunlar = _kapilari_calistir(
            taslak, konu_verisi, min_kelime, azami_kelime,
            iskelet=None if ozel_varyant else ANLATI_ISKELETLERI[iskelet_idx],
            durum=durum, hook_azami=(9 if seda else None), dialog=dialog_varyant,
            sablon=not seda)
        ceza = sum(_CEZA.get(x["seviye"], 1) for x in sorunlar)
        adaylar.append((ceza, -deneme, taslak, sorunlar))
        tetik = [x for x in sorunlar
                 if x["seviye"] == "sert" or (x["seviye"] == "orta" and deneme == 0)]
        durum_yazi = "GEÇTİ" if not tetik else f"RED ({len(tetik)} sorun)"
        print(f"[seslendirici] taslak {deneme + 1}/{AZAMI_SENARYO_CAGRISI}: "
              f"{len(taslak.split())} kelime · kapılar {durum_yazi}"
              f"{_model_notu()}", flush=True)
        for x in sorunlar:
            print(f"   ↪ [{x['kapi']}/{x['seviye']}] {x['mesaj']}", flush=True)
        if not tetik:
            break

    ceza, _d, senaryo, sorunlar = min(adaylar, key=lambda a: (a[0], a[1]))
    if not senaryo:
        raise RuntimeError("Senaryo üretilemedi: model 3 denemede de boş döndü.")
    sert_kalan = [x for x in sorunlar if x["seviye"] == "sert"]
    if sert_kalan:
        print(f"[seslendirici] ⚠️ KAPI TUTMADI — {AZAMI_SENARYO_CAGRISI} çağrıda düzelmedi, "
              f"en az sorunlu taslak kullanılıyor:", flush=True)
        for x in sert_kalan:
            print(f"   ⚠️ [{x['kapi']}] {x['mesaj']}", flush=True)

    if len(senaryo.split()) > azami_kelime and not dialog_varyant:
        print(f"[seslendirici] Uzunluk kapısı RED ({len(senaryo.split())} kelime "
              f"> {azami_kelime}) — kırpılıyor", flush=True)
        # 3 denemede de uzun kaldı: SONDAN cümle at ama kapanış cümlesini KORU
        # (kapanış CTA'dır; hook zaten ilk cümle, ikisi de dokunulmaz).
        import re as _r   # 🔴 modül seviyesinde `re` YOK (yalnız 566'da yerel
                          # `_re`) — global kullanım NameError verirdi
        c = [x for x in _r.split(r'(?<=[.!?…])\s+', senaryo) if x.strip()]
        while len(c) > 3 and len(" ".join(c).split()) > azami_kelime:
            del c[-2]          # sondan BİR ÖNCEKİ cümleyi at, kapanış kalsın
        senaryo = " ".join(c)
        print(f"[seslendirici] → {len(senaryo.split())} kelimeye kırpıldı "
              f"(hook ve kapanış korundu)", flush=True)

    # FAZ 8: Hook predictor — 19 Ara: artık deterministik puan (sahte 10/10 yok)
    try:
        import hook_predictor
        skor, sebep, _alt = hook_predictor.hook_skor_ver(senaryo)
        print(f"[seslendirici] Hook skor: {skor}/10 — {sebep[:80]}")
    except Exception as h:
        skor = None
        print(f"[seslendirici] Hook predictor hata: {str(h)[:120]} — kabul edildi")

    SON_URETIM.clear()
    SON_URETIM.update({
        "iskelet_idx": None if ozel_varyant else iskelet_idx,
        "iskelet": None if ozel_varyant else ANLATI_ISKELETLERI[iskelet_idx]["ad"],
        "senaryo_cagrisi": len(adaylar),
        "model": _son_model(),
        "kaynak_metin": kaynak_etiket or "yok",
        "hook_skor": skor,
        "kapi_sorunlari": [f"[{x['kapi']}/{x['seviye']}] {x['mesaj']}" for x in sorunlar],
        "kapi_tutmadi": list(dict.fromkeys(x["kapi"] for x in sert_kalan)),
    })
    return senaryo
    # (19 Ara: eski "Senaryo 2 denemede de çok kısa" RuntimeError'ı zaten
    #  erişilmez koddu — `return son_senaryo` satırının altındaydı.)


# ── 19 Ara: senaryo akışının yardımcıları ───────────────────────────────────
AZAMI_SENARYO_CAGRISI = 3            # 1 üretim + en çok 2 hedefli yeniden yazım
_CEZA = {"sert": 10, "orta": 3, "yumusak": 1}
SON_URETIM: dict = {}                # main() bunu senaryo meta dosyasına yazar


def _son_model() -> str:
    return str(getattr(bridge, "SON_MODEL", "") or "")


def _model_notu() -> str:
    m = _son_model()
    if not m:
        return ""
    yedek = getattr(bridge, "YEDEK_MODEL", None)
    return f" · model {m}" + (" (YEDEK — kota bitti)" if m == yedek else "")


def _senaryo_cagrisi(prompt: str, sistem: str, sicaklik: float) -> str:
    """Senaryo = hattın en değerli Gemini çağrısı → oncelik='yuksek'.
    bridge eski imzadaysa (oncelik yok) sessizce eski çağrıya düşer."""
    kw = dict(prompt=prompt, sistem_promptu=sistem, sicaklik=sicaklik, max_token=2048)
    try:
        return bridge.gemini_metin_uret(oncelik="yuksek", **kw)
    except TypeError:
        return bridge.gemini_metin_uret(**kw)


def _taslak_temizle(ham: str, dialog: bool = False) -> str:
    """Model süsünü at: tırnak, markdown yıldızı, 'HOOK:' etiketi, satır sonu."""
    t = (ham or "").strip().strip('"').strip()
    if dialog or not t:
        return t
    try:
        t = _re_ust.sub(r"[*_`#]+", "", t)
        t = _re_ust.sub(r"(?im)^\s*(?:\d\)|[-•])\s*", "", t)
        t = _re_ust.sub(r"(?im)^\s*(?:HOOK|AÇILIŞ|TURN|CONTEXT|PAYOFF|KAPANIŞ|SON CÜMLE|"
                        r"ADINI KOY|NEDEN|DÖNÜŞ|KAYNAK|SAHNE|SONUÇ|KANIT)\s*[:：—-]\s*", "", t)
        t = " ".join(t.split())
        return t.strip('"“”«» ').strip()
    except Exception:
        return (ham or "").strip().strip('"').strip()


def _konu_verisi(haber: dict, kaynak_metin: str) -> str:
    """Atıf kapısının 'izinli' sayacağı metin: senaryodaki yıl/numara/eser adı
    BURADA geçiyorsa uydurma sayılmaz.
    Başlık yalnız konu Gemini'nin hafızasından GELMİYORSA sayılır: konuların
    78/79'u 'gemini-fallback' ve başlıktaki ders numarası da uydurma olabiliyor
    ('Mucizeler Kursu 56. Ders' 8 günde 5 videoda 5 ayrı mesajla çıktı; gerçek
    56. ders bir tekrar dersi). Doğrulanmış numara vermek isteyen konu paketi
    onu haberler.json öğesinin 'kaynak_metin' alanına yazar."""
    parca = [kaynak_metin or ""]
    try:
        hafizadan = "gemini" in str(haber.get("kaynak", "")).lower()
        for k, v in haber.items():
            if not isinstance(v, str) or k in ("url", "kaynak"):
                continue
            if k == "baslik" and hafizadan:
                continue
            parca.append(v)
    except Exception:
        pass
    return "\n".join(x for x in parca if x)


def _atif_onar(taslak: str, konu_verisi: str) -> str:
    """Uydurma atıfı kota harcamadan çıkar (fail-soft: hata → taslak aynen)."""
    try:
        import hook_predictor as _hp
        once = _hp.atif_kapisi(taslak, konu_verisi)
        if not once:
            return taslak
        yeni, kalan = _hp.atif_temizle(taslak, konu_verisi)
        if yeni != taslak:
            print(f"[seslendirici] ✂️ atıf kapısı: {len(once) - len(kalan)}/{len(once)} "
                  f"doğrulanamayan ifade Python'la çıkarıldı "
                  f"({', '.join(repr(a['ifade']) for a in once)[:120]})", flush=True)
        return yeni
    except Exception as h:
        print(f"[seslendirici] atıf onarımı atlandı: {str(h)[:80]}", flush=True)
        return taslak


def _kapilari_calistir(taslak: str, konu_verisi: str, min_kelime: int, azami_kelime: int,
                       iskelet: dict | None, durum: dict, hook_azami: int | None = None,
                       dialog: bool = False, sablon: bool = True) -> list:
    """Tüm deterministik kapılar. Her kapı ayrı try/except: kapı çökerse o kapı
    'sorun yok' sayılır ve loglanır — koşu yeni kod yüzünden ÖLMEZ."""
    sorunlar: list = []
    n = len(taslak.split())
    if n < min_kelime:
        sorunlar.append({"kapi": "uzunluk", "seviye": "sert",
                         "mesaj": f"metin {n} kelime — en az {min_kelime} olmalı (≈30 sn)"})
    elif n > azami_kelime:
        sorunlar.append({"kapi": "uzunluk", "seviye": "sert",
                         "mesaj": f"metin {n} kelime — en çok {azami_kelime} olmalı "
                                  f"(45 sn üstü video yarı izleniyor)"})
    if dialog:
        return sorunlar
    try:
        import hook_predictor as _hp
    except Exception as h:
        print(f"[seslendirici] kapı modülü yüklenemedi: {str(h)[:80]}", flush=True)
        return sorunlar
    try:
        for m in _hp.acilis_kapisi(taslak, hook_azami or _hp.HOOK_AZAMI_KELIME):
            sorunlar.append({"kapi": "acilis", "seviye": "sert", "mesaj": m})
    except Exception as h:
        print(f"[seslendirici] açılış kapısı atlandı: {str(h)[:80]}", flush=True)
    try:
        for a in _hp.atif_kapisi(taslak, konu_verisi):
            sorunlar.append({"kapi": "atif", "seviye": "sert", "ifade": a["ifade"],
                             "mesaj": f"kaynakta olmayan {a['tur']}: '{a['ifade']}'"})
    except Exception as h:
        print(f"[seslendirici] atıf kapısı atlandı: {str(h)[:80]}", flush=True)
    if not sablon:
        # SEDA (oracle) modu: o prompt "Yorumlara içinden geçen ilk kelimeyi yaz"
        # gibi davetleri BİLEREK istiyor — şablon kapısı orada her taslağı
        # reddedip 3 çağrı yakardı. Açılış/atıf/uzunluk kapıları SEDA'da da çalışır.
        return sorunlar
    try:
        for x in _hp.sablon_kapisi(
                taslak, ornekler=PROMPT_ORNEK_CUMLELERI,
                son_acilislar=durum.get("son_acilislar", []),
                son_kapanislar=durum.get("son_kapanislar", []),
                kapanis_turu=(iskelet or {}).get("kapanis")):
            sorunlar.append({"kapi": "sablon", "seviye": x["seviye"], "mesaj": x["mesaj"]})
    except Exception as h:
        print(f"[seslendirici] şablon kapısı atlandı: {str(h)[:80]}", flush=True)
    return sorunlar


def _duzeltme_talimati(taslak: str, sorunlar: list, hedef_kelime: str) -> str:
    """Hedefli yeniden yazım talimatı: taslak + somut sorun listesi."""
    madde = []
    kapilar = {x["kapi"] for x in sorunlar}
    if "acilis" in kapilar:
        madde.append("1. cümleyi yeniden yaz: EN ÇOK 5 kelime, içinde düşünür/kitap/özel ad "
                     "YOK, izleyicinin hissettiği bir ana ya da kısa bir soruya dokunsun. "
                     "Kaynak adını 2. cümleye taşı. ("
                     + "; ".join(x["mesaj"] for x in sorunlar if x["kapi"] == "acilis") + ")")
    atif = [x.get("ifade", "") for x in sorunlar if x["kapi"] == "atif"]
    if atif:
        madde.append("Şu ifadeleri TAMAMEN çıkar, yerine başka yıl/numara/eser adı KOYMA; "
                     "düşüncenin kendisini anlat: " + " | ".join(f"«{a}»" for a in atif))
    for x in sorunlar:
        if x["kapi"] == "sablon":
            madde.append("Kalıp/tekrar: " + x["mesaj"] + " — bunu kendi konuna özgü, "
                         "yeni bir cümleyle değiştir.")
        elif x["kapi"] == "uzunluk":
            if "en az" in x["mesaj"]:
                madde.append(x["mesaj"] + f". {hedef_kelime} kelimeye çıkar: bir somut "
                             "GÜNDELİK örnek cümlesi ekle (tarih, eser adı ya da sayı EKLEME).")
            else:
                madde.append(x["mesaj"] + f". {hedef_kelime} kelimeye indir: en zayıf "
                             "cümleyi at, açılış ve kapanış kalsın.")
    return ("\n\nÖNCEKİ TASLAĞIN:\n---\n" + taslak + "\n---\n"
            "Bu taslakta şu sorunlar var. YALNIZ bunları düzelt, gerisini olabildiğince koru:\n"
            + "\n".join(f"- {m}" for m in madde)
            + "\nDüzeltilmiş TAM metni yaz (yalnız konuşulan metin).")


def senaryoyu_denetlet(senaryo: str, haber: dict) -> str:
    # 19 Ara: DÜRÜST KAYIT. Tasarruf modunda (CI'da her koşu) Gemini metin
    # denetimi hiç çalışmıyor ama log "Metin denetimi → ONAY: tasarruf modu —
    # denetim atlandı" yazıyordu (160/160 koşu). Artık çağrı bile yapılmaz ve
    # kayıt DENETLENMEDI der; deterministik kapılar zaten senaryo_uret'te çalıştı.
    if _os.environ.get("GEMINI_TASARRUF") == "1":
        print("[seslendirici] Metin denetimi → DENETLENMEDI (tasarruf modu; "
              "deterministik kapılar senaryo üretiminde çalıştı)", flush=True)
        return senaryo.strip()
    # 19 Ara: bağlam eskiden "KESİN 60-75 İngilizce kelime … dil İngilizce
    # kalmalı" diyordu (TC şablonundan kalma) — Türkçe kanalda revizeyi yanlış
    # yöne iterdi. Kanalın gerçek hedefleriyle değiştirildi.
    baglam = (
        f"Bu metin ~30-35 saniyelik TÜRKÇE YouTube Shorts seslendirme senaryosu.\n"
        f"Konu: {haber['baslik']}\n"
        f"Hedef: KESİN 44-55 TÜRKÇE kelime (kapanış dahil). ASLA uzatma — kısa = yüksek "
        f"tamamlanma oranı (en kritik Shorts sinyali). 55 kelimeyi aşan "
        f"revize KABUL EDİLEMEZ. İlk cümle en çok 5 kelime kalmalı ve içinde "
        f"kaynak adı olmamalı. Yıl, ders/bölüm numarası, eser adı EKLEME. "
        f"Dil Türkçe kalmalı."
    )
    rapor = bridge.metin_onay_iste(senaryo, baglam=baglam)
    print(f"[seslendirici] Metin denetimi → {rapor['karar']}: {rapor['ozet']}")
    if rapor.get("iyilestirmeler"):
        for i in rapor["iyilestirmeler"]:
            print(f"  ↪ {i}")
    revize = str(rapor.get("revize_metin", senaryo) or senaryo).strip()
    # 19 Ara: revize kapıları BOZUYORSA (uydurma atıf ekledi / açılışı uzattı)
    # orijinali koru — denetim senaryoyu kötüleştirmesin.
    try:
        import hook_predictor as _hp
        kv = _konu_verisi(haber, kaynak_metni_bul(haber)[0])
        if (_hp.atif_kapisi(revize, kv) and not _hp.atif_kapisi(senaryo, kv)) or \
           (_hp.acilis_kapisi(revize) and not _hp.acilis_kapisi(senaryo)):
            print("[seslendirici] revize kapıları bozdu → orijinal senaryo korundu", flush=True)
            return senaryo.strip()
    except Exception:
        pass
    return revize


_STOPWORDS = {
    "the", "a", "an", "is", "are", "was", "were", "to", "of", "in", "on",
    "at", "for", "and", "or", "but", "it", "its", "this", "that", "with",
    "as", "by", "be", "has", "have", "had", "you", "your", "can", "will",
    "just", "not", "no", "now", "so", "we", "they", "he", "she", "i",
    "from", "up", "out", "if", "all", "do", "does", "did", "what", "why",
}


# 19 Ara: _STOPWORDS İngilizce kanal şablonundan kalma — Türkçe metinde hiçbir
# kelimeyi elemiyordu, sarı vurgu "çünkü / belki / sadece" gibi dolgu kelimesine
# düşebiliyordu. Türkçe dolgu kelimeleri eklendi (vurgu anlam taşıyan kelimeye gitsin).
_STOPWORDS |= {
    "bir", "bu", "şu", "o", "ve", "ile", "ama", "fakat", "ancak", "çünkü", "için",
    "gibi", "kadar", "daha", "çok", "en", "de", "da", "ki", "mi", "mı", "mu", "mü",
    "ne", "her", "hiç", "değil", "sadece", "belki", "aslında", "bile", "ise", "ya",
    "hem", "yani", "oysa", "sen", "senin", "sana", "seni", "ben", "biz", "onu",
    "ona", "onun", "şey", "zaman", "sonra", "önce", "olarak", "olan", "olur",
    "var", "yok", "tüm", "bütün", "kendi", "şimdi", "artık", "hep", "böyle", "öyle",
}


def _tr_buyuk(metin: str) -> str:
    """Türkçe-doğru BÜYÜK harf. 19 Ara: str.upper() 'i'yi 'I' yapıyordu →
    yayında "GIBIDIR", "ZIHNININ", "DINGINLEŞIR", "HISSEDIYORSUN" (izlenen 6
    videonun 6'sında). Tek kaynak imla.tr_buyuk; içe aktarılamazsa yerel yedek."""
    try:
        import imla
        return imla.tr_buyuk(metin)
    except Exception:
        return metin.replace("i", "İ").replace("ı", "I").upper()


def _tr_kucuk(metin: str) -> str:
    return metin.replace("İ", "i").replace("I", "ı").lower()


def _ass_zaman(ms: float) -> str:
    """ASS zaman formatı: H:MM:SS.cc (centisecond)."""
    toplam = int(ms)
    sn, msec = divmod(toplam, 1000)
    saat, sn = divmod(sn, 3600)
    dk, sn = divmod(sn, 60)
    return f"{saat:d}:{dk:02d}:{sn:02d}.{msec // 10:02d}"


def _vurgu_kelime(kelimeler: list[str]) -> int:
    """Bloktaki en güçlü kelimenin index'i: en uzun stopword-olmayan."""
    en_iyi, en_uzun = 0, -1
    for i, k in enumerate(kelimeler):
        sade = "".join(c for c in _tr_kucuk(k) if c.isalnum())
        if sade in _STOPWORDS:
            continue
        if len(sade) > en_uzun:
            en_uzun, en_iyi = len(sade), i
    return en_iyi


# ═══ 19 Ara: ALTYAZI STİLİ ═══════════════════════════════════════════════════
# Ölçüm (yayındaki 6 videonun kareleri): altyazı 56 punto (kare yüksekliğinin
# %2,9'u; büyük harf yüksekliği ~%1,75), merkezi karenin ~%85'inde — yani Shorts
# arayüzünün (kanal adı, başlık, müzik şeridi) kapattığı alt bölgede; yazı tipi
# "Arial Black" koşucuda YOK, DejaVu Sans Bold'a düşüyordu.
# Yeni: Anton (montaj paketi fonts/Anton-Regular.ttf + fontsdir veriyor),
# merkez %65 (\an5\pos — satır sayısı ne olursa olsun merkez sabit), yanlarda
# 150 px boşluk (sağdaki beğen/yorum sütunu ~920 px'ten başlar), 2-3 kelimelik
# bloklar, kalın dış çizgi. Stilin MarginV'si (260) BİLEREK değişmedi: montajcının
# üstteki hook satırı aynı "Pop" stilini \an8 ile kullanıyor ve üst boşluğu
# oradan alıyor.
ALTYAZI_FONT = "Anton"
ALTYAZI_FONT_DOSYASI = Path(__file__).parent / "fonts" / "Anton-Regular.ttf"
# PUNTO: libass "Fontsize"ı em olarak DEĞİL, fontun OS/2 tablosundaki
# usWinAscent+usWinDescent yüksekliği olarak yorumlar. Anton'da bu 2876+674 =
# 3550 birim / 2048 upm = 1,733 em → em = punto × 0,577.
# 19 Ara GERÇEK RENDER ÖLÇÜMÜ (ffmpeg+libass, dış çizgisiz, siyah zemin):
#   punto  96: "HHHH" büyük harf 48 px (%2,5) — eski 56 punto DejaVu ~34 px
#   punto 140: büyük harf 70 px (%3,6); "MÜKEMMELİYETÇİLİĞİNDEN" 790 px
#   punto 200: büyük harf 99 px;  ölçülen em/punto = 0,561-0,575
# (Pillow'un getmetrics() değeri hhea tablosundandır: 1,505 em → genişliği %15
#  FAZLA tahmin eder; ilk denemede bloklar gereksiz küçülüyordu.)
# 96 nominal istenmişti; Anton çok dar olduğundan 96'da yazı hâlâ küçük kaldı,
# render'a bakılarak 140 seçildi: 2 kelimelik blok ~470-550 px = kare eninin yarısı.
ALTYAZI_PUNTO = 140
ALTYAZI_EM_ORANI = 2048 / 3550    # Anton: upm / (usWinAscent + usWinDescent)
ALTYAZI_PUNTO_YEDEK = 100         # Anton yoksa (geniş yedek font) taşmasın
ALTYAZI_MERKEZ_X = 540
ALTYAZI_MERKEZ_Y = 1250           # 1920'nin %65'i
ALTYAZI_KENAR = 150               # sol/sağ güvenli boşluk (px)
ALTYAZI_DIS_CIZGI = 8
ALTYAZI_BLOK_KARAKTER = 16
ALTYAZI_VURGU_OLCEK = 115


def _anton_var() -> bool:
    try:
        return ALTYAZI_FONT_DOSYASI.is_file() and ALTYAZI_FONT_DOSYASI.stat().st_size > 10_000
    except Exception:
        return False


_OLCER_ONBELLEK: dict = {}


def _genislik_olcer(punto: int):
    """Metnin libass'taki piksel genişliğini veren işlev (ya da None).
    em = punto × ALTYAZI_EM_ORANI (bkz. üstteki ölçüm notu). Yalnız Anton için
    geçerli; font yoksa None döner ve çağıran kaba tahmine düşer."""
    if punto in _OLCER_ONBELLEK:
        return _OLCER_ONBELLEK[punto]
    olcer = None
    try:
        if _anton_var():
            from PIL import ImageFont
            # 1000 em'de ölç, orantıyla küçült (kesirli em'de yuvarlama hatası olmasın)
            font = ImageFont.truetype(str(ALTYAZI_FONT_DOSYASI), 1000)
            kat = punto * ALTYAZI_EM_ORANI / 1000.0
            olcer = lambda t: float(font.getlength(t)) * kat   # noqa: E731
    except Exception:
        olcer = None
    _OLCER_ONBELLEK[punto] = olcer
    return olcer


def _kelime_zamanlari(cues: list) -> list:
    """Cue listesini (cümle ya da kelime düzeyi) KELİME düzeyine indir.
    Cümle içi süre HARF sayısına göre dağıtılır ("bilinçdışı" ile "o" aynı
    süreyi almasın — 30 Kas'ta cue'suz yolda yapılan düzeltmenin aynısı; eskiden
    bu yolda kelime SAYISINA göre bölünüyordu)."""
    out = []
    for offset, duration, metin in cues:
        ks = str(metin).split()
        if not ks:
            continue
        ag = [max(sum(1 for c in k if c.isalnum()), 1) + 1 for k in ks]
        toplam = sum(ag)
        t = float(offset)
        for k, a in zip(ks, ag):
            d = duration * a / toplam
            out.append((t, t + d, k))
            t += d
    return out


def _blokla(kelimeler: list, azami_kelime: int = 3) -> list:
    """2-3 kelimelik bloklar; cümle sonunda blok kapanır (yeni cümle yeni blok)."""
    bloklar, mevcut, uz = [], [], 0
    for kz in kelimeler:
        k = kz[2]
        yeni_uz = uz + len(k) + (1 if mevcut else 0)
        tek_kisa = len(mevcut) == 1 and len(mevcut[0][2]) <= 3   # "o", "bir" yalnız kalmasın
        if mevcut and (len(mevcut) >= azami_kelime
                       or (yeni_uz > ALTYAZI_BLOK_KARAKTER and not tek_kisa)):
            bloklar.append(mevcut)
            mevcut, yeni_uz = [], len(k)
        mevcut.append(kz)
        uz = yeni_uz
        if k.rstrip("\"”’')»").endswith((".", "!", "?", "…")):
            bloklar.append(mevcut)
            mevcut, uz = [], 0
    if mevcut:
        bloklar.append(mevcut)
    return bloklar


def _karaoke_ass(cues: list[tuple[int, int, str]], grup: int = 3) -> str:
    """
    Captacity-tarzı animasyonlu viral altyazı (Captacity repo mantığı, kendi
    implementasyonumuz — ek bağımlılık yok).
    - 3 kelimelik hızlı bloklar
    - Her bloğa POP animasyonu (\\t ile scale büyüt-küçült)
    - Hızlı fade-in (\\fad)
    - Ana kelime SARI + büyütülmüş scale
    - Kalın siyah outline + gölge (sessiz izleyene maksimum okunabilirlik)
    19 Ara: Anton · büyük punto · merkez %65 · Türkçe-doğru BÜYÜK harf (bkz.
    üstteki ALTYAZI STİLİ notu).
    """
    anton = _anton_var()
    punto = ALTYAZI_PUNTO if anton else ALTYAZI_PUNTO_YEDEK
    # Anton tek ağırlıklı: Bold=1 verilirse libass sahte kalınlaştırır (harfler
    # şişer). Yedek fontta (Arial Black / sistem yedeği) Bold=1 kalır.
    font_adi, kalin = (ALTYAZI_FONT, 0) if anton else ("Arial Black", 1)
    bas = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        # WrapStyle 0: smart wrap (uzun satırı otomatik kırar — taşma yasak)
        "WrapStyle: 0\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        # Font 64 → 56 (uzun kelimeler için ekstra alan), kalın outline 6, gölge 3
        # Margin L/R 60 → 80 (taşma sıfır toleransı)
        # 19 Ara: 56 → 140 Anton (libass ölçeğiyle em 81 px, büyük harf 70 px;
        # blok genişliği _genislik_olcer ile ölçülüp gerekirse küçültülür),
        # outline 6 → 8, Margin L/R 80 → 150 (Shorts sağ sütunu).
        f"Style: Pop,{font_adi},{punto},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
        f"{kalin},0,0,0,100,100,0,0,1,{ALTYAZI_DIS_CIZGI},3,2,"
        f"{ALTYAZI_KENAR},{ALTYAZI_KENAR},260,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, "
        "MarginV, Effect, Text\n"
    )
    SARI = r"{\c&H0000FFFF&}"
    BEYAZ = r"{\c&H00FFFFFF&}"
    KONUM = rf"{{\an5\pos({ALTYAZI_MERKEZ_X},{ALTYAZI_MERKEZ_Y})}}"
    satirlar: list[str] = []
    kullanilabilir = 1080 - 2 * ALTYAZI_KENAR - 2 * ALTYAZI_DIS_CIZGI
    olcer = _genislik_olcer(punto)

    def _blok_genislik(yazilar: list, vi: int) -> float:
        if olcer is None:
            # Ölçülemiyorsa (yedek font) temkinli tahmin: harf başı 0,62 em
            return sum(len(w) * punto * 0.62 * (ALTYAZI_VURGU_OLCEK / 100 if i == vi else 1)
                       for i, w in enumerate(yazilar)) + (len(yazilar) - 1) * punto * 0.3
        return sum(olcer(w) * (ALTYAZI_VURGU_OLCEK / 100 if i == vi else 1)
                   for i, w in enumerate(yazilar)) + (len(yazilar) - 1) * olcer(" ")

    for blok in _blokla(_kelime_zamanlari(cues), azami_kelime=max(1, grup)):
        g = [kz[2].replace("{", "").replace("}", "") for kz in blok]
        baslangic, bit = blok[0][0], blok[-1][1]
        vi = _vurgu_kelime(g)
        yazilar = [(_tr_buyuk(w) if i == vi else w) for i, w in enumerate(g)]
        # Taşma koruması: blok güvenli genişliği aşıyorsa küçült. Tek kelime
        # kırılamaz ("MÜKEMMELİYETÇİLİĞİNDEN" 140 puntoda vurguyla 908 px) →
        # %55'e kadar küçülür; çok kelimeli blok %15'e kadar küçültülür, daha
        # fazlasında libass iki satıra böler (\an5 ile merkez sabit kalır).
        olcek = 100
        gen = _blok_genislik(yazilar, vi)
        if gen > kullanilabilir:
            gereken = int(kullanilabilir / gen * 100)
            if len(g) == 1:
                olcek = max(gereken, 55)
            elif gereken >= 85:
                olcek = gereken
        vurgu = int(olcek * ALTYAZI_VURGU_OLCEK / 100)
        # Captacity-tarzı pop: ilk 80ms %110'a büyü, 160ms'de yerine otur, fade-in 80ms.
        pop = (rf"{{\fad(80,40)\fscx{olcek}\fscy{olcek}"
               rf"\t(0,80,\fscx{int(olcek * 1.1)}\fscy{int(olcek * 1.1)})"
               rf"\t(80,160,\fscx{olcek}\fscy{olcek})}}")
        parcalar = []
        for i, w in enumerate(yazilar):
            if i == vi:
                # ana kelime: sarı + biraz daha büyük (15% scale)
                parcalar.append(rf"{SARI}{{\fscx{vurgu}\fscy{vurgu}}}{w}"
                                rf"{{\fscx{olcek}\fscy{olcek}}}{BEYAZ}")
            else:
                parcalar.append(w)
        metin_ass = KONUM + pop + " ".join(parcalar)
        satirlar.append(
            f"Dialogue: 0,{_ass_zaman(baslangic/10000.0)},"
            f"{_ass_zaman(bit/10000.0)},Pop,,0,0,0,,{metin_ass}"
        )
    # 15 Eyl: CB'de üst üste binen altyazının aynısı burada da mümkündü — aynı
    # _karaoke_ass. Çakışma kırpıcı buraya da taşındı (cosmos commit 07d29c5).
    satirlar = _cakismalari_kirp(satirlar)
    return bas + "\n".join(satirlar) + "\n"


def _cakismalari_kirp(satirlar: list[str]) -> list[str]:
    """Ardışık Dialogue satırlarının zamanlarını çakışmayacak şekilde kırp.
    Bir satır bir sonrakinin başlangıcını geçemez; en az 0,25 sn ekranda kalır."""
    def _sn(t: str) -> float:
        h, d, sn = t.split(":")
        return int(h) * 3600 + int(d) * 60 + float(sn)

    def _ass(x: float) -> str:
        x = max(x, 0.0)
        h = int(x // 3600); d = int((x % 3600) // 60); sn = x - h * 3600 - d * 60
        return f"{h}:{d:02d}:{sn:05.2f}"

    ayrik = []
    for l in satirlar:
        p = l.split(",", 4)
        ayrik.append([p[0], _sn(p[1]), _sn(p[2]), p[3], p[4]])
    for i in range(len(ayrik) - 1):
        if ayrik[i][2] > ayrik[i + 1][1]:
            ayrik[i][2] = max(ayrik[i + 1][1], ayrik[i][1] + 0.25)
    return [f"{a[0]},{_ass(a[1])},{_ass(a[2])},{a[3]},{a[4]}" for a in ayrik]


def _dialog_mu(metin: str) -> bool:
    """Senaryo 'A:' / 'B:' formatında mı?"""
    satirlar = [s.strip() for s in metin.splitlines() if s.strip()]
    a_b_satir = sum(1 for s in satirlar if s.startswith(("A:", "B:")))
    return a_b_satir >= 3


def _dialog_parse(metin: str) -> list[tuple[str, str]]:
    """[(speaker, text), ...] döner."""
    out = []
    for satir in metin.splitlines():
        satir = satir.strip()
        if not satir: continue
        if satir.startswith("A:"):
            out.append(("A", satir[2:].strip()))
        elif satir.startswith("B:"):
            out.append(("B", satir[2:].strip()))
    return out


async def _tts_tek_segment(metin: str, voice: str) -> tuple[bytes, list]:
    """Bir segmenti edge-tts ile sesli yap. Audio bytes + cues döner."""
    import asyncio as _aio
    son_hata = None
    for deneme in range(3):
        try:
            iletisim = edge_tts.Communicate(text=metin, voice=voice, rate=HIZ, pitch=PERDE, volume=SES_SEVIYESI)
            audio = bytearray()
            cues = []
            async for chunk in iletisim.stream():
                if chunk["type"] == "audio":
                    audio.extend(chunk["data"])
                elif chunk["type"] in ("WordBoundary", "SentenceBoundary"):
                    cues.append((chunk["offset"], chunk["duration"], chunk["text"]))
            if audio and cues: return bytes(audio), cues
            raise RuntimeError("boş audio")
        except Exception as h:
            son_hata = h
            await _aio.sleep(min(2 ** (deneme + 2), 30))
    raise RuntimeError(f"TTS fail: {son_hata}")


async def _seslendir_dialog_async(metin: str, mp3_yolu: Path, ass_yolu: Path):
    """Dialog formatı için 2 sesle render et."""
    parcalar = _dialog_parse(metin)
    if not parcalar:
        # Parse fail → standart mod
        return await _seslendir_async(metin, mp3_yolu, ass_yolu)

    print(f"[seslendirici] DIALOG modu — {len(parcalar)} parça (A={SES} B={SES_IKINCI})")
    tum_cues = []
    audio_parcalar = []
    offset_ms = 0
    for speaker, txt in parcalar:
        voice = SES if speaker == "A" else SES_IKINCI
        audio, cues = await _tts_tek_segment(txt, voice)
        # Cues'leri offset'le kaydır
        for of, du, te in cues:
            tum_cues.append((of + offset_ms, du, te))
        audio_parcalar.append(audio)
        # En son cue'nun bitiş zamanı
        if cues:
            son = cues[-1]
            offset_ms += son[0] + son[1] + 200  # 200ms boşluk arası
        # Aralarda kısa silence ekle
        import io
        audio_parcalar.append(b"")  # placeholder

    # Audio dosyalarını birleştir + 200ms silence
    with open(mp3_yolu, "wb") as f:
        for ap in audio_parcalar:
            if ap: f.write(ap)
    if not tum_cues:
        raise RuntimeError("dialog cues boş")
    ass_yolu.write_text(_karaoke_ass(tum_cues), encoding="utf-8")
    print(f"   ↳ Dialog MP3 yazıldı, {len(tum_cues)} cue")


# ═══ 19 Ara: SÜRE KAPISI ════════════════════════════════════════════════════
# Leda bazen metne göre AŞIRI UZUN ses üretiyor ve kimse ölçmüyordu:
#   · run 48865934318 (11 Ara 20:10): 41 kelime → 121,56 sn ses → video PUBLIC
#     yayınlandı (normal oran 0,68 sn/kelime; o videoda 2,96)
#   · run 46597807064 (1 Ara 07:22): 56 kelime → 655,1 sn ses → montaj klip
#     başına 218 sn üretmeye çalıştı, koşu 35 dk zaman aşımında iptal oldu
# Kod yalnız kelime sayıyordu; seslendirmeden SONRA süre denetimi yoktu.
# Kural: süre, kelime sayısından beklenenin 1,6 katını YA DA 58 sn'yi aşarsa
# ses yeniden üretilir (en çok 2 kez). Yine olmazsa video ÜRETİLMEZ: koşu hata
# koduyla durur, montaj/yükleme adımları çalışmaz, yayın olmaz.
# Ölçülen normal aralık (n=59): 0,60-0,96 sn/kelime → 1,6 × 0,68 = 1,09 sn/kelime
# tavanı hiçbir normal koşuyu kesmez (en yavaş gerçek örnek 49 kelime / 47,3 sn
# = 0,965), 121 sn ve 655 sn vakalarını keser.
SN_KELIME_ORTANCA = 0.68          # Leda: 89 kelime/dk (n=80 video)
SURE_KATSAYI_AZAMI = 1.6
SURE_TAVAN_SN = 58.0
SURE_TABAN_KATSAYI = 0.40         # beklenenin %40'ından kısa = kesik/eksik ses
SES_YENIDEN_AZAMI = 2
CIKIS_KODU_SURE = 5


class SesSuresiHatasi(RuntimeError):
    """Ses süresi kapıdan geçmedi — video ÜRETİLMEMELİ. main() 5 koduyla çıkar."""


def _sure_kapisi(sure_sn: float, kelime_sayisi: int) -> str:
    """Sorun metni döner; boş dize = süre kabul."""
    beklenen = max(kelime_sayisi, 1) * SN_KELIME_ORTANCA
    if sure_sn > SURE_TAVAN_SN:
        return (f"süre {sure_sn:.1f} sn > {SURE_TAVAN_SN:.0f} sn tavanı "
                f"({kelime_sayisi} kelime için beklenen ~{beklenen:.0f} sn)")
    if sure_sn > beklenen * SURE_KATSAYI_AZAMI:
        return (f"süre {sure_sn:.1f} sn, {kelime_sayisi} kelime için beklenenin "
                f"({beklenen:.1f} sn) {sure_sn / beklenen:.1f} katı (tavan {SURE_KATSAYI_AZAMI})")
    if sure_sn < beklenen * SURE_TABAN_KATSAYI:
        return (f"süre {sure_sn:.1f} sn, {kelime_sayisi} kelime için beklenenin "
                f"({beklenen:.1f} sn) %{100 * sure_sn / beklenen:.0f}'i — ses kesik/eksik")
    return ""


def _mp3_suresi(mp3_yolu: Path) -> float | None:
    """Diskteki MP3'ün GERÇEK süresi (montajcının kullandığı ölçümün aynısı:
    mutagen). Ölçülemezse None — çağıran kapıyı atlar (fail-soft)."""
    try:
        from mutagen.mp3 import MP3
        return float(MP3(str(mp3_yolu)).info.length)
    except Exception as h:
        print(f"[seslendirici] MP3 süresi ölçülemedi: {str(h)[:70]}", flush=True)
        return None


async def _edge_cue_al(metin: str, denemeler: int = 3) -> tuple[list, int]:
    """
    edge-tts'ten SADECE kelime cue'larını al (ses atılır). (cues, toplam_tick).

    🔴 30 Kas — BU FONKSİYON ARTIK HATA FIRLATMAZ.
    Emre: "son akasha paylaşımı çok dijital ses olmuş, robotik olmuş."
    run 46470255246 (30 Kas 17:10): Leda sesi BAŞARIYLA üretilmişti; patlayan
    şey bu cue çağrısıydı — edge-tts 'The service closed the connection before
    sending any audio (close code 1006)' döndürdü (Microsoft tarafı geçici
    kapatma / IP kısıtı; hata metni edge-tts 7.4.1'de de var, sürüm regresyonu
    DEĞİL). İstisna _gemini_tts_dene'nin geniş except'ine düşüyordu → fonksiyon
    False dönüyor → hazır LEDA MP3'ü Emel sesiyle EZİLİYORDU. Üstelik
    gemini_tts hiç başarısız olmadığı için .ses_yedege_dustu bayrağı da
    yazılmıyordu: uyarı issue'su açılmadı, kusuru Emre kulakla yakaladı.
    Ölçüm: yayın yapan son 18 koşunun 17'si Leda, yalnız bu biri Emel
    (MP3 209 KB; Leda koşuları 450-890 KB).
    Altyazı zamanlaması SESİN KALİTESİNDEN SONRA gelir: cue alınamazsa
    çağıran taraf süreyi kelimelere böler, ses Leda kalır.
    """
    import asyncio as _aio
    son_hata = None
    for deneme in range(denemeler):
        try:
            iletisim = edge_tts.Communicate(text=metin, voice=SES, rate="+0%",
                                            pitch="+0Hz", volume=SES_SEVIYESI)
            cues: list[tuple[int, int, str]] = []
            async for chunk in iletisim.stream():
                if chunk["type"] in ("WordBoundary", "SentenceBoundary"):
                    cues.append((chunk["offset"], chunk["duration"], chunk["text"]))
            toplam = (cues[-1][0] + cues[-1][1]) if cues else 0
            if cues:
                return cues, toplam
            son_hata = RuntimeError("cue listesi boş döndü")
        except Exception as h:
            son_hata = h
        if deneme + 1 < denemeler:
            await _aio.sleep(2 ** deneme)       # 1s, 2s
    print(f"[seslendirici] ⚠️ edge cue alınamadı "
          f"({type(son_hata).__name__}: {str(son_hata)[:90]}) → süre kelimelere "
          f"bölünecek, LEDA sesi KORUNUYOR", flush=True)
    return [], 0


# Türkçe TTS telaffuz düzeltmesi — yabancı isimler doğru SESLENDİRİLSİN ama
# altyazıda DOĞRU yazım kalsın. Sese fonetik metin, cue'lara orijinal verilir.
import re as _re
_TELAFFUZ_HARITASI = [
    (_re.compile(r"\bJung\b", _re.IGNORECASE), "Yung"),  # Carl Jung → "Yung" (Yang DEĞİL); 'Jung'un' yakalar, 'jungle' yakalamaz
    (_re.compile(r"\bCarl\b", _re.IGNORECASE), "Karl"),  # Carl → "Karl"
]


def _telaffuz_duzelt(metin: str) -> str:
    """Yalnızca SESE giden metni fonetikleştir (altyazı/cue orijinal kalır)."""
    for pat, rep in _TELAFFUZ_HARITASI:
        metin = pat.sub(rep, metin)
    return metin


async def _gemini_tts_dene(metin: str, mp3_yolu: Path, ass_yolu: Path,
                           sure_kapisi: bool = False) -> bool:
    """
    Ana ses Gemini TTS (doğal). Altyazı zamanlaması edge-tts cue'larından
    alınıp Gemini ses süresine ÖLÇEKLENİR. Başarılıysa True döner.
    """
    try:
        import gemini_tts
    except ImportError:
        return False
    try:
        # 1) Gemini sesi üret (bloklayıcı → thread'e at)
        import asyncio as _aio
        ses_metni = _telaffuz_duzelt(metin)  # ses "Yung" der; cue/altyazı "Jung" kalır
        # 19 Ara: SÜRE KAPISI — üretilen sesin gerçek süresi ölçülür (bkz. üstteki
        # not: 41 kelime → 121 sn public yayınlandı). Kapıdan geçmezse AYNI sesle
        # (Leda, ayarlara dokunmadan) yeniden üretilir; en çok SES_YENIDEN_AZAMI kez.
        kelime_sayisi = len(metin.split())
        sure_sn, sure_sorunu = None, ""
        for ses_deneme in range(1 + (SES_YENIDEN_AZAMI if sure_kapisi else 0)):
            sure_sn = await _aio.to_thread(gemini_tts.seslendir, ses_metni, mp3_yolu)
            if not sure_sn:
                return False
            sure_sorunu = _sure_kapisi(sure_sn, kelime_sayisi) if sure_kapisi else ""
            if not sure_sorunu:
                break
            print(f"[seslendirici] ⏱️ SÜRE KAPISI RED ({ses_deneme + 1}/"
                  f"{1 + SES_YENIDEN_AZAMI}): {sure_sorunu}", flush=True)
        if sure_sorunu:
            # Bozuk MP3 diskte kalmasın: montajcı "en son MP3"ü alır.
            try:
                mp3_yolu.unlink(missing_ok=True)
            except Exception:
                pass
            raise SesSuresiHatasi(
                f"Leda {1 + SES_YENIDEN_AZAMI} denemede de kabul edilebilir süre "
                f"üretmedi — {sure_sorunu}")
        # edge cue'ları 100ns TICK biriminde (1sn = 10_000_000 tick). _karaoke_ass
        # bu birimi bekler (offset/10000 = ms). Ölçeği AYNI birimde yap.
        gemini_tick = int(sure_sn * 10_000_000)
        # 2) edge-tts'ten kelime cue'ları (ses atılır, sadece zamanlama)
        cues, edge_tick = await _edge_cue_al(metin)
        if not cues or edge_tick <= 0:
            # cue alınamadıysa: süreyi kelimelere eşit böl (kaba ama çalışır)
            kelimeler = metin.split()
            if not kelimeler:
                return False
            # 30 Kas: eşit bölme yerine HARF SAYISINA göre ağırlıklı — "bilinçdışı"
            # ile "o" aynı süreyi almasın. Cue alınamadığında tek dayanağımız bu.
            agirlik = [max(len(k), 1) for k in kelimeler]
            toplam_ag = sum(agirlik)
            cues, imlec = [], 0
            for k, a in zip(kelimeler, agirlik):
                sure = int(gemini_tick * a / toplam_ag)
                cues.append((imlec, sure, k))
                imlec += sure
            cue_kaynak = "harf ağırlıklı — edge cue YOK"
        else:
            # 3) Gemini ses süresine lineer ölçekle (tick → tick, oran boyutsuz)
            o = gemini_tick / edge_tick
            cues = [(int(of * o), int(du * o), te) for (of, du, te) in cues]
            cue_kaynak = "edge'den ölçekli"
        ass_yolu.write_text(_karaoke_ass(cues), encoding="utf-8")
        # 30 Kas: kaynağı DOĞRU yaz. Eskiden cue harf-ağırlıklı üretilse de
        # "edge'den ölçekli" diyordu; yanıltıcı log teşhisi geciktiriyor.
        print(f"[seslendirici] Gemini TTS (Leda) ✓ — {sure_sn:.1f}sn, "
              f"{len(cues)} cue ({cue_kaynak})", flush=True)
        return True
    except SesSuresiHatasi:
        # 19 Ara: süre hatası aşağıdaki geniş except'e DÜŞMEMELİ — düşerse
        # fonksiyon False döner ve video sessizce Emel sesiyle yayınlanır
        # (30 Kas'taki cue hatasıyla aynı tuzak). Kural: süre tutmuyorsa video YOK.
        raise
    except Exception as h:
        print(f"[seslendirici] Gemini TTS hata: {str(h)[:140]} → edge-tts", flush=True)
        return False


async def _seslendir_async(metin: str, mp3_yolu: Path, ass_yolu: Path,
                           sure_kapisi: bool = False) -> None:
    """
    MP3 ses + viral-Shorts stili ASS altyazı (sarı keyword highlight).
    Dialog formatı ('A:' / 'B:') varsa otomatik 2 ses kullanır.
    Ana ses: Gemini TTS (Leda). Fallback: edge-tts.
    """
    # FAZ 8: Dialog detect
    if _dialog_mu(metin):
        return await _seslendir_dialog_async(metin, mp3_yolu, ass_yolu)

    # 26 Haz: Gemini TTS (Leda) ana ses — doğal/insan gibi. edge-tts'ten SADECE
    # kelime cue'larını al, Gemini süresine lineer ölçekle (aynı metin/sıra).
    if await _gemini_tts_dene(metin, mp3_yolu, ass_yolu, sure_kapisi=sure_kapisi):
        return

    # 🔊 30 Kas — SESSİZ SES DEĞİŞİMİ YASAK. Bayrağı şimdiye kadar yalnız
    # gemini_tts kendi 6 denemesi de tükenince yazıyordu; Leda üretildiği HALDE
    # yedeğe düşen yol (cue hatası) bayraksızdı → run 46470255246'da uyarı
    # issue'su açılmadı. Artık yedeğe DÜŞÜLDÜYSE sebep ne olursa olsun yazılır.
    try:
        _bayrak = Path(__file__).parent / ".ses_yedege_dustu"
        if not _bayrak.exists():
            _bayrak.write_text(
                f"Video Akasha'nın onaylı sesiyle (Leda / Gemini TTS) DEĞİL, "
                f"acil yedek sesle ({SES}) yayınlandı.\n\n"
                "Gemini TTS'in kendi hata bayrağı yoksa sebep Leda değil, "
                "edge-tts cue çağrısı ya da seslendirme zinciridir — adım "
                "logunda 'Gemini TTS hata:' satırına bakın.\n\n"
                "Akasha'nın onaylı sesi LEDA'dır; Emel yalnızca acil yedektir "
                "(1 Ağu'da Emel sesli İkarus kopyaları bu yüzden gizlenmişti).\n",
                encoding="utf-8")
    except Exception:
        pass

    import asyncio as _aio
    son_hata: Exception | None = None
    for deneme in range(5):
        try:
            iletisim = edge_tts.Communicate(
                text=_telaffuz_duzelt(metin),
                voice=SES,
                rate=HIZ,
                pitch=PERDE,
                volume=SES_SEVIYESI,
            )
            cues: list[tuple[int, int, str]] = []
            with open(mp3_yolu, "wb") as ses:
                async for chunk in iletisim.stream():
                    if chunk["type"] == "audio":
                        ses.write(chunk["data"])
                    elif chunk["type"] in ("WordBoundary", "SentenceBoundary"):
                        cues.append((chunk["offset"], chunk["duration"], chunk["text"]))
            if not cues:
                raise RuntimeError("edge-tts hiç altyazı zamanlaması döndürmedi.")
            ass_yolu.write_text(_karaoke_ass(cues), encoding="utf-8")
            return
        except Exception as hata:
            son_hata = hata
            bekle = min(2 ** (deneme + 2), 60)
            print(
                f"[seslendirici] edge-tts hata ({type(hata).__name__}) — "
                f"{bekle}s sonra yeniden ({deneme+1}/5)",
                flush=True,
            )
            await _aio.sleep(bekle)
    raise RuntimeError(f"edge-tts 5 denemede de başarısız: {son_hata}")


def seslendir(metin: str, mp3_yolu: Path, ass_yolu: Path,
              sure_kapisi: bool = False) -> None:
    """sure_kapisi=True yalnız Shorts hattında (main) verilir. Varsayılan False:
    trailer_uret.py bu işlevi uzun tanıtım metniyle çağırıyor, 58 sn tavanı
    orada geçerli değil."""
    asyncio.run(_seslendir_async(metin, mp3_yolu, ass_yolu, sure_kapisi=sure_kapisi))
    if not sure_kapisi:
        return
    # 19 Ara: İKİNCİ EMNİYET — hangi yoldan gelirse gelsin (Leda ya da acil
    # yedek Emel) diskteki MP3'ün gerçek süresi son kez ölçülür.
    sure = _mp3_suresi(mp3_yolu)
    if sure is None:
        return
    sorun = _sure_kapisi(sure, len(metin.split()))
    if sorun:
        for yol in (mp3_yolu, ass_yolu):
            try:
                yol.unlink(missing_ok=True)
            except Exception:
                pass
        raise SesSuresiHatasi(f"son ölçüm (MP3 dosyası): {sorun}")
    if sure < 30.0:
        print(f"[seslendirici] ⚠️ ses {sure:.1f} sn — hedef bandın (30-35 sn) altında", flush=True)
    print(f"[seslendirici] ⏱️ süre kapısı OK — {sure:.1f} sn / {len(metin.split())} kelime "
          f"({sure / max(len(metin.split()), 1):.2f} sn/kelime)", flush=True)


def main() -> int:
    try:
        CIKTI_KLASORU.mkdir(exist_ok=True)
        damga = datetime.now().strftime("%Y%m%d_%H%M%S")

        print("[seslendirici] İlk haber okunuyor...")
        haber = ilk_haberi_oku()
        print(f"  → {haber['baslik']}")

        print("[seslendirici] Gemini ile senaryo üretiliyor...")
        taslak = senaryo_uret(haber)
        print("─" * 60)
        print(taslak)
        print("─" * 60)

        print("[seslendirici] Senaryo denetime gönderiliyor...")
        final_metin = senaryoyu_denetlet(taslak, haber)
        print("─" * 60)
        print("FİNAL METİN:")
        print(final_metin)
        print("─" * 60)

        txt_yolu = CIKTI_KLASORU / f"senaryo_{damga}.txt"
        mp3_yolu = CIKTI_KLASORU / f"seslendirme_{damga}.mp3"
        ass_yolu = CIKTI_KLASORU / f"altyazi_{damga}.ass"
        txt_yolu.write_text(final_metin, encoding="utf-8")

        _ses_kilidini_dogrula()
        # 🔴 16 Eyl — ALTYAZI İMLASI. Altyazılar bu senaryo metninden üretiliyor,
        # dolayısıyla imla kapısı SESLENDİRMEDEN ÖNCE uygulanmalı ki hem okunan
        # metin hem ekrandaki yazı düzgün olsun. (Emre: "alt yazılarda ve
        # açıklamalarda yazım ve imla kurallarına uyulsun.")
        try:
            import imla
            _ham = final_metin
            final_metin = imla.duzelt(final_metin)
            if final_metin != _ham:
                print("[seslendirici] ✍️ imla kapısı senaryoyu düzeltti", flush=True)
                # 19 Ara: TXT de düzeltilmiş metni taşısın — montajcı ve
                # yükleyici bu dosyayı okuyor; eskiden TXT ham, ses/altyazı
                # düzeltilmiş kalıyordu.
                txt_yolu.write_text(final_metin, encoding="utf-8")
        except Exception as _ih:
            print(f"[seslendirici] imla kapısı atlandı: {str(_ih)[:70]}", flush=True)

        print(f"[seslendirici] edge-tts ile ses + ASS altyazı üretiliyor ({SES})...")
        try:
            seslendir(final_metin, mp3_yolu, ass_yolu, sure_kapisi=True)
        except SesSuresiHatasi as hata:
            # 19 Ara: SÜRE KAPISI TUTMADI → VİDEO YOK. Bu koşunun çıktıları
            # silinir (montajcı yarım dosya bulmasın) ve adım hata koduyla biter;
            # workflow'da montaj/yükleme adımları `if: success()` ile atlanır.
            for yol in (mp3_yolu, ass_yolu, txt_yolu):
                try:
                    yol.unlink(missing_ok=True)
                except Exception:
                    pass
            print(f"[seslendirici] ⛔ SÜRE KAPISI: video üretilmeyecek — {hata}",
                  file=sys.stderr, flush=True)
            return CIKIS_KODU_SURE

        boyut_kb = mp3_yolu.stat().st_size / 1024
        ass_dialog = ass_yolu.read_text(encoding="utf-8").count("Dialogue:")
        print(f"[seslendirici] MP3 hazır: {mp3_yolu.name} ({boyut_kb:.1f} KB)")
        print(f"[seslendirici] ASS hazır: {ass_yolu.name} ({ass_dialog} altyazı bloğu, sarı vurgulu)")
        print(f"[seslendirici] TXT hazır: {txt_yolu.name}")

        # 19 Ara: senaryo yan dosyası + iskelet/açılış hafızası. İkisi de
        # fail-soft: yazılamazsa video yine çıkar.
        _meta_yaz(CIKTI_KLASORU / f"senaryo_{damga}.json", final_metin, mp3_yolu)
        if SON_URETIM.get("iskelet_idx") is not None:
            _durum_kaydet(int(SON_URETIM["iskelet_idx"]), final_metin)
        return 0
    except (FileNotFoundError, ValueError) as hata:
        print(f"[seslendirici] Veri hatası: {hata}", file=sys.stderr)
        return 2
    except RuntimeError as hata:
        print(f"[seslendirici] Gemini/bridge hatası: {hata}", file=sys.stderr)
        return 3
    except OSError as hata:
        print(f"[seslendirici] Dosya/ağ hatası: {hata}", file=sys.stderr)
        return 4


def _meta_yaz(yol: Path, senaryo: str, mp3_yolu: Path) -> None:
    """ses_ciktilari/senaryo_<damga>.json — senaryonun DÜRÜST kaydı: hangi model
    yazdı, kaç çağrı gitti, hangi kapı tutmadı, ses kaç saniye, yedek sese
    düşüldü mü. (Ekran kancası alanı BİLEREK yok: montajcı kendi çağrısında
    üretiyor; burada 'kanca' yazılırsa onu ezer.)"""
    try:
        import hook_predictor as _hp
        veri = dict(SON_URETIM)
        veri.pop("iskelet_idx", None)
        veri.update({
            "kelime": len(senaryo.split()),
            "acilis": _hp.ilk_cumle(senaryo),
            "acilis_kelime": _hp.acilis_kelime_say(_hp.ilk_cumle(senaryo)),
            "kapanis": _hp.son_cumle(senaryo),
            "sure_sn": _mp3_suresi(mp3_yolu),
            "metin_denetimi": ("DENETLENMEDI" if _os.environ.get("GEMINI_TASARRUF") == "1"
                               else "YAPILDI"),
            "ses_yedege_dustu": (Path(__file__).parent / ".ses_yedege_dustu").exists(),
        })
        yol.write_text(json.dumps(veri, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[seslendirici] META hazır: {yol.name}", flush=True)
    except Exception as h:
        print(f"[seslendirici] meta yazılamadı: {str(h)[:80]}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
