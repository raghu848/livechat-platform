(() => {
  const api = document.currentScript.dataset.apiUrl;
  const key = new URLSearchParams(location.search).get("key");
  if (!key) return;
  const s = document.createElement("script");
  s.src = api + "/widget.js";
  s.async = true;
  s.dataset.widgetKey = key;
  s.dataset.apiUrl = api;
  document.head.append(s);
})();
