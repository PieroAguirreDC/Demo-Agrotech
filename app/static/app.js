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
    { clave: 'water_level', etiqueta: 'Nivel del tanque', min: 0, max: 100, paso: 1, fmt: function (v) { return Math.round(v) + ' %'; } },
    { clave: 'N', etiqueta: 'Nitrógeno (N)', min: 0, max: 255, paso: 1, fmt: function (v) { return String(Math.round(v)); } }
  ];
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
    usuarios: null
  };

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
      id: meta.id, nombre: meta.nombre, cultivo: meta.cultivo, ha: meta.ha,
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
    $('t-camara').textContent = esHoy() ? 'Actividad de hoy en los cultivos' : 'Actividad del ' + dia;
  }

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
    $('kpis').innerHTML = kpis.map(function (k) {
      return '<div class="kpi"><span class="kpi-titulo">' + k[0] + '</span><span class="kpi-valor">' + k[1] + '</span></div>';
    }).join('');
  }

  function pintarControles() {
    var e = st.estado, vivo = enVivo();
    var play = $('btn-play');
    play.textContent = e.corriendo ? 'Pausar' : 'Reanudar';
    play.setAttribute('aria-label', e.corriendo ? 'Pausar simulación' : 'Reanudar simulación');
    var vel = e.velocidades.map(function (v) {
      return '<button type="button" data-vel="' + v + '" aria-pressed="' + (v === e.velocidad) + '">' + v + '×</button>';
    }).join('');
    if ($('velocidades').innerHTML !== vel) $('velocidades').innerHTML = vel;
    $('btn-vivo').disabled = vivo;
    $('btn-auto').setAttribute('aria-pressed', String(e.auto));
    $('btn-auto').textContent = 'Riego automático: ' + (e.auto ? 'activado' : 'apagado');
  }

  function pintarDias() {
    if (!st.estado) return;
    var actual = fechaVista();
    var html = st.dias.slice().reverse().map(function (d) {
      return '<button type="button" data-dia="' + d.fecha + '" aria-pressed="' + (d.fecha === actual) + '"><b>' +
        esc(d.en_vivo ? 'Hoy' : d.etiqueta) + '</b><small>' + (d.en_vivo ? 'en vivo' : 'archivo') + '</small></button>';
    }).join('');
    if ($('dias').innerHTML !== html) $('dias').innerHTML = html;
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
        (ev.tipo === 'riego' ? '#5AB0F0' : '#FF7A6B') + '"></i>';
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
        esc(l.cultivo) + ' · ' + l.ha + ' ha</span></div><span class="chip">' + e.etiqueta + '</span></div>' +
        '<div class="lote-prob"><b>' + pct(l.probabilidad) + '</b><span class="suave pequeno">probabilidad de riego</span></div>' +
        '<div><div class="fila-barra"><span class="suave">Humedad del suelo</span><b>' + Math.round(l.soil_moisture) + '</b></div>' +
        '<div class="pista"><div class="relleno" style="width:' + ancho + '%"></div></div></div>' +
        '<div class="mini"><div><small>Temp.</small><b>' + num(l.temperature, 1) + ' °C</b></div><div><small>Hum. aire</small><b>' +
        Math.round(l.air_humidity) + ' %</b></div><div><small>Tanque</small><b>' + Math.round(l.water_level) + ' %</b></div></div>' +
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
        (ev.tipo === 'riego' ? '#5AB0F0' : '#FF7A6B') + '"></i><span class="mono">' + esc(ev.hora) + '</span><span>' + esc(ev.texto) + '</span></button>';
    }).join('') : '<p class="suave pequeno">Sin eventos hasta esta hora.</p>';
  }

  function pintarDetalle(lotes) {
    var l = lotes[st.sel], vivo = enVivo(), e = ESTILO[l.estado];
    $('t-detalle').textContent = l.nombre + ' · ' + l.cultivo;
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

  function pintarCampos() {
    if (!st.estado) return;
    var lotes = lotesVista();
    pintarCabecera();
    pintarKpis(lotes);
    pintarControles();
    pintarDias();
    pintarLinea();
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
      ultimo = { asunto: peor.nombre + ' (' + peor.cultivo + ') necesita riego',
        cuerpo: 'A las ' + st.estado.hora + ' el ' + peor.nombre + ' (' + peor.cultivo + ', ' + peor.ha + ' ha) necesita riego. Agua recomendada: ' + Math.round(peor.agua_m3) + ' m³.' };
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
    ['campos', 'usuarios', 'dev'].forEach(function (t) { $('vista-' + t).hidden = t !== st.tab; });
    if (st.tab === 'campos') pintarCampos();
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
  $('dias').addEventListener('click', function (ev) {
    var b = ev.target.closest('[data-dia]');
    if (b) irA(b.dataset.dia, b.dataset.dia === hoy() ? null : 1430);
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
    st.sel = Number(b.dataset.lote);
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

  // ---------- arranque ----------
  actualizarEstado().then(cargarDias);
  api('GET', '/api/usuarios').then(pintarUsuarios).catch(function () {});
  setInterval(actualizarEstado, 1000);
  setInterval(function () {
    if (document.hidden) return;
    if (st.tab === 'usuarios') actualizarUsuarios();
    if (st.tab === 'dev') actualizarDev();
  }, 3000);
})();
