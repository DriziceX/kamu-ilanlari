# adapters.py — gerçek tarayıcı (Playwright); bot/JS/WAF artık engel değil
import re, time, random, logging
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright
from core import (UA, SourceDisabledError, tr_lower, extract_date_range,
                  extract_kpss_info)

log = logging.getLogger("ilan.adapters")

BASVURU_DOMAINS = ["kariyerkapisi.gov.tr", "kariyerkapisi.cbiko.gov.tr",
                   "esube.iskur.gov.tr", "resmigazete.gov.tr", "osym.gov.tr",
                   "cbiko.gov.tr"]

KURUM_RE = re.compile(
    r"([A-ZÇĞİÖŞÜ][\wÇĞİÖŞÜçğıöşü\s,.()/-]{6,90}?(?:Bakanlığı|Başkanlığı|Belediyesi|"
    r"Belediye Başkanlığı|Üniversitesi|Rektörlüğü|Genel Müdürlüğü|Kurumu|Valiliği|"
    r"Kaymakamlığı|İl Müdürlüğü|İdaresi))")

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
    m = re.search(r"(\d{1,4})\s*(?:kişi|adet|kadro|personel|işçi|isci)", text or "")
    if not m:
        m = re.search(r"(?:Kontenjan|Alınacak|Açık İş|Kadro)\s*(?:Sayısı)?\s*[:：]?\s*(\d{1,4})", text or "")
    if m:
        return [{"kadro": kadro, "adet": int(m.group(1))}]
    return []

def browser_html(url):
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True,
                              args=["--no-sandbox", "--disable-dev-shm-usage"])
        ctx = b.new_context(
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"),
            locale="tr-TR", viewport={"width": 1280, "height": 900})
        pg = ctx.new_page()
        try:
            pg.goto(url, timeout=45000, wait_until="domcontentloaded")
            pg.wait_for_timeout(2500)
            return pg.content()
        finally:
            b.close()

class BaseSourceAdapter:
    name = "base"
    base_url = ""
    delay_range = (2.0, 3.0)

    def _wait(self):
        time.sleep(random.uniform(*self.delay_range))

    def _get_html(self, url):
        self._wait()
        try:
            return browser_html(url)
        except Exception as e:
            msg = str(e)
            if "403" in msg or "Forbidden" in msg:
                raise SourceDisabledError(f"{self.name}: 403")
            raise

    def list_new_ads(self):
        raise NotImplementedError
    def get_detail(self, stub):
        raise NotImplementedError

class GenericHtmlAdapter(BaseSourceAdapter):
    LIST_URL = ""
    LINK_HINT = r"(ilan|detay|kod=|/ilan/|ilansayfa|personel|al[mı]m|kadro)"

    def list_new_ads(self):
        html = self._get_html(self.LIST_URL)
        soup = BeautifulSoup(html, "html.parser")
        stubs, seen = [], set()
        for a in soup.find_all("a", href=True):
            txt = a.get_text(" ", strip=True)
            href = a["href"]
            if not (10 <= len(txt) <= 240):
                continue
            if not re.search(self.LINK_HINT, href + " " + tr_lower(txt)):
                continue
            url = urljoin(self.LIST_URL, href)
            if url in seen or url.rstrip("/") == self.LIST_URL.rstrip("/"):
                continue
            seen.add(url)
            stubs.append({"id": url, "baslik": txt, "url": url})
        return stubs[:25]

    def get_detail(self, stub):
        html = self._get_html(stub["url"])
        soup = BeautifulSoup(html, "html.parser")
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
    name = "kamuilansbb"
    base_url = "https://kamuilan.sbb.gov.tr"
    LIST_URL = base_url + "/"
    LINK_HINT = r"(ilandetay|ilandetay|kod=)"

class IlanGovAdapter(GenericHtmlAdapter):
    name = "ilan_gov"
    base_url = "https://www.ilan.gov.tr"
    LIST_URL = base_url + "/ilan/kategori/44/kamu-personel-alim-ve-sinavlari"
    LINK_HINT = r"(/ilan/|ilansayfa|detay|kod=|db/)"

class KariyerKapisiAdapter(GenericHtmlAdapter):
    name = "kariyerkapisi"
    base_url = "https://kariyerkapisi.gov.tr"
    LIST_URL = base_url + "/isealim"
    LINK_HINT = r"(/ilan|detay|basvuru|kod=)"

class IskurAdapter(BaseSourceAdapter):
    name = "iskur"
    base_url = "https://esube.iskur.gov.tr"
    delay_range = (5.0, 10.0)
    LIST_URL = base_url + "/istihdam/AcikisilanAra.aspx"
    def list_new_ads(self): return []
    def get_detail(self, stub): return {}

class ResmiGazeteAdapter(BaseSourceAdapter):
    name = "resmigazete"
    base_url = "https://www.resmigazete.gov.tr"
    LIST_URL = base_url + "/"
    def list_new_ads(self): return []
    def get_detail(self, stub): return {}

class YerelYonetimlerAdapter(BaseSourceAdapter):
    name = "yerelyonetimler"
    base_url = "https://yerelyonetimler.csb.gov.tr"
    LIST_URL = base_url + "/duyurular"
    def list_new_ads(self): return []
    def get_detail(self, stub): return {}

ALL_ADAPTERS = [KamuIlansbbAdapter, IlanGovAdapter, KariyerKapisiAdapter,
                IskurAdapter, ResmiGazeteAdapter, YerelYonetimlerAdapter]
