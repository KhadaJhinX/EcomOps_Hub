/* 纯前端表格解析：CSV / TSV / XLSX —— 不依赖任何第三方库。
 *
 * 导入中心要求「客户端解析校验」，因此这里在浏览器内直接完成：
 *   · CSV / TSV ：自实现 RFC4180 兼容解析（含引号转义、引号内换行、BOM、分隔符嗅探）
 *   · XLSX/XLSM ：自行解 ZIP（定位中央目录 → DecompressionStream('deflate-raw') 解压）
 *                 → DOMParser 读 OOXML → 解析 sharedStrings 与 sheet1
 */

const SIG_EOCD = 0x06054b50;
const SIG_CD = 0x02014b50;

/* ------------------------------------------------------------------ CSV / TSV */

export function sniffDelimiter(text) {
  const head = text.slice(0, 4000).split(/\r?\n/)[0] || "";
  const cands = [
    [",", (head.match(/,/g) || []).length],
    ["\t", (head.match(/\t/g) || []).length],
    [";", (head.match(/;/g) || []).length],
  ].sort((a, b) => b[1] - a[1]);
  return cands[0][1] > 0 ? cands[0][0] : ",";
}

export function parseDelimited(text, delimiter) {
  if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);
  const rows = [];
  let row = [];
  let cell = "";
  let inQuotes = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          cell += '"';
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        cell += ch;
      }
    } else if (ch === '"') {
      inQuotes = true;
    } else if (ch === delimiter) {
      row.push(cell);
      cell = "";
    } else if (ch === "\n") {
      row.push(cell);
      cell = "";
      rows.push(row);
      row = [];
    } else if (ch === "\r") {
      if (text[i + 1] !== "\n") {
        row.push(cell);
        cell = "";
        rows.push(row);
        row = [];
      }
    } else {
      cell += ch;
    }
  }
  if (cell !== "" || row.length) {
    row.push(cell);
    rows.push(row);
  }
  return rows;
}

/* ------------------------------------------------------------------ XLSX */

async function inflateRaw(bytes) {
  const ds = new DecompressionStream("deflate-raw");
  const stream = new Blob([bytes]).stream().pipeThrough(ds);
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

async function unzip(buffer) {
  const view = new DataView(buffer);
  const u8 = new Uint8Array(buffer);
  let eocd = -1;
  const floor = Math.max(0, u8.length - 66000);
  for (let i = u8.length - 22; i >= floor; i--) {
    if (view.getUint32(i, true) === SIG_EOCD) {
      eocd = i;
      break;
    }
  }
  if (eocd < 0) throw new Error("不是有效的 .xlsx 文件（未找到 ZIP 结束记录）");

  const total = view.getUint16(eocd + 10, true);
  let off = view.getUint32(eocd + 16, true);
  const pending = [];
  for (let n = 0; n < total; n++) {
    if (view.getUint32(off, true) !== SIG_CD) break;
    const method = view.getUint16(off + 10, true);
    const csize = view.getUint32(off + 20, true);
    const fnLen = view.getUint16(off + 28, true);
    const exLen = view.getUint16(off + 30, true);
    const cmLen = view.getUint16(off + 32, true);
    const lho = view.getUint32(off + 42, true);
    const name = new TextDecoder("utf-8").decode(
      u8.subarray(off + 46, off + 46 + fnLen),
    );
    const lfnLen = view.getUint16(lho + 26, true);
    const lexLen = view.getUint16(lho + 28, true);
    const start = lho + 30 + lfnLen + lexLen;
    pending.push({ name, method, raw: u8.subarray(start, start + csize) });
    off += 46 + fnLen + exLen + cmLen;
  }
  const files = {};
  for (const e of pending) {
    files[e.name] = e.method === 0 ? e.raw : await inflateRaw(e.raw);
  }
  return files;
}

function colIndex(letters) {
  let n = 0;
  for (const ch of String(letters).toUpperCase()) {
    const c = ch.charCodeAt(0);
    if (c < 65 || c > 90) continue;
    n = n * 26 + (c - 64);
  }
  return n - 1;
}

async function xlsxRows(buffer) {
  const files = await unzip(buffer);
  const dec = new TextDecoder("utf-8");
  const parser = new DOMParser();

  let shared = [];
  if (files["xl/sharedStrings.xml"]) {
    const doc = parser.parseFromString(
      dec.decode(files["xl/sharedStrings.xml"]),
      "application/xml",
    );
    shared = Array.from(doc.getElementsByTagName("si")).map((si) =>
      Array.from(si.getElementsByTagName("t"))
        .map((t) => t.textContent)
        .join(""),
    );
  }

  const sheetName = Object.keys(files)
    .filter((n) => /^xl\/worksheets\/sheet\d+\.xml$/.test(n))
    .sort()[0];
  if (!sheetName) throw new Error("xlsx 中未找到工作表");

  const doc = parser.parseFromString(
    dec.decode(files[sheetName]),
    "application/xml",
  );
  const out = [];
  for (const rowEl of Array.from(doc.getElementsByTagName("row"))) {
    const arr = [];
    for (const c of Array.from(rowEl.getElementsByTagName("c"))) {
      const ref = c.getAttribute("r") || "";
      const col = colIndex(ref.replace(/[0-9]/g, ""));
      const t = c.getAttribute("t");
      let val = "";
      if (t === "inlineStr") {
        val = Array.from(c.getElementsByTagName("t"))
          .map((x) => x.textContent)
          .join("");
      } else {
        const v = c.getElementsByTagName("v")[0];
        if (v) {
          val = v.textContent;
          if (t === "s") val = shared[Number(val)] ?? "";
        }
      }
      if (col >= 0) arr[col] = val;
    }
    out.push(
      Array.from({ length: arr.length }, (_, i) =>
        arr[i] === undefined ? "" : arr[i],
      ),
    );
  }
  return out;
}

/* ------------------------------------------------------------------ 统一入口 */

function normalize(rows) {
  const clean = rows.filter((r) =>
    r.some((c) => String(c === undefined || c === null ? "" : c).trim() !== ""),
  );
  if (!clean.length) throw new Error("文件为空，未解析到任何数据行");
  const headers = clean[0].map((h) =>
    String(h === undefined || h === null ? "" : h).trim(),
  );
  return { headers, rows: clean.slice(1) };
}

export function clientParseSupported() {
  return (
    typeof DecompressionStream !== "undefined" &&
    typeof DOMParser !== "undefined"
  );
}

/** 在浏览器内解析表格文件，返回 { headers, rows }。 */
export async function parseTableFile(file) {
  const name = String(file.name || "").toLowerCase();
  if (name.endsWith(".csv") || name.endsWith(".tsv") || name.endsWith(".txt")) {
    const text = await file.text();
    const delim = name.endsWith(".tsv") ? "\t" : sniffDelimiter(text);
    return {
      ...normalize(parseDelimited(text, delim)),
      delimiter: delim === "\t" ? "TSV" : "CSV",
    };
  }
  if (name.endsWith(".xlsx") || name.endsWith(".xlsm")) {
    if (!clientParseSupported()) {
      throw new Error(
        "当前浏览器不支持客户端解析 xlsx（缺少 DecompressionStream），请改用 CSV 模板，或直接使用服务端校验",
      );
    }
    const buf = await file.arrayBuffer();
    return { ...normalize(await xlsxRows(buf)), delimiter: "XLSX" };
  }
  throw new Error("暂不支持该文件类型，请使用 .xlsx / .xlsm / .csv / .tsv");
}
