"""EU Price Index billing: order -> invoice -> payment check -> weekly report.  (decision 21.12.2026, 11:53)

  python billing/billing.py intake     new orders from DATA_DIR/billing/inbox/ -> client + invoice PDF + email
  python billing/billing.py payments   monobank statement -> invoices marked paid -> welcome email
  python billing/billing.py renew      invoice for the next month, 7 days before the paid month ends
  python billing/billing.py cycle      intake + payments + renew (what the scheduled job runs)
  python billing/billing.py reports DB_DIR   weekly brand reports that are due (once per client, brand and week)
  python billing/billing.py alerts DB_DIR    price drops of more than 20% (plans with "alerts")
  python billing/billing.py daily DB_DIR     reports + alerts (what the scheduled job runs after the collection)
  python billing/billing.py needs FILE       niche databases today's clients need, one id per line

Private data lives ONLY in the private repo (DATA_DIR/billing/): clients.json, state.json, invoices/, reports/,
status.md (for Claude's checks), errors.log. This code runs in a PUBLIC repository, so it prints counts only.

Safety switches (GitHub repository variables, not secrets):
  BILLING_LIVE=yes      emails go to real clients. Anything else = test mode: every email goes to BILLING_TEST_TO
                        with "[TEST]" in the subject; without BILLING_TEST_TO nothing is sent at all.
  BILLING_DRY=1         never call Brevo; the emails are saved to DATA_DIR/billing/outbox/ instead.
Secrets: BREVO_API_KEY, MONO_TOKEN, INVOICE_NAME, INVOICE_ADDRESS, INVOICE_TAX_ID, INVOICE_BANK_SEPA, INVOICE_BANK_SWIFT.
"""
import base64, calendar, glob, json, os, re, sys, time, traceback, unicodedata, urllib.error, urllib.request
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import invoice_pdf

PLANS = {  # site eupriceindex.com/brands/ (21.12.2026)
    "brand": {"label": "Brand", "price": 199, "brands": 1, "desc": "1 brand, all countries tracked, weekly report and table"},
    "portfolio": {"label": "Portfolio", "price": 399, "brands": 3, "alerts": True, "desc": "up to 3 brands, weekly reports, price-drop alerts"},
    "distributor": {"label": "Distributor", "price": 599, "brands": 10, "alerts": True, "desc": "up to 10 brands, weekly reports, alerts, full export"},
}
SEPA = set("AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE "
           "IS LI NO CH GB MC SM VA AD".split())
# From: an address on eupriceindex.com, the domain authenticated in Brevo (better delivery than a gmail.com sender);
# replies go straight to the working mailbox. Both can be changed with repository variables, no code change.
SENDER = {"name": "EU Price Index", "email": os.environ.get("BILLING_FROM") or "partners@eupriceindex.com"}
REPLY_TO = {"email": os.environ.get("BILLING_REPLY_TO") or "eupriceindex@gmail.com"}
COPY_TO = os.environ.get("BILLING_COPY_TO", "eupriceindex@gmail.com")      # Eduard sees every email sent
INV_RE = re.compile(r"EPI[\s\-_]*(\d{4})[\s\-_]*(\d{3})", re.I)
EUR, USD = 978, 840
PAID_SHARE = 0.9          # SWIFT fees may cut the amount; below 90% the payment is "partial" and waits for Eduard
DUE_DAYS = 7
GRACE_DAYS = 7            # reports keep coming 7 days after the paid month while the new invoice is open


def env(k, d=""):
    return (os.environ.get(k) or d).strip()


DATA = env("DATA_DIR", "data")
B = os.path.join(DATA, "billing")
TODAY = date.fromisoformat(env("BILLING_TODAY")) if env("BILLING_TODAY") else datetime.now(timezone.utc).date()


# ---------- storage ----------
def live():
    return env("BILLING_LIVE").lower() == "yes"


def fname(name):
    """Test mode works on clients-test.json / state-test.json, so tests never touch real clients or numbers."""
    if live() or name not in ("clients.json", "state.json"):
        return name
    return name.replace(".json", "-test.json")


def load(name, default):
    p = os.path.join(B, fname(name))
    if not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save(name, obj):
    os.makedirs(B, exist_ok=True)
    p = os.path.join(B, fname(name))
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(p + ".tmp", p)


def read_bytes(p):
    with open(p, "rb") as f:
        return f.read()


def note(line):
    """Private log for Claude's daily check (never printed to the public Actions log)."""
    os.makedirs(B, exist_ok=True)
    with open(os.path.join(B, "events.log"), "a", encoding="utf-8") as f:
        f.write(f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M} {line}\n")


