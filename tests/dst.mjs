// Yaz saati (DST) yardımcılarının panel (index.html) ve Python (mdtime.py) tarafında aynı sonucu verdiğini denetler.
// Çalıştırma:  node tests/dst.mjs   (python3 ve mdtime.py gerekir)
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.join(here, "..");
const html = fs.readFileSync(path.join(root, "index.html"), "utf8");
const names = ["parseT", "pad", "isoShift", "mdLabel", "lblMs", "relabel", "mdEpoch", "dayHours", "okDay"];
let src = "var MDF=null,DH={};\n";
for (const n of names) {
  const m = html.match(new RegExp("\\n\\s*(function " + n + "\\([^\\n]*)"));
  if (!m) throw new Error("index.html içinde bulunamadı: " + n);
  src += m[1] + "\n";
}
const ctx = vm.createContext({ Intl, Date, Math });
vm.runInContext(src, ctx);
const js = (expr) => vm.runInContext(expr, ctx);

const dates = ["2026-12-10", "2027-03-27", "2027-03-28", "2027-03-29", "2027-10-30", "2027-10-31", "2027-11-01"];
const times = [];
for (let i = 0; i < 72; i++) { const x = new Date(Date.UTC(2027, 2, 27, i)); times.push(x.toISOString().slice(0, 13) + ":00"); }
const times2 = times.map((s) => s.replace("2027-03-", "2027-10-").replace("-10-27", "-10-30").replace("-10-28", "-10-31").replace("-10-29", "-11-01"));
const py = JSON.parse(execFileSync("python3", ["-c", `
import json, sys; sys.path.insert(0, ${JSON.stringify(root)})
import mdtime
d = ${JSON.stringify(dates)}
print(json.dumps({"hours": [mdtime.hours_in_day(x) for x in d],
  "rl1": mdtime.relabel(${JSON.stringify(times)}, 7200), "rl2": mdtime.relabel(${JSON.stringify(times2)}, 10800)}))`]).toString());

let bad = 0;
const eq = (name, a, b) => { const ok = JSON.stringify(a) === JSON.stringify(b); console.log((ok ? "TAMAM " : "HATA  ") + name); if (!ok) { bad++; console.log("  panel :", JSON.stringify(a)); console.log("  python:", JSON.stringify(b)); } };
eq("günün saat sayısı", dates.map((d) => js(`dayHours(${JSON.stringify(d)})`)), py.hours);
eq("Mart: etiketler (UTC+2 yanıt)", js(`relabel(${JSON.stringify(times)},7200).t`), py.rl1);
eq("Ekim: etiketler (UTC+3 yanıt)", js(`relabel(${JSON.stringify(times2)},10800).t`), py.rl2);
eq("23 ve 25 saat", [js('dayHours("2027-03-28")'), js('dayHours("2027-10-31")')], [23, 25]);
if (bad) { console.log(`\n${bad} denetim başarısız.`); process.exit(1); }
console.log("\nYaz saati: panel ve Python aynı.");
