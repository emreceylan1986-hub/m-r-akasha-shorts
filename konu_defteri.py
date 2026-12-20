# -*- coding: utf-8 -*-
"""
konu_defteri.py — Akasha konu TEKRAR KORUMASI + BAŞLIK KALIBI ROTASYONU.

Tamamı deterministik Python: Gemini çağrısı YOK, ağ isteği YOK.

# 19 Ara: NEDEN VAR (ölçüm: yuklemeler.json son 150 başlık, 11 Kas-18 Ara)
#   - 150 başlığın 101'i tekrar eden temada (%49 tekrar); 17 Ara'da üç video art arda
#     "çamurlu su", 18 Ara'da 2 saat arayla iki "sabah unutulan rüya" videosu çıktı.
#   - Eski süzgeç (haberci._basit_baslik_kelimeleri) r"[a-z]{3,}" ile Türkçe harfte
#     kelimeyi bölüyordu ('çamurlu' → 'amurlu', 'rüyalar' → 'yalar'), stopword listesi
#     İngilizceydi ve yalnız son 50 başlığa bakıyordu.
#   - Geçmiş anahtarı URL'ydi; 874 adresle doyunca 1. tur 0 konu veriyor, 2. tur geçmişi
#     tamamen atlıyordu (72 koşunun 36'sı).
#   Burada geçmiş anahtarı URL değil KAYNAK (düşünür) + TEMA'dır:
#     · aynı kaynak + aynı tema 30 gün kapalı
#     · aynı gün aynı tema ASLA
#     · aynı düşünür art arda iki videoda yok (ve aynı gün en çok 1)
#     · yakın-kopya başlık (Türkçe-güvenli kök örtüşmesi) 60 gün kapalı
#   Geçmiş iki yerden okunur, ikisi de ZATEN state_push.sh ile commit ediliyor:
#     1) yuklemeler.json başlıkları (gerçekten yayınlananlar; düşünür/tema başlıktan bulunur)
#     2) haber_gecmisi.json içindeki "konu://..." satırları (haberci'nin seçtiği konunun
#        kesin anahtarı). Ayrı bir defter dosyası açılmadı: state_push.sh'a dokunmadan
#        kalıcı olsun diye satırlar mevcut 'islenen_url' listesine yazılıyor.
"""
from __future__ import annotations

import json
import random
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from datetime import datetime, timedelta, timezone
from pathlib import Path

KOK = Path(__file__).parent
YUKLEMELER_DOSYASI = KOK / "yuklemeler.json"
GECMIS_DOSYASI = KOK / "haber_gecmisi.json"
HAVUZ_DOSYASI = KOK / "konu_havuzu.json"

# ── Kural pencereleri ────────────────────────────────────────────────────────
AYNI_KONU_GUN = 45        # aynı havuz anahtarı
# 19 Ara (denetim): 30 gün + 123 konuluk havuz = havuz her 30 günde AYNEN başa sarıyordu
# (90 günlük benzetim: 360 videoda 121 birebir tekrar başlık, tekrar aralığı medyan 30
# gün). Havuz 186 konuya çıktı (4 video/gün ≈ 46 gün); konu penceresi 45 gün. Aynı
# BAŞLIK ise hiç tekrar yayınlanmaz (bkz. havuzdan_sec: yayınlanmış başlık kümesi).
HAVUZ_AZ_UYARI = 20       # son 30 günde kullanılmamış konu bunun altına inerse uyarı
KAYNAK_TEMA_GUN = 30      # aynı düşünür + ortak tema
BENZER_BASLIK_GUN = 60    # yakın-kopya başlık
# 19 Ara ölçüm: son 150 başlıkta Lao Tzu/Tao 32, Jung 24, Mucizeler Kursu 23; art arda
# aynı kaynak 31/149 geçiş. 4 Tem Emre: "Jung'a boğulduk". Bu üç kaynak için "son N
# konuda geçtiyse seçme" tabanı (genel kural zaten art arda + günde 1'i yasaklıyor).
# Saatle ölçülür (olay sayısıyla değil): aynı video hem yayın hem defter kaydı olarak iki kez
# görünebildiği için sayım yanıltır. 30 saat ≈ "en çok gün aşırı".
DUSUNUR_MIN_SAAT = {"jung": 36, "lao-tzu": 30, "acim": 30, "cakra": 36}

DEFTER_ONEK = "konu://"


# ═════════════════════════════════════════════════════════════════════════════
# 1) TÜRKÇE-GÜVENLİ NORMALİZASYON
# ═════════════════════════════════════════════════════════════════════════════
_TR_HARF = set("çğıöşü")
_TIRNAKLAR = str.maketrans({"’": "'", "‘": "'", "`": "'", "´": "'", "ʼ": "'", "ʻ": "'",
                            "“": '"', "”": '"', "–": "-", "—": "-"})


def tr_kucult(metin: str) -> str:
    """Türkçe'ye uygun küçük harf + şapka/aksan temizliği.

    'İ'.lower() Python'da 'i̇' (i + birleşen nokta) verir, 'I'.lower() ise 'i' olur
    (Türkçede 'ı' olmalı). Önce bu ikisi elle çevrilir. â/î/û ve ñ/ā gibi aksanlı
    harfler tabanına iner (Mevlânâ → mevlana, Gazzâlî → gazzali, Patañjali → patanjali);
    ç ğ ı ö ş ü KORUNUR (açık ≠ acı, kör ≠ kor).
    """
    s = unicodedata.normalize("NFC", metin or "").translate(_TIRNAKLAR)
    s = s.replace("İ", "i").replace("I", "ı").lower()
    cikti = []
    for ch in s:
        if ch.isascii() or ch in _TR_HARF:
            cikti.append(ch)
            continue
        taban = "".join(c for c in unicodedata.normalize("NFD", ch)
                        if not unicodedata.combining(c))
        cikti.append(taban if taban and taban.isascii() else " ")
    return "".join(cikti)


_SOZCUK_RE = re.compile(r"[a-zçğıöşü]+")
_KESME_EKI_RE = re.compile(r"'[a-zçğıöşü]+")


def sozcukler(metin: str) -> list[str]:
    """Türkçe harfleri bölmeden sözcük listesi. Kesme işaretinden sonraki ek atılır
    (Tzu'ya → tzu, Jing'in → jing, İbnü'l-Arabî → ibnü + arabi)."""
    s = _KESME_EKI_RE.sub(" ", tr_kucult(metin))
    return _SOZCUK_RE.findall(s)


# İşlev sözcükleri (anlam taşımaz)
ATIL = set("""
ve ile bir bu şu o da de ki mi mı mu mü için gibi göre kadar daha en çok her ne neden
niçin nasıl ama fakat değil değildir olan olur olmak olduğunda olunca ise aslında sadece
yalnızca tek kendi kendini kendine senin sen seni sana sende onun onu ona ya veya hem hiç
şey şeyi zaman var yok der diye işte bile ancak yerine sonra önce içinde içindeki arasında
üzerine karşı tüm bütün bazı aynı ben bana beni biz siz o an anda ama eder etmek eden
olabilir hâlâ hala artık böyle şöyle öyle üç iki dört beş yedi
a an the of in on at to for and or
""".split())

