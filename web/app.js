const state = {
  response: null,
  selectedTag: null,
  selectedPlanIndex: null,
  loading: false,
  sidebarMode: "search",
  loadingTimer: null,
  loadingStageIndex: 0,
  detailView: false,
  map: null,
  alternativeLayer: null,
  selectedLayer: null,
  markerLayer: null,
};

const REQUEST_TIMEOUT_MS = 90_000;

const modeLabels = {
  transit: "大眾運輸",
  taxi: "計程車",
  rental_car: "LINE GO 租車",
  walk: "步行",
  bike: "自行車",
  motor: "機車",
};

const modeColors = {
  transit: "#1a73e8",
  taxi: "#f29900",
  rental_car: "#34a853",
  walk: "#5f6368",
  bike: "#00acc1",
  motor: "#a142f4",
};

const OVERVIEW_ROUTE_COLOR = "#6ea8ff";

const transitLineColors = [
  {patterns: ["wenhu", "文湖", "br"], color: "#c48c31"},
  {patterns: ["tamsui", "xinyi", "淡水", "信義", "red", " r"], color: "#e3002c"},
  {patterns: ["songshan", "xindian", "松山", "新店", "green", " g"], color: "#008659"},
  {patterns: ["zhonghe", "xinlu", "中和", "新蘆", "orange", " o"], color: "#f8b61c"},
  {patterns: ["bannan", "板南", "blue", " bl"], color: "#0070bd"},
  {patterns: ["circular", "環狀", "yellow", " y"], color: "#d6a900"},
  {patterns: ["airport", "機場", "taoyuan", "桃園"], color: "#8e4ec6"},
];

const tagLabels = {
  "綜合推薦方案": "Best match",
  "最快方案": "Fastest",
  "最省錢方案": "Lowest cost",
  "多元備選方案(不同工具)": "Alternative",
  "最少步行方案": "Least walking",
};

const loadingStages = [
  "Parsing request",
  "Calculating routes",
  "Scoring options",
  "Rendering map",
];

const $ = (id) => document.getElementById(id);

function initMap() {
  if (!window.L) {
    throw new Error("Leaflet map runtime is unavailable.");
  }

  state.map = L.map("map", {
    zoomControl: false,
    attributionControl: true,
  }).setView([25.075, 121.52], 12);

  L.tileLayer("https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png", {
    maxZoom: 20,
    subdomains: "abcd",
    attribution: "&copy; OpenStreetMap &copy; CARTO",
  }).addTo(state.map);

  state.map.createPane("alternativeRoutes");
  state.map.createPane("selectedRoutes");
  state.map.createPane("routePins");
  state.map.getPane("alternativeRoutes").style.zIndex = 410;
  state.map.getPane("selectedRoutes").style.zIndex = 430;
  state.map.getPane("routePins").style.zIndex = 450;

  L.control.zoom({position: "bottomright"}).addTo(state.map);
  state.alternativeLayer = L.layerGroup().addTo(state.map);
  state.selectedLayer = L.layerGroup().addTo(state.map);
  state.markerLayer = L.layerGroup().addTo(state.map);
  requestAnimationFrame(refreshMapSize);
}

function refreshMapSize() {
  state.map?.invalidateSize();
}

function setSidebarMode(mode) {
  state.sidebarMode = mode;
  const sidebar = $("linegoSidebar");
  sidebar.classList.toggle("is-search-only", mode === "search");
  sidebar.classList.toggle("has-results", mode === "results");
  sidebar.classList.toggle("is-minimized", mode === "minimized");

  $("resultsPanel").hidden = mode !== "results";
  $("closeResults").hidden = mode !== "results";
  $("sidebarToggle").setAttribute("aria-expanded", String(mode !== "minimized"));
  window.setTimeout(refreshMapSize, 220);
}

function setLoading(value) {
  state.loading = value;
  $("loadingLayer").hidden = !value;
  const button = $("runButton");
  button.disabled = value;
  button.classList.toggle("is-loading", value);
  if (value) {
    startLoadingStages();
  } else {
    stopLoadingStages();
  }
}

