'use strict';
/* Backlog ASP. Todo el texto de los datos se inserta con textContent (nunca innerHTML). */

const S = {
  me: null, casos: [], hoy: null, kgbFecha: null, cargado: {},
  f: { q: '', opcion: '', tienda: '', estado: '', alerta: '', guia: '', motivo: '', letrero: '', superAsp: false, cerrados: false },
  grupo: '', orden: 'prioridad', colapsados: new Set(), sel: null, selec: new Set(),
};
const puedeEditar = () => !!(S.me && S.me.puede_editar);

// ------------------------------------------------------------------ utilidades
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'value') el.value = v;
    else if (k === 'checked') el.checked = !!v;
    else if (k === 'selected') el.selected = !!v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const $ = (s) => document.querySelector(s);
const vaciar = (el) => { while (el.firstChild) el.removeChild(el.firstChild); return el; };

function aDate(iso) { if (!iso) return null; const [y, m, d] = iso.slice(0, 10).split('-').map(Number); return new Date(y, m - 1, d); }
const DIAS = ['dom', 'lun', 'mar', 'mié', 'jue', 'vie', 'sáb'];
const MESES = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];
const fLarga = new Intl.DateTimeFormat('es-CO', { day: '2-digit', month: '2-digit', year: 'numeric' });
const fecha = (iso) => { if (!iso) return '—'; const d = aDate(iso); return `${DIAS[d.getDay()]} ${d.getDate()} ${MESES[d.getMonth()]}`; };
const fechaLarga = (iso) => (iso ? fLarga.format(aDate(iso)) : '—');
const diasEntre = (a, b) => Math.round((aDate(b) - aDate(a)) / 86400000);
const dinero = (v, mon) => (v === null || v === undefined ? '—'
  : new Intl.NumberFormat('es-CO', { style: 'currency', currency: mon || 'USD', maximumFractionDigits: 0 }).format(v));
const hoyISO = () => S.hoy || new Date().toISOString().slice(0, 10);

let avisoT;
function aviso(msg, error) {
  const el = $('#aviso');
  el.textContent = msg; el.className = error ? 'error' : ''; el.hidden = false;
  clearTimeout(avisoT); avisoT = setTimeout(() => { el.hidden = true; }, error ? 6000 : 3500);
}

async function api(method, url, body, raw) {
  const init = { method, headers: {}, credentials: 'same-origin' };
  if (method !== 'GET') init.headers['X-CSRF-Token'] = S.me ? S.me.csrf : '';
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(body); }
  const r = await fetch(url, init);
  if (r.status === 401) { location.href = '/login'; throw new Error('Sesión expirada.'); }
  if (raw && r.ok) return r;
  const ct = r.headers.get('content-type') || '';
  const data = ct.includes('json') ? await r.json() : await r.text();
  if (!r.ok) {
    let msg = data && data.detail ? data.detail : (typeof data === 'string' && data.trim() ? data.trim().slice(0, 200) : r.statusText);
    if (Array.isArray(msg)) msg = msg.map((x) => x.msg).join('; ');
    // 404/405 de una ruta de la app o 500: se dice cuál consulta falló, para reportarlo (y si el servidor es de otra versión)
    if ([404, 405].includes(r.status) && /not found|method not allowed/i.test(msg)) msg = `El servidor no tiene esta función (${method} ${url.split('?')[0]}): probablemente corre una versión anterior y hay que reiniciarlo.`;
    else if (r.status >= 500 && !(data && data.ref)) msg = `${msg} (${method} ${url.split('?')[0]}, error ${r.status})`;
    throw new Error(msg);
  }
  return data;
}
const intentar = (fn) => async (...a) => { try { await fn(...a); } catch (e) { aviso(e.message, true); } };

function descargar(blob, nombre) {
  const a = h('a', { href: URL.createObjectURL(blob), download: nombre });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

// ------------------------------------------------------------------ arranque
async function iniciar() {
  S.me = await api('GET', '/api/me');
  avisoVersion();
  S.me.pestanas = S.me.pestanas || ['casos', 'guias', 'partes', 'ceva', 'correos', 'contactos', 'indicadores', 'reportes', 'cargas', 'admin', 'usuario'];   // servidor de otra versión
  for (const k of ['motivos', 'causas_eta', 'tipos_upgrade', 'temas', 'propuestas', 'aprobacion', 'estados', 'roles']) S.me[k] = S.me[k] || [];   // servidor de otra versión
  aplicarTema(S.me.tema);
  S.hoy = S.me.hoy;
  $('#quien').textContent = `${S.me.full_name || S.me.username} (${S.me.rol_nombre || S.me.role})`;
  document.querySelectorAll('#tabs button').forEach((b) => { b.hidden = !S.me.pestanas.includes(b.dataset.tab); });   // cada rol ve solo sus pestañas
  document.body.classList.toggle('sin-precios', !S.me.ver_precios);
  $('#salir').addEventListener('click', intentar(async () => { await api('POST', '/api/logout'); location.href = '/login'; }));
  document.querySelectorAll('#tabs button').forEach((b) => b.addEventListener('click', () => mostrar(b.dataset.tab)));
  if (S.me.must_change_pw) return cambiarClave(true);
  BORRADORES.limpiarViejos();
  pintarFuentes();
  montarCampana();
  await cargarCasos();
  mostrar(S.me.pestanas[0]);
  insigniaCorreos();
  insigniaReservas();
}

// Si el servidor corre otro código que esta pantalla (se bajaron cambios y la app no se reinició), varias funciones fallan.
function avisoVersion() {
  const v = S.me.version;
  const msg = !v ? 'El servidor está corriendo una versión anterior a esta pantalla y varias funciones van a fallar. Pida a TI que cierre y vuelva a abrir la aplicación y que corra el diagnóstico (poetry run backlog-diagnostico).'
    : v.reinicio_pendiente ? `El código del servidor se actualizó después de que la aplicación arrancó (${(v.arranque || '').replace('T', ' ')}). Pida a TI que la reinicie para que tome los cambios.` : null;
  document.getElementById('aviso-version')?.remove();
  if (msg) document.querySelector('header.top').after(h('div', { class: 'aviso-version', id: 'aviso-version', role: 'alert' }, msg));
}

function pintarFuentes() {
  const u = S.me.ultimas_cargas || {};
  const item = (label, iso) => {
    const viejo = iso && diasEntre(iso, hoyISO()) > 1;
    return h('span', {}, `${label}: `, h('strong', { class: viejo ? 'viejo' : '' }, iso ? fecha(iso) : 'sin cargar'));
  };
  vaciar($('#fuentes')).append(
    h('span', {}, 'Hoy: ', h('strong', {}, fecha(hoyISO()))),
    item('Backlog', u.backlog), item('KGB', u.kgb), item('Open Orders', u.openorders), item('Inventario', u.inventario), item('CEVA', u.ceva), item('ZROS', u.zros), item('Último reporte a Apple', u.reporteapple), item('Precios', u.precios), item('Precios FG', u.preciosfg), item('Sustitutos', u.sustitutos), item('Tiendas', u.shipto),
    h('span', {}, `Cumplimiento de 1ª ETA: despachado en la primera ETA o antes · Plazo de alertas: ETA + ${S.me.tolerancia} días`),
  );
}

const vistas = { casos: pintarCasos, reservas: pintarReservas, guias: pintarGuias, partes: pintarPartes, ceva: pintarCeva, miami: pintarMiami, correos: pintarCorreos, contactos: pintarContactos, indicadores: pintarIndicadores, reportes: pintarReportes, cargas: pintarCargas, admin: pintarAdmin, solicitudes: pintarSolicitudes, usuario: pintarUsuario };
function mostrar(tab) {
  if (tab !== 'solicitudes' && !S.me.pestanas.includes(tab)) tab = S.me.pestanas[0];        // solicitudes se abre desde la campana
  if (tab !== 'casos') soltarCaso();
  document.querySelectorAll('#tabs button').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.tab === tab || (tab === 'solicitudes' && b.dataset.tab === 'casos'))));
  document.querySelectorAll('.vista').forEach((v) => { v.hidden = v.id !== `v-${tab}`; });
  intentar(vistas[tab])();
}

async function cargarCasos() {
  const r = await api('GET', `/api/cases?incluir_cerrados=${S.f.cerrados ? 1 : 0}`);
  S.casos = r.casos; S.hoy = r.hoy; S.kgbFecha = r.kgb_fecha;
}

// ------------------------------------------------------------------ casos
function opciones(valores, actual, todos) {
  return [h('option', { value: '' }, todos), ...valores.map((v) => h('option', { value: v, selected: v === actual }, v))];
}
const unicos = (arr) => [...new Set(arr.filter(Boolean))].sort((a, b) => a.localeCompare(b, 'es'));

// Varias búsquedas separadas por comas (basta con que una coincida). Entre comillas, el texto va tal cual, con sus comas.
function terminosBusqueda(q) {
  return (q.toLowerCase().match(/"[^"]*"|[^,;"]+/g) || []).map((x) => x.replace(/"/g, '').trim()).filter(Boolean);
}

function filtrados() {
  const f = S.f; const terminos = terminosBusqueda(f.q);
  return S.casos.filter((c) => {
    if (f.opcion && c.option_short !== f.opcion) return false;
    if (f.tienda && c.list_name !== f.tienda) return false;
    if (f.estado && c.estado !== f.estado) return false;
    // un caso finalizado sale de la lista (se ve con «Incluir cerrados» o filtrando por su estado)
    if (c.finalizado && !f.cerrados && f.estado !== c.estado) return false;
    if (f.motivo === '__sin__' && c.motivo) return false;
    if (f.motivo === '__miss__' && !c.posible_miss) return false;
    if (f.motivo && !f.motivo.startsWith('__') && c.motivo !== f.motivo) return false;
    if (f.superAsp && !c.super_asp) return false;
    if (f.letrero && !letreros(c).some((l) => !l.apagado && (f.letrero === 'cualquiera' || l.tipo === f.letrero))) return false;
    if (f.guia && !c.tracking_list.includes(f.guia)) return false;
    if (f.alerta === 'rojo' && c.nivel !== 'rojo') return false;
    if (f.alerta === 'eta' && !(c.pendiente && c.eta_anterior && c.eta_causa)) return false;
    if (f.alerta === 'con' && !['rojo', 'ambar'].includes(c.nivel)) return false;
    if (f.alerta === 'sin' && ['rojo', 'ambar'].includes(c.nivel)) return false;
    if (f.alerta.startsWith('code:') && !c.alerts.some((a) => a.code === f.alerta.slice(5))) return false;
    if (f.alerta === 'sustituto' && !c.sustituto_disponible) return false;
    if (terminos.length) {
      const txt = [c.key_notif, c.list_name, c.assembly, c.description, c.material_desc, c.product_description, c.po_number,
        c.serial_no, c.comments_jenny, c.responsable, c.sku_reemplazo, ...c.tracking_list].join(' ').toLowerCase();
      if (!terminos.some((q) => txt.includes(q))) return false;
    }
    return true;
  });
}

const ORDENES = {
  prioridad: (a, b) => a.prioridad - b.prioridad,
  limite: (a, b) => (a.dias_limite ?? 9999) - (b.dias_limite ?? 9999),
  eta: (a, b) => (a.dias_eta ?? 9999) - (b.dias_eta ?? 9999),
  edad: (a, b) => (b.edad ?? 0) - (a.edad ?? 0),
  edadDespacho: (a, b) => (b.edad_despacho ?? 0) - (a.edad_despacho ?? 0),
  tienda: (a, b) => (a.list_name || '').localeCompare(b.list_name || '', 'es'),
};
const GRUPOS = {
  tienda: (c) => c.list_name || c.ship_to,
  opcion: (c) => c.option_short,
  estado: (c) => (c.source_status === 'cerrado' ? 'Cerrado en el reporte' : c.estado),
  guia: (c) => c.tracking_list[0] || 'Sin guía',
  parte: (c) => `${c.assembly} ${c.description || ''}`.trim(),
  nivel: (c) => ({ rojo: 'Alerta roja', ambar: 'Alerta ámbar', info: 'Informativo', ok: 'Sin alertas' }[c.nivel]),
};

const ALERTAS_NOMBRE = {
  FUERA_FR: 'Venció el plazo (ETA + tolerancia)', RIESGO_FR: 'Despacho después del límite', SIN_MARGEN: 'Sin margen en el plazo',
  OH_DEMORADO: 'OH demorado', ETA_NO_HABIL: 'ETA en día no hábil', GUIA_NO_KGB: 'Guía no aparece en KGB',
  GUIA_SIN_PARTE: 'Guía sin la parte', ETA_ANTES_KGB: 'ETA antes de la llegada KGB', GUIA_RETRASADA: 'Guía retrasada', FUERA_SLA_APPLE: 'Fuera de SLA Apple',
  SIN_RECEPCION: 'Llegada sin recepción', POSIBLE_DOBLE_COMPRA: 'Miami con parte en KGB', KAM_PENDIENTE: 'Esperando a la ACM',
  DESPACHADO_SIGUE: 'Despachado y sigue en reporte', REABIERTO: 'Reabierto: no salió del backlog', NO_SALIO_BACKLOG: 'Finalizado y sigue en el backlog: revisar', DESPACHO_VENCIDO: 'Despacho vencido sin finalizar', SIN_GUIA: 'In Transit sin guía',
  COLOR_NO_COINCIDE: 'Reemplazo de otro color', RESERVA_SIN_STOCK: 'Reserva sin stock ni IWM',
  INV_DISPONIBLE: 'Se puede despachar con inventario propio', INV_OH_SIN_STOCK: 'OH sin inventario',
  MIAMI_EVALUAR: 'Miami: Apple lo trae antes', MIAMI_ATRASADA: 'Miami atrasada', MIAMI_SIN_COMPRA: 'Miami sin compra registrada',
  CEVA_DISPONIBLE: 'CEVA Colombia lo tiene', CEVA_ATRASADA: 'Compra a CEVA atrasada', CEVA_SIN_COMPRA: 'CEVA sin compra registrada',
  SUSTITUTO_EN_TRANSITO: 'Sustituto oficial en tránsito', CAMBIO_COLOR: 'Posible cambio de color',
  CAMBIAR_SOLUCION: 'En tránsito: cambiar de solución', LLEGA_TRAS_CIERRE: 'Llega después del cierre de recepción',
  GUIA_POR_REPORTAR: 'Guía por reportar (Ship No Pickup o fuera de SLA)',
};

function pintarCasos() {
  const v = vaciar($('#v-casos'));
  const f = S.f;
  const set = (k) => (ev) => { f[k] = ev.target.type === 'checkbox' ? ev.target.checked : ev.target.value; pintarTabla(); };
  const codigos = unicos(S.casos.flatMap((c) => c.alerts.map((a) => a.code)));
  v.append(h('div', { class: 'barra' },
    h('label', { class: 'campo' }, 'Buscar',
      h('input', { type: 'search', value: f.q, placeholder: 'Parte, equipo, caso, guía… varios con comas', oninput: set('q') })),
    h('label', { class: 'campo' }, 'Solución', h('select', { onchange: set('opcion') }, opciones(unicos(S.casos.map((c) => c.option_short)), f.opcion, 'Todas'))),
    h('label', { class: 'campo' }, 'Tienda', h('select', { onchange: set('tienda') }, opciones(unicos(S.casos.map((c) => c.list_name)), f.tienda, 'Todas'))),
    h('label', { class: 'campo' }, 'Estado', h('select', { onchange: set('estado') }, opciones(S.me.estados, f.estado, 'Todos'))),
    h('label', { class: 'campo' }, 'Motivo', h('select', { onchange: set('motivo') },
      [['', 'Todos'], ['__sin__', 'Sin motivo'], ['__miss__', 'Posible Miss por revisar'], ...S.me.motivos.map((m) => [m, m])]
        .map(([k, t]) => h('option', { value: k, selected: f.motivo === k }, t)))),
    h('label', { class: 'campo' }, 'Se puede resolver con', h('select', { id: 'f-letrero', onchange: set('letrero') },
      [['', 'Todos'], ['sustituto', 'Sustituto'], ['color', 'WUR por cambio de color'], ['ceva', 'Compra a CEVA Colombia'], ['cualquiera', 'Cualquiera de las tres']]
        .map(([k, t]) => h('option', { value: k, selected: f.letrero === k }, t)))),
    h('label', { class: 'campo' }, 'Alertas', h('select', { onchange: set('alerta') },
      h('option', { value: '' }, 'Todas'),
      h('option', { value: 'rojo', selected: f.alerta === 'rojo' }, 'Solo rojas'),
      h('option', { value: 'con', selected: f.alerta === 'con' }, 'Rojas y ámbar'),
      h('option', { value: 'eta', selected: f.alerta === 'eta' }, 'ETA cambió'),
      h('option', { value: 'sin', selected: f.alerta === 'sin' }, 'Sin alertas'),
      h('option', { value: 'sustituto', selected: f.alerta === 'sustituto' }, 'Con sustituto oficial disponible'),
      codigos.map((c) => h('option', { value: `code:${c}`, selected: f.alerta === `code:${c}` }, ALERTAS_NOMBRE[c] || c)))),
    f.guia ? h('label', { class: 'campo' }, 'Guía', h('button', { class: 'btn sec', type: 'button', onclick: () => { f.guia = ''; pintarCasos(); } }, `${f.guia} ✕`)) : null,
    h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: f.superAsp, onchange: set('superAsp') }), 'Solo Super ASP'),
    h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: f.cerrados, onchange: intentar(async (ev) => { f.cerrados = ev.target.checked; await cargarCasos(); pintarTabla(); }) }), 'Incluir cerrados'),
  ));
  v.append(h('div', { class: 'barra' },
    h('label', { class: 'campo' }, 'Agrupar por', h('select', { onchange: (ev) => { S.grupo = ev.target.value; S.colapsados.clear(); pintarTabla(); } },
      [['', 'Sin agrupar'], ['tienda', 'Tienda'], ['opcion', 'Solución'], ['estado', 'Estado'], ['nivel', 'Alerta'], ['guia', 'Guía'], ['parte', 'Parte']]
        .map(([k, t]) => h('option', { value: k, selected: S.grupo === k }, t)))),
    h('label', { class: 'campo' }, 'Ordenar por', h('select', { onchange: (ev) => { S.orden = ev.target.value; pintarTabla(); } },
      [['prioridad', 'Prioridad'], ['limite', 'Días al límite (ETA + tolerancia)'], ['eta', 'Días a la ETA'], ['edad', 'Edad (más antiguos)'], ['edadDespacho', 'Edad al despacho (mayor primero)'], ['tienda', 'Tienda']]
        .map(([k, t]) => h('option', { value: k, selected: S.orden === k }, t)))),
    h('span', { class: 'separa' }),
    puedeEditar() ? h('button', { class: 'btn sec', type: 'button', title: 'Todas las líneas del backlog, sin importar los filtros, en la plantilla de Apple',
      onclick: intentar(() => descargarBacklogExcel(null)) }, 'Descargar todo (Excel)') : null,
    S.me.ver_precios ? h('a', { class: 'btn sec', href: '/api/export/cases.csv' }, 'Exportar CSV') : null,
  ));
  if (puedeEditar()) v.append(h('div', { class: 'panel lote', id: 'lote', hidden: true }));
  v.append(h('div', { class: 'letreros', id: 'letreros' }));
  v.append(h('p', { class: 'resumen', id: 'resumen' }));
  v.append(h('div', { class: 'leyenda' },
    h('span', {}, h('i', { class: 'l-ventana' }), 'Ventana (ETA a ETA + tolerancia)'),
    h('span', {}, h('i', { class: 'l-hoy' }), 'Hoy'),
    h('span', {}, h('i', { class: 'l-llegada' }), 'Llegada'),
    h('span', {}, h('i', { class: 'l-despacho' }), 'Despacho posible: verde con margen, ámbar el último día, rojo fuera de la ventana'),
  ));
  v.append(h('div', { class: `lienzo${S.sel ? ' con-detalle' : ''}`, id: 'lienzo' },
    h('div', { class: 'marco', id: 'marco' }), S.sel ? h('aside', { class: 'detalle', id: 'detalle' }) : null));
  pintarTabla();
  if (S.sel) abrirDetalle(S.sel);
}

function carril(c) {
  const ini = -4; const fin = 17; const ancho = fin - ini;
  const pos = (iso) => { const d = diasEntre(hoyISO(), iso); return { pct: Math.min(100, Math.max(0, ((d - ini) / ancho) * 100)), fuera: d < ini || d > fin }; };
  const el = h('div', { class: 'carril' }, h('div', { class: 'eje' }));
  if (c.eta_jenny && c.limite_fr) {
    const a = pos(c.eta_jenny); const b = pos(c.limite_fr);
    const w = h('div', { class: 'ventana' }); w.style.left = `${a.pct}%`; w.style.width = `${Math.max(2, b.pct - a.pct)}%`; el.append(w);
  }
  const hoy = h('div', { class: 'hoy' }); hoy.style.left = `${pos(hoyISO()).pct}%`; el.append(hoy);
  if (c.llegada && c.llegada_fuente !== 'En inventario') {
    const p = pos(c.llegada); const m = h('div', { class: `llegada${p.fuera ? ' fuera' : ''}` }); m.style.left = `${p.pct}%`; el.append(m);
  }
  if (c.despacho_posible) {
    const p = pos(c.despacho_posible);
    let cls = 'despacho';
    if (c.finalizado) cls += ' hecho';
    else if (c.limite_fr && c.despacho_posible > c.limite_fr) cls += ' rojo';
    else if (c.limite_fr && c.despacho_posible === c.limite_fr) cls += ' ambar';
    const m = h('div', { class: `${cls}${p.fuera ? ' fuera' : ''}` }); m.style.left = `${p.pct}%`; el.append(m);
  }
  el.title = `Llegada: ${fechaLarga(c.llegada)} (${c.llegada_fuente})\nDespacho ${c.finalizado ? 'realizado' : c.despacho_comprometido ? 'comprometido' : 'posible'}: ${fechaLarga(c.despacho_posible)}\nVentana: ${fechaLarga(c.eta_jenny)} a ${fechaLarga(c.limite_fr)}`;
  return el;
}

// Letreros grandes: lo que se puede hacer con el caso sin esperar a la pieza original.
const LETREROS = { sustituto: 'Tiene sustituto', color: 'WUR por cambio de color', ceva: 'Se puede comprar por CEVA Colombia' };
function letreros(c) {
  if (!c.pendiente || c.source_status === 'cerrado') return [];
  const out = [];
  const sust = c.sustitutos_disponibles || [];
  const asignado = !!(c.inventario && c.inventario.via === 'sustituto');     // su unidad de inventario es de un sustituto
  if ((!c.inventario || asignado) && sust.length) {
    out.push({ tipo: 'sustituto', titulo: LETREROS.sustituto, detalle: (asignado ? `Unidad de inventario propio asignada a este caso: ${c.sustituto_asignado}. ` : '') + sust.map((x) => `${nombreSustituto(c, x.parte)}: ${[
      x.inventario ? `${x.inventario} en inventario` : null,
      x.transito ? `${x.transito} en tránsito (llega ${fecha(x.transito_edd)})` : null,
      x.ceva ? `${x.ceva} en CEVA` : null,
      x.open_orders ? `Open Orders ${fecha(x.open_orders)}` : null].filter(Boolean).join(', ')}`).join('; ') + '. No requiere aprobación de Apple.' });
  } else if (!c.inventario && (c.sustitutos_repartidos || []).length) {
    out.push({ tipo: 'sustituto', apagado: true, titulo: 'Tiene sustituto, ya repartido', detalle: `${c.sustitutos_repartidos.map((x) => `${x.parte} (${x.qty} unid.)`).join(', ')}: las unidades quedaron para casos con más prioridad.` });
  } else if (!c.inventario && c.sustitutos_oficiales.length) {
    out.push({ tipo: 'sustituto', apagado: true, titulo: 'Tiene sustituto, sin disponibilidad', detalle: `${c.sustitutos_oficiales.join(', ')}: no hay en inventario, tránsito, CEVA ni Open Orders.` });
  }
  if ((c.cambio_color || []).length) {
    out.push({ tipo: 'color', titulo: LETREROS.color, detalle: `Libre en nuestro inventario: ${c.cambio_color.join(', ')}. Requiere aprobación de Apple y que el cliente acepte.` });
  }
  if (c.ceva && !c.fecha_recepcion) {
    out.push({ tipo: 'ceva', titulo: LETREROS.ceva, detalle: `CEVA tiene ${c.ceva.parte}${c.ceva.via === 'sustituto' ? ' (sustituto oficial)' : ''}: ${c.ceva.qty} unid. No requiere aprobación de Apple.` });
  } else if ((c.ceva_repartido || []).length) {
    out.push({ tipo: 'ceva', apagado: true, titulo: 'CEVA Colombia lo tiene, ya repartido', detalle: `${c.ceva_repartido.map((x) => `${x.parte} (${x.qty} unid.)`).join(', ')}: las unidades quedaron para casos más antiguos.` });
  }
  return out;
}

const avisoCeva = () => {
  const f = (S.me.ultimas_cargas || {}).ceva;
  if (!f) return 'No hay ONHAND de CEVA cargado: el tablero no puede saber qué se puede comprar a CEVA. Súbalo en Cargas.';
  return diasEntre(f, hoyISO()) > 1 ? `El ONHAND de CEVA es del ${fecha(f)}: súbalo actualizado antes de comprar.` : null;
};

function pintarResumenLetreros() {
  const caja = $('#letreros');
  if (!caja) return;
  vaciar(caja);
  if ($('#f-letrero')) $('#f-letrero').value = S.f.letrero;
  for (const [tipo, titulo] of Object.entries(LETREROS)) {
    const n = S.casos.filter((c) => letreros(c).some((l) => l.tipo === tipo && !l.apagado)).length;
    const activo = S.f.letrero === tipo;
    caja.append(h('button', { type: 'button', class: `letrero ${tipo}${n ? '' : ' apagado'}`, 'aria-pressed': String(activo),
      onclick: () => { S.f.letrero = activo ? '' : tipo; pintarTabla(); } },
    h('b', {}, n), h('span', {}, titulo), activo ? h('small', {}, 'Filtrando (clic para quitar)') : null));
  }
  if (avisoCeva()) caja.append(h('p', { class: 'alerta rojo' }, avisoCeva()));
}

function filaCaso(c) {
  const est = c.source_status === 'cerrado'
    ? h('span', { class: 'etiqueta cerrado' }, `Cerrado ${fecha(c.closed_on)}`)
    : [h('span', { class: `etiqueta${['Despachado', 'Entregado'].includes(c.estado) ? ' despachado' : ''}` }, c.estado),
      c.novedad_despacho ? [' ', h('span', { class: 'etiqueta novedad', title: c.novedad_despacho }, 'Novedad')] : null];
  const dias = c.dias_eta;
  return h('tr', {
    class: `fila${S.sel === c.key_notif ? ' activa' : ''}${c.source_status === 'cerrado' ? ' cerrado' : ''}`,
    tabindex: 0, dataset: { key: c.key_notif },
    onclick: () => seleccionar(c.key_notif),
    onkeydown: (ev) => { if (ev.key === 'Enter') seleccionar(c.key_notif); },
  },
  puedeEditar() ? casillaCaso(c) : null,
  h('td', { class: 'nivel' }, h('span', { class: `punto ${c.nivel}`, title: c.alerts.map((a) => a.text).join('\n') || 'Sin alertas' })),
  h('td', {}, h('span', { class: 'caso' }, c.key_notif), BORRADORES.hay(c.key_notif) ? [' ', etiquetaBorrador()] : null, c.super_asp ? [' ', h('span', { class: 'etiqueta super' }, 'Super ASP')] : null,
    c.responsable ? h('span', { class: 'sub' }, c.responsable) : null),
  h('td', { class: 'tienda' }, c.list_name),
  h('td', {}, h('span', { class: 'parte' }, c.assembly), h('span', { class: 'sub desc', title: c.description || '' }, c.description),
    letreros(c).filter((l) => !l.apagado).map((l) => h('span', { class: `sello ${l.tipo}`, title: l.detalle }, l.titulo))),
  h('td', {}, h('span', { class: `etiqueta${c.option_short === 'OH' ? ' oh' : ''}` }, c.option_short),
    c.compra_miami ? h('span', { class: 'sub' }, `Miami comprada ${fecha(c.compra_miami.fecha_compra)}`) : null),
  h('td', { class: 'fecha' }, fecha(c.eta_ingram || c.eta_jenny),
  c.eta_ingram && c.eta_anterior && c.eta_causa ? h('span', { class: 'sub', title: c.eta_detalle || '' }, `Antes ${fecha(c.eta_anterior)}: ${c.eta_causa}`) : null,
  c.eta_ingram ? h('span', { class: `sub${dias !== null && dias < 0 ? ' dias-neg' : ''}`, title: 'Fecha original de Apple' }, c.eta_jenny ? `Apple ${fecha(c.eta_jenny)}${dias < 0 ? ' (vencida)' : ''}` : 'Apple sin fecha') : null),
  h('td', {}, carril(c)),
  h('td', { class: 'fecha c-despacho' }, fecha(c.despacho_posible), h('span', { class: 'sub' }, c.finalizado ? 'despachado' : c.despacho_comprometido ? 'comprometido' : c.llegada_fuente)),
  h('td', { class: 'num c-edad' }, c.edad ?? '—', c.edad_despacho !== null ? h('span', { class: 'sub' }, `${c.edad_despacho} al desp.`) : null),
  h('td', {}, est),
  h('td', { class: 'num c-precio' }, dinero(c.precio, c.moneda), c.precio !== null ? h('span', { class: 'sub' }, c.tipo_precio) : null),
  );
}

