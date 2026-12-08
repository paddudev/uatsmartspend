import axios from "axios";
import apiAliases from "@aliases";

const apiClient = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || "http://localhost:8000",
});

// Longest prefixes first so e.g. "/bills/upload" wins over "/bills".
const aliasEntries = Object.entries(apiAliases).sort((a, b) => b[0].length - a[0].length);

// Rewrites a real API path ("/users/5?x=1") to its opaque alias ("/api/<code>/5?x=1"),
// so the browser never shows the backend's real route names.
export function toAliasUrl(url) {
  const queryStart = url.search(/[?#]/);
  const path = queryStart === -1 ? url : url.slice(0, queryStart);
  const query = queryStart === -1 ? "" : url.slice(queryStart);
  for (const [prefix, code] of aliasEntries) {
    if (path === prefix || path.startsWith(`${prefix}/`)) {
      return `/api/${code}${path.slice(prefix.length)}${query}`;
    }
  }
  return url;
}

apiClient.interceptors.request.use((config) => {
  if (config.url) {
    config.url = toAliasUrl(config.url);
  }
  return config;
});

export default apiClient;
