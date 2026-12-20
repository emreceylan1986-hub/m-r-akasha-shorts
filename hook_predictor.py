"""
hook_predictor.py — Senaryo Hook Strength Predictor (Faz 8) + SENARYO KAPILARI.

Seslendirici senaryosunun İLK 2 SANİYESİNDE (ilk 6-8 kelime) izleyiciyi
durduran bir hook var mı? Gemini ile 0-10 skor + iyileştirme önerisi al.

Düşük skor (<6) durumunda seslendirici yeniden üretim için işaret bırakır.

Kullanım (modül):
    from hook_predictor import hook_skor_ver
    skor, sebep, oneri = hook_skor_ver(senaryo)

19 Ara: BU MODÜL ARTIK DETERMİNİSTİK KAPILARIN EVİ (Gemini'siz, bağımlılıksız).
NEDEN: CI her koşuda GEMINI_TASARRUF=1 ile çalışıyor ve eski hook_skor_ver o
modda sabit "10/10 — tasarruf modu" döndürüyordu (log: 79/79 koşu). Yani zayıf
açılışı yeniden yazdıran dal HİÇ çalışmadı. Ölçüm (1-18 Ara, 72 final senaryo):
  · ilk 3 kelime kaynak adı 57/72 ("Tao Te Jing'in on beşinci…")
  · açılış cümlesi medyan 9 kelime ≈ 6 sn (Leda 89 kelime/dk); izleyicinin
    ortalama izleme süresi 4,6 sn — yani ilk cümle bitmeden çıkıyor
  · prompt örneğini birebir kopyalayan senaryo 21/72 (yedek modelde %45)
  · uydurma atıf: "1916" ×2, "Ders 137", "56. ders" 5 videoda 5 ayrı mesaj
Buradaki üç kapı (açılış · şablon · atıf) saf Python'dur: kota yakmaz, tasarruf
modundan bağımsız çalışır, seslendirici.py ve bridge.py tarafından çağrılır.
"""
import re
import sys
from pathlib import Path

PANEL_KOK = Path(__file__).parent


SISTEM = """Sen TÜRKÇE spiritüel/Jung/sufi temalı bir YouTube Shorts kanalının
("Aydınlanmanın Doruk Noktası") izlenme uzmanısın. Bir Shorts senaryosunun
AÇILIŞ HOOK'unu — yalnızca İLK CÜMLEyi (sesli okununca ilk 2 saniye) — puanlarsın.

Hook, izleyicinin kalıp kalmayacağına karar verir. Metin TÜRKÇE'dir; Türkçe
olması NORMALDİR ve ASLA ceza sebebi değildir. İngilizce olmasını BEKLEME.

İYİ bir hook (Türkçe):
- Vurucu, kısa (en fazla ~10 kelime)
- Derin/merak uyandıran bir paradoks, içsel bir gerçek ya da cesur bir iddia
  ("Sandığın 'sen' aslında bir maske." / "Korkun, en büyük öğretmenin olabilir.")
- İzleyiciyi içine çeken, kişisel ("sen" diliyle)
- Clickbait kelime YOK (şok, inanılmaz, çılgın, sır)
- Düz/sıkıcı tanım YOK

KÖTÜ bir hook:
- Muğlak ("hayat güzeldir")
- Sıkıcı, sürprizsiz düz bilgi
- Çok uzun (>12 kelime)
- "Bugün şunu anlatacağım..." gibi jenerik açılış

NOT: Derin bir soru ile başlamak bu nişte KABUL EDİLEBİLİR (cezalandırma);
yeter ki merak uyandırsın.

Puan 0-10:
  0-3 = zayıf, izleyici kaçar
  4-5 = orta
  6-7 = iyi, dikkat tutar
  8-10 = mükemmel, anında yakalar

SADECE JSON çıktı ver (reason ve alt_hook TÜRKÇE olsun):
  {"score": 7, "reason": "cesur paradoks + kişisel hitap", "alt_hook": "Sandığın 'sen' bir maske."}
"""


# ═══════════════════════════════════════════════════════════════════════════
# 19 Ara — TÜRKÇE METİN YARDIMCILARI (kapıların ortak tabanı)
# ═══════════════════════════════════════════════════════════════════════════
_BUYUK = "A-ZÇĞİÖŞÜÂÎÛ"
_KUCUK = "a-zçğıöşüâîû"
_APOS = "['’‘`´]"
_SAPKA = str.maketrans("âîûÂÎÛ", "aiuaiu")


def tr_kucuk(metin: str) -> str:
    """Türkçe-doğru küçük harf (İ→i, I→ı)."""
    return metin.replace("İ", "i").replace("I", "ı").lower()


def sade(metin: str) -> str:
    """Karşılaştırma biçimi: küçük, şapkasız, noktalamasız, tek boşluklu.
    Tipografik kesme (’) düz kesmeye çevrilir ve KORUNUR (ek sınırı)."""
    m = re.sub(_APOS, "'", metin or "")
    m = tr_kucuk(m).translate(_SAPKA)
    m = re.sub(r"[^\w\s']", " ", m)
    return " ".join(m.split())


_DUZ = str.maketrans("çğıöşü", "cgiosu")


def duz(metin: str) -> str:
    """sade() + Türkçe harfler ASCII'ye (ç→c, ı→i…). YASAKLI_KALIPLAR ve sayım
    kalıpları bu biçimde yazılı. 19 Ara testinde yakalandı: kalıplar ASCII
    ('icinden gecen ilk kelime') ama metin sade() ile Türkçe harfli kalıyordu —
    'İçinden geçen ilk kelimeyi yaz.' kapıdan GEÇİYORDU."""
    return sade(metin).translate(_DUZ)


def kelime_say(metin: str) -> int:
    return len([k for k in (metin or "").split() if any(c.isalnum() for c in k)])


_SORU_EKI = re.compile(r"^m[ıiuü](?:s[ıiuü]n(?:[ıiuü]z)?|y[ıiuü]m|y[ıiuü]z|d[ıiuü]r)?$")


def acilis_kelime_say(cumle: str) -> int:
    """Açılış sınırı için kelime sayısı. Ayrı yazılan soru eki (mı/mi/mu/mü,
    musun…) SAYILMAZ: tek hecedir, 'Rüyanda yıkılan bir kule gördün mü?' gibi
    soru açılışları 5 kelime sınırında haksız yere elenmesin."""
    n = 0
    for k in (cumle or "").split():
        cekirdek = tr_kucuk("".join(c for c in k if c.isalnum()))
        if cekirdek and not _SORU_EKI.match(cekirdek):
            n += 1
    return n


_CUMLE_SONU = re.compile(r"(?<=[.!?…])[\"”’')]*\s+")
# 19 Ara (denetim): 'cilt' ünlüyle ek alınca 'cild-' olur ("üçüncü cildinde") ve
# 'kıt'a' kesmeli yazılır — ikisi de kaçıyordu (t2b_atif.py: bulundu=[]).
_BIRIM_KOK = r"(?:ders|bölüm|sure(?!t)|ayet|beyit|kıt['’]?a|mektup|bap|cil[td]|fasıl|mezmur)"
# Sıradan sözcük olarak da kullanılan birimler: "Hayatının ikinci bölümü",
# "Okulda üçüncü ders". Sözle yazılmış sıra sayısıyla geldiklerinde yalnız önlerinde
# bir kaynak adı (KAYNAK_ADLARI ya da kesmeli tamlayan "Ching'in") varsa atıftır.
_GENEL_BIRIM = ("ders", "bölüm", "mektup", "kıta", "kıt'a", "kıt’a")


def _birim_anahtar(birim: str) -> str:
    """Anahtar biçimi: cild→cilt, kıt'a→kıta (kaynak ile senaryo aynı anahtarı versin)."""
    b = tr_kucuk(birim).replace("’", "'")
    return {"cild": "cilt", "kıt'a": "kıta"}.get(b, b)


