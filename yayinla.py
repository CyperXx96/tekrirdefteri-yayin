"""Tekrir Defteri - resmi Instagram API ile karusel yayinlayici (yalnizca standart kutuphane).

Modlar:
  kontrol  : anahtari ve hesap adini dogrular, HICBIR SEY yayinlamaz
  prova    : siradaki gonderiyi ve gorsel adreslerini dogrular, HICBIR SEY yayinlamaz
  yayinla  : yalnizca YAYIN_ACIK=evet ise ve gonderi "onay": true ise yayinlar

Ayni gonderi iki kez cikmasin diye yayin istegi gonderilmeden ONCE durum.json depoya itilir.
Sonuc belirsiz kalirsa gonderi bir daha otomatik denenmez; hesap elle kontrol edilir.
"""
import datetime as dt
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

KOK = os.path.dirname(os.path.abspath(__file__))
API = "https://graph.instagram.com"
HESAP = "tekrirdefteri"
GECIKME_SINIRI = dt.timedelta(hours=24)   # bundan eski gonderi kendiliginden yayinlanmaz


class Hata(Exception):
    pass


def oku(ad, bos):
    yol = os.path.join(KOK, ad)
    if not os.path.exists(yol):
        return bos
    with open(yol, encoding="utf-8") as f:
        return json.load(f)


def durum_yaz(durum, mesaj):
    with open(os.path.join(KOK, "durum.json"), "w", encoding="utf-8") as f:
        json.dump(durum, f, ensure_ascii=False, indent=1)
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    for komut in (["git", "add", "durum.json"], ["git", "commit", "-m", mesaj], ["git", "push"]):
        subprocess.run(komut, cwd=KOK, check=True)


def istek(yol, veri=None, **alanlar):
    """veri=None -> GET, aksi halde POST. Hata metnine anahtar asla yazilmaz."""
    anahtar = os.environ.get("IG_TOKEN", "").strip()
    if not anahtar:
        raise Hata("IG_TOKEN tanimli degil (GitHub > Settings > Secrets and variables > Actions).")
    govde = None
    adres = f"{API}/{yol}"
    if veri is None:
        if alanlar:
            adres += "?" + urllib.parse.urlencode(alanlar)
    else:
        govde = urllib.parse.urlencode(veri).encode()
    r = urllib.request.Request(adres, data=govde, headers={"Authorization": f"Bearer {anahtar}"})
    try:
        with urllib.request.urlopen(r, timeout=60) as y:
            return json.load(y)
    except urllib.error.HTTPError as e:
        try:
            h = json.load(e).get("error", {})
            ayrinti = f"{h.get('message')} (kod {h.get('code')}/{h.get('error_subcode')})"
        except Exception:
            ayrinti = "ayrinti okunamadi"
        raise Hata(f"API {e.code} /{yol}: {ayrinti}".replace(anahtar, "***")) from None
    except urllib.error.URLError as e:
        raise Hata(f"Baglanti hatasi /{yol}: {e.reason}".replace(anahtar, "***")) from None


def hesap_kimligi():
    ben = istek("me", fields="user_id,username")
    if ben.get("username", "").lower() != HESAP:
        raise Hata(f"Anahtar beklenen hesaba ait degil: {ben.get('username')!r} != {HESAP!r}")
    return ben["user_id"]


def gorsel_adresleri(g):
    kok = os.environ.get("PAGES_KOK", "").rstrip("/")
    if not kok.startswith("https://"):
        raise Hata("PAGES_KOK tanimli degil.")
    return [f"{kok}/g/{g['id']}/{i:02d}.jpg" for i in range(1, g["sayfa"] + 1)]


def dogrula(g):
    if not 2 <= g["sayfa"] <= 10:
        raise Hata(f"{g['id']}: karusel 2-10 sayfa olmali.")
    if len(g["aciklama"]) > 2200 or g["aciklama"].count("#") > 5:
        raise Hata(f"{g['id']}: aciklama 2200 karakter / 5 etiket sinirini asiyor.")
    for adres in gorsel_adresleri(g):
        try:
            with urllib.request.urlopen(urllib.request.Request(adres, method="HEAD"), timeout=30) as y:
                if y.headers.get_content_type() != "image/jpeg":
                    raise Hata(f"JPEG degil: {adres}")
        except urllib.error.URLError as e:
            raise Hata(f"Gorsel acilamadi: {adres} ({getattr(e, 'reason', e)})") from None