function pintarTabla() {
  const lista = filtrados().sort(ORDENES[S.orden]);
  const rojas = lista.filter((c) => c.nivel === 'rojo').length;
  const valor = lista.reduce((s, c) => s + (c.pendiente && c.precio ? c.precio : 0), 0);
  const res = vaciar($('#resumen'));
  res.append(h('b', {}, lista.length), ` líneas de ${S.casos.filter((c) => S.f.cerrados || S.f.estado === c.estado || !c.finalizado).length}`, ' | ', h('b', {}, rojas), ' con alerta roja',
    ' | ', h('b', {}, new Set(lista.map((c) => c.notifctn)).size), ' reparaciones', ...(S.me.ver_precios ? [' | valor pendiente ', h('b', {}, dinero(valor, lista[0]?.moneda))] : []),
    S.kgbFecha ? ` | KGB del ${fecha(S.kgbFecha)}` : ' | sin KGB cargado');
  pintarResumenLetreros();
  const marco = vaciar($('#marco'));
  if (!S.casos.length) {
    marco.append(h('div', { class: 'vacio' }, 'Aún no hay casos. Cargue el backlog del día en la pestaña Cargas.'));
    return;
  }
  const tbody = h('tbody');
  const cols = puedeEditar() ? 12 : 11;
  if (S.grupo) {
    const grupos = new Map();
    for (const c of lista) { const k = GRUPOS[S.grupo](c) || '—'; if (!grupos.has(k)) grupos.set(k, []); grupos.get(k).push(c); }
    for (const [k, filas] of grupos) {
      const r = filas.filter((c) => c.nivel === 'rojo').length;
      const val = filas.reduce((s, c) => s + (c.pendiente && c.precio ? c.precio : 0), 0);
      const colapsado = S.colapsados.has(k);
      tbody.append(h('tr', { class: 'grupo', onclick: () => { colapsado ? S.colapsados.delete(k) : S.colapsados.add(k); pintarTabla(); } },
        h('td', { colspan: cols }, `${colapsado ? '▸' : '▾'} ${k}`,
          h('span', { class: 'cuenta' }, `${filas.length} líneas`),
          r ? h('span', { class: 'cuenta roja' }, `${r} en rojo`) : null,
          val ? h('span', { class: 'cuenta' }, dinero(val, filas[0].moneda)) : null)));
      if (!colapsado) filas.forEach((c) => tbody.append(filaCaso(c)));
    }
  } else {
    lista.forEach((c) => tbody.append(filaCaso(c)));
  }
  marco.append(h('table', {},
    h('thead', {}, h('tr', {}, puedeEditar() ? casillaTodos(lista) : null, h('th', {}, ''), h('th', {}, 'Caso'), h('th', {}, 'Tienda'), h('th', {}, 'Parte'),
      h('th', {}, 'Solución'), h('th', {}, 'ETA Ingram'), h('th', { title: 'Tres semanas: 4 días atrás y 17 adelante' }, 'Carril'),
      h('th', { class: 'c-despacho' }, 'Despacho'), h('th', { class: 'num c-edad' }, 'Edad'), h('th', {}, 'Estado'), h('th', { class: 'num c-precio' }, 'Precio'))),
    tbody));
  if (!lista.length) marco.append(h('div', { class: 'vacio' }, 'Ningún caso coincide con los filtros.'));
  pintarLote();
}

function seleccionar(key) {
  const ya = !!S.sel;
  S.sel = key;
  if (!ya) { pintarCasos(); return; }
  document.querySelectorAll('tr.fila').forEach((tr) => tr.classList.toggle('activa', tr.dataset.key === key));
  abrirDetalle(key);
}

// Sección secundaria del detalle: queda cerrada para que lo importante se vea sin desplazarse.
function plegar(bloque, abierto) {
  const t = bloque.querySelector(':scope > h3');
  const d = h('details', { class: 'plegable', open: abierto }, h('summary', {}, t ? t.textContent : ''));
  if (t) t.remove();
  bloque.classList.replace('bloque', 'cuerpo'); d.append(bloque);
  return d;
}
async function insigniaCorreos() {
  const b = document.querySelector('#tabs button[data-tab=correos]');
  if (!b || !S.me.puede_correos) return;
  try {
    const [r, ap, rec, ref] = await Promise.all([api('GET', '/api/emails-internos'), api('GET', '/api/emails-apple'), api('GET', '/api/recordatorios'), api('GET', '/api/emails-refund')]);
    const n = (r.acm ? r.acm.casos.length : 0) + (r.logistica ? r.logistica.casos.length : 0) + ap.correos.length + rec.length + ref.correos.length + ref.falta_pns.length;
    b.querySelector('.cuenta-tab')?.remove();
    if (n) b.append(h('span', { class: 'cuenta-tab', title: 'Correos por enviar (ACM, logística, ALAC, reembolsos) y recordatorios' }, n));
  } catch (e) { /* la insignia no es esencial */ }
}
const dato = (label, ...val) => [h('dt', {}, label), h('dd', {}, ...val)];
const CAMPOS = {
  estado: 'Estado', responsable: 'Responsable', responsable_user: 'Usuario responsable', fecha_recepcion: 'Recepción', fecha_despacho: 'Despacho', finalizado: 'Finalizado', finalizado_por: 'Finalizado por',
  novedad_despacho: 'Novedad en despacho', propuesta: 'Propuesta', aprobacion_kam: 'Aprobación ACM',
  kam_solicitado: 'ACM solicitado', kam_respuesta: 'ACM respondió', sku_reemplazo: 'SKU de reemplazo',
  reemplazo_tipo: 'Motivo del Upgrade', motivo: 'Motivo del backlog', confirmacion_cliente: 'Confirmación del cliente', kam_enviado: 'Correo a la ACM',
  reserva_sku: 'Pieza reservada', reserva_at: 'Reservada el', reserva_por: 'Reservó', reserva_correo: 'Correo a logística',
  dispatch_id: 'Dispatch ID', apple_enviado: 'Correo a Apple', css_linea: 'Respuesta de ALAC (línea nueva en GSX)', pns: 'PNS de la línea anterior', sap_editado: 'Nota de venta en SAP', justificacion_subs: 'Justificación para la ACM', cotizacion_desde: 'En cotización desde',
  eta_ingram: 'ETA Ingram', eta_anterior: 'ETA anterior', eta_causa: 'Causa del cambio de ETA', eta_detalle: 'Detalle del cambio de ETA', eta_cambio_at: 'ETA cambiada el', eta_manual: 'ETA puesta por una persona',
};
Object.assign(CAMPOS, { cliente_enviado: 'Pregunta al cliente', compra_fg: 'Compra del FG', solucion_anterior: 'Solución anterior',
  solucion_cambio_at: 'Cambió de solución el', miami_desde: 'Enviado a Miami', nota_venta: 'Nota de venta', venta_cancelada: 'Nota de venta cancelada', venta_cancelada_por: 'Nota cancelada por' });
CAMPOS.refund_enviado = 'Correo de reembolso (iPhone Duo)';

// Bloqueo: mientras un caso está abierto en pantalla, nadie más lo cambia; el servidor lo vence a los 2 minutos sin señal.
const BLOQUEO = { key: null, timer: null };
function soltarCaso(avisarServidor = true) {
  const key = BLOQUEO.key;
  if (BLOQUEO.timer) clearInterval(BLOQUEO.timer);
  BLOQUEO.key = null; BLOQUEO.timer = null;
  if (key && avisarServidor && S.me) {
    fetch(`/api/cases/${encodeURIComponent(key)}/liberar`, {
      method: 'POST', credentials: 'same-origin', keepalive: true, body: '{}',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': S.me.csrf },
    }).catch(() => {});
  }
}
async function tomarCaso(key) {
  if (!puedeEditar()) return null;
  if (BLOQUEO.key && BLOQUEO.key !== key) soltarCaso();
  const r = await api('POST', `/api/cases/${encodeURIComponent(key)}/abrir`);
  if (r.bloqueado) { if (BLOQUEO.key === key) soltarCaso(false); return r; }
  if (S.sel !== key) { await api('POST', `/api/cases/${encodeURIComponent(key)}/liberar`, {}); return { cancelado: true }; }
  if (BLOQUEO.key !== key) {
    BLOQUEO.key = key;
    BLOQUEO.timer = setInterval(() => {
      api('POST', `/api/cases/${encodeURIComponent(key)}/abrir`).then((x) => {
        if (x.bloqueado) { soltarCaso(false); aviso(`${x.por} tomó este caso: ya no puede guardar cambios.`, true); }
      }).catch(() => {});
    }, 40000);
  }
  return r;
}
window.addEventListener('pagehide', () => soltarCaso());

// Borradores: lo escrito en Gestión y en Comentarios que aún no se guarda queda en cada caso, en este navegador
// y a nombre de quien lo escribió, hasta que se guarde o se descarte. Sobrevive a cambiar de caso y a cerrar la página.
// base = valor que tenía cada campo cuando se empezó a cambiar; sirve para avisar si otra persona lo cambió después.
const BORRADOR_DIAS = 30;
const BORRADORES = {
  clave: () => `backlog-borradores:${S.me ? S.me.username : ''}`,
  todos() {
    try { return JSON.parse(localStorage.getItem(this.clave()) || '{}') || {}; } catch (e) { return {}; }
  },
  guardarTodos(t) {
    try { localStorage.setItem(this.clave(), JSON.stringify(t)); } catch (e) { /* sin almacenamiento: el borrador dura mientras la página siga abierta */ }
  },
  leer(key) { return this.todos()[key] || null; },
  hay(key) { return !!this.todos()[key]; },
  poner(key, b) {
    const t = this.todos();
    if (b && (Object.keys(b.campos || {}).length || (b.comentario || '').trim())) t[key] = { ...b, at: new Date().toISOString() };
    else delete t[key];
    this.guardarTodos(t);
    marcarFilaBorrador(key);
  },
  quitar(key) { this.poner(key, null); },
  limpiarViejos() {   // los borradores olvidados se borran solos después de BORRADOR_DIAS
    const t = this.todos(); const corte = Date.now() - BORRADOR_DIAS * 86400000; let cambio = false;
    for (const [k, b] of Object.entries(t)) if (!b.at || Date.parse(b.at) < corte) { delete t[k]; cambio = true; }
    if (cambio) this.guardarTodos(t);
  },
};
const etiquetaBorrador = () => h('span', { class: 'etiqueta borrador', title: 'Tiene cambios sin guardar en este caso' }, '✏️ Sin guardar');
function marcarFilaBorrador(key) {
  const tr = document.querySelector(`tr.fila[data-key="${CSS.escape(key)}"]`);
  if (!tr) return;
  const celda = tr.querySelector('span.caso'); const ya = tr.querySelector('.etiqueta.borrador');
  if (BORRADORES.hay(key) && !ya && celda) celda.after(' ', etiquetaBorrador());
  if (!BORRADORES.hay(key) && ya) ya.remove();
}

const SOL_APRUEBA = ['WUR', 'Upgrade', 'FG'];
const solucionAprueba = (opcion, propuesta) => (propuesta && propuesta !== 'Mantener' ? (SOL_APRUEBA.includes(propuesta) ? propuesta : null) : (SOL_APRUEBA.includes(opcion) ? opcion : null));

async function abrirDetalle(key) {
  const panel = $('#detalle');
  if (!panel) return;
  let det, bloqueo = null;
  try {
    bloqueo = await tomarCaso(key);
    if (bloqueo && bloqueo.cancelado) return;
    det = await api('GET', `/api/cases/${encodeURIComponent(key)}`);
  } catch (e) { aviso(e.message, true); return; }
  if (S.sel !== key || !$('#detalle')) return;
  const c = det.caso;
  const ocupado = !!(bloqueo && bloqueo.bloqueado);
  const enUso = ocupado ? { por: bloqueo.por, desde: bloqueo.desde } : (det.bloqueo && !det.bloqueo.mio ? det.bloqueo : null);
  vaciar(panel);
  panel.append(h('header', {},
    h('div', {}, h('h2', {}, `Notificación ${c.notifctn}, línea ${String(c.line_item).padStart(2, '0')}`),
      h('p', {}, `${c.list_name} (Ship-to ${c.ship_to})`)),
    h('button', { class: 'cerrar', type: 'button', 'aria-label': 'Cerrar detalle', onclick: () => { S.sel = null; soltarCaso(); pintarCasos(); } }, '✕')));

  if (enUso) {
    panel.append(h('div', { class: 'alerta rojo bloqueo' },
      h('span', {}, `En uso por ${enUso.por} desde las ${(enUso.desde || '').slice(11, 16)}. Mientras lo tenga abierto, usted solo puede verlo.`),
      puedeEditar() && S.me.puede_aprobar ? h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
        await api('POST', `/api/cases/${encodeURIComponent(key)}/liberar`, { forzar: true }); aviso('Caso liberado.'); abrirDetalle(key);
      }) }, 'Liberar caso') : null));
  }

  const grandes = letreros(c);
  if (grandes.length || (c.pendiente && !c.inventario && avisoCeva())) {
    panel.append(h('div', { class: 'bloque' },
      grandes.map((l) => h('div', { class: `letrero grande ${l.tipo}${l.apagado ? ' apagado' : ''}` }, h('b', {}, l.titulo), h('span', {}, l.detalle))),
      c.pendiente && !c.inventario && avisoCeva() ? h('p', { class: 'alerta rojo' }, avisoCeva()) : null));
  }

  panel.append(plegar(h('div', { class: 'bloque' }, h('h3', {}, 'Datos de Apple (solo lectura)'), h('dl', { class: 'datos' },
    dato('Solución', c.option_jenny || '—'),
    dato('Comentarios', c.comments_jenny || '—'),
    dato('Notas', c.notes_jenny || '—'),
    c.subs_clasif.length ? dato('Partes en los comentarios', c.subs_clasif.map((x) => `${x.parte} (${x.tipo === 'sustituto' ? 'sustituto oficial' : 'reemplazo: requiere aprobación de la ACM'})`).join('; ')) : null,
    dato('Parte', `${c.assembly} ${c.description || ''}`),
    dato('Sustitutos oficiales', c.sustitutos_oficiales.length ? c.sustitutos_oficiales.map((p) => nombreSustituto(c, p)).join(', ') : 'No tiene en el listado'),
    dato('Equipo', c.product_description || c.material_desc || '—'),
    dato('Garantía', `${c.warranty || '—'} (${c.tipo_precio})`),
    S.me.ver_precios ? dato('Valor (stocking)', dinero(c.precio, c.moneda)) : null,
    c.precio !== null ? dato('Paga la tienda', c.precio_tienda === null ? 'Sin precio exchange' : dinero(c.precio_tienda, c.moneda)) : null,
    c.precio !== null ? dato('Paga Apple', c.precio_apple === null ? '—' : dinero(c.precio_apple, c.moneda)) : null,
    Object.keys(c.precios_especiales || {}).length ? dato('Precios por tipo de reparación', Object.entries(c.precios_especiales)
      .map(([k, v]) => `${{ battery: 'solo batería', display: 'solo pantalla', display_backglass: 'pantalla y cristal trasero', backglass: 'solo cristal trasero', addon: 'adicional' }[k]}: ${dinero(v, c.moneda)}`).join('; ')) : null,
    dato('Estrategia', `${c.repair_strategy || '—'}${c.super_asp ? ', se repara en el Super ASP' : ''}`),
    dato('PO de la tienda', c.po_number || '—'),
    dato('Serial', c.serial_no || '—'),
    dato('Creado', fechaLarga(c.created_on)),
    dato('En el reporte desde', fechaLarga(c.first_seen) + (c.ingreso_inicial ? ' (primera carga: ya estaba antes)' : '')),
  )), true));

  if (c.alerts.length) {
    panel.append(h('div', { class: 'bloque' }, h('h3', {}, 'Alertas'),
      c.alerts.map((a) => h('div', { class: `alerta ${a.level}` }, a.text))));
  }

  const g = {};
  const campo = (label, el, ancho) => h('label', { class: `campo${ancho ? ' ancho' : ''}` }, label, el);
  // «Nueva solución» lo pone el sistema; los pasos de aprobación solo son de un WUR, Upgrade o FG
  const delFlujo = (e) => S.me.flujo.includes(e) && e !== S.me.flujo[0];
  g.estado = h('select', {}, S.me.estados.filter((e) => e === c.estado || (e !== 'Nueva solución' && (!delFlujo(e) || c.aprobacion_cliente))).map((e) => h('option', { value: e, selected: e === c.estado }, e)));
  g.fecha_recepcion = h('input', { type: 'date', value: c.fecha_recepcion || '' });
  g.fecha_despacho = h('input', { type: 'date', value: c.fecha_despacho || '' });
  g.novedad_despacho = h('textarea', { maxlength: 500, rows: 2, placeholder: 'Inconvenientes durante el despacho (opcional)', value: c.novedad_despacho || '' });
  g.motivo = h('select', {}, [h('option', { value: '' }, 'Sin definir'), ...S.me.motivos.map((m) => h('option', { value: m, selected: m === c.motivo }, m))]);
  g.propuesta = h('select', {}, S.me.propuestas.map((p) => h('option', { value: p, selected: p === (c.propuesta || '') }, p || 'Sin cambio')));
  g.aprobacion_kam = h('select', {}, S.me.aprobacion.map((p) => h('option', { value: p, selected: p === c.aprobacion_kam }, p)));
  g.confirmacion_cliente = h('select', {}, S.me.aprobacion.map((p) => h('option', { value: p, selected: p === (c.confirmacion_cliente || 'No requiere') }, p)));
  g.dispatch_id = h('input', { value: c.dispatch_id || '', maxlength: 40, placeholder: 'Ej. G695280826' });
  g.cliente_enviado = h('input', { type: 'date', value: c.cliente_enviado || '', max: S.hoy });
  if (c.aprobacion_cliente === 'FG' && c.aprobacion_kam === 'Aprobada') g.compra_fg = h('select', {}, S.me.compras_fg.map((e) => h('option', { value: e, selected: e === (c.compra_fg || S.me.compras_fg[0]) }, e)));
  g.css_linea = h('input', { type: 'date', value: c.css_linea || '', max: S.hoy });
  g.pns = h('input', { type: 'date', value: c.pns || '', max: S.hoy });
  g.sap_editado = h('input', { type: 'date', value: c.sap_editado || '', max: S.hoy });
  g.justificacion_subs = h('textarea', { maxlength: 500, rows: 2, value: c.justificacion_subs || '', placeholder: 'Vacío: el sistema la redacta si no es la opción de Apple' });
  g.eta_causa = h('select', {}, h('option', { value: '' }, 'Sin cambio de ETA'), S.me.causas_eta.map((x) => h('option', { value: x, selected: x === c.eta_causa }, x)));
  g.eta_detalle = h('input', { value: c.eta_detalle || '', maxlength: 500, placeholder: 'Qué pasó: ALAC, ACM, cliente, Miami, aduana…' });
  g.fecha_despacho.addEventListener('change', () => { g.eta_causa.value = ''; g.eta_detalle.value = ''; });   // otra fecha, otra justificación
  const editable = puedeEditar() && !ocupado;
  Object.values(g).forEach((el) => { el.disabled = !editable; });
  if (S.me.puede_motivo === false) { g.motivo.disabled = true; g.motivo.title = 'El motivo no lo clasifica servicio al cliente.'; }
  if (c.motivo) { g.motivo.disabled = true; g.motivo.title = 'El motivo ya está definido y no se edita.'; }
  if (!S.me.puede_aprobar) { if (c.fecha_recepcion) g.fecha_recepcion.disabled = true; if (c.fecha_despacho) g.fecha_despacho.disabled = true; }
  const texto = h('textarea', { maxlength: 2000, placeholder: 'Cómo se está solucionando este caso…' });
  const orig = Object.fromEntries(Object.entries(g).map(([k, el]) => [k, el.value]));
  const nombreCampo = (k) => CAMPOS[k] || k;
  const borrador = BORRADORES.leer(key);
  const base = { ...((borrador && borrador.base) || {}) };
  let avisoBorrador = null;
  if (borrador) {
    const pendientes = Object.keys(borrador.campos || {});
    const bloqueados = pendientes.filter((k) => !g[k] || g[k].disabled);
    pendientes.filter((k) => g[k] && !g[k].disabled).forEach((k) => { g[k].value = borrador.campos[k]; });
    texto.value = borrador.comentario || '';
    const cambiados = pendientes.filter((k) => k in base && base[k] !== orig[k]);   // otra persona lo cambió después
    const hora = borrador.at ? `${fechaLarga(borrador.at.slice(0, 10))} a las ${new Date(borrador.at).toTimeString().slice(0, 5)}` : '';
    avisoBorrador = h('div', { class: `alerta ${cambiados.length || bloqueados.length ? 'ambar' : 'info'} borrador-aviso` },
      h('span', {}, `Recuperamos sus cambios sin guardar${hora ? ` (último cambio: ${hora})` : ''}. Quedan aquí hasta que pulse «Guardar cambios» o «Descartar».`,
        cambiados.length ? ` Atención: después de que empezó, alguien cambió ${cambiados.map(nombreCampo).join(', ')} en este caso. Revise antes de guardar.` : '',
        bloqueados.length ? ` No se pudieron aplicar ahora (${bloqueados.map(nombreCampo).join(', ')}) porque el caso no se puede editar en este momento; se conservan.` : ''),
      h('button', { class: 'btn sec chico', type: 'button', onclick: () => {
        if (!confirm('¿Descartar los cambios sin guardar de este caso?')) return;
        BORRADORES.quitar(key); abrirDetalle(key);
      } }, 'Descartar'));
  }
  // Lo que hay en pantalla y difiere de lo guardado; los campos que no se pueden editar conservan lo que traía el borrador.
  const leerBorrador = () => {
    const campos = {};
    for (const [k, el] of Object.entries(g)) {
      if (el.disabled) { if (borrador && borrador.campos && k in borrador.campos) campos[k] = borrador.campos[k]; }
      else if (el.value !== orig[k]) campos[k] = el.value;
    }
    for (const k of Object.keys(campos)) if (!(k in base)) base[k] = orig[k];
    return { campos, comentario: texto.value, base: Object.fromEntries(Object.keys(campos).map((k) => [k, base[k]])) };
  };
  const sinGuardar = h('span', { class: 'sin-guardar', hidden: true }, 'Cambios sin guardar');
  const marcar = () => { const b = leerBorrador(); sinGuardar.hidden = !(Object.keys(b.campos).length || b.comentario.trim()); };
  const alEscribir = () => { BORRADORES.poner(key, leerBorrador()); marcar(); };
  [...Object.values(g), texto].forEach((el) => { el.addEventListener('input', alEscribir); el.addEventListener('change', alEscribir); });
  marcar();
  if (avisoBorrador) panel.append(avisoBorrador);
  panel.append(h('div', { class: 'bloque' }, h('h3', {}, 'Gestión'),
    h('div', { class: 'form' },
      c.estado === 'Nueva solución' ? h('div', { class: 'alerta ambar ancho' }, `La solución cambió de ${c.solucion_anterior || 'otra'} a ${c.solucion_actual || 'por definir'}${c.solucion_cambio_at ? ` el ${fechaLarga(c.solucion_cambio_at)}` : ''}. Revise qué sigue con la nueva. `,
        editable ? h('button', { class: 'btn sec chico', type: 'button', onclick: intentar(async () => {
          await api('PATCH', `/api/cases/${encodeURIComponent(key)}`, { estado: 'En gestión' });
          aviso('Caso revisado: sigue con la nueva solución.'); await cargarCasos(); pintarTabla(); refrescarAvisos(); abrirDetalle(key);
        }) }, 'Ya la revisé') : null) : null,
      campo('Estado', g.estado),
      h('div', { class: 'campo' }, 'Responsable', h('div', { class: 'responsable' }, h('b', {}, c.responsable || 'Será quien haga el primer cambio'),
        editable && c.pendiente && c.responsable_user !== S.me.username ? h('button', { class: 'btn sec chico', type: 'button', title: 'Quedará a su nombre y le llegarán los avisos', onclick: intentar(async () => {
          await api('POST', `/api/cases/${encodeURIComponent(key)}/tomar`); aviso('El caso quedó a su nombre.');
          await cargarCasos(); pintarTabla(); refrescarAvisos(); abrirDetalle(key);
        }) }, 'Tomar el caso') : null)),
      campo('Motivo del backlog', g.motivo),
      !c.motivo && c.motivo_razon && S.me.puede_motivo !== false
        ? h('p', { class: 'nota ancho' }, c.motivo_sugerido ? `El sistema sugiere «${c.motivo_sugerido}». ${c.motivo_razon} Elíjalo y guarde para confirmarlo; después no se edita.` : c.motivo_razon) : null,
      c.motivo && c.motivo === c.motivo_auto ? h('p', { class: 'nota ancho' }, `Puesto automáticamente el ${fechaLarga(c.motivo_auto_at.slice(0, 10))}. ${c.motivo_auto_razon || ''}`) : null,
      campo('Fecha de recepción', g.fecha_recepcion), campo('Fecha de despacho (ETA Ingram)', g.fecha_despacho),
      campo('Por qué cambió la ETA', g.eta_causa), campo('Detalle del cambio de ETA', g.eta_detalle),
      campo('Cambio de solución propuesto', g.propuesta), campo('Aprobación del Apple Care Manager', g.aprobacion_kam),
      campo('Se le preguntó al cliente el', g.cliente_enviado),
      campo('Confirmación del cliente (después de la ACM)', g.confirmacion_cliente),
      campo('Dispatch ID (reparación en GSX; va en el correo a Apple)', g.dispatch_id),
      campo('Respuesta de ALAC: línea nueva en GSX', g.css_linea),
      g.compra_fg ? campo('Compra del FG (en paralelo con ALAC)', g.compra_fg) : null,
      campo('PNS de la línea anterior enviado', g.pns),
      campo('Nota de venta editada en SAP (despacho de la reparación)', g.sap_editado),
      campo('Justificación para la ACM (si no es la opción de Apple)', g.justificacion_subs, true),
      campo('Novedad en despacho', g.novedad_despacho, true),
      c.kam_solicitado ? h('p', { class: 'nota ancho' }, `Solicitada ${fechaLarga(c.kam_solicitado)}${c.kam_respuesta ? `, respondida ${fechaLarga(c.kam_respuesta)}` : ''}.`) : null),
    bloqueSolicitud(c, det, key),
    bloqueCierre(c, key, editable),
    editable ? h('div', { class: 'acciones fija' }, sinGuardar, h('button', {
      class: 'btn', type: 'button', onclick: intentar(async () => {
        const body = {};
        for (const [k, el] of Object.entries(g)) body[k] = el.value;
        const r = await api('PATCH', `/api/cases/${encodeURIComponent(key)}`, body);
        aviso(r.cambios ? 'Cambios guardados.' : 'No había cambios.'); refrescarAvisos();
        BORRADORES.poner(key, { campos: {}, comentario: texto.value, base: {} });   // Gestión ya quedó guardada; el comentario a medio escribir se conserva
        await cargarCasos(); pintarTabla(); abrirDetalle(key);
      }),
    }, 'Guardar cambios')) : null));
  panel.append(h('div', { class: 'bloque' }, h('h3', {}, 'Comentarios'),
    S.me.puede_comentar ? [texto, h('div', { class: 'acciones' }, h('button', {
      class: 'btn sec', type: 'button', onclick: intentar(async () => {
        if (!texto.value.trim()) return;
        await api('POST', `/api/cases/${encodeURIComponent(key)}/comments`, { text: texto.value });
        texto.value = '';   // el comentario ya se guardó; los cambios de Gestión sin guardar se conservan
        BORRADORES.poner(key, leerBorrador());
        aviso('Comentario agregado.'); abrirDetalle(key);
      }),
    }, 'Agregar comentario'))] : null,
    det.comentarios.length ? det.comentarios.map((m) => h('div', { class: 'comentario' },
      h('small', {}, `${m.username}, ${m.at.replace('T', ' ')}`), m.text))
      : h('p', { class: 'nota' }, 'Sin comentarios todavía.')));

  if (c.pendiente && c.sustitutos_oficiales.length) panel.append(bloqueSustitutos(c, key, editable));

  // Soluciones: siempre que la solución (de Apple o propuesta) sea WUR, Upgrade o FG, o haya una pieza reservada.
  if (c.pendiente) {
    const bloqueSol = bloqueSoluciones(c, key, editable);
    const verSoluciones = () => { bloqueSol.style.display = (solucionAprueba(c.option_short, g.propuesta.value) || c.reserva_sku) ? '' : 'none'; };
    verSoluciones();
    g.propuesta.addEventListener('change', verSoluciones);
    panel.append(bloqueSol);
  }

  panel.append(plegar(h('div', { class: 'bloque' }, h('h3', {}, 'Fechas'), h('dl', { class: 'datos' },
    c.eta_ingram ? dato('ETA Ingram', fechaLarga(c.eta_ingram), c.eta_anterior && c.eta_causa ? ` (antes ${fechaLarga(c.eta_anterior)}: ${c.eta_causa}${c.eta_detalle ? `. ${c.eta_detalle}` : ''})` : '') : null,
    dato('ETA de Apple', fechaLarga(c.eta_jenny), c.eta_changes ? ` (inicial ${fechaLarga(c.eta_first)}, ${c.eta_changes} cambio${c.eta_changes > 1 ? 's' : ''})` : ''),
    dato('Llegada', fechaLarga(c.llegada), ` (${c.llegada_fuente}${c.llegada_vencida ? `; debía llegar el ${fechaLarga(c.llegada_vencida)}` : ''})`),
    dato(c.finalizado ? 'Despachado' : c.despacho_comprometido ? 'Despacho comprometido' : 'Despacho posible', fechaLarga(c.despacho_posible)),
    dato('Límite (ETA + tolerancia)', fechaLarga(c.limite_fr)),
    dato('Meta de cumplimiento (primera ETA)', fechaLarga(c.eta_first || c.eta_jenny)),
    dato('Fecha para la tienda', fechaLarga(c.fecha_cliente), c.fecha_comunicada ? ` (última comunicada: ${fechaLarga(c.fecha_comunicada)})` : ''),
    dato('Edad', c.edad === null ? '—' : `${c.edad} días desde la creación`),
    dato(c.finalizado ? 'Edad al despacho' : 'Edad al despacho (proyectada)', c.edad_despacho === null ? '—' : `${c.edad_despacho} días`),
  )), true));

  const kgbTexto = {
    guia_parte: 'La guía está en el KGB y trae esta parte.', guia_sustituto: 'La guía está en el KGB y trae un sustituto.',
    guia_sin_parte: 'La guía está en el KGB, pero sin esta parte.', guia_no_kgb: 'La guía no aparece en el KGB cargado.',
    sin_guia: 'Sin guía en los comentarios de Apple.',
  }[c.kgb_match];
  const traeTxt = (c.kgb_trae || []).length ? `La guía trae: ${c.kgb_trae.map((k) => ({ parte: 'la parte', sustituto: 'un sustituto oficial', reemplazo: 'un reemplazo' }[k])).join(' y ')}. ` : '';
  panel.append(plegar(h('div', { class: 'bloque' }, h('h3', {}, 'Tránsito (KGB)'),
    h('p', { class: 'nota' }, c.tracking_list.length ? `Guía ${c.tracking_list.join(', ')}. ` : '', traeTxt || kgbTexto),
    det.kgb_guia.length ? h('table', { class: 'mini' },
      h('thead', {}, h('tr', {}, ['Guía', 'Parte', 'Unid.', 'EDD', 'Evento', 'SLA'].map((t) => h('th', {}, t)))),
      h('tbody', {}, det.kgb_guia.map((r) => h('tr', {}, h('td', {}, r.tracking), h('td', {}, r.prod_id), h('td', {}, r.qty),
        h('td', {}, fecha(r.edd)), h('td', {}, r.current_event || r.status), h('td', {}, r.sla_ind))))) : null,
    det.kgb_parte ? h('p', { class: 'nota' }, `Esta parte en todo el KGB: ${det.kgb_parte.qty} unidades, primera llegada ${fechaLarga(det.kgb_parte.edd)}${det.kgb_parte.guides.length ? `, guías ${det.kgb_parte.guides.join(', ')}` : ''}.`) : null), false));
  if (c.pendiente && S.me.ver_precios) panel.append(bloqueFinishGoods(key));
  if (S.me.ver_abastecimiento) panel.append(plegar(bloqueAbastecimiento(c), false));      // logística no ve Open Orders
  // Compra de la pieza: solo si la solución es Miami o CEVA Colombia, si CEVA la tiene o si ya hay una compra
  if (S.me.ver_miami && (c.option_jenny === 'Miami' || ['Miami', 'CEVA Colombia'].includes(c.propuesta) || c.ceva || c.compra_miami)) panel.append(bloqueMiami(c));

  const hist = [
    ...det.historial.map((x) => ({ at: x.file_date, quien: 'Archivo de Apple', txt: `${x.field}: ${x.old ?? '—'} → ${x.new ?? '—'}` })),
    ...det.gestion.map((x) => {
      const d = JSON.parse(x.detail || '{}');
      const partes = Object.entries(d).filter(([k]) => k !== 'origen').map(([k, v]) => `${CAMPOS[k] || k}: ${v.antes ?? '—'} → ${v.ahora ?? '—'}`);
      return { at: x.at, quien: x.username, txt: partes.join('; ') + (d.origen ? ` (${d.origen})` : '') };
    }),
  ].sort((a, b) => (a.at < b.at ? 1 : -1));
  panel.append(plegar(h('div', { class: 'bloque' }, h('h3', {}, 'Historial'),
    hist.length ? hist.map((x) => h('div', { class: 'comentario' }, h('small', {}, `${x.quien}, ${x.at.replace('T', ' ')}`), x.txt))
      : h('p', { class: 'nota' }, 'Sin cambios registrados.')), false));
}