function startLoadingStages() {
  stopLoadingStages();
  state.loadingStageIndex = 0;
  renderLoadingStage();
  state.loadingTimer = window.setInterval(() => {
    state.loadingStageIndex = Math.min(state.loadingStageIndex + 1, loadingStages.length - 1);
    renderLoadingStage();
  }, 1800);
}

function stopLoadingStages() {
  if (state.loadingTimer) {
    window.clearInterval(state.loadingTimer);
    state.loadingTimer = null;
  }
}

function renderLoadingStage() {
  const title = loadingStages[state.loadingStageIndex] || loadingStages[0];
  $("loadingTitle").textContent = title;
}

function resetResults({preserveText = true} = {}) {
  if (!preserveText) {
    $("tripText").value = "";
  }
  state.response = null;
  state.selectedTag = null;
  state.selectedPlanIndex = null;
  state.detailView = false;
  clearMap();
  renderEmpty();
  state.map?.setView([25.075, 121.52], 12);
}

function renderEmpty() {
  $("resultTitle").textContent = "Routes";
  $("noticeBar").hidden = true;
  $("recommendationList").innerHTML = "";
  $("optionCount").textContent = "0";
  $("optionList").innerHTML = "";
  $("routeListView").hidden = false;
  $("routeDetails").hidden = true;
  $("selectedHeading").textContent = "Route details";
  $("segmentList").innerHTML = "";
  setSidebarMode("search");
}

async function runPipeline() {
  if (state.loading) return;
  const text = $("tripText").value.trim();
  if (!text) {
    showNotice("請先輸入起點、終點和偏好。");
    setSidebarMode("results");
    return;
  }

  setLoading(true);
  const controller = new AbortController();
  const timeoutId = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);

  try {
    const response = await fetch("/api/pipeline", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({text}),
      signal: controller.signal,
    });
    const data = await response.json();
    if (!response.ok || data.status !== "ok") {
      throw new Error(data.error || "Unable to find routes");
    }

    state.response = data;
    state.selectedTag = null;
    state.selectedPlanIndex = null;
    state.detailView = false;
    state.loadingStageIndex = loadingStages.length - 1;
    renderLoadingStage();
    renderResults();
    setSidebarMode("results");
  } catch (error) {
    const message =
      error.name === "AbortError"
        ? "路線服務回應時間過長，請稍後重試。"
        : error.message;
    state.response = null;
    state.selectedTag = null;
    state.selectedPlanIndex = null;
    state.detailView = false;
    clearMap();
    renderEmpty();
    showNotice(message);
    setSidebarMode("results");
  } finally {
    window.clearTimeout(timeoutId);
    setLoading(false);
  }
}

function renderResults() {
  const trip = state.response.trip || {};
  const origin = trip.origin?.name || "Origin";
  const destination = trip.destination?.name || "Destination";

  $("resultTitle").textContent = `${origin} to ${destination}`;
  const warnings = state.response.summary?.warnings || [];
  if (warnings.length) {
    showNotice(humanizeWarning(warnings[0]));
  } else {
    $("noticeBar").hidden = true;
  }

  renderRecommendations();
  renderOptions();
  renderNoSelection();
  drawOverviewRoutes();
}

function recommendationEntries() {
  return Object.entries(state.response?.recommendations || {});
}

function routeCardEntries() {
  const groups = new Map();
  recommendationEntries().forEach(([tag, item]) => {
    const key = routeIdentity(item);
    if (!groups.has(key)) {
      groups.set(key, {key, item, tags: []});
    }
    groups.get(key).tags.push(tag);
  });
  return Array.from(groups.values());
}

