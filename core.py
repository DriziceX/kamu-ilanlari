# core.py — KPSS İlan Agregatörü: config, db, normalizasyon, dedup, bildirim, pdf
import os, re, sqlite3, hashlib, logging, time, random
from dataclasses import dataclass, field
from datetime import date, datetime
from difflib import SequenceMatcher
import requests

log = logging.getLogger("ilan.core")

# ---------------- CONFIG ----------------
DB_PATH = os.getenv("DB_PATH", "ilanlar.db")
NTFY_TOPIC = os.getenv("NTFY_TOPIC", "").strip()
SCAN_TOKEN = os.getenv("SCAN_TOKEN", "").strip()
SCRAPE_INTERVAL_MIN = int(os.getenv("SCRAPE_INTERVAL_MIN", "30"))
DEDUP_THRESHOLD = float(os.getenv("DEDUP_THRESHOLD", "0.85"))
UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/126.0 Mobile Safari/537.36"}

class SourceDisabledError(Exception):
    pass

# ---------------- NORMALİZASYON ----------------
AYLAR = {"ocak":1,"şubat":2,"mart":3,"nisan":4,"mayıs":5,"haziran":6,"temmuz":7,
         "ağustos":8,"eylül":9,"ekim":10,"kasım":11,"aralık":12}
ILLER = ("Adana Adıyaman Afyonkarahisar Ağrı Aksaray Amasya Ankara Antalya Ardahan Artvin "
         "Aydın Balıkesir Bartın Batman Bayburt Bilecik Bingöl Bitlis Bolu Burdur Bursa "
         "Çanakkale Çankırı Çorum Denizli Diyarbakır Düzce Edirne Elazığ Erzincan Erzurum "
         "Eskişehir Gaziantep Giresun Gümüşhane Hakkari Hatay Iğdır Isparta İstanbul İzmir "
         "Kahramanmaraş Karabük Karaman Kars Kastamonu Kayseri Kilis Kırıkkale Kırklareli "
         "Kırşehir Kocaeli Konya Kütahya Malatya Manisa Mardin Mersin Muğla Muş Nevşehir "
         "Niğde Ordu Osmaniye Rize Sakarya Samsun Siirt Sinop Sivas Şanlıurfa Şırnak Tekirdağ "
         "Tokat Trabzon Tunceli Uşak Van Yalova Yozgat Zonguldak").split()
IL_ALT = {"içel":"Mersin","afyon":"Afyonkarahisar","hakkâri":"Hakkari",
          "k.maraş":"Kahramanmaraş","kahraman maraş":"Kahramanmaraş","ş.urfa":"Şanlıurfa"}
TR_ASCII = {"ç":"c","Ç":"c","ğ":"g","Ğ":"g","ı":"i","İ":"i","ö":"o","Ö":"o",
            "ş":"s","Ş":"s","ü":"u","Ü":"u"}

def tr_lower(s):
    return (s or "").replace("İ","i").replace("I","ı").replace("Ş","ş").replace("Ğ","ğ") \
           .replace("Ü","ü").replace("Ö","ö").replace("Ç","ç").lower()

def tr_ascii(s):
    return "".join(TR_ASCII.get(ch, ch) for ch in (s or ""))

def normalize_sehir(raw):
    t = tr_lower(raw)
    if not t.strip():
        return "Belirtilmemiş"
    if "geneli" in t or "tüm türkiye" in t or "81 il" in t:
        return "Türkiye Geneli"
    found = []
    for alt, gercek in IL_ALT.items():
        if alt in t and gercek not in found:
            found.append(gercek)
    for il in ILLER:
        if tr_lower(il) in t and il not in found:
            found.append(il)
    return ", ".join(found) if found else "Belirtilmemiş"

