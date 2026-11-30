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

SENARYO_SISTEM_PROMPTU = """Türkçe spiritüel/Jung-vari motivasyon YouTube Shorts
anlatıcısısın — kanal: **Aydınlanmanın Doruk Noktası** (@akashainme).
İşin RETENTION — ilk 2 saniye videonun yaşar ya da ölür.
İzleyici "vay bu ben" diye hissetmeli.

═══ KURAL #0 — KAYNAK SADAKATI (en üst kural) ═══
Senaryo kaynakla %100 uyumlu olmalı. Ne mesaj ne yazar ne de kavramı çarpıt.
- ACIM (Mucizeler Kursu) bir ders veriyorsa o dersin gerçek mesajını anlat
- Tao Te Jing bir bölüm: gerçek Lao Tzu metnini referans al
- Jung kavramı: Jung'un gerçek yazılarına sadık kal (gölge, persona, vb.)
- Sahte alıntı, uydurma yazar, abartı sayı YOK.

DİL: Sade, temiz, akıcı **TÜRKÇE**. Yabancı sözcük asgari.

TON: Sakin, derin, bilge — bağırmayan. Yunus Emre + Mevlana tonu.
"Sen" hitabı (yumuşak), asla "siz". Klişe motivasyon DEĞİL.

═══ YAPI (toplam 60-80 kelime ≈ 35-45 saniye Türkçe TTS) ═══
🔴 KISA = YÜKSEK RETENTION (9 Tem 2026 kanal verisi: Cosmos 60-75 kelime = %65
retention; uzun videolar retention'ı düşürüp Shorts feed dağıtımını kesiyor —
TC 47-60sn videolarla çöktü). KISA TUT, derinliği KORU ama her kelime saysın.
- HOOK (ilk cümle, MAX 8 kelime): kendini-görme açıcı.
  Örnek: "Carl Jung en güçlü hediyenin sandığın yerde olmadığını söyledi."
        "Tao Te Jing'de su, en güçsüzdür — ama her şeyi yener."
        "Mucizeler Kursu'nun ilk dersi seni nasıl özgür kılar?"
  YASAK açılışlar (AI sinyali):
     "Biliyor muydun..." / "Hiç düşündün mü..." / "Bir gün..."

- TURN (1 cümle): hook'u açan sürpriz gerçek
- CONTEXT (1 cümle): kavramın derin anlamı, sade dilde. Mümkünse SOMUT bir yıl/
  alıntı/kavram adı (Jung 1916, ACIM Ders 137, Tao Bölüm 8) — güven inşa eder.
  (KISA VİDEO: ara-kanca YOK, fazladan cümle YOK — her cümle retention'ı belirler.)
- PAYOFF (1 kısa cümle): izleyiciyi içine döndüren düşünce.
  Örnek: "Belki de aradığın hiç kaybolmadı, sen onun kendini görmesini bekledin."
- SON CÜMLE (MAX 8 kelime) — konuya göre BİRİNİ seç:
  A) YORUM DAVETİ (konu kişisel yankı taşıyorsa — 3 videodan ~2'sinde):
     tek, içten, anında cevaplanır soru. Örnek:
     "Sen en çok nerede takılıyorsun?" / "Bu sana da oldu mu?" /
     "İçinden geçen ilk kelime ne?"
     ("yorum yap" DEME — soru kendisi davettir.)
  B) ABONE ÇAĞRISI (diğerlerinde, sıcak): "Yolun aydın olsun — abone ol." /
     "İçsel yolculuğa devam — takip et."
  ── DÖNGÜ KURALI: bitiş "veda" hissi vermesin — video başa sardığında akış
     doğal dursun (kesintisiz döngü = tekrar izleme = algoritma sinyali).

YASAK:
- "Şimdi sana harika bir sır vereceğim" (reklamcı dil)
- "Hayat bir yolculuktur" (klişe)
- "Beynimizin %10'u" (pop-bilim yalan)
- 'Like', 'paylaş', "yorum yap/yorumlara yaz" KELİMELERİ (soru sorabilirsin — komut verme)
- # hashtag, emoji (senaryo metninde)

Kısıt:
- Toplam: 60-80 kelime (CTA dahil). 85'i geçme. 🔴 KISA TUT (retention).
- Kısa cümleler, konuşma ritmi. "Bir gün düşündüm ki..." tarzı yumuşak akış.
- Sadece konuşulan metni çıktı ver — başlık yok, etiket yok, tırnak yok.
"""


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
        hedef_kelime = "58-64"   # VARSAYILAN: ölçülen en iyi bant (35-43 sn)
        min_kelime = 55
        azami_kelime = 65

    temel_prompt = (
        f"Headline: {haber['baslik']}\n"
        f"Source URL: {haber['url']}\n"
        f"Engagement signal: score={haber.get('skor')}, "
        f"comments={haber.get('yorum_sayisi')}, age={haber.get('yas_saat')}h\n\n"
        f"Write the Shorts voice-over script now ({hedef_kelime} words, TURKISH ONLY — Türkçe yaz)."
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
    # Çok kısa çıkarsa 1 kez daha dene + FAZ 8: Hook Predictor ile zayıf hook'u rejene
    son_senaryo = ""
    for deneme in range(3):
        if deneme == 0:
            ek = ""
        elif son_senaryo and len(son_senaryo.split()) < min_kelime:
            ek = (f"\n\nYOUR PREVIOUS DRAFT WAS TOO SHORT ({len(son_senaryo.split())} words). "
                  f"Rewrite it {hedef_kelime} words by adding one concrete detail to CONTEXT. Keep the same hook.")
        elif son_senaryo and len(son_senaryo.split()) > azami_kelime:
            ek = (f"\n\nYOUR PREVIOUS DRAFT WAS TOO LONG ({len(son_senaryo.split())} words, "
                  f"max {azami_kelime}). Channel data: videos over 45 seconds get HALF the views "
                  f"(p=0.0034). Rewrite it to {hedef_kelime} words — cut the weakest sentence, "
                  f"keep the hook and the closing line. Depth stays, filler goes.")
        else:
            # Hook zayıf — yeni hook iste
            ek = (f"\n\nYOUR PREVIOUS HOOK WAS WEAK. The first sentence must be MAX 8 words, "
                  f"with a concrete subject + a surprising specific detail (number, comparison, or contradiction). "
                  f"NO question marks, NO 'did you know', NO generic openers. Rewrite the entire script with a stronger hook.")

        senaryo = bridge.gemini_metin_uret(
            prompt=temel_prompt + ek,
            sistem_promptu=AKTIF_SENARYO_PROMPT,
            sicaklik=0.85 if deneme > 0 else 0.8,
            max_token=2048,
        ).strip('"').strip()
        son_senaryo = senaryo

        if len(senaryo.split()) < min_kelime:
            continue  # Yetersiz uzunluk — bir sonraki deneme

        if len(senaryo.split()) > azami_kelime:
            print(f"[seslendirici] Uzunluk kapısı RED ({len(senaryo.split())} kelime "
                  f"> {azami_kelime}) — yeniden üretiliyor", flush=True)
            if deneme < 2:
                continue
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
            return senaryo

        # FAZ 8: Hook predictor
        try:
            import hook_predictor
            skor, sebep, alt = hook_predictor.hook_skor_ver(senaryo)
            print(f"[seslendirici] Hook skor: {skor}/10 — {sebep[:80]}")
            if skor >= 6:
                return senaryo
            if alt:
                print(f"   ↪ Önerilen alt hook: {alt}")
            if deneme < 2:
                continue  # Yeniden dene
            else:
                # Son deneme — kabul et
                return senaryo
        except Exception as h:
            print(f"[seslendirici] Hook predictor hata: {str(h)[:120]} — kabul edildi")
            return senaryo
    return son_senaryo
    raise RuntimeError(
        f"Senaryo 2 denemede de çok kısa ({len(son_senaryo.split())} kelime). "
        f"Ham çıktı: {son_senaryo!r}"
    )


def senaryoyu_denetlet(senaryo: str, haber: dict) -> str:
    baglam = (
        f"Bu metin ~25-30 saniyelik viral YouTube Shorts seslendirme senaryosu.\n"
        f"Haber: {haber['baslik']}\n"
        f"Kaynak: {haber['url']}\n"
        f"Hedef: KESİN 60-75 İngilizce kelime (subscribe CTA dahil). ASLA uzatma — kısa = yüksek "
        f"tamamlanma oranı (en kritik Shorts sinyali). 70 kelimeyi aşan "
        f"revize KABUL EDİLEMEZ. Güçlü hook + curiosity bridge korunmalı, "
        f"dil İngilizce kalmalı."
    )
    rapor = bridge.metin_onay_iste(senaryo, baglam=baglam)
    print(f"[seslendirici] Metin denetimi → {rapor['karar']}: {rapor['ozet']}")
    if rapor.get("iyilestirmeler"):
        for i in rapor["iyilestirmeler"]:
            print(f"  ↪ {i}")
    return rapor.get("revize_metin", senaryo).strip()


_STOPWORDS = {
    "the", "a", "an", "is", "are", "was", "were", "to", "of", "in", "on",
    "at", "for", "and", "or", "but", "it", "its", "this", "that", "with",
    "as", "by", "be", "has", "have", "had", "you", "your", "can", "will",
    "just", "not", "no", "now", "so", "we", "they", "he", "she", "i",
    "from", "up", "out", "if", "all", "do", "does", "did", "what", "why",
}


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
        sade = "".join(c for c in k.lower() if c.isalnum())
        if sade in _STOPWORDS:
            continue
        if len(sade) > en_uzun:
            en_uzun, en_iyi = len(sade), i
    return en_iyi


def _karaoke_ass(cues: list[tuple[int, int, str]], grup: int = 3) -> str:
    """
    Captacity-tarzı animasyonlu viral altyazı (Captacity repo mantığı, kendi
    implementasyonumuz — ek bağımlılık yok).
    - 3 kelimelik hızlı bloklar
    - Her bloğa POP animasyonu (\\t ile scale büyüt-küçült)
    - Hızlı fade-in (\\fad)
    - Ana kelime SARI + büyütülmüş scale
    - Kalın siyah outline + gölge (sessiz izleyene maksimum okunabilirlik)
    """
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
        "Style: Pop,Arial Black,56,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
        "1,0,0,0,100,100,0,0,1,6,3,2,80,80,260,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, "
        "MarginV, Effect, Text\n"
    )
    SARI = r"{\c&H0000FFFF&}"
    BEYAZ = r"{\c&H00FFFFFF&}"
    # Captacity-tarzı pop: ilk 120ms scale 70→105→100, fade-in 80ms.
    POP_GIRIS = r"{\fad(80,40)\t(0,80,\fscx110\fscy110)\t(80,160,\fscx100\fscy100)}"
    satirlar: list[str] = []
    # MAX_KARAKTER_PER_GRUP: 1080px ekran, 80px margin, font Arial Black 56pt
    # Tahmini her harf ~28-32 piksel → kullanılabilir 920px = ~30 karakter max
    # Güvenli sınır: 24 karakter (uzun kelime + boşluklar dahil)
    MAX_KARAKTER = 24

    def _akilli_grupla(kelimeler):
        """Karakter sayısına göre grup oluştur — uzun kelime taşmasın."""
        gruplar = []
        mevcut = []
        mevcut_uzunluk = 0
        for k in kelimeler:
            # Tek başına uzun kelime: ayrı gruba
            if len(k) >= MAX_KARAKTER:
                if mevcut:
                    gruplar.append(mevcut)
                    mevcut = []
                    mevcut_uzunluk = 0
                gruplar.append([k])
                continue
            # Eklemek taşırır mı?
            yeni_uzunluk = mevcut_uzunluk + len(k) + (1 if mevcut else 0)
            if yeni_uzunluk > MAX_KARAKTER and mevcut:
                gruplar.append(mevcut)
                mevcut = [k]
                mevcut_uzunluk = len(k)
            else:
                mevcut.append(k)
                mevcut_uzunluk = yeni_uzunluk
        if mevcut:
            gruplar.append(mevcut)
        return gruplar

    for offset, duration, metin in cues:
        kelimeler = metin.split()
        if not kelimeler:
            continue
        gruplar = _akilli_grupla(kelimeler)
        toplam = len(kelimeler)
        baslangic = offset
        for g in gruplar:
            pay = duration * (len(g) / toplam)
            bit = baslangic + pay
            vi = _vurgu_kelime(g)
            parcalar = []
            for i, w in enumerate(g):
                if i == vi:
                    # ana kelime: sarı + biraz daha büyük (15% scale)
                    parcalar.append(rf"{SARI}{{\fscx115\fscy115}}{w.upper()}{{\fscx100\fscy100}}{BEYAZ}")
                else:
                    parcalar.append(w)
            metin_ass = POP_GIRIS + " ".join(parcalar)
            satirlar.append(
                f"Dialogue: 0,{_ass_zaman(baslangic/10000.0)},"
                f"{_ass_zaman(bit/10000.0)},Pop,,0,0,0,,{metin_ass}"
            )
            baslangic = bit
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