// Finalizar (la pieza ya salió) y reabrir. La fecha de despacho solo es el compromiso: no cierra el caso.
function bloqueCierre(c, key, editable) {
  if (c.finalizado) {
    return h('div', { class: 'acciones' }, h('span', { class: 'nota' }, `Finalizado el ${fechaLarga(c.finalizado)}${c.finalizado_por ? ` por ${c.finalizado_por}` : ''}.`),
      editable && S.me.puede_aprobar ? h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
        if (!confirm('¿Reabrir este caso? Vuelve a quedar pendiente.')) return;
        await api('POST', `/api/cases/${encodeURIComponent(key)}/reabrir`);
        aviso('Caso reabierto.'); await cargarCasos(); pintarTabla(); abrirDetalle(key);
      }) }, 'Reabrir caso') : null);
  }
  if (!editable || !S.me.puede_finalizar) return null;
  const dia = h('input', { type: 'date', class: 'solo', value: S.hoy, max: S.hoy, 'aria-label': 'Fecha real de salida' });
  return h('div', { class: 'acciones' }, h('span', { class: 'nota' }, 'Fecha real de salida'), dia, h('button', { class: 'btn', type: 'button', onclick: intentar(async () => {
    if (!confirm('¿Finalizar este caso? La pieza ya salió. Guarde antes los demás cambios.')) return;
    const r = await api('POST', '/api/finalizar', { keys: [key], fecha: dia.value });
    aviso(r.finalizados ? 'Caso finalizado.' : (r.omitidos[0] || {}).motivo); await cargarCasos(); pintarTabla(); abrirDetalle(key);
  }) }, 'Finalizar caso'));
}

// ------------------------------------------------------------------ guías
async function pintarGuias() {
  const v = vaciar($('#v-guias'));
  const r = await api('GET', '/api/guides');
  const buscar = h('input', {
    type: 'search', value: S.guiaQ || '', placeholder: 'Guía, caso, parte, tienda, Ingram o CEVA',
    oninput: (ev) => { S.guiaQ = ev.target.value; pintarFilasGuias(r.guias, cuerpo, resumen); },
  });
  const resumen = h('p', { class: 'resumen' });
  const cuerpo = h('tbody');
  v.append(h('div', { class: 'panel' }, h('h2', {}, 'Guías de Apple'),
    h('p', {}, 'Cada guía agrupa los casos que viajan en el mismo envío. Cuando llegue, registre la llegada una sola vez y se marcan todos sus casos como recibidos. ',
      `El cruce usa el número de guía de los comentarios del Apple Care Manager contra el KGB del ${r.kgb_fecha ? fecha(r.kgb_fecha) : '(sin cargar)'}.`),
    r.por_reportar ? h('div', { class: 'alerta ambar' }, h('b', {}, `${r.por_reportar} ${r.por_reportar === 1 ? 'guía' : 'guías'} por reportar: `),
      'tienen EDD pero su estado en el KGB no es oportuno (Ship No Pickup o fuera de SLA). Repórtelas a Ingram o a CEVA según su destino.') : null,
    h('div', { class: 'barra' }, h('label', { class: 'campo' }, 'Buscar', buscar),
      h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: !!S.guiaReportar, onchange: (ev) => { S.guiaReportar = ev.target.checked; pintarFilasGuias(r.guias, cuerpo, resumen); } }), 'Solo por reportar'))));
  v.append(resumen);
  if (!r.guias.length) { v.append(h('div', { class: 'vacio' }, 'No hay guías en los casos abiertos.')); return; }
  v.append(h('div', { class: 'marco' }, h('table', {},
    h('thead', {}, h('tr', {}, ['Guía', 'Casos pendientes', 'Partes', 'Tiendas', 'Destino', 'En KGB', 'Llegada KGB', 'Evento KGB', 'ETA Apple más cercana', 'Retraso', 'Reportar', 'Llegada registrada', ''].map((t) => h('th', {}, t)))),
    cuerpo)));
  pintarFilasGuias(r.guias, cuerpo, resumen);
}

function pintarFilasGuias(guias, cuerpo, resumen) {
  const q = (S.guiaQ || '').trim().toLowerCase();
  const lista = guias.filter((g) => (!q || g.buscar.includes(q)) && (!S.guiaReportar || g.reportar));
  vaciar(resumen).append(h('b', {}, lista.length), ` de ${guias.length} guías`);
  vaciar(cuerpo).append(...lista.map((g) => {
    const f = h('input', { type: 'date', class: 'solo', value: hoyISO() });
    return h('tr', {},
      h('td', {}, h('button', { class: 'btn sec', type: 'button', title: 'Ver sus casos', onclick: () => { S.f.guia = g.guia; S.sel = null; mostrar('casos'); } }, g.guia)),
      h('td', { class: 'num' }, `${g.pendientes} / ${g.casos}`, g.rojas ? h('span', { class: 'sub dias-neg' }, `${g.rojas} en rojo`) : null),
      h('td', { class: 'num' }, g.partes), h('td', { class: 'num' }, g.tiendas),
      h('td', {}, g.destino === 'CEVA' ? h('span', { class: 'badge-ceva', title: 'Esta guía viaja a CEVA Colombia (compra a CEVA), no a Ingram' }, 'CEVA')
        : g.destino === 'Ingram' ? h('span', { class: 'badge-si', title: 'Esta guía viaja a Ingram' }, 'Ingram')
          : h('span', { class: 'sub', title: 'La guía no aparece en el KGB cargado: no se sabe a quién va' }, 'Sin KGB')),
      h('td', {}, g.en_kgb ? h('span', { class: 'badge-si' }, `Sí (${g.kgb_lineas})`) : h('span', { class: 'badge-no' }, 'No')),
      h('td', { class: 'fecha' }, fecha(g.kgb_edd)), h('td', {}, g.kgb_evento || '—'),
      h('td', { class: 'fecha' }, fecha(g.eta_min)),
      h('td', {}, g.retrasada ? h('span', { class: 'badge-no', title: 'La EDD del KGB pasa la ETA de Apple o Apple reporta demora' }, 'Retrasada')
        : g.fuera_sla ? h('span', { class: 'sub', title: 'Apple la marca Out of SLA en el KGB, pero llega antes de la ETA' }, 'Fuera de SLA Apple') : '—'),
      h('td', {}, g.reportar ? h('span', { class: 'badge-no', title: `Tiene EDD (${fecha(g.kgb_edd)}), pero su estado en el KGB no es oportuno: ${g.reportar}. Repórtela a ${g.destino || 'quien corresponda'}.` },
        `${g.reportar}${g.destino ? ` → ${g.destino}` : ''}`) : '—'),
      h('td', { class: 'fecha' }, g.llegada ? fecha(g.llegada) : '—'),
      h('td', {}, puedeEditar() && g.pendientes ? h('div', { class: 'acciones' }, f, h('button', {
        class: 'btn', type: 'button', onclick: intentar(async () => {
          const res = await api('POST', `/api/guides/${encodeURIComponent(g.guia)}/arrival`, { fecha: f.value });
          aviso(`Llegada registrada: ${res.actualizados} de ${res.casos} casos actualizados.`);
          await cargarCasos(); pintarGuias();
        }),
      }, 'Registrar llegada')) : null));
  }));
  if (!lista.length) cuerpo.append(h('tr', {}, h('td', { colspan: 13, class: 'vacio' }, 'Ninguna guía coincide con la búsqueda.')));
}

// ------------------------------------------------------------------ correos
// Búsqueda de correos: ignora mayúsculas, tildes, espacios y signos (MQ2-03 = mq203).
const normalizarBusqueda = (t) => String(t || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]/g, '');

// Marca en el texto lo que coincide con la búsqueda, con la misma regla que usa el filtro.
function resaltar(texto, busqueda) {
  texto = String(texto ?? '');
  const q = normalizarBusqueda(busqueda);
  if (!q) return texto;
  let plano = ''; const pos = [];   // texto normalizado y, por cada letra, su posición en el original
  for (let i = 0; i < texto.length; i++) {
    const n = normalizarBusqueda(texto[i]);
    for (const ch of n) { plano += ch; pos.push(i); }
  }
  const trozos = []; let ultimo = 0; let desde = plano.indexOf(q);
  while (desde !== -1) {
    const ini = pos[desde]; const fin = pos[desde + q.length - 1] + 1;
    if (ini > ultimo) trozos.push(texto.slice(ultimo, ini));
    trozos.push(h('mark', { class: 'resaltado' }, texto.slice(ini, fin)));
    ultimo = fin; desde = plano.indexOf(q, desde + q.length);
  }
  if (!trozos.length) return texto;
  trozos.push(texto.slice(ultimo));
  return h('span', {}, trozos);
}

async function pintarCorreos() {
  // El correo diario a los clientes sale por cuenta (sold-to): uno para Mac Center, uno para iShop... con el Excel adjunto.
  // El correo por tienda (ship-to) ya no se usa; sus endpoints (/api/emails) siguen en el servidor.
  const v = vaciar($('#v-correos'));
  if (S.me.puede_correos) v.append(await panelAprobaciones());
  if (S.me.puede_correos) v.append(await panelReporteCuentas());
  const internos = await panelCorreosInternos();
  if (internos) v.append(internos);
  const guardados = await panelCorreosGuardados();
  if (guardados) v.append(guardados);
  if (S.me.puede_correos) { for (const panel of [await panelCorreosApple(), await panelReembolsos()]) if (panel) v.append(panel); }
  if (!v.children.length) v.append(h('div', { class: 'vacio' }, 'No hay correos para mostrar con su rol.'));
}

// Reporte de aprobaciones a pedido de la ACM y recordatorios de lo que sigue sin respuesta.
async function panelAprobaciones() {
  const r = await api('GET', '/api/recordatorios');
  const bajar = async (resp, porDefecto) => descargar(await resp.blob(), (resp.headers.get('content-disposition') || '').match(/filename="([^"]+)"/)?.[1] || porDefecto);
  return h('div', { class: 'panel' }, h('h2', {}, 'Aprobaciones y recordatorios'),
    h('p', {}, 'El Excel trae todo lo que espera a la ACM (FG, Upgrade, WUR y cambios de color) en la plantilla Template_Subs. Abajo están la pregunta al cliente (cuando la ACM aprueba; al descargarla el caso pasa a «Por aprobar cliente») y los recordatorios de lo que ya pasó el plazo (se ajusta en Administración). Son borradores: el tablero no envía nada.'),
    h('div', { class: 'acciones' }, h('button', { class: 'btn', type: 'button', onclick: intentar(async () => {
      await bajar(await api('GET', '/api/aprobaciones-acm.xlsx', undefined, true), 'Template_Subs.xlsx');
    }) }, 'Descargar aprobaciones pendientes (Excel)')),
    r.length ? r.map((g) => h('article', { class: 'correo' },
      h('header', {}, h('h3', {}, g.tipo === 'pregunta' ? g.titulo : `Recordatorio · ${g.titulo}`), h('span', { class: 'sub' }, `${g.casos.length} caso${g.casos.length > 1 ? 's' : ''}`), h('span', { class: 'separa' }),
        g.para ? null : h('span', { class: 'sin-correo' }, 'Falta el correo')),
      h('p', { class: 'nota' }, g.casos.slice(0, 15).map((x) => `${x.notificacion}${x.dias === null ? '' : ` (${x.dias} d)`}`).join(', ') + (g.casos.length > 15 ? '…' : '')),
      h('details', {}, h('summary', {}, 'Ver el texto'), h('pre', {}, `Para: ${g.para || '—'}${g.cc ? `\nCC: ${g.cc}` : ''}\nAsunto: ${g.subject}\n\n${g.body}`)),
      h('div', { class: 'acciones' }, h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
        await bajar(await api('POST', '/api/recordatorios', { tipo: g.tipo, cuenta: g.cuenta }, true), 'recordatorio.html');
        aviso('Descargado. Ábralo, pulse «Copiar correo» y péguelo en Outlook.');
        if (g.tipo === 'pregunta') { await cargarCasos(); insigniaCorreos(); refrescarAvisos(); pintarCorreos(); }
      }) }, g.tipo === 'pregunta' ? 'Descargar pregunta' : 'Descargar recordatorio'))))
      : h('p', { class: 'nota' }, 'No hay recordatorios pendientes hoy.'));
}

// Reporte diario por cuenta: un correo por cliente con las reparaciones de todas sus tiendas y la EDD asignada.
async function panelReporteCuentas() {
  const r = await api('GET', '/api/reporte-cuentas');
  const nombreDe = (resp, porDefecto) => (resp.headers.get('content-disposition') || '').match(/filename="([^"]+)"/)?.[1] || porDefecto;
  const bajarHtml = async (datos) => {
    const resp = await api('POST', '/api/reporte-cuentas/html', datos, true);
    const nombre = nombreDe(resp, 'reporte.html');
    descargar(await resp.blob(), nombre);
  };
  const tarjeta = (c) => {
    const para = h('input', { type: 'text', value: c.para || '', placeholder: 'correo@cuenta.com; otro@cuenta.com' });
    const cc = h('input', { type: 'text', value: c.cc || '', placeholder: 'Opcional' });
    const datos = () => ({ cuenta: c.cuenta, para: para.value, cc: cc.value });
    return h('details', {},
      h('summary', {}, h('b', {}, c.cuenta), c.sap_id ? ` | SAP ${c.sap_id}` : '', c.sin_soldto ? h('span', { class: 'badge', title: 'No se pudo asignar a un soldto por el nombre de la tienda: asígnelo en Contactos' }, 'sin soldto') : null, c.vigilada ? h('span', { class: 'badge-no', title: 'Este soldto no debe tener tiendas con casos: revise las tiendas en Contactos' }, ' no debe tener casos') : null, ` | ${c.tiendas} tiendas | ${c.pendientes} líneas pendientes | ${c.despachadas} despachadas${c.para ? '' : ' | sin correo'}`),
      h('label', { class: 'campo' }, 'Para', para),
      h('label', { class: 'campo' }, 'CC', cc),
      h('div', { class: 'acciones' },
        h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
          const resp = await api('GET', `/api/reporte-cuentas/excel?cuenta=${encodeURIComponent(c.cuenta)}`, undefined, true);
          const nombre = nombreDe(resp, 'reporte.xlsx');
          descargar(await resp.blob(), nombre);
        }) }, 'Descargar Excel'),
        h('button', { class: `btn${S.me.envio_correo ? ' sec' : ''}`, type: 'button', onclick: intentar(async () => {
          await bajarHtml(datos()); aviso('Descargado. Ábralo, pulse «Copiar correo» y péguelo en Outlook.');
        }) }, 'Descargar HTML'),
        S.me.envio_correo ? h('button', { class: 'btn', type: 'button', onclick: intentar(async (ev) => {
          if (!para.value.trim()) { aviso('Escriba al menos un destinatario en «Para».', true); return; }
          if (!confirm(`¿Enviar el reporte de ${c.cuenta} a ${para.value}${cc.value.trim() ? ` con copia a ${cc.value}` : ''}?`)) return;
          const boton = ev.currentTarget; boton.disabled = true;
          try {
            const res = await api('POST', '/api/reporte-cuentas/enviar', datos());
            aviso(res.modo === 'pruebas' ? 'Modo pruebas: no se envió; el correo quedó guardado como archivo .eml.' : `Correo enviado a ${res.para}.`);
          } finally { boton.disabled = false; }
        }) }, 'Enviar correo') : null));
  };
  return h('div', { class: 'panel' }, h('h2', {}, 'Correo diario por cuenta'),
    h('p', {}, 'Un solo correo por cuenta (sold-to) con las reparaciones de todas sus tiendas y la ETA de despacho que asignamos; ya no se envía un correo por tienda. Lleva adjunto un Excel con la hoja Casos (cada reparación con su ETA estimada de despacho, la misma fecha de la página) y el Backlog en la plantilla de Apple, sin precios, PO ni datos internos. La cuenta es el soldto de Ingram (con su SAP ID); las tiendas que no se pudieron asignar a uno salen como «sin soldto» y se asignan en Contactos. Revise la lista y los destinatarios antes de enviar.'),
    r.cuentas.length ? h('div', {},
      h('div', { class: 'barra' },
        h('p', { class: 'resumen' }, h('b', {}, r.cuentas.length), ' cuentas'),
        h('span', { class: 'separa' }),
        h('button', { class: 'btn', type: 'button', onclick: intentar(() => bajarHtml({})) }, 'Descargar todas en HTML (.zip)')),
      r.cuentas.map(tarjeta))
      : h('div', { class: 'vacio' }, 'No hay reparaciones para reportar.'));
}

// Correos que no van a las tiendas: la ACM aprueba los reemplazos y el jefe de logística los reserva en IWM.
async function panelCorreosInternos() {
  const r = await api('GET', '/api/emails-internos');
  const tipos = [['acm', 'Aprobación de reemplazos (ACM)', 'acm_email'], ['logistica', 'Reserva en IWM (jefe de logística)', 'logistica_email']].filter(([t]) => r[t]);
  const sinSku = (r.sin_sku || []).length;
  const noListos = r.no_listos || [];
  if (!tipos.length && !sinSku && !noListos.length) return null;
  return h('div', { class: 'panel' }, h('h2', {}, 'Correos por enviar a la ACM y a logística'),
    sinSku ? h('div', { class: 'alerta ambar' }, `${sinSku} caso${sinSku > 1 ? 's' : ''} en WUR, Upgrade o FG sin SKU de reemplazo: no entran al correo de la ACM hasta que se elija (en el caso, cuadro Soluciones). ${r.sin_sku.slice(0, 15).join(', ')}${sinSku > 15 ? '…' : ''}`) : null,
    noListos.length ? h('div', { class: 'alerta ambar' }, `${noListos.length} reemplazo${noListos.length > 1 ? 's' : ''} todavía no va${noListos.length > 1 ? 'n' : ''} a la ACM: ${noListos.slice(0, 15).map((x) => `${x.key} (${x.sku}: ${x.falta})`).join('; ')}${noListos.length > 15 ? '…' : ''}.`) : null,
    tipos.map(([t, titulo]) => {
      const g = r[t];
      return h('article', { class: 'correo' },
        h('header', {}, h('h3', {}, titulo), h('span', { class: 'sub' }, `${g.casos.length} caso${g.casos.length > 1 ? 's' : ''}`), h('span', { class: 'separa' }),
          g.para ? null : h('span', { class: 'sin-correo' }, 'Falta el correo en Administración')),
        t === 'acm' ? h('p', { class: 'nota' }, 'Se descarga como .html con la tabla en el formato de Apple (Template_Subs) y el Excel para descargar. Ábralo, pulse «Copiar correo», péguelo en Outlook y adjunte el Excel. Aquí se ve en texto.') : null,
        h('pre', {}, `Para: ${g.para || '—'}\nAsunto: ${g.subject}\n\n${g.body}`),
        S.me.puede_correos ? h('div', { class: 'acciones' }, h('button', {
          class: 'btn', type: 'button', onclick: intentar(async () => {
            const resp = await api('POST', `/api/emails-internos/${t}`, undefined, true);
            descargar(await resp.blob(), `correo_${t}.${t === 'acm' ? 'html' : 'eml'}`);
            aviso(t === 'acm' ? 'Descargado. Ábralo, pulse «Copiar correo» y péguelo en Outlook.' : 'Borrador descargado. Ábralo con Outlook para enviarlo.'); pintarCorreos();
          }),
        }, 'Descargar borrador')) : null);
    }));
}

// Borradores a la ACM ya descargados: se quedan aquí hasta que alguien pulse «Borrar».
async function panelCorreosGuardados() {
  if (!S.me.puede_correos) return null;
  const filas = await api('GET', '/api/emails-guardados');
  if (!filas.length) return null;
  return h('div', { class: 'panel' }, h('h2', {}, 'Correos a la ACM guardados'),
    h('p', {}, 'Ya se descargaron y quedan aquí hasta que usted pulse «Borrar».'),
    filas.map((g) => h('article', { class: 'correo' },
      h('header', {}, h('h3', {}, g.asunto), h('span', { class: 'sub' }, `${g.casos.length} caso${g.casos.length > 1 ? 's' : ''} · descargado por ${g.username} el ${g.at.replace('T', ' ').slice(0, 16)}`)),
      h('pre', {}, `Para: ${g.para || '—'}\n\n${g.cuerpo}`),
      h('div', { class: 'acciones' },
        h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
          const resp = await api('GET', `/api/emails-guardados/${g.id}/descargar`, undefined, true);
          descargar(await resp.blob(), `correo_acm_${g.id}.html`);
        }) }, 'Descargar de nuevo'),
        h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
          if (!confirm('¿Borrar este correo guardado? No se puede recuperar; sus casos siguen como pedidos a la ACM.')) return;
          await api('DELETE', `/api/emails-guardados/${g.id}`); aviso('Correo borrado.'); pintarCorreos();
        }) }, 'Borrar')))));
}

// ------------------------------------------------------------------ reservas en IWM (logística)
async function insigniaReservas() {
  const b = document.querySelector('#tabs button[data-tab=reservas]');
  if (!b || !S.me.pestanas.includes('reservas')) return;
  try {
    const r = await api('GET', '/api/reservas');
    const n = r.reservar.length + r.liberar.length + r.despachar.length;
    b.querySelector('.cuenta-tab')?.remove();
    if (n) b.append(h('span', { class: 'cuenta-tab', title: 'Por reservar, despachar o liberar' }, n));
  } catch (e) { /* la insignia no es esencial */ }
}

async function pintarReservas() {
  const v = vaciar($('#v-reservas'));
  const r = await api('GET', '/api/reservas');
  const hecho = async (url, msg) => { await api('POST', url); aviso(msg); insigniaReservas(); pintarReservas(); };
  const url = (f, fin) => `/api/cases/${encodeURIComponent(f.key)}/${fin}`;
  const respuesta = (f) => [`ACM: ${f.acm}${f.respuesta_acm && f.acm !== 'Pendiente' ? ` (${fecha(f.respuesta_acm)})` : ''}`,
    f.solucion === 'Upgrade' || (f.cliente && f.cliente !== 'No requiere') ? `Cliente: ${f.cliente}` : null].filter(Boolean).join(' · ');
  const seccion = (titulo, texto, filas, accion) => h('div', { class: 'panel' }, h('h2', {}, `${titulo} (${filas.length})`), h('p', {}, texto),
    filas.length ? h('div', { class: 'marco' }, h('table', { class: 'mini' },
      h('thead', {}, h('tr', {}, ['SKU', 'Caso', 'Tienda', 'Solución', 'Aprobación', 'Días reservado', 'En IWM', 'Mismo SKU', ''].map((t) => h('th', {}, t)))),
      h('tbody', {}, filas.map((f) => h('tr', {},
        h('td', {}, h('b', {}, f.sku)), h('td', {}, f.notificacion), h('td', {}, f.tienda), h('td', {}, f.solucion || '—'),
        h('td', {}, respuesta(f)), h('td', { class: 'num' }, f.dias ?? '—'), h('td', {}, f.iwm ? fecha(f.iwm) : 'No'),
        h('td', {}, f.casos_mismo_sku > 1 ? `${f.casos_mismo_sku} casos, ${f.unidades} unid.` : '—'),
        h('td', {}, accion ? accion(f) : null)))))) : h('p', { class: 'nota' }, 'Nada pendiente.'));
  const reservar = (f) => (f.iwm ? null : h('button', { class: 'btn chico', type: 'button', onclick: intentar(() => hecho(url(f, 'reserva-iwm'), 'Reserva en IWM registrada.')) }, 'Ya la reservé en IWM'));
  v.append(
    seccion('Para despachar', 'Ya respondieron y aprobaron: despachar.', r.despachar, reservar),
    seccion('Por reservar en IWM', 'Apartadas en el tablero mientras responde la ACM o el cliente. Resérvelas en IWM.', r.reservar, reservar),
    seccion('Reservadas, esperando respuesta', 'Ya están en IWM; falta la ACM o el cliente.', r.esperando),
    seccion('Por liberar en IWM', 'Se rechazaron, cambiaron de solución o vencieron: libere la pieza en IWM.', r.liberar,
      (f) => h('button', { class: 'btn sec chico', type: 'button', onclick: intentar(() => hecho(url(f, 'iwm-liberada'), 'Liberación registrada.')) }, 'Ya la liberé')),
    seccion('Sin unidades libres', `Necesitan la pieza pero no quedan unidades en el inventario propio${r.inventario_fecha ? ` del ${fecha(r.inventario_fecha)}` : ' (sin cargar)'}.`, r.sin_unidades));
}

// ------------------------------------------------------------------ enviados a Miami: notas de venta por cancelar en SAP
function insigniaMiami(n) {
  const b = document.querySelector('#tabs button[data-tab=miami]');
  if (!b) return;
  b.querySelector('.cuenta-tab')?.remove();
  if (n) b.append(h('span', { class: 'cuenta-tab', title: 'Notas de venta por cancelar en SAP' }, n));
}

