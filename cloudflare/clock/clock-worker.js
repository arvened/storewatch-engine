// EU Price Index clock: starts the daily collections on time.
// GitHub's own schedule is often hours late or skipped under load (05-06.12.2026);
// a manual start ("workflow_dispatch") is not. This Worker sends that start on a
// Cloudflare cron. GitHub's schedules stay as a backup; with auto=1 every run skips
// niches/markets already collected today, so nothing is collected twice.
//
// Secret GITHUB_TOKEN: fine-grained token, ONLY repository storewatch-engine,
// permission "Actions: Read and write" (it can start workflows, nothing else).
const REPO = "arvened/storewatch-engine";
const JOBS = {
  "7 2 * * *":  { workflow: "collect-all.yml",    inputs: { mode: "run", auto: "1" } },
  "47 4 * * *": { workflow: "coffee-markets.yml", inputs: { auto: "1" } },
  // orders from order.eupriceindex.com get their invoice within ~15 minutes, day and night (24.12.2026)
  "*/15 * * * *": { workflow: "billing.yml", inputs: {} },
};
// Client reports and price-drop alerts: after the nightly collection, and again after its backup run (UTC).
// They take the place of that quarter hour's billing check, because both jobs write to the same private folder.
const DAILY = new Set(["10:15", "13:15"]);
// Precivista, Americas collection (26.12.2026: GitHub's 06:17 schedule did not start it on its first day).
// Started from the quarter-hour cron, so no new Cloudflare cron is needed: 06:15 UTC the night start,
// 09:45 UTC a backup. auto=1: niches already collected today are skipped, so a second start collects nothing twice.
const AMERICAS = new Set(["06:15", "09:45"]);
const pick = (cron, time) => {
  if (cron === "*/15 * * * *") {
    const hm = new Date(time).toISOString().slice(11, 16);
    if (DAILY.has(hm)) return { workflow: "billing-reports.yml", inputs: {} };
    if (AMERICAS.has(hm)) return { workflow: "collect-americas.yml", inputs: { mode: "run", auto: "1" } };
  }
  return JOBS[cron];
};

async function dispatch(token, job) {
  const r = await fetch(`https://api.github.com/repos/${REPO}/actions/workflows/${job.workflow}/dispatches`, {
    method: "POST",
    headers: {
      "Authorization": `Bearer ${token}`,
      "Accept": "application/vnd.github+json",
      "User-Agent": "eupriceindex-clock",
      "X-GitHub-Api-Version": "2022-11-28",
    },
    body: JSON.stringify({ ref: "main", inputs: job.inputs }),
  });
  return `${job.workflow}: HTTP ${r.status}`;   // 204 = started
}

// /status: one small public summary of today's runs for the archive-control routine (26.12.2026).
// The routine used to read GitHub's API without a token and ran into its limit of 60 requests an hour
// on shared cloud addresses. Here the Worker asks GitHub with its own token and keeps the answer 5 minutes.
// Only what GitHub already shows publicly for this public repository: run state and job counts, no niche codes.
const WATCH = { eu: "collect-all.yml", americas: "collect-americas.yml", history_r2: "history-r2.yml" };

async function gh(token, path) {
  const r = await fetch(`https://api.github.com/repos/${REPO}/${path}`, {
    headers: {
      "Authorization": `Bearer ${token}`,
      "Accept": "application/vnd.github+json",
      "User-Agent": "eupriceindex-clock",
      "X-GitHub-Api-Version": "2022-11-28",
    },
  });
  if (!r.ok) throw new Error(`${path.split("?")[0]}: HTTP ${r.status}`);
  return r.json();
}

async function runSummary(token, workflow, today) {
  const runs = (await gh(token, `actions/workflows/${workflow}/runs?per_page=10`)).workflow_runs || [];
  const todays = runs.filter((x) => (x.created_at || "").slice(0, 10) === today);
  const pick = (x) => x && {
    id: x.id, event: x.event, status: x.status, conclusion: x.conclusion,
    created_at: x.created_at, updated_at: x.updated_at, html_url: x.html_url,
  };
  const last = todays[0];
  const out = { today: todays.length, runs_today: todays.map(pick), last: pick(last || runs[0]) || null };
  if (last) {
    const jobs = (await gh(token, `actions/runs/${last.id}/jobs?per_page=100`)).jobs || [];
    const n = { success: 0, failure: 0, cancelled: 0, in_progress: 0, queued: 0, other: 0 };
    for (const j of jobs) {
      if (j.status === "completed") n[j.conclusion in n ? j.conclusion : "other"]++;
      else n[j.status in n ? j.status : "other"]++;
    }
    out.last_jobs = n;
  }
  return out;
}

async function status(env) {
  const today = new Date().toISOString().slice(0, 10);
  const body = { at: new Date().toISOString(), day_utc: today };
  for (const [k, wf] of Object.entries(WATCH)) {
    try { body[k] = await runSummary(env.GITHUB_TOKEN, wf, today); }
    catch (e) { body[k] = { error: String(e.message || e) }; }
  }
  return body;
}

export default {
  async scheduled(event, env, ctx) {
    const job = pick(event.cron, event.scheduledTime);
    if (!job) { console.log("no job for", event.cron); return; }
    console.log(await dispatch(env.GITHUB_TOKEN, job));
  },
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (url.pathname === "/status") {
      const cache = caches.default;
      const key = new Request(`${url.origin}/status`);
      const hit = await cache.match(key);
      if (hit) return hit;
      const res = new Response(JSON.stringify(await status(env), null, 1), {
        headers: { "content-type": "application/json; charset=utf-8", "cache-control": "public, max-age=300" },
      });
      ctx.waitUntil(cache.put(key, res.clone()));
      return res;
    }
    return new Response("EU Price Index clock. Starts daily collections at 02:07 and 04:47 UTC, the Americas collection at 06:15 UTC (backup 09:45), and the billing check every 15 minutes. Today's runs: /status\n",
      { headers: { "content-type": "text/plain" } });
  },
};
