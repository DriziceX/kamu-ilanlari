# adapters.py — r.jina.ai okuma köprüsü (JS + bot koruması aşar, hafif)
import re, time, random, logging, requests
from urllib.parse import urljoin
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

MD_LINK = re.compile(r"\[([^\]]*)\]\(([^)]+)\)")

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
        self._wait()
        try:
            r = requests.get(JINA + url, timeout=45,
                             headers={"User-Agent": UA["User-Agent"],
                                      "Accept": "text/plain"})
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
    LINK_HINT = r"(ilan|detay|kod=|/ilan/|ilansayfa|personel|al[mı]m|kadro|isealim|basvuru)"

    def list_new_ads(self):
        md = self._get_md(self.LIST_URL)
        if not md:
            return []
        stubs, seen = [], set()
        for txt, href in MD_LINK.findall(md):
            txt = txt.strip()
            if not (8 <= len(txt) <= 240):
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
        md = self._get_md(stub["url"])
        text = md or ""
        baslik = stub["baslik"]
        for ln in text.splitlines():
            s = ln.strip()
            if s.startswith("# "):
                baslik = s[2:].strip() or baslik
                break
        km = KURUM_RE.search(baslik + " " + text[:3000])
        sm = re.search(r"(?:İl|Şehir|İli)\s*[:：]?\s*([^\n]{3,60})", text)
        basvuru = stub["url"]
        for t2, h2 in MD_LINK.findall(text):
            if any(d in h2 for d in BASVURU_DOMAINS):
                basvuru = urljoin(stub["url"], h2)
                break
        return {"baslik": baslik,
                "kurum": km.group(1).strip() if km else "",
                "alim_turu": "Kamu Personeli",
                "sehir": sm.group(1).strip() if sm else "",
                "kaynak_url": stub["url"],
                "basvuru_url": basvuru,
                "resmi_ilan_url": stub["url"],
                "kontenjan_tablosu": kontenjan_from_text(text, baslik),
                "tam_metin": text[:20000]}

class KamuIlansbbAdapter(GenericHtmlAdapter):
    name = "kamuilansbb"
    base_url = "https://kamuilan.sbb.gov.tr"
    LIST_URL = base_url + "/"
    LINK_HINT = r"(ilandetay|kod=)"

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
