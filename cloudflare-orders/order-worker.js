// EU Price Index order form (decision 21.12.2026, 11:53). Deployed by .github/workflows/orders-worker.yml.
//   GET  /        the order form (no scripts, no cookies, no outside resources)
//   GET  /terms   subscription terms
//   POST /order   saves the order as billing/inbox/<id>.json in the PRIVATE data repo; billing.yml makes the invoice.
// Secrets (set by the deploy workflow, never in code): GITHUB_TOKEN (contents write on the data repo),
// PROVIDER (seller name and address for the terms page). Vars: DATA_REPO, GOVERNING_LAW (empty = line left out).

const PLANS = {
  brand: ["Brand", 199, "1 brand, all countries we track, weekly report and table"],
  portfolio: ["Portfolio", 399, "up to 3 brands, weekly reports, email alert when a price drops more than 20%"],
  distributor: ["Distributor", 599, "up to 10 brands, everything above, full export of all offers"],
};
const COUNTRIES = ("AT Austria|BE Belgium|BG Bulgaria|HR Croatia|CY Cyprus|CZ Czechia|DK Denmark|EE Estonia|FI Finland|" +
  "FR France|DE Germany|GR Greece|HU Hungary|IE Ireland|IT Italy|LV Latvia|LT Lithuania|LU Luxembourg|MT Malta|" +
  "NL Netherlands|PL Poland|PT Portugal|RO Romania|SK Slovakia|SI Slovenia|ES Spain|SE Sweden|NO Norway|CH Switzerland|" +
  "GB United Kingdom|IS Iceland|LI Liechtenstein|US United States|CA Canada|MX Mexico|BR Brazil|AU Australia|" +
  "JP Japan|KR South Korea|CN China|IN India|TR Turkey|AE United Arab Emirates|IL Israel|UA Ukraine").split("|")
  .map((x) => [x.slice(0, 2), x.slice(3)]);

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const CSS = `body{font:16px/1.5 -apple-system,Segoe UI,Roboto,Arial,sans-serif;max-width:640px;margin:0 auto;padding:18px;color:#1d1d1f}
h1{font-size:24px}label{display:block;margin:14px 0 4px;font-weight:600}input,select,textarea{width:100%;box-sizing:border-box;
font:inherit;padding:9px;border:1px solid #bbb;border-radius:8px}.r label{font-weight:400;display:flex;gap:8px;align-items:flex-start}
.r input{width:auto;margin-top:5px}button{margin-top:20px;font:inherit;font-weight:600;padding:12px 18px;border:0;border-radius:8px;
background:#0a5cd5;color:#fff;width:100%}.m{color:#666;font-size:14px}.hp{position:absolute;left:-9999px}`;

function page(title, body, status = 200) {
  return new Response(`<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>${esc(title)}</title><style>${CSS}</style></head><body>${body}</body></html>`,
    { status, headers: { "content-type": "text/html; charset=utf-8", "x-frame-options": "DENY",
      "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'" } });
}

function form(err = "") {
  const plans = Object.entries(PLANS).map(([k, [n, p, d]], i) =>
    `<label><input type="radio" name="plan" value="${k}"${i === 0 ? " checked" : ""}> <span><b>${n}, €${p} per month</b><br><span class="m">${d}</span></span></label>`).join("");
  const cc = COUNTRIES.map(([c, n]) => `<option value="${c}">${esc(n)}</option>`).join("");
  return page("Order: EU Price Index", `<h1>Order a plan</h1>
<p class="m">You get an invoice by email. Weekly reports start on the Monday after payment. Cancel any time.</p>
${err ? `<p style="color:#b00020"><b>${esc(err)}</b></p>` : ""}
<form method="post" action="/order">
<div class="r">${plans}</div>
<label for="b">Brand name(s)</label><input id="b" name="brands" required maxlength="400" placeholder="One brand, or several separated by commas">
<label for="co">Company legal name</label><input id="co" name="company" required maxlength="200">
<label for="cc">Company country</label><select id="cc" name="country" required><option value="">Choose</option>${cc}</select>
<label for="a">Company address</label><input id="a" name="address" required maxlength="300">
<label for="v">VAT number (EU companies)</label><input id="v" name="vat" maxlength="30">
<label for="e">Email for invoices and reports</label><input id="e" name="email" type="email" required maxlength="120">
<label for="n">Your name</label><input id="n" name="contact" maxlength="80">
<label for="c">Countries to watch (optional)</label><input id="c" name="countries" maxlength="200" placeholder="Empty = all countries we track, or e.g. DE, FR, PL">
<label for="x">Anything we should know (optional)</label><textarea id="x" name="note" rows="3" maxlength="500"></textarea>
<div class="hp" aria-hidden="true"><label>Website<input name="website" tabindex="-1" autocomplete="off"></label></div>
<input type="hidden" name="t" value="${Date.now()}">
<div class="r"><label><input type="checkbox" name="terms" value="yes" required> <span>I accept the <a href="/terms">subscription terms</a>.</span></label></div>
<button type="submit">Send order</button></form>
<p class="m">We use your details only to send invoices and reports. No cookies on this page.</p>`);
}