async function pintarMiami() {
  const r = await api('GET', '/api/a-miami');
  const v = vaciar($('#v-miami'));
  insigniaMiami(r.por_cancelar.length + r.volver_a_crear.length);
  const elegidos = new Set();
  const marcar = async (keys, cancelada, msg) => { await api('POST', '/api/a-miami/cancelar', { keys, cancelada }); aviso(msg); await pintarMiami(); };
  const nota = (c) => h('input', { value: c.nota_venta || '', maxlength: 40, placeholder: 'Nota de venta', 'aria-label': `Nota de venta de ${c.notificacion}`, onchange: intentar(async (ev) => {
    await api('PUT', `/api/a-miami/${encodeURIComponent(c.key_notif)}/nota`, { nota_venta: ev.target.value }); aviso('Nota de venta guardada.');
  }) });
  const tabla = (filas, cabezas, celdas) => (filas.length ? h('div', { class: 'marco' }, h('table', { class: 'mini' },
    h('thead', {}, h('tr', {}, cabezas.map((t) => h('th', {}, t)))),
    h('tbody', {}, filas.map((c) => h('tr', {}, celdas(c).map((x) => h('td', {}, x))))))) : h('p', { class: 'nota' }, 'Nada pendiente.'));
  const caso = (c) => [h('b', {}, c.notificacion), c.abierto ? null : h('span', { class: 'sub' }, 'Ya salió del backlog')];
  const parte = (c) => [c.assembly, h('span', { class: 'sub' }, c.description)];
  const boton = h('button', { class: 'btn', type: 'button', disabled: true, onclick: intentar(() => marcar([...elegidos], true, `${elegidos.size} notas de venta marcadas como canceladas.`)) }, 'Ya las cancelé en SAP');
  const actualizar = () => { boton.disabled = !elegidos.size; boton.textContent = elegidos.size ? `Ya las cancelé en SAP (${elegidos.size})` : 'Ya las cancelé en SAP'; };
  const casilla = (c) => h('input', { type: 'checkbox', 'aria-label': `Seleccionar ${c.notificacion}`, onchange: (ev) => { ev.target.checked ? elegidos.add(c.key_notif) : elegidos.delete(c.key_notif); actualizar(); } });
  const todas = h('input', { type: 'checkbox', 'aria-label': 'Seleccionar todas', onchange: (ev) => v.querySelectorAll('.por-cancelar tbody input[type=checkbox]').forEach((x) => { if (x.checked !== ev.target.checked) x.click(); }) });
  if (r.volver_a_crear.length) {
    v.append(h('div', { class: 'panel' }, h('h2', {}, `Ya no son de Miami (${r.volver_a_crear.length})`),
      h('p', {}, 'Se les canceló la nota de venta y después cambiaron de solución: hay que crearles una nueva en SAP para poder despacharlos.'),
      tabla(r.volver_a_crear, ['Caso', 'Tienda', 'Parte', 'Nota cancelada', ''], (c) => [caso(c), c.tienda, parte(c), c.nota_venta || '—',
        h('button', { class: 'btn sec chico', type: 'button', onclick: intentar(() => marcar([c.key_notif], false, 'Registrado.')) }, 'Ya creé la nueva')])));
  }
  v.append(h('div', { class: 'panel por-cancelar' }, h('h2', {}, `Enviados a Miami: por cancelar (${r.por_cancelar.length})`),
    h('p', {}, 'Estos casos los despacha Miami. Cancele su nota de venta en SAP y márquelos aquí; siguen en la lista hasta que lo haga, aunque ya hayan salido del backlog.'),
    tabla(r.por_cancelar, [todas, 'Caso', 'Tienda', 'Parte', 'A Miami desde', 'Nota de venta'], (c) => [casilla(c), caso(c), c.tienda, parte(c), fecha(c.miami_desde), nota(c)]),
    r.por_cancelar.length ? h('div', { class: 'acciones' }, boton) : null),
  h('details', { class: 'plegable' }, h('summary', {}, `Canceladas (${r.canceladas.length})`),
    tabla(r.canceladas, ['Caso', 'Tienda', 'Parte', 'Nota de venta', 'Cancelada', ''], (c) => [caso(c), c.tienda, parte(c), c.nota_venta || '—', `${fecha(c.venta_cancelada)}, ${c.venta_cancelada_por || ''}`,
      h('button', { class: 'btn sec chico', type: 'button', onclick: intentar(() => marcar([c.key_notif], false, 'Volvió a la lista por cancelar.')) }, 'Corregir')])));
}

// Formulario de una plantilla de Apple: cuadros con lo que la herramienta ya sabe, vista previa y descarga del borrador.
// Lo que se escribe no se guarda en el servidor: va solo al correo. Queda en memoria mientras la página siga abierta, para no
// perderlo si la pestaña se vuelve a pintar (por ejemplo, al guardar el Dispatch ID).
const ESCRITO_PLANTILLAS = {};
function formularioPlantilla(g, url, alDescargar) {
  const escrito = ESCRITO_PLANTILLAS[url] || {};
  const cuadros = Object.fromEntries((g.campos || []).map((x) => ({ ...x, valor: escrito[x.id] ?? x.valor })).map((x) => [x.id, x.opciones
    ? h('select', {}, [h('option', { value: '' }, 'Elegir'), ...x.opciones.map((o) => h('option', { value: o, selected: o === x.valor }, o))])
    : h('input', { type: x.tipo, value: x.valor, maxlength: 500 })]));
  const datos = () => Object.fromEntries(Object.entries(cuadros).map(([id, el]) => [id, el.value]));
  Object.values(cuadros).forEach((el) => el.addEventListener('input', () => { ESCRITO_PLANTILLAS[url] = datos(); }));
  const pre = h('pre', {});
  const faltan = h('div', { class: 'alerta ambar' });
  const mostrar = (x) => {
    pre.textContent = `Para: ${x.para || '—'}\nCC: ${x.cc || '—'}\nAsunto: ${x.subject}\n\n${x.body}`;
    const lista = x.faltan_datos || [];
    faltan.textContent = lista.length ? `Por completar: ${lista.join(', ')}.` : '';
    faltan.hidden = !lista.length;
  };
  mostrar(g);
  return {
    cuerpo: [g.aviso ? h('div', { class: 'alerta ambar' }, g.aviso) : null, faltan,
      (g.campos || []).length ? h('div', { class: 'correo-edicion' }, g.campos.map((x) => h('label', { class: 'campo' }, `${x.etiqueta}${x.obligatorio ? ' *' : ''}`, cuadros[x.id]))) : null, pre],
    botones: [
      (g.campos || []).length ? h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => mostrar(await api('POST', `${url}/vista`, { datos: datos() }))) }, 'Ver cómo queda') : null,
      h('button', { class: 'btn', type: 'button', disabled: (g.falta || []).length ? true : null, onclick: intentar(async () => {
        const resp = await api('POST', url, { datos: datos() }, true);
        const nombre = (resp.headers.get('content-disposition') || '').match(/filename="([^"]+)"/)?.[1] || 'correo_apple.html';
        delete ESCRITO_PLANTILLAS[url];
        descargar(await resp.blob(), nombre); aviso(alDescargar); insigniaCorreos(); pintarCorreos();
      }) }, 'Descargar borrador')],
  };
}

const PLANTILLAS = { sustitucion: 'Plantilla Substitution', fg: 'Plantilla Finish Good (CRU)', refund: 'Plantilla Refund V68' };

// Reemplazos aprobados: un correo por caso al equipo de soporte de Apple (alac_upgrades) con copia a ALAC Field Service.
async function panelCorreosApple() {
  const r = await api('GET', '/api/emails-apple');
  if (!r.correos.length) return null;
  return h('div', { class: 'panel' }, h('h2', {}, 'Correos a Apple: reemplazos aprobados'),
    h('p', {}, `Un correo por caso a ${r.para || '(falta el correo en Administración)'}${r.cc ? `, con copia a ${r.cc}` : ''}. La herramienta escoge la plantilla según la solución: WUR, Upgrade y cambio de color van con «COL - Substitution»; FG, con la del CRU «Finish Good Product Replacement». Se descarga como .html: ábralo, pulse «Copiar correo» y péguelo en Outlook. Al descargarlo, el caso queda como enviado a Apple y sale de esta lista. Los datos del cliente que escriba no se guardan.`),
    r.correos.map((g) => {
      const disp = h('input', { class: 'solo', value: g.dispatch_id || '', maxlength: 40, placeholder: 'Dispatch ID (ej. G695280826)', size: 26 });
      const f = formularioPlantilla(g, `/api/emails-apple/${encodeURIComponent(g.key)}`, 'Descargado. Ábralo, pulse «Copiar correo» y péguelo en Outlook.');
      return h('article', { class: 'correo' },
        h('header', {}, h('h3', {}, `Notificación ${g.notificacion}`), h('span', { class: 'sub' }, `${PLANTILLAS[g.plantilla]} · ${g.tienda} · ${g.tipo}: ${g.parte} → ${g.sku || 'sin SKU'}`), h('span', { class: 'separa' }),
          g.falta.length ? h('span', { class: 'sin-correo' }, `Falta: ${g.falta.join(', ')}`) : null),
        f.cuerpo,
        h('div', { class: 'acciones' },
          puedeEditar() ? [disp, h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
            await api('PATCH', `/api/cases/${encodeURIComponent(g.key)}`, { dispatch_id: disp.value });
            aviso('Dispatch ID guardado.'); pintarCorreos();
          }) }, 'Guardar Dispatch ID')] : null,
          f.botones));
    }));
}

// iPhone Duo (V68): sin inventario en el país, Apple reembolsa. Un correo por reparación a alac_css_escalations y luego el PNS.
async function panelReembolsos() {
  const r = await api('GET', '/api/emails-refund');
  if (!r.correos.length && !r.falta_pns.length) return null;
  return h('div', { class: 'panel' }, h('h2', {}, 'Reembolsos de iPhone Duo (V68)'),
    h('p', {}, 'Un correo por reparación a Customer Relations de Apple; no va a alac_upgrades. Pida antes a la cuenta los datos del cliente. No cambie el asunto ni los campos: Apple devuelve lo que llega distinto. Apenas lo envíe, marque la parte PNS en Field Service Tool, sin esperar respuesta. Los datos del cliente no se guardan.'),
    r.falta_pns.length ? h('div', { class: 'alerta ambar' }, h('b', {}, 'Escalados sin PNS: '), r.falta_pns.map((x) => h('div', {},
      `${x.reparacion} · ${x.parte || '—'} · ${x.tienda} · enviado el ${fecha(x.enviado)} `,
      puedeEditar() ? h('button', { class: 'btn sec chico', type: 'button', onclick: intentar(async () => {
        await api('PATCH', `/api/cases/${encodeURIComponent(x.key)}`, { pns: hoyISO() });
        aviso('PNS registrado.'); insigniaCorreos(); pintarCorreos();
      }) }, 'Ya la marqué PNS') : null))) : null,
    r.correos.map((g) => {
      const f = formularioPlantilla(g, `/api/emails-refund/${encodeURIComponent(g.reparacion)}`, 'Descargado. Péguelo en Outlook, envíelo y marque la parte PNS en FST.');
      return h('article', { class: 'correo' },
        h('header', {}, h('h3', {}, `Reparación ${g.reparacion}`), h('span', { class: 'sub' }, `${PLANTILLAS.refund} · ${g.tienda} · ${g.partes.join(', ')}`)),
        f.cuerpo, h('div', { class: 'acciones' }, f.botones));
    }));
}

// ------------------------------------------------------------------ indicadores
async function pintarIndicadores() {
  const v = vaciar($('#v-indicadores'));
  const k = await api('GET', '/api/kpis');
  const fr = k.fill_rate;
  const cifra = (valor, label, cls) => h('div', { class: `cifra${cls ? ` ${cls}` : ''}` }, h('b', {}, valor), h('span', {}, label));
  v.append(h('div', { class: 'tira' },
    cifra(k.aging.backlog_prom === null ? '—' : `${k.aging.backlog_prom} d`, `aging promedio del backlog (${k.aging.backlog_lineas} líneas por despachar)`, 'principal'),
    cifra(k.aging.despacho_prom === null ? '—' : `${k.aging.despacho_prom} d`, k.aging.despacho_prom === null ? 'aging promedio de despacho: registre fechas de despacho' : `aging promedio de despacho (${k.aging.despachadas_30d} despachadas en 30 días)`),
    cifra(fr.valor === null ? '—' : `${fr.valor}%`, fr.valor === null ? 'cumplimiento de 1ª ETA: registre fechas de despacho para calcularlo' : `cumplimiento de 1ª ETA: despachadas en la ETA o antes (${fr.a_tiempo} de ${fr.evaluadas})`),
    cifra(k.proyeccion.en_riesgo, `en riesgo de ${k.proyeccion.vencen_7d} que vencen en 7 días`, k.proyeccion.en_riesgo ? 'alerta-cifra' : ''),
    cifra(k.pendientes_despacho, `líneas por despachar (${k.reparaciones} reparaciones)`),
    S.me.ver_precios ? cifra(dinero(k.valor.total, k.moneda), k.valor.sin_precio ? `valor pendiente (${k.valor.sin_precio} líneas sin precio)` : 'valor pendiente') : null,
    cifra(k.oh.total, `OH por despachar (${k.oh.demorados} demorados)`, k.oh.demorados ? 'alerta-cifra' : ''),
    cifra(k.kam.pendientes, k.kam.dias_prom === null ? 'esperando al Apple Care Manager' : `esperando al Apple Care Manager (${k.kam.dias_prom} días prom.)`),
  ));
  v.append(h('p', { class: 'nota' }, `Aging del backlog: días promedio desde la creación de las líneas por despachar. Aging de despacho: días promedio de la creación al despacho, en lo despachado los últimos 30 días. Cumplimiento de 1ª ETA (no es el Fill Rate del SOW): líneas cuya primera ETA de Apple pasó desde el ${fecha(fr.desde)}; a tiempo si se despacharon en esa ETA o antes.`,
    fr.sin_registro ? ` ${fr.sin_registro} líneas salieron del reporte sin fecha de despacho y no se cuentan.` : ''));

  const ti = k.tiendas;
  v.append(h('div', { class: 'panel' }, h('h2', {}, 'Tiendas en backlog'),
    h('p', {}, 'Tiendas (AASP) con al menos una línea por despachar. El cliente es el dominio del correo de la tienda (archivo de tiendas); si la tienda no está en ese archivo, la primera palabra de su nombre (ISHOP, MAC, WODEN…).'),
    h('div', { class: 'tira' },
      cifra(ti.con_backlog, 'tiendas con backlog'),
      cifra(ti.clientes, 'clientes'),
      cifra(ti.con_rojas, 'tiendas con líneas en rojo', ti.con_rojas ? 'alerta-cifra' : ''),
      cifra(ti.top10_pct === null ? '—' : `${ti.top10_pct}%`, 'de las líneas está en las 10 tiendas con más casos'),
      cifra(ti.entraron === null ? '—' : `+${ti.entraron} / −${ti.salieron}`, 'tiendas que entraron / salieron en la última carga'))));    

  const barras = (filas, max) => h('div', { class: 'barras' }, filas.flatMap(([label, n, roja]) => {
    const b = h('div', { class: `barra-v${roja ? ' roja' : ''}` }); b.style.width = `${max ? (n / max) * 100 : 0}%`;
    return [h('span', {}, label), h('div', {}, b), h('span', { class: 'num' }, n)];
  }));
  const edad = Object.entries(k.edad);
  const flujo = k.flujo;
  const maxFlujo = Math.max(1, ...flujo.flatMap((f) => [f.nuevas, f.salieron]));
  v.append(h('div', { class: 'rejilla' },
    h('div', { class: 'panel' }, h('h2', {}, 'Flujo diario'),
      h('p', {}, 'Casos que entran y salen del reporte en cada carga. Si salen más de los que entran, el backlog baja.'),
      flujo.length ? h('table', { class: 'mini' },
        h('thead', {}, h('tr', {}, ['Archivo', 'Nuevas', 'Salieron', 'Neto', 'Abiertas', 'Tiendas'].map((t) => h('th', {}, t)))),
        h('tbody', {}, flujo.map((f) => h('tr', {}, h('td', {}, fecha(f.fecha)), h('td', { class: 'num' }, f.nuevas),
          h('td', { class: 'num' }, f.salieron), h('td', { class: `num${f.neto > 0 ? ' dias-neg' : ''}` }, f.neto > 0 ? `+${f.neto}` : f.neto),
          h('td', { class: 'num' }, f.abiertas), h('td', { class: 'num' }, f.tiendas))))) : h('p', { class: 'nota' }, 'Se llena a partir de la segunda carga.'),
      flujo.length > 1 ? barras(flujo.slice(-7).map((f) => [`${fecha(f.fecha)} salieron`, f.salieron]), maxFlujo) : null),
    h('div', { class: 'panel' }, h('h2', {}, 'Edad de lo pendiente'),
      h('p', {}, 'Días desde la creación del caso.'),
      barras(edad.map(([b, n]) => [`${b} días`, n, b === '31+']), Math.max(...edad.map(([, n]) => n)))),
          h('div', { class: 'panel' }, h('h2', {}, 'Edad al despacho'),
      h('p', {}, 'En cuántos días se soluciona cada caso: de la creación al despacho real o, si aún no sale, al despacho posible.'),
      h('div', { class: 'tira' },
        cifra(k.edad_despacho.proyectada_prom === null ? '—' : `${k.edad_despacho.proyectada_prom} d`, 'proyectada (pendientes)'),
        cifra(k.edad_despacho.real_prom === null ? '—' : `${k.edad_despacho.real_prom} d`, `real (${k.edad_despacho.despachadas} despachadas)`)),
      barras(Object.entries(k.edad_despacho.rangos).map(([b, n]) => [`${b} días`, n, b === '31+']),
        Math.max(1, ...Object.values(k.edad_despacho.rangos)))),
    h('div', { class: 'panel' }, h('h2', {}, 'Por solución'),
      h('p', {}, 'Abiertas por tipo de solución, edad al despacho proyectada de lo pendiente y ciclo real de lo despachado.'),
      h('table', { class: 'mini' }, h('thead', {}, h('tr', {}, ['Solución', 'Abiertas', 'Proyectado', 'Despachadas', 'Ciclo real'].map((t) => h('th', {}, t)))),
        h('tbody', {}, k.por_opcion.map((o) => h('tr', {}, h('td', {}, o.opcion), h('td', { class: 'num' }, o.abiertas),
                   h('td', { class: 'num' }, o.proyectado_prom === null ? '—' : `${o.proyectado_prom} d`),
          h('td', { class: 'num' }, o.despachadas), h('td', { class: 'num' }, o.ciclo_prom === null ? '—' : `${o.ciclo_prom} d`)))))),
    h('div', { class: 'panel' }, h('h2', {}, 'Confiabilidad de la ETA'),
      h('p', {}, 'Cuántas líneas abiertas han tenido cambio de ETA desde que entraron al reporte.'),
      h('div', { class: 'tira' }, cifra(k.eta.con_cambios, `de ${k.eta.abiertas} con cambio de ETA`),
        cifra(k.eta.corrimiento_prom === null ? '—' : `${k.eta.corrimiento_prom} d`, 'corrimiento promedio'))),
    h('div', { class: 'panel' }, h('h2', {}, 'Partes con más casos'),
      h('table', { class: 'mini' }, h('thead', {}, h('tr', {}, ['Parte', 'Descripción', 'Líneas', 'Rojas', 'Valor'].map((t) => h('th', {}, t)))),
        h('tbody', {}, k.top_partes.map((p) => h('tr', {}, h('td', { class: 'fecha' }, p.parte), h('td', {}, p.desc), h('td', { class: 'num' }, p.lineas),
          h('td', { class: 'num' }, p.rojas), h('td', { class: 'num' }, dinero(p.valor, k.moneda))))))),
    h('div', { class: 'panel' }, h('h2', {}, 'Tiendas con más casos'),
      h('table', { class: 'mini' }, h('thead', {}, h('tr', {}, ['Tienda', 'Líneas', 'Rojas', 'Valor'].map((t) => h('th', {}, t)))),
        h('tbody', {}, k.top_tiendas.map((p) => h('tr', {}, h('td', {}, p.desc), h('td', { class: 'num' }, p.lineas),
          h('td', { class: 'num' }, p.rojas), h('td', { class: 'num' }, dinero(p.valor, k.moneda))))))),
  ));
}

// ------------------------------------------------------------------ reportes del SOW
const R = { cat: null, vista: null, params: {} };
const COBERTURA = { completo: ['Completo', 'despachado'], parcial: ['Parcial', 'novedad'] };

async function pintarReportes() {
  const v = vaciar($('#v-reportes'));
  R.cat = await api('GET', '/api/reportes');
  v.append(h('div', { class: 'panel' }, h('h2', {}, 'Reportes del SOW'),
    h('p', {}, 'Reportes que pide Apple (sección 11 y 6.1.7). Previsualice, revise las advertencias y descargue el Excel. '
      + 'Los diarios son de la actividad del día hábil anterior y deben estar listos al inicio del día hábil siguiente; '
      + 'cada reporte tarde o inexacto descuenta COP 105.000. Las descargas quedan en la bitácora.'),
    h('div', { class: 'rejilla' }, R.cat.reportes.map(tarjetaReporte))));
  v.append(h('div', { id: 'reporte-vista' }));
  v.append(h('div', { class: 'panel' }, h('h2', {}, 'Lo que no sale de la herramienta'),
    h('p', {}, 'Estos reportes también los pide el SOW, pero necesitan datos que la herramienta no recibe.'),
    h('table', { class: 'mini' }, h('thead', {}, h('tr', {}, ['Reporte', 'Cláusula', 'Frecuencia', 'Qué hace falta'].map((x) => h('th', {}, x)))),
      h('tbody', {}, R.cat.no_cubiertos.map((r) => h('tr', {}, h('td', {}, h('b', {}, r.nombre)), h('td', {}, r.clausula),
        h('td', {}, r.frecuencia), h('td', {}, r.necesita)))))));
  if (R.vista) pintarVistaReporte(R.vista);
}

function tarjetaReporte(r) {
  const p = R.params[r.id] || (R.params[r.id] = { desde: R.cat.desde, hasta: R.cat.hasta });
  const [cob, cls] = COBERTURA[r.cobertura] || [r.cobertura, ''];
  const ver = intentar(async (boton) => {
    boton.disabled = true;
    try {
      const q = r.periodo ? `?desde=${p.desde}&hasta=${p.hasta}` : '';
      R.vista = await api('GET', `/api/reportes/${r.id}${q}`);
      pintarVistaReporte(R.vista);
      $('#reporte-vista').scrollIntoView({ behavior: 'smooth', block: 'start' });
    } finally { boton.disabled = false; }
  });
  const boton = h('button', { class: 'btn', type: 'button', onclick: () => ver(boton) }, 'Previsualizar');
  return h('div', { class: 'bloque' },
    h('h3', {}, r.nombre, ' ', h('span', { class: `etiqueta ${cls}` }, cob)),
    h('p', { class: 'nota' }, `${r.clausula} · ${r.frecuencia}`),
    h('p', {}, r.descripcion),
    r.falta ? h('p', { class: 'nota' }, `Falta: ${r.falta}`) : null,
    r.periodo ? h('div', { class: 'acciones' },
      h('label', { class: 'campo' }, 'Desde', h('input', { type: 'date', value: p.desde, onchange: (e) => { p.desde = e.target.value; } })),
      h('label', { class: 'campo' }, 'Hasta', h('input', { type: 'date', value: p.hasta, onchange: (e) => { p.hasta = e.target.value; } }))) : null,
    h('div', { class: 'acciones' }, boton));
}

function celdaReporte(v, tipo) {
  if (v === null || v === undefined || v === '') return h('td', {}, '—');
  if (tipo === 'fecha') return h('td', { class: 'fecha' }, fechaLarga(String(v)));
  if (tipo === 'num') return h('td', { class: 'num' }, Number(v).toLocaleString('es-CO', { maximumFractionDigits: 2 }));
  return h('td', {}, String(v));
}

function pintarVistaReporte(rep) {
  const caja = $('#reporte-vista');
  if (!caja) return;
  const periodo = rep.periodo ? (rep.desde === rep.hasta ? fechaLarga(rep.desde) : `${fechaLarga(rep.desde)} a ${fechaLarga(rep.hasta)}`) : `corte de hoy (${fechaLarga(rep.desde)})`;
  const fuentes = Object.entries(rep.fuentes || {}).filter(([k]) => ['backlog', 'kgb', 'openorders', 'inventario'].includes(k))
    .map(([k, f]) => `${{ backlog: 'Backlog', kgb: 'KGB', openorders: 'Open Orders', inventario: 'BOH' }[k]} ${fecha(f)}`).join(' · ');
  const bajar = intentar(async (boton) => {
    boton.disabled = true;
    try {
      const q = rep.periodo ? `?desde=${rep.desde}&hasta=${rep.hasta}` : '';
      const r = await api('GET', `/api/reportes/${rep.id}/excel${q}`, undefined, true);
      const nombre = (r.headers.get('content-disposition') || '').match(/filename="([^"]+)"/);
      descargar(await r.blob(), nombre ? nombre[1] : `${rep.id}.xlsx`);
      aviso('Reporte descargado.');
    } finally { boton.disabled = false; }
  });
  const boton = h('button', { class: 'btn', type: 'button', onclick: () => bajar(boton) }, 'Descargar Excel');
  const bajarParticipacion = intentar(async () => {
    const r = await api('GET', '/api/reportes/backlog/participacion', undefined, true);
    const nombre = (r.headers.get('content-disposition') || '').match(/filename="([^"]+)"/);
    descargar(await r.blob(), nombre ? nombre[1] : 'Participacion_por_motivo.xlsx');
    aviso('Participación por motivo descargada (uso interno).');
  });
  vaciar(caja).append(h('div', { class: 'panel' },
    h('h2', {}, `Vista previa: ${rep.nombre}`),
    h('p', {}, `${periodo} · ${rep.total} líneas · ${fuentes || 'sin archivos cargados'}`),
    rep.advertencias.length ? h('div', {}, h('p', { class: 'resumen' }, h('b', {}, 'Revise antes de enviar')),
      rep.advertencias.map((a) => h('div', { class: 'alerta ambar' }, a))) : h('div', { class: 'alerta info' }, 'Sin advertencias.'),
    h('div', { class: 'acciones' }, boton, h('button', { class: 'btn sec', type: 'button', onclick: () => { R.vista = null; vaciar(caja); } }, 'Cerrar vista previa')),
    rep.resumen && rep.resumen.length ? h('div', {}, h('p', { class: 'resumen' }, h('b', {}, 'Participación por motivo'), ' (interno: no va en el Excel para Apple) ',
      rep.id === 'backlog' ? h('button', { class: 'btn sec', type: 'button', onclick: () => bajarParticipacion() }, 'Descargar participación') : null),
      h('table', { class: 'mini' }, h('thead', {}, h('tr', {}, ['Motivo', 'Categoría Apple', 'Líneas', '%'].map((x) => h('th', {}, x)))),
        h('tbody', {}, rep.resumen.map((f) => h('tr', {}, h('td', {}, f['Reason detail']), h('td', {}, f.Reason),
          h('td', { class: 'num' }, f.Lines), h('td', { class: 'num' }, pct1(f.Share * 100))))))) : null,
    rep.total ? h('div', { class: 'marco' }, h('table', {},
      h('thead', {}, h('tr', {}, rep.columnas.map((c) => h('th', {}, c.titulo)))),
      h('tbody', {}, rep.filas.map((f) => h('tr', {}, rep.columnas.map((c) => celdaReporte(f[c.titulo], c.tipo))))))) : h('p', { class: 'vacio' }, 'El reporte no tiene líneas para este periodo.'),
    rep.recortado ? h('p', { class: 'nota' }, `La vista previa muestra las primeras ${rep.filas.length} líneas; el Excel trae las ${rep.total}.`) : null));
}

// ------------------------------------------------------------------ abastecimiento (bloque B)
const pct1 = (x) => (x === null || x === undefined ? '—' : `${Number(x).toLocaleString('es-CO', { maximumFractionDigits: 1 })} %`);
const pts1 = (x) => (x === null || x === undefined ? '—' : `${x > 0 ? '+' : ''}${Number(x).toLocaleString('es-CO', { maximumFractionDigits: 1 })} pts`);
const unid = (x) => (x ? Number(x).toLocaleString('es-CO', { maximumFractionDigits: 0 }) : '—');
const opcionesTexto = (o) => Object.entries(o || {}).map(([k, n]) => `${n} ${k}`).join(', ');

