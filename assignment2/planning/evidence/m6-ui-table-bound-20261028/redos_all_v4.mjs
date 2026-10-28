// Adapted from the reviewers' redos_all.mjs for the ADR 0049 page: the heading literal
// is now the HEADING constant, and the new block patterns and inputs are added.
// v4: the inline block starts at MARKER_KINDS when app.js has it (generic H), and wide,
// over-bound, ragged, and full-width pipe tables are added (review of 416dca7, finding 1).
// Times every regex in app.js (taken from the file, not retyped) on 100k-character
// adversarial inputs, alone and through the real renderAnswer in the DOM shim.
import fs from "node:fs";
import { load } from "./fixB/harness.mjs";

const SRC = fs.readFileSync(process.env.APP_JS, "utf8");
const blockStart = SRC.includes("  const MARKER_KINDS =") ? SRC.indexOf("  const MARKER_KINDS =") : SRC.indexOf("  const URL_CHARS =");
const block = SRC.slice(blockStart, SRC.indexOf("  function trailingPunctuation"));
const { INLINE } = new Function(block + "; return { INLINE };")();
const BULLET = new Function(SRC.slice(SRC.indexOf("  const BULLET ="), SRC.indexOf("  function indentOf")) + "; return BULLET;")();
const literal = (needle) => {
  const i = SRC.indexOf(needle);
  if (i < 0) throw new Error("missing " + needle);
  return needle;
};
const others = {
  safeUrl: new Function(`return ${literal("/^https?:\\/\\//i")};`)(),
  crlf: new Function(`return ${literal("/\\r\\n?/g")};`)(),
  tab: new Function(`return ${literal("/\\t/g")};`)(),
  notes: new Function(`return ${literal("/^Notes:\\s*$/")};`)(),
  ...new Function(SRC.slice(SRC.indexOf("  const HEADING ="), SRC.indexOf("  // Cells of a pipe-table row")) + "; return { HEADING, RULE, SETEXT, QUOTE, DELIMITER_CELL };")(),
  indent: new Function(`return ${literal("/^\\s+/")};`)(),
};
const alts = INLINE.source.split("|(?=").length; // informational
const N = Number(process.argv[2] || 100000);
const fill = (unit, n = N) => unit.repeat(Math.ceil(n / unit.length)).slice(0, n);
const gens = {
  "[ run": () => fill("["),
  "[a run + ]": () => fill("[a ") + "]",
  "[a](https://a run": () => fill("[a](https://a"),
  "[500 a](https:// + 2049 a, repeated": () => fill("[" + "a".repeat(499) + "](https://" + "a".repeat(2049) + " "),
  "[a](https://( + 199 b repeated": () => fill("[a](https://(" + "b".repeat(199)),
  "[a](https://x(y) repeated no close": () => fill("[a](https://x(y)"),
  "[a](https:// + (b) x 3000": () => "[a](https://" + fill("(b)", N - 20),
  "[a](https:// + (200b) x many no )": () => fill("[a](https://" + ("(" + "b".repeat(200) + ")").repeat(20) + "x"),
  "url + (199 b repeated": () => fill("https://a(" + "b".repeat(199)),
  "url + ((": () => "https://a" + fill("("),
  "url + (a run": () => "https://a" + fill("(a"),
  "url + . run + b": () => "https://a.example/" + fill(".", N - 30) + "b",
  "url + .,;:!? run": () => "https://a.example/" + fill(".,;:!?", N - 30),
  "http run": () => fill("http://"),
  "https://a run": () => fill("https://a "),
  "** run": () => fill("**"),
  "**a run": () => fill("**a"),
  "**a* run": () => fill("**a*"),
  "**a  run": () => fill("**a "),
  "** + 2001 a, repeated": () => fill("**" + "a".repeat(2001)),
  "** + * a alternating": () => "**" + fill("*a"),
  "**` run": () => fill("**`"),
  "**a` + 600 b repeated": () => fill("**a`" + "b".repeat(600)),
  "**` + 499 a + ` x many": () => "**" + fill("`" + "a".repeat(499) + "`"),
  "**`**` run": () => fill("**`**`"),
  "**`**a` run": () => fill("**`**a`"),
  "*** run": () => fill("***"),
  "***a run": () => fill("***a"),
  "***a + 1001 b": () => fill("***a" + "b".repeat(1001)),
  "* a run": () => fill(" *a"),
  " *a* run": () => fill(" *a*b"),
  " * + 1001 a": () => fill(" *" + "a".repeat(1001)),
  "_ run": () => fill("_"),
  " _a run": () => fill(" _a"),
  " _ + 1001 a": () => fill(" _" + "a".repeat(1001)),
  "_a _ run": () => fill(".._a _"),
  "` run": () => fill("`"),
  "`a run": () => fill("`a"),
  "` + 1001 a": () => fill("`" + "a".repeat(1001)),
  "` + 999 a + ** ": () => fill("`" + "a".repeat(999) + "**"),
  "[S run": () => fill("[S"),
  "[S1 run": () => fill("[S1"),
  "[S + 5 digits": () => fill("[S12345"),
  "[S1] run": () => fill("[S1]"),
  "mixed *_`[( run": () => fill("*_`[(**](https://"),
  "random-ish": () => fill("**a `b` *c* _d_ [e](https://f.g/(h)) [S1] https://i.j/k. "),
  "spaces then x": () => " ".repeat(N) + "x",
  "tabs then -": () => "\t".repeat(N) + "-x",
  "digits then .x": () => fill("1") + ".x",
  "- + spaces + x": () => "- " + " ".repeat(N) + "x",
  "# + spaces": () => "#" + " ".repeat(N) + "x",
  "Notes: + spaces + x": () => "Notes:" + " ".repeat(N) + "x",
  "CR run": () => fill("\r"),
  "CRLF run": () => fill("\r\n"),
  "| run": () => fill("|"),
  "| a | b | rows": () => fill("| a | b |\n"),
  "fake tables": () => fill("| a | b |\n| - |\n"),
  "64-col header, short rows": () => ("|" + "h|".repeat(64) + "\n|" + "-|".repeat(64) + "\n" + fill("|x|\n", N - 260)),
  "3000-col header, short rows": () => ("|" + "h|".repeat(3000) + "\n|" + "-|".repeat(3000) + "\n" + fill("|x|\n", N - 12004)),
  "ragged 300-cell rows": () => ("| a | b |\n|---|---|\n" + fill("|" + "y|".repeat(300) + "\n", N - 20)),
  "full 64-cell rows": () => ("|" + "h|".repeat(64) + "\n|" + "-|".repeat(64) + "\n" + fill("|" + "z|".repeat(64) + "\n", N - 260)),
  "> a lines": () => fill("> a\n"),
  "- - - x lines": () => fill("- - - - - - x\n"),
  "a\n--- setext": () => fill("a\n---\n"),
  "#######x": () => fill("#") + " x",
  "\\| escapes": () => fill("\\|"),
  "code fence long": () => "```\n" + fill("line xxxxxxxxxxxxxxxxxxxx\n"),
  "f(**kw) idiom": () => fill("Forward **kwargs via g(**kwargs); "),
};
function time(fn) {
  const t0 = performance.now();
  fn();
  return performance.now() - t0;
}
const { app, document } = load({ fetchImpl: async () => new Response("{}") });
const turn = { id: "t1", index: 1, view: { root: { classList: { toggle() {} } } }, events: [], citations: [] };
console.log(`N=${N} (characters per input); times in ms`);
console.log("case".padEnd(40), "INLINE".padStart(8), "BULLET".padStart(8), "others".padStart(8), "render".padStart(8));
let worst = 0;
for (const [name, gen] of Object.entries(gens)) {
  const text = gen();
  const tInline = time(() => {
    const re = new RegExp(INLINE.source, "g");
    let m;
    while ((m = re.exec(text)) !== null) if (m[0].length === 0) re.lastIndex++;
  });
  const tBullet = time(() => BULLET.exec(text));
  const tOthers = time(() => {
    for (const re of Object.values(others)) {
      re.lastIndex = 0;
      if (re.global) text.replace(re, "\n");
      else re.exec(text);
    }
  });
  const box = document.createElement("div");
  const tRender = time(() => app.renderAnswer(box, text, turn));
  worst = Math.max(worst, tInline, tBullet, tOthers, tRender);
  console.log(name.padEnd(40), tInline.toFixed(1).padStart(8), tBullet.toFixed(1).padStart(8), tOthers.toFixed(1).padStart(8), tRender.toFixed(1).padStart(8));
}
console.log(`worst single measurement: ${worst.toFixed(1)} ms`);
