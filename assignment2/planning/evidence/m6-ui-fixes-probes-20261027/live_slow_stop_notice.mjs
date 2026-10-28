// Adapted from the reviewers' live_slow_stop_probe.mjs to also sample the wake notice (R16).
// D3 end to end: Stop during the final-answer stream of the "simulate slow stop"
// double (its cancelled call takes 2 s to unwind), then ask again at once.
import { load, sleep } from "./fixB/harness.mjs";

const BASE = process.env.BASE || "http://127.0.0.1:8791/";
const STOP_AT = Number(process.argv[2] || 4500);
const rawFetch = globalThis.fetch;
const posts = [];
const fetchImpl = async (url, opts = {}) => {
  const r = await rawFetch(new URL(url, BASE), opts);
  if ((opts.method || "GET") === "POST") posts.push({ t: performance.now(), status: r.status });
  return r;
};
const { app, byId } = load({ fetchImpl });
const s = app.state;
await sleep(300);
const last = () => s.turns[s.turns.length - 1];

byId.query.value = "simulate slow stop now";
const p1 = app.send(byId.query.value);
await sleep(STOP_AT);
const answerAtStop = last().answer.length;
const stopT = performance.now();
app.stop();
await p1;
console.log(`stopped turn: "${last().view.status.textContent}" (answer chars at Stop: ${answerAtStop})`);

const statuses = new Set();
byId.query.value = "What does PEP 1 say about indentation?";
const p2 = app.send(byId.query.value);
const watch = setInterval(() => statuses.add(last().view.status.textContent.replace(/\(\d+ s\)/, "(N s)")), 50);
const notices = [];
const sentAt = performance.now();
const noticeWatch = setInterval(() => { if (!byId.notice.hidden) notices.push(Math.round(performance.now() - sentAt)); }, 50);
await p2;
clearInterval(watch);
clearInterval(noticeWatch);
console.log(`wake notice visible at (ms after the second send): ${notices.length ? `${notices[0]}..${notices[notices.length - 1]} (${notices.length} samples)` : "never"}`);
await sleep(80);
console.log("statuses seen while the second question waited:\n  " + [...statuses].join("\n  "));
console.log(`second turn: "${last().view.status.textContent}" errors: ${last().view.errors.textContent || "(none)"}`);
console.log("POST statuses (ms after Stop):", posts.map((x) => `${x.status}@${Math.round(x.t - stopT)}`).join(", "));
console.log("answer:", last().view.answer.textContent.slice(0, 100));
process.exit(0);
