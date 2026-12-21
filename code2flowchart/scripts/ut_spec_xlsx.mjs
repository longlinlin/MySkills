// 从 ut_spec.py 的 JSON 输出创建规格表，不从 Excel 回写源代码。
import fs from "node:fs/promises";
import path from "node:path";
import os from "node:os";
import { createRequire } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";

// 优先使用项目依赖，其次使用 Codex 桌面版已安装的工作区依赖。
const runtime = path.join(os.homedir(), ".cache", "codex-runtimes", "codex-primary-runtime", "dependencies", "node");
const library = createRequire(import.meta.url).resolve("@oai/artifact-tool", {
  paths: [path.dirname(fileURLToPath(import.meta.url)), runtime],
});
const { FileBlob, SpreadsheetFile, Workbook } = await import(pathToFileURL(library).href);

const [input, output, previews] = process.argv.slice(2);
if (!input || !output?.toLowerCase().endsWith(".xlsx")) {
  throw new Error("Usage: node ut_spec_xlsx.mjs cases.json cases.xlsx [preview-dir]");
}
const rows = JSON.parse(await fs.readFile(input, "utf8"));
if (!Array.isArray(rows) || !rows.length) throw new Error("No cases");

const columns = [
  ["Function Name", 168], ["Test Case No", 314], ["Sequence", 312],
  ["Case Design Method", 242], ["Test Method", 226], ["Test Environment", 180],
  ["Function ID", 245], ["Test Goal", 345], ["Pre condition", 374], ["Action", 320],
  ["Expected Result", 342], ["Post condition", 334], ["Requirement ID", 176],
  ["GTest Result", 148], ["Observed Sequence", 312], ["VectorCAST Result", 185],
  ["GTest Source", 245], ["VectorCAST Source", 280],
];
const groups = new Map();
const seen = new Set();
for (const row of rows) {
  const id = row["Function ID"];
  if (!id || seen.has(row["Test Case No"])) throw new Error("Missing ID or duplicate case");
  seen.add(row["Test Case No"]);
  if (!groups.has(id)) groups.set(id, []);
  const group = groups.get(id);
  if (group.length && group[0]["Function Name"] !== row["Function Name"]) {
    throw new Error("Function ID shared by different functions: " + id);
  }
  group.push(row);
}

const book = Workbook.create();
const matrices = new Map();
const used = new Set();
for (const [id, group] of groups) {
  // Excel 的长表名可能有相同的前 31 个字符，保留完整编号列。
  const base = id.replace(/[\\/?*:[\]]/g, "_");
  let name = base.slice(0, 31);
  let index = 1;
  while (used.has(name.toLowerCase())) {
    const suffix = "_" + ++index;
    name = base.slice(0, 31 - suffix.length) + suffix;
  }
  used.add(name.toLowerCase());
  const sheet = book.worksheets.add(name);
  sheet.showGridLines = false;
  const matrix = [columns.map(([key]) => key)];
  for (const row of group) {
    matrix.push(columns.map(([key]) => {
      const text = row[key];
      if (typeof text !== "string" || text.length > 32767) throw new Error("Invalid " + key);
      return text.startsWith("=") ? "'" + text : text;
    }));
  }
  matrices.set(name, matrix);
  const area = "A1:R" + matrix.length;
  const range = sheet.getRange(area);
  range.values = matrix;
  const table = sheet.tables.add(area, true, "Cases" + used.size);
  table.style = "TableStyleLight1";
  table.showFilterButton = true;
  range.format = {
    font: { name: "Helvetica Neue", size: 10, color: "#1C3240" },
    wrapText: true, verticalAlignment: "center", horizontalAlignment: "left",
  };
  for (const [i, [, width]] of columns.entries()) {
    sheet.getRangeByIndexes(0, i, matrix.length, 1).format.columnWidthPx = width;
  }
  const header = sheet.getRange("A1:R1");
  header.format.fill = "#125958";
  header.format.font = { name: "Helvetica Neue", size: 10, bold: true, color: "#FFFFFF" };
  header.format.rowHeightPx = 38;
  sheet.getRange("N1:R1").format.fill = "#344D65";
  for (let r = 1; r < matrix.length; r++) {
    const data = sheet.getRangeByIndexes(r, 0, 1, columns.length);
    data.format.fill = r % 2 ? "#FFFFFF" : "#F0F6F6";
    // 中英文混排、长枚举和路径需留出折行空间。
    let lines = 2;
    for (const [i, value] of matrix[r].entries()) {
      const units = value.replace(/[^\x00-\x7F]/g, "xx").length;
      lines = Math.max(lines, Math.ceil(8.4 * units / (columns[i][1] - 16)));
    }
    data.format.rowHeightPx = Math.min(540, 16 + 19 * lines);
    for (const col of [13, 15]) {
      const status = matrix[r][col];
      const cell = sheet.getRangeByIndexes(r, col, 1, 1);
      const color = { PASS: "#116047", FAIL: "#A52627", NE: "#536476", SKIP: "#835A00" };
      cell.format.font = { name: "Helvetica Neue", size: 10, bold: true, color: color[status] };
    }
  }
  sheet.freezePanes.freezeRows(1);
  sheet.freezePanes.freezeColumns(2);
}

await fs.mkdir(path.dirname(output), { recursive: true });
const file = await SpreadsheetFile.exportXlsx(book);
await file.save(output);
const saved = await SpreadsheetFile.importXlsx(await FileBlob.load(output));
console.log((await saved.inspect({ kind: "sheet", include: "id,name", maxChars: 900 })).ndjson);
if (previews) await fs.mkdir(previews, { recursive: true });
for (const [name, matrix] of matrices) {
  const sheet = saved.worksheets.getItem(name);
  const actual = sheet.getRange("A1:R" + matrix.length).values;
  for (const [r, row] of matrix.entries()) {
    for (const [c, text] of row.entries()) {
      const value = actual[r][c] ?? "";
      if (value !== text && !(text.startsWith("'=") && value === text.slice(1))) {
        throw new Error("XLSX mismatch: " + name + " row " + (r + 1) + " " + columns[c][0]);
      }
    }
  }
  console.log(name, matrix.length - 1, "cases verified");
  if (!previews) continue;
  for (const [start, end] of [["A", "E"], ["F", "I"], ["J", "M"], ["N", "R"]]) {
    const preview = await saved.render({
      sheetName: name, range: start + "1:" + end + Math.min(matrix.length, 5),
      scale: 1, format: "png",
    });
    await fs.writeFile(path.join(previews, name + "-" + start + ".png"),
                       new Uint8Array(await preview.arrayBuffer()));
  }
}
