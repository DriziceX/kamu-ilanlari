# main.py — Web arayüzü + zamanlayıcı + CLI + durum kartı + debug
import os, json, threading, logging, argparse, sqlite3
from datetime import date, datetime
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, Response
from jinja2 import Template
from apscheduler.schedulers.background import BackgroundScheduler

import core
import adapters as ad_mod

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("ilan.main")

con = sqlite3.connect(core.DB_PATH, timeout=30, check_same_thread=False)
con.row_factory = sqlite3.Row
con.execute("PRAGMA journal_mode=WAL")
core.init_db(con)
ADAPTERS = [cls() for cls in ad_mod.ALL_ADAPTERS]

_scan_lock = threading.Lock()
_SON_OZET = {}
_SON_TUR = ""

def do_cycle(notify=True):
    global _SON_OZET, _SON_TUR
    with _scan_lock:
        ozet = core.run_cycle(con, ADAPTERS, notify=notify)
        _SON_OZET = ozet
        _SON_TUR = datetime.now().strftime("%H:%M")
        return ozet

@asynccontextmanager
async def lifespan(app):
    sched = BackgroundScheduler(daemon=True)
    sched.add_job(do_cycle, "interval", minutes=core.SCRAPE_INTERVAL_MIN, id="cycle")
    sched.start()
    threading.Timer(15, lambda: do_cycle(notify=False)).start()
    log.info("Zamanlayıcı başladı: %s dk", core.SCRAPE_INTERVAL_MIN)
    yield
    sched.shutdown(wait=False)

app = FastAPI(title="KPSS İlan Agregatörü", lifespan=lifespan)