# 19 Ara ölçüm: bu kökler kanalın 678 başlığında o kadar sık geçiyor ki (zihin/ruh/kalp
# başlıkların beşte birinden fazlasında) "aynı konu" işareti SAYILMAZ. Yakın-kopya
# hesabında atılır; tema tablosu ayrıca çalışır.
SOLUK_KOKLER = {
    "zihi", "zihn", "ruh", "ruhu", "kalp", "kalb", "insa", "haya", "gerç", "büyü", "güç",
    "gücü", "sır", "sırr", "öz", "özü", "özün", "içse", "için", "dış", "düny", "deri",
    "gizl", "yol", "yolu", "huzu", "haki", "şey", "kayn", "sebe", "anla", "ilah",
    "ayna", "çakr", "sakl", "yüce", "derd",
    # kalıp sözcükleri konu taşımaz ("... adamın öyküsü", "... hikâyesi")
    "öykü", "hika", "kıss", "adam",
    # 19 Ara örnek-dışı denetim: "…ardındaki illüzyon" iki ilgisiz başlığı eşledi
    "ardı",
}

KOK_UZUNLUK = 4  # 19 Ara: 4 ve 5 gerçek başlıklarda denendi (test_AK_konu/olc_benzerlik.py)


def _kok(sozcuk: str) -> str:
    return sozcuk[:KOK_UZUNLUK]


# ═════════════════════════════════════════════════════════════════════════════
# 2) DÜŞÜNÜR / GELENEK TESPİTİ
# ═════════════════════════════════════════════════════════════════════════════
# (kimlik, görünen ad, gelenek, takma adlar — tr_kucult edilmiş metinde aranır)
# gelenek: dogu · tasavvuf · bati · psikoloji · modern · yoga
DUSUNURLER: list[tuple[str, str, str, tuple[str, ...]]] = [
    ("lao-tzu", "Lao Tzu", "dogu", ("lao tzu", "lao tse", "laozi", "tao te", "=tao", "taocu", "taoizm", "wu-wei", "wu wei")),
    ("chuang-tzu", "Chuang Tzu", "dogu", ("chuang tzu", "zhuangzi", "çuang tzu")),
    ("buda", "Buda", "dogu", ("buda", "buddha", "dhammapada", "budizm", "budist")),
    ("zen", "Zen", "dogu", ("=zen",)),
    ("konfucyus", "Konfüçyüs", "dogu", ("konfüçyüs", "konfuçyus", "confucius")),
    ("patanjali", "Patanjali", "dogu", ("patanjali", "yoga sutra")),
    ("gita", "Bhagavad Gita", "dogu", ("bhagavad",)),
    ("cakra", "Yoga geleneği", "yoga", ("çakra", "anahata", "manipura", "muladhara", "vişuddha", "sakral", "solar pleksus", "üçüncü göz", "kundalini")),
    ("acim", "Mucizeler Kursu", "modern", ("mucizeler kursu", "acim", "course in miracles")),
    ("jung", "Carl Jung", "psikoloji", ("jung",)),
    ("mevlana", "Mevlânâ", "tasavvuf", ("mevlana", "mesnevi", "rumi")),
    ("yunus-emre", "Yunus Emre", "tasavvuf", ("yunus emre", "yunus")),
    ("gazali", "Gazâlî", "tasavvuf", ("gazali", "gazzali")),
    ("ibn-arabi", "İbn Arabî", "tasavvuf", ("ibn arabi", "ibn-i arabi", "ibnü -arabi", "ibnü arabi", "ibnül arabi")),
    ("haci-bektas", "Hacı Bektâş-ı Velî", "tasavvuf", ("hacı bektaş", "bektaş")),
    ("niyazi-misri", "Niyâzî-i Mısrî", "tasavvuf", ("niyazi", "mısri")),
    ("ibrahim-hakki", "Erzurumlu İbrahim Hakkı", "tasavvuf", ("ibrahim hakkı",)),
    ("attar", "Feridüddin Attâr", "tasavvuf", ("attar", "simurg")),
    ("rabia", "Râbia el-Adeviyye", "tasavvuf", ("rabia",)),
    ("sadi", "Sa'dî-i Şîrâzî", "tasavvuf", ("=sadi", "gülistan")),
    ("hallac", "Hallâc-ı Mansûr", "tasavvuf", ("hallac", "hallaç")),
    ("suhreverdi", "Sühreverdî", "tasavvuf", ("sühreverdi",)),
    ("bestami", "Bâyezîd-i Bistâmî", "tasavvuf", ("bestami", "bistami", "bayezid")),
    ("tirmizi", "Hakîm Tirmizî", "tasavvuf", ("tirmizi",)),
    ("kuseyri", "Kuşeyrî", "tasavvuf", ("kuşeyri",)),
    ("rabbani", "İmam Rabbânî", "tasavvuf", ("rabbani",)),
    ("hudayi", "Aziz Mahmud Hüdâyî", "tasavvuf", ("hüdayi",)),
    ("marcus-aurelius", "Marcus Aurelius", "bati", ("marcus aurelius", "aurelius")),
    ("epiktetos", "Epiktetos", "bati", ("epiktetos", "epictetus")),
    ("seneca", "Seneca", "bati", ("seneca",)),
    ("musonius", "Musonius Rufus", "bati", ("musonius",)),
    ("stoa", "Stoacılar", "bati", ("stoa",)),
    ("sokrates", "Sokrates", "bati", ("sokrates",)),
    ("platon", "Platon", "bati", ("platon", "eflatun")),
    ("aristoteles", "Aristoteles", "bati", ("aristoteles", "aristo")),
    ("herakleitos", "Herakleitos", "bati", ("herakleitos",)),
    ("diogenes", "Diogenes", "bati", ("diogenes", "diyojen")),
    ("epikuros", "Epikuros", "bati", ("epikuros",)),
    ("pascal", "Pascal", "bati", ("pascal",)),
    ("spinoza", "Spinoza", "bati", ("spinoza",)),
    ("leibniz", "Leibniz", "bati", ("leibniz",)),
    ("kierkegaard", "Kierkegaard", "bati", ("kierkegaard",)),
    ("schopenhauer", "Schopenhauer", "bati", ("schopenhauer",)),
    ("nietzsche", "Nietzsche", "bati", ("nietzsche",)),
    ("thoreau", "Thoreau", "bati", ("thoreau", "walden")),
    ("camus", "Albert Camus", "bati", ("camus", "sisifos")),
    ("rilke", "Rilke", "bati", ("rilke",)),
    ("tolstoy", "Tolstoy", "bati", ("tolstoy",)),
    ("dostoyevski", "Dostoyevski", "bati", ("dostoyevski", "karamazov")),
    ("hesse", "Hermann Hesse", "bati", ("hesse", "siddhartha")),
    ("weil", "Simone Weil", "bati", ("simone weil",)),
    ("gibran", "Halil Cibran", "modern", ("cibran", "gibran")),
    ("krishnamurti", "Krishnamurti", "modern", ("krishnamurti", "krişnamurti")),
    ("frankl", "Viktor Frankl", "psikoloji", ("frankl",)),
    ("fromm", "Erich Fromm", "psikoloji", ("fromm",)),
    ("adler", "Alfred Adler", "psikoloji", ("adler",)),
    ("rogers", "Carl Rogers", "psikoloji", ("carl rogers", "rogers")),
    ("winnicott", "Winnicott", "psikoloji", ("winnicott",)),
    ("zeigarnik", "Bluma Zeigarnik", "psikoloji", ("zeigarnik",)),
    ("gestalt", "Gestalt", "psikoloji", ("gestalt",)),
    ("festinger", "Leon Festinger", "psikoloji", ("festinger", "bilişsel çelişki")),
    ("seligman", "Martin Seligman", "psikoloji", ("seligman", "öğrenilmiş çaresizlik")),
    ("gilovich", "Thomas Gilovich", "psikoloji", ("gilovich", "spot ışığı")),
    ("wegner", "Daniel Wegner", "psikoloji", ("wegner", "beyaz ayı")),
    ("lieberman", "Matthew Lieberman", "psikoloji", ("lieberman",)),
    ("brickman", "Brickman ve Campbell", "psikoloji", ("brickman", "hedonik")),
    ("clance", "Clance ve Imes", "psikoloji", ("clance", "sahtekarlık", "sahtekar")),
    ("csikszentmihalyi", "Mihaly Csikszentmihalyi", "psikoloji", ("csikszentmihalyi", "akış hali")),
    ("neff", "Kristin Neff", "psikoloji", ("neff", "öz-şefkat", "öz şefkat")),
    ("bowlby", "John Bowlby", "psikoloji", ("bowlby", "bağlanma kuramı", "bağlanma teorisi")),
    ("baumeister", "Roy Baumeister", "psikoloji", ("baumeister",)),
    ("nolen-hoeksema", "Susan Nolen-Hoeksema", "psikoloji", ("nolen", "ruminasyon")),
    ("freud", "Freud", "psikoloji", ("freud",)),
]
# Açık ad yoksa kavramdan düşünür çıkarımı (yalnız tek anlamlı kavramlar)
_KAVRAMDAN_DUSUNUR = (
    ("jung", ("arketip", "=anima", "=animus", "persona", "sinkronisite", "kolektif bilinç", "bireyleşme")),
)
_DUSUNUR_BILGI = {k: (ad, gel) for k, ad, gel, _ in DUSUNURLER}
# Yakın-kopya hesabında düşünür adlarının kökleri sayılmaz ("Lao Tzu'ya göre" iki
# başlığı benzer yapmasın; benzerlik İÇERİKTEN gelsin).
_AD_KOKLERI = {_kok(w) for _, _, _, takma in DUSUNURLER for t in takma
               for w in _SOZCUK_RE.findall(t)}
