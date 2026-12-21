"""Pruebas de la API de RiegoIA (se ejecutan con: pytest)."""
import os
import tempfile

import pytest

_tmp = tempfile.mkdtemp()
# Base de datos temporal (RIEGOIA_TEST_DB permite probar contra PostgreSQL)
os.environ['DATABASE_URL'] = os.environ.get('RIEGOIA_TEST_DB') or 'sqlite:///' + os.path.join(_tmp, 'pruebas.db')
os.environ['RIEGOIA_SIMULACION'] = '0'          # sin hilo de fondo: pruebas deterministas
os.environ.pop('BREVO_API_KEY', None)           # nunca enviar correos reales en las pruebas
os.environ.pop('EMAIL_FROM', None)

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

LECTURA_SECA = {'soil_moisture': 520, 'temperature': 31, 'air_humidity': 35, 'water_level': 80, 'N': 230, 'hora': 13}
LECTURA_HUMEDA = {'soil_moisture': 880, 'temperature': 20, 'air_humidity': 75, 'water_level': 90, 'N': 220, 'hora': 7}


def avanzar(granja, minutos):
    """Adelanta el reloj de la simulación (que normalmente sigue la hora de Lima) y la hace avanzar."""
    from datetime import date, datetime, timedelta
    from app.simulacion import LIMA
    t = datetime.combine(date.fromisoformat(granja.fecha), datetime.min.time(), LIMA) + timedelta(minutes=granja.minuto + minutos)
    granja.reloj = lambda: t
    granja.tick()


@pytest.fixture(scope='module')
def cliente():
    with TestClient(app) as c:
        yield c


# ---------- casos de la API del notebook ----------
def test_health(cliente):
    r = cliente.get('/health')
    assert r.status_code == 200
    assert r.json()['status'] == 'ok'


def test_predice_riego_con_suelo_seco(cliente):
    r = cliente.post('/api/predict', json=LECTURA_SECA)
    assert r.status_code == 200
    d = r.json()
    assert d['necesita_riego'] == 1
    assert d['recomendacion'] == 'ACTIVAR RIEGO'
    assert 0.5 <= d['probabilidad'] <= 1
    assert d['agua_m3'] > 0


def test_no_riega_con_suelo_humedo(cliente):
    r = cliente.post('/api/predict', json=LECTURA_HUMEDA)
    assert r.status_code == 200
    d = r.json()
    assert d['necesita_riego'] == 0
    assert d['recomendacion'] == 'NO REGAR'
    assert d['agua_m3'] == 0


def test_probabilidad_combina_ambos_modelos(cliente):
    d = cliente.post('/api/predict', json=LECTURA_SECA).json()
    assert d['probabilidad'] == pytest.approx(0.6 * d['prob_suelo'] + 0.4 * d['prob_ambiental'], abs=1e-3)


def test_agua_escala_con_el_area(cliente):
    a = cliente.post('/api/predict', json={**LECTURA_SECA, 'area_ha': 1}).json()
    b = cliente.post('/api/predict', json={**LECTURA_SECA, 'area_ha': 2}).json()
    assert b['agua_m3'] == pytest.approx(2 * a['agua_m3'], rel=1e-2)


def test_falta_una_variable(cliente):
    datos = dict(LECTURA_SECA)
    datos.pop('soil_moisture')
    r = cliente.post('/api/predict', json=datos)
    assert r.status_code == 400
    assert 'soil_moisture' in r.json()['error']


def test_valor_fuera_de_rango(cliente):
    r = cliente.post('/api/predict', json={**LECTURA_SECA, 'air_humidity': 150})
    assert r.status_code == 400


def test_valor_no_numerico(cliente):
    r = cliente.post('/api/predict', json={**LECTURA_SECA, 'temperature': 'caliente'})
    assert r.status_code == 400


def test_cuerpo_vacio(cliente):
    r = cliente.post('/api/predict', json={})
    assert r.status_code == 400


# ---------- simulación de los lotes ----------
def test_estado_tiene_seis_lotes(cliente):
    e = cliente.get('/api/estado').json()
    assert len(e['lotes']) == 6
    assert {l['estado'] for l in e['lotes']} <= {'ok', 'vigilar', 'riego', 'regando'}
    assert len(e['lineas']) == 6


