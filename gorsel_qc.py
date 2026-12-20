"""
gorsel_qc.py — Görsel-Konu Eşleşme Kontrolü (Gemini Vision).

Pexels/Wikimedia'dan indirilen bir görselin konuyla GERÇEKTEN ilgili olup
olmadığını Gemini Vision'a sorar. Alakasızsa False döner → montajci başka
klip dener.

Kullanım (modül olarak):
    from gorsel_qc import gorsel_konuyla_eslesir_mi
    if gorsel_konuyla_eslesir_mi(image_path, "ocean sunfish", "Heaviest bony fish"):
        # kullan
"""
import os, sys, base64
from pathlib import Path

PANEL_KOK = Path(__file__).parent

# Vision çağrı kotası — quota dostu, her run max N call
GUNLUK_VISION_LIMITI = int(os.environ.get("VISION_DAILY_LIMIT", "60"))
SAYAÇ_DOSYA = PANEL_KOK / ".vision_sayac.json"


def _sayac_oku() -> dict:
    import json
    from datetime import date
    bugun = date.today().isoformat()
    if SAYAÇ_DOSYA.exists():
        try:
            d = json.loads(SAYAÇ_DOSYA.read_text())
            if d.get("tarih") == bugun: return d
        except Exception:
            pass
    return {"tarih": bugun, "kullanildi": 0}


def _sayac_artir():
    import json
    d = _sayac_oku()
    d["kullanildi"] = d.get("kullanildi", 0) + 1
    SAYAÇ_DOSYA.write_text(json.dumps(d))


def kota_var_mi() -> bool:
    return _sayac_oku().get("kullanildi", 0) < GUNLUK_VISION_LIMITI


def gorsel_konuyla_eslesir_mi(image_path: Path | str, keyword: str,
                              baslik: str = "", esik_skor: int = 6) -> bool:
    """Gemini Vision ile görsel-konu eşleşmesi sorar (0-10 skor).
    True = eşleşir, False = alakasız.

    Kota dolduğunda True döner (kötü filtreleme yerine geç ver)."""
    if not kota_var_mi():
        print(f"  [vision] kota doldu — kontrol atlandı, görsel kabul edildi")
        return True

    if not Path(image_path).exists():
        return False

    try:
        from google import genai
        from google.genai import types as gtypes
    except ImportError:
        return True  # SDK yoksa kontrolsüz geç

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        envf = PANEL_KOK / ".env"
        if envf.exists():
            for line in envf.read_text().splitlines():
                if line.startswith("GEMINI_API_KEY="):
                    api_key = line.split("=", 1)[1].strip()
                    break
    if not api_key:
        return True

    image_bytes = Path(image_path).read_bytes()
    mime = "image/jpeg" if str(image_path).lower().endswith((".jpg", ".jpeg")) else "image/png"

    # 19 Ara: ÖLÇÜT DEĞİŞTİ. Eski istem hayvan kanalı şablonuydu ("WRONG subject
    # (different species...)") ve kareyi `baslik` olarak geçen TÜRKÇE konu
    # cümlesiyle birebir kıyaslıyordu. Bu kanal metaforla çalışır ("zihin" için
    # su, "farkındalık" için ışık); birebir kıyas yanlış red üretiyordu. Ölçüm
    # (29 Kas–19 Ara): 211 puanın 50'si red (%24); koşu 50389055214'te
    # 'sunlight through dense green canopy' 2/10 red, oysa videonun yayındaki
    # karesinde tam olarak ağaç tepesinden süzülen güneş var.
    # Yeni ölçüt: kare ARAMA KELİMESİNİ gösteriyor mu + o cümlenin duygusuna /
    # metaforuna uyuyor mu + sakin bir videoda yadırgatır mı. Eski istem
    # ESKI_SORU_SABLONU olarak aşağıda duruyor (geri dönüş için).
    soru = _tek_kare_sorusu(keyword, baslik)

    try:
        # 23 Ağu: tek denemelik ham istemci yerine bridge'in retry + anahtar
        # rotasyonlu yolu (ilk 429'da kapı sessizce kapanıyordu — bkz vision_ortak.py)
        from vision_ortak import vision_uret
        resp = vision_uret(
            contents=[gtypes.Content(role="user", parts=[
                gtypes.Part.from_bytes(data=image_bytes, mime_type=mime),
                gtypes.Part.from_text(text=soru),
            ])],
            config=gtypes.GenerateContentConfig(
                temperature=0.1, max_output_tokens=10,
                thinking_config=gtypes.ThinkingConfig(thinking_budget=0),
            ),
        )
        _sayac_artir()
        skor_metin = (resp.text or "").strip()
        # İlk integer'ı çıkar
        import re
        m = re.search(r"\d+", skor_metin)
        if not m:
            return True  # parse edilemezse kabul
        skor = int(m.group())
        eslesir = skor >= esik_skor
        print(f"  [vision] '{keyword[:30]}' eşleşme skoru: {skor}/10 → {'✓ kabul' if eslesir else '✗ red'}")
        return eslesir
    except Exception as h:
        print(f"  [vision] hata: {str(h)[:140]} — kontrolsüz kabul")
        return True


