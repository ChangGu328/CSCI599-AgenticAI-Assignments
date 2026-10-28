// Median renderAnswer time for many short lines: quote lines vs plain paragraph lines.
import { load } from "./fixB/harness.mjs";
const { app, document } = load({ fetchImpl: async () => new Response("{}") });
const turn = { id: "t1", index: 1, view: { root: { classList: { toggle() {} } } }, events: [], citations: [] };
const fill = (u, n) => u.repeat(Math.ceil(n / u.length)).slice(0, n);
for (const [name, unit] of [["> a lines", "> a\n"], ["plain a lines", "a\n"], ["| a | b | rows", "| a | b |\n"]]) {
  const row = [];
  for (const n of [25000, 100000, 400000]) {
    const t = [];
    for (let i = 0; i < 5; i++) { const box = document.createElement("div"); const t0 = performance.now(); app.renderAnswer(box, fill(unit, n), turn); t.push(performance.now() - t0); }
    t.sort((a, b) => a - b); row.push(`${n / 1000}k ${t[2].toFixed(1)} ms`);
  }
  console.log(`${name.padEnd(16)} ${row.join(" | ")}`);
}
