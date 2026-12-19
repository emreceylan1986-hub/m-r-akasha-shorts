"""
retention_learner.py — Retention Drop-off Öğrenici (Faz 4).

YouTube Analytics API'den top 10 viralin retention curve'ünü çek:
    dimensions=elapsedVideoTimeRatio
    metrics=audienceWatchRatio,relativeRetentionPerformance

100 data point (0.01..1.0) verir → en büyük drop-off noktası bul → bu saniyeye
seslendirici.py prompt'una feedback yaz.

Çıktı: retention_feedback.json — seslendirici prompt'una otomatik yedirilir.

Kullanım:
    python retention_learner.py

# 19 Ara: ÖLÜ/KİRLİ DÖNGÜ ONARIMI
#   Ölçüm: retention_feedback.json 26 Haz'dan beri aynı ve içinde VERİ YOK
#   ("Top drop seconds: no data yet"), ama veri yokken bile "sayı, karşılaştırma,
#   sürpriz ekle" tavsiyesi yazılıyordu. Bu dosyayı repoda OKUYAN kod da yok
#   (seslendirici.py'de retention_feedback araması 0 sonuç) → döngü hiç kapanmamış.
#   1) Veri yoksa tavsiye metni BOŞ yazılır ("veri_var": false).
#   2) Tavsiye Türkçe ve uydurmaya itmeyen biçimde: "sayı/istatistik ekle" yerine
#      "yeni bir soru aç / somut bir imge ver"; uydurma sayı açıkça yasak.
#   3) taze_geri_bildirim(): okuyacak paket için tek giriş — yalnız ≤14 günlük ve
#      verili dosyadan metin döndürür, aksi halde "".
#   4) SHORT_DURATION_SN 30 → 35 (yayındaki videoların ölçülen medyan süresi 34,7 sn;
#      30 ile düşüş saniyesi ~%14 erken hesaplanıyordu).
#   NOT: çıktı state_push.sh tarafından commit edilmiyor (istek yayın paketinde).
"""
import json, sys
from datetime import datetime, timezone
from pathlib import Path

PANEL_KOK = Path(__file__).parent
TOKEN_AN = PANEL_KOK / "token_analytics.json"
TOKEN_BASIT = PANEL_KOK / "token.json"
CIKTI = PANEL_KOK / "retention_feedback.json"

# Shorts süresi tahmini (saniye) — 30s baz, ratio*30 ≈ saniye
# 19 Ara: 35 (ölçülen medyan 34,7 sn; hedef süre 30-35 sn)
SHORT_DURATION_SN = 35
GERI_BILDIRIM_AZAMI_YAS_GUN = 14


def geri_bildirim_metni(en_sik: list) -> str:
    """En sık düşüş saniyelerinden senaryo yazarına not. Veri yoksa '' (tavsiye uydurulmaz).
    en_sik: [(saniye_kovası, adet), ...]"""
    if not en_sik:
        return ""
    sirali = sorted(en_sik, key=lambda x: -x[1])[:5]
    saniyeler = ", ".join(f"{int(s)}-{int(s) + 2}. sn ({n} video)" for s, n in sirali)
    return (
        "KANALIN KENDİ İZLENME VERİSİ — izleyicinin en çok ayrıldığı anlar: "
        f"{saniyeler}.\n"
        "→ Bu saniyelerde ve hemen öncesinde yeni bir soru aç ya da somut bir imge ver; "
        "cümleyi kısalt. Uydurma sayı, istatistik, yıl ya da 'araştırmalara göre' EKLEME.\n"
    )


def taze_geri_bildirim(azami_gun: int = GERI_BILDIRIM_AZAMI_YAS_GUN, yol: Path | None = None) -> str:
    """retention_feedback.json TAZE ve VERİLİ ise tavsiye metni, değilse ''.
    Okuyan paket (senaryo) bunu çağırmalı; bayat dosyayı doğrudan okumamalı."""
    try:
        d = json.loads((yol or CIKTI).read_text(encoding="utf-8"))
        uretim = datetime.fromisoformat(str(d.get("uretim", "")).replace("Z", "+00:00"))
        if uretim.tzinfo is None:
            uretim = uretim.replace(tzinfo=timezone.utc)
        yas = (datetime.now(timezone.utc) - uretim).total_seconds() / 86400
        if yas > azami_gun or yas < -1 or not d.get("video_analizi"):
            return ""
        return str(d.get("seslendirici_feedback") or "")
    except Exception:
        return ""