async function pintarPartes() {
  const v = vaciar($('#v-partes'));
  const r = await api('GET', `/api/supply?todas=${S.pTodas ? 1 : 0}`);
  const res = r.resumen; const sal = r.salidas || {}; const n = sal.conteo || {};
  const cifra = (valor, label, cls) => h('div', { class: `cifra${cls ? ` ${cls}` : ''}` }, h('b', {}, valor), h('span', {}, label));
  v.append(h('div', { class: 'panel' }, h('h2', {}, 'Abastecimiento por parte'),
    h('p', {}, `Demanda del backlog frente a lo que viene de Apple: KGB del ${r.kgb_fecha ? fecha(r.kgb_fecha) : '(sin cargar)'} y Open Orders del ${r.oo_fecha ? fecha(r.oo_fecha) : '(sin cargar)'}. `,
      `Una línea que sigue en Open Orders todavía no ha salido de Apple. La llegada de lo pedido se estima como la salida de Apple (Recovery ETA) + ${r.transito_dias} días; el parámetro está en Administración.`)));
  v.append(h('div', { class: 'tira' },
    cifra(res.sin_abasto, `partes sin pedido ni tránsito (${res.sin_abasto_casos} líneas del backlog)`, res.sin_abasto ? 'alerta-cifra' : ''),
    cifra(res.solo_miami, `partes que solo trae Miami (${res.solo_miami_casos} líneas)`),
    cifra(res.con_pedido, `de ${res.partes_con_casos} partes del backlog tienen pedido en Open Orders`),
    cifra(unid(res.oo_unidades), `unidades en Open Orders (${res.oo_lineas} líneas, ${res.oo_ordenes} órdenes)`),
    cifra(sal.desde ? (n.kgb || 0) + (n.otro_item || 0) + (n.sin_rastro || 0) : '—',
      sal.desde ? `líneas salieron de Open Orders del ${fecha(sal.desde)} al ${fecha(sal.hasta)}: ${n.kgb || 0} ya en el KGB, ${n.otro_item || 0} cambiaron de ítem, ${n.sin_rastro || 0} sin rastro`
        : 'líneas que salen de Open Orders (se ve desde la segunda carga)')));
  const buscar = h('input', { type: 'search', value: S.pQ || '', placeholder: 'Parte o descripción', oninput: (ev) => { S.pQ = ev.target.value; filas(); } });
  const filtro = h('select', { onchange: (ev) => { S.pFiltro = ev.target.value; filas(); } },
    [['', 'Todas'], ['alerta', 'Con alerta'], ['SIN_ABASTO', 'Sin pedido ni tránsito'], ['pedido', 'Con pedido en Open Orders']]
      .map(([k, t]) => h('option', { value: k, selected: (S.pFiltro || '') === k }, t)));
  const todas = h('input', { type: 'checkbox', checked: !!S.pTodas, onchange: intentar(async (ev) => { S.pTodas = ev.target.checked; await pintarPartes(); }) });
  const resumen = h('p', { class: 'resumen' });
  const cuerpo = h('tbody');
  const conInv = !!S.me.ver_miami;            // el inventario propio es dato interno de Ingram
  const columnas = conInv ? 11 : 10;
  v.append(h('div', { class: 'barra' }, h('label', { class: 'campo' }, 'Buscar', buscar), h('label', { class: 'campo' }, 'Mostrar', filtro),
    h('label', { class: 'check' }, todas, 'Incluir partes pedidas que no están en el backlog')));
  v.append(resumen);
  v.append(h('div', { class: 'marco' }, h('table', {},
    h('thead', {}, h('tr', {}, ['', 'Parte', 'Casos pendientes', conInv ? 'Inventario propio' : null, 'KGB con guía', 'KGB sin guía', 'Open Orders', 'Estado en Apple', 'Llegada estimada', 'Límite más cercano', 'Alerta']
      .filter((t) => t !== null).map((t) => h('th', {}, t)))), cuerpo)));

  function filas() {
    const q = (S.pQ || '').trim().toLowerCase(); const f = S.pFiltro || '';
    const lista = r.filas.filter((x) => {
      if (q && !`${x.parte} ${x.descripcion || ''} ${x.sustituto || ''}`.toLowerCase().includes(q)) return false;
      if (f === 'alerta' && !x.alertas.length) return false;
      if (f === 'SIN_ABASTO' && !x.alertas.some((a) => a.code === 'SIN_ABASTO')) return false;
      if (f === 'pedido' && !x.oo_qty) return false;
      return true;
    });
    vaciar(resumen).append(h('b', {}, lista.length), ` de ${r.filas.length} partes`);
    vaciar(cuerpo);
    for (const x of lista) {
      const detalle = h('tr', { class: 'parte-detalle', hidden: true }, h('td', { colspan: columnas }));
      cuerpo.append(h('tr', { class: 'parte-fila', title: 'Clic para ver los pedidos de esta parte', onclick: intentar(async () => {
        if (!detalle.hidden) { detalle.hidden = true; return; }
        detalle.hidden = false; await pintarDetalleParte(x.parte, detalle.firstChild);
      }) },
      h('td', { class: 'nivel' }, h('span', { class: `punto ${x.nivel}`, title: x.alertas.map((a) => a.text).join('\n') || 'Sin alertas' })),
      h('td', {}, h('span', { class: 'parte' }, x.parte), h('span', { class: 'sub desc', title: x.descripcion || '' }, x.descripcion),
        x.sustituto ? h('span', { class: 'sub' }, `Sustituto: ${x.sustituto}`) : null),
      h('td', { class: 'num' }, x.casos || '—', x.rojos ? h('span', { class: 'sub dias-neg' }, `${x.rojos} en rojo`) : null,
        x.casos ? h('span', { class: 'sub' }, opcionesTexto(x.opciones)) : null),
      conInv ? h('td', { class: 'num' }, r.inv_fecha ? unid(x.inventario) : '—') : null,
      h('td', { class: 'num' }, unid(x.kgb_con_guia), x.kgb_con_guia ? h('span', { class: 'sub' }, `EDD ${fecha(x.kgb_edd)}`) : null),
      h('td', { class: 'num' }, unid(x.kgb_sin_guia), x.salieron_al_kgb ? h('span', { class: 'sub' }, `${x.salieron_al_kgb} líneas recién salidas de Open Orders`) : null),
      h('td', { class: 'num' }, unid(x.oo_qty), x.oo_qty ? h('span', { class: 'sub' }, `${x.oo_lineas} líneas, ${x.oo_ordenes} órdenes`) : null),
      h('td', {}, x.oo_estado || '—', x.oo_sin_fecha ? h('span', { class: 'sub' }, `${unid(x.oo_sin_fecha)} unid. sin fecha`) : null),
      h('td', { class: 'fecha' }, fecha(x.oo_llegada), x.oo_salida ? h('span', { class: 'sub' }, `sale de Apple ${fecha(x.oo_salida)}`) : null),
      h('td', { class: 'fecha' }, fecha(x.limite)),
      h('td', {}, x.alertas.map((a) => h('div', { class: `alerta ${a.level}` }, a.text)), x.casos ? h('button', {
        class: 'btn sec', type: 'button', onclick: (ev) => { ev.stopPropagation(); S.f.q = x.parte; S.sel = null; mostrar('casos'); },
      }, 'Ver casos') : null)));
      cuerpo.append(detalle);
    }
    if (!lista.length) cuerpo.append(h('tr', {}, h('td', { colspan: columnas, class: 'vacio' }, 'Ninguna parte coincide.')));
  }
  filas();
  v.append(await panelKgbColombia());
  if (S.me.ver_miami) v.append(await panelInventario());
  if (S.me.ver_miami) v.append(await panelMiami());
}

async function pintarDetalleParte(parte, celda) {
  vaciar(celda).append(h('p', { class: 'nota' }, 'Cargando…'));
  const d = await api('GET', `/api/supply/${encodeURIComponent(parte)}`);
  vaciar(celda);
  celda.append(h('p', { class: 'nota' }, `${d.casos_pendientes} casos pendientes de esta parte${d.sustituto ? ` (se suma el sustituto ${d.sustituto})` : ''}. `,
    d.historia.length ? `Unidades en Open Orders por día: ${d.historia.map((x) => `${fecha(x.file_date)} ${x.unidades}`).join(' · ')}.` : ''));
  celda.append(d.open_orders.length ? h('table', { class: 'mini' },
    h('thead', {}, h('tr', {}, ['Orden', 'Ítem', 'Parte', 'Unid.', 'Estado', 'Recovery ETA (texto de Apple)', 'Sale de Apple', 'Llegada est.', 'Tipo', 'En Open Orders desde'].map((t) => h('th', {}, t)))),
    h('tbody', {}, d.open_orders.map((o) => h('tr', {}, h('td', {}, o.sales_ord), h('td', {}, o.item), h('td', {}, o.part), h('td', { class: 'num' }, o.remaining_qty),
      h('td', {}, o.status, o.bloqueo ? h('span', { class: 'sub' }, `Bloqueo ${o.bloqueo}`) : null), h('td', {}, o.recovery_raw || '—'),
      h('td', { class: 'fecha' }, fecha(o.salida_est)), h('td', { class: 'fecha' }, fecha(o.llegada_est)), h('td', {}, o.tipo), h('td', { class: 'fecha' }, fecha(o.first_seen))))))
    : h('p', { class: 'nota' }, 'No hay líneas de esta parte en Open Orders.'));
  if (d.salidas.length) {
    celda.append(h('p', { class: 'nota' }, 'Salieron de Open Orders en la última carga: ',
      d.salidas.map((s) => `${s.orden}/${s.item} (${s.cantidad} unid.): ${s.resultado}`).join('; '), '.'));
  }
}

// ------------------------------------------------------------------ compras a CEVA
async function pintarCeva() {
  const v = vaciar($('#v-ceva'));
  const sinTildes = (t) => String(t || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
  const r = await api('GET', '/api/compras-ceva');
  const res = r.resumen;
  const cifra = (valor, label, cls) => h('div', { class: `cifra${cls ? ` ${cls}` : ''}` }, h('b', {}, valor), h('span', {}, label));
  v.append(h('div', { class: 'panel' }, h('h2', {}, 'Compras a CEVA'),
    h('p', {}, `KGB del ${r.kgb_fecha ? fecha(r.kgb_fecha) : '(sin cargar)'}. Lo que viaja a Ingram llega a nuestra bodega y no se compra. `,
      'Lo que viaja a CEVA (Anovo Colombia) llega a la bodega de CEVA y sus unidades no pasan a Ingram: cuando llegue hay que comprárselo. ',
      `La compra es el día en que la parte llega a CEVA (EDD del KGB) y llega a Ingram ${r.lead_dias} días hábiles después. `,
      `Lo que CEVA ya tiene en su ONHAND${r.ceva_fecha ? ` (archivo del ${fechaLarga(r.ceva_fecha)})` : ''} se puede comprar hoy.`,
      r.cierre ? ` Ingram no recibe mercancía después del ${fechaLarga(r.cierre)}.` : '')));
  if (!r.kgb_fecha) { v.append(h('p', { class: 'alerta ambar' }, 'Cargue el KGB en Cargas para ver las compras.')); return; }
  if (!res.kgb_filas_ceva) {
    v.append(h('p', { class: 'alerta ambar' }, 'El KGB cargado no trae tránsito a CEVA (Anovo Colombia). Si debería traerlo, revise «Clientes del KGB que son de CEVA» en Administración y vuelva a cargar el archivo.'));
  }
  if (avisoCeva()) v.append(h('p', { class: 'alerta rojo' }, avisoCeva()));
  if ((r.reemplazos || []).length) {
    v.append(h('div', { class: 'panel' }, h('h2', {}, `Reemplazos aprobados por comprar (${r.reemplazos.length})`),
      h('p', {}, 'Ya aprobaron la ACM y el cliente y no hay unidad propia: se compran a CEVA en paralelo al correo a ALAC. Abra el caso para registrar la compra.'),
      h('div', { class: 'marco' }, h('table', { class: 'mini' },
        h('thead', {}, h('tr', {}, ['SKU a comprar', 'Solución', 'Caso', 'Tienda', 'Pieza original', 'Correo a ALAC'].map((t) => h('th', {}, t)))),
        h('tbody', {}, r.reemplazos.map((x) => h('tr', { title: 'Abrir el caso', onclick: () => abrirDetalle(x.key) },
          h('td', {}, h('b', {}, x.sku)), h('td', {}, x.solucion), h('td', {}, x.key), h('td', {}, x.tienda), h('td', {}, x.parte || '—'),
          h('td', {}, x.enviado_alac ? fecha(x.enviado_alac) : 'Pendiente'))))))));
  }
  v.append(h('div', { class: 'tira' },
    cifra(unid(res.unidades_ceva), `unidades a comprar a CEVA (${res.partes_ceva} partes): ${unid(res.unidades_stock) || 0} en su bodega y ${unid(res.unidades_transito) || 0} en tránsito`),
    cifra(unid(res.comprar_hoy), 'unidades que ya se pueden comprar hoy', res.comprar_hoy ? 'alerta-cifra' : ''),
    cifra(unid(res.rojas), `unidades con alerta roja (cierre de recepción o más de ${r.cambio_dias} días hábiles)`, res.rojas ? 'alerta-cifra' : ''),
    cifra(unid(res.casos_ingram), 'casos que se resuelven con el tránsito de Ingram (no comprar)'),
    cifra(unid(res.casos_sin_transito), 'casos sin tránsito de Ingram ni de CEVA')));

  const buscar = h('input', { type: 'search', value: S.cQ || '', placeholder: 'Parte, tienda o caso', oninput: (ev) => { S.cQ = ev.target.value; filas(); } });
  const filtro = h('select', { onchange: (ev) => { S.cFiltro = ev.target.value; filas(); } },
    [['', 'Todas'], ['hoy', 'Comprar hoy'], ['alerta', 'Con alerta']].map(([k, t]) => h('option', { value: k, selected: (S.cFiltro || '') === k }, t)));
  const resumen = h('p', { class: 'resumen' });
  const cuerpo = h('tbody');
  v.append(h('div', { class: 'barra' }, h('label', { class: 'campo' }, 'Buscar', buscar), h('label', { class: 'campo' }, 'Mostrar', filtro),
    h('button', { class: 'btn sec', type: 'button', onclick: () => descargarCeva(r) }, 'Descargar CSV')));
  v.append(resumen);
  v.append(h('div', { class: 'marco' }, h('table', {},
    h('thead', {}, h('tr', {}, ['', 'Parte', 'Unid.', 'Comprar el', 'Dónde está', 'Llega a Ingram', 'Despacho posible', 'Guías', 'Alertas']
      .map((t) => h('th', {}, t)))), cuerpo)));

  function filas() {
    const q = sinTildes((S.cQ || '').trim());
    const f = S.cFiltro || '';
    const lista = r.lineas.filter((x) => {
      if (q && !sinTildes(`${x.parte} ${x.descripcion || ''} ${x.casos.map((c) => `${c.tienda || ''} ${c.key_notif} ${c.parte_caso || ''}`).join(' ')}`).includes(q)) return false;
      if (f === 'hoy' && !x.comprar_hoy) return false;
      if (f === 'alerta' && !x.alertas.length) return false;
      return true;
    });
    vaciar(resumen).append(h('b', {}, lista.length), ` de ${r.lineas.length} compras`);
    vaciar(cuerpo);
    for (const x of lista) {
      const detalle = h('tr', { class: 'parte-detalle', hidden: true }, h('td', { colspan: 9 }, tablaCasosCeva(x)));
      cuerpo.append(h('tr', { class: 'parte-fila', title: 'Clic para ver los casos de esta compra', onclick: () => { detalle.hidden = !detalle.hidden; } },
        h('td', { class: 'nivel' }, h('span', { class: `punto ${x.nivel}`, title: x.alertas.map((a) => a.text).join('\n') || 'Sin alertas' })),
        h('td', {}, h('span', { class: 'parte' }, x.parte), h('span', { class: 'sub desc', title: x.descripcion || '' }, x.descripcion)),
        h('td', { class: 'num' }, unid(x.unidades)),
        h('td', { class: 'fecha' }, h('b', {}, fecha(x.comprar_el)), x.comprar_hoy ? h('span', { class: 'sub dias-neg' }, 'hoy o ya vencida') : null),
        x.origen === 'stock_ceva'
          ? h('td', {}, 'En la bodega de CEVA', h('span', { class: 'sub' }, 'ONHAND'))
          : h('td', { class: 'fecha' }, `Llega a CEVA ${fecha(x.llega_ceva)}`, x.eventos.length ? h('span', { class: 'sub' }, x.eventos.join(', ')) : null),
        h('td', { class: 'fecha' }, fecha(x.llega_ingram)),
        h('td', { class: 'fecha' }, fecha(x.despacho)),
        h('td', {}, x.guias.length ? x.guias.join(', ') : '—'),
        h('td', {}, x.alertas.map((a) => h('div', { class: `alerta ${a.level}` }, a.text)))));
      cuerpo.append(detalle);
    }
    if (!lista.length) cuerpo.append(h('tr', {}, h('td', { colspan: 9, class: 'vacio' }, r.lineas.length ? 'Ninguna compra coincide.' : 'No hay nada que comprarle a CEVA con los archivos cargados.')));
  }
  filas();

  const seccion = (titulo, nota, cabecera, filasTabla) => h('div', { class: 'panel' }, h('h2', { class: 'separado' }, titulo), h('p', {}, nota),
    filasTabla.length ? h('div', { class: 'marco' }, h('table', {}, h('thead', {}, h('tr', {}, cabecera.map((t) => h('th', {}, t)))), h('tbody', {}, filasTabla)))
      : h('div', { class: 'vacio' }, 'Nada por mostrar.'));
  v.append(seccion('Se resuelven con el tránsito de Ingram (no comprar)',
    'Cada unidad en tránsito a Ingram cubre un caso pendiente. Para seguirlas, vea la guía en la pestaña Guías.',
    ['Parte', 'Casos cubiertos', 'Última llegada (EDD)'],
    r.ingram.map((g) => h('tr', {}, h('td', {}, h('span', { class: 'parte' }, g.parte), h('span', { class: 'sub desc' }, g.descripcion)),
      h('td', { class: 'num' }, unid(g.casos)), h('td', { class: 'fecha' }, fecha(g.edd))))));
  v.append(seccion('Casos sin tránsito de Ingram ni de CEVA',
    'Ni la parte ni sus sustitutos oficiales vienen en el KGB ni están en el ONHAND de CEVA: no hay nada que comprarle a CEVA todavía. Revise Open Orders o Miami.',
    ['Parte', 'Casos', 'Caso más antiguo'],
    r.sin_transito.map((g) => h('tr', {}, h('td', {}, h('span', { class: 'parte' }, g.parte), h('span', { class: 'sub desc' }, g.descripcion)),
      h('td', { class: 'num' }, unid(g.casos)), h('td', { class: 'fecha' }, fecha(g.mas_antiguo))))));
  if (res.ceva_sin_despachar) {
    v.append(h('p', { class: 'nota' }, `Referencia: ${unid(res.ceva_sin_despachar)} líneas de CEVA en el KGB siguen en «Ship Backlog» o «Ship No Pickup»; no son tránsito y no se cuentan arriba.`));
  }
}

function tablaCasosCeva(x) {
  return h('table', { class: 'mini' },
    h('thead', {}, h('tr', {}, ['Tienda', 'Caso', 'Parte del caso', 'Creado', 'Límite 1ª ETA', 'Despacho posible', 'Días hábiles', 'Guía', ''].map((t) => h('th', {}, t)))),
    h('tbody', {}, x.casos.map((c) => h('tr', {}, h('td', {}, c.tienda || '—'), h('td', {}, c.key_notif),
      h('td', {}, c.parte_caso || '—', c.via === 'sustituto' ? h('span', { class: 'sub' }, 'se compra el sustituto oficial') : null),
      h('td', { class: 'fecha' }, fecha(c.creado)), h('td', { class: 'fecha' }, fecha(c.limite)), h('td', { class: 'fecha' }, fecha(c.despacho)),
      h('td', { class: 'num' }, c.dias_habiles === null || c.dias_habiles === undefined ? '—' : c.dias_habiles), h('td', {}, c.guia || '—'),
      h('td', {}, h('button', { class: 'btn sec', type: 'button', onclick: (ev) => { ev.stopPropagation(); S.f.q = c.key_notif; S.sel = null; mostrar('casos'); } }, 'Ver caso'))))));
}

function descargarCeva(r) {
  const cab = ['Parte', 'Descripcion', 'Unidades', 'Comprar el', 'Donde esta', 'Llega a CEVA', 'Llega a Ingram', 'Despacho posible', 'Guias', 'Casos', 'Alertas'];
  const celda = (t) => `"${String(t ?? '').replace(/"/g, '""')}"`;
  const filas = r.lineas.map((x) => [x.parte, x.descripcion, x.unidades, x.comprar_el, x.origen === 'stock_ceva' ? 'Bodega de CEVA (ONHAND)' : 'En tránsito a CEVA',
    x.llega_ceva, x.llega_ingram, x.despacho, x.guias.join(' '), x.casos.map((c) => c.key_notif).join(' '), x.alertas.map((a) => a.text).join(' | ')]);
  const csv = `﻿${[cab, ...filas].map((f) => f.map(celda).join(';')).join('\r\n')}`;
  descargar(new Blob([csv], { type: 'text/csv;charset=utf-8' }), `compras_ceva_${hoyISO()}.csv`);
}

// ------------------------------------------------------------------ soluciones: sustitutos, reemplazo y reserva
function bloqueSoluciones(c, key, editable) {
  const caja = h('div', { class: 'bloque soluciones' }, h('h3', {}, 'Soluciones'));
  const recargar = async (msg) => { if (msg) aviso(msg); await cargarCasos(); pintarTabla(); insigniaCorreos(); abrirDetalle(key); };
  const url = `/api/cases/${encodeURIComponent(key)}`;
  const solucion = c.aprobacion_cliente;
  const enReemplazo = !!solucion;
  const enBodega = ['Recibido', 'En inventario', 'Inventario propio'].includes(c.llegada_fuente);

  // Recorrido del reemplazo: es una secuencia real (cada paso espera al anterior).
  if (enReemplazo || c.reserva_sku) {
    const paso = (estado, titulo, detalle) => h('li', { class: `paso ${estado}` }, h('b', {}, titulo), h('span', {}, detalle));
    const acm = c.aprobacion_kam;
    const pasos = [];
    // La reserva va primero: así dos casos que esperan aprobación no cuentan con la misma pieza.
    const pasoReserva = () => {
      if (!c.reserva_sku) return paso(c.sku_reemplazo ? 'actual' : 'espera', 'Reserva', c.sku_reemplazo ? 'Sin unidades libres' : 'Falta el SKU');
      const n = c.reserva_at ? diasEntre(c.reserva_at, hoyISO()) : 0;
      return paso('hecho', 'Reserva', `${c.reserva_sku}, hace ${n} día${n === 1 ? '' : 's'}. ${c.reserva_iwm ? `En IWM desde el ${fecha(c.reserva_iwm)}` : 'Falta en IWM'}`);
    };
    if (!enReemplazo) pasos.push(pasoReserva());
    if (enReemplazo) {
      pasos.push(paso(c.sku_reemplazo ? 'hecho' : 'actual', 'Propuesto', c.sku_reemplazo ? `${solucion}${c.reemplazo_tipo ? `: ${c.reemplazo_tipo}` : ''}, SKU ${c.sku_reemplazo}` : `${solucion}: falta el SKU`));
      pasos.push(pasoReserva());
      pasos.push(paso(acm === 'Aprobada' ? 'hecho' : acm === 'Rechazada' ? 'mal' : 'actual', 'ACM',
        acm === 'Pendiente' ? (c.kam_enviado ? `Pedida el ${fecha(c.kam_enviado)}` : 'Falta enviar el correo') : acm));
      const cl = c.confirmacion_cliente;
      pasos.push(paso(cl === 'Aprobada' ? 'hecho' : cl === 'Rechazada' ? 'mal' : c.apple_enviado ? 'hecho' : acm === 'Aprobada' ? 'actual' : 'espera', 'Cliente',
        cl === 'Aprobada' ? 'Aprobó' : cl === 'Rechazada' ? 'Rechazó' : c.apple_enviado ? 'Enviado antes a ALAC' : acm === 'Aprobada' ? (c.cliente_enviado ? `Preguntado el ${fecha(c.cliente_enviado)}` : 'Falta preguntarle') : 'Después de la ACM'));
    }
    if (enReemplazo) {
      const aprobado = !!c.apple_enviado || (acm === 'Aprobada' && c.confirmacion_cliente === 'Aprobada');
      pasos.push(paso(c.apple_enviado ? 'hecho' : aprobado ? 'actual' : 'espera', 'Información a ALAC',
        c.apple_enviado ? `Enviada el ${fecha(c.apple_enviado)}` : aprobado ? `Falta el correo a alac_upgrades${c.dispatch_id ? '' : ' (y el Dispatch ID)'}` : 'Después de las aprobaciones'));
      // En paralelo al correo a ALAC: comprar a CEVA si la pieza no está en el inventario propio
      const compra = c.compra_miami;
      if (solucion === 'FG' && acm === 'Aprobada') {
        const lista = c.compra_fg && c.compra_fg !== S.me.compras_fg[0];
        pasos.push(paso(lista || c.reserva_sku ? 'hecho' : 'actual', 'Compra (en paralelo)', c.reserva_sku ? 'Del inventario propio' : c.compra_fg || S.me.compras_fg[0]));
      } else if (compra || (c.sku_reemplazo && !c.reserva_sku && !c.sku_propio)) {
        pasos.push(paso(compra ? 'hecho' : aprobado && c.sku_ceva ? 'actual' : 'espera', 'Compra (en paralelo)',
          compra ? `Comprada a ${compra.proveedor || 'Miami'} el ${fecha(compra.fecha_compra)}` : c.sku_ceva ? `CEVA tiene ${c.sku_ceva}` : 'CEVA no tiene unidades'));
      }
      pasos.push(paso(c.css_linea ? 'hecho' : c.apple_enviado ? 'actual' : 'espera', 'Respuesta de ALAC', c.css_linea ? `Línea nueva el ${fecha(c.css_linea)}` : 'Línea nueva en GSX'));
      pasos.push(paso(c.pns ? 'hecho' : c.css_linea ? 'actual' : 'espera', 'PNS', c.pns ? `Línea anterior el ${fecha(c.pns)}` : 'Enviar el PNS de la línea anterior'));
      pasos.push(paso(c.sap_editado ? 'hecho' : c.pns ? 'actual' : 'espera', 'Nota de venta SAP', c.sap_editado ? `Editada el ${fecha(c.sap_editado)}` : 'Editar para despachar'));
    }
    pasos.push(paso(enBodega ? 'hecho' : 'espera', 'En bodega', enBodega ? (c.reemplazo_pendiente ? 'Apartada; falta aprobación' : 'Lista para despachar') : (c.kgb_match === 'guia_parte' || c.kgb_match === 'guia_sustituto' ? 'En tránsito' : 'Pendiente')));
    caja.append(h('ol', { class: 'pasos' }, pasos));
    const listo = enReemplazo && (c.apple_enviado || (acm === 'Aprobada' && c.confirmacion_cliente === 'Aprobada'));
    if (editable && listo && !c.compra_miami && !c.reserva_sku && !c.sku_propio && c.sku_ceva && S.me.puede_comprar) {
      caja.append(h('div', { class: 'acciones' }, h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
        if (!confirm(`¿Registrar la compra de ${c.sku_reemplazo} a CEVA Colombia con fecha de hoy?`)) return;
        await api('POST', `${url}/miami`, { proveedor: 'CEVA Colombia', part: c.sku_reemplazo, fecha_compra: hoyISO() });
        await recargar('Compra a CEVA registrada.');
      }) }, `Registrar compra a CEVA de ${c.sku_reemplazo}`)));
    }
  }

  const lista = h('div', { class: 'candidatas' }, h('p', { class: 'nota' }, 'Consultando inventario y tránsito…'));
  const sku = h('input', { value: c.sku_reemplazo || '', maxlength: 60, placeholder: 'Ej. 661-12345', 'aria-label': 'SKU de reemplazo' });
  const tipo = h('select', { 'aria-label': 'Tipo de reemplazo' }, SOL_APRUEBA.map((t) => h('option', { value: t, selected: t === (solucion || 'WUR') }, t)));
  const motivo = h('select', { 'aria-label': 'Motivo del Upgrade' }, S.me.tipos_upgrade.map((t) => h('option', { value: t, selected: t === c.reemplazo_tipo }, t)));
  const campoMotivo = h('label', { class: 'campo' }, 'Motivo del Upgrade', motivo);
  const verMotivo = () => { campoMotivo.hidden = tipo.value !== 'Upgrade'; };
  tipo.addEventListener('change', verMotivo); verMotivo();

  const pintar = (sug) => {
    vaciar(lista);
    if ((sug.otros_mismo_sku || []).length) lista.append(h('div', { class: 'alerta ambar' }, `Otros casos esperan aprobación con este mismo SKU (${c.sku_reemplazo}): ${sug.otros_mismo_sku.join(', ')}.`));
    lista.append(h('p', { class: 'nota' }, `Inventario propio al ${sug.inventario_fecha ? fechaLarga(sug.inventario_fecha) : '(sin cargar)'}, KGB al ${sug.kgb_fecha ? fechaLarga(sug.kgb_fecha) : '(sin cargar)'}, ONHAND de CEVA al ${sug.ceva_fecha ? fechaLarga(sug.ceva_fecha) : '(sin cargar)'}.`));
    sug.candidatas.forEach((f) => {
      const clase = f.libres ? 'hay' : f.transito_qty || f.ceva ? 'viene' : 'nada';
      const datos = [
        h('span', { class: `cifra-pieza ${f.libres ? 'ok' : ''}` }, h('b', {}, f.libres), ' en inventario'),
        h('span', { class: `cifra-pieza ${f.transito_qty ? 'ok' : ''}` }, h('b', {}, f.transito_qty), ' en tránsito'),
        h('span', { class: `cifra-pieza ${f.ceva ? 'ok' : ''}` }, h('b', {}, f.ceva), ' en CEVA Colombia'),
      ];
      const detalle = [
        f.transito_qty ? `Llega ${fecha(f.transito_edd)}${f.guias.length ? `, guía ${f.guias.join(', ')}` : ''}.` : null,
        f.open_order ? `Open Orders: hacia ${fecha(f.open_order)}.` : null,
        f.reservada_otros ? `${f.reservada_otros} unidad${f.reservada_otros > 1 ? 'es' : ''} reservada${f.reservada_otros > 1 ? 's' : ''} para otros casos.` : null,
      ].filter(Boolean).join(' ');
      lista.append(h('div', { class: `cand ${clase}` },
        h('div', { class: 'cand-cab' }, h('b', {}, f.parte), h('span', { class: 'sub' }, `${f.origen}${f.descripcion ? `, ${f.descripcion}` : ''}`)),
        h('div', { class: 'cand-cifras' }, datos),
        detalle ? h('p', { class: 'nota' }, detalle) : null,
        editable ? h('div', { class: 'acciones' },
          f.origen === 'Sustituto oficial' ? h('button', { class: 'btn sec chico', type: 'button', onclick: intentar(async () => {
            await api('PATCH', url, { propuesta: 'Sustituto', sku_reemplazo: f.parte });
            await recargar(`Solución: sustituto oficial ${f.parte}. No requiere aprobación de Apple.`);
          }) }, 'Usar como sustituto (sin aprobación)')
            : (f.origen !== 'Pieza original' ? h('button', { class: 'btn sec chico', type: 'button', onclick: () => { sku.value = f.parte; sku.focus(); } }, 'Usar como reemplazo') : null),
          f.reservada_aqui
            ? h('button', { class: 'btn sec chico', type: 'button', onclick: intentar(async () => { await api('DELETE', `${url}/reserva`); await recargar('Reserva liberada.'); }) }, 'Liberar reserva')
            : (f.libres && !c.reserva_sku ? h('button', { class: 'btn chico', type: 'button', onclick: intentar(async () => { await api('POST', `${url}/reserva`, { sku: f.parte }); await recargar('Pieza reservada. Logística la ve en la pestaña Reservas.'); }) }, 'Reservar pieza') : null)) : null));
    });
  };
  const cargar = (extra) => intentar(async () => pintar(await api('GET', `${url}/sugerencias${extra ? `?sku=${encodeURIComponent(extra)}` : ''}`)))();
  if (S.me.ver_abastecimiento) cargar();       // logística solo reserva en IWM: no ve inventario ni compras
  caja.append(lista);
  if (editable) {
    caja.append(h('div', { class: 'proponer' },
      h('div', { class: 'form' },
        h('label', { class: 'campo ancho' }, 'SKU de reemplazo', sku), h('label', { class: 'campo' }, 'Tipo', tipo), campoMotivo),
      h('div', { class: 'acciones' },
        h('button', { class: 'btn sec', type: 'button', onclick: () => { if (sku.value.trim()) cargar(sku.value.trim()); else aviso('Escriba un SKU para consultarlo.', true); } }, 'Consultar SKU'),
        h('button', { class: 'btn', type: 'button', onclick: intentar(async () => {
          if (!sku.value.trim()) { aviso('Escriba o elija el SKU de reemplazo.', true); return; }
          const body = { propuesta: tipo.value, sku_reemplazo: sku.value, reemplazo_tipo: tipo.value === 'Upgrade' ? motivo.value : '' };
          await api('PATCH', url, body);
          await recargar('Reemplazo propuesto. Queda pendiente de la ACM: el correo está en Correos.');
        }) }, 'Proponer reemplazo')),
      h('p', { class: 'nota' }, 'Flujo de WUR, Upgrade, cambio de color y FG: aprueba la ACM, confirma el cliente, se envía la información a ALAC (y en paralelo se compra a CEVA si hace falta), con su respuesta se envía el PNS de la línea anterior y se edita la nota de venta en SAP para despachar. Un cambio de color solo aplica a una unidad completa. El correo a ALAC queda en Correos y necesita el Dispatch ID del caso.')));
  }
  return caja;
}