def cumlelere_bol(metin: str) -> list[str]:
    """Cümlelere böl. "56. dersi" / "61. Ders" / "12. yüzyılda" gibi sıra
    sayısı noktalarında BÖLMEZ (yoksa 'Mucizeler Kursu'nun 56.' ilk cümle sayılır)."""
    ham = [p.strip() for p in _CUMLE_SONU.split((metin or "").strip()) if p.strip()]
    out: list[str] = []
    for p in ham:
        sira_noktasi = bool(out) and bool(re.search(r"(?:^|\s)\d{1,3}\.$", out[-1]))
        devam = bool(re.match(rf"[{_KUCUK}]", p)) or bool(
            re.match(rf"(?:{_BIRIM_KOK}|yüzyıl)", tr_kucuk(p)))
        if sira_noktasi and devam:
            out[-1] += " " + p
        else:
            out.append(p)
    return out


def ilk_cumle(metin: str) -> str:
    c = cumlelere_bol(metin)
    return c[0] if c else ""


def son_cumle(metin: str) -> str:
    c = cumlelere_bol(metin)
    return c[-1] if c else ""


# ═══════════════════════════════════════════════════════════════════════════
# 19 Ara — KAPI 1: AÇILIŞ (HOOK)
# Kural: ilk cümle EN ÇOK 5 kelime, kaynak adı / aktarım kalıbı İÇERMEZ.
# Neden 5: Leda ~0,68 sn/kelime okuyor (n=80 ölçüm) → 5 kelime ≈ 3,4 sn.
# 8 kelimelik eski sınır ≈ 5,4 sn idi ve en büyük kayıp 4,6-6,9. sn'deydi.
# ═══════════════════════════════════════════════════════════════════════════
HOOK_AZAMI_KELIME = 5

# duz() biçiminde (ASCII: "sems", "haci bektas"). ≥6 harfliler ek alabilir ("mevlananin"); kısalar tam kelime
# ("zen" → "zengin"i, "kant" → "kantar"ı yakalamasın).
KAYNAK_ADLARI = [
    "jung", "carl", "freud", "adler", "fromm", "lao tzu", "laozi", "lao", "tao",
    "mucizeler kursu", "kursu", "acim", "mevlana", "rumi", "mesnevi", "sems",
    "yunus emre", "yunus", "ibn arabi", "ibn i arabi", "ibni arabi", "arabi",
    "gazali", "hallac", "mansur", "bestami", "beyazid", "yesevi", "tirmizi",
    "niyazi", "misri", "haci bektas", "bektas", "ibrahim hakki", "marifetname",
    "fusus", "divan", "buda", "buddha", "konfucyus", "nietzsche", "sokrates",
    "platon", "eflatun", "aristoteles", "epiktetos", "marcus", "aurelius",
    "seneca", "spinoza", "leibniz", "schopenhauer", "kierkegaard", "heidegger",
    "kant", "zen", "stoaci", "stoacilar", "sufi", "sufiler", "tasavvuf",
    "upanisad", "upanisadlar", "bhagavad", "gita", "kuran", "kur'an", "incil",
    "tevrat", "hermes", "gestalt", "psikoloji", "psikologlar", "bilim",
    "arastirma", "arastirmalar", "uzmanlar", "bilgeler", "kadim metinler",
]

_YASAK_ACILIS = [
    "biliyor muydun", "hic dusundun mu", "bir gun", "bugun sana", "bu videoda",
    "merhaba", "selam", "simdi sana", "sana bir sir",
]
# 19 Ara (denetim): startswith('bir gun') "Bir gündür içinden çıkamıyorsun",
# "Bir günlük sessizlik…"; startswith('bugun sana') "Bugün sana ağır geldi" gibi
# makul açılışları reddediyordu (t2_kapi.py: 40 açılışın 10'u RED). Kalıplar artık
# kelime sınırlı; "bugün/şimdi sana" yalnız anlatma/söyleme fiiliyle yasak.
_YASAK_ACILIS_RE = [
    ("biliyor muydun", re.compile(r"^biliyor muydun\b")),
    ("hic dusundun mu", re.compile(r"^hic dusundun mu\b")),
    ("bir gun", re.compile(r"^bir gun\b")),
    ("bugun sana", re.compile(r"^bugun sana (?:bir (?:sey|sir|hikaye) )?"
                              r"(?:anlat|soyle|goster|bahs|acikla|ogret)")),
    ("bu videoda", re.compile(r"^bu videoda\b")),
    ("merhaba", re.compile(r"^merhaba\b")),
    ("selam", re.compile(r"^selam\b")),
    ("simdi sana", re.compile(r"^simdi sana (?:bir (?:sey|sir|hikaye) )?"
                              r"(?:anlat|soyle|goster|bahs|acikla|ogret|verece)")),
    ("sana bir sir", re.compile(r"^sana bir sir\b")),
]
# Sıradan sözcükle aynı yazılan adlar: yalnız özgün metinde bu biçimde geçerse ad sayılır.
# ("Hayal kuran sensin", "Acım dinmiyor", "Divanda uzanıyorsun", "yunus gibi")
_HOMONIM_AD = {
    "kuran": re.compile(r"\bKur['’]?an|\bKURAN\b|\bKuran"),
    "acim": re.compile(r"\bACIM\b"),
    "divan": re.compile(r"\bDivan"),
    "yunus": re.compile(r"\bYunus"),
    "bilim": re.compile(r"\bBilim\b(?!sel)"),
}
# Cümle içinde büyük harfle yazılsa da düşünür/kaynak adı olmayan yaygın adlar.
_YAYGIN_AD = {
    "allah", "tanri", "rab", "rabb", "rabbin", "rabbim", "yaradan", "hak", "hakk",
    "pazartesi", "sali", "carsamba", "persembe", "cuma", "cumartesi", "pazar",
    "ocak", "subat", "mart", "nisan", "mayis", "haziran", "temmuz", "agustos",
    "eylul", "ekim", "kasim", "aralik", "istanbul", "ankara", "izmir", "bursa",
    "antalya", "konya", "kayseri", "trabzon", "eskisehir", "adana", "turkiye",
    "anadolu", "karadeniz", "ege", "akdeniz", "ramazan", "bayram",
}


def _ad_kalibi(ad: str) -> str:
    return rf"\b{re.escape(ad)}" + (r"\w*" if len(ad) >= 6 else r"(?:'\w+)?\b")


_KAYNAK_RE = re.compile("|".join(_ad_kalibi(a) for a in
                                 sorted(KAYNAK_ADLARI, key=len, reverse=True)))


def kaynak_adlari_bul(metin: str) -> list[str]:
    """Metinde geçen düşünür/gelenek/kitap adları (duz biçiminde)."""
    return [m.group(0) for m in _KAYNAK_RE.finditer(duz(metin))]


