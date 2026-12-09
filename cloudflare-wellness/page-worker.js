// Cloudflare Worker: serves a public price page (18+ wellness; pet food with NOINDEX="0") from the PRIVATE data repo.
//   /            -> <PAGE_DIR>/index.html
//   /index.json  -> <PAGE_DIR>/index.json  (aggregates only: medians per category and country)
// The page itself is rebuilt daily by "Radar adult" in storewatch-data; nothing to redeploy here.
// Secret GITHUB_TOKEN: read-only token for the data repository (same as eupriceindex-feeds).
const FILES = { "/": ["index.html", "text/html; charset=utf-8"],
                "/index.html": ["index.html", "text/html; charset=utf-8"],
                "/index.json": ["index.json", "application/json; charset=utf-8"] };
const CACHE_SECONDS = 3600;

export default {
  async fetch(request, env, ctx) {
    if (request.method !== "GET" && request.method !== "HEAD") {
      return new Response("Method not allowed", { status: 405 });
    }
    const url = new URL(request.url);
    if (url.pathname === "/robots.txt") {
      const body = env.NOINDEX === "0" ? "User-agent: *\nAllow: /\n" : "User-agent: *\nDisallow: /\n";
      return new Response(body, { headers: { "Content-Type": "text/plain; charset=utf-8" } });
    }
    const f = FILES[url.pathname];
    if (!f) return new Response("Not found", { status: 404 });
    if (!env.GITHUB_TOKEN) return new Response("Not configured", { status: 503 });

    const cache = caches.default;
    const key = new Request(url.origin + url.pathname, { method: "GET" });
    const hit = await cache.match(key);
    if (hit) return request.method === "HEAD" ? new Response(null, hit) : hit;

    const repo = env.DATA_REPO || "arvened/storewatch-data";
    const gh = await fetch(`https://api.github.com/repos/${repo}/contents/${env.PAGE_DIR}/${f[0]}`, {
      headers: { Authorization: `Bearer ${env.GITHUB_TOKEN}`, Accept: "application/vnd.github.raw+json",
                 "User-Agent": "eupriceindex-wellness", "X-GitHub-Api-Version": "2022-11-28" },
    });
    if (!gh.ok) return new Response("Temporarily unavailable", { status: gh.status === 404 ? 404 : 502 });

    const headers = { "Content-Type": f[1], "Cache-Control": `public, max-age=${CACHE_SECONDS}`,
                      "X-Content-Type-Options": "nosniff" };
    if (env.NOINDEX !== "0") headers["X-Robots-Tag"] = "noindex";   // 18+ page: noindex; NOINDEX="0" = indexable
    if (f[0] === "index.json") headers["Access-Control-Allow-Origin"] = "*";
    const res = new Response(await gh.text(), { headers });
    ctx.waitUntil(cache.put(key, res.clone()));
    return request.method === "HEAD" ? new Response(null, res) : res;
  },
};