_AD_KOKLERI -= {_kok(w) for w in ("simurg", "sisifos", "çakra", "üçüncü", "göz")}
_AD_KOKLERI |= {_kok(w) for w in ("carl", "kursu", "mucizeler", "jing", "ching", "king", "tzu",
                                  "öğretisi", "kuramı", "kuramına", "bölüm", "ders", "dersi")}

_GORE_ONCESI_RE = re.compile(r"^(.{2,48}?)'?\s*[a-zçğıöşü]*\s+göre\b")


def _slug(metin: str) -> str:
    cevir = str.maketrans("çğıöşü", "cgiosu")
    return "-".join(_SOZCUK_RE.findall(tr_kucult(metin))).translate(cevir)[:40]


_ZAMIRLER = {"sana", "bana", "ona", "bize", "size", "buna", "şuna", "kime", "neye", "sence"}


def _takma_var(takma: str, s: str, s_eksiz: str, ws: list[str]) -> bool:
    """'=x' tam sözcük; diğerleri sözcük BAŞINDAN eşleşir (ek alabilir: jung'un, stoacı)."""
    if takma.startswith("="):
        return takma[1:] in ws
    desen = r"(?<![a-zçğıöşü])" + re.escape(takma)
    return bool(re.search(desen, s) or re.search(desen, s_eksiz))


@lru_cache(maxsize=8192)
def dusunur_bul(baslik: str) -> tuple[str, str]:
    """Başlıktan (düşünür kimliği, gelenek). Bulunamazsa ('', '')."""
    s = tr_kucult(baslik)
    s_eksiz = _KESME_EKI_RE.sub(" ", s) + " "
    ws = sozcukler(baslik)
    for kimlik, _ad, gelenek, takma in DUSUNURLER:
        if any(_takma_var(t, s, s_eksiz, ws) for t in takma):
            return kimlik, gelenek
    for kimlik, kavramlar in _KAVRAMDAN_DUSUNUR:
        if any(_takma_var(k, s, s_eksiz, ws) for k in kavramlar):
            return kimlik, _DUSUNUR_BILGI[kimlik][1]
    # Tabloda olmayan "X'e göre ..." → X'in kendisi kimlik olur (ör. "İbn Hazm'a göre")
    m = _GORE_ONCESI_RE.match(_KESME_EKI_RE.sub("'", s))
    if m:
        ad = _slug(m.group(1))
        if ad and ad not in _ZAMIRLER:
            return "x-" + ad, ""
    return "", ""


def dusunur_adi(kimlik: str) -> str:
    return _DUSUNUR_BILGI.get(kimlik, (kimlik, ""))[0]