# ---------- email ----------
def send(to, subject, text, attachments=(), kind="mail"):
    """attachments: [(filename, bytes)]. Returns 'sent' | 'test' | 'dry' | 'skipped'."""
    is_live = live()
    test_to = env("BILLING_TEST_TO")
    if not is_live:
        if not test_to:
            note(f"{kind}: not sent (test mode and no BILLING_TEST_TO)")
            return "skipped"
        subject = f"[TEST] {subject}"
        text = f"(Test mode. In live mode this would go to: {to})\n\n{text}"
        to = test_to
    msg = {"sender": SENDER, "to": [{"email": to}], "replyTo": REPLY_TO, "subject": subject, "textContent": text}
    if is_live and COPY_TO and COPY_TO.lower() != to.lower():
        msg["bcc"] = [{"email": COPY_TO}]
    if attachments:
        msg["attachment"] = [{"name": n, "content": base64.b64encode(b).decode()} for n, b in attachments]
    if is_live and not env("BREVO_API_KEY") and env("BILLING_DRY") != "1":
        raise RuntimeError("BREVO_API_KEY is missing: nothing can be sent")      # never pretend it was
    if env("BILLING_DRY") == "1" or not env("BREVO_API_KEY"):
        os.makedirs(os.path.join(B, "outbox"), exist_ok=True)
        fn = os.path.join(B, "outbox", f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{re.sub(r'[^A-Za-z0-9-]+', '-', kind)}-{len(os.listdir(os.path.join(B, 'outbox')))}.json")
        msg["attachment"] = [{"name": a["name"], "bytes": len(a["content"])} for a in msg.get("attachment", [])]
        with open(fn, "w", encoding="utf-8") as f:
            json.dump(msg, f, ensure_ascii=False, indent=1)
        note(f"{kind}: saved to outbox (dry run)")
        return "dry"
    req = urllib.request.Request("https://api.brevo.com/v3/smtp/email", data=json.dumps(msg).encode(),
                                 headers={"api-key": env("BREVO_API_KEY"), "content-type": "application/json",
                                          "accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            r.read()
    except urllib.error.HTTPError as e:            # Brevo's reason goes to the private log only
        body = e.read().decode("utf-8", "replace")[:500]
        note(f"{kind}: Brevo refused, HTTP {e.code}: {body}")
        raise RuntimeError(f"Brevo HTTP {e.code}") from None
    note(f"{kind}: sent ({'live' if is_live else 'test'})")
    return "sent" if is_live else "test"


# ---------- orders ----------
def clean(v, n=200):
    return re.sub(r"[\x00-\x1f<>]", " ", str(v or "")).strip()[:n]


COUNTRY = {}
for _cc, _names in {"AT": "austria osterreich", "BE": "belgium belgie belgique", "BG": "bulgaria", "HR": "croatia", "CY": "cyprus",
                    "CZ": "czechia czech", "DK": "denmark danmark", "EE": "estonia", "FI": "finland", "FR": "france",
                    "DE": "germany deutschland", "GR": "greece", "HU": "hungary", "IE": "ireland", "IT": "italy italia",
                    "LV": "latvia", "LT": "lithuania", "LU": "luxembourg", "MT": "malta", "NL": "netherlands holland nederland",
                    "PL": "poland polska", "PT": "portugal", "RO": "romania", "SK": "slovakia", "SI": "slovenia",
                    "ES": "spain espana", "SE": "sweden sverige"}.items():
    COUNTRY.update({n: _cc for n in [_cc.lower(), *_names.split()]})


def read_countries(text):
    """'Germany, France' or 'DE FR' -> (['DE', 'FR'], words not understood). Nothing understood or 'all' = every country."""
    ws = re.findall(r"[a-z]+", unicodedata.normalize("NFKD", str(text or "").lower()).encode("ascii", "ignore").decode())
    fill = {"and", "of", "in", "the", "republic", "only", "und", "et", "all", "any", "every", "countries", "country", "eu", "europe", "european",
            "union", "whole", "we", "you", "track", "your"}
    found = sorted({COUNTRY[w] for w in ws if w in COUNTRY})
    return ([] if {"all", "eu", "europe", "every"} & set(ws) else found), [w for w in ws if w not in COUNTRY and w not in fill]


def valid_order(o):
    email = clean(o.get("email"), 120)
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}", email):
        return None
    plan = clean(o.get("plan"), 20).lower()
    brands = [clean(b, 60) for b in re.split(r"[,;\n]", str(o.get("brands") or "")) if clean(b, 60)]
    if plan not in PLANS or not brands or not clean(o.get("company")) or not o.get("terms_accepted"):
        return None
    cc = clean(o.get("country"), 2).upper()
    if not re.fullmatch(r"[A-Z]{2}", cc):
        return None
    countries, unread = read_countries(o.get("countries"))
    check = []                                   # for status.md: what a person has to look at
    if unread:
        check.append(f"countries not understood: {clean(o.get('countries'), 80)} (report covers {', '.join(countries) or 'all'})")
    if len(brands) > PLANS[plan]["brands"]:
        check.append(f"brands beyond the plan, not included: {', '.join(brands[PLANS[plan]['brands']:])}")
    return {"company": clean(o["company"]), "address": clean(o.get("address"), 300), "country": cc,
            "vat": clean(o.get("vat"), 30), "email": email, "contact": clean(o.get("contact"), 80),
            "plan": plan, "brands": brands[:PLANS[plan]["brands"]],
            "countries": countries, "check": check,
            "note": clean(o.get("note"), 500), "ordered_at": clean(o.get("received_at"), 40)}


def next_no(state):
    y = str(TODAY.year)
    n = state.setdefault("last_no", {}).get(y, 0) + 1
    state["last_no"][y] = n
    return f"{'EPI' if live() else 'TEST'}-{y}-{n:03d}"


def add_month(d):
    m = d.month % 12 + 1
    y = d.year + (d.month == 12)
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def bank_block(country, s):
    if country in SEPA and s["BANK_SEPA"]:
        return s["BANK_SEPA"]
    return s["BANK_SWIFT"] or s["BANK_SEPA"]


def issue_invoice(c, state, period_start=None):
    """Creates the PDF and emails it. period_start None = first invoice (starts the Monday after payment)."""
    s, missing = invoice_pdf.seller()
    if missing:
        note(f"invoice for client {c['id']} waits: secrets missing ({', '.join(missing)})")
        return None
    plan = PLANS[c["plan"]]
    no = next_no(state)
    if period_start:
        period = f"{period_start:%d.%m.%Y} – {add_month(period_start) - timedelta(days=1):%d.%m.%Y}"
    else:
        period = "1 month from the Monday after payment"
    inv = {"no": no, "date": f"{TODAY:%d.%m.%Y}", "due": f"{TODAY + timedelta(days=DUE_DAYS):%d.%m.%Y}",
           "due_iso": (TODAY + timedelta(days=DUE_DAYS)).isoformat(), "period": period,
           "period_start": period_start.isoformat() if period_start else "",
           "plan_label": plan["label"], "plan_desc": plan["desc"] + " (" + ", ".join(c["brands"]) + ")",
           "amount": float(plan["price"]), "currency": "EUR", "status": "open", "issued": TODAY.isoformat()}
    os.makedirs(os.path.join(B, "invoices"), exist_ok=True)
    pdf = os.path.join(B, "invoices", f"{no}.pdf")
    invoice_pdf.make(pdf, inv, c, bank_block(c["country"], s), s)
    first = "Your weekly reports start on the Monday after we receive the payment."
    again = f"It covers {period}. Your weekly reports continue without a break."
    text = (f"Hello{(' ' + c['contact']) if c.get('contact') else ''},\n\n"
            f"Thank you for choosing EU Price Index. Attached is invoice {no} for the {plan['label']} plan "
            f"(€{plan['price']} per month) for {', '.join(c['brands'])}.\n\n"
            f"Please pay by {inv['due']} by bank transfer and quote {no} as the payment reference. "
            f"{again if period_start else first}\n\n"
            f"Questions: just reply to this email.\n\nEU Price Index\nhttps://eupriceindex.com")
    inv["sent"] = send(c["email"], f"Invoice {no}: EU Price Index, {plan['label']} plan", text,
                       [(f"{no}.pdf", read_bytes(pdf))], kind=f"invoice {no}")
    c.setdefault("invoices", []).append(inv)
    return inv


def log_error(where):
    """Details of a failure: private repo only."""
    os.makedirs(B, exist_ok=True)
    with open(os.path.join(B, "errors.log"), "a", encoding="utf-8") as f:
        f.write(f"--- {datetime.now(timezone.utc):%Y-%m-%d %H:%M} {where}\n{traceback.format_exc()}\n")


class Partly(Exception):
    """Some clients failed, the rest are done and saved (details already in errors.log)."""


def try_invoice(c, clients, state, period_start=None):
    """One client's failure (say, an address the mail service refuses) must not stop or lose the others.
    A failed invoice gives its number back and is tried again after 15 min, 30 min, 1 h ... at most a day.
    True = sent, None = failed, False = waits (for the next try or for the bank details)."""
    now = time.time()
    if now < c.get("next_try", 0):
        return False
    last = json.loads(json.dumps(state.get("last_no", {})))
    try:
        inv = issue_invoice(c, state, period_start)
    except Exception:
        state["last_no"] = last
        log_error(f"invoice for client {c['id']}")
        c["tries"] = c.get("tries", 0) + 1
        c["next_try"] = int(now + min(900 * 2 ** (c["tries"] - 1), 86400) - 120)
        save("clients.json", clients)
        note(f"invoice for client {c['id']} failed {c['tries']} time(s), will be tried again")
        return None
    c.pop("tries", None)
    c.pop("next_try", None)
    if inv and c["status"] == "ordered":
        c["status"] = "invoiced"
    save("state.json", state)
    save("clients.json", clients)
    return bool(inv)


def squeeze(v):
    return re.sub(r"\s+", " ", json.dumps(v or "", ensure_ascii=False)).strip().lower()


def same_day(a, b):
    try:
        x, y = (datetime.fromisoformat(v.replace("Z", "+00:00")) for v in (a, b))
        return abs((y - x).total_seconds()) < 86400
    except (AttributeError, ValueError):
        return False


def intake():
    clients, state = load("clients.json", []), load("state.json", {})
    files = sorted(glob.glob(os.path.join(B, "inbox", "*.json")))
    new = bad = failed = 0
    for p in files:
        src = os.path.basename(p)
        try:
            with open(p, encoding="utf-8") as f:
                o = valid_order(json.load(f))
        except Exception:
            o = None
        if not o:
            os.makedirs(os.path.join(B, "rejected"), exist_ok=True)
            os.replace(p, os.path.join(B, "rejected", src))
            note(f"order {src} rejected: a required field is missing or wrong, see billing/rejected/")
            bad += 1
            continue
        twin = next((c for c in clients if c["status"] in ("ordered", "invoiced") and c.get("order_file") != src
                     and all(squeeze(c.get(k)) == squeeze(o[k]) for k in ("email", "plan", "brands", "company"))
                     and same_day(c.get("ordered_at"), o["ordered_at"])), None)
        if twin:
            note(f"order {src} repeats the order of client {twin['id']} (sent twice): no second invoice")
            other = [k for k in ("vat", "address", "country", "countries", "contact", "note") if squeeze(twin.get(k)) != squeeze(o[k])]
            if other:                                # a correction, not a double click: a person decides
                twin.setdefault("check", []).append(
                    f"sent the order again with another {', '.join(other)} (billing/done/{src}); the invoice has the first version")
                save("clients.json", clients)
        elif not any(c.get("order_file") == src for c in clients):    # saved first, so an order is never lost
            o.update(id=f"c{len(clients) + 1:03d}", status="ordered", order_file=src)
            clients.append(o)
            save("clients.json", clients)
            note(f"order -> client {o['id']}, plan {o['plan']}")
            new += 1
        os.makedirs(os.path.join(B, "done"), exist_ok=True)
        os.replace(p, os.path.join(B, "done", src))
    # new orders, and earlier ones whose invoice could not be made or sent
    for c in clients:
        if c["status"] == "ordered" and not c.get("invoices"):
            failed += try_invoice(c, clients, state) is None
    save("clients.json", clients)
    save("state.json", state)
    print(f"intake: new orders {new}, rejected {bad}, invoices failed {failed}")
    if failed:
        raise Partly


# ---------- payments (monobank personal API) ----------
def mono(path):
    req = urllib.request.Request("https://api.monobank.ua" + path, headers={"X-Token": env("MONO_TOKEN")})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


def statements():
    """Incoming credits of the last 31 days on the FOP's EUR/USD accounts. API limit: 1 request per 60 s."""
    info = mono("/personal/client-info")
    accts = [a for a in info.get("accounts", []) if a.get("type") == "fop" and a.get("currencyCode") in (EUR, USD)]
    note(f"monobank: {len(accts)} FOP account(s) in EUR/USD")
    to = int(time.time())
    frm = to - 31 * 86400
    items = []
    for a in accts:
        time.sleep(61)
        for it in mono(f"/personal/statement/{a['id']}/{frm}/{to}"):
            if it.get("amount", 0) > 0:
                it["_cur"] = "EUR" if a["currencyCode"] == EUR else "USD"
                items.append(it)
    return items


def monocheck():
    """Read-only: does the token see the FOP accounts? Prints counts only (public log)."""
    if not env("MONO_TOKEN"):
        print("monobank: MONO_TOKEN not set")
        return
    info = mono("/personal/client-info")
    acc = info.get("accounts", [])
    fop = [a for a in acc if a.get("type") == "fop"]
    cnt = lambda cur: sum(a.get("currencyCode") == cur for a in fop)
    print(f"monobank: token works; FOP accounts EUR={cnt(EUR)} USD={cnt(USD)} UAH={cnt(980)}; other accounts {len(acc) - len(fop)}")
    note(f"monobank check: FOP EUR={cnt(EUR)} USD={cnt(USD)} UAH={cnt(980)}")


def welcome(c, inv, start):
    plan = PLANS[c["plan"]]
    text = (f"Hello{(' ' + c['contact']) if c.get('contact') else ''},\n\nWe have received your payment for invoice "
            f"{inv['no']}. Thank you!\n\nYour {plan['label']} plan runs from {start:%d %B %Y} to "
            f"{datetime.fromisoformat(c['paid_until']):%d %B %Y}. The weekly report for {', '.join(c['brands'])} "
            f"comes by email every Monday, with a table of every offer attached.\n\n"
            f"To change brands or countries, just reply to this email.\n\nEU Price Index")
    send(c["email"], f"Payment received: EU Price Index, {plan['label']} plan", text, kind=f"welcome {inv['no']}")


def apply_payment(clients, state, it):
    """Match one statement item to an open invoice by its number. Returns True when it matched."""
    if it["id"] in state.setdefault("seen_payments", []):
        return False
    text = f"{it.get('description', '')} {it.get('comment', '')}"
    m = INV_RE.search(text)
    if not m:
        return False
    no = f"EPI-{m.group(1)}-{m.group(2)}"
    for c in clients:
        for inv in c.get("invoices", []):
            if inv["no"] != no or inv["status"] == "paid":
                continue
            got = it["amount"] / 100
            state["seen_payments"].append(it["id"])
            if it["_cur"] == inv["currency"]:
                got = inv["got"] = round(inv.get("got", 0) + got, 2)              # parts of one invoice add up
            if it["_cur"] != inv["currency"] or got < inv["amount"] * PAID_SHARE:
                inv["status"] = "partial"
                inv["received"] = f"{got:.2f} {it['_cur']}"
                note(f"payment for {no}: {got:.2f} {it['_cur']} is not the full {inv['amount']:.2f} {inv['currency']} - Eduard decides")
                return True
            paid_on = datetime.fromtimestamp(it["time"], timezone.utc).date()
            inv.update(status="paid", paid_on=paid_on.isoformat(), received=f"{got:.2f} {it['_cur']}")
            start = date.fromisoformat(inv["period_start"]) if inv.get("period_start") else None
            if not start or paid_on >= start + timedelta(days=GRACE_DAYS):      # first month, or reports had stopped
                start = paid_on + timedelta(days=(7 - paid_on.weekday()) % 7 or 7)   # the Monday after payment
            c["start"] = c.get("start") or start.isoformat()
            c["paid_until"] = (add_month(start) - timedelta(days=1)).isoformat()
            c["status"] = "active"
            note(f"payment for {no} matched: client {c['id']} active until {c['paid_until']}")
            inv["welcome_due"] = start.isoformat()            # sent by welcomes() once the payment is saved
            return True
    return False


def remember_unmatched(state, items):
    """Money that names no invoice of ours: date and amount go to status.md, a person decides. No names are kept."""
    seen = set(state.get("seen_payments", []))
    known = {u["id"] for u in state.setdefault("unmatched", [])}
    for it in items:
        if it["id"] not in seen and it["id"] not in known:
            state["unmatched"].append({"id": it["id"], "date": datetime.fromtimestamp(it["time"], timezone.utc).date().isoformat(),
                                       "amount": f"{it['amount'] / 100:.2f} {it['_cur']}"})
            note(f"payment of {it['amount'] / 100:.2f} {it['_cur']} names no open invoice - Eduard decides")
    lo = (TODAY - timedelta(days=45)).isoformat()
    state["unmatched"] = [u for u in state["unmatched"] if u["date"] >= lo]


def welcomes(clients):
    failed = 0
    for c in clients:
        for inv in c.get("invoices", []):
            if not inv.get("welcome_due"):
                continue
            try:
                welcome(c, inv, date.fromisoformat(inv["welcome_due"]))
            except Exception:
                log_error(f"welcome email {inv['no']}")
                failed += 1
                continue
            del inv["welcome_due"]
            save("clients.json", clients)
    if failed:
        raise Partly


def payments():
    welcomes(load("clients.json", []))                  # any left from a failed run
    if not env("MONO_TOKEN"):
        print("payments: MONO_TOKEN not set - skipped")
        return
    clients, state = load("clients.json", []), load("state.json", {})
    if not any(i["status"] in ("open", "partial") for c in clients for i in c.get("invoices", [])):
        print("payments: no open invoices - bank not asked")
        return
    items = statements()
    matched = sum(apply_payment(clients, state, it) for it in items)
    remember_unmatched(state, items)
    state["seen_payments"] = state.get("seen_payments", [])[-2000:]
    save("clients.json", clients)
    save("state.json", state)
    print(f"payments: incoming {len(items)}, matched {matched}")
    welcomes(clients)


def renew():
    clients, state = load("clients.json", []), load("state.json", {})
    n = failed = 0
    for c in clients:
        if c["status"] != "active" or not c.get("paid_until"):
            continue
        end = date.fromisoformat(c["paid_until"])
        nxt = end + timedelta(days=1)
        if TODAY < end - timedelta(days=7):
            continue
        if any(i.get("period_start") == nxt.isoformat() for i in c.get("invoices", [])):
            continue
        ok = try_invoice(c, clients, state, period_start=nxt)
        n += bool(ok)
        failed += ok is None
    for c in clients:                         # unpaid after the grace period: reports stop, Eduard is told
        if c["status"] == "active" and c.get("paid_until") and TODAY > date.fromisoformat(c["paid_until"]) + timedelta(days=GRACE_DAYS):
            c["status"] = "lapsed"
            note(f"client {c['id']} lapsed: not paid {GRACE_DAYS} days after {c['paid_until']}")
    save("clients.json", clients)
    save("state.json", state)
    print(f"renew: invoices {n}, failed {failed}")
    if failed:
        raise Partly


def status_file():
    clients = load("clients.json", [])
    out = [f"# Billing status {TODAY} ({'LIVE' if live() else 'TEST: clients-test.json'})", "", "| Client | Company | Plan | Status | Paid until | Open invoices |", "|---|---|---|---|---|---|"]
    for c in clients:
        open_ = [f"{i['no']} ({i['status']}, due {i['due']})" for i in c.get("invoices", []) if i["status"] != "paid"]
        out.append(f"| {c['id']} | {c['company']} | {c['plan']} | {c['status']} | {c.get('paid_until', '')} | {'; '.join(open_)} |")
    overdue = [i["no"] for c in clients for i in c.get("invoices", [])
               if i["status"] == "open" and date.fromisoformat(i["due_iso"]) < TODAY]
    lost = sorted({b for c in clients if c["status"] in ("ordered", "invoiced", "active") for b in c["brands"]
                   if brand_niches(b) is None}) if os.path.exists(os.path.join(DATA, "pages", "brands", "index.json")) else []
    if lost:
        out += ["", f"Brands not in our brand index, check the data before the first report: {', '.join(lost)}"]
    out += [""] + [f"CHECK {c['id']}: {x}" for c in clients for x in c.get("check", [])]
    for u in load("state.json", {}).get("unmatched", []):
        out.append(f"PAYMENT WITHOUT AN INVOICE NUMBER: {u['date']}, {u['amount']}")
    stuck = [f"{c['id']} ({c['tries']} tries)" for c in clients if c.get("tries")]
    if stuck:
        out += ["", f"INVOICE NOT SENT, needs a look: {', '.join(stuck)}"]
    out += ["", f"Overdue invoices: {', '.join(overdue) or 'none'}", f"Mode: {'LIVE' if live() else 'TEST'}"]
    with open(os.path.join(B, "status.md" if live() else "status-test.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


# ---------- weekly reports ----------
def brand_niches(brand):
    """Niche ids that carry the brand, from the daily brand lookup index (pages/brands/index.json). None = unknown."""
    p = os.path.join(DATA, "pages", "brands", "index.json")
    if not os.path.exists(p):
        return None
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
    from brand_index import NICHE_LABEL
    from brand_data import core
    from brandmatch import norm_brand
    with open(p, encoding="utf-8") as f:
        idx = json.load(f).get("brands", [])
    want = core(norm_brand(brand))               # "Montale Paris" and "Montale Parfums" are Montale
    labels = {b["niche"] for b in idx if core(norm_brand(b.get("brand", ""))) == want}
    if not labels:
        return None
    with open(os.path.join(DATA, "niches.json"), encoding="utf-8") as f:
        reg = json.load(f)["niches"]
    return {n["id"] for n in reg if NICHE_LABEL.get(n.get("niche"), str(n.get("niche", "")).title()) in labels}


def brand_pairs(pairs, brand):
    """Databases to open for one brand: the brand's niches from the brand index; otherwise a quick SQL look."""
    ids = brand_niches(brand)
    if ids:
        return [pr for pr in pairs if pr.rsplit(":", 1)[1] in ids]
    import sqlite3
    words = [w for w in re.findall(r"[a-z0-9]+", brand.lower()) if len(w) >= 3] or [brand.lower()]
    like = "%" + "%".join(words) + "%"
    out = []
    for pr in pairs:
        db = pr.rsplit(":", 1)[0]
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            hit = con.execute("select 1 from variants where lower(vendor) like ? or lower(product_title) like ? limit 1",
                              (like, like)).fetchone()
            con.close()
        except Exception:
            hit = True                               # unknown layout: keep it, the full loader decides
        if hit:
            out.append(pr)
    return out



def active_clients():
    return [c for c in load("clients.json", []) if c["status"] == "active" and c.get("start")
            and date.fromisoformat(c["start"]) <= TODAY
            and date.fromisoformat(c["paid_until"]) + timedelta(days=GRACE_DAYS) >= TODAY]


def slug_of(brand):
    return re.sub(r"[^a-z0-9]+", "-", brand.lower()).strip("-") or "brand"


def client_dir(kind, cid):
    """Test and live clients share ids (c001), so their files must not."""
    return os.path.join(B, kind, cid if live() or cid == "test" else f"test-{cid}")


def db_pairs(db_dir):
    with open(os.path.join(DATA, "niches.json"), encoding="utf-8") as f:
        reg = json.load(f)["niches"]
    return [f"{os.path.join(db_dir, n['id'] + '.db')}:{n['id']}" for n in reg
            if n.get("on") and not n.get("adult") and not n["id"].startswith(("eu-adult", "clients", "green", "pl-toys"))
            and os.path.exists(os.path.join(db_dir, n["id"] + ".db"))]


def needs(path):
    """Only the databases the clients' brands live in: all of them together do not fit on the runner's disk."""
    brands = {b for c in active_clients() for b in c["brands"]} | ({env("BILLING_REPORT_TEST")} - {""})
    ids = set()
    for b in brands:
        ids |= brand_niches(b) or set()        # unknown brand: status.md says so; it must not stop the other clients
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(i + "\n" for i in sorted(ids)))
    print(f"needs: {len(ids)} databases")


def report_done(folder):
    """A report was already emailed this week (Monday to Sunday): a second run or a late retry sends nothing twice."""
    monday = (TODAY - timedelta(days=TODAY.weekday())).isoformat()
    return any(os.path.basename(os.path.dirname(p)) >= monday for p in glob.glob(os.path.join(folder, "*", "sent")))


def reports(db_dir):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
    import brand_report
    pairs = db_pairs(db_dir)
    test = env("BILLING_REPORT_TEST")          # "Brand name" = one test report to BILLING_TEST_TO, no client needed
    targets = active_clients()
    if test:
        targets = [{"id": "test", "email": env("BILLING_TEST_TO") or "test@example.invalid", "brands": [test],
                    "countries": [], "contact": ""}]
    n = failed = empty = 0
    for c in targets:
        for brand in c["brands"]:
            slug = slug_of(brand)
            folder = os.path.join(client_dir("reports", c["id"]), slug)
            if not test and report_done(folder):
                continue
            try:
                ok = one_report(brand_report, c, brand, slug, folder, pairs)
            except Exception:                       # one brand's trouble must not leave the other clients without a report
                log_error(f"report {c['id']}/{slug}")
                failed += 1
                continue
            n += ok
            empty += not ok
    print(f"reports: sent {n}, without data {empty}, failed {failed}")
    if failed or empty:
        raise Partly


def one_report(brand_report, c, brand, slug, folder, pairs):
    prev = sorted(p for p in glob.glob(os.path.join(folder, "*", "offers.csv"))
                  if os.path.basename(os.path.dirname(p)) < TODAY.isoformat()
                  and (c["id"] == "test" or os.path.exists(os.path.join(os.path.dirname(p), "sent"))))
    out = os.path.join(folder, TODAY.isoformat())
    mine = brand_pairs(pairs, brand)            # only databases where the brand appears at all
    page, table, summ = brand_report.build(brand, mine, prev[-1] if prev else None, set(c.get("countries") or []) or None)
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "report.html"), "w", encoding="utf-8") as f:
        f.write(page)
    with open(os.path.join(out, "offers.csv"), "w", encoding="utf-8", newline="") as f:
        f.write(table)
    if summ["offers"] == 0:
        note(f"report {c['id']}/{slug}: 0 offers found - NOT SENT, check the brand spelling and countries")
        return False
    text = (f"Hello{(' ' + c['contact']) if c.get('contact') else ''},\n\nYour weekly EU Price Index report for "
            f"{brand} is attached: {summ['offers']} offers in {summ['shops']} shops, "
            f"{summ['products_compared']} products compared between shops.\n\n"
            f"Open report.html in any browser; offers.csv opens in Excel or Google Sheets.\n\nEU Price Index")
    files = [("report.html", page.encode()), zipped("offers", table)]
    send(c["email"], f"EU Price Index weekly report: {brand}, {TODAY:%d %b %Y}", text, files, kind=f"report {c['id']}/{slug}")
    open(os.path.join(out, "sent"), "w").close()
    return True


def zipped(name, table):
    """The table as an attachment; big ones go zipped (email size limit)."""
    if len(table.encode()) <= 2_500_000:
        return f"{name}.csv", table.encode()
    import io, zipfile
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{name}.csv", table)
    return f"{name}.zip", z.getvalue()


def alerts(db_dir):
    """One email per client and run, only when something fell. The first run only remembers the prices."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
    import price_alerts as A
    pairs = db_pairs(db_dir)
    n = drops = failed = 0
    for c in active_clients():
        if not PLANS[c["plan"]].get("alerts"):
            continue
        try:
            folder, found, states = client_dir("alerts", c["id"]), {}, {}
            for brand in c["brands"]:
                p = os.path.join(folder, slug_of(brand) + ".json")
                old = {}
                if os.path.exists(p):
                    with open(p, encoding="utf-8") as f:
                        old = json.load(f)
                mine = brand_pairs(pairs, brand)
                got, new = A.detect(old, A.read(mine, brand, set(c.get("countries") or []) or None))
                states[p] = A.prune(new, TODAY)
                if got:
                    found[brand] = A.fix_currency(got, mine, brand)
            if found:
                total = sum(map(len, found.values()))
                send(c["email"], f"Price drop alert: {', '.join(found)}, {TODAY:%d %b %Y}",
                     f"Hello{(' ' + c['contact']) if c.get('contact') else ''},\n\n"
                     f"These prices are more than 20% below their highest level of the last 7 days.\n\n{A.text(found)}\n\n"
                     f"All {total} in the attached table. Prices in EUR at the ECB rate.\n\nEU Price Index",
                     [zipped("price-drops", A.table(found))], kind=f"alert {c['id']}")
                n += 1
                drops += total
            os.makedirs(folder, exist_ok=True)
            for p, st in states.items():                       # only after the email: a failed one is tried again
                with open(p + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(st, f, ensure_ascii=False, indent=0, sort_keys=True)
                os.replace(p + ".tmp", p)
        except Exception:
            log_error(f"alerts {c['id']}")
            failed += 1
    print(f"alerts: emails {n}, price drops {drops}, failed {failed}")
    if failed:
        raise Partly


def steps(*fs):
    """Every step runs even when an earlier one failed; the run is still marked failed at the end."""
    bad = False
    for f in fs:
        try:
            f()
        except Partly:
            bad = True
        except Exception as e:
            log_error("step")
            print(f"billing step failed ({type(e).__name__}); details in the private repository, billing/errors.log")
            bad = True
    if bad:
        raise Partly


def main(argv):
    cmd = argv[0] if argv else "cycle"
    try:
        if cmd == "intake":
            intake()
        elif cmd == "payments":
            payments()
        elif cmd == "renew":
            renew()
        elif cmd == "cycle":
            steps(intake, payments, renew)
        elif cmd == "bankcheck":
            for l in invoice_pdf.check(invoice_pdf.seller()[0]):
                print("bank details " + l)
        elif cmd == "mailtest":
            r = send(env("BILLING_TEST_TO") or "nobody@example.invalid", "EU Price Index: test email",
                     "Test email from the billing robot. Nothing to do.", kind="mailtest")
            print(f"mailtest: {r}")
        elif cmd == "monocheck":
            monocheck()
        elif cmd == "reports":
            reports(argv[1])
        elif cmd == "alerts":
            alerts(argv[1])
        elif cmd == "daily":
            steps(lambda: reports(argv[1]), lambda: alerts(argv[1]))
        elif cmd == "needs":
            needs(argv[1])
        else:
            print(__doc__)
            return 2
        status_file()
        return 0
    except Partly:
        status_file()
        print(f"billing {cmd}: some items failed; details in the private repository, billing/errors.log and events.log")
        return 1
    except Exception as e:                       # details only in the private repo, never in the public log
        log_error(cmd)
        print(f"billing {cmd}: failed ({type(e).__name__}); details in the private repository, billing/errors.log")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
