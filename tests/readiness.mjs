// İlk ticari teslimata hazırlık: readiness.json doğrulaması ve gecikme hesabının kabul testi.
// index.html içindeki RDY-CALC bloğu (rdyCalc) olduğu gibi çalıştırılır.
// Kabul ölçütü: bir ön koşul geciktiğinde hangi sonraki işlerin etkilendiği ve aksiyonun kimde olduğu hesaplanır.
// Çalıştırma:  node tests/readiness.mjs
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
const html = fs.readFileSync(path.join(root, "index.html"), "utf8");
const m = html.match(/\/\/ RDY-CALC-START[^\n]*\n([\s\S]*?)\/\/ RDY-CALC-END/);
if (!m) throw new Error("index.html içinde RDY-CALC bloğu yok");
const ctx = vm.createContext({ Date, Math, Error });
vm.runInContext(m[1], ctx);
const calc = (R, today, wi) => JSON.parse(JSON.stringify(ctx.rdyCalc(R, today, wi || null), (k, v) => (k === "by" ? undefined : v)));
const R = JSON.parse(fs.readFileSync(path.join(root, "readiness.json"), "utf8"));

let bad = 0;
const ok = (name, cond, info) => { console.log((cond ? "TAMAM " : "HATA  ") + name); if (!cond) { bad++; if (info !== undefined) console.log("  ", JSON.stringify(info)); } };
const same = (a, b) => JSON.stringify([...a].sort()) === JSON.stringify([...b].sort());

// 1) Veri dosyası
const ISO = /^\d{4}-\d{2}-\d{2}$/;
const ST = ["tamam", "devam", "baslamadi", "gecikti", "teyit"];
const ids = R.tasks.map((x) => x.id);
ok("id'ler tekil", new Set(ids).size === ids.length);
ok("her işin grubu tanımlı", R.tasks.every((x) => R.groups.includes(x.group)));
ok("durumlar geçerli", R.tasks.every((x) => ST.includes(x.status)), R.tasks.filter((x) => !ST.includes(x.status)).map((x) => x.id));
ok("tarihler YYYY-AA-GG", R.tasks.every((x) => ["target", "plan", "deadline"].every((k) => x[k] == null || ISO.test(x[k]))));
ok("başlık ve kanıt üç dilde", R.tasks.every((x) => ["tr", "en", "ro"].every((l) => x.title[l] && x.evidence[l])));
ok("üç kilometre taşı var", ["site_done", "tech_accept", "first_delivery"].every((k) => R.tasks.some((x) => x.milestone === k)));

// 2) Gerçek veri, 14.12.2026
const C = calc(R, "2026-12-14");
ok("bağımlılıklar döngüsüz ve tanımlı", C.order.length === R.tasks.length);
const crane = C.impacts.find((p) => p.root === "crane");
ok("vinç gecikmesi kök neden olarak görünüyor", !!crane, C.impacts.map((p) => p.root));
ok("vinç gecikmesinin aksiyonu Windrise Plus'ta", crane && crane.owner === "Windrise Plus");
for (const id of ["erect", "mech", "cold", "energ_file", "energize", "test72", "site_done", "tech_accept", "first_delivery"])
  ok(`vinçten etkilenen: ${id}`, crane && crane.affected.includes(id));
ok("BESS devreye alma da etkileniyor (enerjilendirme üzerinden)", crane && crane.affected.includes("bess_comm"));
ok("fiyat ek sözleşmesi vinçten etkilenmiyor", crane && !crane.affected.includes("price2027"));
ok("ilk ticari teslimat gecikmede, kökte vinç", C.res.first_delivery.late && C.res.first_delivery.roots.includes("crane"));
ok("sıradaki aksiyon: vinç teyidi", C.next === "crane", C.next);
ok("engelleyenlerde 2027 fiyat ek sözleşmesi", C.blockers.includes("price2027"));
ok("engelleyenlerde ANRE kaydı", C.blockers.includes("anre"));
ok("ön koşulu açık iş engelleyen sayılmıyor (sayaç montajı Premier'i bekliyor)", !C.blockers.includes("meter_install") && C.blockers.includes("premier"));
ok("saha bitişi planı onaylı tarih sayılmıyor", C.res.site_done.dueKind === "plan");
ok("enerjilendirme son tarihi aşılmıyor (öngörü yok)", !C.res.energize.dl);
const pend = Object.fromEntries(C.pending.map((p) => [p.id, p.fields]));
for (const id of ["conformity", "meter_install", "meter_verify", "anre"]) ok(`sorumlusu teyit bekliyor: ${id}`, (pend[id] || []).includes("owner"));
ok("tamamlanan iş (aviz) teyit listesinde değil", !pend.aviz);

