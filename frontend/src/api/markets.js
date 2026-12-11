import apiClient from "./client";

export function listSignals(timeframe) {
  return apiClient.get("/market/signals", { params: { timeframe } }).then((res) => res.data);
}

export function getSignal(id) {
  return apiClient.get(`/market/signals/${id}`).then((res) => res.data);
}

export function getChart(instrumentId, timeframe) {
  return apiClient.get(`/market/chart/${instrumentId}`, { params: { timeframe } }).then((res) => res.data);
}

export function getMarketStatus() {
  return apiClient.get("/market/status").then((res) => res.data);
}

export function requestRefresh(job, userid_fk) {
  return apiClient.post("/market/refresh", null, { params: { job, userid_fk } }).then((res) => res.data);
}

export function getPerformance(timeframe) {
  return apiClient.get("/market/performance", { params: { timeframe } }).then((res) => res.data);
}
