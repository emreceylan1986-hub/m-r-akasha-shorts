#!/usr/bin/env bash
# State commit v2 — atomic + rebase-first + JSON-aware merge fallback.
# 1) Runner verisini /tmp'ye yedekle.
# 2) git fetch + rebase (local commit varsa korur).
# 3) JSON merge — runner + remote union (her run birleşik state).
# 4) Push 5 kez dene. Her push fail'inde fetch+reset+merge+retry.
#
# 19 Ara (denetim): v3 —
#  (a) TÜM durum dosyaları TEK commit'te: eskiden 7 dosya burada, 6 "ek" dosya
#      main.yml'deki ayrı "state-ek" adımında commit ediliyordu (iki commit, iki push
#      yarışı). Ek dosyalar (klip/müzik hafızası, senaryo durumu, öğrenme dosyaları,
#      hook ret sayacı) artık burada.
#  (b) `git add` dosya dosya ve yalnız VAR OLAN dosyaya: tek eksik dosya eskiden
#      'pathspec did not match' ile TÜM add'i düşürüyordu → yuklemeler.json bile
#      commit edilmiyordu (denet_AK_ci test_state.sh T2).
#  (c) haber_gecmisi.json birleşimi yalnız 'islenen_url'i yazıyordu; dosyadaki diğer
#      alanlar (ör. 'ozneler') düşüyordu. Artık bütün anahtarlar korunur: liste
#      alanları birleşim, diğerleri koşucu sürümü.
#  (d) 5. reddin ardından yapılan merge+commit artık bir kez daha push edilir
#      (eskiden push edilmeden exit 1 — T3). Yeniden deneme mantığı aynı.

set -u

git config user.name  "M-R Otonom Bot"
git config user.email "actions@github.com"

# Commit edilen durum dosyaları (tek liste — yeni durum dosyası buraya eklenir).
DURUM_DOSYALARI=(
  yuklemeler.json haberler.json haber_gecmisi.json ypp_status.json kota_state.json
  manuel_konular.json comment_replies.json
  kullanilan_klipler.json muzik_gecmisi.json senaryo_durum.json
  viral_patterns.json retention_feedback.json hook_ret.json
)
EK_YEDEK="${STATE_YEDEK_DIZIN:-/tmp/_runner_ek}"
rm -rf "$EK_YEDEK"; mkdir -p "$EK_YEDEK"

cp -f yuklemeler.json     /tmp/_runner_yk.json 2>/dev/null || echo "[]" > /tmp/_runner_yk.json
cp -f haber_gecmisi.json  /tmp/_runner_hg.json 2>/dev/null || echo '{"islenen_url":[]}' > /tmp/_runner_hg.json
cp -f haberler.json       /tmp/_runner_h.json  2>/dev/null || true
cp -f ypp_status.json     /tmp/_runner_ypp.json  2>/dev/null || true
cp -f kota_state.json     /tmp/_runner_kota.json 2>/dev/null || true
cp -f manuel_konular.json /tmp/_runner_mk.json   2>/dev/null || true
cp -f comment_replies.json /tmp/_runner_cr.json 2>/dev/null || echo '{"replied": {}, "last_run": null}' > /tmp/_runner_cr.json
for f in kullanilan_klipler.json muzik_gecmisi.json senaryo_durum.json viral_patterns.json retention_feedback.json hook_ret.json; do
  if [ -f "$f" ]; then cp -f "$f" "$EK_YEDEK/$f"; fi
done
export EK_YEDEK