def test_editar_lote_recalcula_diagnostico(cliente):
    e = cliente.patch('/api/lotes/A1', json={'soil_moisture': 450, 'air_humidity': 30}).json()
    a1 = e['lotes'][0]
    assert a1['soil_moisture'] == 450
    assert a1['estado'] in ('riego', 'regando')


def test_editar_valor_invalido(cliente):
    assert cliente.patch('/api/lotes/A1', json={'soil_moisture': 5000}).status_code == 400
    assert cliente.patch('/api/lotes/Z9', json={'soil_moisture': 500}).status_code == 404


def test_regar_lote(cliente):
    cliente.patch('/api/lotes/B1', json={'soil_moisture': 480})
    r = cliente.post('/api/lotes/B1/regar')
    assert r.status_code == 200
    b1 = r.json()['lotes'][2]
    assert b1['estado'] == 'regando' and b1['riego_restante'] > 0
    assert cliente.post('/api/lotes/B1/regar').status_code == 409


def test_control_de_simulacion(cliente):
    assert cliente.post('/api/simulacion', json={'corriendo': False}).json()['corriendo'] is False
    assert cliente.post('/api/simulacion', json={'corriendo': True}).json()['corriendo'] is True


def test_la_simulacion_sigue_la_fecha_de_lima(cliente):
    from datetime import datetime
    from app.simulacion import LIMA
    e = cliente.get('/api/estado').json()
    ahora = datetime.now(LIMA)
    assert e['fecha'] == ahora.date().isoformat()
    assert 0 <= ahora.hour * 60 + ahora.minute - e['minuto'] < 15


def test_dias_archivados(cliente):
    dias = cliente.get('/api/dias').json()
    assert len(dias) == 7
    assert dias[-1]['en_vivo']
    d = cliente.get('/api/dias/' + dias[0]['fecha']).json()
    assert len(d['instantaneas']) == 144
    assert any(e['tipo'] == 'riego' for e in d['eventos'])
    assert cliente.get('/api/dias/2001-01-01').status_code == 404


# ---------- usuarios y avisos ----------
def test_registro_y_baja_de_usuario(cliente):
    r = cliente.post('/api/usuarios', json={'email': 'Prueba@Ejemplo.com'})
    assert r.status_code == 201
    assert '@ejemplo.com' in r.json()['email'] and 'prueba' not in r.json()['email']
    assert cliente.post('/api/usuarios', json={'email': 'prueba@ejemplo.com'}).status_code == 409
    assert cliente.post('/api/usuarios', json={'email': 'no-es-correo'}).status_code == 400
    assert cliente.get('/api/usuarios').json()['total'] == 1
    avisos = cliente.get('/api/avisos').json()
    assert avisos['envios'][0]['tipo'] == 'bienvenida'
    assert avisos['envios'][0]['estado'].startswith('no enviado')
    assert cliente.request('DELETE', '/api/usuarios', json={'email': 'prueba@ejemplo.com'}).status_code == 200
    assert cliente.request('DELETE', '/api/usuarios', json={'email': 'prueba@ejemplo.com'}).status_code == 404


def test_correo_de_prueba_sin_usuarios(cliente):
    assert cliente.post('/api/avisos/prueba').status_code == 409


# ---------- monitoreo ----------
def test_monitoreo(cliente):
    m = cliente.get('/api/monitoreo').json()
    assert len(m['drift']) == 5
    assert sum(m['histograma']) == m['predicciones_hoy']
    assert m['modelo']['combinacion']['peso_suelo'] == 0.6


def test_pagina_principal(cliente):
    r = cliente.get('/')
    assert r.status_code == 200 and 'RiegoIA' in r.text
    assert cliente.get('/static/app.js').status_code == 200


