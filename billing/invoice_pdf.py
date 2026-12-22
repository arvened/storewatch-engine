"""Invoice PDF (A4, one page) from the approved draft «Условия подписки и шаблон счёта» (19.12.2026).

Seller details come ONLY from environment variables (GitHub Secrets), never from this code or the data repo:
  INVOICE_NAME     "FOP Arbitman Eduard" — as the bank writes it
  INVOICE_ADDRESS  one line
  INVOICE_TAX_ID   РНОКПП
  INVOICE_BANK_SEPA / INVOICE_BANK_SWIFT  multi-line payment details copied from the bank app
"""
import os, re

FONT_DIRS = ["/usr/share/fonts/truetype/dejavu"]
VAT_LINE = ("VAT: not charged. The seller is a Ukrainian single-tax payer (group 3) and is not a VAT payer. "
            "Where VAT applies, the customer accounts for it under reverse charge in its country "
            "(Art. 196, Directive 2006/112/EC).")


IBAN_RE = re.compile(r"\b([A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,8}(?:[ ]?[A-Z0-9]{1,4})?)\b")
BIC_RE = re.compile(r"\b([A-Z]{4}[A-Z]{2}[A-Z0-9]{2}(?:[A-Z0-9]{3})?)\b")
LBL = {   # labels as banks write them (EN / UA / RU); "address" and "bank" are checked before "beneficiary"
    "address": r"((beneficiary|receiver|recipient)'?s? address|address of (the )?(beneficiary|receiver)|адреса отримувача|адреса одержувача|адрес получателя|address|адреса|адрес)",
    "bank": r"((beneficiary|receiver)'?s? bank|bank of (the )?(beneficiary|receiver)|банк отримувача|банк одержувача|банк получателя|bank name)",
    "beneficiary": r"(beneficiary name|receiver name|recipient name|name of (the )?(beneficiary|receiver)|beneficiary|receiver|recipient|отримувач|одержувач|получатель|назва отримувача)",
    "bic": r"(swift ?/ ?bic|swift code|bic code|swift|bic|код swift)",
    "intermediary": r"(intermediary|correspondent|банк-посередник|банк-кореспондент|банк посередник|корреспондент)",
}


def parse_bank(text, prefer=None):
    """Pull IBAN, BIC, beneficiary, address and bank out of the details pasted from the bank app.
    prefer="UA": when the text holds several accounts (a monobank text has a SEPA account and the Ukrainian
    account for SWIFT), take the IBAN and BIC of that country, and the name and address written nearest to it.
    A BIC written after an intermediary/correspondent bank is never taken."""
    lines = [l.strip() for l in (text or "").splitlines()]
    ibans, bics, fields = [], [], {"beneficiary": [], "address": [], "bank": []}
    inter = False
    for i, l in enumerate(lines):
        low, up = l.lower(), l.upper()
        for m in IBAN_RE.finditer(up):
            ibans.append((i, re.sub(r"\s+", " ", m.group(1)).strip()))
        if re.search(LBL["intermediary"], low):
            inter = True
        for key in ("address", "bank", "bic", "beneficiary"):
            mm = re.match(r"^\s*[-•*]?\s*" + LBL[key] + r"\s*(\(.*?\))?\s*[:：\-–]?\s*(.*)$", low)
            if not mm:
                continue
            tail = mm.group(mm.lastindex) or ""
            val = l[len(l) - len(tail):].strip() if tail else ""
            j = i
            if not val:   # value on the next non-empty line
                j = next((k for k in range(i + 1, len(lines)) if lines[k]), i)
                val = lines[j] if j != i else ""
            if key == "bic":
                bb = BIC_RE.search(val.upper())
                if bb and not inter:
                    bics.append((j, bb.group(1)))
            elif val and not (key == "beneficiary" and inter) and not IBAN_RE.fullmatch(val.upper().strip()):
                fields[key].append((j, val.strip(" ;,")))
            break
        else:
            bb = BIC_RE.fullmatch(up.strip())
            if bb and not inter:
                bics.append((i, bb.group(1)))
    out = {"iban": "", "bic": "", "beneficiary": "", "address": "", "bank": ""}
    if not ibans:
        return out
    pick = next((x for x in ibans if prefer and x[1].startswith(prefer)), ibans[0])
    out["iban"], at = pick[1], pick[0]
    near = lambda c: min(c, key=lambda x: (abs(x[0] - at), x[0] < at))[1] if c else ""
    cand = [x for x in bics if prefer and x[1][4:6] == prefer] or bics
    out["bic"] = near(cand)
    for k in fields:
        out[k] = near(fields[k])
    return out


def seller():
    s = {k: (os.environ.get(f"INVOICE_{k}") or "").strip() for k in ("NAME", "ADDRESS", "TAX_ID", "BANK_SEPA", "BANK_SWIFT")}
    missing = [k for k in ("NAME", "ADDRESS", "TAX_ID") if not s[k]]
    if not (s["BANK_SEPA"] or s["BANK_SWIFT"]):
        missing.append("BANK_SEPA or BANK_SWIFT")
    return s, missing


def _font(pdf):
    for d in FONT_DIRS:
        reg, bold = os.path.join(d, "DejaVuSans.ttf"), os.path.join(d, "DejaVuSans-Bold.ttf")
        if os.path.exists(reg) and os.path.exists(bold):
            pdf.add_font("U", "", reg)
            pdf.add_font("U", "B", bold)
            return "U", False
    return "Helvetica", True