async def _gemini_tts_dene(metin: str, mp3_yolu: Path, ass_yolu: Path) -> bool:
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
        sure_sn = await _aio.to_thread(gemini_tts.seslendir, ses_metni, mp3_yolu)
        if not sure_sn:
            return False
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
    except Exception as h:
        print(f"[seslendirici] Gemini TTS hata: {str(h)[:140]} → edge-tts", flush=True)
        return False


async def _seslendir_async(metin: str, mp3_yolu: Path, ass_yolu: Path) -> None:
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
    if await _gemini_tts_dene(metin, mp3_yolu, ass_yolu):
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


def seslendir(metin: str, mp3_yolu: Path, ass_yolu: Path) -> None:
    asyncio.run(_seslendir_async(metin, mp3_yolu, ass_yolu))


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
        except Exception as _ih:
            print(f"[seslendirici] imla kapısı atlandı: {str(_ih)[:70]}", flush=True)

        print(f"[seslendirici] edge-tts ile ses + ASS altyazı üretiliyor ({SES})...")
        seslendir(final_metin, mp3_yolu, ass_yolu)

        boyut_kb = mp3_yolu.stat().st_size / 1024
        ass_dialog = ass_yolu.read_text(encoding="utf-8").count("Dialogue:")
        print(f"[seslendirici] MP3 hazır: {mp3_yolu.name} ({boyut_kb:.1f} KB)")
        print(f"[seslendirici] ASS hazır: {ass_yolu.name} ({ass_dialog} altyazı bloğu, sarı vurgulu)")
        print(f"[seslendirici] TXT hazır: {txt_yolu.name}")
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


if __name__ == "__main__":
    sys.exit(main())