# ---------- reservorio y camiones cisterna ----------
def test_reservorio_bajo_envia_camiones(cliente):
    from app.main import estado_app
    granja = estado_app['granja']
    granja.res.cisterna = None          # sin camiones en curso al empezar la prueba
    e = cliente.patch('/api/lotes/C1', json={'water_level': 18}).json()
    assert e['reservorio']['nivel'] == pytest.approx(18, abs=0.5)
    assert all(l['water_level'] == pytest.approx(18, abs=0.5) for l in e['lotes'])
    granja.controlar(corriendo=True)
    avanzar(granja, 1)
    e = cliente.get('/api/estado').json()
    assert e['reservorio']['cisterna']['fase'] == 'en_camino'
    assert e['eventos'][0]['tipo'] == 'camiones' and e['eventos'][0]['lote'] == -1
    assert e['reservorio']['cisterna']['carga_m3'] > 0
    avanzar(granja, 70)                          # 60 min de viaje y parte de la descarga
    e = cliente.get('/api/estado').json()
    assert e['reservorio']['cisterna']['fase'] == 'descargando'
    assert e['reservorio']['nivel'] > 18
    assert e['reservorio']['cisterna']['entregado_m3'] > 0
    avanzar(granja, 60)                          # termina la descarga en un solo viaje
    e = cliente.get('/api/estado').json()
    assert e['reservorio']['nivel'] > 80
    # Se leen de la base: si la prueba cruza la medianoche, los eventos del día anterior salen de /api/estado
    from sqlalchemy import select
    from app import db
    with db.engine.begin() as cx:
        tipos = [r[0] for r in cx.execute(select(db.eventos.c.tipo).where(db.eventos.c.lote == -1)
                                          .order_by(db.eventos.c.id.desc()).limit(2))]
    assert tipos == ['abastecimiento', 'camiones']


def test_reservorio_no_se_llena_sin_camiones(cliente):
    from app.main import estado_app
    granja = estado_app['granja']
    granja.res.cisterna = None
    cliente.patch('/api/lotes/C1', json={'water_level': 50})
    avanzar(granja, 15)
    assert cliente.get('/api/estado').json()['reservorio']['nivel'] <= 50


def test_no_se_riega_con_reservorio_vacio(cliente):
    cliente.patch('/api/lotes/C2', json={'water_level': 2, 'soil_moisture': 450})
    r = cliente.post('/api/lotes/C2/regar')
    assert r.status_code == 409
    assert 'reservorio' in r.json()['error']


def test_los_dias_se_van_agregando(cliente):
    from app.main import estado_app
    from app.simulacion import MINUTOS_DIA
    granja = estado_app['granja']
    antes = cliente.get('/api/dias').json()
    avanzar(granja, MINUTOS_DIA - granja.minuto + 5)     # pasa la medianoche
    dias = cliente.get('/api/dias').json()
    assert len(dias) == len(antes) + 1
    assert dias[0]['fecha'] == antes[0]['fecha']          # no se borra el archivo
    assert dias[-1]['en_vivo'] and dias[-2]['fecha'] == antes[-1]['fecha']


def test_al_despertar_tras_varios_dias_se_completan_los_dias(cliente):
    from datetime import date, timedelta
    from app.main import estado_app
    granja = estado_app['granja']
    antes = cliente.get('/api/dias').json()
    avanzar(granja, 3 * 24 * 60)                         # el servicio estuvo dormido 3 días
    dias = cliente.get('/api/dias').json()
    assert len(dias) == len(antes) + 3
    fechas = [date.fromisoformat(d['fecha']) for d in dias]
    assert all(b - a == timedelta(days=1) for a, b in zip(fechas, fechas[1:]))   # sin huecos
    assert dias[-1]['en_vivo']


def test_al_arrancar_se_descartan_datos_del_futuro():
    from datetime import datetime, timedelta
    from sqlalchemy import func, select
    from app import db
    from app.main import estado_app
    from app.simulacion import LIMA, Granja
    vieja = estado_app['granja']
    hoy_simulado = datetime.fromisoformat(vieja.fecha).replace(tzinfo=LIMA)
    nueva = Granja(vieja.diag, vieja.notif, reloj=lambda: hoy_simulado - timedelta(days=2))
    assert nueva.fecha == (hoy_simulado - timedelta(days=2)).date().isoformat()
    with db.engine.begin() as cx:
        assert cx.execute(select(func.max(db.instantaneas.c.fecha))).scalar() <= nueva.fecha


# ---------- trazabilidad de jabas ----------
def _ayer():
    from datetime import date, timedelta
    from app.main import estado_app
    return (date.fromisoformat(estado_app['granja'].fecha) - timedelta(days=1)).isoformat()