// Un sustituto que se alcanza a través de otro (cadena del listado de Apple) se muestra con esa parte: «P (vía Q)».
function nombreSustituto(c, p) {
  const via = (c.sustitutos_encadenados || {})[p];
  return via ? `${p} (vía ${via})` : p;
}

// Sustitutos oficiales: misma parte, fit y función, otro número de parte. No los aprueba Apple (a diferencia de los reemplazos).
function bloqueSustitutos(c, key, editable) {
  const disp = Object.fromEntries((c.sustitutos_disponibles || []).map((x) => [x.parte, x]));
  const elegido = c.propuesta === 'Sustituto' ? c.sku_reemplazo : null;
  const filas = c.sustitutos_oficiales.map((p) => {
    const x = disp[p] || { inventario: 0, transito: 0, ceva: 0, open_orders: null };
    return h('tr', { class: elegido === p ? 'elegido' : '' },
      h('td', {}, h('b', {}, p), (c.sustitutos_encadenados || {})[p] ? h('span', { class: 'sub' }, ` vía ${c.sustitutos_encadenados[p]}`) : null), h('td', { class: 'num' }, x.inventario), h('td', { class: 'num' }, x.transito ? `${x.transito} (llega ${fecha(x.transito_edd)})` : 0),
      h('td', { class: 'num' }, x.ceva), h('td', {}, x.open_orders ? fecha(x.open_orders) : '—'),
      h('td', {}, editable && elegido !== p ? h('button', { class: 'btn sec chico', type: 'button', onclick: intentar(async () => {
        await api('PATCH', `/api/cases/${encodeURIComponent(key)}`, { propuesta: 'Sustituto', sku_reemplazo: p });
        aviso(`Solución: sustituto oficial ${p}. No requiere aprobación de Apple.`); await cargarCasos(); pintarTabla(); abrirDetalle(key);
      }) }, 'Usar este sustituto') : (elegido === p ? 'Elegido' : null)));
  });
  return h('div', { class: 'bloque' }, h('h3', {}, 'Sustitutos oficiales'),
    h('p', { class: 'nota' }, 'Misma parte, fit y función, con otro número de parte (listado oficial de Apple). No requieren aprobación de Apple. Los reemplazos (WUR, Upgrade, FG) sí, y van en Soluciones.'),
    h('table', { class: 'mini' }, h('thead', {}, h('tr', {}, ['Sustituto', 'Inventario', 'Tránsito (KGB)', 'CEVA Colombia', 'Open Orders', ''].map((t) => h('th', {}, t)))),
      h('tbody', {}, filas)));
}

// VPN de Finished Good parecidos al equipo del cliente: los que se deben preguntar para cotizar.
function bloqueFinishGoods(key) {
  const caja = h('div', { class: 'bloque' }, h('h3', {}, 'Finished Good para cotizar'), h('p', { class: 'nota' }, 'Buscando…'));
  intentar(async () => {
    const r = await api('GET', `/api/cases/${encodeURIComponent(key)}/finishgoods`);
    caja.lastChild.remove();
    if (!r.cargada) { caja.append(h('p', { class: 'nota' }, 'Falta cargar la lista de precios de Finished Good (pestaña Cargas).')); return; }
    caja.append(h('p', { class: 'nota' }, `Equipo del cliente: ${r.equipo || '—'}. Precios DAC sin IVA del ${fecha(r.fecha)}.`));
    if (r.upgrade && r.opciones.length) caja.append(h('div', { class: 'alerta ambar' }, 'El mismo modelo no está en la lista: estas opciones son de un modelo superior (Upgrade; requiere ACM y cliente).'));
    r.avisos.forEach((a) => caja.append(h('div', { class: 'alerta ambar' }, a)));
    if (r.motivo) { caja.append(h('p', { class: 'nota' }, r.motivo)); return; }
    caja.append(h('table', { class: 'mini' }, h('thead', {}, h('tr', {}, ['VPN', 'Descripción', `Precio (${r.moneda})`, 'Cambia', ''].map((t) => h('th', {}, t)))),
      h('tbody', {}, r.opciones.map((o) => h('tr', {}, h('td', {}, h('b', {}, o.vpn)), h('td', {}, o.descripcion),
        h('td', { class: 'num' }, o.precio === null ? '—' : o.precio.toLocaleString('es-CO')), h('td', {}, o.difiere.join(', ') || 'Nada'),
        h('td', {}, h('button', { class: 'btn sec chico', type: 'button', onclick: intentar(async () => { await navigator.clipboard.writeText(o.vpn); aviso(`${o.vpn} copiado.`); }) }, 'Copiar')))))));
  })();
  return caja;
}

function bloqueAbastecimiento(c) {
  const caja = h('div', { class: 'bloque' }, h('h3', {}, 'Abastecimiento (Open Orders de Apple)'), h('p', { class: 'nota' }, 'Cargando…'));
  intentar(async () => {
    const d = await api('GET', `/api/supply/${encodeURIComponent(c.assembly)}`);
    caja.lastChild.remove();
    const oo = d.open_orders; const total = oo.reduce((s, o) => s + (o.remaining_qty || 0), 0);
    const proxima = oo.find((o) => o.llegada_est);
    caja.append(h('p', { class: 'nota' }, oo.length
      ? `${total} unid. pedidas a Apple en ${oo.length} líneas. ${proxima ? `La primera saldría de Apple el ${fechaLarga(proxima.salida_est)} y llegaría hacia el ${fechaLarga(proxima.llegada_est)} (estimado).` : 'Ninguna tiene fecha de salida todavía.'} Hay ${d.casos_pendientes} casos pendientes de esta parte.`
      : `Esta parte no está en Open Orders. Hay ${d.casos_pendientes} casos pendientes de esta parte.`));
    if (oo.length) {
      caja.append(h('table', { class: 'mini' }, h('thead', {}, h('tr', {}, ['Orden', 'Unid.', 'Estado', 'Sale de Apple', 'Llegada est.'].map((t) => h('th', {}, t)))),
        h('tbody', {}, oo.slice(0, 6).map((o) => h('tr', {}, h('td', {}, `${o.sales_ord}/${o.item}`), h('td', { class: 'num' }, o.remaining_qty),
          h('td', {}, o.status), h('td', { class: 'fecha' }, fecha(o.salida_est)), h('td', { class: 'fecha' }, fecha(o.llegada_est)))))));
      if (oo.length > 6) caja.append(h('p', { class: 'nota' }, `Y ${oo.length - 6} líneas más en la pestaña Abastecimiento.`));
    }
  })();
  return caja;
}

async function panelKgbColombia() {
  const filas = await api('GET', '/api/kgb-colombia');
  const u = filas[0];
  const cifra = (valor, label) => h('div', { class: 'cifra' }, h('b', {}, valor), h('span', {}, label));
  const variacion = (x) => (x === undefined || x === null ? '—' : h('span', { class: x > 0 ? 'var-sube' : x < 0 ? 'var-baja' : '' }, pts1(x)));
  return h('div', { class: 'panel' }, h('h2', {}, 'KGB: lo que va a Colombia'),
    h('p', {}, 'Porcentaje de las líneas del KGB completo (todos los países) que tienen destino Colombia, y cuánto cambió frente al KGB anterior.'),
    u ? h('div', { class: 'tira' },
      cifra(pct1(u.pct_filas), `de las líneas del KGB del ${fecha(u.fecha)} van a Colombia (${u.filas_co} de ${u.filas})`),
      cifra(variacion(u.var_filas), 'frente al KGB anterior')) : h('p', { class: 'nota' }, 'Sin KGB cargado.'),
    filas.length ? h('table', { class: 'mini' },
      h('thead', {}, h('tr', {}, ['KGB', 'Líneas a Colombia', '% de líneas', 'Cambio', 'Guías a Colombia'].map((t) => h('th', {}, t)))),
      h('tbody', {}, filas.map((x) => h('tr', {}, h('td', {}, fecha(x.fecha)), h('td', { class: 'num' }, `${x.filas_co} de ${x.filas}`), h('td', { class: 'num' }, pct1(x.pct_filas)),
        h('td', { class: 'num' }, variacion(x.var_filas)),
        h('td', { class: 'num' }, x.guias ? `${x.guias_co} de ${x.guias}` : (x.guias_co ?? '—')))))) : null);
}

// ------------------------------------------------------------------ compras en Miami (bloque B3)
function bloqueMiami(c) {
  const puedeComprar = () => !!S.me.puede_comprar;
  const activaCaso = c.compra_miami;
  const sugerido = activaCaso ? (activaCaso.proveedor || 'Miami')
    : (c.propuesta === 'CEVA Colombia' || (c.ceva && c.propuesta !== 'Miami' && c.option_jenny !== 'Miami') ? 'CEVA Colombia' : 'Miami');
  const caja = h('div', { class: 'bloque' }, h('h3', {}, activaCaso ? `Compra (${sugerido})` : 'Compra de la pieza (Miami o CEVA Colombia)'));
  const recargar = async (msg) => { aviso(msg); await cargarCasos(); pintarTabla(); abrirDetalle(c.key_notif); };
  intentar(async () => {
    const r = await api('GET', `/api/cases/${encodeURIComponent(c.key_notif)}/miami`);
    const activa = r.compras.find((x) => x.estado === 'Comprada');
    const editable = puedeComprar();
    if (activa) {
      caja.append(h('dl', { class: 'datos' },
        dato('Proveedor', activa.proveedor || 'Miami'),
        dato('Comprada', `${fechaLarga(activa.fecha_compra)} (registró ${activa.username || '—'})`),
        dato('Parte y cantidad', `${activa.part} × ${activa.cantidad}`),
        dato('PO o referencia', activa.po || '—'),
        dato('Llegada esperada', fechaLarga(activa.eta)),
        activa.notas ? dato('Notas', activa.notas) : null));
      if (editable) {
        const fRec = h('input', { type: 'date', class: 'solo', value: hoyISO() });
        const eta = h('input', { type: 'date', class: 'solo', value: activa.eta || '' });
        const motivo = h('input', { class: 'solo', placeholder: 'Motivo (ej. llegó por el KGB)', maxlength: 300, size: 28 });
        const nombreProv = activa.proveedor || 'Miami';
        caja.append(
          h('div', { class: 'acciones' }, fRec, h('button', { class: 'btn', type: 'button', onclick: intentar(async () => {
            await api('PATCH', `/api/miami/${activa.id}`, { accion: 'recibida', fecha: fRec.value });
            await recargar(`Compra (${nombreProv}) recibida. Se registró la recepción del caso.`);
          }) }, 'Marcar recibida')),
          h('div', { class: 'acciones' }, eta, h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
            await api('PATCH', `/api/miami/${activa.id}`, { accion: 'editar', eta: eta.value });
            await recargar('Llegada esperada actualizada.');
          }) }, 'Cambiar llegada')),
          h('div', { class: 'acciones' }, motivo, h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
            if (!motivo.value.trim()) { aviso('Indique el motivo de la cancelación.', true); return; }
            await api('PATCH', `/api/miami/${activa.id}`, { accion: 'cancelada', motivo: motivo.value });
            await recargar('Compra cancelada.');
          }) }, 'Cancelar compra')));
      }
    } else if (editable) {
      const parteCeva = c.ceva && c.ceva.via === 'sustituto' ? c.ceva.parte : (c.assembly || '');
      const g = {
        proveedor: h('select', {}, ['Miami', 'CEVA Colombia'].map((p) => h('option', { value: p, selected: p === sugerido }, p))),
        fecha_compra: h('input', { type: 'date', value: hoyISO() }), cantidad: h('input', { type: 'number', min: 1, max: 999, value: 1 }),
        part: h('input', { value: sugerido === 'CEVA Colombia' ? parteCeva : (c.assembly || ''), maxlength: 40 }), po: h('input', { maxlength: 60 }),
        eta: h('input', { type: 'date' }), notas: h('input', { maxlength: 500 }),
      };
      g.proveedor.addEventListener('change', () => { g.part.value = g.proveedor.value === 'CEVA Colombia' ? parteCeva : (c.assembly || ''); });
      caja.append(h('p', { class: 'nota' },
        c.ceva ? `CEVA Colombia tiene ${c.ceva.parte}${c.ceva.via === 'sustituto' ? ' (sustituto oficial)' : ''} para vendernos: ${c.ceva.qty} unid. Comprarla no requiere aprobación de Apple. `
          : (c.option_jenny === 'Miami' ? 'La ACM indicó Miami y no hay compra registrada. ' : 'Sin compra registrada. '),
        `Si deja la llegada vacía: Miami, la compra + ${r.lead_dias} días; CEVA Colombia, la compra + ${r.lead_ceva} días hábiles.`),
      h('div', { class: 'form' },
        h('label', { class: 'campo' }, 'Proveedor', g.proveedor),
        h('label', { class: 'campo' }, 'Fecha de compra', g.fecha_compra), h('label', { class: 'campo' }, 'Cantidad', g.cantidad),
        h('label', { class: 'campo' }, 'Parte comprada', g.part), h('label', { class: 'campo' }, 'PO o referencia', g.po),
        h('label', { class: 'campo' }, 'Llegada esperada (opcional)', g.eta), h('label', { class: 'campo' }, 'Notas', g.notas)),
      h('div', { class: 'acciones' }, h('button', { class: 'btn', type: 'button', onclick: intentar(async () => {
        const body = { proveedor: g.proveedor.value, fecha_compra: g.fecha_compra.value, cantidad: Number(g.cantidad.value) || 1, part: g.part.value,
          po: g.po.value, eta: g.eta.value || null, notas: g.notas.value };
        const res = await api('POST', `/api/cases/${encodeURIComponent(c.key_notif)}/miami`, body);
        await recargar(`Compra a ${res.proveedor} registrada. Llegada esperada: ${fechaLarga(res.eta)}.`);
      }) }, 'Registrar compra')));
    } else {
      caja.append(h('p', { class: 'nota' }, 'Sin compra registrada.'));
    }
    const cerradas = r.compras.filter((x) => x.estado !== 'Comprada');
    if (cerradas.length) {
      caja.append(h('p', { class: 'nota' }, 'Anteriores: ', cerradas.map((x) => `${x.proveedor || 'Miami'}: ${x.estado.toLowerCase()} el ${fechaLarga(x.fecha_estado)}${x.motivo ? ` (${x.motivo})` : ''}, comprada el ${fechaLarga(x.fecha_compra)}${x.po ? `, PO ${x.po}` : ''}`).join(' · ')));
    }
  })();
  return caja;
}

async function panelMiami() {
  const r = await api('GET', `/api/miami?todas=${S.mTodas ? 1 : 0}`);
  const res = r.resumen;
  const cifra = (valor, label, cls) => h('div', { class: `cifra${cls ? ` ${cls}` : ''}` }, h('b', {}, valor), h('span', {}, label));
  const todas = h('input', { type: 'checkbox', checked: !!S.mTodas, onchange: intentar(async (ev) => { S.mTodas = ev.target.checked; await pintarPartes(); }) });
  return h('div', { class: 'panel' }, h('h2', {}, 'Compras (Miami y CEVA Colombia)'),
    h('p', {}, `Se registran en el detalle de cada caso. Si no se indica la llegada: Miami, la compra + ${r.lead_dias} días; CEVA Colombia, la compra + ${r.lead_ceva} días hábiles (Administración). `,
      '"Apple lo trae antes" sale cuando lo que viene en el KGB o en Open Orders alcanza a despacharse dentro del límite (ETA + tolerancia), o llega antes que Miami. ',
      `CEVA Colombia vende lo que tiene en su ONHAND${r.ceva_fecha ? ` (archivo del ${fechaLarga(r.ceva_fecha)})` : ' (sin cargar)'} y no requiere aprobación de Apple.`),
    h('div', { class: 'tira' },
      cifra(res.activas, 'compras activas'),
      cifra(res.evaluar, 'para evaluar cancelar: Apple lo trae antes', res.evaluar ? 'alerta-cifra' : ''),
      cifra(res.atrasadas, 'atrasadas: pasó la llegada esperada', res.atrasadas ? 'alerta-cifra' : ''),
      cifra(res.miami_sin_compra, 'casos Miami sin compra registrada'),
      cifra(res.ceva_disponibles, 'casos que CEVA Colombia puede surtir', res.ceva_disponibles ? 'alerta-cifra' : ''),
      cifra(res.ceva_sin_compra, 'casos CEVA sin compra registrada')),
    h('label', { class: 'check' }, todas, 'Incluir recibidas y canceladas'),
    r.compras.length ? h('table', { class: 'mini' },
      h('thead', {}, h('tr', {}, ['Caso', 'Proveedor', 'Tienda', 'Parte', 'Cant.', 'Comprada', 'PO', 'Llegada esperada', 'Límite', 'Estado', 'Alerta'].map((t) => h('th', {}, t)))),
      h('tbody', {}, r.compras.map((x) => h('tr', {},
        h('td', {}, h('button', { class: 'btn sec', type: 'button', title: 'Abrir el caso', onclick: () => { S.f.q = x.key_notif; S.sel = x.key_notif; mostrar('casos'); } }, x.key_notif)),
        h('td', {}, x.proveedor || 'Miami'), h('td', {}, x.tienda || '—'), h('td', {}, x.part), h('td', { class: 'num' }, x.cantidad),
        h('td', { class: 'fecha' }, fecha(x.fecha_compra)), h('td', {}, x.po || '—'), h('td', { class: 'fecha' }, fecha(x.eta)),
        h('td', { class: 'fecha' }, fecha(x.limite_fr)), h('td', {}, x.estado, x.caso_abierto ? null : h('span', { class: 'sub' }, 'El caso ya salió del reporte'),
          x.motivo ? h('span', { class: 'sub' }, x.motivo) : null),
        h('td', {}, x.alertas.map((a) => h('div', { class: `alerta ${a.level}` }, a.text)))))))
      : h('p', { class: 'nota' }, 'Todavía no hay compras registradas.'));
}

// ------------------------------------------------------------------ avisos (campana)
const esInterno = () => !!S.me;

function montarCampana() {
  if (!esInterno() || $('#campana')) return;
  const cuenta = h('span', { class: 'cuenta-avisos', hidden: true });
  const panel = h('div', { class: 'avisos-panel', id: 'avisos-panel', hidden: true });
  const boton = h('button', { id: 'campana', type: 'button', title: 'Avisos: lo que sigue en sus casos y solicitudes de cambio de fecha', 'aria-haspopup': 'true',
    onclick: intentar(async () => { panel.hidden = !panel.hidden; if (!panel.hidden) await pintarAvisos(); }) }, 'Avisos ', cuenta);
  $('#quien').before(h('div', { class: 'campana' }, boton, panel));
  document.addEventListener('click', (ev) => { if (!ev.target.closest('.campana')) panel.hidden = true; });
  refrescarAvisos();
  setInterval(() => refrescarAvisos(), 60000);
}

async function refrescarAvisos() {
  if (!esInterno()) return null;
  let a;
  try { a = await api('GET', '/api/avisos'); } catch (e) { return null; }
  const c = document.querySelector('.cuenta-avisos');
  if (c) { c.textContent = a.total; c.hidden = !a.total; }
  insigniaMiami(a.a_miami);
  return a;
}

async function pintarAvisos() {
  const a = await refrescarAvisos();
  const panel = $('#avisos-panel');
  if (!a || !panel) return;
  const cab = S.me.puede_aprobar ? [h('div', { class: 'avisos-cab' }, h('b', {}, `Solicitudes de cambio de fecha (${a.solicitudes.length})`),
    a.solicitudes.length ? h('button', { class: 'btn sec', type: 'button', onclick: () => { $('#avisos-panel').hidden = true; mostrar('solicitudes'); } }, 'Revisar y resolver') : null),
  a.solicitudes.map((s) => h('div', { class: 'aviso-item' }, h('small', {}, `${s.solicitado_por} · ${s.key_notif}`),
    h('p', {}, `${s.campo === 'fecha_despacho' ? 'Despacho' : 'Recepción'}: ${fechaLarga(s.valor_actual)} → ${s.valor_nuevo ? fechaLarga(s.valor_nuevo) : 'borrar'}. ${s.motivo}`)))] : null;
  // Guías con EDD cuyo estado en el KGB no es oportuno: se reportan a Ingram o a CEVA según quién las lleva
  const guias = a.guias_reportar || [];
  const porReportar = guias.length ? [h('div', { class: 'avisos-cab' }, h('b', {}, `Guías por reportar (${guias.length})`),
    h('button', { class: 'btn sec', type: 'button', onclick: () => { $('#avisos-panel').hidden = true; S.f.alerta = 'code:GUIA_POR_REPORTAR'; mostrar('casos'); } }, 'Ver los casos'),
    h('button', { class: 'btn sec', type: 'button', onclick: () => { $('#avisos-panel').hidden = true; S.guiaReportar = true; mostrar('guias'); } }, 'Ver en Guías')),
  guias.map((g) => h('div', { class: 'aviso-item' }, h('small', {}, `${g.guia} · para ${g.destino}`),
    h('p', {}, `${g.motivo} · EDD ${fechaLarga(g.edd)} · ${g.casos} ${g.casos === 1 ? 'caso' : 'casos'} (${g.partes.join(', ')})`)))] : null;
  // Lo que le toca hacer en cada caso que empezó
  const irA = (key) => intentar(async () => {
    panel.hidden = true; S.sel = key; mostrar('casos');
  });
  const sigue = (a.seguimiento || []).length ? [h('div', { class: 'avisos-cab' }, h('b', {}, `Mis casos: qué sigue (${a.seguimiento.length})`)),
    a.seguimiento.slice(0, 60).map((n) => h('button', { type: 'button', class: `aviso-item aviso-caso${n.vencido ? ' vencido' : ''}`, onclick: irA(n.key) },
      h('small', {}, `${n.notificacion} · ${n.tienda || ''}${n.sin_responsable ? ' · sin responsable' : ''}`),
      h('p', {}, h('b', {}, `${n.titulo}. `), n.texto))),
    a.seguimiento.length > 60 ? h('p', { class: 'nota' }, `Y ${a.seguimiento.length - 60} más.`) : null] : null;
  vaciar(panel).append(h('div', {}, sigue, porReportar, cab,
    a.mis_solicitudes.length ? [h('div', { class: 'avisos-cab' }, h('b', {}, 'Mis solicitudes resueltas (7 días)')),
      a.mis_solicitudes.map((s) => h('div', { class: 'aviso-item' }, h('small', {}, `${s.key_notif} · ${s.estado} por ${s.resuelto_por}`),
        h('p', {}, `${s.campo === 'fecha_despacho' ? 'Despacho' : 'Recepción'} → ${s.valor_nuevo ? fechaLarga(s.valor_nuevo) : 'borrar'}${s.respuesta ? `. ${s.respuesta}` : ''}`)))] : null,
    !a.total && !a.mis_solicitudes.length ? h('p', { class: 'nota' }, 'No hay avisos.') : null));
  // Validación diaria: no debe haber tiendas con casos abiertos en un soldto vigilado (PowerMac)
  if ((a.soldto || []).length) {
    panel.append(h('div', { class: 'avisos-cab' }, h('b', {}, `Soldto que no debe tener casos (${a.soldto.length})`),
      h('button', { class: 'btn sec', type: 'button', onclick: () => { $('#avisos-panel').hidden = true; mostrar('contactos'); } }, 'Revisar en Contactos')),
    a.soldto.map((t) => h('div', { class: 'aviso-item' }, h('small', {}, `${t.soldto_nombre} · ${t.fuente}`),
      h('p', {}, `${t.nombre || t.ship_to} (ship-to ${t.ship_to}): ${t.abiertos} ${t.abiertos === 1 ? 'caso abierto' : 'casos abiertos'}. Asigne la tienda a su soldto o corrija el nombre.`))));
  }
}

// ------------------------------------------------------------------ selección múltiple
// Daily Backlog en la plantilla de Apple: solo los casos seleccionados (keys) o, sin keys, todo el backlog.
async function descargarBacklogExcel(keys) {
  const resp = await api('POST', '/api/backlog-excel', keys ? { keys } : {}, true);
  const nombre = (resp.headers.get('content-disposition') || '').match(/filename="([^"]+)"/)?.[1] || 'Backlog_Ingram.xlsx';
  descargar(await resp.blob(), nombre);
  aviso(keys ? `Descargados ${keys.length} casos seleccionados.` : 'Descargado todo el backlog.');
}

function casillaCaso(c) {
  return h('td', { class: 'sel', onclick: (ev) => ev.stopPropagation() }, h('input', {
    type: 'checkbox', checked: S.selec.has(c.key_notif), 'aria-label': `Seleccionar ${c.key_notif}`,
    onchange: (ev) => { ev.target.checked ? S.selec.add(c.key_notif) : S.selec.delete(c.key_notif); pintarLote(); },
  }));
}

function casillaTodos(lista) {
  const todos = lista.length && lista.every((c) => S.selec.has(c.key_notif));
  return h('th', { class: 'sel' }, h('input', {
    type: 'checkbox', checked: todos, title: 'Seleccionar todo lo filtrado', 'aria-label': 'Seleccionar todo lo filtrado',
    onchange: (ev) => { lista.forEach((c) => (ev.target.checked ? S.selec.add(c.key_notif) : S.selec.delete(c.key_notif))); pintarTabla(); },
  }));
}

