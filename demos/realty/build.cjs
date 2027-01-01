// Run with Node 18+ and a new destination file. No packages or network required.
const fs = require("node:fs");
const path = require("node:path");
const read = name => fs.readFileSync(path.join(__dirname, name), "utf8");
const config = JSON.parse(read("maya.json"));
const page = read("page.template.html")
  .replace("/* REHEARSAL */", () => read("rehearsal.js"))
  .replace("/* GREETING */", () => JSON.stringify(config.firstMessage).replaceAll("<", "\\u003c"));
if (require.main === module) {
  if (!process.argv[2]) throw new Error("Choose an output HTML file");
  fs.writeFileSync(process.argv[2], page, {flag:"wx"});
}
module.exports = page;
