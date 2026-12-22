# adapters.py — kisa, 2 kaynak (ilan.gov.tr + Kariyer Kapisi), jina HTML modu
import re, time, random, requests
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from core import UA, tr_lower

JINA = "https://r.jina.ai/"

def jina_html(url):
    time.sleep(random.uniform(2, 3))
    try:
        r = requests.get(JINA + url, timeout=45,
                         headers={"User-Agent": UA["User-Agent"],
                                  "X-Return-Format": "html"})
        if r.status_code == 429:
            return ""
        r.raise_for_status()
        return r.text or ""
    except Exception:
        return ""

class IlanGovAdapter:
    name = "ilan_gov"
    LIST = "https://www.ilan.gov.tr/ilan/kategori/44/kamu-personel-alim-ve-sinavlari"

    def list_new_ads(self):
        soup = BeautifulSoup(jina_html(self.LIST), "html.parser")
        out, seen = [], set()
        for a in soup.find_all("a", href=True):
            h, t = a["href"], a.get_text(" ", strip=True)
            if "/ilan/" not in h or not (8 <= len(t) <= 240):
                continue
            u = urljoin(self.LIST, h)
            if u in seen or u.rstrip("/") == self.LIST.rstrip("/"):
                continue
            seen.add(u)
            out.append({"id": u, "baslik": t, "url": u})
        return out[:15]

    def get_detail(self, stub):
        html = jina_html(stub["url"])
        soup = BeautifulSoup(html, "html.parser")
        hh = soup.find(["h1", "h2", "h3"])
        return {"baslik": (hh.get_text(strip=True) if hh else stub["baslik"]),
                "kurum": "", "alim_turu": "Kamu Personeli", "sehir": "",
                "kaynak_url": stub["url"], "basvuru_url": stub["url"],
                "resmi_ilan_url": stub["url"], "kontenjan_tablosu": [],
                "tam_metin": (soup.get_text("\n") if html else "")[:20000]}

class KariyerKapisiAdapter(IlanGovAdapter):
    name = "kariyerkapisi"
    LIST = "https://kariyerkapisi.gov.tr/isealim"

ALL_ADAPTERS = [IlanGovAdapter, KariyerKapisiAdapter]