function pintarLote() {
  const caja = $('#lote');
  if (!caja) return;
  vaciar(caja);
  const visibles = new Set(S.casos.map((c) => c.key_notif));
  for (const k of [...S.selec]) if (!visibles.has(k)) S.selec.delete(k);
  if (!S.selec.size) { caja.hidden = true; return; }
  caja.hidden = false;
  const campo = (label, el) => h('label', { class: 'campo' }, label, el);
  const f = {
    estado: h('select', {}, h('option', { value: '' }, '— Sin cambio —'), S.me.estados.filter((e) => e !== 'Nueva solución').map((e) => h('option', { value: e }, e))),
    fecha_recepcion: h('input', { type: 'date' }), fecha_despacho: h('input', { type: 'date' }),
    eta_causa: h('select', {}, h('option', { value: '' }, '— Sin cambio —'), S.me.causas_eta.map((x) => h('option', { value: x }, x))),
    eta_detalle: h('input', { maxlength: 500, placeholder: 'Sin cambio' }),
    novedad_despacho: h('input', { maxlength: 500, placeholder: 'Sin cambio' }),
    propuesta: h('select', {}, h('option', { value: '__' }, '— Sin cambio —'),
      h('optgroup', { label: 'Según el letrero de cada caso' }, h('option', { value: '__sustituto__' }, 'Usar el sustituto de cada caso'),
        h('option', { value: '__color__' }, 'WUR con el color libre de cada caso'), h('option', { value: '__ceva__' }, 'Comprar por CEVA Colombia')),
      S.me.propuestas.map((p) => h('option', { value: p }, p || 'Quitar propuesta'))),
    aprobacion_kam: h('select', {}, h('option', { value: '' }, '— Sin cambio —'), S.me.aprobacion.map((p) => h('option', { value: p }, p))),
  };
  if (S.me.puede_motivo !== false) {
    f.motivo = h('select', {}, h('option', { value: '' }, '— Sin cambio —'), h('option', { value: '__sugerido__' }, 'Usar el sugerido de cada caso'),
      S.me.motivos.map((m) => h('option', { value: m }, m)));
  }
  const coment = h('textarea', { maxlength: 2000, placeholder: 'Comentario para todos los casos (opcional)' });
  const vis = h('select', { class: 'solo' }, h('option', { value: 'interno' }, 'Interno'), h('option', { value: 'compartido' }, 'Compartido con Apple'));
  const res = h('div', { class: 'lote-res' });
  const cuerpo = () => {
    const cambios = {};
    for (const [k, el] of Object.entries(f)) {
      if (k === 'propuesta') { if (el.value !== '__') cambios[k] = el.value; } else if (el.value) cambios[k] = el.value;
    }
    return { keys: [...S.selec], cambios, comentario: coment.value, visibilidad: vis.value };
  };
  const previa = intentar(async () => {
    const b = cuerpo();
    const r = await api('POST', '/api/lote/vista-previa', b);
    vaciar(res).append(h('div', {},
      h('p', {}, h('b', {}, r.con_cambios), ` de ${r.casos} casos cambian`, r.sin_cambios ? `, ${r.sin_cambios} ya tenían esos valores` : '',
        r.comentario ? `; el comentario se agrega a los ${r.casos}` : '', '.'),
      r.omitidos.length ? h('div', { class: 'alerta ambar' }, `No se aplica en ${r.omitidos.length}: `, r.omitidos.slice(0, 8).map((o) => `${o.key} (${o.motivo})`).join('; '), r.omitidos.length > 8 ? '…' : '') : null,
      r.detalle.filter((p) => Object.keys(p.diff).length).length ? h('table', { class: 'mini' },
        h('thead', {}, h('tr', {}, ['Caso', 'Tienda', 'Cambios'].map((t) => h('th', {}, t)))),
        h('tbody', {}, r.detalle.filter((p) => Object.keys(p.diff).length).slice(0, 15).map((p) => h('tr', {}, h('td', {}, p.key), h('td', {}, p.tienda),
          h('td', {}, Object.entries(p.diff).map(([k, v]) => `${CAMPOS[k] || k}: ${v.antes ?? '—'} → ${v.ahora ?? '—'}`).join('; ')))))) : null,
      h('div', { class: 'acciones' }, h('button', { class: 'btn', type: 'button', onclick: intentar(async () => {
        const x = await api('POST', '/api/lote', cuerpo());
        aviso(`Tanda #${x.id}: ${x.con_cambios} casos cambiados${x.comentarios ? `, ${x.comentarios} comentarios` : ''}. Se puede deshacer hoy.`);
        S.selec.clear(); await cargarCasos(); pintarTabla();
      }) }, `Aplicar a ${r.casos} casos`))));
  });
  const salida = h('input', { type: 'date', class: 'solo', value: S.hoy, max: S.hoy, 'aria-label': 'Fecha real de salida' });
  const cierre = !S.me.puede_finalizar ? null : h('div', { class: 'acciones' }, h('span', { class: 'nota' }, 'Fecha real de salida'), salida,
    h('button', { class: 'btn', type: 'button', onclick: intentar(async () => {
      if (!confirm(`¿Finalizar ${S.selec.size} casos? Solo los que ya salieron. Se puede deshacer hoy.`)) return;
      const r = await api('POST', '/api/finalizar', { keys: [...S.selec], fecha: salida.value });
      aviso(`${r.finalizados} casos finalizados${r.omitidos.length ? `, ${r.omitidos.length} omitidos` : ''}.`);
      S.selec.clear(); await cargarCasos(); pintarTabla();
    }) }, 'Finalizar casos'));
  caja.append(h('div', { class: 'lote-cab' }, h('b', {}, `${S.selec.size} casos seleccionados`),
    h('button', { class: 'btn sec', type: 'button', onclick: () => { S.selec.clear(); pintarTabla(); } }, 'Quitar selección'),
    h('button', { class: 'btn', type: 'button', title: 'Solo los casos seleccionados, en la plantilla de Apple',
      onclick: intentar(() => descargarBacklogExcel([...S.selec])) }, `Descargar selección (${S.selec.size})`),
    h('span', { class: 'separa' }), h('button', { class: 'btn sec', type: 'button', onclick: intentar(pintarTandas) }, 'Tandas de hoy')),
  h('p', { class: 'nota' }, 'Solo se aplica lo que llene. Las fechas de recepción y despacho que ya estén registradas no se cambian aquí (requieren solicitud).'),
  h('div', { class: 'form lote-form' }, campo('Estado', f.estado), campo('Fecha de recepción', f.fecha_recepcion),
    campo('Fecha de despacho (ETA Ingram)', f.fecha_despacho), campo('Por qué cambió la ETA', f.eta_causa), campo('Detalle del cambio de ETA', f.eta_detalle), campo('Novedad en despacho', f.novedad_despacho), campo('Cambio de solución', f.propuesta),
    campo('Aprobación ACM', f.aprobacion_kam), f.motivo ? campo('Motivo del backlog', f.motivo) : null),
  cierre,
  coment, h('div', { class: 'acciones' }, vis, h('button', { class: 'btn', type: 'button', onclick: previa }, 'Vista previa')), res,
  h('div', { id: 'tandas' }));
}

async function pintarTandas() {
  const el = $('#tandas'); if (!el) return;
  const t = await api('GET', '/api/lotes');
  vaciar(el).append(t.length ? h('table', { class: 'mini' },
    h('thead', {}, h('tr', {}, ['Tanda', 'Hora', 'Usuario', 'Cambios', 'Casos', ''].map((x) => h('th', {}, x)))),
    h('tbody', {}, t.map((l) => h('tr', {}, h('td', {}, `#${l.id}`), h('td', {}, l.at.slice(11, 16)), h('td', {}, l.username),
      h('td', {}, Object.entries(l.cambios).filter(([, v]) => v !== null && v !== undefined).map(([k, v]) => `${CAMPOS[k] || k}: ${v || '—'}`).join('; ')),
      h('td', { class: 'num' }, l.casos),
      h('td', {}, l.deshecho_at ? `Deshecha por ${l.deshecho_por}` : h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
        const r = await api('POST', `/api/lote/${l.id}/deshacer`);
        aviso(`Tanda #${l.id} deshecha en ${r.casos} casos${r.campos_saltados ? ` (${r.campos_saltados} campos ya habían cambiado y se dejaron)` : ''}. Los comentarios quedan en la bitácora.`);
        await cargarCasos(); pintarTabla(); pintarTandas();
      }) }, 'Deshacer')))))) : h('p', { class: 'nota' }, 'Hoy no hay tandas.'));
}

// ------------------------------------------------------------------ solicitudes de cambio de fecha (detalle y administración)
function bloqueSolicitud(c, det, key) {
  if (!puedeEditar()) return null;
  const pendientes = det.solicitudes.filter((s) => s.estado === 'Pendiente');
  const campoSel = h('select', { class: 'solo' },
    c.fecha_despacho ? h('option', { value: 'fecha_despacho' }, 'Fecha de despacho') : null,
    c.fecha_recepcion ? h('option', { value: 'fecha_recepcion' }, 'Fecha de recepción') : null);
  const nueva = h('input', { type: 'date', class: 'solo' });
  const motivo = h('textarea', { maxlength: 500, placeholder: 'Motivo del cambio (obligatorio)' });
  const causa = h('select', { class: 'solo' }, h('option', { value: '' }, 'Elija la causa'), S.me.causas_eta.map((x) => h('option', { value: x }, x)));
  const form = h('div', { class: 'solicitud-form', hidden: true },
    h('div', { class: 'barra' }, h('label', { class: 'campo' }, 'Fecha', campoSel), h('label', { class: 'campo' }, 'Nueva fecha (vacía = borrar)', nueva), h('label', { class: 'campo' }, 'Por qué cambia la ETA', causa)), motivo,
    h('div', { class: 'acciones' }, h('button', { class: 'btn', type: 'button', onclick: intentar(async () => {
      await api('POST', `/api/cases/${encodeURIComponent(key)}/solicitudes`, { campo: campoSel.value, valor_nuevo: nueva.value || null, motivo: motivo.value, causa: causa.value || null });
      aviso('Solicitud enviada al administrador.'); refrescarAvisos(); abrirDetalle(key);
    }) }, 'Enviar solicitud')));
  const protegidas = !S.me.puede_aprobar && (c.fecha_despacho || c.fecha_recepcion);
  return h('div', { class: 'solicitudes' },
    protegidas ? h('p', { class: 'nota' }, 'Las fechas de recepción y despacho se registran una sola vez. Para cambiarlas: ',
      h('button', { class: 'btn sec', type: 'button', onclick: () => { form.hidden = !form.hidden; } }, 'Solicitar cambio')) : null,
    protegidas ? form : null,
    det.solicitudes.map((s) => h('div', { class: `alerta ${s.estado === 'Pendiente' ? 'ambar' : s.estado === 'Aprobada' ? 'info' : 'rojo'}` },
      `Solicitud ${s.estado.toLowerCase()} (${s.solicitado_por}, ${s.solicitado_at.slice(0, 10)}): ${s.campo === 'fecha_despacho' ? 'despacho' : 'recepción'} ${fechaLarga(s.valor_actual)} → ${s.valor_nuevo ? fechaLarga(s.valor_nuevo) : 'borrar'}. ${s.motivo}`,
      s.respuesta ? ` Respuesta: ${s.respuesta}` : '')),
    pendientes.length ? null : null);
}

async function pintarSolicitudes() {
  const v = vaciar($('#v-solicitudes'));
  if (!S.me.puede_aprobar) return;
  v.append(h('div', { class: 'acciones' }, h('button', { class: 'btn sec', type: 'button', onclick: () => mostrar('casos') }, '← Volver a los casos')));
  v.append(await panelSolicitudes());
}

async function panelSolicitudes() {
  const lista = await api('GET', '/api/solicitudes');
  const caja = h('div', { class: 'panel' }, h('h2', {}, 'Solicitudes de cambio de fecha'),
    h('p', {}, 'Quien gestiona casos registra la fecha de recepción y la de despacho una sola vez. Para cambiarlas envía una solicitud con el motivo; aquí un supervisor o administrador la aprueba (se aplica y queda en el historial del caso) o se rechaza con una respuesta.'));
  const pend = lista.filter((s) => s.estado === 'Pendiente');
  const otras = lista.filter((s) => s.estado !== 'Pendiente').slice(0, 30);
  caja.append(pend.length ? h('table', { class: 'mini' },
    h('thead', {}, h('tr', {}, ['Caso', 'Tienda', 'Fecha', 'Actual', 'Nueva', 'Motivo', 'Pidió', 'Respuesta', ''].map((t) => h('th', {}, t)))),
    h('tbody', {}, pend.map((s) => {
      const resp = h('input', { class: 'solo', maxlength: 500, placeholder: 'Obligatoria si rechaza' });
      const resolver = (aprobar) => intentar(async () => {
        await api('POST', `/api/solicitudes/${s.id}/resolver`, { aprobar, respuesta: resp.value });
        aviso(aprobar ? 'Solicitud aprobada y aplicada.' : 'Solicitud rechazada.'); refrescarAvisos(); await cargarCasos(); pintarSolicitudes();
      });
      return h('tr', {}, h('td', {}, s.key_notif), h('td', {}, s.list_name || '—'), h('td', {}, s.campo === 'fecha_despacho' ? 'Despacho' : 'Recepción'),
        h('td', { class: 'fecha' }, fecha(s.valor_actual)), h('td', { class: 'fecha' }, s.valor_nuevo ? fecha(s.valor_nuevo) : 'Borrar'),
        h('td', {}, s.motivo), h('td', {}, `${s.solicitado_por}, ${s.solicitado_at.slice(0, 10)}`), h('td', {}, resp),
        h('td', {}, h('div', { class: 'acciones' }, h('button', { class: 'btn', type: 'button', onclick: resolver(true) }, 'Aprobar'),
          h('button', { class: 'btn sec', type: 'button', onclick: resolver(false) }, 'Rechazar'))));
    }))) : h('p', { class: 'nota' }, 'No hay solicitudes pendientes.'));
  if (otras.length) {
    caja.append(h('h2', { class: 'separado' }, 'Resueltas (30 días)'), h('table', { class: 'mini' },
      h('thead', {}, h('tr', {}, ['Caso', 'Fecha', 'Cambio', 'Motivo', 'Pidió', 'Resultado'].map((t) => h('th', {}, t)))),
      h('tbody', {}, otras.map((s) => h('tr', {}, h('td', {}, s.key_notif), h('td', {}, s.campo === 'fecha_despacho' ? 'Despacho' : 'Recepción'),
        h('td', {}, `${fecha(s.valor_actual)} → ${s.valor_nuevo ? fecha(s.valor_nuevo) : 'borrar'}`), h('td', {}, s.motivo), h('td', {}, s.solicitado_por),
        h('td', {}, `${s.estado} por ${s.resuelto_por}${s.respuesta ? `: ${s.respuesta}` : ''}`))))));
  }
  return caja;
}

// ------------------------------------------------------------------ inventario propio y correos de tiendas
async function panelInventario() {
  const r = await api('GET', '/api/inventario/resumen');
  const caja = h('div', { class: 'panel' }, h('h2', {}, 'Inventario propio'));
  if (!r.fecha) {
    caja.append(h('p', {}, 'Todavía no se ha cargado un archivo de inventario. Cárguelo en Cargas → Inventario propio (hay plantilla). Con él, el tablero reparte las unidades entre los casos por prioridad y avisa qué se puede despachar ya y qué casos OH no tienen inventario.'));
    return caja;
  }
  const cifra = (valor, label, cls) => h('div', { class: `cifra${cls ? ` ${cls}` : ''}` }, h('b', {}, valor), h('span', {}, label));
  const abrir = (k) => h('button', { class: 'btn sec', type: 'button', title: 'Abrir el caso', onclick: () => { S.f.q = k; S.sel = k; mostrar('casos'); } }, k);
  caja.append(...[h('p', {}, `Archivo del ${fecha(r.fecha)}: ${unid(r.unidades)} unidades de ${r.partes} partes. Las unidades se reparten por prioridad (OH, Super ASP y luego la ETA más cercana; si se acaba la parte, se usa el sustituto oficial). "Con inventario desde" cuenta las cargas seguidas en que la parte tuvo unidades.`),
    h('div', { class: 'tira' },
      cifra(r.casos.length, 'casos que se pueden despachar con inventario propio', r.casos.length ? 'alerta-cifra' : ''),
      cifra(r.oh_sin_inventario.length, 'casos OH (según la ACM) sin unidades en el inventario', r.oh_sin_inventario.length ? 'alerta-cifra' : '')),
    r.casos.length ? h('div', { class: 'marco' }, h('table', { class: 'mini' },
      h('thead', {}, h('tr', {}, ['Caso', 'Tienda', 'Parte', 'Solución', 'ETA Apple', 'Límite', 'Con inventario desde', 'Días hábiles'].map((t) => h('th', {}, t)))),
      h('tbody', {}, r.casos.slice(0, 300).map((x) => h('tr', {}, h('td', {}, abrir(x.key_notif)), h('td', {}, x.tienda),
        h('td', {}, x.parte, x.via === 'sustituto' ? h('span', { class: 'sub' }, 'con el sustituto') : null), h('td', {}, x.opcion),
        h('td', { class: 'fecha' }, fecha(x.eta)), h('td', { class: 'fecha' }, fecha(x.limite)), h('td', { class: 'fecha' }, fecha(x.desde)),
        h('td', { class: `num${x.dias ? ' dias-neg' : ''}` }, x.dias ?? '—')))))) : null,
    r.oh_sin_inventario.length ? [h('h2', { class: 'separado' }, 'OH sin inventario'), h('table', { class: 'mini' },
      h('thead', {}, h('tr', {}, ['Caso', 'Tienda', 'Parte', 'ETA Apple'].map((t) => h('th', {}, t)))),
      h('tbody', {}, r.oh_sin_inventario.map((x) => h('tr', {}, h('td', {}, abrir(x.key_notif)), h('td', {}, x.tienda), h('td', {}, x.parte),
        h('td', { class: 'fecha' }, fecha(x.eta))))))] : null].flat().filter(Boolean));
  return caja;
}

async function panelAliasTiendas() {
  const r = await api('GET', '/api/tiendas-alias');
  const caja = h('div', { class: 'panel' });
  const repintar = async (msg) => { if (msg) aviso(msg); caja.replaceWith(await panelAliasTiendas()); };
  caja.append(h('h2', {}, 'Correos de las tiendas'),
    h('p', {}, 'El backlog trae los ship-to de CEVA y el archivo de tiendas los de Ingram, por eso no cruzan por código. Las tiendas con el mismo nombre se asocian solas (aunque cambie el orden de las palabras); las demás se asocian aquí revisando la sugerencia. Con la asociación, el correo diario va al Service manager con copia al Coordinador.'),
    h('div', { class: 'acciones' }, h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
      const x = await api('POST', '/api/tiendas-alias/auto'); await repintar(`${x.asociadas} tiendas asociadas por nombre idéntico.`);
    }) }, 'Asociar las de nombre idéntico')));
  if (r.pendientes.length) {
    caja.append(h('h2', { class: 'separado' }, `Sin correo (${r.pendientes.length})`), h('table', { class: 'mini' },
      h('thead', {}, h('tr', {}, ['Tienda en el backlog', 'Ship-to', 'Abiertos', 'Tienda del archivo', 'Parecido', ''].map((t) => h('th', {}, t)))),
      h('tbody', {}, r.pendientes.map((p) => {
        const sel = h('select', { class: 'solo' }, h('option', { value: '' }, '— Elegir —'),
          r.archivo.map((a) => h('option', { value: a.ship_to, selected: p.sugerencia && p.sugerencia.ship_to === a.ship_to }, `${a.nombre} (${a.ship_to})`)));
        return h('tr', {}, h('td', {}, p.nombre), h('td', {}, p.ship_to), h('td', { class: 'num' }, p.abiertos || 0), h('td', {}, sel),
          h('td', { class: 'num' }, p.sugerencia ? `${Math.round(p.sugerencia.puntaje * 100)} %` : '—'),
          h('td', {}, h('button', { class: 'btn', type: 'button', onclick: intentar(async () => {
            if (!sel.value) { aviso('Elija la tienda del archivo.', true); return; }
            await api('POST', '/api/tiendas-alias', { ship_to: p.ship_to, ship_to_archivo: sel.value }); await repintar('Tienda asociada.');
          }) }, 'Asociar')));
      }))));
  }
  caja.append(h('h2', { class: 'separado' }, `Asociadas (${r.asociadas.length})`), r.asociadas.length ? h('table', { class: 'mini' },
    h('thead', {}, h('tr', {}, ['Tienda en el backlog', 'Tienda del archivo', 'Para', 'Copia', 'Cómo', ''].map((t) => h('th', {}, t)))),
    h('tbody', {}, r.asociadas.map((a) => h('tr', {}, h('td', {}, a.nombre), h('td', {}, a.nombre_archivo || a.ship_to_archivo), h('td', {}, a.email || '—'),
      h('td', {}, a.cc || '—'), h('td', {}, a.origen),
      h('td', {}, h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
        await api('DELETE', `/api/tiendas-alias/${encodeURIComponent(a.ship_to)}`); await repintar('Asociación quitada.');
      }) }, 'Quitar'))))))
    : h('p', { class: 'nota' }, 'Ninguna todavía.'));
  return caja;
}

// Soldto de cada tienda: el cliente de Ingram con su SAP ID. El correo y el reporte salen por soldto.
async function panelSoldto() {
  const r = await api('GET', '/api/soldto');
  const caja = h('div', { class: 'panel' });
  const repintar = async (msg) => { if (msg) aviso(msg); caja.replaceWith(await panelSoldto()); };
  const esAdmin = S.me.role === 'admin';
  const ORIGEN = { manual: 'Asignada a mano', nombre: 'Por el nombre', ambiguo: 'El nombre calza con varios', sin: 'Sin soldto' };
  caja.append(h('h2', {}, 'Soldto de las tiendas'),
    h('p', {}, 'El soldto es el cliente de Ingram (con su SAP ID de cuentas por cobrar) al que pertenece cada ship-to. El correo diario sale uno por soldto, con su nombre y SAP ID; el reporte de Apple (plantilla de Jenny) no se modifica. La tienda se asigna sola cuando su nombre trae las palabras clave de un solo soldto; si no, se asigna aquí. Nunca se adivina: una tienda sin soldto sale aparte.'),
    r.sin_soldto ? h('p', { class: 'nota' }, `${r.sin_soldto} tiendas sin soldto.`) : null,
    r.validacion.length ? h('p', { class: 'alerta rojo' }, `Validación diaria: ${r.validacion.length} tienda(s) en un soldto que no debe tener casos (${r.validacion.map((t) => `${t.nombre || t.ship_to} → ${t.soldto_nombre}`).join('; ')}).`) : null,
    h('table', { class: 'mini' },
      h('thead', {}, h('tr', {}, ['No.', 'Soldto', 'SAP ID (AR)', 'Palabras clave del nombre de la tienda', 'No debe tener casos', 'Tiendas', ''].map((t) => h('th', {}, t)))),
      h('tbody', {}, [...r.soldtos, { numero: '', nombre: '', sap_id: '', claves: '', sin_casos: false, tiendas: '' }].map((x) => {
        const f = { numero: h('input', { type: 'number', min: 1, value: x.numero, size: 4, disabled: !esAdmin || x.numero !== '' }),
          nombre: h('input', { value: x.nombre, maxlength: 200, size: 34, disabled: !esAdmin }),
          sap: h('input', { value: x.sap_id || '', maxlength: 60, size: 14, disabled: !esAdmin }),
          claves: h('input', { value: x.claves || '', maxlength: 300, size: 30, disabled: !esAdmin, placeholder: 'MAC CENTER|MACCENTER' }),
          vigilado: h('input', { type: 'checkbox', checked: !!x.sin_casos, disabled: !esAdmin, title: 'Si aparece una tienda con casos abiertos en este soldto, se avisa' }) };
        return h('tr', {}, h('td', {}, f.numero), h('td', {}, f.nombre), h('td', {}, f.sap), h('td', {}, f.claves), h('td', {}, f.vigilado),
          h('td', { class: 'num' }, x.tiendas), h('td', {}, esAdmin ? h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
            if (!f.numero.value) throw new Error('Escriba el número del soldto.');
            await api('PUT', `/api/soldto/${f.numero.value}`, { nombre: f.nombre.value, sap_id: f.sap.value, claves: f.claves.value, sin_casos: f.vigilado.checked });
            await repintar('Soldto guardado.');
          }) }, x.numero === '' ? 'Agregar' : 'Guardar') : null));
      }))),
    h('h2', { class: 'separado' }, `Tiendas del backlog (${r.tiendas.length})`),
    h('div', { class: 'marco' }, h('table', { class: 'mini' },
      h('thead', {}, h('tr', {}, ['Tienda', 'Ship-to', 'Abiertos', 'Soldto', 'Cómo salió', ''].map((t) => h('th', {}, t)))),
      h('tbody', {}, r.tiendas.map((t) => {
        const sel = h('select', { class: 'solo', onchange: intentar(async (ev) => {
          if (ev.target.value) { await api('POST', '/api/soldto/asignar', { ship_to: t.ship_to, soldto: Number(ev.target.value) }); await repintar('Soldto asignado.'); }
          else { await api('DELETE', `/api/soldto/asignar/${encodeURIComponent(t.ship_to)}`); await repintar('Asignación manual quitada.'); }
        }) }, h('option', { value: '' }, t.origen === 'manual' ? '— Volver a decidir por el nombre —' : '— Sin soldto —'),
        r.soldtos.map((s) => h('option', { value: s.numero, selected: s.numero === t.soldto }, `${s.nombre} (${s.sap_id || 's/ SAP'})`)));
        return h('tr', {}, h('td', {}, t.nombre || '—'), h('td', {}, t.ship_to), h('td', { class: 'num' }, t.abiertos), h('td', {}, sel),
          h('td', {}, t.soldto ? ORIGEN[t.origen] : h('span', { class: 'badge' }, ORIGEN[t.origen])), h('td', {}));
      })))));
  return caja;
}

// ------------------------------------------------------------------ cargas
async function pintarCargas() {
  const v = vaciar($('#v-cargas'));
  const tarjeta = (kind, titulo, texto, conFecha, plantilla) => {
    if (!S.me.cargas.includes(kind)) return null;          // cada rol carga solo sus archivos
    const archivo = h('input', { type: 'file', accept: '.xlsx,.xlsm,.csv' });
    const f = h('input', { type: 'date', class: 'solo' });
    const res = h('div', { hidden: true });
    const btn = h('button', {
      class: 'btn', type: 'button', onclick: async () => {
        if (!archivo.files.length) { aviso('Seleccione un archivo.', true); return; }
        const fd = new FormData(); fd.append('file', archivo.files[0]); if (conFecha && f.value) fd.append('fecha', f.value);
        btn.disabled = true; res.hidden = true;
        try {
          const r = await api('POST', `/api/upload/${kind}`, fd);
          const vigiladas = r.resultado.soldto_vigilados || [];
          res.className = vigiladas.length ? 'resultado error' : 'resultado';
          res.textContent = resumenCarga(kind, r.resultado) + (r.resultado.tiendas_asociadas ? ` ${r.resultado.tiendas_asociadas} tiendas del backlog quedaron con correo (mismo nombre en el archivo de tiendas).` : '')
            + (vigiladas.length ? ` ATENCIÓN: ${vigiladas.length} tienda(s) con casos abiertos en un soldto que no debe tener ninguno: ${vigiladas.map((t) => `${t.nombre || t.ship_to} (${t.soldto_nombre})`).join('; ')}.` : '');
          res.hidden = false;
          S.me = await api('GET', '/api/me'); pintarFuentes(); await cargarCasos(); pintarHistorial();
        } catch (e) { res.className = 'resultado error'; res.textContent = e.message; res.hidden = false; }
        btn.disabled = false; archivo.value = '';
      },
    }, 'Cargar');
    return h('div', { class: 'panel carga' }, h('h2', {}, titulo), h('p', {}, texto),
      h('div', { class: 'barra' }, h('label', { class: 'campo' }, 'Archivo', archivo),
        conFecha ? h('label', { class: 'campo' }, 'Fecha (si no está en el nombre)', f) : null, btn),
      plantilla ? h('a', { href: `/api/templates/${kind}`, class: 'nota' }, 'Descargar plantilla') : null, res);
  };
  if (!S.me.cargas.length) v.append(h('div', { class: 'panel' }, h('p', { class: 'nota' }, 'Su rol no carga archivos. Aquí puede consultar el historial.')));
  v.append(h('div', { class: 'rejilla' },
    tarjeta('backlog', 'Backlog diario', 'El archivo de la KAM (hojas Backlog y Allocated). Actualiza los casos que siguen, crea los nuevos y marca como despachados los que ya no aparecen. Nunca borra la gestión del equipo.', true),
    tarjeta('kgb', 'KGB diario', 'Tránsito de Apple. Se filtra al cliente configurado y reemplaza al KGB anterior. El cruce se hace por número de guía.', true),
    tarjeta('openorders', 'Open Orders diario', 'Reporte Colombia-Open Orders de Apple: lo pedido que todavía no sale. Reemplaza al anterior y guarda la foto del día. Cárguelo en orden de fecha.', true),
    tarjeta('ceva', 'ONHAND de CEVA Colombia', 'Lo que CEVA Colombia nos puede vender (archivo ONHANDCEVA: SKU y ONHAND-REAL, o Qty On Hand y Qty Allocated). No es inventario propio: el tablero avisa qué casos, o sus sustitutos oficiales, puede surtir CEVA. Reemplaza al anterior.', true),
    tarjeta('inventario', 'Inventario propio', 'Nuestro inventario en bodega (on hand). Acepta columnas como Parte o Material, y Cantidad, Libre utilización u On hand; la bodega es opcional. También el informe de SAP con número de material, si ya se cargaron el ZROS y el TSL. Reemplaza al anterior y guarda la foto del día.', true, true),
    tarjeta('zros', 'ZROS de SAP', 'Consolidado de órdenes de venta de SAP. Solo lo que tiene entrega aquí sale como Dispatched, y del inventario se descuenta lo que ya se entregó sin salida contable. Cárguelo antes que el inventario. Reemplaza al anterior.', true),
    tarjeta('seguimiento', 'Seguimiento de backlog', 'El Excel SEGUIMIENTO BACKLOG: proveedor de cada Finished Good, compras a CEVA, WUR y Upgrade. Reemplaza al anterior.', true),
    tarjeta('reporteapple', 'Último reporte a Apple', 'El Backlog_Ingram que se le envió a Apple, ya corregido. Es la base del siguiente: conserva el motivo, la solución y la ETA. Los casos abiertos toman ese motivo y esa ETA, que también es la que ven las tiendas.', true),
    tarjeta('precios', 'Precios', 'Archivo de precios en COP (tabla dinámica "Average of Precio" o columnas Precio de inventario e intercambio). Cada caso se valora a stocking.', false, true),
    tarjeta('preciosfg', 'Precios de Finished Good', 'Lista de precios de Apple (PriceList .xlsx: Part Number, Descripción, DAC Ex VAT y LoB). En cada caso sugiere los VPN del equipo del cliente para cotizar. Reemplaza a la anterior.', false),
    tarjeta('sustitutos', 'Sustitutos oficiales', 'Listado oficial de sustitutos de Apple (.xlsx). Toma R1 y R2 de cada parte; ignora las filas marcadas para borrar y las R0. Reemplaza al listado anterior.', false),
    tarjeta('tsl', 'TSL', 'TSL en limpio (.xlsx o .csv): columnas MPN y MARC-MABST. Con el inventario propio, sugiere el motivo del backlog. Reemplaza al anterior.', false),
    tarjeta('abcno', 'Clasificación ABCNO', 'Tabla ABCNO: columnas Part Number y ABCNO Class. La clase O sin TSL se sugiere como demanda de un obsoleto. Reemplaza a la anterior.', false),
    tarjeta('shipto', 'Tiendas', 'Archivo ASPs-Ingram-SHIPTO: shipto, nombre, ciudad, Service manager (para) y Coordinador (copia). No se guardan direcciones.', false, true)));
  const deshacer = !S.me.puede_aprobar ? null : h('div', { class: 'acciones' },
    h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
      const p = await api('GET', '/api/loads/backlog/deshacer');
      const pregunta = [`¿Deshacer la última carga de backlog?`, ``,
        `Archivo: ${p.archivo}`, `Fecha del archivo: ${fecha(p.fecha)}. Subido: ${p.cargado.replace('T', ' ')}`, ``,
        `Se quitan ${p.se_quitan} casos que creó esa carga.`, `Vuelven a abrirse ${p.vuelven_a_abrir} casos.`,
        p.con_gestion ? `OJO: ${p.con_gestion} de los casos que se quitan ya tienen comentarios o compras.` : null,
        p.exacto ? null : `Esa carga es anterior a esta función: se recuperan solución, ETA, comentarios y estado. Suba enseguida el archivo correcto.`]
        .filter((x) => x !== null).join('\n');
      if (!confirm(pregunta)) return;
      const r = await api('POST', `/api/loads/backlog/deshacer/${p.id}`);
      aviso(`Carga deshecha: ${r.resultado.se_quitan} casos quitados y ${r.resultado.vuelven_a_abrir} reabiertos.`);
      S.me = await api('GET', '/api/me'); pintarFuentes(); await cargarCasos(); pintarHistorial();
    }) }, 'Deshacer la última carga de backlog'));
  v.append(h('div', { class: 'panel' }, h('h2', {}, 'Historial de cargas'), deshacer, h('div', { id: 'historial' })));
  pintarHistorial();
}

