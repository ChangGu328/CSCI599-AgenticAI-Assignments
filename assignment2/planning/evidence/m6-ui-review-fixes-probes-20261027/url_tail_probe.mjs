// Times renderAnswer on long-URL inputs aimed at the natural-end tail scan (ADR 0049).
import { load } from "./fixB/harness.mjs";
const { app, document } = load({ fetchImpl: async () => new Response("{}") });
const turn = { id: "t1", index: 1, view: { root: { classList: { toggle() {} } } }, events: [], citations: [] };
const N = Number(process.argv[2] || 100000);
const fill = (u, n = N) => u.repeat(Math.ceil(n / u.length)).slice(0, n);
const gens = {
  "one URL of N a": () => "https://" + "a".repeat(N),
  "URL 2049 a then space, repeated": () => fill("https://" + "a".repeat(2049) + " "),
  "](https:// + N a": () => "[x](https://" + "a".repeat(N),
  "](https:// + 2049 a + ' repeated": () => fill("[x](https://" + "a".repeat(2049) + "' "),
  "URL + (b) groups": () => "https://" + fill("(b)"),
  "URL + ( 199 b no close repeated": () => "https://a" + fill("(" + "b".repeat(199)),
  "](https:// + [S1 runs": () => "[x](https://" + "a".repeat(2050) + fill("[S1"),
  "2048 a + . repeated": () => fill("https://" + "a".repeat(2048) + ". "),
  "](https:// + ' + a, repeated (malformed links)": () => fill("[t](https://e.x/'a "),
  "](https:// + 2000 a + ' repeated": () => fill("[t](https://" + "a".repeat(2000) + "'x "),
  "](https:// + (b) groups no close": () => "[t](https://" + fill("(b)"),
};
let worst = 0;
for (const [name, gen] of Object.entries(gens)) {
  const text = gen();
  const box = document.createElement("div");
  const t0 = performance.now();
  app.renderAnswer(box, text, turn);
  const ms = performance.now() - t0;
  worst = Math.max(worst, ms);
  console.log(name.padEnd(40), ms.toFixed(1).padStart(8));
}
console.log(`worst single measurement: ${worst.toFixed(1)} ms`);