def hazir_bekle(kap):
    for _ in range(30):
        d = istek(kap, fields="status_code").get("status_code")
        if d == "FINISHED":
            return
        if d in ("ERROR", "EXPIRED"):
            raise Hata(f"Medya kabi hazirlanamadi: {d}")
        time.sleep(10)
    raise Hata("Medya kabi 5 dakikada hazir olmadi.")


def siradaki(kuyruk, durum, simdi):
    for g in sorted(kuyruk, key=lambda x: x["zaman"]):
        if g.get("onay") is not True or g["id"] in durum:
            continue
        z = dt.datetime.fromisoformat(g["zaman"])
        if z <= simdi <= z + GECIKME_SINIRI:
            return g
        if simdi > z + GECIKME_SINIRI:
            print(f"::warning::{g['id']} zamani 24 saatten fazla gecti; yeni tarih verilmeli.")
    return None


def yayinla(g, durum):
    kimlik = hesap_kimligi()
    dogrula(g)
    cocuklar = []
    for adres in gorsel_adresleri(g):
        kap = istek(f"{kimlik}/media", veri={"image_url": adres, "is_carousel_item": "true"})["id"]
        hazir_bekle(kap)
        cocuklar.append(kap)
    ana = istek(f"{kimlik}/media", veri={"media_type": "CAROUSEL", "children": ",".join(cocuklar),
                                         "caption": g["aciklama"]})["id"]
    hazir_bekle(ana)
    simdi = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    durum[g["id"]] = {"durum": "denendi", "zaman": simdi}
    durum_yaz(durum, f"yayin denemesi: {g['id']}")
    sonuc = istek(f"{kimlik}/media_publish", veri={"creation_id": ana})
    durum[g["id"]] = {"durum": "yayinlandi", "zaman": simdi, "medya": sonuc["id"]}
    durum_yaz(durum, f"yayinlandi: {g['id']}")
    print(f"Yayinlandi: {g['id']}")


def anahtar_yasi_uyar(bugun):
    t = os.environ.get("ANAHTAR_TARIHI", "").strip()
    if not t:
        print("::warning::ANAHTAR_TARIHI girilmemis; anahtar suresi takip edilemiyor.")
        return
    kalan = 60 - (bugun - dt.date.fromisoformat(t)).days
    if kalan <= 14:
        print(f"::warning::Erisim anahtarinin yaklasik {kalan} gunu kaldi; yenileyin.")


def main():
    mod = sys.argv[1] if len(sys.argv) > 1 else "prova"
    simdi = dt.datetime.now(dt.timezone.utc)
    anahtar_yasi_uyar(simdi.date())
    if mod == "kontrol":
        hesap_kimligi()
        print(f"Baglanti tamam: @{HESAP}. Hicbir sey yayinlanmadi.")
        return
    if mod not in ("prova", "yayinla"):
        raise Hata(f"Bilinmeyen mod: {mod}")
    if mod == "yayinla" and os.environ.get("YAYIN_ACIK") != "evet":
        print("Yayin kapali (YAYIN_ACIK != evet). Hicbir sey yayinlanmadi.")
        return
    kuyruk, durum = oku("kuyruk.json", []), oku("durum.json", {})
    belirsiz = [k for k, v in durum.items() if v["durum"] == "denendi"]
    if belirsiz:
        raise Hata(f"Sonucu belirsiz gonderi var: {belirsiz}. Instagram'dan kontrol edin (bkz. KILAVUZ.md).")
    g = siradaki(kuyruk, durum, simdi)
    if not g:
        print("Zamani gelmis, onayli gonderi yok.")
        return
    if mod == "prova":
        dogrula(g)
        print(f"Prova tamam: {g['id']} ({g['sayfa']} sayfa). Hicbir sey yayinlanmadi.")
        return
    yayinla(g, durum)


if __name__ == "__main__":
    try:
        main()
    except Hata as e:
        print(f"::error::{e}")
        sys.exit(1)
