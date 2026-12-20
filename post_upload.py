"""
post_upload.py — Yayın sonrası enrichment pipeline.

yukleyici.py'nin başarıyla bıraktığı .basarili_yayin JSON'unu okur ve
sırasıyla:
    1) Pinterest'e pin oluştur (varsa PINTEREST_TOKEN)
    2) Instagram story (varsa IG_AKASHA_TOKEN)
    (KAPAK ve çok dilli altyazı adımları 19 Ara'da kapatıldı — aşağıdaki notlar.)

Hepsi continue-on-error mantığıyla — biri fail ederse diğerleri akar.

19 Ara — KAPAK (thumbnail) ADIMI KALDIRILDI, GERİ EKLEME:
    Eski 1. adım her public videoya thumbnail_ab.uret_iki ile kapak yazıyordu: arama =
    başlığın ilk 2 kelimesi, görsel = Pexels'in İLK sonucu, denetim = yok. 18 Ara logu
    14/14 koşuda "✓ Thumbnail A aktif"; canlı kapaklar konuyla ilgisiz stok fotoğraftı
    (BEAs34ngWk4 yemek salonu, XDRZihfsgSA sokakta gençler), kardeş kanalda bir videonun
    kapağı yetişkin ürünü fotoğrafıydı. Shorts akışında kapak videonun kendi karesidir.
    Bu dosya artık kapak modüllerini import ETMEZ; thumbnail_ab.py ve thumbnail.py'deki
    Pexels/YouTube kapak yolları da ayrıca kapalıdır (çift kilit).

Kullanım:
    python post_upload.py  # .basarili_yayin'i okur, hepsini çağırır
"""
import json, os, sys, subprocess
from pathlib import Path

PANEL_KOK = Path(__file__).parent
BASARILI = PANEL_KOK / ".basarili_yayin"
MULTILANG_KAPALI = True   # 19 Ara — gerekçe multilang_caption() içinde


def _veri_oku() -> dict:
    if not BASARILI.exists():
        print("[post_upload] .basarili_yayin yok — yayın olmamış veya zaten işlenmiş")
        sys.exit(0)
    return json.loads(BASARILI.read_text())


def pinterest_pin_olustur(veri: dict, thumb_yolu: Path | None) -> bool:
    """Pinterest'e pin oluştur."""
    try:
        from pinterest_pin import pin_olustur
    except ImportError as h:
        print(f"  pinterest_pin modül yok: {h}"); return False
    sonuc = pin_olustur(
        veri["video_id"], veri["title"],
        veri.get("aciklama", "") or veri["title"],
        thumb_yolu,
    )
    return sonuc is not None


