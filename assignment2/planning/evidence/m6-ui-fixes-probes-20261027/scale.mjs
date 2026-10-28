// Growth check from 100k to 400k characters (median of 7) for the highest-ratio units.
// Linear growth is about 4x; quadratic would be about 16x. Probe only.
import fs from "node:fs";
function inline(path) {
  const src = fs.readFileSync(path, "utf8");
  const block = src.slice(src.indexOf("  const URL_CHARS ="), src.indexOf("  function trailingPunctuation"));
  return new Function(block + "; return INLINE;")();
}
const pats = { base: inline(process.argv[2]), final: inline(process.argv[3]) };
const fill = (u, n) => u.repeat(Math.ceil(n / u.length)).slice(0, n);
const median = (xs) => xs.sort((a, b) => a - b)[Math.floor(xs.length / 2)];
function scan(re, text) {
  const r = new RegExp(re.source, "g"); const t0 = performance.now();
  let m; while ((m = r.exec(text)) !== null) if (m[0].length === 0) r.lastIndex++;
  return performance.now() - t0;
}
for (const [unit, prefix] of [["[W1]", "[a](https://"], ["**a **", ""], ["***S1", "aaaaaaaaaaaaaaaaaaaa"], ["**", ""], ["[a](https://x[S1", ""], ["[S1]", ""]]) {
  const row = [JSON.stringify(unit).padEnd(20)];
  for (const k of ["base", "final"]) {
    const t = { 100: [], 400: [] };
    for (let i = 0; i < 7; i++) for (const n of [100, 400]) t[n].push(scan(pats[k], prefix + fill(unit, n * 1000)));
    const a = median(t[100]), b = median(t[400]);
    row.push(`${k} 100k ${a.toFixed(2)} ms, 400k ${b.toFixed(2)} ms (x${(b / a).toFixed(1)})`);
  }
  console.log(row.join(" | "));
}
