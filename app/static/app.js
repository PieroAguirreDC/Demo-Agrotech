/* RiegoIA · interfaz del dashboard (JavaScript sin dependencias). */
(function () {
  'use strict';

  var ESTILO = {
    ok: { etiqueta: 'Óptimo', seg: '#2F8F5B' },
    vigilar: { etiqueta: 'Vigilar', seg: '#C98A1E' },
    riego: { etiqueta: 'Necesita riego', seg: '#D9534A' },
    regando: { etiqueta: 'Regando', seg: '#3B8FD9' }
  };
  var CODIGO = { o: 'ok', v: 'vigilar', r: 'riego', g: 'regando' };
  var RANGO = { ok: 0, vigilar: 1, riego: 2, regando: 3 };
  var VARIABLES = [
    { clave: 'soil_moisture', etiqueta: 'Humedad del suelo', min: 300, max: 1000, paso: 1, fmt: function (v) { return String(Math.round(v)); } },
    { clave: 'temperature', etiqueta: 'Temperatura', min: 0, max: 45, paso: 0.5, fmt: function (v) { return Number(v).toFixed(1) + ' °C'; } },
    { clave: 'air_humidity', etiqueta: 'Humedad del aire', min: 10, max: 100, paso: 1, fmt: function (v) { return Math.round(v) + ' %'; } },
    { clave: 'water_level', etiqueta: 'Nivel del reservorio', min: 0, max: 100, paso: 1, fmt: function (v) { return Math.round(v) + ' %'; } },
    { clave: 'N', etiqueta: 'Nitrógeno (N)', min: 0, max: 255, paso: 1, fmt: function (v) { return String(Math.round(v)); } }
  ];
  var MESES_LARGOS = ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre'];
  var COLOR_EVENTO = { riego: '#5AB0F0', alerta: '#FF7A6B', camiones: '#F2B54A', abastecimiento: '#5FD08F' };
  var NOMBRES_METRICA = { accuracy: 'Accuracy', precision: 'Precisión', recall: 'Recall', f1: 'F1', f2: 'F2', roc_auc: 'ROC-AUC' };

  var st = {
    tab: 'campos',
    estado: null,          // última respuesta de /api/estado
    dias: [],              // [{fecha, etiqueta, en_vivo}]
    dia: null,             // fecha elegida (null = hoy)
    vista: null,           // minuto que se revisa (null = en vivo)
    cache: {},             // datos de /api/dias/{fecha}
    cacheHora: {},
    sel: 0,
    arrastrando: null,     // variable del deslizador que se está moviendo
    avisoVisto: null,
    usuarios: null,
    modo: 'barras'
  };
  try { if (localStorage.getItem('riegoia-modo') === 'satelite') st.modo = 'satelite'; } catch (e) {}

  // ---------- utilidades ----------
  function $(id) { return document.getElementById(id); }
  function esc(t) {
    return String(t == null ? '' : t).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function hm(m) { return String(Math.floor(m / 60)).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0'); }
  function pct(p) { return Math.round(p * 100) + ' %'; }
  function num(v, d) { return Number(v).toLocaleString('es-PE', { minimumFractionDigits: d || 0, maximumFractionDigits: d || 0 }); }

  function api(metodo, ruta, cuerpo) {
    var op = { method: metodo, headers: {} };
    if (cuerpo !== undefined) { op.headers['content-type'] = 'application/json'; op.body = JSON.stringify(cuerpo); }
    return fetch(ruta, op).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (datos) {
        if (!r.ok) { var e = new Error(datos.error || ('Error ' + r.status)); e.status = r.status; throw e; }
        return datos;
      });
    });
  }

  function mostrarAviso(texto) {
    $('aviso-texto').textContent = texto;
    $('aviso').hidden = false;
  }

  // ---------- qué se está viendo ----------
  function hoy() { return st.estado ? st.estado.fecha : null; }
  function esHoy() { return !st.dia || st.dia === hoy(); }
  function enVivo() { return esHoy() && st.vista === null; }
  function minutoVista() {
    if (enVivo()) return st.estado.minuto;
    if (esHoy()) return st.vista;
    return st.vista === null ? 1430 : st.vista;
  }

  function normalizar(l, i) {
    var meta = st.estado.lotes[i];
    return {
      id: meta.id, nombre: meta.nombre, cultivo: meta.cultivo, variedad: meta.variedad, ha: meta.ha,
      soil_moisture: l.soil_moisture, temperature: l.temperature, air_humidity: l.air_humidity,
      water_level: l.water_level, N: l.N,
      probabilidad: l.prob != null ? l.prob : l.probabilidad,
      prob_suelo: l.prob_suelo, prob_ambiental: l.prob_ambiental, estado: l.estado,
      agua_m3: l.agua_m3, agua_mm: l.agua_mm, riego_restante: l.riego_restante
    };
  }

  function instantanea(datos, minuto) {
    var elegida = null;
    for (var k = 0; k < datos.instantaneas.length; k++) {
      if (datos.instantaneas[k].minuto <= minuto) elegida = datos.instantaneas[k]; else break;
    }
    return elegida || datos.instantaneas[0];
  }

  function fechaVista() { return esHoy() ? hoy() : st.dia; }

  function lotesVista() {
    if (enVivo()) return st.estado.lotes;
    var datos = st.cache[fechaVista()];
    if (!datos) return st.estado.lotes;
    var snap = instantanea(datos, minutoVista());
    return snap.lotes.map(normalizar);
  }

  function eventosDia() {
    if (esHoy()) return st.estado.eventos.slice().reverse();   // en orden cronológico
    var datos = st.cache[st.dia];
    return datos ? datos.eventos : [];
  }

  function lineasDia() {
    if (esHoy()) return st.estado.lineas;
    var datos = st.cache[st.dia];
    if (!datos) return st.estado.lotes.map(function () { return ''; });
    var lineas = st.estado.lotes.map(function () { return new Array(144).fill('-'); });
    var inverso = { ok: 'o', vigilar: 'v', riego: 'r', regando: 'g' };
    datos.instantaneas.forEach(function (s) {
      s.lotes.forEach(function (l, i) { if (l) lineas[i][Math.floor(s.minuto / 10)] = inverso[l.estado]; });
    });
    return lineas.map(function (x) { return x.join(''); });
  }

  function cargarDia(fecha, forzar) {
    var ahora = Date.now();
    if (!forzar && st.cache[fecha] && (fecha !== hoy() || ahora - (st.cacheHora[fecha] || 0) < 8000)) {
      return Promise.resolve(st.cache[fecha]);
    }
    return api('GET', '/api/dias/' + fecha).then(function (d) {
      st.cache[fecha] = d; st.cacheHora[fecha] = Date.now(); return d;
    });
  }

  function cargarDias() {
    return api('GET', '/api/dias').then(function (d) { st.dias = d; pintarDias(); }).catch(function () {});
  }

  // ---------- pintado: Campos ----------
  function pintarCabecera() {
    var e = st.estado, vivo = enVivo();
    $('reloj').textContent = hm(minutoVista());
    var dia = (st.dias.filter(function (d) { return d.fecha === st.dia; })[0] || {}).etiqueta || '';
    var txt = vivo ? (e.corriendo ? 'EN VIVO' : 'EN PAUSA') : (esHoy() ? 'REPRODUCIENDO' : 'ARCHIVO · ' + dia.toUpperCase());
    $('estado-vivo').textContent = txt;
    var color = vivo ? (e.corriendo ? '#FF5A48' : '#9FB3A8') : '#F2B54A';
    $('punto-vivo').style.background = color;
    $('estado-vivo').style.color = vivo ? (e.corriendo ? '#FF9A8C' : '#9FB3A8') : '#F5C060';
    $('t-camara').textContent = esHoy() ? 'Actividad de hoy en los lotes de arándano' : 'Actividad del ' + dia;
  }

  // Camiones cisterna: la fase se deduce del momento en que se enviaron (mismos tiempos que el servidor).
  // Un solo envío: llegan, descargan poco a poco y se van vacíos.
  var LLEGADA = 60, DESCARGA = 60, SALIDA = 30;
  function cisternaVista() {
    var mv = minutoVista(), envio = null, fin = null, carga = 0;
    eventosDia().forEach(function (ev) {
      if (ev.minuto > mv) return;
      if (ev.tipo === 'camiones') { envio = ev.minuto; fin = null; carga = ev.agua_m3 || 0; }
      if (ev.tipo === 'abastecimiento' && envio !== null) fin = ev.minuto;
    });
    if (envio === null) return null;
    var info = { carga: Math.round(carga) };
    if (fin !== null) {
      if (mv - fin >= SALIDA) return null;
      info.fase = 'saliendo'; info.p = (mv - fin) / SALIDA; return info;
    }
    var t = mv - envio;
    if (t < LLEGADA) { info.fase = 'en_camino'; info.p = t / LLEGADA; }
    else { info.fase = 'descargando'; info.p = Math.min(1, (t - LLEGADA) / DESCARGA); }
    return info;
  }

  function nivelReservorio(lotes) {
    return lotes.reduce(function (t, l) { return t + l.water_level; }, 0) / lotes.length;
  }

  var FASE_TEXTO = { en_camino: 'camiones en camino', descargando: 'camiones descargando', saliendo: 'abastecido' };

  function pintarKpis(lotes) {
    var mv = minutoVista();
    var riego = lotes.filter(function (l) { return l.estado === 'riego'; });
    var m3 = riego.reduce(function (t, l) { return t + l.agua_m3; }, 0);
    var riegos = eventosDia().filter(function (ev) { return ev.tipo === 'riego' && ev.minuto <= mv; });
    var aplicada = riegos.reduce(function (t, ev) { return t + (ev.agua_m3 || 0); }, 0);
    var kpis = [
      ['Lotes que necesitan riego', '<span style="color:' + (riego.length ? '#FF9A8C' : '#7FE0A6') + '">' + riego.length + '</span> <small>de 6</small>'],
      ['Agua requerida ahora', num(m3) + ' <small>m³</small>'],
      ['Riegos aplicados en el día', String(riegos.length)],
      ['Agua aplicada en el día', num(aplicada) + ' <small>m³</small>']
    ];
    var nivel = nivelReservorio(lotes), cis = cisternaVista();
    var lento = cis && enVivo() && st.estado.velocidad_efectiva && st.estado.velocidad_efectiva < st.estado.velocidad;
    kpis.push(['Reservorio' + (cis ? ' · ' + FASE_TEXTO[cis.fase] : '') + (lento ? ' (simulación a ' + st.estado.velocidad_efectiva + '×)' : ''),
      '<span style="color:' + (nivel <= 20 ? '#FF9A8C' : (nivel < 40 ? '#F5C060' : '#8CCBFF')) + '">' + Math.round(nivel) + '</span> <small>%</small>']);
    $('kpis').innerHTML = kpis.map(function (k) {
      return '<div class="kpi"><span class="kpi-titulo">' + k[0] + '</span><span class="kpi-valor">' + k[1] + '</span></div>';
    }).join('');
  }

  function pintarControles() {
    var e = st.estado, vivo = enVivo();
    var play = $('btn-play');
    play.textContent = e.corriendo ? 'Pausar' : 'Reanudar';
    play.setAttribute('aria-label', e.corriendo ? 'Pausar simulación' : 'Reanudar simulación');
    var vels = e.velocidades || [];
    $('velocidades').hidden = !vels.length;     // en la app publicada la simulación va a la hora real
    var vel = vels.map(function (v) {
      return '<button type="button" data-vel="' + v + '" aria-pressed="' + (v === e.velocidad) + '">' + v + '×</button>';
    }).join('');
    if ($('velocidades').innerHTML !== vel) $('velocidades').innerHTML = vel;
    $('btn-vivo').disabled = vivo;
    $('btn-auto').setAttribute('aria-pressed', String(e.auto));
    $('btn-auto').textContent = 'Riego automático: ' + (e.auto ? 'activado' : 'apagado');
  }

  function pintarDias() {
    if (!st.estado) return;
    var actual = fechaVista(), mesPrevio = null, elegido = null;
    var html = st.dias.slice().reverse().map(function (d) {
      var mes = MESES_LARGOS[Number(d.fecha.slice(5, 7)) - 1] + ' ' + d.fecha.slice(0, 4), cab = '';
      if (mes !== mesPrevio) { cab = '<div class="mes" role="presentation">' + mes + '</div>'; mesPrevio = mes; }
      if (d.fecha === actual) elegido = d;
      return cab + '<button type="button" role="option" data-dia="' + d.fecha + '" aria-selected="' + (d.fecha === actual) + '">' +
        '<span>' + esc(d.en_vivo ? 'Hoy · ' + st.estado.fecha_etiqueta : d.etiqueta) + '</span><small>' + (d.en_vivo ? 'en vivo' : 'archivo') + '</small></button>';
    }).join('');
    if ($('dias').innerHTML !== html) $('dias').innerHTML = html;
    var boton = elegido ? '<b>' + esc(elegido.en_vivo ? 'Hoy · ' + st.estado.fecha_etiqueta : elegido.etiqueta) + '</b><small>' +
      (elegido.en_vivo ? 'en vivo' : 'archivo') + ' · ' + st.dias.length + ' días guardados</small>' : '<b>Elegir día</b>';
    if ($('btn-dia-txt').innerHTML !== boton) $('btn-dia-txt').innerHTML = boton;
  }

  function pintarLinea() {
    var lineas = lineasDia(), mv = minutoVista();
    var limite = esHoy() ? st.estado.minuto : 1439;
    var html = st.estado.lotes.map(function (l, i) {
      var linea = lineas[i] || '', segs = '';
      for (var g = 0; g < 48; g++) {
        var mejor = null;
        for (var j = 0; j < 3; j++) {
          var k = g * 3 + j, c = CODIGO[linea.charAt(k)];
          if (!c || k * 10 > limite) continue;
          if (!mejor || RANGO[c] > RANGO[mejor]) mejor = c;
        }
        segs += '<span style="background:' + (mejor ? ESTILO[mejor].seg : '#18241F') + '"></span>';
      }
      return '<span class="carril-id">' + esc(l.id) + '</span><div class="carril">' + segs +
        '<i class="cabezal" style="left:' + (mv / 1440 * 100) + '%"></i></div>';
    }).join('');
    $('carriles').innerHTML = html;
    $('marcadores').innerHTML = eventosDia().map(function (ev) {
      return '<i title="' + esc(ev.hora + ' · ' + ev.texto) + '" style="left:' + (ev.minuto / 1440 * 100) + '%;background:' +
        (COLOR_EVENTO[ev.tipo] || '#FF7A6B') + '"></i>';
    }).join('');
    var barra = $('barra');
    if (document.activeElement !== barra || enVivo()) barra.value = mv;
  }

  function pintarLotes(lotes) {
    var vivo = enVivo();
    $('lotes').innerHTML = lotes.map(function (l, i) {
      var e = ESTILO[l.estado];
      var ancho = Math.max(2, Math.min(100, (l.soil_moisture - 300) / 7));
      var extra = '';
      if (l.estado === 'riego') extra = '<div class="alerta-agua">Requiere <strong>' + num(l.agua_m3) + ' m³</strong> de agua (' + num(l.agua_mm, 1) + ' mm)</div>';
      if (l.estado === 'regando') extra = '<div class="regando-txt">Riego en curso · faltan ' + l.riego_restante + ' min</div>';
      return '<article class="lote e-' + l.estado + (st.sel === i ? ' sel' : '') + '">' +
        '<div class="lote-cab"><div><span class="lote-nombre">' + esc(l.nombre) + '</span><span class="lote-sub">' +
        esc(l.cultivo + ' ' + l.variedad) + ' · ' + l.ha + ' ha</span></div><span class="chip">' + e.etiqueta + '</span></div>' +
        '<div class="lote-prob"><b>' + pct(l.probabilidad) + '</b><span class="suave pequeno">probabilidad de riego</span></div>' +
        '<div><div class="fila-barra"><span class="suave">Humedad del suelo</span><b>' + Math.round(l.soil_moisture) + '</b></div>' +
        '<div class="pista"><div class="relleno" style="width:' + ancho + '%"></div></div></div>' +
        '<div class="mini"><div><small>Temp.</small><b>' + num(l.temperature, 1) + ' °C</b></div><div><small>Hum. aire</small><b>' +
        Math.round(l.air_humidity) + ' %</b></div><div><small>Reservorio</small><b>' + Math.round(l.water_level) + ' %</b></div></div>' +
        extra +
        '<div class="lote-acciones">' +
        (vivo && l.estado === 'riego' ? '<button type="button" class="btn btn-regar" data-regar="' + l.id + '">Regar ahora</button>' : '') +
        '<button type="button" class="btn btn-sec" data-sel="' + i + '">Diagnóstico y ajuste</button></div></article>';
    }).join('');
  }

  function pintarEventos() {
    var mv = minutoVista();
    var lista = eventosDia().filter(function (ev) { return ev.minuto <= mv; }).reverse().slice(0, 12);
    $('eventos').innerHTML = lista.length ? lista.map(function (ev) {
      return '<button type="button" class="evento" data-min="' + ev.minuto + '" data-lote="' + ev.lote + '"><i style="background:' +
        (COLOR_EVENTO[ev.tipo] || '#FF7A6B') + '"></i><span class="mono">' + esc(ev.hora) + '</span><span>' + esc(ev.texto) + '</span></button>';
    }).join('') : '<p class="suave pequeno">Sin eventos hasta esta hora.</p>';
  }

  function pintarDetalle(lotes) {
    var l = lotes[st.sel], vivo = enVivo(), e = ESTILO[l.estado];
    $('t-detalle').textContent = l.nombre + ' · ' + l.cultivo + ' ' + l.variedad;
    var dia = (st.dias.filter(function (d) { return d.fecha === st.dia; })[0] || {}).etiqueta || '';
    $('detalle-nota').textContent = vivo
      ? 'Las lecturas cambian solas. Mueve un valor para probar un escenario: el diagnóstico se recalcula y la simulación sigue desde ahí.'
      : (esHoy() ? 'Estás viendo las ' + hm(minutoVista()) + '. Vuelve a EN VIVO para editar.'
        : 'Archivo del ' + dia + ' a las ' + hm(minutoVista()) + '. Solo se edita el día de hoy en vivo.');

    var cont = $('deslizadores');
    if (!cont.children.length) {
      cont.innerHTML = VARIABLES.map(function (v) {
        return '<div class="deslizador"><div class="fila-barra"><label for="v-' + v.clave + '">' + v.etiqueta +
          '</label><b id="vv-' + v.clave + '"></b></div><input id="v-' + v.clave + '" data-var="' + v.clave +
          '" type="range" min="' + v.min + '" max="' + v.max + '" step="' + v.paso + '"></div>';
      }).join('');
    }
    VARIABLES.forEach(function (v) {
      var input = $('v-' + v.clave);
      input.disabled = !vivo;
      if (st.arrastrando === v.clave) return;
      input.value = l[v.clave];
      $('vv-' + v.clave).textContent = v.fmt(l[v.clave]);
    });
    $('detalle-hora').textContent = hm(minutoVista());

    var d = $('diagnostico');
    d.className = 'diagnostico e-' + l.estado;
    d.innerHTML = '<b>' + e.etiqueta + '</b><strong>' + pct(l.probabilidad) + '</strong>';
    $('ps-txt').textContent = pct(l.prob_suelo);
    $('pa-txt').textContent = pct(l.prob_ambiental);
    $('ps-barra').style.width = Math.round(l.prob_suelo * 100) + '%';
    $('pa-barra').style.width = Math.round(l.prob_ambiental * 100) + '%';

    var texto = 'El modelo de suelo da ' + pct(l.prob_suelo) + ' y el ambiental ' + pct(l.prob_ambiental) +
      '. Combinados (60 % y 40 %) dan ' + pct(l.probabilidad) + ', ';
    if (l.estado === 'regando') texto += 'y el lote se está regando: faltan ' + l.riego_restante + ' min.';
    else if (l.probabilidad >= 0.5) texto += 'por encima del 50 %: el lote necesita riego.';
    else if (l.probabilidad >= 0.3) texto += 'por debajo del 50 %, pero conviene vigilarlo.';
    else texto += 'por debajo del 50 %: por ahora no hace falta regar.';
    if (l.soil_moisture < 682) texto += ' La humedad del suelo (' + Math.round(l.soil_moisture) + ') está bajo 682, el punto en el que el suelo pide agua.';
    if (l.air_humidity < 45.5) texto += ' El aire está seco (' + Math.round(l.air_humidity) + ' %, bajo 45.5 %).';
    $('explicacion').textContent = texto;

    var necesita = l.estado === 'riego';
    $('agua').hidden = !necesita;
    if (necesita) {
      $('agua-cifra').innerHTML = num(l.agua_m3) + ' m³ <span class="suave pequeno">(' + num(l.agua_mm, 1) + ' mm en ' + l.ha + ' ha)</span>';
      $('btn-regar-detalle').hidden = !vivo;
    }
  }

  // ---------- vista satelital (simulada) ----------
  var CULTIVO = {
    'Biloxi': { base: '#4C7F56', oscuro: '#315A3A', arboles: false },
    'Ventura': { base: '#45785A', oscuro: '#2C553D', arboles: false },
    'Emerald': { base: '#5A8A52', oscuro: '#3B6236', arboles: false },
    'Sekoya Pop': { base: '#3F7350', oscuro: '#284F35', arboles: false },
    'Atlas Blue': { base: '#52835C', oscuro: '#355C3E', arboles: false }
  };
  var ANGULOS = [20, 0, 90, 15, 0, 75];
  var CORTO = { ok: 'Óptimo', vigilar: 'Vigilar', riego: 'Regar', regando: 'Regando' };
  var sat = { clave: '', geo: null };

  function geometriaSatelite(W) {
    var angosto = W < 640;
    var H = angosto ? 600 : Math.round(Math.min(440, Math.max(320, W * 0.36)));
    var m = 14, banda = angosto ? 96 : 120, camino = 22, g = 8;
    var ha = st.estado.lotes.map(function (l) { return l.ha; });
    var filas = [[0, 2, 4], [1, 3, 5]];
    var tot = filas.map(function (f) { return f.reduce(function (t, i) { return t + ha[i]; }, 0); });
    var largo = (angosto ? H : W) - banda - 2 * m;
    var ancho = (angosto ? W : H) - 2 * m - camino;
    var cajas = [], v = m, via = 0;
    filas.forEach(function (f, k) {
      var alto = ancho * tot[k] / (tot[0] + tot[1]);
      var u = banda + m;
      f.forEach(function (i) {
        var w = (largo - g * (f.length - 1)) * ha[i] / tot[k];
        cajas[i] = { u0: u, u1: u + w, v0: v, v1: v + alto };
        u += w + g;
      });
      if (k === 0) via = v + alto + camino / 2;
      v += alto + camino;
    });
    function xy(u, vv) { return angosto ? [vv, u] : [u, vv]; }
    var parcelas = cajas.map(function (c, i) {
      var j = [[2, -3], [-3, 2], [3, 3], [-2, -2], [1, -2], [-2, 3]][i];
      var esq = [xy(c.u0 + j[0], c.v0 + j[1]), xy(c.u1 - j[1], c.v0 - j[0] * 0.5), xy(c.u1 + j[1] * 0.5, c.v1 + j[0]), xy(c.u0 - j[0] * 0.5, c.v1 - j[1])];
      var a = xy(c.u0, c.v0), b = xy(c.u1, c.v1);
      return { puntos: esq.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join(' '),
        x0: Math.min(a[0], b[0]), y0: Math.min(a[1], b[1]), x1: Math.max(a[0], b[0]), y1: Math.max(a[1], b[1]) };
    });
    return { W: W, H: H, m: m, banda: banda, camino: camino, via: via, angosto: angosto, parcelas: parcelas };
  }

  function construirSatelite() {
    var cont = $('satelite');
    var W = Math.round(cont.clientWidth);
    if (!W) return;
    var clave = W + '|' + st.estado.lotes.map(function (l) { return l.id; }).join(',');
    if (clave === sat.clave) return;
    var G = geometriaSatelite(W), A = G.angosto;
    sat.clave = clave; sat.geo = G;
    var defs = '<pattern id="sat-suelo" patternUnits="userSpaceOnUse" width="46" height="46"><rect width="46" height="46" fill="#2A2619"/>' +
      '<circle cx="9" cy="11" r="1.6" fill="#363020"/><circle cx="31" cy="7" r="1.1" fill="#3A3424"/><circle cx="22" cy="30" r="2" fill="#332D1E"/><circle cx="40" cy="38" r="1.3" fill="#3A3424"/><circle cx="6" cy="40" r="1" fill="#332D1E"/></pattern>';
    st.estado.lotes.forEach(function (l, i) {
      var c = CULTIVO[l.variedad] || CULTIVO['Biloxi'];
      defs += c.arboles
        ? '<pattern id="sat-p' + i + '" patternUnits="userSpaceOnUse" width="11" height="11" patternTransform="rotate(' + ANGULOS[i] + ')"><rect width="11" height="11" fill="#3A3322"/><circle cx="5.5" cy="5.5" r="4" fill="' + c.base + '"/><circle cx="4.5" cy="4.5" r="1.6" fill="' + c.oscuro + '" opacity=".5"/></pattern>'
        : '<pattern id="sat-p' + i + '" patternUnits="userSpaceOnUse" width="7" height="7" patternTransform="rotate(' + ANGULOS[i] + ')"><rect width="7" height="7" fill="' + c.base + '"/><rect width="7" height="2.4" fill="' + c.oscuro + '"/></pattern>';
      defs += '<clipPath id="sat-c' + i + '"><polygon points="' + G.parcelas[i].puntos + '"/></clipPath>';
    });
    var s = '<svg viewBox="0 0 ' + G.W + ' ' + G.H + '" role="img" aria-label="Vista aérea simulada de los 6 lotes"><defs>' + defs + '</defs>' +
      '<rect width="' + G.W + '" height="' + G.H + '" fill="url(#sat-suelo)"/>';
    // camino y canal
    var cw = G.camino;
    if (A) {
      s += '<rect x="' + (G.via - cw / 2 + 3) + '" y="0" width="' + (cw - 6) + '" height="' + G.H + '" fill="#5B5240"/>' +
        '<line x1="' + G.via + '" y1="0" x2="' + G.via + '" y2="' + G.H + '" stroke="#7D7258" stroke-dasharray="10 10"/>' +
        '<line x1="' + (G.via - cw / 2 + 1) + '" y1="' + (G.banda - 10) + '" x2="' + (G.via - cw / 2 + 1) + '" y2="' + G.H + '" stroke="#3B8FD9" stroke-width="2.5"/>';
    } else {
      s += '<rect x="0" y="' + (G.via - cw / 2 + 3) + '" width="' + G.W + '" height="' + (cw - 6) + '" fill="#5B5240"/>' +
        '<line x1="0" y1="' + G.via + '" x2="' + G.W + '" y2="' + G.via + '" stroke="#7D7258" stroke-dasharray="10 10"/>' +
        '<line x1="' + (G.banda - 10) + '" y1="' + (G.via - cw / 2 + 1) + '" x2="' + G.W + '" y2="' + (G.via - cw / 2 + 1) + '" stroke="#3B8FD9" stroke-width="2.5"/>';
    }
    // reservorio
    var rw = A ? 120 : G.banda - 2 * G.m - 6, rh = A ? G.banda - 2 * G.m - 14 : 120;
    var rx = A ? G.via - rw / 2 : G.m, ry = A ? G.m : G.via - rh / 2;
    s += '<g><rect id="sat-res-borde" x="' + rx + '" y="' + ry + '" width="' + rw + '" height="' + rh + '" rx="10" fill="#1B2A33" stroke="#4F6B7A" stroke-width="2"/>' +
      '<clipPath id="sat-res"><rect x="' + rx + '" y="' + ry + '" width="' + rw + '" height="' + rh + '" rx="10"/></clipPath>' +
      '<rect id="sat-agua" clip-path="url(#sat-res)" x="' + rx + '" y="' + ry + '" width="' + rw + '" height="' + rh + '" fill="#2D6E9E"/>' +
      '<text x="' + (rx + rw / 2) + '" y="' + (ry + rh / 2 - 3) + '" text-anchor="middle" font-size="12" font-weight="600" fill="#E7EFEA">Reservorio</text>' +
      '<text id="sat-agua-txt" x="' + (rx + rw / 2) + '" y="' + (ry + rh / 2 + 14) + '" text-anchor="middle" font-size="12" fill="#CFE8FF"></text></g>';
    sat.res = { x: rx, y: ry, w: rw, h: rh };
    sat.cerca = A ? ry + rh + 34 : rx + rw + 34;
    sat.lejos = (A ? G.H : G.W) + 30;
    // parcelas
    st.estado.lotes.forEach(function (l, i) {
      var p = G.parcelas[i], cx = (p.x0 + p.x1) / 2, cy = (p.y0 + p.y1) / 2;
      var lw = Math.min(118, p.x1 - p.x0 - 10), diag = p.x1 - p.x0 + p.y1 - p.y0, lineas = '';
      for (var k = -diag; k < diag; k += 16) {
        lineas += '<line x1="' + (p.x0 + k) + '" y1="' + p.y0 + '" x2="' + (p.x0 + k + (p.y1 - p.y0)) + '" y2="' + p.y1 + '"/>';
      }
      s += '<g class="parcela" id="sat-l' + i + '" data-sel="' + i + '" tabindex="0" role="button" aria-label="' + esc(l.nombre + ', ' + l.cultivo + ' ' + l.variedad) + '">' +
        '<polygon points="' + p.puntos + '" fill="url(#sat-p' + i + ')"/>' +
        '<polygon class="seco" points="' + p.puntos + '" fill="#8A6B3F" fill-opacity="0"/>' +
        '<polygon class="tinte" points="' + p.puntos + '" fill-opacity="0"/>' +
        '<g class="agua" clip-path="url(#sat-c' + i + ')" stroke="#BFE3FF" stroke-width="2" opacity=".85">' + lineas + '</g>' +
        '<polygon class="borde" points="' + p.puntos + '" fill="none" stroke-width="3" stroke-linejoin="round"/>' +
        '<rect class="sel" x="' + (p.x0 - 5) + '" y="' + (p.y0 - 5) + '" width="' + (p.x1 - p.x0 + 10) + '" height="' + (p.y1 - p.y0 + 10) + '" rx="8" fill="none" stroke="#FFFFFF" stroke-width="2" stroke-dasharray="6 5"/>' +
        '<g transform="translate(' + cx.toFixed(1) + ',' + cy.toFixed(1) + ')"><rect x="' + (-lw / 2) + '" y="-22" width="' + lw + '" height="44" rx="8" fill="#0E1714" fill-opacity=".82"/>' +
        '<text y="-5" text-anchor="middle" font-size="12" font-weight="600" fill="#E7EFEA">' + esc(l.id + ' · ' + (lw < 110 ? l.variedad.split(' ')[0] : l.variedad)) + '</text>' +
        '<text class="t2" y="12" text-anchor="middle" font-size="12" font-weight="600"></text></g></g>';
    });
    // camiones cisterna
    var camion = function (dx) {
      return '<g transform="translate(' + dx + ',0)"><g class="cam-cara">' +
        '<rect x="-24" y="-7" width="34" height="14" rx="6" fill="#D5DDE2"/><rect x="-22" y="-2" width="30" height="4" fill="#3B8FD9"/>' +
        '<rect x="12" y="-6.5" width="12" height="13" rx="3" fill="#F2B54A"/><rect x="19" y="-4.5" width="4" height="9" rx="1" fill="#24323A"/></g></g>';
    };
    s += '<g id="sat-cam" style="display:none"><line id="sat-chorro" stroke="#8CCBFF" stroke-width="3" stroke-dasharray="4 5" class="chorro"/>' +
      '<g id="sat-cam-mov" class="cam-mov">' + camion(0) + camion(52) + camion(104) + '</g>' +
      '<text id="sat-cam-txt" font-size="12" font-weight="600" fill="#FFE3A8" stroke="#211E14" stroke-width="4" paint-order="stroke"></text></g>';
    // rosa de los vientos y nota
    var nx = A ? G.W - G.m - 14 : G.m + 18, ny = A ? G.m + 30 : G.H - G.m - 34;
    s += '<g><path d="M' + nx + ' ' + (ny - 18) + 'l7 18h-14z" fill="#E7EFEA"/><text x="' + nx + '" y="' + (ny + 14) + '" text-anchor="middle" font-size="12" font-weight="700" fill="#E7EFEA">N</text></g>' +
      '<text x="' + G.m + '" y="' + (A ? G.m + 14 : G.H - G.m) + '" font-size="11.5" fill="#C7D6CD">Vista simulada</text>';
    s += '</svg>';
    $('satelite').innerHTML = s;
  }

  function pintarSatelite(lotes) {
    construirSatelite();
    if (!sat.geo) return;
    lotes.forEach(function (l, i) {
      var g = $('sat-l' + i);
      if (!g) return;
      var e = ESTILO[l.estado];
      var clase = 'parcela e-' + l.estado + (st.sel === i ? ' marcada' : '');
      if (g.getAttribute('class') !== clase) g.setAttribute('class', clase);
      var seco = Math.max(0, Math.min(0.6, (760 - l.soil_moisture) / 320));
      g.querySelector('.seco').setAttribute('fill-opacity', seco.toFixed(2));
      var tinte = g.querySelector('.tinte');
      tinte.setAttribute('fill', e.seg);
      tinte.setAttribute('fill-opacity', l.estado === 'ok' ? '0' : (l.estado === 'regando' ? '.28' : '.22'));
      var borde = g.querySelector('.borde');
      borde.setAttribute('stroke', l.estado === 'ok' ? '#7FE0A6' : e.seg);
      borde.setAttribute('stroke-width', l.estado === 'ok' ? '1.5' : '3.5');
      borde.setAttribute('stroke-opacity', l.estado === 'ok' ? '.55' : '1');
      var t2 = g.querySelector('.t2');
      t2.textContent = pct(l.probabilidad) + ' · ' + CORTO[l.estado];
      t2.setAttribute('fill', { ok: '#7FE0A6', vigilar: '#F5C060', riego: '#FF9A8C', regando: '#8CCBFF' }[l.estado]);
    });
    var nivel = lotes.reduce(function (t, l) { return t + l.water_level; }, 0) / lotes.length;
    var r = sat.res, h = r.h * nivel / 100;
    var agua = $('sat-agua');
    agua.setAttribute('y', (r.y + r.h - h).toFixed(1));
    agua.setAttribute('height', h.toFixed(1));
    $('sat-agua-txt').textContent = Math.round(nivel) + ' %';
    $('sat-res-borde').setAttribute('stroke', nivel <= 20 ? '#D9534A' : '#4F6B7A');
    pintarCamiones();
  }

  function pintarCamiones() {
    var G = sat.geo, cis = cisternaVista(), grupo = $('sat-cam');
    if (!cis) { grupo.style.display = 'none'; return; }
    var cerca = sat.cerca, lejos = sat.lejos, u, hacia = true, aparece = grupo.style.display === 'none';
    // movimiento suave: acelera al salir y frena al llegar
    var suave = function (x) { return x * x * (3 - 2 * x); };
    if (cis.fase === 'en_camino') u = lejos + (cerca - lejos) * suave(cis.p);
    else if (cis.fase === 'descargando') u = cerca;
    else { u = cerca + (lejos + 160 - cerca) * suave(cis.p); hacia = false; }
    grupo.style.display = '';
    var mov = $('sat-cam-mov'), A = G.angosto;
    if (aparece) mov.style.transition = 'none';   // al aparecer se colocan sin animar desde la posición anterior
    mov.style.transform = A ? 'translate(' + G.via + 'px,' + u + 'px) rotate(90deg) scale(1.3)' : 'translate(' + u + 'px,' + G.via + 'px) scale(1.3)';
    if (aparece) { mov.getBoundingClientRect(); mov.style.transition = ''; }
    mov.querySelectorAll('.cam-cara').forEach(function (c) { c.setAttribute('transform', hacia ? 'scale(-1,1)' : ''); });
    var chorro = $('sat-chorro'), r = sat.res;
    chorro.style.display = cis.fase === 'descargando' ? '' : 'none';
    if (A) { chorro.setAttribute('x1', G.via); chorro.setAttribute('x2', G.via); chorro.setAttribute('y1', cerca - 10); chorro.setAttribute('y2', r.y + r.h - 4); }
    else { chorro.setAttribute('y1', G.via); chorro.setAttribute('y2', G.via); chorro.setAttribute('x1', cerca - 10); chorro.setAttribute('x2', r.x + r.w - 4); }
    var texto = A
      ? { en_camino: 'En camino · ' + num(cis.carga) + ' m³', descargando: 'Descargando · ' + Math.round(cis.p * 100) + ' %', saliendo: 'Camiones de salida' }[cis.fase]
      : { en_camino: 'Cisternas en camino · ' + num(cis.carga) + ' m³', descargando: 'Descargando ' + num(cis.carga) + ' m³ · ' + Math.round(cis.p * 100) + ' %',
        saliendo: 'Descarga terminada · camiones de salida' }[cis.fase];
    var t = $('sat-cam-txt');
    t.textContent = texto;
    if (A) { t.setAttribute('x', G.via + 16); t.setAttribute('y', Math.min(G.H - 12, Math.max(r.y + r.h + 30, u + 20))); t.setAttribute('text-anchor', 'start'); }
    else { t.setAttribute('x', Math.min(G.W - 12, Math.max(cerca + 20, u + 40))); t.setAttribute('y', G.via - 16); t.setAttribute('text-anchor', 'start'); }
    if (!A && Number(t.getAttribute('x')) > G.W - 210) t.setAttribute('x', G.W - 210);
    t.setAttribute('y', A ? t.getAttribute('y') : G.via - 20);
  }

  function aplicarModo() {
    var sateliteActivo = st.modo === 'satelite';
    document.querySelectorAll('[data-modo]').forEach(function (b) { b.setAttribute('aria-pressed', String(b.dataset.modo === st.modo)); });
    $('satelite').hidden = !sateliteActivo;
    $('linea').classList.toggle('modo-satelite', sateliteActivo);
    $('leyenda-ayuda').textContent = sateliteActivo
      ? 'Arrastra la barra roja para ver el campo a cualquier hora. Toca un lote para ver su diagnóstico.'
      : 'Arrastra la barra roja para revisar cualquier hora del día.';
  }

  function pintarCampos() {
    if (!st.estado) return;
    var lotes = lotesVista();
    pintarCabecera();
    pintarKpis(lotes);
    pintarControles();
    pintarDias();
    pintarLinea();
    if (st.modo === 'satelite') pintarSatelite(lotes);
    pintarLotes(lotes);
    pintarEventos();
    pintarDetalle(lotes);
  }

  // ---------- pintado: Usuarios ----------
  function pintarUsuarios(u) {
    st.usuarios = u;
    $('insignia-usuarios').textContent = u.total;
    $('total-usuarios').textContent = u.total;
    $('usuarios').innerHTML = u.usuarios.length ? u.usuarios.map(function (x) {
      return '<div class="item"><div class="item-col"><b>' + esc(x.email) + '</b><span class="suave pequeno">Registrado el ' +
        esc(new Date(x.creado).toLocaleString('es-PE', { dateStyle: 'medium', timeStyle: 'short' })) + '</span></div></div>';
    }).join('') : '<p class="suave">Todavía no hay usuarios. Los avisos se activan con el primer registro.</p>';
  }

  function pintarAvisos(a) {
    $('estado-correo').textContent = a.correo_configurado
      ? 'Los correos se envían de verdad a los usuarios registrados.'
      : 'El envío de correos aún no está configurado en el servidor: los avisos quedan registrados aquí.';
    $('envios').innerHTML = a.envios.length ? a.envios.map(function (e) {
      var ok = /^enviado a (\d+) de \1$/.test(e.estado);
      return '<div class="item"><div class="item-col"><b>' + esc(e.asunto) + '</b><span class="suave pequeno">' + esc(e.hora) +
        ' · ' + e.destinatarios + (e.destinatarios === 1 ? ' destinatario' : ' destinatarios') + '</span></div>' +
        '<span class="estado-envio" style="color:' + (ok ? '#7FE0A6' : (/enviando/.test(e.estado) ? '#8CCBFF' : '#F5C060')) + '">' + esc(e.estado) + '</span></div>';
    }).join('') : '<p class="suave">Aún no se envió ningún aviso.</p>';
    var ultimo = a.ultimo;
    if (!ultimo && st.estado) {
      var peor = st.estado.lotes.reduce(function (x, l) { return l.probabilidad > x.probabilidad ? l : x; });
      ultimo = { asunto: peor.nombre + ' (' + peor.cultivo + ' ' + peor.variedad + ') necesita riego',
        cuerpo: 'A las ' + st.estado.hora + ' el ' + peor.nombre + ' (' + peor.cultivo + ' ' + peor.variedad + ', ' + peor.ha + ' ha) necesita riego. Agua recomendada: ' + Math.round(peor.agua_m3) + ' m³.' };
    }
    if (ultimo) { $('correo-asunto').textContent = ultimo.asunto; $('correo-texto').textContent = ultimo.cuerpo; }
  }

  function actualizarUsuarios() {
    return Promise.all([api('GET', '/api/usuarios').then(pintarUsuarios), api('GET', '/api/avisos').then(pintarAvisos)]).catch(function () {});
  }

  // ---------- pintado: Dev ----------
  function chip(estado) {
    var c = estado === 'Óptimo' ? 'ok' : (estado === 'Vigilar' ? 'vigilar' : 'riego');
    return '<span class="chip e-' + c + '">' + estado + '</span>';
  }

  function pintarDev(m) {
    var kpis = [
      ['Predicciones hoy', num(m.predicciones_hoy)],
      ['Latencia media', (m.latencia_media_ms == null ? '-' : num(m.latencia_media_ms, 1)) + ' <small>ms</small>'],
      ['Diagnósticos de riego', num(m.pct_riego, 1) + ' <small>%</small>'],
      ['Alertas enviadas hoy', String(m.alertas_hoy)]
    ];
    $('kpis-dev').innerHTML = kpis.map(function (k) {
      return '<div class="kpi"><span class="kpi-titulo">' + k[0] + '</span><span class="kpi-valor">' + k[1] + '</span></div>';
    }).join('');

    $('tabla-drift').innerHTML = '<thead><tr><th>Variable</th><th class="num">Media entrenamiento</th><th class="num">Media hoy</th>' +
      '<th>Desplazamiento</th><th class="num">PSI</th><th class="num">Fuera de rango</th><th>Estado</th></tr></thead><tbody>' +
      m.drift.map(function (d) {
        var c = d.estado === 'Óptimo' ? '#2F8F5B' : (d.estado === 'Vigilar' ? '#C98A1E' : '#D9534A');
        return '<tr><td>' + esc(d.variable) + '</td><td class="num">' + num(d.media_entrenamiento, 1) + '</td><td class="num">' +
          num(d.media_hoy, 1) + '</td><td><div style="display:flex;align-items:center;gap:8px"><div class="pista" style="flex:1;min-width:60px">' +
          '<div class="relleno" style="background:' + c + ';width:' + Math.min(100, d.desplazamiento / 1.5 * 100) + '%"></div></div><span class="mono">' +
          d.desplazamiento.toFixed(2) + '</span></div></td><td class="num">' + d.psi.toFixed(2) + '</td><td class="num">' +
          num(d.fuera_de_rango_pct, 1) + ' %</td><td>' + chip(d.estado) + '</td></tr>';
      }).join('') + '</tbody>';

    var max = Math.max.apply(null, m.histograma.concat([1]));
    $('histograma').innerHTML = m.histograma.map(function (c, b) {
      return '<div title="' + (b / 10).toFixed(1) + '–' + ((b + 1) / 10).toFixed(1) + ': ' + c + '" style="height:' +
        Math.max(2, Math.round(c / max * 140)) + 'px;background:' + (b >= 5 ? '#D9534A' : '#2F8F5B') + '"></div>';
    }).join('');

    var mod = m.modelo, filas = [];
    [['suelo', 'Modelo de suelo'], ['ambiental', 'Modelo ambiental']].forEach(function (par) {
      var r = mod[par[0]], t = r.test, cm = r.matriz_confusion, h = r.mejores_hiperparametros;
      filas.push('<div class="item"><div class="item-col"><b>' + par[1] + ' · peso ' + Math.round(mod.combinacion['peso_' + par[0]] * 100) +
        ' %</b><span class="suave pequeno">' + Object.keys(NOMBRES_METRICA).map(function (k) { return NOMBRES_METRICA[k] + ' ' + t[k].toFixed(3); }).join(' · ') +
        '</span><span class="suave pequeno">Prueba: ' + num(r.n_test) + ' casos · VP ' + cm.TP + ' · VN ' + cm.TN + ' · FP ' + cm.FP + ' · FN ' + cm.FN +
        '</span><span class="suave pequeno mono">' + h.n_estimators + ' árboles · max_depth ' + h.max_depth + ' · min_samples_leaf ' + h.min_samples_leaf +
        ' · class_weight ' + h.class_weight + '</span></div></div>');
    });
    filas.push('<div class="item"><span>Combinación</span><span class="mono">0.6·suelo + 0.4·ambiental ≥ ' + mod.combinacion.umbral + '</span></div>');
    filas.push('<div class="item"><span>Versión de scikit-learn</span><span class="mono">' + esc(mod.version_sklearn) + '</span></div>');
    $('ficha').innerHTML = filas.join('');
    var rs = mod.suelo.regla_umbral, ra = mod.ambiental.regla_umbral;
    $('nota-regla').textContent = 'Limitación: una sola regla de umbral ya clasifica perfecto (' + rs.variable + ' ≤ ' + rs.umbral +
      ' en suelo; ' + ra.variable + ' ≤ ' + ra.umbral + ' en ambiente). Las métricas de 1.0 reflejan datos muy separables, no un modelo infalible.';

    $('tabla-api').innerHTML = '<thead><tr><th>Hora</th><th>Lote</th><th>Entrada</th><th class="num">p</th><th>Salida</th><th class="num">ms</th></tr></thead><tbody>' +
      m.registro_api.map(function (r) {
        var c = r.salida === 'regar' ? '#FF9A8C' : (r.salida === 'regando' ? '#8CCBFF' : '#7FE0A6');
        return '<tr><td>' + esc(r.hora) + '</td><td>' + esc(r.lote) + '</td><td>' + esc(r.entrada) + '</td><td class="num">' +
          r.p.toFixed(3) + '</td><td style="color:' + c + '">' + esc(r.salida) + '</td><td class="num">' + r.latencia_ms.toFixed(2) + '</td></tr>';
      }).join('') + '</tbody>';
  }

  function actualizarDev() { return api('GET', '/api/monitoreo').then(pintarDev).catch(function () {}); }

  // ---------- pintado: Trazabilidad ----------
  var NIVEL = {
    ok: { clase: 'e-ok', texto: 'A tiempo' },
    amarillo: { clase: 'e-vigilar', texto: 'Pasó el amarillo' },
    rojo: { clase: 'e-riego', texto: 'Pasó el rojo' }
  };
  var TRAZA_MIN = 300, TRAZA_MAX = 1140;   // la barra cubre de 05:00 a 19:00, cuando hay cosecha
  st.traza = { dia: null, minuto: null, datos: null, codigo: null, pedido: 0, ciclo: 0 };

  function trazaEnVivo() { return st.traza.dia === null && st.traza.minuto === null; }
  function chipNivel(n) { var x = NIVEL[n] || NIVEL.ok; return '<span class="chip ' + x.clase + '">' + x.texto + '</span>'; }
  function viajeCorto(codigo) { return codigo.slice(10); }   // V20261221-A1-03 -> A1-03

  function rutaTraza() {
    var p = [];
    if (st.traza.dia) p.push('fecha=' + st.traza.dia);
    if (st.traza.minuto !== null) p.push('minuto=' + st.traza.minuto);
    return '/api/trazabilidad' + (p.length ? '?' + p.join('&') : '');
  }

  function actualizarTraza() {
    var pedido = ++st.traza.pedido;
    return api('GET', rutaTraza()).then(function (d) {
      if (pedido !== st.traza.pedido) return;   // ya se pidió otra hora o día
      st.traza.datos = d;
      pintarInsigniaTraza(d);
      if (st.tab === 'trazabilidad') pintarTraza(d);
    }).catch(function (err) { if (st.tab === 'trazabilidad') mostrarAviso(err.message); });
  }

  function pintarInsigniaTraza(d) {
    if (!d.en_vivo) return;
    var n = d.kpis.en_rojo_ahora;
    $('insignia-traza').textContent = n;
    $('insignia-traza').hidden = !n;
  }

  function pintarSelectorTraza(d) {
    var dias = st.dias.length ? st.dias.slice().reverse() : [{ fecha: d.fecha, etiqueta: d.fecha_etiqueta }];
    var opciones = dias.map(function (x) { return '<option value="' + esc(x.fecha) + '">' + esc(x.etiqueta) + '</option>'; }).join('');
    var sel = $('traza-dia');
    if (sel.dataset.clave !== opciones) { sel.innerHTML = opciones; sel.dataset.clave = opciones; }
    sel.value = d.fecha;
    if (document.activeElement !== $('traza-barra')) $('traza-barra').value = Math.max(TRAZA_MIN, Math.min(TRAZA_MAX, d.minuto));
    $('traza-hora').textContent = d.hora + (d.en_vivo ? ' · en vivo' : '');
    $('traza-vivo').disabled = d.en_vivo;
    $('tablero-nota').textContent = (d.en_vivo ? 'En vivo, ' : d.fecha_etiqueta + ', ') + 'a las ' + d.hora;
  }

  function tarjetaViaje(r) {
    var x = NIVEL[r.nivel_etapa];
    var ancho = Math.min(100, r.minutos / r.rojo * 100), marca = r.amarillo / r.rojo * 100;
    return '<button type="button" class="viaje ' + x.clase + '" data-codigo="' + esc(r.codigo) + '">' +
      '<span class="viaje-cab"><b>Viaje ' + esc(viajeCorto(r.codigo)) + '</b><span class="mono">' + r.minutos + ' min</span></span>' +
      '<span class="suave pequeno">' + esc(r.variedad) + ' · ' + r.jabas + ' jabas · ' + esc(r.placa) + '</span>' +
      '<span class="pista pista-limite" aria-hidden="true"><span class="relleno" style="width:' + ancho.toFixed(1) + '%"></span>' +
      '<i style="left:' + marca.toFixed(1) + '%"></i></span>' +
      '<span class="viaje-pie pequeno"><b>' + x.texto + '</b><span class="suave">límite ' + r.amarillo + ' / ' + r.rojo + ' min</span></span>' +
      '</button>';
  }

  function pintarTraza(d) {
    pintarSelectorTraza(d);
    var k = d.kpis;
    var kpis = [
      ['Viajes en camino', k.viajes_en_curso + ' <small>· ' + (k.en_rojo_ahora
        ? '<span style="color:#FF9A8C">' + k.en_rojo_ahora + ' en rojo</span>' : '0 en rojo') + '</small>'],
      ['Jabas cosechadas', num(k.jabas) + ' <small>' + num(k.kg) + ' kg</small>'],
      ['Alertas rojas', '<span style="color:' + (k.alertas_rojas ? '#FF9A8C' : '#7FE0A6') + '">' + k.alertas_rojas + '</span> <small>· ' +
        k.alertas_amarillas + ' amarillas</small>'],
      ['Merma estimada', num(k.merma_pct, 2) + ' <small>% · ' + num(k.kg_perdidos, 1) + ' kg</small>'],
      ['Llegaron a tiempo', k.a_tiempo_pct === null ? '-' : num(k.a_tiempo_pct) + ' <small>% de ' + k.viajes_en_planta + '</small>'],
      ['Cosecha a planta, promedio', k.tiempo_promedio_min === null ? '-' : num(k.tiempo_promedio_min) + ' <small>min</small>']
    ];
    $('kpis-traza').innerHTML = kpis.map(function (x) {
      return '<div class="kpi"><span class="kpi-titulo">' + x[0] + '</span><span class="kpi-valor">' + x[1] + '</span></div>';
    }).join('');

    $('tablero').innerHTML = d.etapas.map(function (et) {
      var lista = d.columnas[et.id];
      return '<div class="columna-etapa"><div class="etapa-cab"><b>' + esc(et.nombre) + ' <span class="cuenta">' + lista.length + '</span></b>' +
        '<span class="suave pequeno">' + esc(et.desde) + ' → ' + esc(et.hasta) + '</span>' +
        '<span class="suave pequeno">Límite ' + et.amarillo + ' / ' + et.rojo + ' min</span></div>' +
        (lista.length ? lista.map(tarjetaViaje).join('') : '<p class="suave pequeno vacio">Sin viajes en esta etapa.</p>') + '</div>';
    }).join('');

    $('alertas-traza').innerHTML = d.alertas.length ? d.alertas.slice(0, 40).map(function (a) {
      return '<button type="button" class="evento" data-codigo="' + esc(a.viaje) + '"><i style="background:' +
        (a.nivel === 'rojo' ? '#FF7A6B' : '#F2B54A') + '"></i><span class="mono">' + a.hora + '</span><span>' + esc(a.texto) +
        '<small class="suave">' + (a.resuelta ? 'Salió de la etapa a las ' + a.resuelta_hora : 'Sigue en la etapa') + '</small></span></button>';
    }).join('') : '<p class="suave">Sin alertas hasta esta hora.</p>';

    $('tabla-tiempos').innerHTML = '<thead><tr><th>Etapa</th><th>Tramo</th><th class="num">Límite</th><th class="num">Viajes</th>' +
      '<th class="num">Promedio</th><th class="num">Máximo</th><th class="num">Quedaron en amarillo</th><th class="num">Pasaron el rojo</th></tr></thead><tbody>' +
      d.tiempos.map(function (t, i) {
        var et = d.etapas[i];
        return '<tr><td>' + esc(t.nombre) + '</td><td class="suave">' + esc(et.desde + ' → ' + et.hasta) + '</td><td class="num">' +
          t.amarillo + ' / ' + t.rojo + ' min</td><td class="num">' + t.viajes + '</td><td class="num">' +
          (t.promedio === null ? '-' : num(t.promedio, 1) + ' min') + '</td><td class="num">' + (t.maximo === null ? '-' : t.maximo + ' min') +
          '</td><td class="num">' + t.sobre_amarillo + '</td><td class="num"' + (t.sobre_rojo ? ' style="color:#FF9A8C"' : '') + '>' +
          t.sobre_rojo + '</td></tr>';
      }).join('') + '</tbody>';

    $('tabla-viajes').innerHTML = '<thead><tr><th class="num">N°</th><th>Viaje</th><th>Lote</th><th>Placa</th><th class="num">Jabas</th>' +
      '<th>Cosecha</th><th>Dónde está</th><th class="num">Tiempo</th><th class="num">Merma</th><th>Estado</th></tr></thead><tbody>' +
      (d.viajes.length ? d.viajes.map(function (r) {
        var donde = r.etapa === 'planta' ? 'En planta desde ' + r.llegada : r.etapa_nombre + ' · ' + r.minutos + ' min';
        return '<tr><td class="num">' + r.n + '</td><td><button type="button" class="enlace mono" data-codigo="' + esc(r.codigo) + '">' +
          esc(r.codigo) + '</button></td><td>' + esc(r.lote + ' · ' + r.variedad) + '</td><td class="mono">' + esc(r.placa) +
          '</td><td class="num">' + r.jabas + '</td><td class="mono">' + r.cosecha + '</td><td>' + esc(donde) + '</td><td class="num">' +
          r.total_min + ' min</td><td class="num">' + num(r.merma_pct, 2) + ' %</td><td>' + chipNivel(r.nivel) + '</td></tr>';
      }).join('') : '<tr><td colspan="10" class="suave">Todavía no se cosecha ningún viaje a esta hora.</td></tr>') + '</tbody>';
    $('viajes-nota').textContent = d.viajes.length + ' de ' + k.viajes_dia + ' viajes del día, el más reciente arriba';

    var v = d.viajes[d.viajes.length > 2 ? 2 : 0];
    $('ejemplos-codigo').innerHTML = v ? 'Ejemplos: <span class="mono">' + esc(v.codigo) + '</span> · <span class="mono">' + esc(v.pallet) +
      '</span> · <span class="mono">' + esc(v.placa) + '</span> · QR de jaba <span class="mono">J' + esc(v.codigo.slice(1, 9) + v.lote + v.codigo.slice(-2)) +
      '01</span>' : '';
  }

  function lineaTiempo(v) {
    var filas = [];
    v.marcajes.forEach(function (mk, i) {
      filas.push('<li class="paso' + (mk.hecho ? ' hecho' : '') + '"><span class="mono paso-hora">' + (mk.hora || '--:--') + '</span><b>' + esc(mk.nombre) + '</b></li>');
      if (i === 4) return;
      var et = v.etapas[i];
      var dur = et.estado === 'pendiente' ? 'pendiente' : et.minutos + ' min' + (et.estado === 'en curso' ? ' y sigue' : '');
      filas.push('<li class="tramo' + (et.nivel ? ' ' + NIVEL[et.nivel].clase : '') + '"><span>' + esc(et.nombre) + ': <b>' + dur + '</b>' +
        (et.nivel ? ' ' + chipNivel(et.nivel) : '') + '<small class="suave">Límite ' + et.amarillo + ' / ' + et.rojo + ' min · ' +
        num(et.temperatura, 1) + ' °C, ' + et.humedad + ' % de humedad, VPD ' + num(et.vpd, 2) + ' kPa</small></span></li>');
    });
    return '<ol class="pasos">' + filas.join('') + '</ol><p class="pequeno">Merma estimada: <b>' + num(v.merma_pct, 2) + ' %</b> (' +
      num(v.merma_kg, 2) + ' kg de ' + num(v.kg, 1) + ' kg). Jabas <span class="mono">' + esc(v.qr_desde) + '</span> a <span class="mono">' +
      esc(v.qr_hasta) + '</span> · pallet <span class="mono">' + esc(v.pallet) + '</span> · placa <span class="mono">' + esc(v.placa) + '</span></p>';
  }

  function pintarResultado(r, silencioso) {
    var abiertos = [].slice.call($('resultado').querySelectorAll('details[open]')).map(function (x) { return x.dataset.codigo; });
    var cab = '';
    if (r.tipo === 'jaba') {
      cab = '<p class="pequeno">Jaba ' + r.jaba.numero + ' de ' + r.jaba.de + ' (' + num(r.jaba.kg, 1) + ' kg) · QR <span class="mono">' + esc(r.jaba.qr) + '</span></p>';
    } else if (r.tipo === 'placa') {
      cab = '<p class="pequeno">' + r.viajes.length + (r.viajes.length === 1 ? ' viaje' : ' viajes') + ' de la placa <span class="mono">' +
        esc(r.codigo) + '</span> el ' + esc(r.fecha_etiqueta) + '.</p>';
    }
    $('resultado').innerHTML = cab + r.viajes.map(function (v, i) {
      var abierto = silencioso && abiertos.length ? abiertos.indexOf(v.codigo) >= 0 : i === 0;
      var donde = v.etapa === 'planta' ? 'en planta desde ' + v.llegada : v.etapa_nombre.toLowerCase() + ', ' + v.minutos + ' min';
      return '<details class="recorrido" data-codigo="' + esc(v.codigo) + '"' + (abierto ? ' open' : '') + '><summary><b class="mono">' +
        esc(v.codigo) + '</b><span class="suave pequeno">' + esc(v.lote_nombre + ' · ' + v.variedad) + ' · ' + v.jabas + ' jabas · ' +
        esc(donde) + '</span>' + chipNivel(v.nivel) + '</summary>' + lineaTiempo(v) + '</details>';
    }).join('');
  }

  function buscarCodigo(codigo, desplazar, silencioso) {
    var d = st.traza.datos, p = ['codigo=' + encodeURIComponent(codigo)];
    if (d && !d.en_vivo) p.push('fecha=' + d.fecha, 'minuto=' + d.minuto);
    return api('GET', '/api/trazabilidad/buscar?' + p.join('&')).then(function (r) {
      st.traza.codigo = codigo;
      if (!silencioso) mensaje('msg-buscar', '', true);
      pintarResultado(r, silencioso);
      if (desplazar) $('t-buscar').scrollIntoView({ behavior: 'smooth', block: 'start' });
    }).catch(function (err) {
      if (silencioso) return;
      st.traza.codigo = null;
      $('resultado').innerHTML = '';
      mensaje('msg-buscar', err.message, false);
    });
  }

  // ---------- sondeo del estado ----------
  function actualizarEstado() {
    return api('GET', '/api/estado').then(function (e) {
      var cambioDia = st.estado && st.estado.fecha !== e.fecha;
      st.estado = e;
      if (cambioDia || !st.dias.length) cargarDias();
      if (st.avisoVisto === null) st.avisoVisto = e.aviso_id;
      else if (e.aviso_id !== st.avisoVisto) { st.avisoVisto = e.aviso_id; mostrarAviso(e.aviso); }
      if (st.tab === 'campos') pintarCampos();
    }).catch(function () {
      $('estado-vivo').textContent = 'SIN CONEXIÓN';
    });
  }

  function controlar(cuerpo) {
    return api('POST', '/api/simulacion', cuerpo).then(function (e) { st.estado = e; pintarCampos(); }).catch(function (err) { mostrarAviso(err.message); });
  }

  function irA(fecha, minuto) {
    st.dia = fecha === hoy() ? null : fecha;
    var f = fecha;
    if (fecha === hoy() && (minuto === null || minuto >= st.estado.minuto - 9)) { st.vista = null; pintarCampos(); return; }
    st.vista = minuto === null ? null : Math.min(1430, Math.floor(minuto / 10) * 10);
    pintarCampos();
    cargarDia(f).then(pintarCampos).catch(function (err) { mostrarAviso(err.message); });
  }

  // ---------- eventos de la interfaz ----------
  document.querySelector('.pestanas').addEventListener('click', function (ev) {
    var b = ev.target.closest('[data-tab]');
    if (!b) return;
    st.tab = b.dataset.tab;
    document.querySelectorAll('[data-tab]').forEach(function (x) { x.setAttribute('aria-pressed', String(x === b)); });
    ['campos', 'trazabilidad', 'usuarios', 'dev'].forEach(function (t) { $('vista-' + t).hidden = t !== st.tab; });
    if (st.tab === 'campos') pintarCampos();
    if (st.tab === 'trazabilidad') {
      if (st.traza.datos) pintarTraza(st.traza.datos);
      actualizarTraza();
    }
    if (st.tab === 'usuarios') actualizarUsuarios();
    if (st.tab === 'dev') actualizarDev();
  });

  $('aviso-cerrar').addEventListener('click', function () { $('aviso').hidden = true; });
  $('btn-play').addEventListener('click', function () { controlar({ corriendo: !st.estado.corriendo }); });
  $('btn-auto').addEventListener('click', function () { controlar({ auto: !st.estado.auto }); });
  $('btn-vivo').addEventListener('click', function () { st.dia = null; st.vista = null; pintarCampos(); });
  $('velocidades').addEventListener('click', function (ev) {
    var b = ev.target.closest('[data-vel]');
    if (b) controlar({ velocidad: Number(b.dataset.vel) });
  });
  function menuDias(abrir) {
    $('dias').hidden = !abrir;
    $('btn-dia').setAttribute('aria-expanded', String(abrir));
    if (abrir) {
      var sel = $('dias').querySelector('[aria-selected="true"]') || $('dias').querySelector('[data-dia]');
      if (sel) { sel.scrollIntoView({ block: 'nearest' }); sel.focus(); }
    }
  }
  $('btn-dia').addEventListener('click', function () { menuDias($('dias').hidden); });
  $('dias').addEventListener('click', function (ev) {
    var b = ev.target.closest('[data-dia]');
    if (!b) return;
    menuDias(false);
    $('btn-dia').focus();
    irA(b.dataset.dia, b.dataset.dia === hoy() ? null : 1430);
  });
  $('dias').addEventListener('keydown', function (ev) {
    var items = [].slice.call($('dias').querySelectorAll('[data-dia]')), i = items.indexOf(document.activeElement);
    if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
      ev.preventDefault();
      var j = Math.max(0, Math.min(items.length - 1, i + (ev.key === 'ArrowDown' ? 1 : -1)));
      if (items[j]) items[j].focus();
    }
  });
  document.addEventListener('click', function (ev) {
    if (!$('dias').hidden && !ev.target.closest('#selector-dia')) menuDias(false);
  });
  document.addEventListener('keydown', function (ev) {
    if (ev.key === 'Escape' && !$('dias').hidden) { menuDias(false); $('btn-dia').focus(); }
  });

  $('barra').addEventListener('input', function (ev) {
    var v = Number(ev.target.value);
    if (esHoy()) {
      v = Math.min(v, st.estado.minuto);
      irA(hoy(), v);
    } else {
      st.vista = Math.min(1430, Math.floor(v / 10) * 10);
      pintarCampos();
    }
  });

  $('lotes').addEventListener('click', function (ev) {
    var r = ev.target.closest('[data-regar]');
    if (r) { regar(r.dataset.regar); return; }
    var s = ev.target.closest('[data-sel]');
    if (s) {
      st.sel = Number(s.dataset.sel);
      pintarCampos();
      $('detalle').scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  });

  $('eventos').addEventListener('click', function (ev) {
    var b = ev.target.closest('[data-min]');
    if (!b) return;
    if (Number(b.dataset.lote) >= 0) st.sel = Number(b.dataset.lote);
    irA(fechaVista(), Number(b.dataset.min));
  });

  $('btn-regar-detalle').addEventListener('click', function () { regar(st.estado.lotes[st.sel].id); });

  function regar(id) {
    api('POST', '/api/lotes/' + id + '/regar').then(function (e) { st.estado = e; pintarCampos(); })
      .catch(function (err) { mostrarAviso(err.message); });
  }

  var deslizadores = $('deslizadores');
  deslizadores.addEventListener('input', function (ev) {
    var clave = ev.target.dataset.var;
    if (!clave) return;
    st.arrastrando = clave;
    var v = VARIABLES.filter(function (x) { return x.clave === clave; })[0];
    $('vv-' + clave).textContent = v.fmt(ev.target.value);
  });
  deslizadores.addEventListener('change', function (ev) {
    var clave = ev.target.dataset.var;
    if (!clave || !enVivo()) return;
    var cuerpo = {};
    cuerpo[clave] = Number(ev.target.value);
    api('PATCH', '/api/lotes/' + st.estado.lotes[st.sel].id, cuerpo)
      .then(function (e) { st.arrastrando = null; st.estado = e; pintarCampos(); })
      .catch(function (err) { st.arrastrando = null; mostrarAviso(err.message); });
  });

  function mensaje(id, texto, ok) {
    var el = $(id);
    el.textContent = texto;
    el.className = 'mensaje ' + (ok ? 'ok' : 'error');
  }

  $('form-registro').addEventListener('submit', function (ev) {
    ev.preventDefault();
    var email = $('email').value.trim();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email)) { mensaje('msg-registro', 'Escribe un correo válido, por ejemplo nombre@gmail.com.', false); return; }
    api('POST', '/api/usuarios', { email: email }).then(function (r) {
      $('email').value = '';
      mensaje('msg-registro', r.mensaje, true);
      actualizarUsuarios();
    }).catch(function (err) { mensaje('msg-registro', err.message, false); });
  });

  $('form-baja').addEventListener('submit', function (ev) {
    ev.preventDefault();
    var email = $('email-baja').value.trim();
    if (!email) { mensaje('msg-baja', 'Escribe el correo que registraste.', false); return; }
    api('DELETE', '/api/usuarios', { email: email }).then(function (r) {
      $('email-baja').value = '';
      mensaje('msg-baja', r.mensaje, true);
      actualizarUsuarios();
    }).catch(function (err) { mensaje('msg-baja', err.message, false); });
  });

  $('btn-prueba').addEventListener('click', function () {
    api('POST', '/api/avisos/prueba').then(function (r) { mensaje('msg-prueba', r.mensaje, true); actualizarUsuarios(); })
      .catch(function (err) { mensaje('msg-prueba', err.message, false); });
  });

  $('traza-dia').addEventListener('change', function (ev) {
    st.traza.dia = ev.target.value === hoy() ? null : ev.target.value;
    st.traza.minuto = null;
    actualizarTraza();
  });
  var esperaTraza = null;
  $('traza-barra').addEventListener('input', function (ev) {
    var d = st.traza.datos;
    if (!d) return;
    var v = Number(ev.target.value), esHoyTraza = d.fecha === hoy();
    st.traza.dia = esHoyTraza ? null : d.fecha;
    st.traza.minuto = esHoyTraza && v >= d.minuto_maximo ? null : v;
    $('traza-hora').textContent = hm(st.traza.minuto === null ? d.minuto_maximo : v) + (st.traza.minuto === null ? ' · en vivo' : '');
    clearTimeout(esperaTraza);
    esperaTraza = setTimeout(actualizarTraza, 120);
  });
  $('traza-vivo').addEventListener('click', function () { st.traza.dia = null; st.traza.minuto = null; actualizarTraza(); });
  $('vista-trazabilidad').addEventListener('click', function (ev) {
    var b = ev.target.closest('[data-codigo]');
    if (!b || b.tagName === 'DETAILS') return;
    $('codigo').value = b.dataset.codigo;
    buscarCodigo(b.dataset.codigo, true);
  });
  $('form-buscar').addEventListener('submit', function (ev) {
    ev.preventDefault();
    var codigo = $('codigo').value.trim();
    if (!codigo) { mensaje('msg-buscar', 'Escribe un código para buscar.', false); return; }
    buscarCodigo(codigo, false);
  });

  $('modos').addEventListener('click', function (ev) {
    var b = ev.target.closest('[data-modo]');
    if (!b) return;
    st.modo = b.dataset.modo;
    try { localStorage.setItem('riegoia-modo', st.modo); } catch (e) {}
    aplicarModo();
    pintarCampos();
  });

  function elegirParcela(ev) {
    var p = ev.target.closest('[data-sel]');
    if (!p) return;
    if (ev.type === 'keydown' && ev.key !== 'Enter' && ev.key !== ' ') return;
    ev.preventDefault();
    st.sel = Number(p.dataset.sel);
    pintarCampos();
    $('detalle').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
  $('satelite').addEventListener('click', elegirParcela);
  $('satelite').addEventListener('keydown', elegirParcela);
  if (window.ResizeObserver) {
    new ResizeObserver(function () { if (st.estado && st.modo === 'satelite') { sat.clave = ''; pintarCampos(); } }).observe($('satelite'));
  }

  // ---------- arranque ----------
  aplicarModo();
  actualizarEstado().then(cargarDias).then(actualizarTraza);
  api('GET', '/api/usuarios').then(pintarUsuarios).catch(function () {});
  setInterval(actualizarEstado, 1000);
  setInterval(function () {
    if (document.hidden) return;
    if (st.tab === 'usuarios') actualizarUsuarios();
    if (st.tab === 'dev') actualizarDev();
    if (st.tab === 'trazabilidad') {
      if (trazaEnVivo()) {
        actualizarTraza();
        if (st.traza.codigo) buscarCodigo(st.traza.codigo, false, true);
      }
    } else if (++st.traza.ciclo % 5 === 0 && trazaEnVivo()) {
      actualizarTraza();   // mantiene al día la insignia de viajes en rojo
    }
  }, 3000);
})();