# ---------------------------------------------------------------------------
# 19 Ara — ÖLÇÜT METNİ + TOPLU PUANLAMA
# ---------------------------------------------------------------------------
# Geri dönüş için saklanan eski (hayvan kanalı şablonu) istem — KULLANILMIYOR.
ESKI_SORU_SABLONU = (
    "This image will be used in a YouTube Shorts video about: '{konu}'.\n"
    "The keyword we searched was: '{keyword}'.\n\n"
    "Rate how well the image MATCHES the actual subject on a 0-10 scale where:\n"
    "  0-3 = WRONG subject (different species, unrelated scene)\n"
    "  4-5 = Vaguely related but not the actual subject\n"
    "  6-7 = Related (similar category, e.g. 'fish' for 'sunfish')\n"
    "  8-10 = Direct match (shows the actual subject)\n\n"
    "Output ONLY a single integer 0-10. No explanation."
)

OLCUT_METNI = (
    "You are checking stock-footage frames for a calm Turkish YouTube Short about "
    "spirituality / philosophy / psychology (meditative, contemplative tone).\n"
    "Score 0-10 how well the frame works AS THE VISUAL for the narration line it "
    "will play under:\n"
    "  8-10 = clearly shows the search query's subject AND fits the mood or the "
    "metaphor of the line\n"
    "  6-7  = shows the query's subject or a close visual equivalent; fits a calm, "
    "contemplative video\n"
    "  4-5  = loosely related atmosphere; would not confuse the viewer\n"
    "  0-3  = would look WRONG here: unrelated subject, office / business / "
    "advertising / product shot, phone or computer screens, visible text, logo or "
    "watermark, cartoon / 3D render / toy, scanned book page or old engraving, "
    "party / sport / crowd, or a nearly black, unreadable frame\n"
    "Metaphor is welcome: do NOT require a literal match with the Turkish sentence "
    "(water for 'mind', light for 'awareness', a closed door for 'fear' are good "
    "matches). Judge the frame against the QUERY and the FEELING of the line.\n"
)


def _tek_kare_sorusu(keyword: str, cumle: str = "") -> str:
    satir = f"Narration line (Turkish): '{cumle}'\n" if cumle else ""
    return (OLCUT_METNI + "\n" + satir +
            f"Search query: '{keyword}'\n\n"
            "Output ONLY a single integer 0-10. No explanation.")


def _api_anahtari_var_mi() -> bool:
    if os.environ.get("GEMINI_API_KEY"):
        return True
    envf = PANEL_KOK / ".env"
    if envf.exists():
        for line in envf.read_text().splitlines():
            if line.startswith("GEMINI_API_KEY=") and line.split("=", 1)[1].strip():
                return True
    return False


def kare_kimligi(i: int) -> str:
    """1-tabanlı kare sırası → kimlik ('F03'). 19 Ara (denetim): toplu vision
    yanıtı yalnız bu kimliklerle eşlenir (konuma göre değil)."""
    return f"F{int(i):02d}"