def parse_turkish_date(s):
    if not s:
        return None
    m = re.search(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", s)
    if m:
        d, mo, y = (int(x) for x in m.groups())
        try: return date(y, mo, d)
        except ValueError: return None
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        y, mo, d = (int(x) for x in m.groups())
        try: return date(y, mo, d)
        except ValueError: return None
    m = re.search(r"(\d{1,2})\s+([A-Za-zÇĞİÖŞÜçğıöşü]+)\s+(\d{4})", s)
    if m:
        mo = AYLAR.get(tr_lower(m.group(2)).rstrip("."))
        if mo:
            try: return date(int(m.group(3)), mo, int(m.group(1)))
            except ValueError: return None
    return None

def find_dates(s):
    pats = [r"\d{1,2}[./]\d{1,2}[./]\d{4}", r"\d{4}-\d{2}-\d{2}",
            r"\d{1,2}\s+[A-Za-zÇĞİÖŞÜçğıöşü]+\s+\d{4}"]
    out = []
    for p in pats:
        for m in re.finditer(p, s or ""):
            d = parse_turkish_date(m.group(0))
            if d:
                out.append((m.start(), d))
    out.sort()
    return [d for _, d in out]

def extract_date_range(s):
    ds = find_dates(s)
    if not ds:
        return None, None
    if len(ds) == 1:
        return None, ds[0]
    return ds[0], ds[-1]

KPSS_YOK = re.compile(r"(kpss\s*(?:puan)?\s*şartı?\s*(?:aranmamaktadır|yoktur|istenmemektedir)|kpss\s*şartsız)", re.I)

def extract_kpss_info(text):
    t = text or ""
    if KPSS_YOK.search(t):
        return {"puan_turu": "Yok", "taban": None}
    m = re.search(r"\bP\s?(\d{1,3})\b", t)
    m2 = re.search(r"(\d{2,3})\s*(?:ve\s+üzeri|üstü|ve\s+yukarı)?\s*puan", t) \
         or re.search(r"puan[ı]?\s*(\d{2,3})", t)
    return {"puan_turu": f"P{m.group(1)}" if m else None,
            "taban": float(m2.group(1)) if m2 else None}

def extract_section_items(text, *heads):
    lines, grab = [], False
    for ln in (text or "").splitlines():
        s = ln.strip()
        u = tr_lower(s)
        if any(tr_lower(h) in u for h in heads):
            grab = True
            continue
        if grab:
            if not s:
                continue
            if s.isupper() and len(s) > 6:
                break
            if 8 <= len(s) <= 160:
                lines.append(s)
            if len(lines) >= 15:
                break
    return lines

def build_hash(kurum, baslik, alim_turu, bitis, toplam, basvuru_url):
    parts = [tr_lower(kurum), tr_lower(baslik), tr_lower(alim_turu),
             str(bitis), str(toplam), tr_lower(str(basvuru_url))]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()

# ---------------- MODEL ----------------
@dataclass
class KamuIlan:
    kaynak: str
    kaynak_url: str
    baslik: str
    kurum: str
    alim_turu: str
    sehir: str
    basvuru_url: str
    kontenjan_tablosu: list = field(default_factory=list)
    kpss_puan_turu: str | None = None
    kpss_taban: float | None = None
    basvuru_baslangic: date | None = None
    basvuru_bitis: date | None = None
    resmi_ilan_url: str | None = None
    ozel_sartlar: list = field(default_factory=list)
    belgeler: list = field(default_factory=list)
    tam_metin: str = ""
    id: str | None = None
    hash: str | None = None

    @property
    def toplam_kontenjan(self):
        return sum(int(k.get("adet", 0) or 0) for k in self.kontenjan_tablosu)

    def finalize(self):
        self.hash = build_hash(self.kurum, self.baslik, self.alim_turu,
                               self.basvuru_bitis, self.toplam_kontenjan, self.basvuru_url)
        return self

def normalize_raw(kaynak, d):
    metin = d.get("tam_metin") or ""
    kp = d.get("kpss") or extract_kpss_info(metin + " " + (d.get("baslik") or ""))
    b0, b1 = d.get("basvuru_baslangic"), d.get("basvuru_bitis")
    if not b1:
        b0, b1 = extract_date_range(d.get("tarih_metni") or metin)
    kurum = (d.get("kurum") or "").strip() or "Bilinmiyor"
    return KamuIlan(
        kaynak=kaynak, kaynak_url=d.get("kaynak_url", ""),
        baslik=(d.get("baslik") or "").strip() or "İlan",
        kurum=kurum, alim_turu=(d.get("alim_turu") or "Kamu Personeli").strip(),
        sehir=normalize_sehir((d.get("sehir") or "") + " " + kurum),
        basvuru_url=d.get("basvuru_url") or d.get("kaynak_url", ""),
        kontenjan_tablosu=d.get("kontenjan_tablosu") or [],
        kpss_puan_turu=kp["puan_turu"], kpss_taban=kp["taban"],
        basvuru_baslangic=b0, basvuru_bitis=b1,
        resmi_ilan_url=d.get("resmi_ilan_url"),
        ozel_sartlar=d.get("ozel_sartlar") or extract_section_items(metin, "ÖZEL ŞARTLAR", "ARANAN NİTELİKLER"),
        belgeler=d.get("belgeler") or extract_section_items(metin, "İSTENEN BELGELER", "İSTENİLEN BELGELER"),
        tam_metin=metin[:20000]).finalize()

# ---------------- DB ----------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS ilanlar (
  id TEXT PRIMARY KEY, kaynak TEXT, kaynak_url TEXT, baslik TEXT, kurum TEXT,
  alim_turu TEXT, sehir TEXT, kontenjan_json TEXT, puan_turu TEXT, taban REAL,
  basvuru_baslangic TEXT, basvuru_bitis TEXT, basvuru_url TEXT,
  resmi_ilan_url TEXT, sartlar_json TEXT, belgeler_json TEXT, tam_metin TEXT,
  hash TEXT UNIQUE, toplam_kontenjan INTEGER, ilk_gorulme TEXT, aktif INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS ilan_kaynaklari (
  ilan_id TEXT, kaynak TEXT, url TEXT, eklenme TEXT, UNIQUE(ilan_id, kaynak));
CREATE TABLE IF NOT EXISTS source_state (
  kaynak TEXT PRIMARY KEY, disabled_until TEXT, son_basarili TEXT,
  son_hata TEXT, hata_sayisi INTEGER DEFAULT 0);
CREATE VIRTUAL TABLE IF NOT EXISTS ilanlar_fts USING fts5(
  baslik, kurum, tam_metin, hash UNINDEXED);
"""

def connect(db_path=None):
    con = sqlite3.connect(db_path or DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con

def init_db(con):
    con.executescript(SCHEMA)
    con.commit()

def now_iso():
    return datetime.now().isoformat(timespec="seconds")

import json as _json

def insert_ilan(con, il):
    iid = il.hash[:16]
    con.execute("""INSERT INTO ilanlar(id,kaynak,kaynak_url,baslik,kurum,alim_turu,sehir,
        kontenjan_json,puan_turu,taban,basvuru_baslangic,basvuru_bitis,basvuru_url,
        resmi_ilan_url,sartlar_json,belgeler_json,tam_metin,hash,toplam_kontenjan,ilk_gorulme)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (iid, il.kaynak, il.kaynak_url, il.baslik, il.kurum, il.alim_turu, il.sehir,
         _json.dumps(il.kontenjan_tablosu, ensure_ascii=False), il.kpss_puan_turu, il.kpss_taban,
         str(il.basvuru_baslangic or ""), str(il.basvuru_bitis or ""), il.basvuru_url,
         il.resmi_ilan_url, _json.dumps(il.ozel_sartlar, ensure_ascii=False),
         _json.dumps(il.belgeler, ensure_ascii=False), il.tam_metin, il.hash,
         il.toplam_kontenjan, now_iso()))
    row = con.execute("SELECT rowid FROM ilanlar WHERE id=?", (iid,)).fetchone()
    con.execute("INSERT INTO ilanlar_fts(rowid,baslik,kurum,tam_metin,hash) VALUES(?,?,?,?,?)",
                (row["rowid"], il.baslik, il.kurum, il.tam_metin, il.hash))
    con.execute("INSERT OR IGNORE INTO ilan_kaynaklari(ilan_id,kaynak,url,eklenme) VALUES(?,?,?,?)",
                (iid, il.kaynak, il.kaynak_url, now_iso()))
    con.commit()
    il.id = iid
    return iid

