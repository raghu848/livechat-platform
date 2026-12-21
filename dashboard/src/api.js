// Small fetch wrapper. The token lives in sessionStorage, so closing the tab logs out.
export const tokenStore = {
  get: () => sessionStorage.getItem("token"),
  set: (t) => sessionStorage.setItem("token", t),
  clear: () => sessionStorage.removeItem("token"),
};

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

export async function api(method, path, body) {
  const headers = { "Content-Type": "application/json" };
  const token = tokenStore.get();
  if (token) headers.Authorization = "Bearer " + token;
  const res = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  const data = res.status === 204 ? null : await res.json().catch(() => null);
  if (!res.ok) {
    const detail = data && data.detail;
    const message = Array.isArray(detail)
      ? detail.map((d) => `${d.loc.at(-1)}: ${d.msg}`).join("; ")
      : detail || `Request failed (${res.status})`;
    throw new ApiError(message, res.status);
  }
  return data;
}

export const visitorName = (c) => (c.answers && c.answers[0] ? c.answers[0].value : "Visitor " + c.id.slice(0, 6));
