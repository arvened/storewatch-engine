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
const pick = (cron, time) =>
  cron === "*/15 * * * *" && DAILY.has(new Date(time).toISOString().slice(11, 16))
    ? { workflow: "billing-reports.yml", inputs: {} } : JOBS[cron];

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

export default {
  async scheduled(event, env, ctx) {
    const job = pick(event.cron, event.scheduledTime);
    if (!job) { console.log("no job for", event.cron); return; }
    console.log(await dispatch(env.GITHUB_TOKEN, job));
  },
  async fetch() {
    return new Response("EU Price Index clock. Starts daily collections at 02:07 and 04:47 UTC and the billing check every 15 minutes.\n",
      { headers: { "content-type": "text/plain" } });
  },
};