merge_jsonlar() {
  python3 << 'MERGE_PY'
import json, os
def read(p, default):
    try: return json.load(open(p))
    except Exception: return default

runner_yk = read("/tmp/_runner_yk.json", [])
uzak_yk = read("yuklemeler.json", [])
goren = set(); birlesik = []
for k in uzak_yk + runner_yk:
    vid = k.get("video_id")
    if vid and vid not in goren:
        goren.add(vid); birlesik.append(k)
open("yuklemeler.json","w").write(json.dumps(birlesik, ensure_ascii=False, indent=2))
print(f"  yuklemeler merge: runner {len(runner_yk)} + uzak {len(uzak_yk)} → {len(birlesik)}")

# 19 Ara (denetim): haber_gecmisi — TÜM anahtarlar korunur. Liste alanı → birleşim
# (uzak + koşucu, sıra korunur, tekrar yok); sözlük alanı → uzak.update(koşucu);
# diğer → koşucu sürümü. Eskiden yalnız {"islenen_url": ...} yazılıyordu.
runner_hg = read("/tmp/_runner_hg.json", {"islenen_url":[]})
uzak_hg = read("haber_gecmisi.json", {"islenen_url":[]})
if not isinstance(runner_hg, dict): runner_hg = {"islenen_url": []}
if not isinstance(uzak_hg, dict): uzak_hg = {"islenen_url": []}
hg = {}
for anahtar in list(uzak_hg.keys()) + [a for a in runner_hg.keys() if a not in uzak_hg]:
    u, r = uzak_hg.get(anahtar), runner_hg.get(anahtar)
    if isinstance(u, list) or isinstance(r, list):
        goren = set(); bl = []
        for x in (u if isinstance(u, list) else []) + (r if isinstance(r, list) else []):
            imza = x if isinstance(x, str) else json.dumps(x, sort_keys=True, ensure_ascii=False)
            if x and imza not in goren:
                goren.add(imza); bl.append(x)
        hg[anahtar] = bl
    elif isinstance(u, dict) and isinstance(r, dict):
        hg[anahtar] = {**u, **r}
    else:
        hg[anahtar] = r if anahtar in runner_hg else u
hg.setdefault("islenen_url", [])
open("haber_gecmisi.json","w").write(json.dumps(hg, ensure_ascii=False, indent=2))
print(f"  haber_gecmisi merge → {len(hg['islenen_url'])} URL, alanlar: {','.join(hg.keys())}")

if os.path.exists("/tmp/_runner_h.json"):
    import shutil
    shutil.copy("/tmp/_runner_h.json", "haberler.json")
    print("  haberler runner versiyonu kullanıldı")
for _tmp, _hedef in [("/tmp/_runner_ypp.json","ypp_status.json"),
                     ("/tmp/_runner_kota.json","kota_state.json"),
                     ("/tmp/_runner_mk.json","manuel_konular.json")]:
    if os.path.exists(_tmp):
        import shutil as _sh; _sh.copy(_tmp, _hedef); print(f"  {_hedef} runner versiyonu")

# 18 Tem FIX: comment_replies.json HİÇ commit edilmiyordu (13 gün donuk kalmıştı) ->
# her run taze checkout'ta "replied" boş/eski bulunuyor -> yorum botu AYNI yoruma
# tekrar tekrar cevap yazıyordu. Artık runner+remote "replied" dict UNION merge.
runner_cr = read("/tmp/_runner_cr.json", {"replied": {}, "last_run": None})
uzak_cr = read("comment_replies.json", {"replied": {}, "last_run": None})
birlesik_replied = dict(uzak_cr.get("replied", {}))
birlesik_replied.update(runner_cr.get("replied", {}))  # runner (en taze) kazanir
son_run = runner_cr.get("last_run") or uzak_cr.get("last_run")
open("comment_replies.json","w").write(json.dumps(
    {"replied": birlesik_replied, "last_run": son_run,
     "last_replied_count": runner_cr.get("last_replied_count", 0)},
    ensure_ascii=False, indent=2))
print(f"  comment_replies merge: runner {len(runner_cr.get('replied',{}))} + uzak {len(uzak_cr.get('replied',{}))} -> {len(birlesik_replied)}")

# 19 Ara (denetim): EK DURUM DOSYALARI (eskiden main.yml "state-ek" adımı; mantık aynen
# taşındı). Liste dosyaları kimliğe göre birleşir (aynı kimlikte koşucu kazanır), zamana
# göre sıralanır, son N tutulur; diğerleri koşucu sürümü (bozuk JSON commit edilmez).
Y = os.environ.get("EK_YEDEK", "/tmp/_runner_ek")
def yaz(yol, veri):
    with open(yol, "w", encoding="utf-8") as f:
        f.write(json.dumps(veri, ensure_ascii=False, indent=1) + "\n")
def birlestir(ad, liste_anahtari, kimlik, azami):
    kosucu = read(os.path.join(Y, ad), None)
    if kosucu is None:
        return
    uzak = read(ad, None)
    def liste(v):
        if isinstance(v, dict): v = v.get(liste_anahtari, [])
        return [k for k in (v or []) if isinstance(k, dict)]
    sozluk = {}
    for k in liste(uzak) + liste(kosucu):
        anahtar = kimlik(k)
        if anahtar:
            sozluk[anahtar] = k
    kayitlar = sorted(sozluk.values(), key=lambda k: str(k.get("t", "")))[-azami:]
    govde = dict(kosucu) if isinstance(kosucu, dict) else {}
    govde[liste_anahtari] = kayitlar
    yaz(ad, govde)
    print(f"  {ad}: uzak {len(liste(uzak))} + koşucu {len(liste(kosucu))} → {len(kayitlar)}")
for ad, anahtar, kimlik, azami in [
    ("kullanilan_klipler.json", "klipler", lambda k: str(k.get("id") or ""), 200),
    ("muzik_gecmisi.json", "parcalar", lambda k: str(k.get("id") or ""), 40),
    ("hook_ret.json", "retler", lambda k: f"{k.get('t','')}|{k.get('kaynak_dosya','')}".strip("|"), 60),
]:
    try:
        birlestir(ad, anahtar, kimlik, azami)
    except Exception as h:
        print(f"  {ad}: birleştirilemedi ({h}) — atlandı")
import shutil as _sh2
for ad in ("senaryo_durum.json", "viral_patterns.json", "retention_feedback.json"):
    kaynak = os.path.join(Y, ad)
    if os.path.exists(kaynak) and read(kaynak, None) is not None:
        _sh2.copy(kaynak, ad); print(f"  {ad}: koşucu sürümü")
MERGE_PY
}