# ═════════════════════════════════════════════════════════════════════════════
# 3) TEMA TESPİTİ
# ═════════════════════════════════════════════════════════════════════════════
# Her tema: sözcük ÖNEKLERİ listesi. "=x" tam sözcük eşleşmesi, "a+b" ikisi birden.
# Önekler tr_kucult edilmiş (ç ğ ı ö ş ü korunmuş) sözcüklere uygulanır.
TEMALAR: dict[str, tuple[str, ...]] = {
    "durulma": ("çamur", "bulanı", "berrak", "durul", "durgun", "dindiğ", "dingin"),
    "sessizlik": ("sessizli", "sükut", "sükun", "gürültü", "konuşmaz", "söylenmeyen", "susma",
                  "sustu", "susan", "=sus", "hamuş"),
    "su": ("=su", "=suyu", "=suyun", "=sudan", "=suya", "damla"),
    "esneklik": ("esne", "eğil", "bambu", "bükül", "=katı", "sert"),
    "bosluk": ("boşlu", "boşal", "vazo", "çömle", "fincan", "=boş"),
    "yetinme": ("yetin", "dolan", "dolma", "taşan", "taşar", "zirve", "fazla", "=az", "azla"),
    "liderlik": ("lider", "rehber", "=usta", "yöneti", "önder"),
    "zorlamama": ("zorlama", "=wu", "akış", "eylemsiz", "çaba", "diren", "teslim", "düzeltme", "müdahale"),
    "adlandirma": ("etiket", "tanım", "adını", "adland", "isim"),
    "golge": ("gölge", "yüzleş", "inkar"),
    "yansitma": ("yansıt", "kusur", "suçla", "sinirlen"),
    "ruya": ("rüya",),
    "maske": ("maske", "persona", "=rol", "rolü"),
    "eszamanlilik": ("eşzaman", "sinkron", "tesadüf", "=sayılar"),
    "yalnizlik": ("yalnız",),
    "illuzyon": ("illüzyon", "ilüzyon", "yanılsa"),
    "savunma": ("savun", "haklı", "kazanma", "zırh", "tartış"),
    "yargi": ("yargı", "yükledi", "yorum"),
    "korku": ("korku", "kaygı", "endişe", "felaket"),
    "kalp-aynasi": ("=pas", "=pası", "=pasını", "=paslı", "katılaş", "cila"),
    "aci-pisme": ("=acı", "acıy", "acıl", "acın", "keder", "=yara", "yaral", "yaran", "kırıl",
                  "kıran", "pişme", "pişir", "pişer", "pişti", "=ham", "hamlı", "sancı",
                  "kabuğ", "kabuk", "çatla", "nohut", "kaynıy", "kaynat", "kaynay"),
    "beden-sikisma": ("sıkış", "sıkıntı", "düğüm"),
    "cakra-kok": ("kök+çakra", "muladhara"),
    "cakra-sakral": ("sakral",),
    "cakra-kalp": ("anahata", "kalp+çakra"),
    "cakra-solar": ("manipura", "solar"),
    "cakra-bogaz": ("boğaz", "vişuddha"),
    "ucuncu-goz": ("üçüncü+göz", "ajna"),
    "bitmemis-is": ("yarım", "bitmeyen", "bitmemiş", "gestalt", "zeigarnik", "sekme"),
    "ask": ("=aşk", "aşkı", "aşık", "aşkt", "sevgi", "sevda", "sevme", "sevil"),
    "benlik": ("nefs", "benli", "=ego", "egon", "kibir", "gurur", "ben+perde"),
    "olum": ("ölmeden", "ölüm", "=ölü", "fani"),
    "omur": ("ömür", "ömr", "vakit", "ertele", "erteli"),
    "isik": ("işrak", "ışık", "ışığ", "=nur"),
    "kontrol": ("kontrol", "köle", "elinde"),
    "simdi": ("şimdi", "geçmiş", "gelece"),
    "affetme": ("affet", "bağışla", "=af", "=kin", "kini", "nefret"),
    "kirginlik": ("kırgın", "küs", "şikayet"),
    "arzu": ("arzu", "istek", "ısrar", "hırs", "tutku"),
    "sahiplik": ("zincir", "sahip", "=mal", "mülk"),
    "ofke": ("öfke",),
    "soz": ("=söz", "sözü", "sözl", "kelime", "konuş"),
    "kendini-bilme": ("kendini+bil", "kendin+bil", "kendini+tanı"),
    "kucuk-adim": ("adım", "filiz", "tohum"),
    "ozlem": ("özlem", "hasret", "ayrılı", "=ney"),
    "algi": ("=fil", "fili", "mağara", "=mum"),
    "yas": ("kayıp", "kaybet", "=yas", "yası"),
    "anlam": ("anlamı", "anlams", "uğruna", "sisifos"),
    "kiyas": ("kıyas", "kıskan", "haset"),
    "aliskanlik": ("alışkan", "alışı"),
    "dikkat": ("dikkat",),
    "cesaret": ("cesaret", "cüret", "aslan"),
    # 19 Ara: konu havuzunun kullandığı ek temalar
    "birakma": ("eksilt", "vazgeç", "sırtında", "taşıyorsun", "taşıyan", "=sal", "=salı", "bıraktım", "bırakabil"),
    "ogrenme": ("öğren", "bilmedi", "bilmiyorum", "acemi", "uzman"),
    "ornek-alma": ("öğretmen", "örnek"),
    "degisim": ("değiş", "nehre", "=nehir"),
    "ozgurluk": ("özgür", "kafes", "seçme", "tutum"),
    "kabul": ("kabul", "misafir", "katlan"),
    "merhamet": ("şefkat", "merhamet", "nezaket", "uzuv", "uzvu"),
    "birlik": ("barış", "tanış", "sevil"),
    "gosteris": ("gösteri", "göster", "övün", "öven", "alkış", "parmak+ucu"),
    "duyular": ("renk", "duyu", "ekran"),
    "sabir": ("sabır", "sabr"),
    "kader": ("kader", "tevekkül", "=plan", "planı", "planl", "neyler"),
    "mesafe": ("mesafe", "kirpi", "yakınlı", "yaklaş"),
    "alcakgonulluluk": ("alçak", "tevazu", "mütevazı", "hazine"),
    "deger": ("işe+yara", "yararsız"),
    "cocuk": ("çocuğ", "çocuk"),
    "sevinc": ("sevinç", "sevin", "mutlu"),
    "dusunce": ("düşünce", "düşünü", "ruminasyon", "=ok", "=oku"),
    "bastirma": ("bastır",),
    "yetersizlik": ("sahtekar", "yetersiz", "aşağılık", "hak+etme", "yakalan"),
    "celiski": ("çeliş", "bahane"),
    "caresizlik": ("çaresiz", "denemiyor", "denemeyi"),
    "baglanma": ("bağlanma", "yakınlık"),
    "suphe": ("şüphe", "=emin"),
    "incitme": ("incin", "incit", "kırma"),
    "derman": ("derman", "=dert", "derdi", "çare"),
    "arayis": ("arayış", "aradığ", "yolculu", "simurg"),
    "beklenti": ("beklenti", "hazırl", "nankör"),
    "engel": ("engel",),
    "ice-donus": ("inziva", "sığın", "kaçış", "kaçma"),
    "sorgulama": ("sorgula",),
    "denge": ("denge", "aşırı", "=orta"),
    "sadelik": ("sade", "orman"),
    "sorumluluk": ("sorumlu",),
    "dinleme": ("dinle",),
    "duygu": ("duygu",),
    "uzuntu": ("üzgün", "üzül", "üzünt", "üzen"),
    "bakis": ("bakış", "görebil", "gözle"),
    "butunluk": ("bütünlü", "bireyleş", "rolleri"),
    "tepki": ("tepki", "tetikle", "kompleks", "sarsı"),
    "merkez": ("mandala", "merkez", "daire"),
    "bakislar": ("spot", "rezil", "izleni"),
    "mukemmeliyet": ("kusursuz", "mükemmel", "yeterince"),
    "elestiri": ("eleştir", "olumsuz", "övgü"),
}


def _onek_eslesir(onek: str, sozcuk_listesi: list[str]) -> bool:
    if "+" in onek:
        return all(_onek_eslesir(p, sozcuk_listesi) for p in onek.split("+"))
    if onek.startswith("="):
        return onek[1:] in sozcuk_listesi
    return any(w.startswith(onek) for w in sozcuk_listesi)


@lru_cache(maxsize=8192)
def tema_bul(metin: str) -> frozenset[str]:
    """Metindeki temalar (boş küme olabilir)."""
    ws = sozcukler(metin)
    return frozenset(t for t, onekler in TEMALAR.items()
                     if any(_onek_eslesir(o, ws) for o in onekler))


# ═════════════════════════════════════════════════════════════════════════════
# 4) YAKIN-KOPYA BAŞLIK (kök örtüşmesi)
# ═════════════════════════════════════════════════════════════════════════════
@lru_cache(maxsize=8192)   # havuz seçimi aynı başlıkları binlerce kez karşılaştırır
def kokler(baslik: str) -> frozenset[str]:
    """Başlığın anlamlı kökleri: işlev sözcüğü, soluk kök ve düşünür adı atılmış."""
    cikti = set()
    for w in sozcukler(baslik):
        if len(w) < 3 or w in ATIL:
            continue
        k = _kok(w)
        if k in SOLUK_KOKLER or w in SOLUK_KOKLER or k in _AD_KOKLERI:
            continue
        cikti.add(k)
    return frozenset(cikti)


