const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 });

export function formatPrice(value) {
  return value == null ? "—" : inr.format(value);
}

export function formatPercent(value, { signed = false, digits = 0 } = {}) {
  if (value == null) return "—";
  const text = `${(value * 100).toFixed(digits)}%`;
  return signed && value > 0 ? `+${text}` : text;
}

export function formatDateTime(value) {
  if (!value) return "—";
  return new Date(value).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });
}

// Plain-language label for a -1..+1 news sentiment score.
export function sentimentLabel(score) {
  if (score == null) return null;
  if (score > 0.15) return { label: "News positive", color: "success" };
  if (score < -0.15) return { label: "News negative", color: "error" };
  return { label: "News neutral", color: "default" };
}

export function actionColor(action) {
  return action === "BUY" ? "success" : "error";
}

// How the trade would be placed: a daily/weekly short needs futures; an hourly stock short is intraday.
export function tradeNote(signal) {
  if (signal.action !== "SHORT") return null;
  return signal.via_futures ? "Short via futures" : "Intraday short";
}

export const TIMEFRAMES = [
  { value: "hourly", label: "Hourly" },
  { value: "daily", label: "Daily" },
  { value: "weekly", label: "Weekly" },
];
