"""API de RiegoIA: diagnóstico de riego con Random Forest, simulación de 6 lotes de arándano,
trazabilidad de las jabas de cosecha a planta, avisos por correo y monitoreo del modelo."""
import os
import re
import threading
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, insert, select

from . import db
from . import trazabilidad as traza
from .correo import Notificador
from .modelo import Diagnosticador, agua_requerida, psi
from .simulacion import (DIAS_ARCHIVO, DIAS_GUARDADOS, LOTES, Granja, etiqueta_fecha, hm)

ESTATICOS = Path(__file__).resolve().parent / 'static'
MAX_USUARIOS = 50
RE_EMAIL = re.compile(r'^[^\s@]+@[^\s@]+\.[^\s@]{2,}$')

estado_app = {}


def _bucle(granja, avisos, detener):
    while not detener.is_set():
        inicio = time.monotonic()
        try:
            granja.tick()
            with granja.lock:
                fecha, minuto = granja.fecha, granja.minuto
            avisos.revisar(fecha, minuto)
        except Exception as e:  # la simulación nunca debe tumbar la API
            print('Error en la simulación:', repr(e))
        detener.wait(max(0.0, 1.0 - (time.monotonic() - inicio)))


@asynccontextmanager
async def lifespan(app):
    db.crear_tablas()
    diag = Diagnosticador()
    notif = Notificador()
    granja = Granja(diag, notif)
    # se empieza a vigilar desde la hora actual: al reiniciar no se reenvían alertas ya pasadas
    avisos = traza.AvisosTrazabilidad(notif, granja.fecha, granja.minuto)
    detener = threading.Event()
    estado_app.update(diag=diag, notif=notif, granja=granja, avisos_traza=avisos)
    hilo = None
    if os.environ.get('RIEGOIA_SIMULACION', '1') != '0':
        hilo = threading.Thread(target=_bucle, args=(granja, avisos, detener), daemon=True)
        hilo.start()
    yield
    detener.set()
    if hilo:
        hilo.join(timeout=3)


app = FastAPI(
    title='RiegoIA API',
    description='Diagnóstico de necesidad de riego con dos modelos Random Forest combinados '
                'y trazabilidad de las jabas de arándano desde la cosecha hasta la planta.',
    version='1.0.0',
    lifespan=lifespan,
)


@app.exception_handler(RequestValidationError)
async def error_validacion(request: Request, exc: RequestValidationError):
    """Errores de entrada como 400 con un mensaje legible (igual que la API del notebook)."""
    mensajes = []
    for e in exc.errors():
        campo = '.'.join(str(x) for x in e.get('loc', []) if x != 'body')
        mensajes.append(f'{campo}: {e.get("msg")}' if campo else e.get('msg'))
    return JSONResponse(status_code=400, content={'error': '; '.join(mensajes)})


@app.exception_handler(HTTPException)
async def error_http(request: Request, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content={'error': exc.detail})


# ---------- esquemas ----------
class Lectura(BaseModel):
    soil_moisture: float = Field(..., ge=0, le=1023, description='Humedad del suelo (lectura del sensor, 0-1023)')
    temperature: float = Field(..., ge=-10, le=60, description='Temperatura del aire en °C')
    air_humidity: float = Field(..., ge=0, le=100, description='Humedad relativa del aire en %')
    water_level: float = Field(..., ge=0, le=100, description='Nivel del reservorio de agua en %')
    N: float = Field(..., ge=0, le=260, description='Nitrógeno del suelo')
    hora: int = Field(..., ge=0, le=23, description='Hora del día')
    area_ha: float = Field(1.0, gt=0, le=1000, description='Área del lote en hectáreas (para calcular el agua)')


class Edicion(BaseModel):
    soil_moisture: Optional[float] = Field(None, ge=300, le=1000)
    temperature: Optional[float] = Field(None, ge=0, le=45)
    air_humidity: Optional[float] = Field(None, ge=10, le=100)
    water_level: Optional[float] = Field(None, ge=0, le=100)
    N: Optional[float] = Field(None, ge=0, le=255)


class Control(BaseModel):
    corriendo: Optional[bool] = None
    auto: Optional[bool] = None


class Correo(BaseModel):
    email: str = Field(..., max_length=254)


def _granja():
    return estado_app['granja']


def _indice_lote(id_lote):
    for i, m in enumerate(LOTES):
        if m['id'].lower() == id_lote.lower():
            return i
    raise HTTPException(404, f'No existe el lote {id_lote}')


def _enmascarar(email):
    usuario, dominio = email.split('@', 1)
    return (usuario[0] + '•' * max(2, len(usuario) - 1)) + '@' + dominio


