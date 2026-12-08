import apiClient from "./client";
import { encryptPayload } from "./secureEnvelope";

// FastAPI expects repeated keys for list query params (?ip_addresses=a&ip_addresses=b),
// but axios's default params serializer emits bracket notation (?ip_addresses[]=a&...),
// which FastAPI won't bind. Build the query string manually so arrays round-trip correctly.
function buildQuery(fields) {
  const params = new URLSearchParams();
  Object.entries(fields).forEach(([key, value]) => {
    if (value === undefined || value === null) return;
    if (Array.isArray(value)) {
      value.forEach((item) => params.append(key, item));
    } else {
      params.append(key, value);
    }
  });
  return params.toString();
}

export async function login(username, password) {
  const envelope = await encryptPayload({ username, password });
  return apiClient.post("/login", envelope).then((res) => res.data);
}

export function listUsers() {
  return apiClient.get("/users/").then((res) => res.data);
}

export function getUser(userId) {
  return apiClient.get(`/users/${userId}`).then((res) => res.data);
}

// Passwords never go in the query string: they travel inside an encrypted "credentials" envelope.
export async function createUser({ profile_photo, password, ...fields }) {
  const body = {
    profile_photo: profile_photo ?? null,
    credentials: await encryptPayload({ password }),
  };
  return apiClient.post(`/users/?${buildQuery(fields)}`, body).then((res) => res.data);
}

export async function updateUser(userId, { profile_photo, password, ...fields }) {
  const body = {};
  if (profile_photo !== undefined) body.profile_photo = profile_photo;
  if (password) body.credentials = await encryptPayload({ password });
  return apiClient
    .put(`/users/${userId}?${buildQuery(fields)}`, Object.keys(body).length ? body : undefined)
    .then((res) => res.data);
}

export function deactivateUser(userId) {
  return updateUser(userId, { is_active: 0 });
}
