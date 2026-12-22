# adapters.py — SBB + ilan.gov.tr odaklı (diğerleri ileride açılır)
import re, time, random, logging, requests
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from core import (UA, SourceDisabledError, tr_lower, extract_date_range,
                  extract_kpss_info)

log = logging.getLogger("ilan.adapters")

# Tam tarayıcı imzası: kamu WAF'larını aşmak için
BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
    "Accept-Encoding": "gzip, deflate",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}

BASVURU_DOMAINS = ["kariyerkapisi.gov.tr", "kariyerkapisi.cbiko.gov.tr",
                   "esube.iskur.gov.tr", "resmigazete.gov.tr", "osym.gov.tr",
                   "cbiko.gov.tr"]

KURUM_RE = re.compile(
    r"([A-ZÇĞİÖŞÜ][\wÇĞİÖŞÜçğıöşü\s,.()/-]{6,90}?(?:Bakanlığı|Başkanlığı|Belediyesi|"
    r"Belediye Başkanlığı|Üniversitesi|Rektörlüğü|Genel Müdürlüğü|Kurumu|Valiliği|"
    r"Kaymakamlığı|İl Müdürlüğü|İdaresi|Başkanlığı))")

def find_basvuru_link(soup, page_url):
    for a in soup.find_all("a", href=True):
        if any(d in a["href"] for d in BASVURU_DOMAINS):
            return urljoin(page_url, a["href"])
    for a in soup.find_all("a", href=True):
        t = tr_lower(a.get_text())
        if ("başvuru" in t or "tıklayın" in t or "müracaat" in t) and a["href"].startswith("http"):
            return urljoin(page_url, a["href"])
    return page_url

def kontenjan_from_text(text, kadro):
    m = re.search(r"(\d{1,4})\s*(?:kişi|adet|kadro|personel|işçi)", text or "")
    if not m:
        m = re.search(r"(?:Kontenjan|Alınacak|Açık İş|Kadro)\s*(?:Sayısı)?\s*[:：]?\s*(\d{1,4})", text or "")
    if m:
        return [{"kadro": kadro, "adet": int(m.group(1))}]
    return []

class BaseSourceAdapter:
    name = "base"
    base_url = ""
    delay_range = (2.0, 3.0)

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update(BROWSER_HEADERS)

    def _wait(self):
        time.sleep(random.uniform(*self.delay_range))

    def _get(self, url, **kw):
        self._wait()
        r = self.session.get(url, timeout=25, allow_redirects=True, **kw)
        if r.status_code == 403:
            raise SourceDisabledError(f"{self.name}: HTTP 403")
        r.raise_for_status()
        return r

    def list_new_ads(self):
        raise NotImplementedError

    def get_detail(self, stub):
        raise NotImplementedError

class GenericHtmlAdapter(BaseSourceAdapter):
    LIST_URL = ""
    LINK_HINT = r"(ilan|duyuru|personel|al[mı]m|kadro|isealim|detay|kod=)"

    def list_new_ads(self):
        r = self._get(self.LIST_URL)
        soup = BeautifulSoup(r.text, "html.parser")
        stubs, seen = [], set()
        for a in soup.find_all("a", href=True):
            txt = a.get_text(" ", strip=True)
            href = a["href"]
            if not (12 <= len(txt) <= 220):
                continue
            if not re.search(self.LINK_HINT, href + " " + tr_lower(txt)):
                continue
            url = urljoin(self.LIST_URL, href)
            if url in seen or url == self.LIST_URL:
                continue
            seen.add(url)
            stubs.append({"id": url, "baslik": txt, "url": url})
        return stubs[:30]

    def get_detail(self, stub):
        r = self._get(stub["url"])
        soup = BeautifulSoup(r.text, "html.parser")
        h = soup.find(["h1", "h2", "h3"])
        text = soup.get_text("\n")
        baslik = (h.get_text(strip=True) if h else stub["baslik"])
        km = KURUM_RE.search(baslik + " " + text[:3000])
        sm = re.search(r"(?:İl|Şehir|İli)\s*[:：]?\s*([^\n]{3,60})", text)
        return {"baslik": baslik,
                "kurum": km.group(1).strip() if km else "",
                "alim_turu": "Kamu Personeli",
                "sehir": sm.group(1).strip() if sm else "",
                "kaynak_url": stub["url"],
                "basvuru_url": find_basvuru_link(soup, stub["url"]),
                "resmi_ilan_url": stub["url"],
                "kontenjan_tablosu": kontenjan_from_text(text, baslik),
                "tam_metin": text}

class KamuIlansbbAdapter(GenericHtmlAdapter):
    # ANA KAYNAK: tüm kamu personel alımlarını derler (bakanlık+belediye+üniv+RG)
    name = "kamuilansbb"
    base_url = "https://kamuilan.sbb.gov.tr"
    LIST_URL = base_url + "/"

class IlanGovAdapter(GenericHtmlAdapter):
    name = "ilan_gov"
    base_url = "https://www.ilan.gov.tr"
    LIST_URL = base_url + "/ilan/kategori/44/kamu-personel-alim-ve-sinavlari"

class KariyerKapisiAdapter(GenericHtmlAdapter):
    # JS ile doluyor; BeautifulSoup göremez. İleride API ile açılır.
    name = "kariyerkapisi"
    base_url = "https://kariyerkapisi.gov.tr"
    LIST_URL = base_url + "/isealim"
    def list_new_ads(self):
        return []
    def get_detail(self, stub):
        return {}

class IskurAdapter(BaseSourceAdapter):
    # Detay 503 (rate limit). İleride JSON API ile açılır.
    name = "iskur"
    base_url = "https://esube.iskur.gov.tr"
    delay_range = (5.0, 10.0)
    LIST_URL = base_url + "/istihdam/AcikisilanAra.aspx"
    def list_new_ads(self):
        return []
    def get_detail(self, stub):
        return {}

class ResmiGazeteAdapter(BaseSourceAdapter):
    # RG ilanları SBB'de zaten derleniyor. Ayrı PDF bölümü ileride.
    name = "resmigazete"
    base_url = "https://www.resmigazete.gov.tr"
    LIST_URL = base_url + "/"
    def list_new_ads(self):
        return []
    def get_detail(self, stub):
        return {}

class YerelYonetimlerAdapter(BaseSourceAdapter):
    # Yabancı IP engeli; belediye ilanları SBB'de zaten var.
    name = "yerelyonetimler"
    base_url = "https://yerelyonetimler.csb.gov.tr"
    LIST_URL = base_url + "/duyurular"
    def list_new_ads(self):
        return []
    def get_detail(self, stub):
        return {}

ALL_ADAPTERS = [KamuIlansbbAdapter, IlanGovAdapter, KariyerKapisiAdapter,
                IskurAdapter, ResmiGazeteAdapter, YerelYonetimlerAdapter]
