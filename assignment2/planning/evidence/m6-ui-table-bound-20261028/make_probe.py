"""Write a node probe that times renderAnswer over table inputs, counting elements."""
import sys

sys.path.insert(0, "tests/app")
import test_page_render as r  # noqa: E402

out = sys.argv[1]
probe = r"""
let created = 0;
const realCreate = document.createElement;
document.createElement = (t) => { created += 1; return realCreate(t); };
const turn = { id: "t1" };
function measure(name, text) {
  created = 0;
  const box = new Node_("div");
  const t0 = process.hrtime.bigint();
  renderAnswer(box, text, turn);
  const ms = Number(process.hrtime.bigint() - t0) / 1e6;
  console.log(`${name}: ${text.length} chars, ${created} elements, ${ms.toFixed(1)} ms`);
}
const wide = (cols, rows) => {
  const head = "|" + "h|".repeat(cols);
  const delim = "|" + "-|".repeat(cols);
  return [head, delim, ...Array(rows).fill("|x|")].join("\n");
};
const ragged = (cols, rows) => {
  const head = "| a | b |";
  const delim = "|---|---|";
  return [head, delim, ...Array(rows).fill("|" + "y|".repeat(cols))].join("\n");
};
measure("wide header 3000 cols x 1000 short rows (about 19 KB)", wide(3000, 1000));
measure("wide header 64 cols x 1000 short rows", wide(64, 1000));
measure("wide header 6000 cols x 4000 short rows (about 36 KB)", wide(6000, 4000));
measure("2-col header, 1000 rows of 3000 cells (ragged)", ragged(3000, 1000));
measure("many 2-col tables back to back, 100k chars", Array(5000).fill("|a|b|\n|-|-|\n|c|d|\n").join("\n").slice(0, 100000));
measure("pipe lines that are not tables, 100k chars", Array(20000).fill("a | b").join("\n").slice(0, 100000));
measure("header-only candidates with dashes, 100k chars", Array(12500).fill("|a|\n|-|-|").join("\n").slice(0, 100000));
"""
open(out, "w").write(r.SHIM + r.page_functions() + probe)