def acilis_kapisi(senaryo: str, azami_kelime: int = HOOK_AZAMI_KELIME) -> list[str]:
    """İlk cümlenin sorunlarını döndürür (boş liste = kapıdan geçti)."""
    ilk = ilk_cumle(senaryo)
    if not ilk:
        return ["boş açılış"]
    sorun: list[str] = []
    n = acilis_kelime_say(ilk)
    if n > azami_kelime:
        sorun.append(f"açılış {n} kelime (en çok {azami_kelime})")
    # 19 Ara (testte yakalandı): listeler ASCII yazılı; sade() Türkçe harfi
    # koruduğu için "Şems", "Hacı Bektaş", "…'e göre", "Hiç düşündün mü"
    # eşleşmiyordu → karşılaştırma duz() ile yapılır.
    s = duz(ilk)
    # 19 Ara (denetim): homonim adlar ('kuran', 'acim', 'divan', 'yunus', 'bilim')
    # yalnız özgün yazımda ad biçimindeyse sayılır.
    m = next((x for x in _KAYNAK_RE.finditer(s)
              if x.group(0).split("'")[0] not in _HOMONIM_AD
              or _HOMONIM_AD[x.group(0).split("'")[0]].search(ilk)), None)
    if m:
        sorun.append(f"açılışta kaynak adı: '{m.group(0)}'")
    else:
        # Listede olmayan özel ad: kesmeyle ek almış büyük harfli kelime
        # ("Tao’nun") ya da cümle içinde büyük harfle başlayan kelime.
        # 19 Ara (denetim): tırnağın ilk kelimesi ("Kendine \"Ben yetersizim\"
        # diyorsun") ve yaygın adlar (Allah, Pazartesi, İstanbul) özel ad sayılmaz
        # — t2_kapi.py'de 4 makul açılışı reddediyordu.
        def _yaygin(t: str) -> bool:
            k = duz(re.split(_APOS, t.strip("\"“”‘'(),.!?…"))[0])
            return k in _YAYGIN_AD
        ozel = next((x for x in re.finditer(rf"\b[{_BUYUK}][\w\-]*{_APOS}[{_KUCUK}]+", ilk)
                     if not _yaygin(x.group(0))), None)
        tok = [t for t in ilk.split() if any(c.isalnum() for c in t)]
        ic_buyuk = next((t for t in tok[1:] if re.match(rf"[(]*[{_BUYUK}]", t)
                         and not _yaygin(t)), None)
        if ozel or ic_buyuk:
            sorun.append(f"açılışta özel ad: '{(ozel.group(0) if ozel else ic_buyuk)}'")
    if re.search(r"\bgore\b|\bder ki\b|\bdiyor ki\b", s):
        sorun.append("açılışta aktarım kalıbı ('…göre' / 'der ki')")
    for y, rex in _YASAK_ACILIS_RE:
        if rex.search(s):
            sorun.append(f"yasak açılış kalıbı: '{y}'")
            break
    return sorun


def hook_puanla(senaryo: str, azami_kelime: int = HOOK_AZAMI_KELIME) -> tuple[int, str]:
    """Deterministik 0-10 açılış puanı + gerekçe. <6 = kapıdan geçmez."""
    ilk = ilk_cumle(senaryo)
    if not ilk:
        return 0, "boş senaryo"
    sorunlar = acilis_kapisi(senaryo, azami_kelime)
    puan = 10
    n = acilis_kelime_say(ilk)
    if n > azami_kelime:
        puan -= min(5 + (n - azami_kelime - 1), 8)
    if any("kaynak adı" in x or "özel ad" in x or "aktarım" in x for x in sorunlar):
        puan -= 6
    if any("yasak açılış" in x for x in sorunlar):
        puan -= 6
    s = " " + sade(ilk) + " "
    # "sen" hitabı ya da soru yoksa küçük eksi (kapıyı tek başına düşürmez)
    sen = bool(re.search(r" (sen|senin|sana|seni|sende|senden|kendin\w*) ", s)
               or re.search(r"(sin|sın|sun|sün|din|dın|dun|dün|tin|tın|tun|tün|"
                            r"ndeki|ndaki|ini|ını|unu|ünü|in|ın|un|ün) ", s))
    if not sen and not ilk.rstrip().endswith("?"):
        puan -= 1
    puan = max(0, min(10, puan))
    if sorunlar:
        return puan, "; ".join(sorunlar)
    return puan, f"{n} kelime, kaynak adı yok" + ("" if sen else ", hitap zayıf")


# ═══════════════════════════════════════════════════════════════════════════
# 19 Ara — KAPI 2: ŞABLON / KOPYA
# Ölçüm: 'Bu sana da oldu mu?' 7, 'İçinden geçen ilk kelime ne?' 6,
# 'Belki de aradığın…' 9, 'Yolun aydın olsun' 5 senaryoda — hepsi ESKİ promptun
# örnek cümleleri. Model örneği "şablon" sanıp aynen yazıyor.
# ═══════════════════════════════════════════════════════════════════════════
# Eski promptun (≤18 Ara) örnekleri — prompttan silindi ama model hafızasında /
# yedek modelin alışkanlığında yaşayabilir; kapı yakalamaya devam eder.
ESKI_ORNEK_CUMLELER = [
    "Carl Jung en güçlü hediyenin sandığın yerde olmadığını söyledi.",
    "Tao Te Jing'de su, en güçsüzdür — ama her şeyi yener.",
    "Mucizeler Kursu'nun ilk dersi seni nasıl özgür kılar?",
    "Belki de aradığın hiç kaybolmadı, sen onun kendini görmesini bekledin.",
    "Sen en çok nerede takılıyorsun?",
    "Bu sana da oldu mu?",
    "İçinden geçen ilk kelime ne?",
    "Yolun aydın olsun — abone ol.",
    "İçsel yolculuğa devam — takip et.",
]

# sade() biçiminde alt dize → gerekçe. Hepsi "sert": geçerse yeniden yazdırılır.
YASAKLI_KALIPLAR = {
    "bu sana da oldu mu": "kalıp kapanış (7/72 senaryo)",
    "icinden gecen ilk kelime": "kalıp kapanış (6/72 senaryo)",
    "belki de aradigin": "kalıp payoff (9/72 senaryo)",
    "yolun aydin olsun": "kalıp kapanış (5/72 senaryo)",
    "icsel yolculuga devam": "kalıp kapanış",
    "en cok nerede takiliyorsun": "kalıp kapanış",
    "simdi sana harika bir sir": "reklamcı dil",
    "hayat bir yolculuktur": "klişe",
    "beynimizin yuzde": "pop-bilim yalanı",
    "yorum yap": "komut ('yorum yap')",
    "yorumlara yaz": "komut ('yorumlara yaz')",
    "begenmeyi unutma": "komut ('beğen')",
}


# 19 Ara (denetim): komut kalıpları alt dize olarak aranınca "Kimseye yorum
# yapmadan dinleyebilir misin?" de 'yorum yap' sayılıp SERT ret alıyordu (t2_kapi.py).
# Bu ikisi yalnız emir kipinde (yap / yapın / yapınız) yasak.
_KOMUT_KALIPLARI = {"yorum yap", "yorumlara yaz"}


def _yasakli_var(kalip: str, d: str) -> bool:
    if kalip in _KOMUT_KALIPLARI:
        return bool(re.search(rf"\b{re.escape(kalip)}(?:in|iniz)?\b", d))
    return kalip in d


def _benzer(a: str, b: str, esik: float = 0.8) -> bool:
    sa, sb = sade(a), sade(b)
    if not sa or not sb:
        return False
    if sa == sb:
        return True
    ka, kb = set(sa.split()), set(sb.split())
    if min(len(ka), len(kb)) < 3:
        return False
    return len(ka & kb) / len(ka | kb) >= esik


