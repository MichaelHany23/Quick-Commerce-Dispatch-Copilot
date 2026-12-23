/**
 * CSV helpers for read-only operational exports.
 *
 * Exports must neutralize spreadsheet formula injection and escape commas,
 * quotes, and line breaks so untrusted order/item text cannot break the file
 * or execute inside spreadsheet applications.
 */

const FORMULA_PREFIX = /^[\s]*[=+\-@]/;
const CONTROL_PREFIX = /^[\t\r]/;

export function neutralizeCsvFormula(value: string): string {
  if (FORMULA_PREFIX.test(value) || CONTROL_PREFIX.test(value)) {
    return `'${value}`;
  }
  return value;
}

export function escapeCsvField(value: unknown): string {
  const text = value === null || value === undefined ? "" : String(value);
  const safe = neutralizeCsvFormula(text);
  if (/[",\r\n]/.test(safe)) {
    return `"${safe.replace(/"/g, '""')}"`;
  }
  return safe;
}

export function buildCsv(rows: readonly (readonly unknown[])[]): string {
  return rows.map((row) => row.map((cell) => escapeCsvField(cell)).join(",")).join("\n");
}

export function triggerCsvDownload(filename: string, csv: string): boolean {
  if (
    typeof document === "undefined" ||
    typeof Blob === "undefined" ||
    typeof URL === "undefined" ||
    typeof URL.createObjectURL !== "function"
  ) {
    return false;
  }

  const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
  if (typeof URL.revokeObjectURL === "function") {
    URL.revokeObjectURL(url);
  }
  return true;
}
