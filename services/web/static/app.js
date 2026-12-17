"use strict";

// Vendored-ассеты (закреплены в репозитории, без внешних CDN):
//   vendor/leaflet.{js,css}   — библиотека карты;
//   vendor/countries.geo.json — границы стран (id = ISO 3166-1 alpha-3);
//   vendor/a2a3.json          — соответствие alpha-2 (IPinfo) -> alpha-3 (GeoJSON).
// Тайлы OSM загружаются браузером пользователя (интернет на клиенте).

const state = {
  map: null,
  countriesLayer: null,
  countries: null, // GeoJSON
  a2a3: null,      // { "RU": "RUS", ... }
};

function flagEmoji(code) {
  if (!code || code.length !== 2) return "";
  const cc = String(code).toUpperCase();
  if (!/^[A-Z]{2}$/.test(cc)) return "";
  return String.fromCodePoint(...[...cc].map((c) => 0x1f1e6 + c.charCodeAt(0) - 65));
}

async function loadJson(url) {
  const resp = await fetch(url);
  if (!resp.ok) throw new Error(`${url}: HTTP ${resp.status}`);
  return resp.json();
}

function initMap() {
  state.map = L.map("map", { worldCopyJump: true }).setView([25, 10], 2);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 10,
    attribution:
      '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(state.map);
}

async function loadCountryData() {
  try {
    const [countries, a2a3] = await Promise.all([
      loadJson("vendor/countries.geo.json"),
      loadJson("vendor/a2a3.json"),
    ]);
    state.countries = countries;
    state.a2a3 = a2a3;
  } catch (err) {
    console.warn("данные стран не загружены, подсветка отключена:", err);
  }
}

function findFeature(alpha2) {
  const a3 = state.a2a3 && state.a2a3[String(alpha2 || "").toUpperCase()];
  if (!a3 || !state.countries) return null;
  return state.countries.features.find((f) => f.id === a3) || null;
}

function highlightCountry(alpha2) {
  if (!state.map) return;
  const feature = findFeature(alpha2);
  if (!feature) return;
  if (state.countriesLayer) {
    state.map.removeLayer(state.countriesLayer);
    state.countriesLayer = null;
  }
  state.countriesLayer = L.geoJSON(feature, {
    style: { color: "#c0392b", weight: 2, fillColor: "#e74c3c", fillOpacity: 0.35 },
  }).addTo(state.map);
  try {
    state.map.fitBounds(state.countriesLayer.getBounds(), { padding: [20, 20], maxZoom: 5 });
  } catch (_) {
    /* getBounds может бросить для пустой геометрии — не критично */
  }
}

function countryDisplayName(alpha2) {
  const feature = findFeature(alpha2);
  return (feature && feature.properties && feature.properties.name) || alpha2 || "—";
}

function renderResult(data) {
  const rows = [
    ["Ввод", data.input],
    ["Адрес сети", data.network],
    [
      "Префикс / маска",
      data.version === 4 ? `/${data.prefixlen} (${data.netmask})` : `/${data.prefixlen}`,
    ],
    ["Широковещательный адрес", data.broadcast == null ? "— (IPv6)" : data.broadcast],
    ["Первый хост", data.first_host],
    ["Последний хост", data.last_host],
    ["Всего адресов", String(data.num_addresses)],
    ["Хостов доступно", String(data.hosts_available)],
    ["Публичный", data.is_public ? "да" : "нет"],
  ];
  document.getElementById("result-table").innerHTML = rows
    .map(([k, v]) => `<tr><th>${k}</th><td>${v}</td></tr>`)
    .join("");
  document.getElementById("result").hidden = false;

  const note = document.getElementById("result-note");
  if (data.note) {
    note.textContent = data.note;
    note.hidden = false;
  } else {
    note.hidden = true;
  }

  const geoCard = document.getElementById("geo-card");
  if (data.geo) {
    geoCard.hidden = false;
    document.getElementById("geo-flag").textContent = flagEmoji(data.geo.country);
    document.getElementById("geo-country").textContent = data.geo.country
      ? `${countryDisplayName(data.geo.country)} (${data.geo.country})`
      : "страна не определена";
    document.getElementById("geo-org").textContent = data.geo.org || "";
    document.getElementById("geo-cache").textContent = data.geo.error
      ? `ошибка: ${data.geo.error}`
      : data.geo.cached
        ? "из кэша (PVC)"
        : "IPinfo Lite";
    if (data.geo.country) highlightCountry(data.geo.country);
  } else {
    geoCard.hidden = true;
  }
}

async function calculate(value) {
  const errEl = document.getElementById("calc-error");
  errEl.hidden = true;
  try {
    const resp = await fetch("/api/calculate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ input: value }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      errEl.textContent = data.error || `HTTP ${resp.status}`;
      errEl.hidden = false;
      return;
    }
    renderResult(data);
    loadHistory();
  } catch (err) {
    errEl.textContent = `ошибка запроса: ${err}`;
    errEl.hidden = false;
  }
}

function escapeHtml(text) {
  const map = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  return String(text).replace(/[&<>"']/g, (ch) => map[ch]);
}

async function loadHistory() {
  try {
    const rows = await loadJson("/api/history?limit=20");
    const tbody = document.querySelector("#history-table tbody");
    tbody.innerHTML = rows
      .map(
        (r) => `
      <tr>
        <td>${r.ts ?? ""}</td>
        <td>${escapeHtml(r.input ?? "")}</td>
        <td>${r.network ?? ""}</td>
        <td>${r.is_public ? "да" : "нет"}</td>
        <td>${r.geo_country ? flagEmoji(r.geo_country) + " " + r.geo_country : ""}</td>
      </tr>`
      )
      .join("");
  } catch (err) {
    console.warn("история недоступна:", err);
  }
}

document.getElementById("calc-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const value = document.getElementById("calc-input").value.trim();
  if (value) calculate(value);
});

initMap();
loadCountryData();
loadHistory();