# ---------- salud y predicción ----------
@app.get('/health')
def salud():
    return {'status': 'ok', 'modelos': ['suelo', 'ambiental'],
            'correo_configurado': estado_app['notif'].configurado}


@app.post('/api/predict')
def predecir(lectura: Lectura):
    diag = estado_app['diag']
    datos = lectura.model_dump()
    (r,), lat = diag.predecir([datos])
    mm, m3 = agua_requerida(lectura.soil_moisture, lectura.temperature, lectura.area_ha)
    respuesta = {
        **r,
        'probabilidad': round(r['probabilidad'], 4),
        'prob_suelo': round(r['prob_suelo'], 4),
        'prob_ambiental': round(r['prob_ambiental'], 4),
        'recomendacion': 'ACTIVAR RIEGO' if r['necesita_riego'] else 'NO REGAR',
        'agua_mm': mm if r['necesita_riego'] else 0.0,
        'agua_m3': m3 if r['necesita_riego'] else 0.0,
        'latencia_ms': round(lat, 2),
    }
    g = _granja()
    with g.lock:
        g.latencias.append(lat)
        g.registro_api.appendleft({
            'hora': datetime.now(timezone.utc).strftime('%H:%M') + ' UTC', 'lote': 'API',
            'entrada': f"suelo={lectura.soil_moisture:.0f} t={lectura.temperature:.1f} h={lectura.air_humidity:.0f} "
                       f"agua={lectura.water_level:.0f} N={lectura.N:.0f}",
            'p': round(r['probabilidad'], 3), 'salida': 'regar' if r['necesita_riego'] else 'no regar',
            'latencia_ms': round(lat, 2)})
    return respuesta


# ---------- simulación de los lotes ----------
@app.get('/api/estado')
def estado():
    return _granja().estado()


@app.post('/api/simulacion')
def controlar(c: Control):
    _granja().controlar(c.corriendo, c.auto)
    return _granja().estado()


@app.post('/api/lotes/{id_lote}/regar')
def regar(id_lote: str):
    i = _indice_lote(id_lote)
    motivo = _granja().regar(i)
    if motivo:
        raise HTTPException(409, motivo)
    return _granja().estado()


@app.patch('/api/lotes/{id_lote}')
def editar(id_lote: str, e: Edicion):
    i = _indice_lote(id_lote)
    valores = e.model_dump(exclude_none=True)
    if not valores:
        raise HTTPException(400, 'Envía al menos una variable para editar')
    _granja().editar(i, valores)
    return _granja().estado()


@app.get('/api/dias')
def dias():
    with db.engine.begin() as cx:
        fechas = [r[0] for r in cx.execute(
            select(db.instantaneas.c.fecha).distinct().order_by(db.instantaneas.c.fecha.desc()).limit(DIAS_GUARDADOS + 1))]
    actual = _granja().fecha
    return [{'fecha': f, 'etiqueta': 'Hoy' if f == actual else etiqueta_fecha(f), 'en_vivo': f == actual}
            for f in sorted(fechas)]


@app.get('/api/dias/{fecha}')
def dia(fecha: str):
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', fecha):
        raise HTTPException(400, 'Fecha con formato AAAA-MM-DD')
    with db.engine.begin() as cx:
        filas = cx.execute(select(db.instantaneas).where(db.instantaneas.c.fecha == fecha)
                           .order_by(db.instantaneas.c.minuto, db.instantaneas.c.lote)).mappings().all()
        evs = cx.execute(select(db.eventos).where(db.eventos.c.fecha == fecha)
                         .order_by(db.eventos.c.minuto)).mappings().all()
    if not filas:
        raise HTTPException(404, 'No hay registros de ese día')
    instantaneas = {}
    for f in filas:
        instantaneas.setdefault(f['minuto'], [None] * len(LOTES))[f['lote']] = {
            k: f[k] for k in ('soil_moisture', 'temperature', 'air_humidity', 'water_level', 'N', 'prob',
                              'prob_suelo', 'prob_ambiental', 'estado', 'agua_m3', 'agua_mm', 'riego_restante')}
    return {
        'fecha': fecha, 'etiqueta': etiqueta_fecha(fecha),
        'instantaneas': [{'minuto': m, 'lotes': v} for m, v in sorted(instantaneas.items())],
        'eventos': [{'minuto': e['minuto'], 'hora': hm(e['minuto']), 'lote': e['lote'], 'tipo': e['tipo'],
                     'texto': e['texto'], 'agua_m3': e['agua_m3']} for e in evs],
    }


