// Times the INLINE regex and renderAnswer on 100k-character inputs aimed at the R13
// closer lookbehind and the R14 link URL class (brackets, quotes, apostrophes, and
// angle brackets are now allowed in a Markdown link's URL). Probe only.
import fs from "node:fs";
import { load } from "./fixB/harness.mjs";

const SRC = fs.readFileSync(process.env.APP_JS, "utf8");
const block = SRC.slice(SRC.indexOf("  const URL_CHARS ="), SRC.indexOf("  function trailingPunctuation"));
const { INLINE } = new Function(block + "; return { INLINE };")();
const N = Number(process.argv[2] || 100000);
const fill = (unit, n = N) => unit.repeat(Math.ceil(n / unit.length)).slice(0, n);
const gens = {
  "[a](https:// + ] run": () => "[a](https://" + fill("]"),
  "[a](https:// + [ run": () => "[a](https://" + fill("["),
  "[a](https://x[ repeated": () => fill("[a](https://x["),
  "[a](https://x[b](c) repeated": () => fill("[a](https://x[b](c)"),
  "[a](https://x[b](c) after one opener": () => "[a](https://x" + fill("[b](c)"),
  "[a](https://x[b](https://c) repeated": () => fill("[a](https://x[b](https://c)"),
  "[a](https://' run": () => "[a](https://" + fill("'"),
  "[a](https://\" run": () => "[a](https://" + fill('"'),
  "[a](https://< run": () => "[a](https://" + fill("<"),
  "[a](https://x'] repeated": () => fill("[a](https://x']"),
  "[a](https:// + (b] x many": () => "[a](https://" + fill("(b]"),
  "[a](https:// + 2049 [ repeated": () => fill("[a](https://" + "[".repeat(2049) + " "),
  "[a](https:// + ([200]) x many no )": () => fill("[a](https://" + ("(" + "[".repeat(200) + ")").repeat(20) + "x"),
  "** + space + ** run": () => fill("**a **"),
  "**a + space** run": () => fill("**a b **"),
  "*** + space + *** run": () => fill("***a ***"),
  "**kwargs and **x run": () => fill("**kwargs and "),
  "bare URL 2049 a then .": () => fill("https://" + "a".repeat(2049) + ". "),
  "[a](https:// + [S1 run": () => "[a](https://" + fill("[S1"),
  "[a](https:// + [S1234 run": () => "[a](https://" + fill("[S1234"),
  "[a](https:// + [W1] run": () => "[a](https://" + fill("[W1]"),
  "[a](https://x[S1]) repeated": () => fill("[a](https://x[S1])"),
  "[a](https://x[S1 repeated": () => fill("[a](https://x[S1"),
};
function time(fn) {
  const t0 = performance.now();
  fn();
  return performance.now() - t0;
}
const { app, document } = load({ fetchImpl: async () => new Response("{}") });
const turn = { id: "t1", index: 1, view: { root: { classList: { toggle() {} } } }, events: [], citations: [] };
console.log(`N=${N} (characters per input); times in ms`);
console.log("case".padEnd(44), "INLINE".padStart(8), "render".padStart(8));
let worst = 0;
for (const [name, gen] of Object.entries(gens)) {
  const text = gen();
  const tInline = time(() => {
    const re = new RegExp(INLINE.source, "g");
    let m;
    while ((m = re.exec(text)) !== null) if (m[0].length === 0) re.lastIndex++;
  });
  const box = document.createElement("div");
  const tRender = time(() => app.renderAnswer(box, text, turn));
  worst = Math.max(worst, tInline, tRender);
  console.log(name.padEnd(44), tInline.toFixed(1).padStart(8), tRender.toFixed(1).padStart(8));
}
console.log(`worst single measurement: ${worst.toFixed(1)} ms`);