def sablon_kapisi(senaryo: str, ornekler=(), son_acilislar=(), son_kapanislar=(),
                  kapanis_turu: str | None = None) -> list[dict]:
    """
    Şablon/kopya sorunları. Her öğe {"seviye": "sert"|"orta"|"yumusak", "mesaj"}.
      sert   → yeniden yazdırılır
      orta   → yalnız ilk taslakta yeniden yazdırır
      yumusak→ yalnız kayda geçer (başka bir yeniden yazım olursa talimata girer)
    kapanis_turu: "soru" | "soru_degil" | None (denetleme)
    """
    out: list[dict] = []
    s = sade(senaryo)
    d = duz(senaryo)
    cumleler = cumlelere_bol(senaryo)

    for kalip, neden in YASAKLI_KALIPLAR.items():
        if _yasakli_var(kalip, d):
            out.append({"seviye": "sert", "mesaj": f"yasaklı kalıp '{kalip}' — {neden}"})

    for o in list(ESKI_ORNEK_CUMLELER) + list(ornekler or ()):
        so = sade(o)
        if not so:
            continue
        kopya = (len(so.split()) >= 3 and so in s) or any(_benzer(c, o) for c in cumleler)
        if kopya and not any(k in duz(o) for k in YASAKLI_KALIPLAR if _yasakli_var(k, d)):
            out.append({"seviye": "sert", "mesaj": f"prompt örneğinin kopyası: «{o}»"})

    if cumleler:
        for eski in son_acilislar or ():
            if _benzer(cumleler[0], eski):
                out.append({"seviye": "sert",
                            "mesaj": f"açılış yakın geçmişte kullanıldı: «{eski}»"})
                break
        for eski in son_kapanislar or ():
            if _benzer(cumleler[-1], eski):
                out.append({"seviye": "sert",
                            "mesaj": f"kapanış yakın geçmişte kullanıldı: «{eski}»"})
                break
        # 19 Ara ölçüm: 72 kapanışın 9'u "Sen en çok …?" diye başlıyor, 21'inde
        # "en çok" geçiyor ("Sen en çok hangi yanınla savaşmaktasın?", "Sen en çok
        # nerede diretiyorsun?" …) — kelimesi değişen aynı kalıp.
        if duz(cumleler[-1]).startswith("sen en cok"):
            out.append({"seviye": "sert",
                        "mesaj": "kalıp kapanış 'Sen en çok …?' (9/72 senaryo)"})
        soru = cumleler[-1].rstrip("\"”’') ").endswith("?")
        if kapanis_turu == "soru" and not soru:
            out.append({"seviye": "orta", "mesaj": "kapanış bu iskelette SORU olmalı"})
        elif kapanis_turu == "soru_degil" and soru:
            out.append({"seviye": "orta",
                        "mesaj": "kapanış bu iskelette soru OLMAMALI (72 senaryonun 65'i soruyla bitti)"})

    sayim = [
        (r"\baslinda\b", 1, "'aslında'"), (r"\bdegil\b", 2, "'değil' karşıtlığı"),
        (r"\bsadece\b", 2, "'sadece'"), (r"\bbelki de\b", 1, "'belki de'"),
        (r"\bfisild\w*", 0, "'fısıldar'"),
    ]
    for kalip, tavan, ad in sayim:
        n = len(re.findall(kalip, d))
        if n > tavan:
            out.append({"seviye": "yumusak", "mesaj": f"{ad} {n} kez (en çok {tavan})"})
    # 19 Ara (denetim): duz() 'ı'yı 'i'ye çevirdiği için "sızı" → "sizi" oluyor ve
    # 'siz' hitabı sayılıyordu (t2_kapi.py). Arama Türkçe harfli sade() metinde.
    if re.search(r"\b(siz|sizi|size|sizin|sizden|sizler)\b", s):
        out.append({"seviye": "orta", "mesaj": "'siz' hitabı — kanal 'sen' diliyle konuşur"})
    if re.search(r"#\w|[\U0001F300-\U0001FAFF☀-➿]", senaryo):
        out.append({"seviye": "orta", "mesaj": "hashtag/emoji seslendirme metninde olamaz"})
    return out


# ═══════════════════════════════════════════════════════════════════════════
# 19 Ara — KAPI 3: UYDURMA ATIF
# Kural: konu verisinde (haberler.json öğesi / bilgi bankası parçası) GEÇMEYEN
# 4 haneli yıl, "N. ders/bölüm/sure/ayet" ya da "yazdığı X metninde" türü eser
# adı senaryoda olamaz. Ölçülen gerçek örnekler (hepsi yayınlandı):
#   "Carl Jung, 1916’da yazdığı Bilinçdışının Yeryüzüne Çıkışı metninde…"
#     (bu adla eser yok)
#   "Ders 137’nin hatırlattığı gibi…" (137. dersin konusu başka)
#   "Mucizeler Kursu elli altıncı ders…" (5 videoda 5 ayrı mesaj)
# ═══════════════════════════════════════════════════════════════════════════
_BIRLER = {"bir": 1, "iki": 2, "üç": 3, "dört": 4, "beş": 5, "altı": 6,
           "yedi": 7, "sekiz": 8, "dokuz": 9}
_ONLAR = {"on": 10, "yirmi": 20, "otuz": 30, "kırk": 40, "elli": 50,
          "altmış": 60, "yetmiş": 70, "seksen": 80, "doksan": 90}
_SIRA = {"birinci": 1, "ikinci": 2, "üçüncü": 3, "dördüncü": 4, "beşinci": 5,
         "altıncı": 6, "yedinci": 7, "sekizinci": 8, "dokuzuncu": 9, "onuncu": 10,
         "yirminci": 20, "otuzuncu": 30, "kırkıncı": 40, "ellinci": 50,
         "altmışıncı": 60, "yetmişinci": 70, "sekseninci": 80, "doksanıncı": 90,
         "yüzüncü": 100}
_SIRA_SOZ = (r"(?:(?:yüz|iki\s+yüz|üç\s+yüz)\s+)?(?:(?:" + "|".join(_ONLAR) + r")\s+)?"
             r"(?:" + "|".join(sorted(_SIRA, key=len, reverse=True)) + r")")
_BIRIM = rf"(?P<birim>{_BIRIM_KOK})(?P<ek>[{_KUCUK}]*)"
_NUM_SOZ_RE = re.compile(rf"(?<![\w])(?P<num>{_SIRA_SOZ})\s+{_BIRIM}", re.IGNORECASE)
_NUM_RAK_RE = re.compile(rf"(?<![\w.,:])(?P<num>\d{{1,3}})\s*(?:\.|{_APOS}\w+)\s*{_BIRIM}",
                         re.IGNORECASE)
_NUM_TERS_RE = re.compile(rf"(?<![\w])(?P<birim>{_BIRIM_KOK})\s+(?P<num>\d{{1,3}})"
                          rf"(?:{_APOS}[{_KUCUK}]+)?(?![\w.:,]\d)", re.IGNORECASE)
_YIL_RE = re.compile(
    rf"(?<![\w.,:/])(?P<yil>1\d{{3}}|20[0-2]\d)(?![\d]|[.,:/]\d)"
    rf"(?P<ek>{_APOS}?[{_KUCUK}]+)?"
    r"(?!\s*(?:yıllık|yıldır|yıl\b|kez\b|kere\b|kat\b|kişi\b|insan\b|adım\b))")
_YIL_SOZ_RE = re.compile(
    # yüzler basamağı ZORUNLU: "bin yüzün var" (bin yüz = çok yüz) yıl sanılmasın
    # "iki bin beş yüz yıl önce" SÜREdir, yıl değil: önünde sayı sözü varsa geç
    r"(?<![\w])(?<!iki )(?<!üç )(?<!dört )(?<!beş )(?<!altı )(?<!yedi )(?<!sekiz )(?<!dokuz )"
    r"bin\s+(?P<yuz>iki|üç|dört|beş|altı|yedi|sekiz|dokuz)\s+yüz"
    r"(?:\s+(?P<on>" + "|".join(_ONLAR) + r"))?"
    r"(?:\s+(?P<bir>" + "|".join(_BIRLER) + rf"))?[{_KUCUK}'’]*"
    r"(?!\s*(?:yıl\b|yıllık|yıldır|yıldan|kez\b|kere\b|kişi\b))", re.IGNORECASE)
_ESER_FIIL = r"(?:yazdığı|kaleme\s+aldığı|yayımladığı|yayınladığı)"
_ESER_SON = (r"(?:metninde|eserinde|kitabında|kuramında|makalesinde|risalesinde|"
             r"çalışmasında|yapıtında|metni|eseri|kitabı)")
_ESER_RE = re.compile(
    rf"{_ESER_FIIL}\s+(?P<ad>(?:[{_BUYUK}][\w'’\-]*\s+){{1,6}}?)(?={_ESER_SON}\b)")