def benzerlik(a: str, b: str) -> tuple[int, float]:
    """(ortak kök sayısı, ortak / küçük kümenin boyu)."""
    ka, kb = kokler(a), kokler(b)
    if not ka or not kb:
        return 0, 0.0
    ortak = len(ka & kb)
    return ortak, ortak / min(len(ka), len(kb))


def benzer_mi(a: str, b: str, esik: float = 0.5, asgari_ortak: int = 2) -> bool:
    n, oran = benzerlik(a, b)
    return n >= asgari_ortak and oran >= esik


# ═════════════════════════════════════════════════════════════════════════════
# 5) BAŞLIK KALIBI
# ═════════════════════════════════════════════════════════════════════════════
# 19 Ara ölçüm: son 150 başlığın 115'i (%77) "X'e göre ...", 70'i (%47) "-dır" ile biten
# tanım, soru işaretli 0. Hedef: "göre" payı ≤ %25, aynı kalıp üst üste YOK.
# 19 Ara (denetim — yönetici kararı): kanalın kendi verisinde "X'e göre" Eyl–Ara medyan
# 82 izlenme (n=146), diğerleri 67 (n=213) (scratchpad/veri/izlenme_analizi.md). %25
# tavanı (benzetimde gerçekleşen %8) veriyle çelişiyordu. Yeni hedef: "göre" payı
# %35-45 (GORE_HEDEF), kalan pay diğer kalıplar arasında döner, aynı kalıp üst üste 3
# kez gelmez (göre en çok 2 kez art arda; diğerleri art arda hiç).
GORE_HEDEF = 0.44
GORE_TAVAN = 0.50
GORE_PENCERE = 10
KALIPLAR = ["soru", "seslenme", "olunca", "kissa", "sonda", "liste", "gore"]
KALIP_ACIKLAMA = {
    "soru": "izleyiciyi anlatan soru (\"Neden ...?\") — soru işaretiyle biter",
    "olunca": "\"... olduğunda / ...-ınca ne olur?\" — koşul + soru",
    "seslenme": "ikinci tekil şahısla doğrudan seslenme, somut bir davranış (soru değil)",
    "kissa": "kıssa/öykü başlığı (\"...'nın ... hikâyesi\")",
    "sonda": "önce fikir, düşünürün adı sonda parantez içinde (\"... (Seneca)\")",
    "liste": "sayılı liste — YALNIZ kaynakta gerçekten sayılan maddeler için",
    "gore": "\"X'e göre ...\" — düşünürün fikrini adıyla veren başlık (kanalın en iyi kalıbı)",
}
_SAYI = r"(?:\d+|iki|üç|dört|beş|altı|yedi|sekiz|dokuz|on|otuz)"
_LISTE_RE = re.compile(rf"(^\s*\d+\s+\w+)|(\b{_SAYI}\s+(işaret|şey|yol|adım|soru|hazine|ok|özellik|"
                       rf"tepki|belirti|kaynağı|vadi|bileşen|kelime|hal|hali|kural)\w*)")
_KISSA_RE = re.compile(r"\b(hikaye|öykü|kıssa|masal|mesel|efsane)\w*")
_OLUNCA_RE = re.compile(r"\b\w+(dığında|diğinde|duğunda|düğünde|tığında|tiğinde|tuğunda|tüğünde|"
                        r"ınca|ince|unca|ünce|yınca|yince|rsan|rsen|ırken|irken|urken|ürken|arken|erken)\b")
_SONDA_RE = re.compile(r"\(([^()]{2,40})\)\s*$")
_SESLENME_RE = re.compile(
    r"\b(sen|seni|sana|senin|sende|senden|kendin|kendine|kendini|değilsin)\b|"
    r"\b\w+(dığın|diğin|duğun|düğün|tığın|tiğin|tuğun|tüğün|yorsun|ırsın|irsin|ursun|ürsün|"
    r"arsın|ersin|mazsın|mezsin|acaksın|eceksin|malısın|melisin)\w*\b"
)
_TANIM_RE = re.compile(r"(dır|dir|dur|dür|tır|tir|tur|tür)\s*$")


def gore_mu(baslik: str) -> bool:
    return bool(re.search(r"\bgöre\b", tr_kucult(baslik)))


def kalip_bul(baslik: str) -> str:
    """Başlığın kalıbı: gore · soru · olunca · liste · kissa · sonda · seslenme · tanim · duz."""
    s = tr_kucult(baslik).strip()
    if not s:
        return "duz"
    if gore_mu(s):
        return "gore"
    soru = s.rstrip(" \"')").endswith("?")
    if _SONDA_RE.search(s) and not soru:
        return "sonda"
    if _KISSA_RE.search(s):
        return "kissa"
    if _LISTE_RE.search(s):
        return "liste"
    if soru:
        return "olunca" if _OLUNCA_RE.search(s) else "soru"
    if _SESLENME_RE.search(s):
        return "seslenme"
    if _TANIM_RE.search(s):
        return "tanim"
    return "duz"


_GORE_CEVIR_RE = re.compile(r"^\s*(.{2,48}?)['’][a-zçğıöşüA-ZÇĞİÖŞÜ]+\s+göre[,:]?\s+(.{8,})$")


def gore_cevir(baslik: str) -> str:
    """"X'e göre Y" → "Y (X)" (kalıp: sonda). Çevrilemiyorsa ''.
    Gemini yedeği "göre" yasakken yine "göre" yazarsa başlık atılmaz, çevrilir."""
    m = _GORE_CEVIR_RE.match(baslik or "")
    if not m:
        return ""
    ad, govde = m.group(1).strip(), m.group(2).strip().rstrip(".")
    if not ad or not govde:
        return ""
    ilk = {"i": "İ", "ı": "I"}.get(govde[0], govde[0].upper())
    return f"{ilk}{govde[1:]} ({ad})"