def multilang_caption(veri: dict) -> bool:
    """Senaryodan TR/ES/PT altyazı yükle. Senaryo dosyası ses_ciktilari/'da."""
    # 19 Ara: KAPALI. Ölçüm: 14/14 koşuda "[multilang] 0/1 dil yüklendi" (çeviri
    # servisi "too many requests"). Çalışsaydı da yanlış çalışacaktı:
    # multilang_caption.metin_cevir kaynağı source="en" sayıyor, senaryo ise TÜRKÇE —
    # çıkan İspanyolca altyazı anlamsız olur ve canlı videoya yazılırdı (400 YouTube
    # birimi/video). Alt süreç artık başlatılmıyor. Yeniden açmak için önce
    # multilang_caption.py'de kaynak dil "tr" yapılıp çıktı okunarak doğrulanmalı.
    if MULTILANG_KAPALI:
        print("  çok dilli altyazı KAPALI (19 Ara: 14/14 koşuda başarısız + kaynak dil hatalı)")
        return False
    # Senaryo dosyasını bul (seslendirici çıktısı)
    ses_klasor = PANEL_KOK / "ses_ciktilari"
    if not ses_klasor.exists():
        print("  ses_ciktilari klasörü yok"); return False
    txt_dosyalar = sorted(ses_klasor.glob("*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not txt_dosyalar:
        print("  Senaryo .txt bulunamadı"); return False
    senaryo_yolu = txt_dosyalar[0]

    try:
        r = subprocess.run(
            ["python3", str(PANEL_KOK / "multilang_caption.py"),
             veri["video_id"], str(senaryo_yolu),
             # 7 Ağu KOTA FIX: 3 dil = 1200 birim/video. upload(1600)×4 + captions(1200)×4
             # = 11.200 > 10.000 günlük limit → günün son videosunda kota bitiyor ve
             # kapak/altyazı/yorum sessizce düşüyordu (3 gecede kanıtlandı). Tek dile
             # indirildi: 400 birim/video, günlük toplam ~8.000 (güvenli bölge).
             "--diller", "es"],
            timeout=120, capture_output=True, text=True,
        )
        print(r.stdout[-500:])
        if r.stderr: print(r.stderr[-300:])
        return r.returncode == 0
    except Exception as h:
        print(f"  multilang fail: {h}"); return False


IG_GRAPH = "https://graph.instagram.com/v21.0"


def ig_belirtec_gecerli(zaman_asimi: int = 15) -> tuple[bool, str]:
    """IG_AKASHA_TOKEN + IG_AKASHA_USER_ID var mı ve belirteç Graph API'de geçerli mi.
    GET {IG_GRAPH}/me?fields=id — yalnız belirteç gider, video gitmez. 200 + 'id' →
    (True, ''); başka her şey (ağ hatası dahil) → (False, neden). Belirteç değeri
    hiçbir yere yazılmaz/basılmaz."""
    token = (os.environ.get("IG_AKASHA_TOKEN") or "").strip()
    if not token:
        return False, "IG_AKASHA_TOKEN yok"
    if not (os.environ.get("IG_AKASHA_USER_ID") or "").strip():
        return False, "IG_AKASHA_USER_ID yok"
    try:
        import requests
        r = requests.get(f"{IG_GRAPH}/me", params={"fields": "id", "access_token": token},
                         timeout=zaman_asimi)
        if r.status_code == 200 and (r.json() or {}).get("id"):
            return True, ""
        try:
            mesaj = str(((r.json() or {}).get("error") or {}).get("message") or "")[:140]
        except Exception:
            mesaj = ""
        return False, f"HTTP {r.status_code} {mesaj}".strip()
    except Exception as h:
        return False, f"yoklama hatası: {type(h).__name__}"


def ig_story_paylas(veri: dict) -> bool:
    """En son üretilen MP4'ü @akashainme'ye STORY + REEL akıt (gated)."""
    try:
        import instagram_paylas
    except ImportError as h:
        print(f"  instagram_paylas modül yok: {h}"); return False
    # 19 Ara (denetim): instagram_paylas.paylas ÖNCE videoyu tmpfiles.org'a yüklüyor,
    # SONRA belirteci deniyordu. 18 Ara 22:22 canlı log: video tmpfiles'a gitti, ardından
    # 'Error validating access token: The session has been invalidated'. Belirteç
    # geçersizken her yayında video üçüncü taraf siteye çıkıyordu. Artık önce ucuz bir
    # yoklama (GET /me, video gitmez); geçerli değilse hiçbir dosya dışarı çıkmaz.
    gecerli, neden = ig_belirtec_gecerli()
    if not gecerli:
        print(f"  [ig] belirteç geçersiz/yok — atlandı, video dışarı yüklenmedi ({neden})")
        # Uyarı bayrağı yalnız Graph API belirteci gerçekten REDDETTİYSE (HTTP yanıtı);
        # belirteç hiç tanımlı değilse (kapı kapalı) ya da ağ hatasında issue açılmaz.
        if neden.startswith("HTTP"):
            try:
                (PANEL_KOK / ".ig_belirtec_gecersiz").write_text(neden, encoding="utf-8")
            except Exception:
                pass
        return False
    mp4lar = sorted((PANEL_KOK / "shorts_ciktilari").glob("shorts_*.mp4"),
                    key=lambda p: p.stat().st_mtime, reverse=True)
    if not mp4lar:
        print("  shorts MP4 bulunamadı — atlandı"); return False
    yt = f"https://youtu.be/{veri['video_id']}"
    caption = f"{veri['title']}\n\nDevamı YouTube'da 🕯️ {yt}\n\n#spiritüellik #farkındalık #jung #içsesyolculuk"
    return instagram_paylas.paylas(mp4lar[0], caption, reel_de=False)  # Emre 26 Haz: sadece STORY


def main() -> int:
    veri = _veri_oku()
    print(f"[post_upload] Video: {veri['video_id']} | {veri['title'][:50]}")

    sonuclar = {}

    # 19 Ara: eski "[1/4] Thumbnail üretim + upload" adımı KALDIRILDI (dosya başı not).
    # Shorts kapağı videonun kendi karesidir; bu betik YouTube'a kapak YAZMAZ.
    print("\n[kapak] atlandı — Shorts kapağı videonun kendi karesi (19 Ara: Pexels kapağı kaldırıldı)")

    # 1) Pinterest pin — görsel verilmiyor; pinterest_pin'in Pexels yedeği de
    #    thumbnail.pexels_landscape_indir kapalı olduğu için "kaynak yok" der.
    print("\n[1/3] Pinterest pin...")
    try:
        sonuclar["pinterest"] = pinterest_pin_olustur(veri, None)
    except Exception as h:      # tek adımın hatası diğerlerini düşürmesin
        print(f"  pinterest fail: {str(h)[:120]}"); sonuclar["pinterest"] = False

    # 2) Instagram STORY + REEL (@akashainme) — gated, token gelince aktif
    print("\n[2/3] Instagram story + reel (@akashainme)...")
    try:
        sonuclar["instagram"] = ig_story_paylas(veri)
    except Exception as h:
        print(f"  instagram fail: {str(h)[:120]}"); sonuclar["instagram"] = False

    # 3) Multilang caption — 19 Ara: kapalı (gerekçe işlevin içinde)
    print("\n[3/3] Multilang caption upload...")
    sonuclar["multilang"] = multilang_caption(veri)

    print(f"\n[post_upload] Özet:")
    for k, v in sonuclar.items():
        icon = "✓" if v else "✗"
        print(f"  {icon} {k}")

    # 19 Ara: çıkış kodu artık hep 0. Eskiden "hiçbiri başarılı değilse 1" dönüyordu ve
    # tek "başarı" denetimsiz kapaktı; kapak kalkınca Pinterest/IG belirteci olmayan her
    # koşu kırmızı adım üretirdi. Yan adımların sonucu yukarıdaki özet satırlarındadır.
    return 0


if __name__ == "__main__":
    sys.exit(main())