def _safe(t, latin):
    if not latin:
        return t
    return (t or "").encode("latin-1", "replace").decode("latin-1")


def payment_blocks(s):
    """[(title, [(label, value)])]: SEPA (from the EU/EEA) and SWIFT, only the fields found."""
    blocks = []
    if s["BANK_SEPA"]:
        p = parse_bank(s["BANK_SEPA"])
        f = [("IBAN", p["iban"]), ("BIC", p["bic"]), ("Beneficiary", p["beneficiary"] or s["NAME"])]
        blocks.append(("SEPA transfer (from the EU/EEA)", [x for x in f if x[1]]))
    if s["BANK_SWIFT"]:
        p = parse_bank(s["BANK_SWIFT"], prefer="UA")     # the FOP's own account in Ukraine
        f = [("IBAN", p["iban"]), ("SWIFT/BIC", p["bic"]), ("Beneficiary", p["beneficiary"] or s["NAME"]),
             ("Beneficiary address", p["address"]), ("Bank", p["bank"])]
        blocks.append(("SWIFT transfer", [x for x in f if x[1]]))
    return blocks


def check(s):
    """Which fields were found in each pasted block (names only, never values)."""
    res = []
    for name in ("BANK_SEPA", "BANK_SWIFT"):
        if not s[name]:
            res.append(f"{name}: empty")
            continue
        p = parse_bank(s[name], prefer="UA" if name == "BANK_SWIFT" else None)
        need = ["iban", "bic", "beneficiary"] + (["address"] if name == "BANK_SWIFT" else [])
        part = []
        for k in need:
            if p[k]:
                part.append(f"{k} ok")
            elif k == "beneficiary" and s["NAME"]:
                part.append("beneficiary from INVOICE_NAME")
            else:
                part.append(f"{k} NOT FOUND")
        if name == "BANK_SWIFT" and p["iban"] and not p["iban"].startswith("UA"):
            part.append("WARNING: no Ukrainian IBAN found")
        res.append(f"{name}: " + ", ".join(part))
    return res


def make(path, inv, client, bank_block, s):
    """inv: {no, date, due, period, plan_label, plan_desc, amount, currency}; client: order fields."""
    from fpdf import FPDF          # only the invoice job installs fpdf2; the weekly report job does not need it
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(True, 15)
    pdf.add_page()
    f, latin = _font(pdf)
    T = lambda t: _safe(str(t), latin)

    def line(t, size=10, style="", h=5.2):
        pdf.set_font(f, style, size)
        pdf.multi_cell(0, h, T(t), new_x="LMARGIN", new_y="NEXT")

    line(f"INVOICE No. {inv['no']}", 16, "B", 8)
    line(f"Date: {inv['date']}  ·  Due date: {inv['due']}")
    pdf.ln(4)
    w = (pdf.w - pdf.l_margin - pdf.r_margin) / 2
    pdf.set_font(f, "B", 10)
    pdf.cell(w, 6, "Seller")
    pdf.cell(w, 6, "Buyer", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(f, "", 10)
    left = [s["NAME"], s["ADDRESS"], f"Tax ID: {s['TAX_ID']}", "partners@eupriceindex.com"]
    vat = client.get("vat") or ""
    right = [client["company"], client.get("address") or "", client.get("country") or "",
             f"VAT No.: {vat}" if vat else "", client["email"]]
    y0 = pdf.get_y()
    pdf.multi_cell(w - 4, 5, T("\n".join(x for x in left if x)))
    y1 = pdf.get_y()
    pdf.set_xy(pdf.l_margin + w, y0)
    pdf.multi_cell(w, 5, T("\n".join(x for x in right if x)))
    pdf.set_y(max(y1, pdf.get_y()) + 6)

    cols = [86, 44, 12, 20, 20]
    pdf.set_font(f, "B", 9)
    for c, t in zip(cols, ["Description", "Period", "Qty", "Price", "Amount"]):
        pdf.cell(c, 7, t, border="B")
    pdf.ln()
    pdf.set_font(f, "", 9)
    cur = "€" if inv["currency"] == "EUR" else inv["currency"] + " "
    cur = T(cur)
    amt = f"{inv['amount']:.2f}"
    y = pdf.get_y()
    pdf.multi_cell(cols[0], 5, T(f"EU Price Index, {inv['plan_label']} plan: {inv['plan_desc']}"))
    y2 = pdf.get_y()
    pdf.set_xy(pdf.l_margin + cols[0], y)
    pdf.multi_cell(cols[1], 5, T(inv["period"]))
    y2 = max(y2, pdf.get_y())
    x = pdf.l_margin + cols[0] + cols[1]
    for c, t in zip(cols[2:], ["1", cur + amt, cur + amt]):
        pdf.set_xy(x, y)
        pdf.cell(c, 5, t)
        x += c
    pdf.set_y(y2 + 3)
    line(f"Total due: {cur}{amt}", 12, "B", 7)
    pdf.ln(2)
    line(VAT_LINE, 8, h=4.2)
    pdf.ln(4)
    line(f"Payment by bank transfer ({inv['currency']})", 11, "B", 6)
    for title, fields in payment_blocks(s):
        line(title, 10, "B")
        line("\n".join(f"{k}: {v}" for k, v in fields), 10)
        pdf.ln(2)
    line(f"Payment reference: {inv['no']}", 10, "B")
    pdf.ln(4)
    line("By paying this invoice the customer accepts the EU Price Index subscription terms: "
         + (os.environ.get("TERMS_URL") or "https://eupriceindex.com/terms/"), 8, h=4.2)
    pdf.output(path)