# ---------- trazabilidad de jabas ----------
def _dia_traza(fecha):
    """Valida la fecha pedida y devuelve (fecha, minuto hasta el que hay marcajes, si es hoy)."""
    g = _granja()
    with g.lock:
        hoy, ahora = g.fecha, g.minuto
    if fecha is None:
        return hoy, ahora, True
    try:
        d = date.fromisoformat(fecha) if re.fullmatch(r'\d{4}-\d{2}-\d{2}', fecha) else None
    except ValueError:
        d = None
    if d is None:
        raise HTTPException(400, 'Fecha con formato AAAA-MM-DD')
    if fecha > hoy:
        raise HTTPException(404, 'Ese día todavía no llega')
    if (date.fromisoformat(hoy) - d).days > DIAS_GUARDADOS:
        raise HTTPException(404, f'Solo se consultan los últimos {DIAS_GUARDADOS} días')
    return fecha, (ahora if fecha == hoy else traza.FIN_DIA), fecha == hoy


@app.get('/api/trazabilidad')
def trazabilidad(fecha: Optional[str] = None, minuto: Optional[int] = Query(None, ge=0, le=1439)):
    """Viajes del día: dónde está cada uno, alertas, tiempos por etapa y merma estimada."""
    f, ultimo, es_hoy = _dia_traza(fecha)
    m = ultimo if minuto is None else min(minuto, ultimo)
    return {**traza.tablero(f, m), 'en_vivo': es_hoy and m == ultimo, 'minuto_maximo': ultimo}


@app.get('/api/trazabilidad/buscar')
def buscar_codigo(codigo: str = Query(..., min_length=1, max_length=40), fecha: Optional[str] = None,
                  minuto: Optional[int] = Query(None, ge=0, le=1439)):
    """Busca el QR de una jaba, un viaje, un pallet o una placa y devuelve la línea de tiempo del viaje.

    Con minuto se ve el viaje como estaba a esa hora; solo se aplica al día pedido en fecha.
    """
    try:
        tipo, fecha_codigo, _ = traza.interpretar(codigo)
    except traza.CodigoInvalido as e:
        raise HTTPException(400, str(e))
    f, m, _ = _dia_traza(fecha_codigo or fecha)
    if minuto is not None and fecha in (None, f):
        m = min(m, minuto)
    r = traza.buscar(codigo, f, m)
    if not r['viajes']:
        raise HTTPException(404, 'No hay ningún viaje con ese código' + (' ese día' if tipo == 'placa' else '')
                            + ' (o todavía no se cosecha).')
    return r


# ---------- usuarios y avisos ----------
@app.get('/api/usuarios')
def usuarios():
    with db.engine.begin() as cx:
        filas = cx.execute(select(db.usuarios).order_by(db.usuarios.c.id.desc())).mappings().all()
    return {'total': len(filas), 'maximo': MAX_USUARIOS,
            'usuarios': [{'email': _enmascarar(f['email']), 'creado': f['creado']} for f in filas]}


@app.post('/api/usuarios', status_code=201)
def registrar(c: Correo):
    email = c.email.strip().lower()
    if not RE_EMAIL.match(email):
        raise HTTPException(400, 'Escribe un correo válido, por ejemplo nombre@gmail.com.')
    with db.engine.begin() as cx:
        if cx.execute(select(db.usuarios.c.id).where(db.usuarios.c.email == email)).first():
            raise HTTPException(409, 'Ese correo ya está registrado.')
        if cx.execute(select(func.count()).select_from(db.usuarios)).scalar() >= MAX_USUARIOS:
            raise HTTPException(409, f'Se alcanzó el máximo de {MAX_USUARIOS} usuarios.')
        cx.execute(insert(db.usuarios).values(email=email, creado=datetime.now(timezone.utc).isoformat(timespec='seconds')))
    g = _granja()
    estado_app['notif'].avisar('bienvenida', 'Bienvenido a RiegoIA', [
        'Tu correo quedó registrado. Desde ahora recibirás un aviso cada vez que un lote necesite riego, '
        'con la cantidad de agua recomendada, y cada vez que un viaje de jabas pase su tiempo límite.',
        'Si no fuiste tú quien se registró, puedes darte de baja en la sección «Usuarios y avisos».'],
        hm(g.minuto), destinatarios=[email])
    return {'email': _enmascarar(email), 'mensaje': 'Registrado. Te enviamos un correo de bienvenida.'}


@app.delete('/api/usuarios')
def dar_de_baja(c: Correo):
    email = c.email.strip().lower()
    with db.engine.begin() as cx:
        borrados = cx.execute(delete(db.usuarios).where(db.usuarios.c.email == email)).rowcount
    if not borrados:
        raise HTTPException(404, 'Ese correo no está registrado.')
    return {'mensaje': 'Te diste de baja. Ya no recibirás avisos.'}