def test_viajes_del_dia_son_deterministas():
    from app import trazabilidad as traza
    clave = lambda vs: [(v['codigo'], v['marcas'], v['jabas'], v['placa']) for v in vs]
    a = clave(traza.viajes_del_dia('2026-12-01'))
    traza.viajes_del_dia.cache_clear()
    b = traza.viajes_del_dia('2026-12-01')
    assert a == clave(b)
    assert len(b) == 60 and {v['lote'] for v in b} == set(range(6))
    assert all(len(v['marcas']) == 5 and v['marcas'] == sorted(v['marcas']) for v in b)


def test_uno_de_cada_cuatro_viajes_pasa_el_limite_rojo():
    from app import trazabilidad as traza
    alertas = traza.alertas_del_dia('2026-12-01')
    rojos = [a for a in alertas if a['nivel'] == 'rojo']
    assert len({a['viaje']['codigo'] for a in rojos}) == len(rojos) == 18     # 3 viajes por lote
    for a in rojos:                                                              # antes del rojo hubo amarillo
        assert any(b['nivel'] == 'amarillo' and b['viaje'] is a['viaje'] and b['etapa'] == a['etapa']
                   and b['minuto'] < a['minuto'] for b in alertas)


def test_los_limites_se_acortan_con_calor_y_aire_seco():
    from app import trazabilidad as traza
    _, _, vpd_manana = traza.clima(24, 6 * 60)
    _, _, vpd_tarde = traza.clima(24, 15 * 60)
    assert vpd_tarde > vpd_manana
    assert 0.75 <= traza.factor_clima(vpd_tarde) < traza.factor_clima(vpd_manana) <= 1.1


def test_trazabilidad_de_un_dia_pasado(cliente):
    d = cliente.get('/api/trazabilidad', params={'fecha': _ayer()}).json()
    assert d['en_vivo'] is False and d['hora'] == '23:59'
    assert [e['id'] for e in d['etapas']] == ['campo', 'transito', 'acopio', 'despacho']
    k = d['kpis']
    assert k['viajes_en_planta'] == k['viajes_dia'] == 60 and k['viajes_en_curso'] == 0
    assert k['alertas_rojas'] == 18 and k['a_tiempo_pct'] == 70.0
    assert sum(t['sobre_rojo'] for t in d['tiempos']) == 18
    assert all(not c for c in d['columnas'].values())
    assert 0 < k['merma_pct'] < 0.6 and k['kg'] == round(k['jabas'] * 1.5, 1)


def test_trazabilidad_a_una_hora_del_dia(cliente):
    d = cliente.get('/api/trazabilidad', params={'fecha': _ayer(), 'minuto': 9 * 60}).json()
    assert d['hora'] == '09:00'
    assert sum(len(c) for c in d['columnas'].values()) == d['kpis']['viajes_en_curso'] > 0
    assert d['alertas'] and all(a['minuto'] <= 540 for a in d['alertas'])
    temprano = cliente.get('/api/trazabilidad', params={'fecha': _ayer(), 'minuto': 0}).json()
    assert temprano['kpis']['viajes_iniciados'] == 0 and temprano['alertas'] == []


def test_trazabilidad_en_vivo_no_muestra_el_futuro(cliente):
    from app.main import estado_app
    g = estado_app['granja']
    d = cliente.get('/api/trazabilidad').json()
    assert d['en_vivo'] and d['fecha'] == g.fecha and d['minuto'] == g.minuto
    assert cliente.get('/api/trazabilidad', params={'minuto': 1439}).json()['minuto'] == g.minuto


def test_trazabilidad_fechas_invalidas(cliente):
    from datetime import date, timedelta
    from app.main import estado_app
    hoy = date.fromisoformat(estado_app['granja'].fecha)
    assert cliente.get('/api/trazabilidad', params={'fecha': '21-12-2026'}).status_code == 400
    assert cliente.get('/api/trazabilidad', params={'fecha': '2026-02-30'}).status_code == 400
    assert cliente.get('/api/trazabilidad', params={'fecha': (hoy + timedelta(days=1)).isoformat()}).status_code == 404
    assert cliente.get('/api/trazabilidad', params={'fecha': (hoy - timedelta(days=200)).isoformat()}).status_code == 404
    assert cliente.get('/api/trazabilidad', params={'minuto': 2000}).status_code == 400