# 19 Ara (denetim): fiilsiz eser adı biçimleri kaçıyordu (t2b_atif.py / t_atif.py):
#   "Jung'un Aion adlı kitabında", "Jung, Kırmızı Kitap adlı eserinde"
_ESER_ADLI_RE = re.compile(
    rf"(?<![\w'’])(?P<ad>(?:[{_BUYUK}][\w\-]*\s+){{1,5}}?)(?:adlı|isimli|başlıklı)\s+{_ESER_SON}\b")
#   "Jung, Kırmızı Kitap'ta bunu anlatır" — en az İKİ büyük harfli kelimelik ad +
#   kesmeli bulunma eki + 3 kelime içinde anlatma/yazma fiili ("Yeni Zelanda'da bir
#   adam yaşar" sayılmasın diye fiil şartı).
_ESER_LOK_RE = re.compile(
    rf"(?<![\w'’])(?P<ad>[{_BUYUK}][\w\-]*(?:\s+[{_BUYUK}][\w\-]*){{1,4}}){_APOS}"
    rf"(?:n?[dt][ae]|[ıiuü]?n?[dt][ae]ki)\b(?=(?:\s+[\w’']+){{0,3}}?\s+"
    rf"(?:anlat\w*|yaz(?:ar|ıyor|dı|ılır|ılmış)\w*|der\b|söyle\w*|geçer\w*|bahsed\w*|sorar\w*|tarif\s+eder))")
#   "Jung'un Kırmızı Kitap'ına göre" — tamlayan + büyük harfli ad + kesmeli ek + göre
_ESER_GORE_RE = re.compile(
    rf"[{_BUYUK}][\w\-]*{_APOS}n?[ıiuü]n\s+(?P<ad>[{_BUYUK}][\w\-]*(?:\s+[{_BUYUK}][\w\-]*){{0,3}})"
    rf"{_APOS}[{_KUCUK}]+\s+göre\b")


def _sira_deger(soz: str) -> int:
    deger = 0
    onceki = ""
    for t in tr_kucuk(soz).split():
        if t == "yüz":
            deger += 100 * (_BIRLER.get(onceki, 1))
            if onceki in _BIRLER:
                deger -= _BIRLER[onceki]
        elif t in _ONLAR:
            deger += _ONLAR[t]
        elif t in _SIRA:
            deger += _SIRA[t]
        elif t in _BIRLER:
            deger += _BIRLER[t]
        onceki = t
    return deger


def atif_bul(metin: str) -> list[dict]:
    """Metindeki kesin atıfları bul: {"tur", "ifade", "anahtar"} listesi."""
    metin = metin or ""
    out: list[dict] = []
    for m in _YIL_RE.finditer(metin):
        out.append({"tur": "yil", "ifade": m.group(0).strip(),
                    "anahtar": ("yil", m.group("yil"))})
    for m in _YIL_SOZ_RE.finditer(metin):
        yil = (1000 + 100 * _BIRLER.get(tr_kucuk(m.group("yuz") or ""), 1)
               + _ONLAR.get(tr_kucuk(m.group("on") or ""), 0)
               + _BIRLER.get(tr_kucuk(m.group("bir") or ""), 0))
        out.append({"tur": "yil", "ifade": m.group(0).strip(), "anahtar": ("yil", str(yil))})
    for rex in (_NUM_SOZ_RE, _NUM_RAK_RE, _NUM_TERS_RE):
        for m in rex.finditer(metin):
            num = m.group("num")
            birim = _birim_anahtar(m.group("birim"))
            if rex is _NUM_SOZ_RE and birim in _GENEL_BIRIM and not _kaynak_baglami(metin, m.start()):
                # 19 Ara (denetim): "Hayatının ikinci bölümü", "Okulda üçüncü ders"
                # atıf değil — Python ameliyatı bunları "Hayatının başlıyor" yapıyordu.
                continue
            deger = int(num) if num.isdigit() else _sira_deger(num)
            out.append({"tur": "numara", "ifade": m.group(0).strip(),
                        "anahtar": (birim, str(deger))})
    for rex in (_ESER_RE, _ESER_ADLI_RE, _ESER_LOK_RE, _ESER_GORE_RE):
        for m in rex.finditer(metin):
            ad = sade(m.group("ad"))
            if rex is not _ESER_RE and (not ad or _KAYNAK_RE.search(duz(m.group("ad")))):
                # Gelenek/eser adı listede (Tao Te Ching, Mesnevi, Mucizeler Kursu):
                # prompt bunları anmaya izin veriyor; numara/yıl ayrıca denetlenir.
                continue
            out.append({"tur": "eser", "ifade": m.group(0).strip(), "anahtar": ("eser", ad)})
    return out


def _kaynak_baglami(metin: str, bas: int) -> bool:
    """Eşleşmenin önünde (aynı cümlede, en çok ~6 kelime) kaynak adı var mı?"""
    onu = metin[max(0, bas - 80):bas]
    onu = re.split(r"[.!?…]\s", onu)[-1]
    onu = " ".join(onu.split()[-6:])
    if _KAYNAK_RE.search(duz(onu)):
        return True
    return bool(re.search(rf"[{_BUYUK}][\w\-]*{_APOS}n?[ıiuü]n\b", onu))


def atif_kapisi(senaryo: str, kaynak_metin: str = "") -> list[dict]:
    """Senaryoda olup KAYNAK VERİSİNDE olmayan atıflar (boş = kapıdan geçti)."""
    kaynak_metin = kaynak_metin or ""
    izinli = {a["anahtar"] for a in atif_bul(kaynak_metin) if a["tur"] != "eser"}
    kaynak_sade = sade(kaynak_metin)
    kalan = []
    for a in atif_bul(senaryo):
        if a["tur"] == "eser":
            if a["anahtar"][1] and a["anahtar"][1] in kaynak_sade:
                continue
        elif a["anahtar"] in izinli:
            continue
        kalan.append(a)
    return kalan


def _yer_eki(ad: str) -> str:
    """Özel ada kesmeyle gelecek bulunma eki: Jing→de, Kursu→nda, Mesnevi→de."""
    k = tr_kucuk(ad.strip())
    if k.endswith("kursu"):
        return "nda"
    unlu = next((c for c in reversed(k) if c in "aeıioöuüâîû"), "e")
    kalin = unlu in "aıouâû"
    sert = k[-1:] in "fstkçşhp"
    return ("t" if sert else "d") + ("a" if kalin else "e")


def _son_unlu_kalin(ad: str) -> bool:
    unlu = next((c for c in reversed(tr_kucuk(ad.strip())) if c in "aeıioöuüâîû"), "e")
    return unlu in "aıouâû"


def _yonelme_eki(ad: str) -> str:
    """Özel ada kesmeyle gelecek yönelme eki: Kursu→na, Ching→e, Tzu→ya, Jung→a."""
    k = tr_kucuk(ad.strip())
    if k.endswith("kursu"):
        return "na"
    a = "a" if _son_unlu_kalin(ad) else "e"
    return ("y" + a) if k[-1:] in "aeıioöuüâîû" else a


def _baglac(ad: str) -> str:
    """Ayrı yazılan 'de/da' bağlacı (ünlü uyumu)."""
    return "da" if _son_unlu_kalin(ad) else "de"


def _bas_harf_buyut(metin: str) -> str:
    # 19 Ara (denetim): "286. ayeti" → "286. Ayeti" oluyordu (t_atif.py): sıra
    # sayısının noktası cümle sonu sanılıyordu. Rakam + nokta sonrası büyütülmez.
    def _b(m):
        if re.search(r"(?:^|\s)\d{1,3}\.[\"”’')]*\s+$", m.group(1)) and m.group(1).strip():
            return m.group(0)
        h = m.group(2)
        return m.group(1) + (h.replace("i", "İ").replace("ı", "I").upper())
    metin = re.sub(rf"(^|(?:^|\S*)[.!?…][\"”’')]*\s+)([{_KUCUK}])", _b, metin)
    return metin