# 19 Ara (denetim): yalnız var olan dosyalar, tek tek (bkz. başlık notu b).
durum_ekle() {
  local f
  for f in "${DURUM_DOSYALARI[@]}"; do
    if [ -f "$f" ]; then git add -- "$f" 2>/dev/null || echo "  (git add atlandı: $f)"; fi
  done
}

# Güncel main + TEMİZ başla — stash/rebase çakışması yok (JSON'lar /tmp'den union merge)
git fetch origin main 2>&1 | tail -1
git reset --hard origin/main 2>&1 | tail -1

# JSON merge — runner + remote union (v1'de bu sadece push reddinde yapılırdı,
# şimdi her zaman → orphan video kaybını kökten önler)
merge_jsonlar

durum_ekle
if git diff --cached --quiet; then
  echo "State değişmedi, commit yok."
  exit 0
fi

git commit -m "state: $(date -u +'%Y-%m-%dT%H:%MZ') run #${GITHUB_RUN_NUMBER:-?}" || true

# 5 yeniden deneme (eskisi gibi) + 5. merge'ün ardından son bir push (19 Ara, not d).
for deneme in 1 2 3 4 5 6; do
  if git push 2>&1; then
    echo "✓ State push OK (deneme $deneme)"
    exit 0
  fi
  if [ "$deneme" = "6" ]; then break; fi

  echo "Push reddedildi (deneme $deneme/6) — fetch + JSON merge + retry..."
  git rebase --abort 2>/dev/null || true
  git merge --abort 2>/dev/null || true
  git fetch origin main 2>&1 | tail -1
  git reset --hard origin/main 2>&1 | tail -1
  merge_jsonlar
  durum_ekle
  if git diff --cached --quiet; then
    echo "Merge sonrası değişiklik yok, push'a gerek yok."
    exit 0
  fi
  git commit -m "state: $(date -u +'%Y-%m-%dT%H:%MZ') run #${GITHUB_RUN_NUMBER:-?} [json-merged]" || true
  sleep 2
done

echo "✗ State push 6 denemede başarısız — bir sonraki run telafi eder."
exit 1