def test_buscar_por_jaba_viaje_pallet_y_placa(cliente):
    from app import trazabilidad as traza
    ayer = _ayer()
    v = traza.viajes_del_dia(ayer)[10]
    qr = f"j{ayer.replace('-', '')}{traza.LOTES[v['lote']]['id']}{v['k']:02d}03"
    r = cliente.get('/api/trazabilidad/buscar', params={'codigo': qr}).json()
    assert r['tipo'] == 'jaba' and r['jaba']['numero'] == 3 and r['viajes'][0]['codigo'] == v['codigo']
    assert [x['nombre'] for x in r['viajes'][0]['marcajes']][0] == 'Cosecha'
    assert all(x['hecho'] for x in r['viajes'][0]['marcajes'])
    assert cliente.get('/api/trazabilidad/buscar', params={'codigo': v['codigo']}).json()['tipo'] == 'viaje'
    pallet = cliente.get('/api/trazabilidad/buscar', params={'codigo': v['pallet']}).json()
    assert pallet['viajes'][0]['codigo'] == v['codigo']
    placa = cliente.get('/api/trazabilidad/buscar', params={'codigo': v['placa'], 'fecha': ayer}).json()
    assert placa['tipo'] == 'placa' and len(placa['viajes']) == 10
    assert v['codigo'] in [x['codigo'] for x in placa['viajes']]


def test_buscar_un_viaje_a_una_hora_del_dia(cliente):
    from app import trazabilidad as traza
    ayer = _ayer()
    v = traza.viajes_del_dia(ayer)[10]
    m = v['marcas'][2] + 1                                   # recién llegado al acopio
    r = cliente.get('/api/trazabilidad/buscar', params={'codigo': v['codigo'], 'fecha': ayer, 'minuto': m}).json()
    viaje = r['viajes'][0]
    assert viaje['etapa'] == 'acopio' and viaje['minutos'] == 1
    assert [x['hecho'] for x in viaje['marcajes']] == [True, True, True, False, False]
    assert [x['estado'] for x in viaje['etapas']] == ['hecha', 'hecha', 'en curso', 'pendiente']
    antes = {'codigo': v['codigo'], 'fecha': ayer, 'minuto': v['marcas'][0] - 1}
    assert cliente.get('/api/trazabilidad/buscar', params=antes).status_code == 404


def test_buscar_codigos_que_no_existen(cliente):
    ymd = _ayer().replace('-', '')
    assert cliente.get('/api/trazabilidad/buscar', params={'codigo': 'hola'}).status_code == 400
    assert cliente.get('/api/trazabilidad/buscar', params={'codigo': f'J{ymd}A10199'}).status_code == 404
    assert cliente.get('/api/trazabilidad/buscar', params={'codigo': f'V{ymd}-A1-11'}).status_code == 404
    assert cliente.get('/api/trazabilidad/buscar', params={'codigo': 'V20991231-A1-01'}).status_code == 404


def test_alerta_roja_se_envia_por_correo_una_sola_vez(cliente):
    from sqlalchemy import select
    from app import db
    from app import trazabilidad as traza
    from app.main import estado_app
    ayer = _ayer()
    rojas = [a for a in traza.alertas_del_dia(ayer) if a['nivel'] == 'rojo']
    roja = next(a for a in rojas if sum(b['minuto'] == a['minuto'] for b in rojas) == 1)
    cliente.post('/api/usuarios', json={'email': 'traza@ejemplo.com'})

    def enviados():
        with db.engine.begin() as cx:
            return cx.execute(select(db.envios.c.asunto).where(db.envios.c.tipo == 'trazabilidad')
                              .order_by(db.envios.c.id)).all()
    antes = len(enviados())
    avisos = traza.AvisosTrazabilidad(estado_app['notif'], ayer, roja['minuto'] - 1)
    assert avisos.revisar(ayer, roja['minuto']) == 1
    assert avisos.revisar(ayer, roja['minuto']) == 0
    filas = enviados()
    assert len(filas) == antes + 1 and roja['viaje']['codigo'] in filas[-1][0]
    # tras un apagado largo no se mandan de golpe las alertas que ya pasaron
    assert traza.AvisosTrazabilidad(estado_app['notif'], ayer, 0).revisar(ayer, traza.FIN_DIA) == 0
    cliente.request('DELETE', '/api/usuarios', json={'email': 'traza@ejemplo.com'})