function resumenCarga(kind, r) {
  if (kind === 'backlog') return `Backlog del ${fecha(r.fecha)}: ${r.nuevas} nuevas, ${r.actualizadas} siguen, ${r.cerradas} salieron (${r.asignadas} asignadas), ${r.reabiertas} reabiertas, ${r.cambios_eta} cambios de ETA. Abiertas: ${r.abiertas}.`
    + (r.despachadas ? ` ${r.despachadas} ya no aparecen y quedaron como despachados.` : '') + (r.nueva_solucion ? ` ${r.nueva_solucion} cambiaron de solución («Nueva solución»).` : '') + (r.a_miami ? ` ${r.a_miami} pasaron a Miami: cancele sus notas de venta en la pestaña «Enviados a Miami».` : '')
    + (r.revisar && r.revisar.length ? ` ATENCIÓN: ${r.revisar.length} casos que ya se habían cerrado o finalizado volvieron a llegar (no salieron del backlog) y hay que revisarlos: ${r.reabiertas} reabiertos y ${r.finalizadas_siguen || 0} finalizados que Apple sigue listando. Filtre por Alertas.` : '');
  if (kind === 'kgb') return `KGB del ${fecha(r.fecha)}: ${r.filas_cliente} de ${r.filas_archivo} filas del cliente, ${r.guias} guías. Va a Colombia el ${pct1(r.pct_filas_co)} de las líneas${r.pct_filas_co_ant !== undefined && r.pct_filas_co_ant !== null ? ` (${pts1(Math.round((r.pct_filas_co - r.pct_filas_co_ant) * 10) / 10)} frente al ${fecha(r.fecha_ant)})` : ''}.`;
  if (kind === 'ceva') return `ONHAND de CEVA del ${fecha(r.fecha)}: ${r.unidades} unidades disponibles de ${r.partes} partes.`;
  if (kind === 'inventario') return `Inventario del ${fecha(r.fecha)}: ${r.unidades} unidades de ${r.partes} partes (${r.filas} filas). Columnas usadas: ${Object.values(r.columnas).join(', ')}.${r.sin_parte ? ` ${r.sin_parte} filas no se cargaron: su número de SAP no está en el ZROS ni en el TSL.` : ''}`;
  if (kind === 'openorders') return `Open Orders del ${fecha(r.fecha)}: ${r.lineas} líneas de ${r.ordenes} órdenes (${r.unidades} unid.), ${r.nuevas} nuevas, ${r.salieron} salieron, ${r.sin_fecha} sin fecha de salida.${r.columnas_nuevas.length ? ` ATENCIÓN, columnas nuevas en el archivo: ${r.columnas_nuevas.join(', ')}.` : ''}`;
  if (kind === 'zros') return `ZROS del ${fecha(r.fecha)}: ${r.lineas} líneas, ${r.con_entrega} con entrega (última: ${fecha(r.ultima_entrega)}). ${r.sin_salida} entregas no tienen salida contable: se descuentan del inventario.`;
  if (kind === 'seguimiento') return `Seguimiento del ${fecha(r.fecha)}: ${r.fg} FG, ${r.ceva} casos de CEVA, ${r.wur} WUR y ${r.upgrade} Upgrade.`;
  if (kind === 'reporteapple') return `Reporte a Apple del ${fecha(r.fecha)}: ${r.lineas} líneas. ${r.motivos} casos tomaron el motivo enviado y ${r.etas}, la ETA.`;
  if (kind === 'precios') return `${r.partes} partes con precio, ${r.con_exchange} con precio exchange.`;
  if (kind === 'preciosfg') return `Precios FG del ${fecha(r.fecha)}: ${r.referencias} referencias, ${r.equipos} son equipos.`;
  if (kind === 'tsl') return `TSL: ${r.partes} partes, ${r.con_nivel} con nivel mayor que cero.`;
  if (kind === 'abcno') return `ABCNO: ${r.partes} partes (A ${r.A}, B ${r.B}, C ${r.C}, N ${r.N}, O ${r.O}).`;
  if (kind === 'sustitutos') return `${r.sustitutos} sustitutos vigentes de ${r.partes} partes (${r.ignoradas} filas ignoradas: R0 o marcadas para borrar).`;
  return `${r.tiendas} tiendas cargadas${r.inactivas_omitidas ? ` (${r.inactivas_omitidas} inactivas omitidas)` : ''}${r.con_copia ? ', con correo y copia' : ''}.`;
}

const ROL_NOMBRE = { admin: 'Administrador', supervisor: 'Supervisor', comprador: 'Comprador', atencion: 'Atención al cliente', logistica: 'Logística' };

const intentarHist = intentar(async () => {
  const el = $('#historial'); if (!el) return;
  const rows = await api('GET', '/api/loads');
  vaciar(el).append(rows.length ? h('table', { class: 'mini' },
    h('thead', {}, h('tr', {}, ['Tipo', 'Archivo', 'Fecha del archivo', 'Cargado', 'Por', 'Filas'].map((t) => h('th', {}, t)))),
    h('tbody', {}, rows.map((r) => h('tr', {}, h('td', {}, r.kind), h('td', {}, r.file_name), h('td', {}, fecha(r.file_date)),
      h('td', {}, r.loaded_at.replace('T', ' ')), h('td', {}, r.username || '—'), h('td', { class: 'num' }, r.rows))))) : h('p', { class: 'nota' }, 'Sin cargas todavía.'));
});
function pintarHistorial() { intentarHist(); }

// ------------------------------------------------------------------ administración
async function pintarAdmin() {
  const v = vaciar($('#v-admin'));
  if (!S.me.puede_administrar) return;
  const [usuarios, cfg, bitacora] = await Promise.all([api('GET', '/api/users'), api('GET', '/api/settings'), api('GET', '/api/audit?limit=200')]);
  const nu = { username: h('input', { maxlength: 64 }), full_name: h('input', { maxlength: 120 }),
    role: h('select', {}, S.me.roles.map((r) => h('option', { value: r, selected: r === 'atencion' }, ROL_NOMBRE[r] || r))), password: h('input', { type: 'password', autocomplete: 'new-password' }) };
  v.append(h('div', { class: 'panel' }, h('h2', {}, 'Usuarios'),
    h('p', {}, 'Administrador: todo, incluida esta pestaña. Supervisor (bodega, abastecimiento y atención): gestiona casos, registra recepción y despacho, aprueba solicitudes de fechas, ve los reportes del SOW y carga backlog, KGB, Open Orders e inventario. Comprador: gestiona casos, recepción y despacho, compras en Miami y CEVA, ve abastecimiento e indicadores, y carga KGB, Open Orders y precios. Atención al cliente: hace la gestión del backlog (menos el motivo), es la encargada de los correos, carga los archivos y ve abastecimiento, indicadores y precios. No registra compras. Logística: ve solo la pestaña Reservas (sin precios) y marca lo reservado o liberado en IWM. La ACM y las tiendas ya no entran a la app: ven sus casos en Power BI. Las contraseñas nuevas o restablecidas obligan a cambiarlas en el siguiente ingreso.'),
    h('table', { class: 'mini' }, h('thead', {}, h('tr', {}, ['Usuario', 'Nombre', 'Rol', 'Activo', 'Estado', ''].map((t) => h('th', {}, t)))),
      h('tbody', {}, usuarios.map((u) => {
        const rol = h('select', { class: 'solo', onchange: intentar(async (ev) => { await api('PATCH', `/api/users/${u.id}`, { role: ev.target.value }); aviso('Rol actualizado.'); }) },
          S.me.roles.map((r) => h('option', { value: r, selected: r === u.role }, ROL_NOMBRE[r] || r)));
        const activo = h('input', { type: 'checkbox', checked: !!u.active, onchange: intentar(async (ev) => { await api('PATCH', `/api/users/${u.id}`, { active: ev.target.checked }); aviso('Usuario actualizado.'); }) });
        const bloqueado = u.locked_until && u.locked_until > new Date().toISOString().slice(0, 19);
        return h('tr', {}, h('td', {}, u.username), h('td', {}, u.full_name), h('td', {}, rol), h('td', {}, activo),
          h('td', {}, bloqueado ? 'Bloqueado' : u.must_change_pw ? 'Debe cambiar clave' : 'Normal'),
          h('td', {}, h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
            const p = prompt(`Nueva contraseña temporal para ${u.username} (mín. 12 caracteres, letras y números):`);
            if (!p) return;
            await api('PATCH', `/api/users/${u.id}`, { new_password: p, unlock: true }); aviso('Contraseña restablecida.');
          }) }, 'Restablecer clave')));
      }))),
    h('h2', { class: 'separado' }, 'Nuevo usuario'),
    h('div', { class: 'barra' }, h('label', { class: 'campo' }, 'Usuario', nu.username), h('label', { class: 'campo' }, 'Nombre', nu.full_name),
      h('label', { class: 'campo' }, 'Rol', nu.role), h('label', { class: 'campo' }, 'Contraseña temporal', nu.password),
      h('button', { class: 'btn', type: 'button', onclick: intentar(async () => {
        await api('POST', '/api/users', { username: nu.username.value, full_name: nu.full_name.value, role: nu.role.value, password: nu.password.value });
        aviso('Usuario creado.'); pintarAdmin();
      }) }, 'Crear usuario'))));

  const etiquetas = {
    kgb_cust_ids: 'Cliente KGB (código; varios separados por coma)', fr_tolerance_days: 'Tolerancia del plazo de alertas (días después de la ETA)',
    fr_tolerance_business: 'Tolerancia en días hábiles (1) o calendario (0)', exchange_codes: 'Garantías con precio exchange (separadas por coma)',
    despachado_grace_days: 'Días hábiles tras la ETA para avisar si un despachado sigue en el reporte', kam_alert_days: 'Días de espera del Apple Care Manager antes de alertar',
    oh_max_days: 'Días hábiles máximos de un OH sin despachar',
    cambio_solucion_dias: 'En tránsito: edad máxima en días hábiles antes de pedir otra solución (0 = no avisar)',
    recepcion_hasta: 'Último día de recepción en bodega (AAAA-MM-DD; vacío = sin cierre)',
    iwm_caido: 'Reporte a Apple: IWM caído (1 = lo que tiene stock sale como system issue; 0 = normal)',
    eta_desde: 'Reporte a Apple: primera ETA que se propone (AAAA-MM-DD; vacío = sin mínimo)',
    eta_definir_dias: 'Reporte a Apple: días hábiles de ETA para las líneas sin solución (To be defined)',
    bodega_reservas: 'Bodega de SAP con los reemplazos reservados',
    oo_transit_days: 'Open Orders: días de Apple a Colombia después de la salida (Recovery ETA)',
    miami_lead_days: 'Miami: días desde la compra hasta la llegada (por defecto)',
    ceva_lead_days: 'CEVA Colombia: días hábiles desde la compra hasta la llegada (por defecto)',
    recordatorio_acm_dias: 'Recordatorio a la ACM: días hábiles sin respuesta', recordatorio_cliente_dias: 'Recordatorio al cliente: días calendario sin confirmar', recordatorio_gsx_dias: 'Recordatorio a ALAC: días hábiles desde el correo sin línea en GSX',
    recordatorio_cotizacion_dias: 'Recordatorio de cotización: días hábiles en «En cotización»', cotizacion_email: 'Correo para recordar las cotizaciones pendientes',
    ceva_cust_ids: 'Clientes del KGB que son de CEVA (código; lo que les llega se le compra a CEVA)',
    apple_soporte_email: 'Correo del equipo de soporte de Apple que procesa los reemplazos (alac_upgrades)',
    apple_soporte_cc: 'Copia del correo a Apple (ALAC Field Service; varios separados por ;). La ACM se agrega sola',
    refund_email: 'Correo de Apple para los reembolsos de iPhone Duo (alac_css_escalations)', refund_cc: 'Copia del correo de reembolso (varios separados por ;)',
    email_transit_days: 'Correo: días hábiles de tránsito confirmado que también llevan fecha (0 = solo repuestos en bodega)', currency: 'Moneda de los precios', acm_email: 'Correo de la ACM (aprueba los reemplazos; varios separados por ;)', logistica_email: 'Correo del jefe de logística (reserva en IWM)', email_signature: 'Firma de los correos',
  };
  const inputs = {};
  v.append(h('div', { class: 'panel' }, h('h2', {}, 'Parámetros'),
    h('div', { class: 'form' }, Object.entries(etiquetas).map(([k, label]) => {
      inputs[k] = k === 'email_signature' ? h('textarea', { value: cfg.settings[k] || '' }) : h('input', { value: cfg.settings[k] || '' });
      if (k === 'email_signature') inputs[k].value = cfg.settings[k] || '';
      return h('label', { class: `campo${k === 'email_signature' ? ' ancho' : ''}` }, label, inputs[k]);
    })),
    h('div', { class: 'acciones' }, h('button', { class: 'btn', type: 'button', onclick: intentar(async () => {
      const settings = {}; for (const [k, el] of Object.entries(inputs)) settings[k] = el.value;
      await api('PUT', '/api/settings', { settings }); S.me = await api('GET', '/api/me'); pintarFuentes(); await cargarCasos(); aviso('Parámetros guardados.');
    }) }, 'Guardar parámetros'))));

  const dia = h('input', { type: 'date', class: 'solo' }); const nombre = h('input', { class: 'solo', placeholder: 'Motivo (ej. inventario)' });
  v.append(h('div', { class: 'panel' }, h('h2', {}, 'Días no hábiles'),
    h('p', {}, `Los festivos de Colombia se calculan solos. Próximos: ${cfg.festivos.slice(0, 8).map(fecha).join(', ')}. Agregue aquí cierres propios de la bodega.`),
    h('div', { class: 'barra' }, dia, nombre, h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
      await api('POST', '/api/holidays', { day: dia.value, name: nombre.value }); aviso('Día agregado.'); pintarAdmin();
    }) }, 'Agregar día')),
    cfg.festivos_extra.map((x) => h('div', { class: 'acciones' }, `${fechaLarga(x.day)} ${x.name || ''}`,
      h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => { await api('DELETE', `/api/holidays/${x.day}`); pintarAdmin(); }) }, 'Quitar')))));

  const gl = await api('GET', '/api/golive');
  v.append(h('div', { class: 'panel' }, h('h2', {}, 'Go live: empezar con nuestros datos'),
    gl.hecho ? [h('p', {}, `Hecho el ${gl.hecho.replace('T', ' ').slice(0, 16)} por ${gl.por}. Solo se hace una vez.`),
      h('div', { class: 'acciones' }, h('a', { class: 'btn sec', href: '/api/golive/archivo' }, 'Descargar el archivo (.zip)'))]
      : [h('p', {}, `Archiva en un .zip los casos (hoy hay ${gl.casos}), su gestión y las cargas diarias (backlog, KGB, Open Orders, inventario y CEVA), y deja el tablero vacío. Se conservan usuarios, parámetros, festivos, precios, sustitutos, tiendas y contactos. Se hace una sola vez y no se puede deshacer desde la app.`),
        h('div', { class: 'acciones' }, h('button', { class: 'btn', type: 'button', onclick: intentar(async () => {
          if (!confirm('¿Está seguro de archivar la información y empezar de cero? Solo se hace una vez.')) return;
          const t = prompt('Para confirmar, escriba ARCHIVAR');
          if (t === null) return;
          await api('POST', '/api/golive', { confirmacion: t });
          alert('Listo: la información quedó archivada. Cargue ahora los archivos de Ingram.');
          location.reload();
        }) }, 'Archivar y empezar'))]));

  v.append(h('div', { class: 'panel' }, h('h2', {}, 'Bitácora'),
    h('p', {}, 'Registro de solo lectura: ingresos, cargas, cambios de casos, correos y administración. No se puede editar ni borrar desde la app.'),
    h('div', { class: 'marco' }, h('table', { class: 'mini' },
      h('thead', {}, h('tr', {}, ['Cuándo', 'Quién', 'Acción', 'Sobre', 'Detalle'].map((t) => h('th', {}, t)))),
      h('tbody', {}, bitacora.map((b) => h('tr', {}, h('td', { class: 'fecha' }, b.at.replace('T', ' ')), h('td', {}, b.username || '—'),
        h('td', {}, b.action), h('td', {}, b.target || ''), h('td', {}, (b.detail || '').slice(0, 220)))))))));
}

// ------------------------------------------------------------------ contactos de las tiendas
async function pintarContactos() {
  const v = vaciar($('#v-contactos'));
  const r = await api('GET', '/api/contactos');
  const puede = !!S.me.puede_correos;
  const nombreTienda = new Map(r.tiendas.map((t) => [t.ship_to, t.nombre]));
  const conContacto = new Set(r.contactos.filter((x) => x.activo).map((x) => x.ship_to));
  const sinContacto = r.tiendas.filter((t) => t.abiertos > 0 && !conContacto.has(t.ship_to)).length;
  const etiqueta = (t) => `${t.nombre || t.ship_to} (${t.ship_to})`;
  const porEtiqueta = new Map(r.tiendas.map((t) => [etiqueta(t), t.ship_to]));
  v.append(h('div', { class: 'panel' }, h('h2', {}, 'Contactos para los correos'),
    h('p', {}, 'Cada contacto es un correo de una tienda, en Para o en CC. El correo diario de la tienda (pestaña Correos) suma estos contactos al correo que ya viene del archivo de tiendas. Un contacto inactivo no recibe correos.'),
    sinContacto ? h('p', { class: 'nota' }, `${sinContacto} tiendas con casos abiertos todavía no tienen contactos aquí.`) : null));
  if (puede) v.append(await panelAliasTiendas());
  if (puede) v.append(await panelSoldto());
  if (puede) {
    const f = {
      tienda: h('input', { list: 'tiendas-contactos', placeholder: 'Escriba para buscar la tienda', size: 34, autocomplete: 'off' }),
      nombre: h('input', { maxlength: 120 }), cargo: h('input', { maxlength: 120, placeholder: 'Ej. Gerente' }),
      email: h('input', { type: 'email', maxlength: 254, placeholder: 'correo@tienda.com' }),
      tipo: h('select', {}, r.tipos.map((t) => h('option', { value: t }, t))),
    };
    v.append(h('div', { class: 'panel' }, h('h2', {}, 'Nuevo contacto'),
      h('datalist', { id: 'tiendas-contactos' }, r.tiendas.map((t) => h('option', { value: etiqueta(t) }))),
      h('div', { class: 'barra' },
        h('label', { class: 'campo' }, 'Tienda', f.tienda), h('label', { class: 'campo' }, 'Nombre', f.nombre),
        h('label', { class: 'campo' }, 'Cargo', f.cargo), h('label', { class: 'campo' }, 'Correo', f.email),
        h('label', { class: 'campo' }, 'Va en', f.tipo),
        h('button', { class: 'btn', type: 'button', onclick: intentar(async () => {
          const ship = porEtiqueta.get(f.tienda.value.trim());
          if (!ship) throw new Error('Elija la tienda de la lista.');
          await api('POST', '/api/contactos', { ship_to: ship, email: f.email.value, tipo: f.tipo.value, nombre: f.nombre.value, cargo: f.cargo.value });
          aviso('Contacto agregado.'); pintarContactos();
        }) }, 'Agregar contacto'))));
  }
  const sinTildes = (t) => String(t || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
  const cuerpo = h('tbody');
  const conteo = h('p', { class: 'resumen' });
  const pintarLista = () => {
    const q = sinTildes(S.contactoQ).trim();
    const vistos = r.contactos.filter((x) => !q || sinTildes(`${nombreTienda.get(x.ship_to)} ${x.ship_to} ${x.nombre} ${x.cargo} ${x.email}`).includes(q));
    vaciar(cuerpo);
    vistos.forEach((x) => {
      const tipo = h('select', { class: 'solo', disabled: !puede, onchange: intentar(async (ev) => { await api('PATCH', `/api/contactos/${x.id}`, { tipo: ev.target.value }); aviso('Contacto actualizado.'); }) },
        r.tipos.map((t) => h('option', { value: t, selected: t === x.tipo }, t)));
      const activo = h('input', { type: 'checkbox', checked: !!x.activo, disabled: !puede, onchange: intentar(async (ev) => { await api('PATCH', `/api/contactos/${x.id}`, { activo: ev.target.checked }); aviso('Contacto actualizado.'); }) });
      cuerpo.append(h('tr', {}, h('td', {}, nombreTienda.get(x.ship_to) || x.ship_to, h('span', { class: 'sub' }, `Ship-to ${x.ship_to}`)),
        h('td', {}, x.nombre || '—'), h('td', {}, x.cargo || '—'), h('td', {}, x.email), h('td', {}, tipo), h('td', {}, activo),
        h('td', {}, puede ? h('button', { class: 'btn sec', type: 'button', onclick: intentar(async () => {
          if (!confirm(`¿Eliminar el contacto ${x.email}?`)) return;
          await api('DELETE', `/api/contactos/${x.id}`); aviso('Contacto eliminado.'); pintarContactos();
        }) }, 'Eliminar') : null)));
    });
    if (!vistos.length) cuerpo.append(h('tr', {}, h('td', { colspan: 7 }, r.contactos.length ? 'Ningún contacto coincide con la búsqueda.' : 'Todavía no hay contactos.')));
    conteo.textContent = `${vistos.length} de ${r.contactos.length} contactos`;
  };
  const buscar = h('input', { type: 'search', placeholder: 'Buscar por tienda, nombre o correo', value: S.contactoQ || '', 'aria-label': 'Buscar contacto' });
  buscar.addEventListener('input', () => { S.contactoQ = buscar.value; pintarLista(); });
  v.append(h('div', { class: 'panel' }, h('h2', {}, 'Contactos registrados'),
    h('div', { class: 'barra' }, h('label', { class: 'campo' }, 'Buscar', buscar), conteo),
    h('div', { class: 'marco' }, h('table', { class: 'mini' },
      h('thead', {}, h('tr', {}, ['Tienda', 'Nombre', 'Cargo', 'Correo', 'Va en', 'Activo', ''].map((t) => h('th', {}, t)))), cuerpo))));
  pintarLista();
}

// ------------------------------------------------------------------ mi usuario: nombre y firma
const TEMA_NOMBRE = { claro: 'Claro', oscuro: 'Oscuro', morado: 'Morado', rosado: 'Rosado' };
function aplicarTema(t) {
  const tema = TEMA_NOMBRE[t] ? t : 'claro';
  document.documentElement.setAttribute('data-tema', tema);
  try { localStorage.setItem('tema', tema); } catch (e) { /* sin almacenamiento */ }
}

async function pintarUsuario() {
  const v = vaciar($('#v-usuario'));
  const [me, cfg] = await Promise.all([api('GET', '/api/me'), api('GET', '/api/settings')]);
  S.me = me;
  aplicarTema(me.tema);
  const general = (cfg.settings.email_signature || '').trim();
  const nombre = h('input', { value: me.full_name || '', maxlength: 120, autocomplete: 'name' });
  const firma = h('textarea', { rows: 5, maxlength: 600, placeholder: 'Cargo, área, teléfono… Si la deja vacía se usa la firma general.' });
  firma.value = me.firma || '';
  const vista = h('pre', { class: 'firma-vista' });
  const pintarVista = () => { vista.textContent = `Saludos,\n${nombre.value.trim()}\n${firma.value.trim() || general}`; };
  nombre.addEventListener('input', pintarVista); firma.addEventListener('input', pintarVista); pintarVista();
  v.append(h('div', { class: 'panel' }, h('h2', {}, 'Mi usuario'),
    h('p', {}, `Usuario ${me.username} · ${me.rol_nombre || me.role}. Su nombre queda como responsable de los casos que usted empieza a resolver y, junto con su firma, cierra los correos que genera.`),
    h('div', { class: 'perfil-form' },
      h('div', { class: 'campo' }, 'Color de fondo de la página',
        h('div', { class: 'temas', role: 'group', 'aria-label': 'Color de fondo' }, (me.temas || Object.keys(TEMA_NOMBRE)).map((t) => {
          const b = h('button', { class: `tema-op t-${t}`, type: 'button', 'aria-pressed': String(t === (me.tema || 'claro')), title: TEMA_NOMBRE[t],
            onclick: intentar(async () => {
              aplicarTema(t);
              await api('PUT', '/api/me/perfil', { full_name: me.full_name || nombre.value, firma: me.firma || '', tema: t });
              me.tema = t; S.me.tema = t;
              document.querySelectorAll('.tema-op').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
              aviso(`Fondo ${TEMA_NOMBRE[t].toLowerCase()}.`);
            }) }, h('span', { class: 'muestra' }), TEMA_NOMBRE[t]);
          return b;
        }))),
      h('label', { class: 'campo' }, 'Nombre', nombre),
      h('label', { class: 'campo' }, 'Firma de los correos (sin repetir el nombre)', firma),
      h('div', {}, h('span', { class: 'nota' }, 'Así cierra el correo:'), vista),
      h('div', { class: 'acciones' },
        h('button', { class: 'btn', type: 'button', onclick: intentar(async () => {
          await api('PUT', '/api/me/perfil', { full_name: nombre.value, firma: firma.value, tema: S.me.tema || 'claro' });
          S.me = await api('GET', '/api/me');
          $('#quien').textContent = `${S.me.full_name || S.me.username} (${S.me.rol_nombre || S.me.role})`;
          aviso('Datos guardados.'); pintarVista();
        }) }, 'Guardar'),
        h('button', { class: 'btn sec', type: 'button', onclick: () => cambiarClave(false) }, 'Cambiar contraseña')))));
}

// ------------------------------------------------------------------ cambio de clave
function cambiarClave(obligatorio) {
  const actual = h('input', { type: 'password', autocomplete: 'current-password', required: true });
  const nueva = h('input', { type: 'password', autocomplete: 'new-password', required: true });
  const repite = h('input', { type: 'password', autocomplete: 'new-password', required: true });
  const err = h('div', { class: 'nota', role: 'alert' });
  const modal = h('div', { class: 'modal' }, h('form', {
    onsubmit: async (ev) => {
      ev.preventDefault(); err.textContent = '';
      if (nueva.value !== repite.value) { err.textContent = 'Las contraseñas no coinciden.'; return; }
      try {
        await api('POST', '/api/password', { current: actual.value, new: nueva.value });
        location.reload();
      } catch (e) { err.textContent = e.message; }
    },
  }, h('h2', {}, 'Cambie su contraseña'),
  h('p', { class: 'nota' }, obligatorio ? 'Su contraseña es temporal. Defina una propia de al menos 12 caracteres, con letras y números.' : ''),
  h('label', { class: 'campo' }, 'Contraseña actual', actual), h('label', { class: 'campo' }, 'Nueva contraseña', nueva),
  h('label', { class: 'campo' }, 'Repita la nueva contraseña', repite), err,
  h('button', { class: 'btn', type: 'submit' }, 'Guardar contraseña'),
  obligatorio ? null : h('button', { class: 'btn sec', type: 'button', onclick: () => modal.remove() }, 'Cancelar')));
  document.body.append(modal); actual.focus();
}

iniciar().catch((e) => aviso(e.message, true));