def kalip_sirasi(olaylar: list[dict], ogrenilen: dict | None = None,
                 simdi: datetime | None = None) -> list[str]:
    """Sıradaki video için kalıp öncelik sırası (deterministik).

    - Son seçilen kalıp listede YOKTUR (aynı kalıp üst üste gelmez) — "gore" hariç:
      o en çok 2 kez art arda gelir (3. kez yasak).
    - 19 Ara (denetim): "gore" payı son GORE_PENCERE seçimde GORE_HEDEF'in (%44)
      altındaysa sıranın BAŞINA, GORE_TAVAN'ın (%50) üstündeyse listeden çıkar.
    - Sıra: son 12 seçimde en az kullanılan → en uzun süredir kullanılmayan → taban sıra.
    - ogrenilen = {kalip: medyan izlenme} verilirse (pattern_detector'ın TAZE çıktısı)
      taban sıra ölçülen medyana göre dizilir; kurallar aynen geçerlidir.
    """
    # olaylari_yukle her VİDEOYU tek olaya indirir (defter satırı + yayın başlığı birleşik):
    # kalip = haberci'nin seçtiği başlık kalıbı (defter yoksa yayın başlığının kalıbı).
    # 19 Ara (denetim): video çıkmayan seçimler (3 saatte yayınla eşleşmeyen defter
    # satırı) kalıp dizisinden çıkar; yoksa izleyicinin gördüğü dizide aynı kalıp 4 kez
    # art arda gelebiliyordu (%25 arızalı benzetimde ölçüldü).
    simdi = simdi or datetime.now(timezone.utc)
    olaylar = [o for o in olaylar if not (o.get("zaman") and _yayinlanmadi(o, simdi))]
    dizi = [o["kalip"] for o in olaylar if o.get("kalip")][-12:]
    son = dizi[-1] if dizi else ""
    say = Counter(dizi)
    son_konum = {k: i for i, k in enumerate(dizi)}
    def _gore(o):
        return o.get("kalip") == "gore" or gore_mu(o.get("baslik", ""))
    secimler = [o for o in olaylar if o.get("kalip") or o.get("baslik")][-GORE_PENCERE:]
    gore_payi = (sum(1 for o in secimler if _gore(o)) / len(secimler)) if secimler else 0.0
    son_iki_gore = len(secimler) >= 2 and all(_gore(o) for o in secimler[-2:])
    gore_yasak = son_iki_gore or gore_payi > GORE_TAVAN
    gore_once = (not gore_yasak) and gore_payi < GORE_HEDEF
    taban = list(KALIPLAR)
    if ogrenilen:
        try:
            taban.sort(key=lambda k: -float(ogrenilen.get(k, 0)))
        except (TypeError, ValueError):
            taban = list(KALIPLAR)
    sirali = sorted(taban, key=lambda k: (say.get(k, 0), son_konum.get(k, -1), taban.index(k)))
    sirali = [k for k in sirali if (k != son or k == "gore") and not (k == "gore" and gore_yasak)]
    if gore_once and "gore" in sirali:
        sirali.remove("gore")
        sirali.insert(0, "gore")
    return sirali or [k for k in KALIPLAR if k not in (son, "gore")]