# 19 Ara (denetim): ameliyattan sonra kesmesiz ada doğrudan gelen bu sözcükler cümleyi
# bozar: "Mucizeler Kursu göre", "Tao Te Ching de", "Bunu de söyler" (t2b_atif.py: 25
# varyantın 7'si bozuk çıkıyor ve kapı yine GEÇTİ diyordu). Bu sözcük gelirse ifade
# Python'la SÖKÜLMEZ; 'kalan'da kalır, çağıran hedefli yeniden yazım yapar.
_KOTU_ARDIL = r"(?:de|da|göre|gibi|ile|için|kadar|ki|den|dan|ten|tan|deki|daki|ve)\b"
ATIF_SILME_TABANI = 40      # cümle silme metni bunun altına düşürüyorsa silinmez


def _uyum_bozuk(kelime: str, ek: str) -> bool:
    """'Kursu de' / 'Bunu de' gibi ünlü uyumu bozuk ayrı yazılmış de/da."""
    unlu = next((c for c in reversed(tr_kucuk(kelime)) if c in "aeıioöuüâîû"), "")
    if not unlu:
        return False
    kalin = unlu in "aıouâû"
    return (ek == "de" and kalin) or (ek == "da" and not kalin)


def _ameliyat_bozdu_mu(once: str, sonra: str) -> bool:
    if sonra == once:
        return False
    if kelime_say(sonra) < 3 or kelime_say(sonra) < 0.5 * kelime_say(once):
        return True
    # kesmesiz büyük harfli kelime + göre ("Mucizeler Kursu göre")
    yeni_gore = re.findall(rf"\b[{_BUYUK}][\w\-]*\s+göre\b", sonra)
    if len(yeni_gore) > len(re.findall(rf"\b[{_BUYUK}][\w\-]*\s+göre\b", once)):
        return True
    for m in re.finditer(r"(\w+)\s+(de|da)\b", sonra):
        if _uyum_bozuk(m.group(1), m.group(2)) and m.group(0) not in once:
            return True
    return False


def _cumle_ameliyati(c: str) -> str:
    """Tek cümlede yalnız sınanmış atıf kalıplarını söker (bkz. atif_temizle)."""
    m = c
    AD = rf"(?P<ad>(?:[{_BUYUK}][\w\-]*\s+){{0,3}}[{_BUYUK}][\w\-]*)"
    NUM = rf"(?i:\d{{1,3}}\.|{_SIRA_SOZ})"
    BR = rf"(?i:{_BIRIM_KOK})"
    LOK = r"(?:[ıiuü]nde|[ıiuü]nda|sinde|sında|de|da|te|ta)"
    YIL = (rf"(?:1\d{{3}}|20[0-2]\d)(?:{_APOS}?[{_KUCUK}]+)?"
           r"(?:\s+(?:yılında|senesinde|tarihinde))?")
    ESER_LOK = (r"(?:metninde|eserinde|kitabında|kuramında|makalesinde|"
                r"risalesinde|çalışmasında|yapıtında)")
    # Ardından gelen sözcük güvenli mi? (çekimli fiil / yeni özne / iki nokta / virgül)
    ARDIL_OK = rf"(?=\s*[:,]|\s+(?!{_KOTU_ARDIL})[\w{_BUYUK}])"

    # — eser adı (yılıyla birlikte): "1916’da yazdığı X metninde " → ""
    m = re.sub(rf"(?:{YIL}\s+)?{_ESER_FIIL}\s+(?:[{_BUYUK}][\w'’\-]*\s+){{1,6}}?{ESER_LOK}\b\s*",
               "", m)
    # — yıl: "1916 tarihli ", "1952 yılında ", "1916’da ", "1920'lerde "
    m = re.sub(r"(?<![\w.,:/])(?:1\d{3}|20[0-2]\d)\s+(?:tarihli|yılındaki|yılına\s+ait)\s+", "", m)
    m = re.sub(r"(?<![\w.,:/])(?:1\d{3}|20[0-2]\d)\s+(?:yılında|senesinde|tarihinde)\s+", "", m)
    # 19 Ara (denetim): çıplak yıl + eser sözcüğü: "Jung 1912 eserlerinde" → "Jung eserlerinde"
    # (gerçek 72 senaryoda tek kalan bayrak buydu; yıl sökülünce cümle aynen kurallı).
    m = re.sub(r"(?<=\s)(?:1\d{3}|20[0-2]\d)\s+(?=(?:eser|yazıs|yazıl|çalışma|kitap|kitab|notlar|notu|mektup|"
               r"makale|konferans|ders|seminer|günlü)[a-zçğıöşü]*\b)", "", m)
    m = re.sub(rf"(?<![\w.,:/])(?:1\d{{3}}|20[0-2]\d){_APOS}?(?:l[ae]rd[ae]|l[ae]r[ıi]nd[ae]|d[ae]|t[ae])\s+",
               "", m)
    # — öndeki yan cümle: "Ders 137’nin hatırlattığı gibi, " → ""
    m = re.sub(rf"^[^.!?…,;:]*?(?:{NUM}\s+{BR}|{BR}\s+\d{{1,3}})"
               rf"[^.!?…,;:]*?\b(?:gibi|göre),\s*", "", m)
    # — tamlayan + bulunma: "Tao Te Jing’in dokuzuncu bölümünde" → "Tao Te Jing’de"
    m = re.sub(rf"{AD}{_APOS}n?[ıiuü]n\s+{NUM}\s+{BR}{LOK}\b{ARDIL_OK}",
               lambda x: f"{x.group('ad')}’{_yer_eki(x.group('ad'))}", m)
    # — 19 Ara (denetim): tamlayan + numara + birim + HAL EKİ → adın kendisi o hal ekiyle:
    #   "Kursu'nun 56. dersine göre" → "Kursu'na göre"; "Ching'in 8. bölümünden" →
    #   "Ching'den"; "… bölümündeki" → "Ching'deki"; "… dersi de" → "Kursu da".
    m = re.sub(rf"{AD}{_APOS}n?[ıiuü]n\s+{NUM}\s+{BR}(?:s?[ıiuü]n[ae]|[ae])\s+göre\b",
               lambda x: f"{x.group('ad')}’{_yonelme_eki(x.group('ad'))} göre", m)
    m = re.sub(rf"{AD}{_APOS}n?[ıiuü]n\s+{NUM}\s+{BR}(?:s?[ıiuü]n)?[dt][ae]n\b",
               lambda x: f"{x.group('ad')}’{_yer_eki(x.group('ad'))}n", m)
    m = re.sub(rf"{AD}{_APOS}n?[ıiuü]n\s+{NUM}\s+{BR}(?:s?[ıiuü]n)?[dt][ae]ki\b",
               lambda x: f"{x.group('ad')}’{_yer_eki(x.group('ad'))}ki", m)
    m = re.sub(rf"{AD}{_APOS}n?[ıiuü]n\s+{NUM}\s+{BR}(?:{_APOS}?s?[ıiuü])\s+(?:de|da)\b",
               lambda x: f"{x.group('ad')} {_baglac(x.group('ad'))}", m)
    # — tamlayan + iyelik: "Kursu'nun 56. dersi der ki" / "Jing'in … Bölüm’ü" → ad
    #   YALNIZ iyelik eki (-i/-ı/-u/-ü, -si) ve ardından güvenli sözcük: "dersine göre",
    #   "dersi de", "bölümünden", "bölümündeki" SÖKÜLMEZ (bozuk cümle bırakıyordu).
    m = re.sub(rf"{AD}{_APOS}n?[ıiuü]n\s+{NUM}\s+{BR}(?:{_APOS}?s?[ıiuü])?{ARDIL_OK}",
               lambda x: x.group("ad"), m)
    # — yalın ad + bulunma + ardından başka özne: "Tao Te Jing elli altıncı bölümde Lao Tzu"
    m = re.sub(rf"{AD}\s+{NUM}\s+{BR}{LOK}\s+(?=[{_BUYUK}])",
               lambda x: f"{x.group('ad')}’{_yer_eki(x.group('ad'))} ", m)
    # — yalın ad + numara + birim(+bulunma/iyelik): "Mucizeler Kursu elli altıncı derste" → ad
    m = re.sub(rf"{AD}\s+{NUM}\s+{BR}(?:{_APOS}?(?:{LOK}|s?[ıiuü]))?{ARDIL_OK}",
               lambda x: x.group("ad"), m)
    m = re.sub(rf"{AD}\s+{BR}\s+\d{{1,3}}(?![\w'’‘`´]){ARDIL_OK}", lambda x: x.group("ad"), m)

    m = re.sub(r"\s+([,.;:!?…])", r"\1", m)
    m = re.sub(r",\s*,", ",", m)
    m = re.sub(r"[ \t]{2,}", " ", m).strip()
    m = re.sub(r"^[,;:]\s*", "", m)
    if m and m[0] in _KUCUK.replace("a-z", "abcdefghijklmnopqrstuvwxyz"):
        m = m[0].replace("i", "İ").replace("ı", "I").upper() + m[1:]
    return m