TMPL = Template("""<!doctype html>
<html lang="tr"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#0b1220">
<link rel="manifest" href="/manifest.json">
<title>Kamu İlanları</title>
<style>
:root{--bg:#0b1220;--card:#141c2f;--fg:#e8ecf5;--mut:#93a0b8;--acc:#4da3ff;--ok:#39d98a;--warn:#ffb020;--bad:#ff5d5d}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.45 system-ui,sans-serif}
header{position:sticky;top:0;background:var(--bg);padding:10px 12px;border-bottom:1px solid #223;z-index:5}
h1{font-size:17px;margin:0 0 8px}
form{display:flex;flex-wrap:wrap;gap:6px}
input,select{background:#1b2438;color:var(--fg);border:1px solid #2a3654;border-radius:8px;padding:8px;font-size:14px;min-width:0}
input[name=q]{flex:1;min-width:120px}
button{background:var(--acc);border:0;color:#04101f;border-radius:8px;padding:8px 14px;font-weight:600}
.sys{background:#10182b;border:1px solid #2a3654;border-radius:10px;padding:10px 12px;margin:0 12px 10px;font-size:13px}
.sys b{color:var(--acc)}
.sys .row{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px}
.sys .src{border-radius:6px;padding:2px 7px;background:#1b2438;border:1px solid #2a3654}
.src.ok{color:var(--ok)} .src.bad{color:var(--bad)} .src.idle{color:var(--mut)}
main{padding:0 12px 30px}
.card{background:var(--card);border:1px solid #223050;border-radius:12px;margin-bottom:10px;overflow:hidden}
.card.exp{opacity:.55}
.chead{display:flex;gap:8px;padding:12px;align-items:flex-start}
.chead a.ext{margin-left:auto;font-size:20px;text-decoration:none;color:var(--acc);padding:4px 8px}
.t{font-weight:600;font-size:15px}
.meta{color:var(--mut);font-size:13px;margin-top:4px}
.badge{display:inline-block;border-radius:6px;padding:2px 7px;font-size:12px;margin-right:6px;background:#1b2438;border:1px solid #2a3654}
.badge.gun{color:var(--warn)} .badge.puan{color:var(--ok)}
details{border-top:1px solid #223050}
summary{padding:10px 12px;color:var(--acc);cursor:pointer}
.det{padding:0 12px 8px}
table{width:100%;border-collapse:collapse;font-size:13px;margin:6px 0}
td,th{border:1px solid #2a3654;padding:5px 6px;text-align:left}
ul{margin:6px 0;padding-left:18px}
.sticky{position:sticky;bottom:0;display:flex;gap:8px;padding:10px 0;background:var(--card)}
.sticky a{flex:1;text-align:center;text-decoration:none;background:var(--acc);color:#04101f;border-radius:10px;padding:12px;font-weight:700}
.sticky a.sec{background:#1b2438;color:var(--fg);border:1px solid #2a3654}
.empty{color:var(--mut);text-align:center;padding:40px 0}
</style></head><body>
<header><h1>🏛 Kamu İlanları</h1>
<form method="get" action="/">
<input name="q" placeholder="Ara: hemşire, mühendis…" value="{{ q.get('q','') }}">
<select name="kaynak"><option value="">Tüm kaynaklar</option>
{% for k in kaynaklar %}<option value="{{ k }}" {{ 'selected' if q.get('kaynak')==k }}>{{ k }}</option>{% endfor %}</select>
<select name="tur"><option value="">Tüm türler</option>
{% for t in ['Memur','Sözleşmeli','İşçi','Akademik'] %}<option value="{{ t }}" {{ 'selected' if q.get('tur')==t }}>{{ t }}</option>{% endfor %}</select>
<input name="sehir" placeholder="Şehir" value="{{ q.get('sehir','') }}" style="max-width:90px">
<button>Filtrele</button>
</form></header>
<div class="sys">
<b>Sistem durumu</b> — son tur {{ ozet.zaman or '—' }}:
bulunan <b>{{ ozet.bulunan }}</b>, yeni <b>{{ ozet.yeni }}</b>, birleşen {{ ozet.birlesen }}, hatalı {{ ozet.hatali }}
<div class="row">
{% for s in durum %}
<span class="src {{ 'ok' if s.son_basarili and not s.son_hata else ('bad' if s.son_hata else 'idle') }}">{{ s.kaynak }}{% if s.son_hata %}: {{ s.son_hata[:40] }}{% endif %}</span>
{% endfor %}
</div>
</div>
<main>
{% if not items %}<div class="empty">Henüz ilan yok. Üstteki kutuda bulunan sayısı >0 ise biraz bekle, sayfayı yenile.</div>{% endif %}
{% for it in items %}
<div class="card {{ 'exp' if it.gun=='süresi geçti' }}">
 <div class="chead">
  <div>
   <div class="t">{{ it.baslik }}</div>
   <div class="meta">{{ it.kurum }} • {{ it.sehir }}</div>
   <div style="margin-top:6px">
    <span class="badge">{{ it.kaynak }}</span>
    <span class="badge">{{ it.toplam_kontenjan }} kontenjan</span>
    {% if it.puan_turu %}<span class="badge puan">{{ it.puan_turu }}{% if it.taban %} ≥ {{ it.taban|int }}{% endif %}</span>{% endif %}
    {% if it.gun %}<span class="badge gun">{{ it.gun }}</span>{% endif %}
   </div>
  </div>
  <a class="ext" href="{{ it.basvuru_url }}" target="_blank" rel="noopener" title="Başvuruya git">↗</a>
 </div>
 <details><summary>Detaylar</summary>
  <div class="det">
   {% if it.kontenjan %}<table><tr><th>Kadro</th><th>Adet</th></tr>{% for k in it.kontenjan %}<tr><td>{{ k.kadro }}</td><td>{{ k.adet }}</td></tr>{% endfor %}</table>{% endif %}
   {% if it.sartlar %}<b>Özel şartlar</b><ul>{% for s in it.sartlar %}<li>{{ s }}</li>{% endfor %}</ul>{% endif %}
   {% if it.belgeler %}<b>Belgeler</b><ul>{% for b in it.belgeler %}<li>{{ b }}</li>{% endfor %}</ul>{% endif %}
   <div class="meta">Son başvuru: {{ it.basvuru_bitis or '—' }} • İlk görülme: {{ it.ilk_gorulme[:10] }}</div>
   {% if it.metin_ozet %}<p class="meta">{{ it.metin_ozet }}…</p>{% endif %}
   <div class="sticky">
    <a href="{{ it.basvuru_url }}" target="_blank" rel="noopener">BAŞVURUYA GİT</a>
    {% if it.resmi_ilan_url %}<a class="sec" href="{{ it.resmi_ilan_url }}" target="_blank" rel="noopener">RESMÎ İLAN</a>{% endif %}
   </div>
  </div>
 </details>
</div>
{% endfor %}
</main></body></html>""")

MANIFEST = {"name": "Kamu İlanları", "short_name": "İlanlar", "start_url": "/",
            "display": "standalone", "background_color": "#0b1220",
            "theme_color": "#0b1220", "icons": []}