def get_by_hash(con, h):
    return con.execute("SELECT * FROM ilanlar WHERE hash=?", (h,)).fetchone()

def url_known(con, url):
    r = con.execute("SELECT 1 FROM ilanlar WHERE kaynak_url=? LIMIT 1", (url,)).fetchone()
    if r:
        return True
    r = con.execute("SELECT 1 FROM ilan_kaynaklari WHERE url=? LIMIT 1", (url,)).fetchone()
    return bool(r)

def add_secondary_source(con, ilan_id, kaynak, url):
    con.execute("INSERT OR IGNORE INTO ilan_kaynaklari(ilan_id,kaynak,url,eklenme) VALUES(?,?,?,?)",
                (ilan_id, kaynak, url, now_iso()))
    con.commit()

def fill_missing(con, ilan_id, il):
    row = con.execute("SELECT * FROM ilanlar WHERE id=?", (ilan_id,)).fetchone()
    if not row:
        return
    up = {}
    if not row["resmi_ilan_url"] and il.resmi_ilan_url:
        up["resmi_ilan_url"] = il.resmi_ilan_url
    if not row["kontenjan_json"] or row["kontenjan_json"] in ("[]", ""):
        if il.kontenjan_tablosu:
            up["kontenjan_json"] = _json.dumps(il.kontenjan_tablosu, ensure_ascii=False)
            up["toplam_kontenjan"] = il.toplam_kontenjan
    if not row["sartlar_json"] or row["sartlar_json"] in ("[]", ""):
        if il.ozel_sartlar:
            up["sartlar_json"] = _json.dumps(il.ozel_sartlar, ensure_ascii=False)
    if not row["puan_turu"] and il.kpss_puan_turu:
        up["puan_turu"] = il.kpss_puan_turu
        up["taban"] = il.kpss_taban
    for k, v in up.items():
        con.execute(f"UPDATE ilanlar SET {k}=? WHERE id=?", (v, ilan_id))
    if up:
        con.commit()