function renderRecommendations() {
  const entries = routeCardEntries();
  if (!entries.length) {
    $("recommendationList").innerHTML = `<p class="empty-state">No recommendation returned.</p>`;
    return;
  }

  $("recommendationList").innerHTML = entries
    .map(({item, tags}) => {
      const current = selectedRoute();
      const active =
        tags.includes(state.selectedTag) || (current && isSameRoute(item, current)) ? " is-active" : "";
      return `
        <button class="route-card${active}" type="button" data-primary-tag="${escapeHtml(tags[0])}" data-tags="${escapeHtml(tags.join("|"))}">
          <div class="route-card-top">
            <span class="route-badges">${tags
              .map((tag) => `<span>${escapeHtml(tagLabels[tag] || tag)}</span>`)
              .join("")}</span>
            <span class="route-mode">${escapeHtml(routeDisplayName(item) || `Route ${item.combo_id}`)}</span>
          </div>
          <p class="route-card-summary">${escapeHtml(routeDetailSummary(item))}</p>
          <div class="route-card-meta">
            <span>${escapeHtml(formatDuration(item.total_duration_min))}</span>
            <span>${escapeHtml(formatCost(item.total_cost_twd))}</span>
          </div>
        </button>
      `;
    })
    .join("");
}

function renderOptions() {
  const plans = otherOptionEntries();
  $("optionCount").textContent = `${plans.length}`;
  $("optionList").innerHTML = plans.length
    ? plans
    .map(({plan, index}) => {
      const active = state.selectedPlanIndex === index ? " is-active" : "";
      return `
        <button class="option-item${active}" type="button" data-plan-index="${index}">
          <div class="route-card-top">
            <span class="route-badges"><span>Others</span></span>
            <span class="route-mode">${escapeHtml(routeDisplayName(plan) || `Route ${plan.combo_id}`)}</span>
          </div>
          <p class="route-card-summary">${escapeHtml(routeDetailSummary(plan))}</p>
          <div class="route-card-meta">
            <span>${escapeHtml(formatDuration(plan.total_duration_min))}</span>
            <span>${escapeHtml(formatCost(plan.total_cost_twd))}</span>
          </div>
        </button>
      `;
    })
    .join("")
    : `<p class="empty-state">No additional options.</p>`;
}

function otherOptionEntries() {
  const recommendationKeys = new Set(routeCardEntries().map(({key}) => key));
  return (state.response?.routePlans || [])
    .map((plan, index) => ({plan, index}))
    .filter(({plan}) => !recommendationKeys.has(routeIdentity(plan)));
}

function renderNoSelection() {
  state.detailView = false;
  $("routeListView").hidden = false;
  $("routeDetails").hidden = true;
  $("selectedHeading").textContent = "Route details";
  $("segmentList").innerHTML = "";
}

function selectRouteForMap() {
  const plan = selectedRoute();
  if (!plan) {
    renderNoSelection();
    drawOverviewRoutes();
    return;
  }

  state.detailView = false;
  $("routeListView").hidden = false;
  $("routeDetails").hidden = true;
  $("segmentList").innerHTML = "";
  drawSelectedRoute(plan);
}

function renderSelectedRouteDetails() {
  const plan = selectedRoute();
  if (!plan) {
    renderNoSelection();
    drawOverviewRoutes();
    return;
  }

  state.detailView = true;
  $("routeListView").hidden = true;
  $("routeDetails").hidden = false;
  $("selectedHeading").textContent = routeDisplayName(plan) || plan.summary || "Selected route";
  drawSelectedRoute(plan);
  renderSegments(segmentsForRoute(plan));
}

function selectedRoute() {
  if (Number.isInteger(state.selectedPlanIndex)) {
    return state.response?.routePlans?.[state.selectedPlanIndex] || null;
  }
  if (!state.selectedTag) return null;
  return state.response?.recommendations?.[state.selectedTag] || null;
}

function segmentsForRoute(plan) {
  return plan?.detailed_segments || plan?.segments || [];
}

function renderSegments(segments) {
  if (!segments.length) {
    $("segmentList").innerHTML = `<p class="empty-state">No detailed steps were returned for this route.</p>`;
    return;
  }

  $("segmentList").innerHTML = segments
    .map((segment, index) => {
      const mode = segment.mode || "walk";
      const instructions = segmentSteps(segment);
      return `
        <article class="segment ${escapeHtml(mode)}" data-segment-index="${index}">
          <h3>${escapeHtml(segmentTitle(segment, index))}</h3>
          <p>${escapeHtml(formatDuration(segment.duration_min))} · ${escapeHtml(formatDistance(segment.distance_km))} · <span data-rental-cost>${escapeHtml(segment.cost_text || formatCost(segment.cost_twd))}</span></p>
          ${mode === "rental_car" ? renderRentalSelector(segment, index) : ""}
          ${instructions.length ? `<div class="step-list">${instructions.map(renderStepItem).join("")}</div>` : ""}
        </article>
      `;
    })
    .join("");
}