def atif_temizle(senaryo: str, kaynak_metin: str = "") -> tuple[str, list[dict]]:
    """
    Kapıdan geçmeyen atıfları KOTA HARCAMADAN metinden çıkar. (yeni_metin, kalan).
    Yalnız gerçek örneklerle sınanmış kalıpları uygular; emin olmadığı yerde
    cümleyi atar (≥4 cümle ve ≥ATIF_SILME_TABANI kelime kalıyorsa) ya da DOKUNMAZ —
    kalan listesi boş değilse çağıran taraf hedefli yeniden yazıma gider.

    19 Ara (denetim): ameliyat artık CÜMLE CÜMLE yapılır ve her değişen cümle
    _ameliyat_bozdu_mu ile sınanır; bozduysa o cümle aynen kalır (atıf 'kalan'a
    düşer). İmza ve dönüş biçimi değişmedi (yukleyici._atif_suz buna bağlı).
    """
    if not atif_kapisi(senaryo, kaynak_metin):
        return senaryo, []
    cumleler = cumlelere_bol(senaryo)
    yeni_c = []
    for c in cumleler:
        if not atif_kapisi(c, kaynak_metin):
            yeni_c.append(c)
            continue
        c2 = _cumle_ameliyati(c)
        if not c2 or _ameliyat_bozdu_mu(c, c2):
            c2 = c
        yeni_c.append(c2)
    m = " ".join(yeni_c)

    # Hâlâ atıf taşıyan cümleyi at (ilk cümle değilse, ≥4 cümle ve ≥40 kelime kalıyorsa)
    kalan = atif_kapisi(m, kaynak_metin)
    if kalan:
        c = cumlelere_bol(m)
        for i in range(len(c) - 1, 0, -1):
            if len(c) <= 4:
                break
            if atif_kapisi(c[i], kaynak_metin):
                aday = c[:i] + c[i + 1:]
                if kelime_say(" ".join(aday)) < min(ATIF_SILME_TABANI, kelime_say(senaryo)):
                    continue
                c = aday
        m2 = " ".join(c)
        if not atif_kapisi(m2, kaynak_metin):
            m = m2
        kalan = atif_kapisi(m, kaynak_metin)
    # Ameliyat metni bozduysa (tek kelimelik artık cümle ya da metnin %40'ından
    # fazlası gitti) eski metne dön — bozuk metin, atıflı metinden kötüdür.
    if (any(kelime_say(x) < 2 for x in cumlelere_bol(m))
            or kelime_say(m) < 0.6 * kelime_say(senaryo)):
        return senaryo, atif_kapisi(senaryo, kaynak_metin)
    return m, kalan


# ═══════════════════════════════════════════════════════════════════════════
# 19 Ara (denetim) — KAPI 4: ALINTI / İDDİA
# Atıf kapısı yalnız yıl/numara/eser adına bakıyordu; kaynak metin boşken şunlar
# GEÇTİ (denet_AK_icerik/t_atif.py): "Mevlânâ şöyle der: Ne olursan ol, yine gel.",
# "Buda der ki: …", "Bir hadiste … buyrulur.", "Einstein bir keresinde …",
# "Araştırmalar bir alışkanlığın 21 günde oluştuğunu gösteriyor.", "Bilim insanları
# beynimizin yüzde onunu kullandığımızı söyler.", "Çakra açıldığında kaygı bozukluğun
# geçer.", "Bu nefes tekniği depresyonu iyileştirir.", 1 Ara'da yayınlanan
# 'Bestâmî, "Kendi varlığımdan öylesine geçtim ki kapı açıldı" der.'
# Gemini kotası koşuların yarısından çoğunda bittiği için havuz dışı konularda tek
# koruma budur. Saf Python, kota yakmaz. Dönüş: [{"tur", "ifade"}] (boş = geçti).
#   alinti : tırnak içinde ≥4 kelime / "şöyle der", "der ki", "demiş", hadis/ayet
#            — içerik KAYNAK METİN'de yoksa
#   curuk  : yüzde/oran iddiası, "N günde alışkanlık", sol/sağ beyin, "bilim
#            kanıtladı", "araştırmalar gösteriyor" — kaynakta yoksa
#   saglik : hastalık/bozukluk + iyileştirir/tedavi/geçer — HER ZAMAN
# yukleyici atif_* imzalarına bağlı olduğu için bu kapı AYRI işlevdir.
# ═══════════════════════════════════════════════════════════════════════════
_TIRNAK_RE = re.compile(r"[\"“”«»„](?P<ic>[^\"“”«»„]{3,200})[\"“”«»„]")
_ALINTI_RE = re.compile(
    r"\b(?:şöyle\s+(?:der|demiş|diyor|söyler|yazar|buyurur)|der\s+ki|demiş\s+ki|diyor\s+ki|"
    r"demişti|buyrulur|buyurur|buyurmuş|buyurdu)\b[:,]?\s*(?P<ic>[^.!?…]*)", re.IGNORECASE)
_BIR_KERESINDE_RE = re.compile(r"\bbir\s+keresinde\b|,\s*(?:demiş|dermiş|söylemiş)(?:tir)?\s*[.!]", re.IGNORECASE)
_DINI_METIN_RE = re.compile(r"\b(?:bir\s+)?(?:hadis\w*|ayet(?:te|inde|i)\b|kutsi\b|kudsi\b)", re.IGNORECASE)
_IKI_NOKTA_ALINTI_RE = re.compile(
    rf"[{_BUYUK}][\w\-]*(?:\s+[{_BUYUK}][\w\-]*)*\s+(?:der|söyler|yazar|diyor)\s*:\s*(?P<ic>[^.!?…]+)")