def find_duplicate(con, il):
    cand = con.execute("SELECT id,kurum,baslik,basvuru_bitis FROM ilanlar WHERE aktif=1 AND toplam_kontenjan=?",
                       (il.toplam_kontenjan,)).fetchall()
    for r in cand:
        rb = r["basvuru_bitis"] or ""
        ib = str(il.basvuru_bitis or "")
        if rb and ib and rb != ib:
            continue
        if SequenceMatcher(None, tr_lower(r["kurum"]), tr_lower(il.kurum)).ratio() >= DEDUP_THRESHOLD \
           or SequenceMatcher(None, tr_lower(r["baslik"]), tr_lower(il.baslik)).ratio() >= 0.90:
            return r["id"]
    return None

def ingest(con, il):
    if get_by_hash(con, il.hash):
        return "dup"
    dup_id = find_duplicate(con, il)
    if dup_id:
        add_secondary_source(con, dup_id, il.kaynak, il.kaynak_url)
        fill_missing(con, dup_id, il)
        return "merged"
    insert_ilan(con, il)
    return "new"

def list_ilanlar(con, kaynak=None, sehir=None, tur=None, puan=None, q=None,
                 sadece_aktif=True, limit=50, offset=0):
    sql = "SELECT * FROM ilanlar WHERE 1=1"
    args = []
    if sadece_aktif:
        sql += " AND aktif=1"
    if kaynak:
        sql += " AND kaynak=?"; args.append(kaynak)
    if sehir:
        sql += " AND sehir LIKE ?"; args.append(f"%{sehir}%")
    if tur:
        sql += " AND alim_turu LIKE ?"; args.append(f"%{tur}%")
    if puan:
        sql += " AND puan_turu=?"; args.append(puan)
    if q:
        hashes = [r["hash"] for r in con.execute(
            "SELECT hash FROM ilanlar_fts WHERE ilanlar_fts MATCH ?",
            ('"' + q.replace('"', "") + '"',))]
        if not hashes:
            return []
        sql += f" AND hash IN ({','.join('?' * len(hashes))})"
        args += hashes
    sql += " ORDER BY (basvuru_bitis='' ) DESC, basvuru_bitis ASC, ilk_gorulme DESC LIMIT ? OFFSET ?"
    args += [limit, offset]
    return con.execute(sql, args).fetchall()

def expire_old(con):
    con.execute("UPDATE ilanlar SET aktif=0 WHERE basvuru_bitis!='' AND basvuru_bitis < ?",
                (str(date.today()),))
    con.commit()

# ---------------- SOURCE STATE ----------------
def ensure_state(con, kaynak):
    con.execute("INSERT OR IGNORE INTO source_state(kaynak) VALUES(?)", (kaynak,))
    con.commit()

def get_state(con, kaynak):
    return con.execute("SELECT * FROM source_state WHERE kaynak=?", (kaynak,)).fetchone()

def mark_disabled(con, kaynak, minutes=60):
    con.execute("UPDATE source_state SET disabled_until=?, hata_sayisi=hata_sayisi+1, son_hata=? WHERE kaynak=?",
                (datetime.now().timestamp() + minutes * 60, "403/devre dışı", kaynak))
    con.commit()

def mark_error(con, kaynak, err):
    con.execute("UPDATE source_state SET hata_sayisi=hata_sayisi+1, son_hata=? WHERE kaynak=?",
                (err[:300], kaynak))
    con.commit()

def mark_ok(con, kaynak):
    con.execute("UPDATE source_state SET son_basarili=?, son_hata=NULL, disabled_until=NULL WHERE kaynak=?",
                (now_iso(), kaynak))
    con.commit()