function terms(env) {
  const law = (env.GOVERNING_LAW || "").trim();
  const provider = (env.PROVIDER || "").trim();
  const items = [
    ["Service", "EU Price Index reads the public prices of online shops and sends the customer a weekly report on its brand: coverage, price gaps between shops for the same product, price levels by country, discounting and changes since last week, plus a table of every offer."],
    ["Plans and prices", "Brand: 1 brand, €199 per month. Portfolio: up to 3 brands and email alerts, €399 per month. Distributor: up to 10 brands and full export, €599 per month."],
    ["Payment", "Monthly in advance by bank transfer against our invoice, due within 7 days. The first report remains free."],
    ["Taxes", "Prices exclude VAT. The provider is a Ukrainian sole proprietor on the simplified tax system and is not a VAT payer. Where VAT applies, the customer accounts for it under the reverse-charge rules of its country."],
    ["Start and cancellation", "The subscription starts on the Monday after the first payment. The customer can cancel at any time by email to partners@eupriceindex.com; the paid month runs to its end and is not refunded. No minimum term."],
    ["Data", "Reports use only prices that any visitor can see. We never log in to shops, never bypass bot protection and respect robots.txt. Each report shows the date the data was read."],
    ["Use of reports", "The report shows where products stand. Pricing decisions stay with the customer, within EU competition law: a brand may not set or enforce resale prices. We give no advice on pressuring resellers."],
    ["Accuracy", "We check product matching by barcode or by name and pack size, but cannot guarantee that every price is complete or correct. Our liability is limited to the fees paid for the current month."],
    ["Customer data", "We keep only the contact details needed to send reports and invoices, and never share them."],
    ["Acceptance", "Payment of the first invoice means acceptance of these terms. We give 30 days' notice by email of any change."],
  ];
  if (provider || law) items.push(["Provider and law", [provider, law ? `Governing law: ${law}.` : ""].filter(Boolean).join(". ")]);
  return page("Subscription terms: EU Price Index", `<h1>Subscription terms</h1><ol>${items.map(([h, t]) =>
    `<li><b>${esc(h)}.</b> ${esc(t)}</li>`).join("")}</ol><p class="m">Contact: partners@eupriceindex.com · eupriceindex.com</p>`);
}

const b64 = (s) => btoa(String.fromCharCode(...new TextEncoder().encode(s)));

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (request.method === "GET" && (url.pathname === "/" || url.pathname === "/order")) return form();
    if (request.method === "GET" && url.pathname === "/terms") return terms(env);
    if (request.method !== "POST" || url.pathname !== "/order") return page("Not found", "<p>Not found.</p>", 404);

    const len = Number(request.headers.get("content-length") || 0);
    if (len > 8000) return form("The form is too long.");
    const f = await request.formData();
    const v = (k, n = 200) => String(f.get(k) || "").replace(/[\u0000-\u001f<>]/g, " ").trim().slice(0, n);
    // bots: hidden field filled, or the form sent in under 3 seconds -> quiet "thank you", nothing saved
    const t = Number(f.get("t") || 0);
    if (v("website") || !t || Date.now() - t < 3000) return page("Thank you", "<h1>Thank you</h1><p>We have your order.</p>");
    const o = {
      received_at: new Date().toISOString(), plan: v("plan", 20), brands: v("brands", 400), company: v("company"),
      country: v("country", 2).toUpperCase(), address: v("address", 300), vat: v("vat", 30), email: v("email", 120),
      contact: v("contact", 80), countries: v("countries"), note: v("note", 500), terms_accepted: f.get("terms") === "yes",
      from_country: request.cf?.country || "",
    };
    if (!PLANS[o.plan] || !o.brands || !o.company || !o.address || !/^[A-Z]{2}$/.test(o.country)
        || !/^[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}$/.test(o.email) || !o.terms_accepted) {
      return form("Please fill in every required field and accept the terms.");
    }
    // simple limit: 5 orders per hour per visitor address (Cloudflare cache, nothing stored about the visitor)
    const ip = request.headers.get("cf-connecting-ip") || "x";
    const ck = new Request(`https://limit.invalid/${await sha(ip + new Date().toISOString().slice(0, 13))}`);
    const hit = await caches.default.match(ck);
    const n = hit ? Number(await hit.text()) : 0;
    if (n >= 5) return form("Too many orders from your network in one hour. Please email partners@eupriceindex.com.");
    ctx.waitUntil(caches.default.put(ck, new Response(String(n + 1), { headers: { "cache-control": "max-age=3600" } })));

    const id = `${o.received_at.replace(/[-:.TZ]/g, "").slice(0, 14)}-${crypto.randomUUID().slice(0, 8)}`;
    const repo = env.DATA_REPO || "arvened/storewatch-data";
    const r = await fetch(`https://api.github.com/repos/${repo}/contents/billing/inbox/${id}.json`, {
      method: "PUT",
      headers: { authorization: `Bearer ${env.GITHUB_TOKEN}`, "user-agent": "eupriceindex-orders", accept: "application/vnd.github+json" },
      body: JSON.stringify({ message: `billing: new order ${id}`, content: b64(JSON.stringify(o, null, 1)) }),
    });
    if (!r.ok) return form("Sorry, the order could not be saved. Please try again or email partners@eupriceindex.com.");
    return page("Thank you", `<h1>Thank you</h1><p>We have your order for the <b>${esc(PLANS[o.plan][0])}</b> plan.
The invoice comes to <b>${esc(o.email)}</b> within a few hours. Your weekly reports start on the Monday after payment.</p>
<p class="m">Questions: partners@eupriceindex.com</p>`);
  },
};

async function sha(s) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return [...new Uint8Array(d)].slice(0, 12).map((b) => b.toString(16).padStart(2, "0")).join("");
}