function renderRentalSelector(segment, index) {
  const options = Array.isArray(segment.rental_options) ? segment.rental_options : [];
  if (!options.length) return "";
  const selected = segment.selected_rental_option || options[0];
  const selectedIndex = Math.max(
    0,
    options.findIndex((option) =>
      option.carName === selected.carName &&
      option.carBrand === selected.carBrand &&
      Number(option.totalCostTwd) === Number(selected.totalCostTwd)
    )
  );
  const selectedMeta = rentalOptionMeta(options[selectedIndex] || selected);
  return `
    <label class="rental-picker">
      <span>Car type</span>
      <select data-rental-segment="${index}">
        ${options
          .map((option, optionIndex) => `
            <option
              value="${optionIndex}"
              data-total-cost="${Number(option.totalCostTwd) || 0}"
              data-per-person-cost="${Number(option.perPersonCostTwd) || 0}"
              data-hourly-price="${Number(option.selectedHourlyPrice) || 0}"
              data-day-type="${escapeHtml(option.dayType || "")}"
              data-rental-hours="${Number(option.rentalHours) || 1}"
              data-vehicle-count="${Number(option.vehicleCount) || 1}"
              ${optionIndex === selectedIndex ? "selected" : ""}
            >${escapeHtml(rentalOptionLabel(option))}</option>
          `)
          .join("")}
      </select>
      <small class="rental-price-note">${escapeHtml(selectedMeta)}</small>
    </label>
  `;
}

function rentalOptionLabel(option) {
  const name = [option.carBrand, option.carName].filter(Boolean).join(" ") || "LINE GO rent";
  const seats = option.seats ? `${option.seats} seats` : "car";
  return `${name} · ${seats} · ${formatCost(option.totalCostTwd)}`;
}

function rentalOptionMeta(option) {
  if (!option) return "";
  const parts = [
    option.dayType || "weekday",
    `${option.rentalHours || 1} hr`,
    `${option.vehicleCount || 1} vehicle${Number(option.vehicleCount) > 1 ? "s" : ""}`,
  ];
  if (option.selectedHourlyPrice !== null && option.selectedHourlyPrice !== undefined) {
    parts.push(`${formatCost(option.selectedHourlyPrice)}/hr`);
  }
  if (option.perPersonCostTwd) {
    parts.push(`${formatCost(option.perPersonCostTwd)}/person`);
  }
  return parts.join(" · ");
}

function segmentSteps(segment) {
  const detailedSteps = (segment.steps || [])
    .map((step) => {
      const instruction = step.instruction || step.localized_instruction || "";
      return instruction
        ? {
            mode: normalizeStepMode(step.mode || step.travel_mode || segment.mode),
            text: instruction,
            duration: step.duration_min,
            distance: step.distance_km,
          }
        : null;
    })
    .filter(Boolean);
  if (detailedSteps.length) return detailedSteps;
  return (segment.instructions || []).map((text) => ({
    mode: segment.mode || "walk",
    text,
    duration: null,
    distance: null,
  }));
}

function renderStepItem(step) {
  const mode = step.mode || "walk";
  return `
    <div class="step-item ${escapeHtml(mode)}">
      <span class="step-dot" aria-hidden="true"></span>
      <div>
        <strong>${escapeHtml(modeLabels[mode] || mode)}</strong>
        <p>${escapeHtml(step.text)}</p>
        <span>${escapeHtml(formatStepMeta(step))}</span>
      </div>
    </div>
  `;
}

function formatStepMeta(step) {
  const meta = [];
  if (step.duration !== null && step.duration !== undefined) meta.push(formatDuration(step.duration));
  if (step.distance !== null && step.distance !== undefined) meta.push(formatDistance(step.distance));
  return meta.join(" · ");
}

