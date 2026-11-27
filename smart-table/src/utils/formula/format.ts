import type { FormulaError } from "./engine";

export function isFormulaError(value: unknown): value is FormulaError {
  return (
    value !== null &&
    typeof value === "object" &&
    "message" in value &&
    "code" in value
  );
}

export function formatFormulaResult(value: unknown, fallback: string): string {
  if (isFormulaError(value)) {
    return String(value.message || fallback);
  }
  if (value === null || value === undefined) {
    return "";
  }
  if (typeof value === "object") {
    return fallback;
  }
  return String(value);
}
