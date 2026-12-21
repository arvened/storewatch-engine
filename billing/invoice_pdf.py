"""Invoice PDF (A4, one page) from the approved draft «Условия подписки и шаблон счёта» (19.12.2026).

Seller details come ONLY from environment variables (GitHub Secrets), never from this code or the data repo:
  INVOICE_NAME     "FOP Arbitman Eduard" — as the bank writes it
  INVOICE_ADDRESS  one line
  INVOICE_TAX_ID   РНОКПП
  INVOICE_BANK_SEPA / INVOICE_BANK_SWIFT  multi-line payment details copied from the bank app
"""
import os

FONT_DIRS = ["/usr/share/fonts/truetype/dejavu"]
VAT_LINE = ("VAT: not charged. The seller is a Ukrainian single-tax payer (group 3) and is not a VAT payer. "
            "Where VAT applies, the customer accounts for it under reverse charge in its country "
            "(Art. 196, Directive 2006/112/EC).")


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
    line(bank_block, 10)
    line(f"Payment reference: {inv['no']}  (please quote it, so that we can match your payment)", 10, "B")
    pdf.ln(4)
    line("By paying this invoice the customer accepts the EU Price Index subscription terms: "
         + (os.environ.get("TERMS_URL") or "https://order.eupriceindex.com/terms"), 8, h=4.2)
    pdf.output(path)