function drawOverviewRoutes() {
  clearMap();
  const bounds = [];
  (state.response?.routePlans || []).forEach((plan, index) => {
    drawSegments(segmentsForRoute(plan), {
      style: isBestMatchRoute(plan) ? "best" : "overview",
      bounds,
    });
  });
  fitToBounds(bounds);
}

function drawSelectedRoute(plan) {
  clearMap();
  const bounds = [];
  (state.response?.routePlans || []).forEach((alternative, index) => {
    if (!isSameRoute(alternative, plan)) {
      drawSegments(segmentsForRoute(alternative), {
        style: "overview",
        bounds,
      });
    }
  });

  const selectedSegments = segmentsForRoute(plan);
  drawSegments(selectedSegments, {
    style: "selected",
    bounds,
  });

  const start = firstLocation(selectedSegments, "start_location");
  const end = lastLocation(selectedSegments, "end_location");
  if (start) {
    bounds.push(start);
    pin(start, "origin").addTo(state.markerLayer);
  }
  routeWaypointPoints(selectedSegments, start, end).forEach((point) => {
    bounds.push(point);
    pin(point, "waypoint").addTo(state.markerLayer);
  });
  if (end) {
    bounds.push(end);
    pin(end, "destination").addTo(state.markerLayer);
  }
  fitToBounds(bounds);
}

function routeWaypointPoints(segments, start, end) {
  const points = [];
  segments.slice(0, -1).forEach((segment) => {
    const point = asLatLng(segment.end_location);
    if (point) points.push(point);
  });
  const unique = [];
  points.forEach((point) => {
    if (samePoint(point, start) || samePoint(point, end)) return;
    if (!unique.some((existing) => samePoint(existing, point))) unique.push(point);
  });
  return unique;
}

function samePoint(left, right) {
  if (!left || !right) return false;
  return Math.abs(left[0] - right[0]) < 0.00001 && Math.abs(left[1] - right[1]) < 0.00001;
}

function drawSegments(segments, {style, bounds}) {
  segments.forEach((segment) => {
    const pieces = segmentPieces(segment, style);
    pieces.forEach(({points, mode, color: pieceColor}) => {
      if (!points.length) return;
      points.forEach((point) => bounds.push(point));
      const isSelected = style === "selected";
      const isBest = style === "best";
      const color = isSelected ? pieceColor || modeColors[mode] || modeColors.walk : OVERVIEW_ROUTE_COLOR;
      L.polyline(points, {
        pane: isSelected || isBest ? "selectedRoutes" : "alternativeRoutes",
        color,
        weight: isSelected ? (mode === "walk" ? 5 : 7) : isBest ? 6 : 4,
        opacity: isSelected ? 0.98 : isBest ? 0.82 : 0.42,
        dashArray: isSelected ? (mode === "walk" ? "7 9" : null) : isBest ? null : "9 10",
        lineCap: "round",
        lineJoin: "round",
      }).addTo(isSelected || isBest ? state.selectedLayer : state.alternativeLayer);
    });
  });
}

function segmentPieces(segment, style) {
  const stepPieces = (segment.steps || [])
    .map((step) => ({
      mode: normalizeStepMode(step.mode || step.travel_mode || segment.mode),
      color: transitLineColor(step),
      points: step.encoded_polyline ? decodePolyline(step.encoded_polyline) : fallbackSegmentPoints(step),
    }))
    .filter((piece) => piece.points.length);
  if (style === "selected" && stepPieces.length) {
    return stepPieces;
  }
  return [{mode: segment.mode || "walk", points: segmentPoints(segment)}];
}