def _puanlari_ayikla(metin: str, adet: int, gecerli: list | None = None) -> list:
    """Toplu vision yanıtından puan listesi (uzunluk `adet`, okunamayan None).

    19 Ara (denetim) — SIRA KAYMASI SAĞLAMASI. Eski ayrıştırıcı dizi yanıtını
    KONUMA göre atıyordu ve '0' anahtarını, eksik/fazla elemanlı diziyi,
    'frame' alanlı nesne listesini sorgusuz kabul ediyordu. Ölçüm (d_vision.py,
    doğru puan [9,2,8,3,7,1]): 0-tabanlı anahtar → [2,8,3,7,1,None] (yanlış
    onay 2 kare), 1 eksik dizi → aynı kayma, 1 fazla dizi → yanlış onay 3 kare,
    gönderilmeyen kare + dizi → 3. karenin 8'i 3 oldu. Artık:
      - nesne: her anahtar GÖNDERİLEN bir kimlik olmalı ('F03' ya da '3');
        tek bir yabancı anahtar ('0', adet dışı, gönderilmeyen kare) → tüm
        yanıt okunamadı (None) sayılır;
      - nesne listesi: 'frame'/'id'/'no' alanı varsa ona göre, yoksa düz dizi
        kuralı;
      - düz dizi: yalnız uzunluğu GÖNDERİLEN kare sayısına EŞİTSE, gönderilen
        kareler sırasıyla eşlenir; değilse tümü None;
      - kesik JSON: yalnız tırnaklı '"F03": 7' çiftleri; satır yedeği yalnız
        satırın TAMAMI 'Frame 3: 7' / 'F03: 7' biçimindeyse.
    `gecerli`: kare gönderilen 0-tabanlı sıralar (verilmezse hepsi)."""
    import re, json
    gecerli = list(range(adet)) if gecerli is None else [i for i in gecerli if 0 <= i < adet]
    kume = set(gecerli)
    bos = [None] * adet
    puanlar: list = [None] * adet
    metin = (metin or "").strip()

    def _puan(v):
        try:
            if isinstance(v, bool):
                return None
            return max(0, min(10, int(round(float(v)))))
        except (ValueError, TypeError):
            return None

    def _sira(k):
        """'F03' / 'Frame 3' / '3' / 3 → 0-tabanlı sıra; biçim dışı → None."""
        m = re.fullmatch(r"\s*(?:frame\s*|f)?0*(\d{1,3})\s*", str(k), re.IGNORECASE)
        if not m:
            return None
        i = int(m.group(1)) - 1
        return i if i in kume else None

    # 1) JSON nesnesi / dizi
    veri = None
    m = re.search(r"\{.*\}|\[.*\]", metin, re.DOTALL)
    if m:
        try:
            veri = json.loads(m.group(0))
        except Exception:
            veri = None
    if veri is not None:
        # {"scores": [...]} / {"scores": {...}} gibi tek anahtarlı sarmalama
        if isinstance(veri, dict) and len(veri) == 1 and isinstance(
                next(iter(veri.values())), (list, dict)) and _sira(next(iter(veri))) is None:
            veri = next(iter(veri.values()))
        if isinstance(veri, dict):
            for k, v in veri.items():
                i = _sira(k)
                if i is None:
                    return bos          # yabancı anahtar: sıra güvenilmez
                puanlar[i] = _puan(v)
            return puanlar
        if isinstance(veri, list):
            kimlikli = [v for v in veri if isinstance(v, dict) and any(
                a in v for a in ("frame", "id", "no", "kimlik"))]
            if kimlikli and len(kimlikli) == len(veri):
                for v in veri:
                    k = next(v[a] for a in ("frame", "id", "no", "kimlik") if a in v)
                    i = _sira(k)
                    if i is None:
                        return bos
                    puanlar[i] = _puan(v.get("score", v.get("skor")))
                return puanlar
            if len(veri) != len(gecerli):
                print(f"  [vision] dizi yanıtı {len(veri)} eleman, gönderilen kare "
                      f"{len(gecerli)} → sıra güvenilmez, hepsi ölçülemedi")
                return bos
            for i, v in zip(gecerli, veri):
                puanlar[i] = _puan(v.get("score", v.get("skor")) if isinstance(v, dict) else v)
            return puanlar
    # 2) Kesik JSON: tırnaklı kimlik çiftleri
    ciftler = re.findall(r'"((?:F|Frame\s*)?\d{1,3})"\s*:\s*(\d{1,2})', metin, re.IGNORECASE)
    if ciftler:
        for k, v in ciftler:
            i = _sira(k)
            if i is None:
                return bos
            if puanlar[i] is None:
                puanlar[i] = _puan(v)
        return puanlar
    # 3) Satır yedeği: satırın TAMAMI 'Frame 3: 7' / 'F03 = 7'
    for k, v in re.findall(r"(?im)^\s*((?:frame\s*|f)?\d{1,3})\s*[:=]\s*(\d{1,2})\s*(?:/\s*10)?\s*$",
                           metin):
        i = _sira(k)
        if i is None:
            return bos
        if puanlar[i] is None:
            puanlar[i] = _puan(v)
    return puanlar