@app.get("/manifest.json")
def manifest():
    return Response(json.dumps(MANIFEST, ensure_ascii=False),
                    media_type="application/manifest+json")

def durum_listesi():
    out = []
    for a in ADAPTERS:
        st = core.get_state(con, a.name)
        st = dict(st) if st else {}
        out.append({"kaynak": a.name, "disabled": core.is_disabled(con, a.name),
                    "son_basarili": st.get("son_basarili"),
                    "son_hata": st.get("son_hata"),
                    "hata_sayisi": st.get("hata_sayisi")})
    return out

@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    q = request.query_params
    rows = core.list_ilanlar(con, kaynak=q.get("kaynak"), sehir=q.get("sehir"),
                             tur=q.get("tur"), puan=q.get("puan"), q=q.get("q"),
                             sadece_aktif=q.get("arsiv") != "1",
                             limit=50, offset=int(q.get("offset") or 0))
    items = []
    for r in rows:
        d = dict(r)
        d["kontenjan"] = json.loads(d.pop("kontenjan_json") or "[]")
        d["sartlar"] = json.loads(d.pop("sartlar_json") or "[]")
        d["belgeler"] = json.loads(d.pop("belgeler_json") or "[]")
        d["metin_ozet"] = (d.pop("tam_metin") or "")[:600]
        gun = ""
        if d["basvuru_bitis"]:
            try:
                g = (date.fromisoformat(d["basvuru_bitis"]) - date.today()).days
                gun = f"{g} gün kaldı" if g >= 0 else "süresi geçti"
            except ValueError:
                pass
        d["gun"] = gun
        items.append(d)
    ozet = dict(_SON_OZET); ozet["zaman"] = _SON_TUR
    return TMPL.render(items=items, q=q, kaynaklar=[a.name for a in ADAPTERS],
                       ozet=ozet, durum=durum_listesi())

@app.get("/api/ilanlar")
def api_ilanlar(request: Request):
    q = request.query_params
    rows = core.list_ilanlar(con, kaynak=q.get("kaynak"), sehir=q.get("sehir"),
                             tur=q.get("tur"), puan=q.get("puan"), q=q.get("q"),
                             limit=min(int(q.get("limit") or 50), 200),
                             offset=int(q.get("offset") or 0))
    return [dict(r) for r in rows]

@app.get("/api/durum")
def durum():
    return durum_listesi()

@app.get("/health")
def health():
    return {"ok": True}

@app.api_route("/api/scan", methods=["GET", "POST"])
def scan(token: str = ""):
    if not core.SCAN_TOKEN or token != core.SCAN_TOKEN:
        raise HTTPException(403, "geçersiz token")
    threading.Thread(target=do_cycle, daemon=True).start()
    return {"status": "started"}

@app.get("/api/debug")
def debug(source: str = "", token: str = ""):
    if not core.SCAN_TOKEN or token != core.SCAN_TOKEN:
        raise HTTPException(403, "geçersiz token")
    ad = next((x for x in ADAPTERS if x.name == source), ADAPTERS[0])
    out = {"kaynak": ad.name, "list_url": getattr(ad, "LIST_URL", "")}
    try:
        md = ad._get_md(ad.LIST_URL)
        out["md_uzunluk"] = len(md)
        out["md_bas"] = md[:500]
        out["stub_sayisi"] = len(ad.list_new_ads())
    except Exception as e:
        out["hata"] = str(e)[:200]
    return out

def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", nargs="?", default="serve",
                   choices=["serve", "cycle", "scrape_once"])
    p.add_argument("--source", default=None)
    p.add_argument("--limit", type=int, default=3)
    p.add_argument("--json", action="store_true", dest="as_json")
    p.add_argument("--save", action="store_true")
    a = p.parse_args()
    if a.cmd == "serve":
        import uvicorn
        uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
    elif a.cmd == "cycle":
        print(do_cycle())
    else:
        ads = [x for x in ADAPTERS if x.name == a.source] if a.source else ADAPTERS
        out = []
        for x in ads[:1]:
            for stub in x.list_new_ads()[:a.limit]:
                d = x.get_detail(stub)
                il = core.normalize_raw(x.name, d)
                out.append(il.__dict__)
                if a.save:
                    core.ingest(con, il)
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))

if __name__ == "__main__":
    main()
