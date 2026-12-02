/* Схема депо: пути, стрелки и вагоны. Клики по путям и вагонам, приближение и сдвиг. */
"use strict";
window.DepotMap = function (svg, geo, handlers) {
  const NS = "http://www.w3.org/2000/svg";
  let state = null, marks = {}, box = null, preset = "tracks", drag = null, dragged = false;

  const add = (parent, tag, cls, attrs) => {
    const node = document.createElementNS(NS, tag);
    if (cls) node.setAttribute("class", cls);
    for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, v);
    parent.append(node);
    return node;
  };
  const path = points => points.map(p => p.join(",")).join(" ");
  const line = (parent, points, cls) => add(parent, "polyline", cls, {points: path(points)});
  const dist = (a, b) => Math.hypot(b[0] - a[0], b[1] - a[1]);
  const total = points => points.slice(1).reduce((s, p, i) => s + dist(points[i], p), 0);

  // Точки пути от выездного конца: так же записаны и вагоны.
  const fromExit = id => geo.exit_end[id] === "end" ? geo.tracks[id].slice().reverse() : geo.tracks[id];

  /* Кусок ломаной между расстояниями a и b от начала. */
  function slice(points, a, b) {
    const out = [];
    let passed = 0;
    for (let i = 1; i < points.length; i++) {
      const p = points[i - 1], q = points[i], len = dist(p, q);
      if (!len) continue;
      const at = d => [p[0] + (q[0] - p[0]) * (d - passed) / len, p[1] + (q[1] - p[1]) * (d - passed) / len];
      if (!out.length && a <= passed + len) out.push(at(Math.max(a, passed)));
      if (out.length) {
        out.push(at(Math.min(b, passed + len)));
        if (b <= passed + len) break;
      }
      passed += len;
    }
    return out;
  }

  const bounds = points => {
    const xs = points.map(p => p[0]), ys = points.map(p => p[1]);
    return {x: Math.min(...xs), y: Math.min(...ys), w: Math.max(...xs) - Math.min(...xs), h: Math.max(...ys) - Math.min(...ys)};
  };
  const pad = (b, m) => ({x: b.x - m, y: b.y - m, w: b.w + 2 * m, h: b.h + 2 * m});
  // Стоянки Ю и Зд и пути, где сейчас стоят вагоны.
  const parked = () => Object.entries(geo.tracks)
    .filter(([id]) => /^[ЮЗ]/.test(id) || (state && state.tracks.some(t => t.id === id && t.wagons.length)))
    .flatMap(([, p]) => p);
  const PRESETS = {
    // Основные пути с вагонами и манёвр текущего шага.
    tracks: () => pad(bounds(parked().concat((marks.trail || []).flat())), 12),
    depot: () => ({...geo.bounds}),
  };

  /* Рабочая зона: стоянки Ю и Зд, пути с вагонами и все манёвры ночи (marks.area).
     Дальше неё схему не отдалить и не увести. */
  const AREA = () => {
    const used = new Set((marks.area && marks.area.tracks) || []);
    return pad(bounds(Object.entries(geo.tracks)
      .filter(([id]) => /^[ЮЗ]/.test(id) || used.has(id) || (state && state.tracks.some(t => t.id === id && t.wagons.length)))
      .flatMap(([, p]) => p).concat(((marks.area && marks.area.trails) || []).flat(), (marks.trail || []).flat())), 12);
  };

  /* Пределы масштаба от начального вида (стоянки без манёвра):
     отдалить - в 1,2 раза дальше, приблизить - не больше чем вдвое. */
  const ZOOM_OUT = 1.2, ZOOM_IN = 2;
  const home = () => fit(pad(bounds(parked()), 12)).w;
  const widest = () => home() * ZOOM_OUT, narrowest = () => home() / ZOOM_IN;

  /* Рамка не уходит за рабочую зону; если шире неё - зона по центру. */
  function clamp(b) {
    const a = fit(AREA()), out = {...b};
    if (out.w >= a.w) {
      out.x = a.x + (a.w - out.w) / 2; out.y = a.y + (a.h - out.h) / 2;
      return out;
    }
    out.x = Math.min(Math.max(out.x, a.x), a.x + a.w - out.w);
    out.y = Math.min(Math.max(out.y, a.y), a.y + a.h - out.h);
    return out;
  }

  /* Растягиваем рамку под пропорции окна, чтобы карта заполняла его без полей. */
  function fit(b) {
    const ratio = (svg.clientWidth || 800) / (svg.clientHeight || 500);
    const out = {...b};
    if (out.w / out.h < ratio) { const w = out.h * ratio; out.x -= (w - out.w) / 2; out.w = w; }
    else { const h = out.w / ratio; out.y -= (h - out.h) / 2; out.h = h; }
    return out;
  }

  function draw() {
    if (!state || !box) return;
    svg.textContent = "";
    svg.setAttribute("viewBox", `${box.x} ${box.y} ${box.w} ${box.h}`);
    const unit = box.w / (svg.clientWidth || 800);       // метров в одном пикселе экрана
    const ground = add(svg, "g");

    geo.background.forEach(p => line(ground, p, "m-bg"));

    const rails = add(svg, "g"), trail = add(svg, "g"), cars = add(svg, "g"), tags = add(svg, "g");
    // Путь, которым едет вагон на текущем шаге перестановки.
    (marks.trail || []).forEach(p => line(trail, p, "m-trail"));
    for (const track of state.tracks) {
      const points = fromExit(track.id), length = total(points);
      const hot = marks.hot === track.id, chosen = marks.track === track.id;
      line(rails, points, "m-track" + (hot ? " hot" : "") + (chosen ? " chosen" : ""));

      // Широкая невидимая полоса: по тонкой линии трудно попасть.
      const hit = line(rails, points, "m-hit");
      hit.dataset.track = track.id;
      add(hit, "title").textContent = "Путь " + handlers.name(track.id) + ": нажмите, чтобы посмотреть";

      // Стрелка на выездном конце.
      const tip = points[0], next = slice(points, 0, Math.min(12, length)).at(-1);
      const angle = Math.atan2(tip[1] - next[1], tip[0] - next[0]) * 180 / Math.PI;
      add(rails, "path", "m-arrow", {d: "M0,-3 L6,0 L0,3 Z", transform: `translate(${tip[0]},${tip[1]}) rotate(${angle})`});

      let offset = Math.max(0, (length - track.length_m) / 2);
      for (const w of track.wagons) {
        const piece = slice(points, offset + 0.5, offset + w.length_m - 0.5);
        offset += w.length_m + state.gap_m;
        if (piece.length < 2) continue;
        const cls = ["m-car", w.length_m > 25 ? "long" : "", w.run ? "" : "none", w.ok ? "" : "broken",
          w.parked ? "" : "plan", w.blocked ? "blocked" : "",
          marks.picked === w.id ? "picked" : marks.moving === w.id ? "moving" : (marks.risk && marks.risk.has(w.id) ? "risk" : "")].join(" ");
        const group = add(cars, "g", cls);
        group.dataset.wagon = w.id;
        line(group, piece, "m-car-edge");
        line(group, piece, "m-car-body");
        const mid = slice(piece, total(piece) / 2, total(piece) / 2 + 0.1)[0];
        let turn = Math.atan2(piece.at(-1)[1] - piece[0][1], piece.at(-1)[0] - piece[0][0]) * 180 / Math.PI;
        if (turn > 90) turn -= 180;
        if (turn < -90) turn += 180;
        if (5 / unit >= 7) {             // номер пишем, только когда его можно прочитать
          add(group, "text", "m-car-text", {x: mid[0], y: mid[1] + 1.8, transform: `rotate(${turn} ${mid[0]} ${mid[1]})`})
            .textContent = w.id.replace("Т-", "");
        }
        add(group, "title").textContent = w.id + (!w.ok ? ", неисправен" : w.departure ? ", выезд в " + w.departure : ", в резерве");
      }
    }

    // Названия путей - ближе к въездному концу. Каждому берётся первое место, не занятое другими.
    const size = Math.max(6.5, Math.min(12 * unit, 9));
    const taken = [];
    for (const track of state.tracks) {
      const points = fromExit(track.id), length = total(points);
      const text = handlers.name(track.id), width = size * (text.length * 0.62 + 0.8), height = size * 1.44;
      const free = q => taken.every(t => Math.abs(t[0] - q[0]) >= (t[2] + width) / 2 + 1 || Math.abs(t[1] - q[1]) >= height + 0.5);
      let p = null;
      for (let at = length - 6; at > 0 && !p; at -= 7) {
        const q = slice(points, at, at + 0.1)[0];
        if (free(q)) p = q;
      }
      p = p || slice(points, length / 2, length / 2 + 0.1)[0];
      taken.push([p[0], p[1], width]);
      const tag = add(tags, "g", "m-tag" + (marks.hot === track.id ? " hot" : "") + (marks.track === track.id ? " chosen" : ""));
      tag.dataset.track = track.id;
      add(tag, "rect", "", {x: p[0] - width / 2, y: p[1] - height / 2, width, height, rx: size * 0.4});
      add(tag, "text", "", {x: p[0], y: p[1] + size * 0.36, "font-size": size}).textContent = text;
    }

    const [gx, gy] = geo.gate;
    add(tags, "circle", "m-gate", {cx: gx, cy: gy, r: Math.max(4, 6 * unit)});
    add(tags, "text", "m-gate-text", {x: gx + 10 * unit, y: gy - 8 * unit, "font-size": 13 * unit,
      "stroke-width": 3.5 * unit}).textContent = "Выезд";
  }

  function zoom(factor, cx = box.x + box.w / 2, cy = box.y + box.h / 2) {
    const w = Math.max(narrowest(), Math.min(box.w * factor, widest()));
    const k = w / box.w;
    box = clamp({x: cx - (cx - box.x) * k, y: cy - (cy - box.y) * k, w, h: box.h * k});
    preset = null;
    draw();
  }

  const toMap = (clientX, clientY) => {
    const r = svg.getBoundingClientRect();
    return [box.x + (clientX - r.left) / r.width * box.w, box.y + (clientY - r.top) / r.height * box.h];
  };

  svg.addEventListener("pointerdown", e => { drag = {x: e.clientX, y: e.clientY, box: {...box}}; dragged = false; });
  window.addEventListener("pointermove", e => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!dragged && Math.hypot(dx, dy) < 5) return;
    dragged = true; preset = null;
    const unit = drag.box.w / svg.clientWidth;
    box = clamp({...drag.box, x: drag.box.x - dx * unit, y: drag.box.y - dy * unit});
    draw();
  });
  window.addEventListener("pointerup", () => { drag = null; });
  window.addEventListener("pointercancel", () => { drag = null; });
  // Щипок на трекпаде приходит как колесо с Ctrl. Обычная прокрутка листает страницу.
  svg.addEventListener("wheel", e => {
    if (!e.ctrlKey) return;
    e.preventDefault();
    zoom(Math.exp(e.deltaY * 0.01), ...toMap(e.clientX, e.clientY));
  }, {passive: false});
  // Двойной щелчок - вернуть исходный вид.
  svg.addEventListener("dblclick", () => { preset = "tracks"; box = fit(PRESETS.tracks()); draw(); });
  svg.addEventListener("click", e => {
    if (dragged) { dragged = false; return; }
    const car = e.target.closest("[data-wagon]"), track = e.target.closest("[data-track]");
    if (car) handlers.wagon(car.dataset.wagon);
    else if (track) handlers.track(track.dataset.track);
  });
  new ResizeObserver(() => { if (box) { box = clamp(fit(preset ? PRESETS[preset]() : box)); draw(); } }).observe(svg);

  return {
    update(nextState, nextMarks) {
      state = nextState; marks = nextMarks || {};
      // Пока пользователь сам не двигал карту, вид следует за шагами плана.
      box = !box || preset ? fit(PRESETS[preset || "tracks"]()) : box;
      box = clamp(box);
      draw();
    },
    show(name) { preset = name; box = fit(PRESETS[name]()); draw(); },
    zoomIn() { zoom(0.8); },
    zoomOut() { zoom(1 / 0.8); },
    get preset() { return preset; },
  };
};