def toplu_puanla(ogeler: list[dict]) -> list:
    """TÜM adayların karelerini TEK Gemini çağrısında puanlar.

    ogeler: [{"kare": Path, "sorgu": str, "cumle": str, "hook": bool}, ...]
    Döner : ogeler ile aynı uzunlukta liste; her eleman 0-10 puan ya da None
            (ölçülemedi: kota/SDK/anahtar yok, kare okunamadı, yanıt okunamadı).

    19 Ara — NEDEN: eskiden klip başına 1 vision çağrısı vardı (3 klip = 3 çağrı).
    Klip sayısı 5-8'e çıkınca çağrı da 5-8 olacaktı; Gemini ücretsiz kotası
    zaten günün 3-4. videosunda bitiyor (AK koşularının %66'sı). Çoklu görsel
    tek istek = kotadan 1 çağrı. Kareler 360×640'a küçültülür (istek küçük kalsın).
    Asla istisna yükseltmez: hata = hepsi None ("ölçülemedi")."""
    adet = len(ogeler)
    if adet == 0:
        return []
    bos = [None] * adet
    if not kota_var_mi():
        print("  [vision] günlük sayaç doldu — toplu kontrol atlandı")
        return bos
    try:
        from google.genai import types as gtypes
    except ImportError:
        return bos
    if not _api_anahtari_var_mi():
        return bos

    parcalar = []
    gecerli: list[int] = []
    try:
        parcalar.append(gtypes.Part.from_text(text=(
            OLCUT_METNI +
            "Frames marked HOOK are the FIRST frame of the video: additionally "
            "require a bright, striking, clearly readable subject (close-up of a "
            "person, or a subject with strong motion). A dark, flat or generic "
            "landscape HOOK frame scores at most 5.\n\n"
            # 19 Ara (denetim): sıra kayması sağlaması — her kare KİMLİKLE
            # (F01, F02…) etiketlenir, kimlik görselin altındaki şeritte de
            # yazılıdır; yanıt yalnız kimlikle eşlenir (_puanlari_ayikla).
            f"There are {adet} frames below, each with an ID (F01, F02, ...). Each "
            "frame is preceded by a text label with its ID, narration line and "
            "search query; the SAME ID is also printed in the black strip we added "
            "UNDER each image. That strip is ours: IGNORE it when judging (it is "
            "not 'visible text' in the footage).\n"
            "Return ONLY a JSON object mapping each frame ID to an integer score, "
            'for ALL frames, e.g. {"F01":7,"F02":3}. No other text.')))
        for i, o in enumerate(ogeler, 1):
            yol = Path(o.get("kare") or "")
            if not yol.exists() or yol.stat().st_size < 500:
                continue
            kimlik = kare_kimligi(i)
            veri = _kucuk_jpeg(yol, kimlik=kimlik)
            if not veri:
                continue
            etiket = (f"Frame ID {kimlik}{' [HOOK]' if o.get('hook') else ''} — "
                      f"line: '{str(o.get('cumle', ''))[:160]}' — "
                      f"query: '{str(o.get('sorgu', ''))[:60]}'")
            parcalar.append(gtypes.Part.from_text(text=etiket))
            parcalar.append(gtypes.Part.from_bytes(data=veri, mime_type="image/jpeg"))
            gecerli.append(i - 1)
    except Exception as h:
        print(f"  [vision] toplu istek kurulamadı: {str(h)[:100]}")
        return bos
    if not gecerli:
        return bos

    try:
        from vision_ortak import vision_uret
        _ayar = dict(temperature=0.1, max_output_tokens=max(160, 16 * adet + 40),
                     thinking_config=gtypes.ThinkingConfig(thinking_budget=0))
        try:
            # 19 Ara (denetim): JSON kipinde yanıt (düz metin/kesik satır riski azalır)
            config = gtypes.GenerateContentConfig(response_mime_type="application/json",
                                                  **_ayar)
        except Exception:
            config = gtypes.GenerateContentConfig(**_ayar)
        resp = vision_uret(
            contents=[gtypes.Content(role="user", parts=parcalar)],
            config=config,
        )
        _sayac_artir()
        puanlar = _puanlari_ayikla(getattr(resp, "text", "") or "", adet, gecerli)
    except Exception as h:
        print(f"  [vision] toplu hata: {str(h)[:140]} — ölçülemedi")
        return bos
    # kare gönderilmeyen sıraya puan uydurulmasın
    for i in range(adet):
        if i not in gecerli:
            puanlar[i] = None
    olculen = [p for p in puanlar if p is not None]
    print(f"  [vision] TOPLU: {adet} kare tek çağrıda — {len(olculen)} puan "
          f"({', '.join(str(p) if p is not None else '?' for p in puanlar)})")
    return puanlar