function transitLineColor(step) {
  const mode = normalizeStepMode(step.mode || step.travel_mode);
  if (mode !== "transit") return null;
  const transit = step.transit || {};
  const lineText = [
    transit.line_name,
    transit.line_short_name,
    transit.vehicle_name,
    transit.vehicle_type,
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  if (!lineText) return null;
  const codeColors = {br: "#c48c31", r: "#e3002c", g: "#008659", o: "#f8b61c", bl: "#0070bd", y: "#d6a900"};
  const code = lineText.trim();
  if (codeColors[code]) return codeColors[code];
  return transitLineColors.find(({patterns}) => patterns.some((pattern) => lineText.includes(pattern)))?.color || null;
}

function segmentPoints(segment) {
  if (segment.encoded_polyline) {
    const decoded = decodePolyline(segment.encoded_polyline);
    if (decoded.length) return decoded;
  }
  return fallbackSegmentPoints(segment);
}

function routeIdentity(route) {
  const segments = segmentsForRoute(route);
  return JSON.stringify({
    combo: route.combo_id,
    duration: route.total_duration_min,
    cost: route.total_cost_twd,
    flow: segments.map((segment) => [segment.mode, segment.from, segment.to]),
  });
}

function isSameRoute(left, right) {
  return routeIdentity(left) === routeIdentity(right);
}

function isBestMatchRoute(plan) {
  const best = state.response?.recommendations?.["綜合推薦方案"];
  return best ? isSameRoute(plan, best) : false;
}

function fitToBounds(bounds) {
  if (!bounds.length) return;
  requestAnimationFrame(() => {
    refreshMapSize();
    const padding =
      window.innerWidth <= 760
        ? {paddingTopLeft: [34, 220], paddingBottomRight: [34, 80]}
        : state.sidebarMode === "minimized"
          ? {paddingTopLeft: [92, 86], paddingBottomRight: [64, 80]}
          : {paddingTopLeft: [460, 86], paddingBottomRight: [64, 80]};
    state.map.fitBounds(bounds, {...padding, maxZoom: 15});
  });
}

function pin(point, className) {
  return L.marker(point, {
    pane: "routePins",
    icon: L.divIcon({
      className: `route-pin ${className}`,
      html: "<span></span>",
      iconSize: [34, 34],
      iconAnchor: [17, 28],
    }),
  });
}

function clearMap() {
  state.alternativeLayer?.clearLayers();
  state.selectedLayer?.clearLayers();
  state.markerLayer?.clearLayers();
}

function fallbackSegmentPoints(segment) {
  const start = asLatLng(segment.start_location);
  const end = asLatLng(segment.end_location);
  return start && end ? estimatedPathPoints(start, end) : [];
}

function estimatedPathPoints(start, end) {
  if (samePoint(start, end)) return [start];
  const latDelta = end[0] - start[0];
  const lngDelta = end[1] - start[1];
  const distance = Math.hypot(latDelta, lngDelta);
  const offset = Math.min(Math.max(distance * 0.12, 0.00035), 0.0035);
  const normalLat = distance ? -lngDelta / distance : 0;
  const normalLng = distance ? latDelta / distance : 0;
  const points = [];
  for (let index = 0; index <= 8; index += 1) {
    const t = index / 8;
    const curve = Math.sin(Math.PI * t) * offset;
    points.push([
      start[0] + latDelta * t + normalLat * curve,
      start[1] + lngDelta * t + normalLng * curve,
    ]);
  }
  return points;
}

function firstLocation(segments, key) {
  for (const segment of segments) {
    const point = asLatLng(segment[key]);
    if (point) return point;
  }
  return null;
}

function lastLocation(segments, key) {
  for (let index = segments.length - 1; index >= 0; index -= 1) {
    const point = asLatLng(segments[index][key]);
    if (point) return point;
  }
  return null;
}

function asLatLng(value) {
  const lat = Number(value?.lat);
  const lng = Number(value?.lng);
  if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
  return [lat, lng];
}

function decodePolyline(encoded) {
  const points = [];
  let index = 0;
  let lat = 0;
  let lng = 0;

  while (index < encoded.length) {
    const latResult = decodePolylineValue(encoded, index);
    index = latResult.index;
    lat += latResult.value;

    const lngResult = decodePolylineValue(encoded, index);
    index = lngResult.index;
    lng += lngResult.value;

    points.push([lat / 1e5, lng / 1e5]);
  }
  return points;
}

function decodePolylineValue(encoded, startIndex) {
  let result = 0;
  let shift = 0;
  let index = startIndex;
  let byte = null;

  do {
    byte = encoded.charCodeAt(index) - 63;
    index += 1;
    result |= (byte & 0x1f) << shift;
    shift += 5;
  } while (byte >= 0x20 && index < encoded.length);

  const value = result & 1 ? ~(result >> 1) : result >> 1;
  return {value, index};
}

function segmentTitle(segment, index) {
  const mode = modeLabels[segment.mode] || segment.mode || "Route";
  return `${index + 1}. ${mode}: ${segment.from || "start"} -> ${segment.to || "destination"}`;
}

function normalizeStepMode(mode) {
  const value = String(mode || "").toUpperCase();
  if (value === "WALK") return "walk";
  if (value === "DRIVE") return "taxi";
  if (value === "BICYCLE") return "bike";
  if (value === "TWO_WHEELER") return "motor";
  if (value === "TRANSIT") return "transit";
  return String(mode || "walk").toLowerCase();
}

function modeFlow(modes = []) {
  const compact = compactModeFlow(modes);
  if (compact) return compact;
  const flow = [];
  modes.forEach((mode) => {
    const label = modeLabels[mode] || mode;
    if (flow[flow.length - 1] !== label) flow.push(label);
  });
  return flow.join(" -> ") || "Route";
}

function routeDisplayName(route) {
  const modes = route?.modes || route?.mode_sequence || segmentsForRoute(route).map((segment) => segment.mode);
  return modeFlow(modes);
}

function compactModeFlow(modes = []) {
  const values = (modes || []).filter(Boolean);
  if (!values.length) return "";
  const nonWalk = values.filter((mode) => mode !== "walk");
  if (!nonWalk.length) return modeLabels.walk;
  const compact = [];
  nonWalk.forEach((mode) => {
    const normalized = mode === "shared_car" ? "rental_car" : mode;
    const label = modeLabels[normalized] || normalized;
    if (compact[compact.length - 1] !== label) compact.push(label);
  });
  return compact.join(" -> ");
}

function routeSummary(route) {
  return `${routeDisplayName(route)} · ${formatDuration(route.total_duration_min)} · ${formatCost(route.total_cost_twd)}`;
}

function routeDetailSummary(route) {
  const segments = segmentsForRoute(route);
  if (isWalkOnlyRoute(route)) {
    return modeLabels.walk;
  }
  const nodes = [];
  segments.forEach((segment) => {
    const from = summaryNodeLabel(segment.from, segment.mode);
    const to = summaryNodeLabel(segment.to, segment.mode);
    if (from && nodes[nodes.length - 1] !== from) nodes.push(from);
    if (to && nodes[nodes.length - 1] !== to) nodes.push(to);
  });
  if (nodes.length >= 2) {
    return nodes.slice(0, 5).join(" -> ") + (nodes.length > 5 ? " -> ..." : "");
  }
  return modeFlow(route.modes || route.mode_sequence || segments.map((segment) => segment.mode));
}

function isWalkOnlyRoute(route) {
  const modes = route?.modes || route?.mode_sequence || segmentsForRoute(route).map((segment) => segment.mode);
  return modes.length > 0 && modes.every((mode) => mode === "walk");
}

function summaryNodeLabel(value, mode) {
  const text = String(value || "").trim();
  if (!text) return "";
  return isCoordinateLabel(text) ? modeLabels[mode] || mode || "Route" : text;
}

function isCoordinateLabel(value) {
  return /^-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?$/.test(String(value || "").trim());
}

function showNotice(message) {
  $("noticeBar").hidden = false;
  $("noticeBar").textContent = message;
}

function formatDuration(value) {
  return value === null || value === undefined ? "-- min" : `${value} min`;
}

function formatCost(value) {
  return value === null || value === undefined ? "NT$--" : `NT$${value}`;
}

function formatDistance(value) {
  if (value === null || value === undefined) return "-- km";
  const number = Number(value);
  if (!Number.isFinite(number)) return `${value} km`;
  return `${Math.round(number * 100) / 100} km`;
}

function humanizeWarning(warning) {
  const normalized = String(warning || "").toLowerCase();
  if (normalized.includes("429") || normalized.includes("quota") || normalized.includes("resource_exhausted") || warning.includes("配額")) {
    return "Google Routes daily quota is exhausted. Estimated fallback routes are shown.";
  }
  if (warning.includes("transit fare") || warning.includes("費用")) {
    return "部分大眾運輸票價未由地圖服務提供，系統已用可用資料估算。";
  }
  if (warning.includes("departure_time")) {
    return "即時出發時間已自動調整為可查詢的最近時間。";
  }
  return "部分路線資料由系統補齊，結果仍可比較使用。";
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function autoResizeInput() {
  const input = $("tripText");
  input.scrollLeft = input.scrollWidth;
}

function formatRentalCost(total, perPerson) {
  const passengers = Number(state.response?.trip?.preferences?.num_passengers || 1);
  if (passengers > 1 && perPerson) {
    return `總計 NT$${total}（每人約 NT$${perPerson}）`;
  }
  return formatCost(total);
}

function updateRentalSelection(select) {
  const option = select.selectedOptions?.[0];
  const segment = select.closest(".segment");
  if (!option || !segment) return;
  const total = Number(option.dataset.totalCost || 0);
  const perPerson = Number(option.dataset.perPersonCost || 0);
  const costNode = segment.querySelector("[data-rental-cost]");
  const note = segment.querySelector(".rental-price-note");
  if (costNode) {
    costNode.textContent = formatRentalCost(total, perPerson);
  }
  if (note) {
    const parts = [
      option.dataset.dayType || "weekday",
      `${option.dataset.rentalHours || 1} hr`,
      `${option.dataset.vehicleCount || 1} vehicle${Number(option.dataset.vehicleCount) > 1 ? "s" : ""}`,
    ];
    if (option.dataset.hourlyPrice) parts.push(`${formatCost(Number(option.dataset.hourlyPrice))}/hr`);
    if (perPerson) parts.push(`${formatCost(perPerson)}/person`);
    note.textContent = parts.join(" · ");
  }
}

document.addEventListener("change", (event) => {
  const rentalSelect = event.target.closest("[data-rental-segment]");
  if (rentalSelect) {
    updateRentalSelection(rentalSelect);
  }
});

document.addEventListener("click", (event) => {
  const card = event.target.closest(".route-card");
  if (card?.dataset.primaryTag) {
    const nextRoute = state.response?.recommendations?.[card.dataset.primaryTag] || null;
    const current = selectedRoute();
    const isRepeatClick =
      !state.detailView && current && nextRoute && isSameRoute(current, nextRoute);
    state.selectedTag = card.dataset.primaryTag;
    state.selectedPlanIndex = null;
    renderRecommendations();
    renderOptions();
    if (isRepeatClick) {
      renderSelectedRouteDetails();
    } else {
      selectRouteForMap();
    }
    setSidebarMode("results");
    return;
  }

  const option = event.target.closest(".option-item");
  if (option?.dataset.planIndex) {
    const nextIndex = Number(option.dataset.planIndex);
    const isRepeatClick = !state.detailView && state.selectedPlanIndex === nextIndex;
    state.selectedPlanIndex = nextIndex;
    state.selectedTag = null;
    renderRecommendations();
    renderOptions();
    if (isRepeatClick) {
      renderSelectedRouteDetails();
    } else {
      selectRouteForMap();
    }
    setSidebarMode("results");
  }
});

$("routeForm").addEventListener("submit", (event) => {
  event.preventDefault();
  runPipeline();
});

$("closeResults").addEventListener("click", () => resetResults({preserveText: true}));

$("backToRoutes").addEventListener("click", () => {
  state.detailView = false;
  renderRecommendations();
  renderOptions();
  selectRouteForMap();
  setSidebarMode("results");
});

$("sidebarToggle").addEventListener("click", () => {
  if (state.sidebarMode === "minimized") {
    setSidebarMode(state.response ? "results" : "search");
  } else {
    setSidebarMode("minimized");
  }
});

$("tripText").addEventListener("input", autoResizeInput);

initMap();
renderEmpty();
autoResizeInput();
