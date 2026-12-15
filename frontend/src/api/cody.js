import apiClient from "./client";

// Cody takes the user from the login token, so no user id is sent.
export function askCody(text) {
  return apiClient.post("/chat/ask", { text }).then((res) => res.data);
}

export function getCodyHistory() {
  return apiClient.get("/chat/history").then((res) => res.data);
}

export function newCodyChat() {
  return apiClient.post("/chat/new").then((res) => res.data);
}

export function sendCodyFeedback(messageId, value) {
  return apiClient.post("/chat/feedback", { message_id: messageId, value }).then((res) => res.data);
}

// Training (needs manage_cody)
export function getCodyOverview() {
  return apiClient.get("/chat/admin/overview").then((res) => res.data);
}

export function getCodyQueue(status) {
  return apiClient.get(`/chat/admin/queue?status=${status}`).then((res) => res.data);
}

export function reviewCodyQuestion(messageId, action, intent) {
  return apiClient.post("/chat/admin/review", { message_id: messageId, action, intent }).then((res) => res.data);
}

export function retrainCody() {
  return apiClient.post("/chat/admin/retrain").then((res) => res.data);
}
