# adapters.py — 6 resmî kaynak adaptörü
# CANLI AYAR NOTU: LIST_URL sabitleri ve selector'lar tahminidir;
# Render'da scrape_once çıktısına göre tek satırda düzeltilir.
import re, time, random, logging, requests
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from core import (UA, SourceDisabledError, tr_lower, extract_date_range,
                  extract_kpss_info)

log = logging.getLogger("ilan.adapters")

BASVURU_DOMAINS = ["kariyerkapisi.cbiko.gov.tr", "kariyerkapisi.gov.tr",
                   "esube.iskur.gov.tr", "resmigazete.gov.tr", "osym.gov.tr",
                   "cbiko.gov.tr"]

KURUM_RE = re.compile(
    r"([A-ZÇĞİÖŞÜ][\wÇĞİÖŞÜçğıöşü\s,.()/-]{6,90}?(?:Bakanlığı|Başkanlığı|Belediyesi|"
    r"Belediye Başkanlığı|Üniversitesi|Rektörlüğü|Genel Müdürlüğü|Kurumu|Valiliği|"
    r"Kaymakamlığı|İl Müdürlüğü))")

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
        self.session.headers.update(UA)

    def _wait(self):
        time.sleep(random.uniform(*self.delay_range))

    def _get(self, url, **kw):
        self._wait()
        r = self.session.get(url, timeout=25, **kw)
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
    LINK_HINT = r"(ilan|duyuru|personel|al[mı]m|kadro)"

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
        sm = re.search(r"(?:İl|Şehir)\s*[:：]\s*([^\n]{3,60})", text)
        return {"baslik": baslik,
                "kurum": km.group(1).strip() if km else "",
                "alim_turu": "Kamu Personeli",
                "sehir": sm.group(1).strip() if sm else "",
                "kaynak_url": stub["url"],
                "basvuru_url": find_basvuru_link(soup, stub["url"]),
                "resmi_ilan_url": stub["url"],
                "kontenjan_tablosu": kontenjan_from_text(text, baslik),
                "tam_metin": text}

class KariyerKapisiAdapter(GenericHtmlAdapter):
    name = "kariyerkapisi"
    base_url = "https://kariyerkapisi.cbiko.gov.tr"
    LIST_URL = base_url + "/ilanlar"   # CANLI AYAR

class IlanGovAdapter(GenericHtmlAdapter):
    name = "ilan_gov"
    base_url = "https://www.ilan.gov.tr"
    LIST_URL = base_url + "/ilanlar"   # CANLI AYAR

class KamuIlansbbAdapter(GenericHtmlAdapter):
    name = "kamuilansbb"
    base_url = "https://kamuilansbb.gov.tr"   # açılmazsa .gsb.gov.tr dene
    LIST_URL = base_url + "/ilanlar"   # CANLI AYAR

class YerelYonetimlerAdapter(GenericHtmlAdapter):
    name = "yerelyonetimler"
    base_url = "https://yerelyonetimler.csb.gov.tr"
    LIST_URL = base_url + "/duyurular"   # CANLI AYAR

class IskurAdapter(BaseSourceAdapter):
    name = "iskur"
    base_url = "https://esube.iskur.gov.tr"
    delay_range = (5.0, 10.0)
    LIST_URL = base_url + "/Istihdam/AcikIsIlanlari"

    def list_new_ads(self):
        r = self._get(self.LIST_URL)
        soup = BeautifulSoup(r.text, "html.parser")
        stubs, seen = [], set()
        for a in soup.find_all("a", href=True):
            txt = a.get_text(" ", strip=True)
            href = a["href"]
            if len(txt) > 8 and ("Detay" in href or "IsIlani" in href or "ilan" in tr_lower(href)):
                url = urljoin(self.base_url, href)
                if url not in seen:
                    seen.add(url)
                    stubs.append({"id": url, "baslik": txt, "url": url})
        return stubs[:30]

    def get_detail(self, stub):
        r = self._get(stub["url"])
        soup = BeautifulSoup(r.text, "html.parser")
        text = soup.get_text("\n")
        h = soup.find(["h1", "h2", "h3"])
        baslik = (h.get_text(strip=True) if h else stub["baslik"])
        km = re.search(r"(?:İşveren|Kurum)\s*[:：]?\s*([^\n]{3,80})", text)
        sm = re.search(r"(?:İl|Şehir|İl\/İlçe)\s*[:：]?\s*([^\n]{3,60})", text)
        return {"baslik": baslik,
                "kurum": km.group(1).strip() if km else "İŞKUR Kamu İlanı",
                "alim_turu": "Kamu İşçisi",
                "sehir": sm.group(1).strip() if sm else "",
                "kaynak_url": stub["url"],
                "basvuru_url": stub["url"],
                "resmi_ilan_url": stub["url"],
                "kontenjan_tablosu": kontenjan_from_text(text, baslik),
                "tam_metin": text}

class ResmiGazeteAdapter(BaseSourceAdapter):
    name = "resmigazete"
    base_url = "https://www.resmigazete.gov.tr"
    LIST_URL = base_url + "/ilanlar/rss.xml"   # CANLI AYAR
    KEYWORDS = ("personel", "alım", "alim", "memur", "işçi", "isci", "sözleşmeli", "ilan")

    def list_new_ads(self):
        import xml.etree.ElementTree as ET
        try:
            r = self._get(self.LIST_URL)
            root = ET.fromstring(r.content)
        except Exception:
            return []
        stubs = []
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            if link and any(k in tr_lower(title) for k in self.KEYWORDS):
                stubs.append({"id": link, "baslik": title, "url": link})
        return stubs[:20]

    def get_detail(self, stub):
        import core as _core
        r = self._get(stub["url"])
        soup = BeautifulSoup(r.text, "html.parser")
        pdf = None
        for a in soup.find_all("a", href=True):
            if a["href"].lower().endswith(".pdf"):
                pdf = urljoin(stub["url"], a["href"])
                break
        metin = ""
        if pdf:
            try:
                metin, _ = _core.fetch_resmigazete(pdf)
            except Exception as e:
                log.warning("pdf alınamadı: %s", e)
        if not metin:
            metin = soup.get_text("\n")
        pr = _core.parse_resmigazete_text(metin)
        kurum = re.split(r"[-–:|]", stub["baslik"])[0].strip() or "Resmî Gazete İlanı"
        return {"baslik": stub["baslik"], "kurum": kurum,
                "alim_turu": "Kamu Personeli", "sehir": "",
                "kaynak_url": stub["url"],
                "basvuru_url": pdf or stub["url"],
                "resmi_ilan_url": pdf or stub["url"],
                "basvuru_baslangic": pr["basvuru_baslangic"],
                "basvuru_bitis": pr["basvuru_bitis"],
                "ozel_sartlar": pr["ozel_sartlar"],
                "belgeler": pr["belgeler"],
                "kontenjan_tablosu": [],
                "tam_metin": metin}

ALL_ADAPTERS = [KariyerKapisiAdapter, IlanGovAdapter, KamuIlansbbAdapter,
                IskurAdapter, ResmiGazeteAdapter, YerelYonetimlerAdapter]