def _kucuk_jpeg(yol: Path, azami: tuple[int, int] = (360, 640), kimlik: str = "") -> bytes:
    """Kareyi ≤360×640 JPEG'e indirir. Pillow yoksa/bozulursa dosyayı olduğu gibi
    (en çok 1,5 MB) yollar; o da olmazsa boş döner.
    19 Ara (denetim): `kimlik` verilirse görselin ALTINA ayrı siyah şerit eklenip
    kimlik (F03) yazılır — görüntünün kendisine yazı binmez. Şerit çizilemezse
    kare şeritsiz gider (metin etiketi yine kimliği taşır)."""
    try:
        from PIL import Image
        import io
        with Image.open(yol) as im:
            im = im.convert("RGB")
            im.thumbnail(azami)
            if kimlik:
                try:
                    from PIL import ImageDraw, ImageFont
                    serit = 44
                    tuval = Image.new("RGB", (im.width, im.height + serit), (0, 0, 0))
                    tuval.paste(im, (0, 0))
                    try:
                        yazi = ImageFont.truetype(str(PANEL_KOK / "fonts" / "Anton-Regular.ttf"), 30)
                    except Exception:
                        yazi = ImageFont.load_default()
                    ImageDraw.Draw(tuval).text((10, im.height + 5), kimlik,
                                               fill=(255, 255, 255), font=yazi)
                    im = tuval
                except Exception:
                    pass
            tampon = io.BytesIO()
            im.save(tampon, format="JPEG", quality=80)
            return tampon.getvalue()
    except Exception:
        try:
            veri = Path(yol).read_bytes()
            return veri if len(veri) <= 1_500_000 else b""
        except Exception:
            return b""


def main():
    """CLI test: python gorsel_qc.py image.jpg 'sunfish'"""
    if len(sys.argv) < 3:
        print("Kullanım: python gorsel_qc.py <image_path> <keyword> [baslik]")
        return 1
    r = gorsel_konuyla_eslesir_mi(
        sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "",
    )
    print(f"Eşleşir mi: {r}")
    return 0 if r else 1


if __name__ == "__main__":
    sys.exit(main())