def istemciler():
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    SCOPES = [
        "https://www.googleapis.com/auth/youtube",
        "https://www.googleapis.com/auth/yt-analytics.readonly",
    ]
    yol = TOKEN_AN if TOKEN_AN.exists() else TOKEN_BASIT
    if not yol.exists():
        return None, None
    creds = Credentials.from_authorized_user_file(str(yol), SCOPES)
    try:
        if creds.expired and creds.refresh_token: creds.refresh(Request())
    except Exception as h:
        print(f"[retention] refresh fail: {h}"); return None, None
    try:
        yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
        yta = build("youtubeAnalytics", "v2", credentials=creds, cache_discovery=False)
        return yt, yta
    except Exception:
        return None, None


def kanal_id(yt) -> str:
    return yt.channels().list(part="id", mine=True).execute()["items"][0]["id"]


def video_retention(yta, ch_id: str, video_id: str) -> list[tuple[float, float]]:
    """Bir video için (ratio, audienceWatchRatio) listesi döner."""
    try:
        r = yta.reports().query(
            ids=f"channel=={ch_id}",
            startDate="2026-01-01",
            endDate=datetime.now(timezone.utc).date().isoformat(),
            metrics="audienceWatchRatio,relativeRetentionPerformance",
            dimensions="elapsedVideoTimeRatio",
            filters=f"video=={video_id};audienceType==ORGANIC",
        ).execute()
        return [(row[0], row[1]) for row in r.get("rows", [])]
    except Exception as h:
        print(f"  retention {video_id[:8]}: {h}"); return []


def drop_noktalari(curve: list[tuple[float, float]]) -> list[dict]:
    """En büyük 3 drop noktasını bul (consecutive watchratio diff)."""
    if len(curve) < 2: return []
    drops = []
    for i in range(1, len(curve)):
        delta = curve[i-1][1] - curve[i][1]
        drops.append({"ratio_baslangic": round(curve[i-1][0], 2),
                      "ratio_son": round(curve[i][0], 2),
                      "watch_baslangic": round(curve[i-1][1], 3),
                      "watch_son": round(curve[i][1], 3),
                      "drop": round(delta, 3),
                      "saniye_yaklasik": round(curve[i][0] * SHORT_DURATION_SN, 1)})
    drops.sort(key=lambda d: -d["drop"])
    return drops[:3]


def main() -> int:
    yt, yta = istemciler()
    if yt is None or yta is None:
        print("[retention] Analytics token yok — atlanır"); return 0

    yj = json.loads((PANEL_KOK / "yuklemeler.json").read_text(encoding="utf-8"))
    # Sadece public + en yeni 20 → quota'yı koru
    yj.sort(key=lambda v: v.get("zaman", ""), reverse=True)
    aday_ids = [v["video_id"] for v in yj if v.get("gizlilik", "public") == "public"][:20]

    ch_id = kanal_id(yt)
    print(f"[retention] {len(aday_ids)} video taranıyor...")

    rapor = {
        "uretim": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "video_analizi": {},
        "ortalama_drop_noktalari": {},
    }

    tum_drop_saniyeler = []
    for vid in aday_ids:
        curve = video_retention(yta, ch_id, vid)
        if not curve: continue
        drops = drop_noktalari(curve)
        rapor["video_analizi"][vid] = {
            "veri_nokta": len(curve),
            "ilk_5sn_watch": round(curve[min(4, len(curve)-1)][1], 3) if curve else 0,
            "son_5sn_watch": round(curve[max(0, len(curve)-5)][1], 3) if curve else 0,
            "top_3_drop": drops,
        }
        for d in drops:
            tum_drop_saniyeler.append(d["saniye_yaklasik"])

    # Pattern: en sık drop saniyesi
    if tum_drop_saniyeler:
        from collections import Counter
        # 2'şer saniye aralıklara bucketle
        bucket = Counter(int(s // 2) * 2 for s in tum_drop_saniyeler)
        rapor["ortalama_drop_noktalari"] = {
            "en_sik_kayb_saniyeleri": bucket.most_common(5),
            "toplam_video": len(rapor["video_analizi"]),
        }
        print(f"\n  En sık drop noktası (sn): {bucket.most_common(3)}")

    # Seslendirici prompt'una geri feedback metni
    # 19 Ara: veri yoksa BOŞ (eski sürüm "no data yet" derken bile "number, comparison,
    # surprise" ekletiyordu — uydurma sayıya iten, veriye dayanmayan tavsiye).
    en_sik = rapor["ortalama_drop_noktalari"].get("en_sik_kayb_saniyeleri", []) if tum_drop_saniyeler else []
    rapor["veri_var"] = bool(en_sik)
    rapor["seslendirici_feedback"] = geri_bildirim_metni(en_sik)

    CIKTI.write_text(json.dumps(rapor, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[retention] Yazıldı: {CIKTI}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