def is_disabled(con, kaynak):
    st = get_state(con, kaynak)
    if not st or not st["disabled_until"]:
        return False
    try:
        return float(st["disabled_until"]) > datetime.now().timestamp()
    except ValueError:
        return False

# ---------------- BİLDİRİM (ntfy) ----------------
def oncelik(bitis):
    if not bitis:
        return "3"
    k = (bitis - date.today()).days
    return "5" if k <= 1 else "4" if k <= 3 else "3" if k <= 7 else "2"

def send_ntfy(il, dry_run=False):
    if dry_run or not NTFY_TOPIC:
        log.warning("ntfy atlandı (topic yok veya dry_run)")
        return False
    puan = f"{il.kpss_puan_turu} / {int(il.kpss_taban)}" if il.kpss_puan_turu else "Belirtilmemiş"
    govde = (f"Kurum: {il.kurum}\nToplam Kontenjan: {il.toplam_kontenjan}\n"
             f"KPSS: {puan}\nŞehir: {il.sehir}\n"
             f"Son Başvuru: {il.basvuru_bitis or 'Belirtilmemiş'}")
    headers = {"Title": tr_ascii(il.baslik)[:180], "Tags": ":government:",
               "Priority": oncelik(il.basvuru_bitis), "Click": il.basvuru_url}
    try:
        r = requests.post(f"https://ntfy.sh/{NTFY_TOPIC}", data=govde.encode("utf-8"),
                          headers=headers, timeout=10)
        r.raise_for_status()
        return True
    except Exception as e:
        log.error("ntfy hatası: %s", e)
        return False

# ---------------- RESMÎ GAZETE PDF ----------------
def parse_resmigazete_text(text):
    m = re.search(r"(BAŞVURU\s+BİLGİLERİ|BAŞVURU\s+TARİHİ\s+VE\s+YERİ|BAŞVURU\s+ŞEKLİ)(.*?)"
                  r"(?=\n[A-ZÇĞİÖŞÜ\s]{4,}:|\n\d+\.\s+[A-ZÇĞİÖŞÜ]|$)", text or "",
                  re.I | re.S)
    blok = m.group(2) if m else (text or "")
    b0, b1 = extract_date_range(blok)
    am = re.search(r"(?:başvuru|müracaat)\s*(?:adresi|yeri)?\s*[:：]\s*([^\n]{10,140})", blok, re.I)
    return {"basvuru_baslangic": b0, "basvuru_bitis": b1,
            "basvuru_adresi": am.group(1).strip() if am else None,
            "ozel_sartlar": extract_section_items(text, "ÖZEL ŞARTLAR", "ARANAN NİTELİKLER"),
            "belgeler": extract_section_items(text, "İSTENEN BELGELER", "İSTENİLEN BELGELER")}

def fetch_resmigazete(pdf_url):
    import io, pdfplumber
    r = requests.get(pdf_url, timeout=40, headers=UA)
    r.raise_for_status()
    parcalar, tablolar = [], []
    with pdfplumber.open(io.BytesIO(r.content)) as pdf:
        for sayfa in pdf.pages:
            parcalar.append(sayfa.extract_text() or "")
            for t in (sayfa.extract_tables() or []):
                tablolar.append(t)
    return "\n".join(parcalar), tablolar

# ---------------- ORKESTRASYON ----------------
def run_cycle(con, adapters, notify=True):
    ozet = {"bulunan": 0, "yeni": 0, "birlesen": 0, "bildirilen": 0, "hatali": 0}
    for ad in adapters:
        ensure_state(con, ad.name)
        if is_disabled(con, ad.name):
            log.info("%s devre dışı, atlanıyor", ad.name)
            continue
        try:
            stubs = ad.list_new_ads()
            ozet["bulunan"] += len(stubs)
            for stub in stubs:
                if url_known(con, stub["url"]):
                    continue
                d = ad.get_detail(stub)
                il = normalize_raw(ad.name, d)
                res = ingest(con, il)
                if res == "new":
                    ozet["yeni"] += 1
                    if notify and send_ntfy(il):
                        ozet["bildirilen"] += 1
                elif res == "merged":
                    ozet["birlesen"] += 1
            mark_ok(con, ad.name)
        except SourceDisabledError:
            mark_disabled(con, ad.name, 60)
            ozet["hatali"] += 1
        except Exception as e:
            log.exception("%s hatası", ad.name)
            mark_error(con, ad.name, str(e))
            ozet["hatali"] += 1
    expire_old(con)
    log.info("cycle özeti: %s", ozet)
    return ozet
