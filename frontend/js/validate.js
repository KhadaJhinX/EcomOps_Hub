/* 客户端校验：与服务端 _coerce / _validate 的规则保持一致。
 *
 * 覆盖（不依赖数据库即可判定的部分）：
 *   必填字段 · 类型合法性 · 数值逻辑 · 日期顺序 · 批内重复 · 缺少必填列
 * 需查库的检查（店铺/商品/SKU 是否存在、主推 SKU 是否已占用）由服务端权威校验兜底。
 */

const LABEL_MAP = {
  冷启动: "cold_start",
  成长期: "growth",
  成熟期: "mature",
  防守期: "defense",
  草稿: "draft",
  在售: "on_sale",
  下架: "off_sale",
  归档: "archived",
};

function toStr(v) {
  return v === null || v === undefined ? "" : String(v).trim();
}

/** 单值类型转换，返回 { ok, value } 或 { ok:false, msg }。 */
export function coerce(value, field) {
  const t = field.type;
  const v = toStr(value);
  if (v === "") return { ok: true, value: null };

  if (t === "int") {
    const n = Number(v.replace(/,/g, ""));
    if (!Number.isFinite(n))
      return { ok: false, msg: `应为整数，实际「${value}」` };
    return { ok: true, value: Math.trunc(n) };
  }
  if (t === "float") {
    const n = Number(v.replace(/,/g, "").replace(/¥/g, ""));
    if (!Number.isFinite(n))
      return { ok: false, msg: `应为数字，实际「${value}」` };
    return { ok: true, value: n };
  }
  if (t === "date") {
    const s = v.replace(/\//g, "-").replace(/\./g, "-");
    const m = s.match(/^(\d{4})-(\d{1,2})-(\d{1,2})/);
    if (!m)
      return { ok: false, msg: `日期格式应为 YYYY-MM-DD，实际「${value}」` };
    const mm = String(Number(m[2])).padStart(2, "0");
    const dd = String(Number(m[3])).padStart(2, "0");
    return { ok: true, value: `${m[1]}-${mm}-${dd}` };
  }
  if (t === "enum") {
    const s = LABEL_MAP[v] || v;
    if (
      Array.isArray(field.enum) &&
      field.enum.length &&
      !field.enum.includes(s)
    ) {
      return {
        ok: false,
        msg: `取值须为 ${field.enum.join("/")}，实际「${value}」`,
      };
    }
    return { ok: true, value: s };
  }
  if (t === "list") {
    return {
      ok: true,
      value: v
        .split(/[;；,，\n]/)
        .map((x) => x.trim())
        .filter(Boolean),
    };
  }
  return { ok: true, value: v };
}

/** 表头自动映射（与服务端 _auto_mapping 同规则：精确 → 大小写 → 模糊包含）。 */
export function autoMapping(headers, schema) {
  const fields = schema.fields;
  const mapping = {};
  for (const h of headers) {
    const hh = toStr(h);
    if (!hh) continue;
    let hit = fields.find(
      (f) =>
        (f.aliases || []).includes(hh) ||
        hh === f.label ||
        hh.toLowerCase() === f.key.toLowerCase(),
    );
    if (!hit) {
      hit = fields.find((f) =>
        (f.aliases || []).some((a) => a && (a.includes(hh) || hh.includes(a))),
      );
    }
    if (hit) mapping[hh] = hit.key;
  }
  return mapping;
}

/** 客户端校验主流程。返回结构对齐服务端 preview 结果。 */
export function validateClient(kind, schema, headers, rows, mapping) {
  const fields = schema.fields;
  const required = fields.filter((f) => f.required);
  const mappedKeys = new Set(Object.values(mapping || {}));
  const missingCols = required
    .filter((f) => !mappedKeys.has(f.key))
    .map((f) => f.label);

  const idxOf = {};
  for (const [hd, key] of Object.entries(mapping || {})) {
    if (key) idxOf[key] = headers.indexOf(hd);
  }

  const errors = [];
  const oks = [];
  const seen = new Set();

  rows.forEach((raw, i) => {
    const rowNo = i + 2; // 表头占第 1 行
    const errs = [];
    const rec = { _row_no: rowNo };

    for (const f of fields) {
      const idx = idxOf[f.key];
      const cell = idx === undefined || idx < 0 ? "" : raw[idx];
      const r = coerce(cell, f);
      if (!r.ok) {
        errs.push(`「${f.label}」${r.msg}`);
        rec[f.key] = null;
      } else {
        rec[f.key] = r.value;
      }
    }

    if (missingCols.length) errs.push(`缺少必填列：${missingCols.join("、")}`);
    for (const f of required) {
      const val = rec[f.key];
      if (val === null || val === undefined || val === "")
        errs.push(`「${f.label}」不能为空`);
    }

    if (kind === "metrics") {
      const { impressions: imp, clicks: clk, conversions: conv } = rec;
      if (imp !== null && imp !== undefined && imp < 0)
        errs.push("曝光量不能为负");
      if (imp != null && clk != null && clk > imp)
        errs.push(`点击量（${clk}）不应大于曝光量（${imp}）`);
      if (clk != null && conv != null && conv > clk)
        errs.push(`转化数（${conv}）不应大于点击量（${clk}）`);
      if (
        rec.period_start &&
        rec.period_end &&
        rec.period_start > rec.period_end
      ) {
        errs.push("开始日期不能晚于结束日期");
      }
    }

    if (kind === "sku") {
      const code = toStr(rec.sku_code);
      if (code && seen.has(code)) errs.push(`本批次内 SKU 编码重复：${code}`);
      if (code) seen.add(code);
      if (rec.stock !== null && rec.stock !== undefined && rec.stock < 0)
        errs.push("库存不能为负");
    }

    if (kind === "product") {
      const code = toStr(rec.main_sku);
      if (code && seen.has(code)) errs.push(`本批次内 SKU 编码重复：${code}`);
      if (code) seen.add(code);
    }

    if (errs.length) errors.push({ row_no: rowNo, errors: errs });
    else oks.push(rec);
  });

  return {
    source: "client",
    total_rows: rows.length,
    ok_rows: oks.length,
    error_rows: errors.length,
    errors,
    oks,
    missing_required: missingCols,
  };
}