// 3) Sentetik kabul testi: tarih kayması, aksiyon sahibi, gecikme denemesi, son tarih, plan çakışması
const S = {
  groups: ["g"],
  tasks: [
    { id: "a", group: "g", owner: "X", target: "2027-01-10", status: "devam", deps: [] },
    { id: "b", group: "g", owner: "Y", target: "2027-01-15", deadline: "2027-01-20", status: "baslamadi", deps: ["a"], days: 2 },
    { id: "c", group: "g", owner: null, target: null, status: "teyit", deps: [] },
    { id: "m", group: "g", milestone: "first_delivery", owner: "Z", target: "2027-01-20", status: "baslamadi", deps: ["b", "c"] },
  ],
};
const s1 = calc(S, "2027-01-12");
ok("tarihi geçen ön koşul gecikmede", s1.res.a.late && s1.res.a.why === "overdue");
ok("sonraki iş etkileniyor, aksiyon ön koşulun sahibinde", s1.res.b.late && same(s1.res.b.roots, ["a"]) && s1.impacts[0].owner === "X");
ok("kilometre taşı etkileniyor", s1.res.m.late && s1.res.m.roots.includes("a"));
ok("tarihi yok, sorumlusu yok: teyit bekliyor", same(s1.pending.find((p) => p.id === "c").fields, ["owner", "target", "status", "evidence"]));
const s2 = calc(S, "2027-01-12", { id: "a", days: 10 });
ok("deneme: a 10 gün kayarsa b 24.01'e kayar (+9 gün)", s2.res.b.fc === "2027-01-24" && s2.res.b.slip === 9, s2.res.b);
ok("deneme: etkilenenler b ve m, aksiyon X", same(s2.wi.affected.map((x) => x.id), ["b", "m"]) && s2.wi.owner === "X");
ok("deneme: önce/sonra tarihleri", s2.wi.affected.find((x) => x.id === "m").from === "2027-01-20" && s2.wi.affected.find((x) => x.id === "m").to === "2027-01-24");
ok("deneme: son tarih (20.01) aşımı yakalanıyor", s2.res.b.dl && s2.deadlines.includes("b"));
const S3 = JSON.parse(JSON.stringify(S)); S3.tasks[0] = { ...S3.tasks[0], target: null, plan: "2027-02-01" };
const s3 = calc(S3, "2027-01-05");
ok("plan çakışması: ön koşul hedeften sonra bitiyor", s3.res.b.late && s3.res.b.why === "plan" && same(s3.res.b.roots, ["a"]));
const S4 = JSON.parse(JSON.stringify(S)); S4.tasks[0].deps = ["m"];
let threw = false; try { ctx.rdyCalc(S4, "2027-01-05", null); } catch (e) { threw = /döngü/.test(e.message); }
ok("döngü yakalanıyor", threw);
const S5 = JSON.parse(JSON.stringify(S)); S5.tasks[0].status = "tamam";
const s5 = calc(S5, "2027-01-12");
ok("ön koşul bitince gecikme kalkıyor", !s5.res.b.late && !s5.res.m.late);

// Teyit bekleyen alanların dökümü
console.log("\nTeyit bekleyen alanlar (readiness.json, 14.12.2026):");
for (const p of C.pending) console.log(`  ${p.id}: ${p.fields.join(", ")}`);
console.log(`Sıradaki aksiyon: ${C.next}; engelleyen ${C.blockers.length} iş: ${C.blockers.join(", ")}`);
if (bad) { console.log(`\n${bad} denetim başarısız.`); process.exit(1); }
console.log("\nHazırlık ekranı kabul testi geçti.");