_CURUK_RE = [
    (re.compile(r"(?:%\s*\d+|\byüzde\s+\w+)", re.IGNORECASE), "oran/yüzde iddiası"),
    (re.compile(r"\b(?:\d+|yirmi\s+bir|otuz|kırk)\s+gün(?:de|lük)\b[^.!?…]*\balışkanl", re.IGNORECASE),
     "'N günde alışkanlık' efsanesi"),
    (re.compile(r"\b(?:sol|sağ)\s+beyin\w*", re.IGNORECASE), "sol/sağ beyin efsanesi"),
    (re.compile(r"\bmozart\s+etkisi", re.IGNORECASE), "Mozart etkisi efsanesi"),
    (re.compile(r"\bbilim(?:\s+insanları)?\s+(?:kanıtla\w*|ispatla\w*)|\bbilimsel\s+olarak\s+kanıtlan\w*",
                re.IGNORECASE), "'bilim kanıtladı' kesinliği"),
    (re.compile(r"\baraştırma(?:lar|cılar)?\w*\s+(?:[\wçğıöşü]+\s+){0,8}?(?:gösteriyor|göstermiş|gösterdi|"
                r"kanıtladı|ortaya\s+koydu|buldu)\b|\baraştırmalara\s+göre\b|\b\w+\s+yıllık\s+araştırma",
                re.IGNORECASE), "kaynaksız 'araştırmalar' iddiası"),
    (re.compile(r"\bbilim\s+insanları\b[^.!?…]*\b(?:söyl|göster|bul)\w*", re.IGNORECASE),
     "kaynaksız 'bilim insanları' iddiası"),
]
_SAGLIK_AD = (r"(?:depresyon\w*|kaygı\s+bozukluğ\w*|anksiyete\w*|panik\s+atak\w*|hastalı\w*|"
              r"kanser\w*|migren\w*|tansiyon\w*|diyabet\w*|bağışıklı\w*|ağrı\w*|uykusuzluğ\w*|"
              r"travma\s+sonrası|obsesif\w*|şizofren\w*|bipolar\w*)")
_SAGLIK_FIIL = (r"(?:iyileştir\w*|tedavi\s+ed\w*|tedavi\w*|şifa\w*|geçirir|geçer\b|yok\s+eder|"
                r"ortadan\s+kaldırır|bitirir|tamamen\s+düzel\w*|çözer\b|yener\b)")
_SAGLIK_RE = re.compile(rf"(?:{_SAGLIK_AD}[^.!?…]{{0,60}}?\b{_SAGLIK_FIIL}|"
                        rf"\b{_SAGLIK_FIIL}[^.!?…]{{0,40}}?{_SAGLIK_AD})", re.IGNORECASE)


def _kaynakta_var(ic: str, kaynak_sade: str, esik: float = 0.6) -> bool:
    """Alıntı içeriğinin anlamlı kelimelerinin ≥%60'ı kaynak metinde geçiyor mu?
    (Kök karşılaştırması: ilk 5 harf; Türkçe çekim ekleri eşleşmeyi bozmasın.)"""
    if not kaynak_sade:
        return False
    kel = [k[:5] for k in sade(ic).split() if len(k) >= 4]
    if not kel:
        return True
    kok = {k[:5] for k in kaynak_sade.split() if len(k) >= 4}
    return sum(1 for k in kel if k in kok) / len(kel) >= esik


def iddia_kapisi(senaryo: str, kaynak_metin: str = "") -> list[dict]:
    """Kaynakta olmayan alıntı, çürük bilgi ve sağlık iddiaları (boş = geçti)."""
    metin = senaryo or ""
    ks = sade(kaynak_metin or "")
    out: list[dict] = []
    gorulen = set()

    def ekle(tur, ifade, neden):
        ifade = " ".join(ifade.split())[:80]
        if ifade and ifade not in gorulen:
            gorulen.add(ifade)
            out.append({"tur": tur, "ifade": ifade, "neden": neden})

    for m in _TIRNAK_RE.finditer(metin):
        ic = m.group("ic")
        # İzleyicinin kendi iç sesi ("Kendine "Ben hiç yeterli değilim" diyorsun")
        # alıntı değildir: ardından 2. tekil diyor/dersin/diye geliyorsa geç.
        if re.match(r"\s*,?\s*(?:diye\b|diyorsun|dersin|demişsin|diyebilirsin|dediğin)",
                    metin[m.end():m.end() + 25]):
            continue
        if kelime_say(ic) >= 4 and not _kaynakta_var(ic, ks):
            ekle("alinti", m.group(0), "tırnak içinde kaynakta olmayan söz")
    for rex in (_ALINTI_RE, _IKI_NOKTA_ALINTI_RE):
        for m in rex.finditer(metin):
            ic = m.group("ic") or ""
            if kelime_say(ic) >= 3 and not _kaynakta_var(ic, ks):
                ekle("alinti", m.group(0), "düşünüre birebir söz atfı (kaynakta yok)")
    for m in _BIR_KERESINDE_RE.finditer(metin):
        cumle = next((c for c in cumlelere_bol(metin) if m.group(0).strip(" ,.!") in c), m.group(0))
        if not _kaynakta_var(cumle, ks):
            ekle("alinti", cumle, "ünlüye 'bir keresinde/demiş' söz atfı (kaynakta yok)")
    for m in _DINI_METIN_RE.finditer(metin):
        cumle = next((c for c in cumlelere_bol(metin) if m.group(0) in c), m.group(0))
        if not _kaynakta_var(cumle, ks, 0.7):
            ekle("alinti", m.group(0), "hadis/ayet metni (kaynakta yok)")
    for rex, neden in _CURUK_RE:
        for m in rex.finditer(metin):
            if not (ks and sade(m.group(0)) in ks):
                ekle("curuk", m.group(0), neden)
    for m in _SAGLIK_RE.finditer(metin):
        ekle("saglik", m.group(0), "sağlık/tedavi iddiası")
    return out


# ═══════════════════════════════════════════════════════════════════════════
def hook_skor_ver(senaryo: str) -> tuple[int, str, str]:
    """Returns (skor, sebep, onerilen_alt_hook).

    19 Ara: ÖNCE deterministik puan. Tasarruf modunda (CI'da her zaman) ya da
    deterministik kapı zaten RED verdiyse Gemini ÇAĞRILMAZ — eskiden burada
    sabit 10 dönüyordu ("Hook skor: 10/10 — tasarruf modu", 79/79 koşu).
    Tasarruf kapalıysa ve açılış kapıdan geçtiyse eski Gemini puanı da alınır.
    """
    ilk = (ilk_cumle(senaryo) or senaryo.strip().split(".")[0]).strip()
    if not ilk: return 0, "boş senaryo", ""

    d_skor, d_sebep = hook_puanla(senaryo)

    import os as _os
    if _os.environ.get("GEMINI_TASARRUF") == "1" or d_skor < 6:
        return d_skor, f"deterministik: {d_sebep}", ""
    ilk_cumle_m = ilk
    if len(ilk_cumle_m.split()) > 12:
        ilk_cumle_m = " ".join(ilk_cumle_m.split()[:12]) + "..."

    try:
        import bridge
    except ImportError:
        return d_skor, f"deterministik: {d_sebep} (bridge yok)", ""

    prompt = f'Score this Shorts hook (first sentence only):\n\n"{ilk_cumle_m}"\n\nReturn JSON.'

    try:
        # 19 Ara (denetim): hook puanı yardımcı çağrı (yalnız tasarruf kapalıyken, ör.
        # SEDA) → oncelik="dusuk"; senaryonun ana model kotasını yemesin.
        try:
            cevap = bridge.gemini_metin_uret(
                prompt=prompt, sistem_promptu=SISTEM,
                sicaklik=0.3, max_token=200, oncelik="dusuk",
            )
        except TypeError:
            cevap = bridge.gemini_metin_uret(
                prompt=prompt, sistem_promptu=SISTEM,
                sicaklik=0.3, max_token=200,
            )
        import json
        m = re.search(r"\{.*\}", cevap, re.DOTALL)
        if not m: return d_skor, f"deterministik: {d_sebep} (Gemini parse fail)", ""
        d = json.loads(m.group())
        return int(d.get("score", d_skor)), d.get("reason", "—"), d.get("alt_hook", "")
    except Exception as h:
        return d_skor, f"deterministik: {d_sebep} (Gemini hata: {str(h)[:80]})", ""


def main():
    if len(sys.argv) < 2:
        print("Kullanım: python hook_predictor.py 'senaryo metni'")
        return 1
    skor, sebep, alt = hook_skor_ver(sys.argv[1])
    print(f"Hook skor: {skor}/10")
    print(f"Sebep: {sebep}")
    if alt: print(f"Önerilen alternatif: {alt}")
    return 0 if skor >= 6 else 1


if __name__ == "__main__":
    sys.exit(main())
