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
  ["Actual Result", 180], ["Failure Reason", 400], ["Evidence Status", 172],
  ["Run ID", 285], ["Revision", 230], ["Path Result", 145], ["Actual Calls", 135],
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
const used = new Set(["requirement trace"]);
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
      const text = row[key] ?? "";
      if (typeof text !== "string" || text.length > 32767) throw new Error("Invalid " + key);
      return text.startsWith("=") ? "'" + text : text;
    }));
  }
  matrices.set(name, matrix);
  const area = "A1:Y" + matrix.length;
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
  const header = sheet.getRange("A1:Y1");
  header.format.fill = "#125958";
  header.format.font = { name: "Helvetica Neue", size: 10, bold: true, color: "#FFFFFF" };
  header.format.rowHeightPx = 38;
  sheet.getRange("N1:R1").format.fill = "#344D65";
  sheet.getRange("S1:Y1").format.fill = "#604020";
  for (let r = 1; r < matrix.length; r++) {
    const data = sheet.getRangeByIndexes(r, 0, 1, columns.length);
    data.format.fill = r % 2 ? "#FFFFFF" : "#F0F6F6";
    // 中英文混排、长枚举和路径需留出折行空间。
    let lines = 2;
    for (const [i, value] of matrix[r].entries()) {
      const units = value.replace(/[^\x00-\x7F]/g, "xx").length;
      lines = Math.max(lines, Math.ceil(8.4 * units / (columns[i][1] - 16)) + value.split("\n").length - 1);
    }
    data.format.rowHeightPx = Math.min(540, 16 + 19 * lines);
    for (const col of [13, 15]) {
      const status = matrix[r][col];
      const cell = sheet.getRangeByIndexes(r, col, 1, 1);
      const color = { PASS: "#116047", FAIL: "#A52627", NE: "#536476", SKIP: "#835A00",
                      INVALID: "#A52627", BLOCKED: "#835A00" };
      cell.format.font = { name: "Helvetica Neue", size: 10, bold: true, color: color[status] };
    }
  }
  sheet.freezePanes.freezeRows(1);
  sheet.freezePanes.freezeColumns(2);
}

// 独立展示需求到用例的映射；未提供正式需求时不可用 DD 编号冒充。
const traceName = "Requirement Trace";
const trace = book.worksheets.add(traceName);
const traceKeys = ["Requirement ID", "Function ID", "Function Name", "Test Case No",
                   "GTest Result", "Path Result", "Evidence Status", "VectorCAST Result"];
const traceData = [traceKeys];
for (const row of rows) {
  const requirements = (row["Requirement ID"] || "").split(";").map(s => s.trim()).filter(Boolean);
  if (!requirements.length) requirements.push("UNMAPPED");
  for (const requirement of new Set(requirements)) {
    const values = traceKeys.map(key => row[key] || "NE");
    values[0] = requirement;
    traceData.push(values.map(text => text.startsWith("=") ? "'" + text : text));
  }
}
const traceArea = "A1:H" + traceData.length;
trace.getRange(traceArea).values = traceData;
const traceTable = trace.tables.add(traceArea, true, "RequirementLinks");
traceTable.style = "TableStyleLight1";
traceTable.showFilterButton = true;
trace.getRange(traceArea).format = {
  font: { name: "Helvetica Neue", size: 10, color: "#1C3240" },
  wrapText: true, verticalAlignment: "center", horizontalAlignment: "left",
};
trace.getRange(traceArea).format.rowHeightPx = 42;
trace.getRange("A1:H1").format.fill = "#125958";
trace.getRange("A1:H1").format.font = { name: "Helvetica Neue", size: 10, bold: true, color: "#FFFFFF" };
for (const [i, width] of [186, 223, 175, 325, 140, 145, 170, 178].entries()) {
  trace.getRangeByIndexes(0, i, traceData.length, 1).format.columnWidthPx = width;
}
trace.freezePanes.freezeRows(1);
matrices.set(traceName, traceData);

await fs.mkdir(path.dirname(output), { recursive: true });
const file = await SpreadsheetFile.exportXlsx(book);
await file.save(output);
const saved = await SpreadsheetFile.importXlsx(await FileBlob.load(output));
console.log((await saved.inspect({ kind: "sheet", include: "id,name", maxChars: 900 })).ndjson);
if (previews) await fs.mkdir(previews, { recursive: true });
for (const [name, matrix] of matrices) {
  const sheet = saved.worksheets.getItem(name);
  const actual = sheet.getRangeByIndexes(0, 0, matrix.length, matrix[0].length).values;
  for (const [r, row] of matrix.entries()) {
    for (const [c, text] of row.entries()) {
      const value = actual[r][c] ?? "";
      if (value !== text && !(text.startsWith("'=") && value === text.slice(1))) {
        throw new Error("XLSX mismatch: " + name + " row " + (r + 1) + " " + matrix[0][c]);
      }
    }
  }
  console.log(name, matrix.length - 1, "cases verified");
  if (!previews) continue;
  const spans = name === traceName ? [["A", "H"]] : [["A", "E"], ["F", "I"], ["J", "M"], ["N", "R"], ["S", "Y"]];
  for (const [start, end] of spans) {
    const preview = await saved.render({
      sheetName: name, range: start + "1:" + end + Math.min(matrix.length, 5),
      scale: 1, format: "png",
    });
    await fs.writeFile(path.join(previews, name + "-" + start + ".png"),
                       new Uint8Array(await preview.arrayBuffer()));
  }
}
