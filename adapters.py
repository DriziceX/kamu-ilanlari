# adapters.py — jina HTML modu (render edilmiş DOM; linkler korunur)
import re, time, random, logging, requests
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from core import (UA, SourceDisabledError, tr_lower, extract_date_range,
                  extract_kpss_info)

log = logging.getLogger("ilan.adapters")

JINA = "https://r.jina.ai/"
BASVURU_DOMAINS = ["kariyerkapisi.gov.tr", "kariyerkapisi.cbiko.gov.tr",
                   "esube.iskur.gov.tr", "resmigazete.gov.tr", "osym.gov.tr",
                   "cbiko.gov.tr"]

KURUM_RE = re.compile(
    r"([A-ZÇĞİÖŞÜ][\wÇĞİÖŞÜçğıöşü\s,.()/-]{6,90}?(?:Bakanlığı|Başkanlığı|Belediyesi|"
    r"Belediye Başkanlığı|Üniversitesi|Rektörlüğü|Genel Müdürlüğü|Kurumu|Valiliği|"
    r"Kaymakamlığı|İl Müdürlüğü|İdaresi))")

def kontenjan_from_text(text, kadro):
    m = re.search(r"(\d{1,4})\s*(?:kişi|adet|kadro|personel|işçi|isci)", text or "")
    if not m:
        m = re.search(r"(?:Kontenjan|Alınacak|Açık İş|Kadro)\s*(?:Sayısı)?\s*[:：]?\s*(\d{1,4})", text or "")
    if m:
        return [{"kadro": kadro, "adet": int(m.group(1))}]
    return []

class BaseSourceAdapter:
    name = "base"
    base_url = ""
    delay_range = (2.0, 3.0)

    def _wait(self):
        time.sleep(random.uniform(*self.delay_range))

    def _get_md(self, url):
        # jina'ya RENDER EDİLMİŞ HTML istiyoruz (X-Return-Format: html)
        self._wait()
        try:
            r = requests.get(JINA + url, timeout=45,
                             headers={"User-Agent": UA["User-Agent"],
                                      "X-Return-Format": "html",
                                      "Accept": "text/html"})
            if r.status_code == 429:
                log.warning("%s: jina hız sınırı, bu tur atlanıyor", self.name)
                return ""
            r.raise_for_status()
            return r.text or ""
        except Exception as e:
            log.warning("%s: jina hatası %s", self.name, str(e)[:120])
            return ""

    def list_new_ads(self):
        raise NotImplementedError
    def get_detail(self, stub):
        raise NotImplementedError

class GenericHtmlAdapter(BaseSourceAdapter):
    LIST_URL = ""
    LINK_HINT = r"(/ilan/|ilansayfa|detay|kod=|db/|/ilan\b)"

    def list_new_ads(self):
        html = self._get_md(self.LIST_URL)
        if not html:
            return []
        soup = BeautifulSoup(html, "html.parser")
        stubs, seen = [], set()
        for a in soup.find_all("a", href=True):
            href = a["href"]
            txt = a.get_text(" ", strip=True)
            if not re.search(self.LINK_HINT, href):
                continue
            if not (8 <= len(txt) <= 240):
                continue
            url = urljoin(self.LIST_URL, href)
            if url in seen or url.rstrip("/") == self.LIST_URL.rstrip("/"):
                continue
            seen.add(url)
            stubs.append({"id": url, "baslik": txt, "url": url})
        return stubs[:15]

    def get_detail(self, stub):
        html = self._get_md(stub["url"])
        if not html:
            return {"baslik": stub["baslik"], "kurum": "", "alim_turu": "Kamu Personeli",
                    "sehir": "", "kaynak_url": stub["url"], "basvuru_url": stub["url"],
                    "resmi_ilan_url": stub["url"], "kontenjan_tablosu": [], "tam_metin": ""}
        soup = BeautifulSoup(html, "html.parser")
        h = soup.find(["h1", "h2", "h3"])
        text = soup.get_text("\n")
        baslik = (h.get_text(strip=True) if h else stub["baslik"])
        km = KURUM_RE.search(baslik + " " + text[:3000])
        sm = re.search(r"(?:İl|Şehir|İli)\s*[:：]?\s*([^\n]{3,60})", text)
        basvuru = stub["url"]
        for a in soup.find_all("a", href=True):
            if any(d in a["href"] for d in BASVURU_DOMAINS):
                basvuru = urljoin(stub["url"], a["href"]); break
        return {"baslik": baslik,
                "kurum": km.group(1).strip() if km else "",
                "alim_turu": "Kamu Personeli",
                "sehir": sm.group(1).strip() if sm else "",
                "kaynak_url": stub["url"],
                "basvuru_url": basvuru,
                "resmi_ilan_url": stub["url"],
                "kontenjan_tablosu": kontenjan_from_text(text, baslik),
                "tam_metin": text[:20000]}

class IlanGovAdapter(GenericHtmlAdapter):
    name = "ilan_gov"
    base_url = "https://www.ilan.gov.tr"
    LIST_URL = base_url + "/ilan/kategori/44/kamu-personel-alim-ve-sinavlari"

class KariyerKapisiAdapter(GenericHtmlAdapter):
    name = "kariyerkapisi"
    base_url = "https://kariyerkapisi.gov.tr"
    LIST_URL = base_url + "/isealim"
    LINK_HINT = r"(/ilan|detay|basvuru|kod=)"

# SBB bölge engeli koydu (debug'da kanıtlandı) -> devre dışı.
# Yerel Yönetimler yabancı IP'ye kapalı, İŞKUR/RG ilanları zaten ilan.gov.tr'de derleniyor.
class OffAdapter(BaseSourceAdapter):
    def __init__(self, name, base_url=""):
        super().__init__()
        self.name = name; self.base_url = base_url
    def list_new_ads(self): return []
    def get_detail(self, stub): return {}

ALL_ADAPTERS = [IlanGovAdapter, KariyerKapisiAdapter,
                OffAdapter("kamuilansbb"), OffAdapter("iskur"),
                OffAdapter("resmigazete"), OffAdapter("yerelyonetimler")]
