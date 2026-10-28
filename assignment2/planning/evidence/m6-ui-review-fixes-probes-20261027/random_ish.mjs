// Times renderAnswer on the reviewers' "random-ish" line at several sizes (median of 5).
import { load } from "./fixB/harness.mjs";
const { app, document } = load({ fetchImpl: async () => new Response("{}") });
const turn = { id: "t1", index: 1, view: { root: { classList: { toggle() {} } } }, events: [], citations: [] };
const unit = "**a `b` *c* _d_ [e](https://f.g/(h)) [S1] https://i.j/k. ";
const fill = (n) => unit.repeat(Math.ceil(n / unit.length)).slice(0, n);
for (const n of [25000, 100000, 400000]) {
  const text = fill(n); const t = [];
  for (let i = 0; i < 5; i++) { const box = document.createElement("div"); const t0 = performance.now(); app.renderAnswer(box, text, turn); t.push(performance.now() - t0); }
  t.sort((a, b) => a - b);
  console.log(`N=${n}: median ${t[2].toFixed(1)} ms`);
}