@app.post('/api/avisos/prueba')
def aviso_prueba():
    g = _granja()
    id_envio = estado_app['notif'].avisar('prueba', 'Correo de prueba de RiegoIA', [
        'Si recibiste este mensaje, los avisos de riego están funcionando.'], hm(g.minuto))
    if id_envio is None:
        raise HTTPException(409, 'Primero registra al menos un correo.')
    return {'mensaje': 'Correo de prueba enviado a los usuarios registrados.'}


@app.get('/api/avisos')
def avisos():
    with db.engine.begin() as cx:
        filas = cx.execute(select(db.envios).order_by(db.envios.c.id.desc()).limit(20)).mappings().all()
    ultimo = filas[0] if filas else None
    return {
        'correo_configurado': estado_app['notif'].configurado,
        'envios': [{'hora': f['hora_sim'], 'tipo': f['tipo'], 'asunto': f['asunto'], 'cuerpo': f['cuerpo'],
                    'destinatarios': f['destinatarios'], 'estado': f['estado']} for f in filas],
        'ultimo': {'asunto': ultimo['asunto'], 'cuerpo': ultimo['cuerpo']} if ultimo else None,
    }


# ---------- monitoreo (sección Dev) ----------
@app.get('/api/monitoreo')
def monitoreo():
    g, diag = _granja(), estado_app['diag']
    with db.engine.begin() as cx:
        filas = cx.execute(select(db.instantaneas).where(db.instantaneas.c.fecha == g.fecha)).mappings().all()
        alertas = cx.execute(select(func.count()).select_from(db.eventos).where(
            db.eventos.c.fecha == g.fecha, db.eventos.c.tipo == 'alerta')).scalar()
    est_s = diag.metricas['suelo']['estadisticas']
    est_a = diag.metricas['ambiental']['estadisticas']
    variables = [('Humedad del suelo', 'soil_moisture', est_s['soil_moisture']),
                 ('Temperatura', 'temperature', est_s['temperature']),
                 ('Humedad del aire', 'air_humidity', est_s['air_humidity']),
                 ('Nivel del reservorio', 'water_level', est_a['water_level']),
                 ('Nitrógeno (N)', 'N', est_a['N'])]
    drift = []
    for nombre, clave, est in variables:
        valores = [f[clave] for f in filas]
        media = sum(valores) / len(valores) if valores else 0.0
        z = abs(media - est['media']) / est['desv'] if est['desv'] else 0.0
        p = psi(est, valores)
        minimo, maximo = est['cortes'][0], est['cortes'][-1]
        fuera = sum(1 for v in valores if v < minimo or v > maximo) / len(valores) * 100 if valores else 0.0
        # El estado usa el desplazamiento de la media (en desviaciones estándar): con solo 6 lotes,
        # el PSI siempre sale alto porque un día no cubre todo el rango del entrenamiento.
        drift.append({'variable': nombre, 'media_entrenamiento': est['media'], 'media_hoy': round(media, 2),
                      'rango_entrenamiento': [round(minimo, 1), round(maximo, 1)],
                      'fuera_de_rango_pct': round(fuera, 1),
                      'desplazamiento': round(z, 3), 'psi': round(p, 3),
                      'estado': 'Óptimo' if z < 0.5 else ('Vigilar' if z < 1 else 'Alerta')})
    histograma = [0] * 10
    for f in filas:
        histograma[min(9, int(f['prob'] * 10))] += 1
    with g.lock:
        lat = list(g.latencias)
        registro = list(g.registro_api)
    m = diag.metricas
    ficha = {}
    for clave in ('suelo', 'ambiental'):
        r = m[clave]
        ficha[clave] = {'test': r['test'], 'matriz_confusion': r['matriz_confusion'], 'n_test': r['n_test'],
                        'mejores_hiperparametros': r['mejores_hiperparametros'], 'regla_umbral': r['regla_umbral'],
                        'importancia_gini': r['importancia_gini']}
    return {
        'fecha': g.fecha, 'predicciones_hoy': len(filas),
        'latencia_media_ms': round(sum(lat) / len(lat), 2) if lat else None,
        'pct_riego': round(sum(1 for f in filas if f['prob'] >= diag.umbral) / len(filas) * 100, 1) if filas else 0.0,
        'alertas_hoy': alertas,
        'drift': drift, 'histograma': histograma, 'registro_api': registro[:15],
        'modelo': {'combinacion': m['combinacion'], 'version_sklearn': m['version_sklearn'], **ficha},
    }


# ---------- interfaz web ----------
app.mount('/static', StaticFiles(directory=ESTATICOS), name='static')


@app.get('/', include_in_schema=False)
def inicio():
    return FileResponse(ESTATICOS / 'index.html')