# ═════════════════════════════════════════════════════════════════════════════
# 6) GEÇMİŞ (olay listesi)
# ═════════════════════════════════════════════════════════════════════════════
def _zaman_coz(s: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat((s or "").replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)   # yuklemeler.json 'zaman' = koşucu saati (UTC)
    return dt.astimezone(timezone.utc)


@lru_cache(maxsize=16384)
def yerel_gun(zaman: datetime):
    """"Aynı gün" = İstanbul günü (UTC+3, yaz saati yok). Koşucu saati UTC olduğu için
    gece 00:00-03:00 TSİ yayınları UTC'ye göre bir önceki güne düşüyordu."""
    return (zaman.astimezone(timezone.utc) + timedelta(hours=3)).date()


def baslik_olayi(baslik: str, zaman: datetime, kaynak: str = "yayin") -> dict:
    d, g = dusunur_bul(baslik)
    return {"zaman": zaman, "dusunur": d, "gelenek": g, "temalar": tema_bul(baslik),
            "anahtar": "", "baslik": baslik, "kalip": kalip_bul(baslik), "kaynak": kaynak}


def defter_satiri(zaman: datetime, anahtar: str, dusunur: str, temalar, kalip: str,
                  gelenek: str) -> str:
    """Seçilen konunun kalıcı kaydı — haber_gecmisi.json 'islenen_url' listesine yazılır."""
    def t(x):
        return (x or "-").replace("/", "-").replace(" ", "-")
    tema = "+".join(sorted(temalar)) if temalar else "-"
    return (f"{DEFTER_ONEK}{zaman.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%MZ')}"
            f"/{t(anahtar)}/{t(dusunur)}/{t(tema)}/{t(kalip)}/{t(gelenek)}")


def defter_coz(satir: str) -> dict | None:
    if not isinstance(satir, str) or not satir.lower().startswith(DEFTER_ONEK):
        return None
    p = satir[len(DEFTER_ONEK):].split("/")
    if len(p) < 6:
        return None
    # haberci._normalize_url küçük harfe çevirebilir: 2026-12-19t17:10z → büyüt
    z = _zaman_coz(p[0].upper())
    if z is None:
        return None
    bos = lambda x: "" if x == "-" else x  # noqa: E731
    return {"zaman": z, "anahtar": bos(p[1]), "dusunur": bos(p[2]),
            "temalar": frozenset(x for x in p[3].split("+") if x and x != "-"),
            "kalip": bos(p[4]), "gelenek": bos(p[5]), "baslik": "", "kaynak": "defter"}


def olaylari_yukle(yuklemeler_yolu: Path | None = None, gecmis_yolu: Path | None = None,
                   son_yayin: int = 260) -> list[dict]:
    """Geçmiş olaylar (zamana göre sıralı). Dosya yoksa/bozuksa o kaynak boş sayılır."""
    olaylar: list[dict] = []
    try:
        d = json.loads((yuklemeler_yolu or YUKLEMELER_DOSYASI).read_text(encoding="utf-8"))
        kayitlar = d if isinstance(d, list) else d.get("yuklemeler", [])
        for k in kayitlar[-son_yayin:]:
            z = _zaman_coz(k.get("zaman", ""))
            if z and k.get("title"):
                olaylar.append(baslik_olayi(k["title"], z, "yayin"))
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    try:
        g = json.loads((gecmis_yolu or GECMIS_DOSYASI).read_text(encoding="utf-8"))
        for u in g.get("islenen_url", []):
            o = defter_coz(u)
            if o:
                olaylar.append(o)
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    olaylar.sort(key=lambda o: o["zaman"])
    return olaylari_birlestir(olaylar)


ESLESME_PENCERESI = timedelta(hours=3)   # haberci → yükleme arası (ölçülen koşu süresi < 1 sa)


def olaylari_birlestir(olaylar: list[dict]) -> list[dict]:
    """Aynı videonun iki izini (haberci'nin defter satırı + yayınlanan başlık) TEK olaya indir.

    Neden: ayrı kalırlarsa (a) "art arda aynı düşünür" kuralı son olayı yayın başlığı sanıp
    — başlıkta düşünür adı geçmiyorsa — kaçırıyordu (60 günlük simülasyonda 2 ihlal),
    (b) her video iki kez sayılıyordu. Birleşik olay: düşünür/anahtar/kalıp defterden,
    başlık yayından, temalar ikisinin birleşimi. Eşleşmeyen olaylar olduğu gibi kalır
    (defter öncesi eski yayınlar; yüklemesi düşen koşular)."""
    cikti: list[dict] = []
    bekleyen: list[dict] = []          # henüz yayınla eşleşmemiş defter olayları
    for o in sorted(olaylar, key=lambda x: x["zaman"]):
        if o.get("kaynak") == "defter":
            yeni = dict(o)
            cikti.append(yeni)
            bekleyen.append(yeni)
            continue
        es = None
        for d in reversed(bekleyen):
            if timedelta(0) <= o["zaman"] - d["zaman"] <= ESLESME_PENCERESI:
                es = d
                break
        if es is None:
            cikti.append(dict(o))
            continue
        bekleyen.remove(es)
        es["baslik"] = o.get("baslik", "")
        es["temalar"] = frozenset(es.get("temalar") or ()) | frozenset(o.get("temalar") or ())
        es["dusunur"] = es.get("dusunur") or o.get("dusunur", "")
        es["gelenek"] = es.get("gelenek") or o.get("gelenek", "")
        es["yayinlandi"] = True
    cikti.sort(key=lambda x: x["zaman"])
    return cikti


# ═════════════════════════════════════════════════════════════════════════════
# 7) TEKRAR KURALLARI
# ═════════════════════════════════════════════════════════════════════════════
# İş zaman aşımı 35 dk (main.yml); 75 dk'da yayınla eşleşmemiş seçim bitmiş ve video
# çıkmamış demektir. (3 saatlik eşleşme penceresi ayrı: o yayın kaydını bağlar.)
YAYINSIZ_SURE = timedelta(minutes=75)


def _yayinlanmadi(o: dict, simdi: datetime) -> bool:
    """Defter olayı YAYINSIZ_SURE geçtiği halde hiçbir yayınla eşleşmediyse True."""
    return (o.get("kaynak") == "defter" and not o.get("yayinlandi")
            and simdi - o["zaman"] > YAYINSIZ_SURE)


def engel(aday: dict, olaylar: list[dict], simdi: datetime, seviye: int = 0) -> str:
    """Aday konu geçmişle çakışıyorsa GEREKÇE döner, serbestse ''.

    aday: {"baslik"?, "dusunur", "temalar", "anahtar"?}
    seviye 0 = tüm kurallar · 1 = "günde 1 düşünür" ve kaynak tabanı gevşer ·
    2 = 30 günlük pencereler 14 güne, yakın-kopya başlık penceresi 60'tan 30 güne iner.
    Şu ikisi HİÇBİR seviyede gevşemez: aynı gün aynı tema, art arda aynı düşünür.
    """
    dusunur = aday.get("dusunur") or ""
    temalar = set(aday.get("temalar") or ())
    anahtar = aday.get("anahtar") or ""
    baslik = aday.get("baslik") or ""
    pencere = 14 if seviye >= 2 else KAYNAK_TEMA_GUN
    konu_pencere = 14 if seviye >= 2 else AYNI_KONU_GUN
    bugun = yerel_gun(simdi)

    # 19 Ara (denetim): video ÇIKMAYAN seçim (süre kapısı, hook reddi, kota, iptal) konu
    # yakmasın. Defter satırı seçim anında yazılıyor; YAYINSIZ_SURE (75 dk) içinde bir
    # yayınla eşleşmediyse 'yayınlanmadı' sayılır ve yalnız "aynı gün aynı tema"
    # kuralında kalır (aynı gün aynı temayı yeniden denemek yine istenmez). Daha
    # taze eşleşmemiş satır sürmekte olan koşudur, tam sayılır. (Benzetim: %25 arızalı
    # 360 seçimin 96sı yayınlanmadı ve eski kural o 96 konuyu yine 30 gün kilitliyordu.)
    gecmis = [o for o in olaylar if o["zaman"] <= simdi and not _yayinlanmadi(o, simdi)]
    yanmayan = [o for o in olaylar if o["zaman"] <= simdi and _yayinlanmadi(o, simdi)]
    bugun_ = yerel_gun(simdi)
    for o in yanmayan:
        ortak_ = temalar & set(o.get("temalar") or ())
        if yerel_gun(o["zaman"]) == bugun_ and ortak_:
            return f"aynı gün aynı tema ({'+'.join(sorted(ortak_))}; yayınlanmamış deneme)"
    if gecmis and dusunur and gecmis[-1].get("dusunur") == dusunur:
        return f"art arda aynı düşünür ({dusunur})"
    if dusunur and seviye == 0 and dusunur in DUSUNUR_MIN_SAAT:
        saat = DUSUNUR_MIN_SAAT[dusunur]
        if any(o.get("dusunur") == dusunur and simdi - o["zaman"] <= timedelta(hours=saat)
               for o in gecmis[-40:]):
            return f"{dusunur} son {saat} saatte geçti"

    en_uzun = timedelta(days=max(BENZER_BASLIK_GUN, AYNI_KONU_GUN, KAYNAK_TEMA_GUN) + 1)
    for o in reversed(gecmis):
        yas = simdi - o["zaman"]
        if yas > en_uzun:
            break                      # daha eski olay hiçbir kuralı tetikleyemez
        ayni_gun = yerel_gun(o["zaman"]) == bugun
        ortak = temalar & set(o.get("temalar") or ())
        if ayni_gun and ortak:
            return f"aynı gün aynı tema ({'+'.join(sorted(ortak))})"
        if ayni_gun and dusunur and o.get("dusunur") == dusunur and seviye == 0:
            return f"aynı gün aynı düşünür ({dusunur})"
        if anahtar and o.get("anahtar") == anahtar and yas <= timedelta(days=konu_pencere):
            return f"aynı konu {konu_pencere} gün içinde ({anahtar})"
        if (dusunur and o.get("dusunur") == dusunur and ortak
                and yas <= timedelta(days=pencere)):
            return f"aynı kaynak+tema {pencere} gün içinde ({dusunur}: {'+'.join(sorted(ortak))})"
        if (baslik and o.get("baslik")
                and yas <= timedelta(days=AYNI_KONU_GUN if seviye >= 2 else BENZER_BASLIK_GUN)
                and benzer_mi(baslik, o["baslik"])):
            return f"yakın-kopya başlık ({o['baslik'][:50]})"
    return ""


# ═════════════════════════════════════════════════════════════════════════════
# 8) KONU HAVUZU SEÇİMİ
# ═════════════════════════════════════════════════════════════════════════════
def havuz_oku(yol: Path | None = None) -> list[dict]:
    d = json.loads((yol or HAVUZ_DOSYASI).read_text(encoding="utf-8"))
    konular = d.get("konular", []) if isinstance(d, dict) else d
    return [k for k in konular
            if isinstance(k, dict) and k.get("id") and k.get("dusunur") and k.get("basliklar")]


def _gun_farki(simdi: datetime, olaylar: list[dict], kosul) -> float:
    for o in reversed(olaylar):
        if o["zaman"] <= simdi and kosul(o):
            return (simdi - o["zaman"]).total_seconds() / 86400
    return 999.0


def havuzdan_sec(havuz: list[dict], olaylar: list[dict], simdi: datetime,
                 rng: random.Random | None = None, ogrenilen: dict | None = None,
                 azami_seviye: int = 2) -> dict | None:
    """Havuzdan bir konu + başlık seç. Hiçbiri kurallardan geçmezse None.

    Puan: bugün hiç kullanılmamış gelenek (Doğu/Batı/tasavvuf/psikoloji dengesi) →
    hedef kalıbı taşıyan konu → teması ve düşünürü en uzun süredir dinlenen.
    En iyi 4 aday arasından rastgele biri (her gün aynı sıra olmasın).
    """
    rng = rng or random.Random()
    sira = kalip_sirasi(olaylar, (ogrenilen or {}).get("kalip"), simdi)
    # 19 Ara (denetim): birebir aynı başlık bir daha yayınlanmaz (yukleyici zaten aynı
    # başlığı reddedip Gemini'den yeni başlık istiyordu = +1 ana model çağrısı).
    yayinlanan = {_baslik_anahtar(o.get("baslik", "")) for o in olaylar if o.get("baslik")}
    yayinlanan |= _tum_yayin_basliklari()
    dusunur_agirlik = (ogrenilen or {}).get("dusunur") or {}
    bugun = yerel_gun(simdi)
    bugun_gelenek = Counter(o.get("gelenek") for o in olaylar
                            if yerel_gun(o["zaman"]) == bugun and o.get("gelenek"))

    for seviye in [s for s in (0, 1, 2) if s <= azami_seviye]:
        adaylar = []
        for k in havuz:
            aday = {"dusunur": k["dusunur"], "temalar": set(k.get("temalar") or ()),
                    "anahtar": k["id"]}
            if engel(aday, olaylar, simdi, seviye):
                continue
            # Başlık: hedef sıradaki ilk uygun kalıp; yakın-kopyaysa sıradaki kalıp
            secilen = None
            for konum, kal in enumerate(sira):
                b = (k["basliklar"] or {}).get(kal)
                if not b:
                    continue
                if _baslik_anahtar(b) in yayinlanan:
                    continue
                # 19 Ara (denetim): yakın-kopya başlık denetimi eskiden seviye 2 ile
                # (30 gün) yapılıyordu; artık BENZER_BASLIK_GUN (60) — seviye 1.
                if engel({"baslik": b, "dusunur": "", "temalar": ()}, olaylar, simdi, 1):
                    continue
                secilen = (konum, kal, b)
                break
            if not secilen:
                continue
            konum, kal, b = secilen
            gel = k.get("gelenek", "")
            puan = (
                (40 if bugun_gelenek.get(gel, 0) == 0 else -15 * bugun_gelenek.get(gel, 0))
                + 3 * min(_gun_farki(simdi, olaylar, lambda o: o.get("gelenek") == gel), 5)
                + min(_gun_farki(simdi, olaylar, lambda o: o.get("dusunur") == k["dusunur"]), 30)
                + 1.5 * min(_gun_farki(simdi, olaylar,
                                       lambda o: bool(aday["temalar"] & set(o.get("temalar") or ()))), 14)
                + 4 * (len(KALIPLAR) - konum)
                # 19 Ara (denetim): "göre" hedefin altındaysa (kalip_sirasi onu başa
                # aldıysa) o başlığı taşıyan konu belirgin öne geçsin; yoksa gelenek/
                # düşünür puanları (≈100) 4'lük kalıp farkını eziyor ve pay %8'de kalıyordu.
                + (GORE_AGIRLIK if (konum == 0 and kal == "gore") else 0)
                + float(dusunur_agirlik.get(k["dusunur"], 0))
            )
            adaylar.append((puan, k["id"], k, kal, b))
        if adaylar:
            adaylar.sort(key=lambda x: (-x[0], x[1]))
            puan, _id, k, kal, b = rng.choice(adaylar[:4])
            return {
                "baslik": b,
                "url": k.get("url", ""),
                "kaynak": "konu-havuzu",
                "skor": 1000,
                "yas_saat": 0,
                "yorum_sayisi": 0,
                "anahtar": k["id"],
                "dusunur": k["dusunur"],
                "dusunur_adi": k.get("ad") or dusunur_adi(k["dusunur"]),
                "gelenek": k.get("gelenek", ""),
                "temalar": sorted(k.get("temalar") or ()),
                "baslik_kalibi": kal,
                "kaynak_metin": k.get("kaynak_metin", ""),
                "atif": k.get("atif"),
                "url_dogrulandi": bool(k.get("url")),
                "secim_seviyesi": seviye,
            }
    return None


GORE_AGIRLIK = 45


def _baslik_anahtar(b: str) -> str:
    return re.sub(r"[\W_]+", "", tr_kucult(b or ""))


_YAYIN_BASLIK_ONBELLEK: dict = {}


def _tum_yayin_basliklari(yol: Path | None = None) -> set:
    """yuklemeler.json'daki TÜM başlıklar (anahtar biçiminde). Hata → boş küme."""
    y = yol or YUKLEMELER_DOSYASI
    try:
        mt = y.stat().st_mtime
        if _YAYIN_BASLIK_ONBELLEK.get("k") == (str(y), mt):
            return _YAYIN_BASLIK_ONBELLEK["v"]
        d = json.loads(y.read_text(encoding="utf-8"))
        kayit = d if isinstance(d, list) else d.get("yuklemeler", [])
        v = {_baslik_anahtar(k.get("title", "")) for k in kayit if isinstance(k, dict) and k.get("title")}
        _YAYIN_BASLIK_ONBELLEK.update(k=(str(y), mt), v=v)
        return v
    except (OSError, ValueError, AttributeError, TypeError):
        return set()


def havuz_durumu(havuz: list[dict], olaylar: list[dict], simdi: datetime, gun: int = 30) -> int:
    """Son `gun` günde (yayınlanmış ya da sürmekte olan) kullanılmamış havuz konusu sayısı."""
    kullanilan = {o.get("anahtar") for o in olaylar
                  if o.get("anahtar") and timedelta(0) <= simdi - o["zaman"] <= timedelta(days=gun)
                  and not _yayinlanmadi(o, simdi)}
    return sum(1 for k in havuz if k.get("id") not in kullanilan)


def dusunur_onerisi(olaylar: list[dict], simdi: datetime, adet: int = 3) -> list[tuple[str, str, str]]:
    """Gemini yedeği için: kod seçer, model yazmaz. En uzun süredir işlenmemiş,
    farklı geleneklerden `adet` düşünür → [(kimlik, ad, gelenek)]."""
    bugun = yerel_gun(simdi)
    bugunku = {o.get("dusunur") for o in olaylar if yerel_gun(o["zaman"]) == bugun}
    son = olaylar[-1].get("dusunur") if olaylar else ""
    sirali = []
    for kimlik, ad, gelenek, _ in DUSUNURLER:
        if kimlik in bugunku or kimlik == son or kimlik in ("stoa", "gestalt", "freud"):
            continue
        saat = DUSUNUR_MIN_SAAT.get(kimlik)
        if saat and any(o.get("dusunur") == kimlik and simdi - o["zaman"] <= timedelta(hours=saat)
                        for o in olaylar[-40:]):
            continue
        sirali.append((-_gun_farki(simdi, olaylar, lambda o, k=kimlik: o.get("dusunur") == k),
                       kimlik, ad, gelenek))
    sirali.sort()
    secilen, gorulen_gelenek = [], set()
    for _, kimlik, ad, gelenek in sirali:
        if gelenek in gorulen_gelenek:
            continue
        secilen.append((kimlik, ad, gelenek))
        gorulen_gelenek.add(gelenek)
        if len(secilen) >= adet:
            break
    return secilen


def bugunun_temalari(olaylar: list[dict], simdi: datetime) -> set[str]:
    bugun = yerel_gun(simdi)
    cikti: set[str] = set()
    for o in olaylar:
        if yerel_gun(o["zaman"]) == bugun:
            cikti |= set(o.get("temalar") or ())
    return cikti


if __name__ == "__main__":
    # Hızlı elle bakış: python konu_defteri.py  → sıradaki kalıp sırası + son 8 olay
    _simdi = datetime.now(timezone.utc)
    _ol = olaylari_yukle()
    print("kalıp sırası:", kalip_sirasi(_ol))
    for _o in _ol[-8:]:
        print(_o["zaman"].strftime("%m-%d %H:%M"), _o["kaynak"], _o["dusunur"] or "-",
              sorted(_o["temalar"]), _o["kalip"], "|", _o["baslik"][:60])
