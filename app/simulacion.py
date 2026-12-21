"""Simulación de un fundo de arándano con 6 lotes y sensores que generan lecturas realistas.

Cada minuto simulado se actualizan las variables de cada lote (temperatura con ciclo
diario, humedad del aire, humedad del suelo que baja con el calor y sube al regar).
Cada 10 minutos simulados los modelos diagnostican los 6 lotes, se guarda una
instantánea y, si un lote pasa a «necesita riego», se avisa por correo.
"""
import math
import random
import threading
from collections import deque
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import delete, func, insert, select

from . import db
from .modelo import agua_requerida

LIMA = timezone(timedelta(hours=-5))
MINUTOS_DIA = 1440
PASO = 10                       # minutos simulados entre diagnósticos
DIAS_ARCHIVO = 6                # días de archivo que se generan en el primer arranque
DIAS_GUARDADOS = 90             # días que se conservan; los nuevos se van agregando cada día

# Todos los lotes son de arándano; cambian la variedad, el área y cuánto se secan con el calor.
LOTES = [
    {'id': 'A1', 'nombre': 'Lote A1', 'cultivo': 'Arándano', 'variedad': 'Biloxi', 'ha': 2.5, 'base': 24, 'tasa': 1.0, 'suelo': 720, 'agua': 92, 'n': 240},
    {'id': 'A2', 'nombre': 'Lote A2', 'cultivo': 'Arándano', 'variedad': 'Ventura', 'ha': 3.0, 'base': 22, 'tasa': 0.8, 'suelo': 780, 'agua': 88, 'n': 210},
    {'id': 'B1', 'nombre': 'Lote B1', 'cultivo': 'Arándano', 'variedad': 'Emerald', 'ha': 1.8, 'base': 23, 'tasa': 1.25, 'suelo': 760, 'agua': 95, 'n': 230},
    {'id': 'B2', 'nombre': 'Lote B2', 'cultivo': 'Arándano', 'variedad': 'Sekoya Pop', 'ha': 4.2, 'base': 26, 'tasa': 1.1, 'suelo': 740, 'agua': 80, 'n': 255},
    {'id': 'C1', 'nombre': 'Lote C1', 'cultivo': 'Arándano', 'variedad': 'Atlas Blue', 'ha': 2.0, 'base': 25, 'tasa': 0.9, 'suelo': 800, 'agua': 90, 'n': 200},
    {'id': 'C2', 'nombre': 'Lote C2', 'cultivo': 'Arándano', 'variedad': 'Ventura', 'ha': 1.5, 'base': 20, 'tasa': 0.7, 'suelo': 770, 'agua': 85, 'n': 225},
]

# Reservorio compartido del fundo. Solo se llena cuando llegan los camiones cisterna.
CAPACIDAD_M3 = 6000            # volumen del reservorio
NIVEL_PEDIDO = 20              # % al que se piden camiones
NIVEL_LLENO = 90               # % hasta el que se llena con un solo envío
NIVEL_MINIMO_RIEGO = 5         # % bajo el cual no se puede regar
M3_CAMION = 30                 # capacidad de cada camión cisterna
LLEGADA = 60                   # minutos que tardan en llegar al fundo
DESCARGA = 60                  # minutos de descarga (el nivel sube poco a poco)
SALIDA = 30                    # minutos hasta que los camiones vacíos dejan el fundo


class Reservorio:
    def __init__(self, nivel=90.0):
        self.m3 = CAPACIDAD_M3 * nivel / 100
        self.cisterna = None

    @property
    def nivel(self):
        return self.m3 / CAPACIDAD_M3 * 100

    def fijar(self, nivel):
        self.m3 = CAPACIDAD_M3 * max(0.0, min(100.0, nivel)) / 100

    def consumir(self, m3):
        self.m3 = max(0.0, self.m3 - m3)

    def minuto(self):
        """Avanza un minuto. Devuelve (tipo, texto, m3) cuando hay un evento del reservorio."""
        c = self.cisterna
        if c is None:
            if self.nivel <= NIVEL_PEDIDO:
                camiones = math.ceil(CAPACIDAD_M3 * (NIVEL_LLENO - self.nivel) / 100 / M3_CAMION)
                self.cisterna = {'fase': 'en_camino', 'resta': LLEGADA, 'camiones': camiones,
                                 'carga': camiones * M3_CAMION, 'entregado': 0.0}
                return ('camiones', f'Reservorio al {self.nivel:.0f} %: se enviaron camiones cisterna '
                                    f'con {camiones * M3_CAMION:,} m³'.replace(',', ' '), camiones * M3_CAMION)
            return None
        c['resta'] -= 1
        if c['fase'] == 'descargando':
            m3 = c['carga'] / DESCARGA
            self.m3 = min(CAPACIDAD_M3, self.m3 + m3)
            c['entregado'] += m3
        if c['resta'] > 0:
            return None
        if c['fase'] == 'en_camino':
            c['fase'], c['resta'] = 'descargando', DESCARGA
        elif c['fase'] == 'descargando':
            c['fase'], c['resta'] = 'saliendo', SALIDA
            return ('abastecimiento', f"Reservorio abastecido al {self.nivel:.0f} %: "
                                      f"{round(c['entregado']):,} m³ descargados".replace(',', ' '), 0)
        else:
            self.cisterna = None
        return None

    def publico(self):
        c = self.cisterna
        return {'nivel': round(self.nivel, 1), 'm3': round(self.m3), 'capacidad_m3': CAPACIDAD_M3,
                'nivel_pedido': NIVEL_PEDIDO, 'nivel_lleno': NIVEL_LLENO,
                'cisterna': None if c is None else {
                    'fase': c['fase'], 'resta': c['resta'], 'camiones': c['camiones'], 'carga_m3': c['carga'],
                    'entregado_m3': round(c['entregado']),
                    'duracion': {'en_camino': LLEGADA, 'descargando': DESCARGA, 'saliendo': SALIDA}[c['fase']]}}


CODIGO = {'ok': 'o', 'vigilar': 'v', 'riego': 'r', 'regando': 'g'}
DIAS = ['lun', 'mar', 'mié', 'jue', 'vie', 'sáb', 'dom']
MESES = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'set', 'oct', 'nov', 'dic']


def hm(minuto):
    return f'{minuto // 60:02d}:{minuto % 60:02d}'


def etiqueta_fecha(f):
    d = date.fromisoformat(f)
    return f'{DIAS[d.weekday()]} {d.day} {MESES[d.month - 1]}'


def nuevo_lote(meta, rnd, variar=False):
    return {
        'ha': meta['ha'], 'base': meta['base'] + (rnd.uniform(-2.5, 2.5) if variar else 0),
        'tasa': meta['tasa'] * (rnd.uniform(0.85, 1.15) if variar else 1),
        'soil': meta['suelo'] + (rnd.uniform(-60, 60) if variar else 0),
        'water': meta['agua'], 'n': meta['n'], 'temp': 20.0, 'hum': 60.0,
        'tOff': 0.0, 'hOff': 0.0, 'jit': 0.0, 'irr': 0,
        'prob': 0.0, 'ps': 0.0, 'pa': 0.0, 'estado': 'ok', 'mm': 0.0, 'm3': 0.0,
    }


def fisica(lote, minuto, rnd):
    """Avanza un minuto simulado las variables de un lote."""
    temp = lote['base'] + 7 * math.sin(((minuto / 60) - 9) / 24 * 2 * math.pi) + lote['tOff'] + lote['jit']
    lote['tOff'] *= 0.985
    lote['hOff'] *= 0.985
    lote['jit'] = max(-1.5, min(1.5, lote['jit'] + (rnd.random() - 0.5) * 0.15))
    lote['temp'] = temp
    lote['hum'] = max(10.0, min(100.0, 80 - 2 * (temp - 14) + lote['hOff'] + lote['jit'] * 2))
    if lote['irr'] > 0:
        lote['soil'] = min(1000.0, lote['soil'] + 3)
        lote['irr'] -= 1
    else:
        lote['soil'] = max(300.0, lote['soil'] - lote['tasa'] * (1.5 + 0.18 * max(0.0, temp - 18)) / 10)


def lectura(lote, minuto):
    return {'soil_moisture': lote['soil'], 'temperature': lote['temp'], 'air_humidity': lote['hum'],
            'water_level': lote['water'], 'N': lote['n'], 'hora': (minuto // 60) % 24}


def aplicar_diagnostico(lote, r, umbral):
    lote['prob'], lote['ps'], lote['pa'] = r['probabilidad'], r['prob_suelo'], r['prob_ambiental']
    lote['mm'], lote['m3'] = agua_requerida(lote['soil'], lote['temp'], lote['ha'])
    if lote['irr'] > 0:
        lote['estado'] = 'regando'
    elif lote['prob'] >= umbral:
        lote['estado'] = 'riego'
    elif lote['prob'] >= 0.3:
        lote['estado'] = 'vigilar'
    else:
        lote['estado'] = 'ok'


def fila_instantanea(fecha, minuto, i, l):
    return {'fecha': fecha, 'minuto': minuto, 'lote': i,
            'soil_moisture': round(l['soil'], 1), 'temperature': round(l['temp'], 2),
            'air_humidity': round(l['hum'], 1), 'water_level': round(l['water'], 1), 'N': round(l['n'], 1),
            'prob': round(l['prob'], 4), 'prob_suelo': round(l['ps'], 4), 'prob_ambiental': round(l['pa'], 4),
            'estado': l['estado'], 'agua_m3': round(l['m3'], 1), 'agua_mm': round(l['mm'], 2),
            'riego_restante': int(l['irr'])}


class Granja:
    def __init__(self, diag, notificador, reloj=None):
        self.diag = diag
        self.reloj = reloj or (lambda: datetime.now(LIMA))   # la simulación sigue la fecha y hora de Lima
        self.notif = notificador
        self.lock = threading.RLock()
        self.rnd = random.Random()
        self.corriendo = True
        self.auto = False
        self.aviso = ''
        self.aviso_id = 0
        self.registro_api = deque(maxlen=40)
        self.latencias = deque(maxlen=500)
        self.predicciones = 0
        self.umbral = diag.umbral
        self.umbral_regla = diag.metricas['suelo']['regla_umbral']['umbral']
        self._iniciar()

    # ---------- arranque ----------
    def _iniciar(self):
        ahora = self.reloj()
        hoy, minuto = ahora.date().isoformat(), ahora.hour * 60 + ahora.minute
        I, E = db.instantaneas, db.eventos
        with db.engine.begin() as cx:
            # si una versión anterior simuló más rápido que el calendario, se descarta lo que quedó en el futuro
            for t in (I, E):
                cx.execute(delete(t).where((t.c.fecha > hoy) | ((t.c.fecha == hoy) & (t.c.minuto > minuto))))
            ultima = cx.execute(select(func.max(I.c.fecha))).scalar()
        if ultima is None:
            self._sembrar()
        else:
            self._restaurar(ultima)

    def _sembrar(self):
        """Primer arranque: genera 6 días de archivo y el día de hoy hasta la hora actual."""
        ahora = self.reloj()
        hoy = ahora.date()
        self.res = Reservorio(88.0)
        for d in range(DIAS_ARCHIVO, 0, -1):
            self._generar_dia((hoy - timedelta(days=d)).isoformat(), MINUTOS_DIA - PASO, semilla=d)
        minuto = max(PASO, (ahora.hour * 60 + ahora.minute) // PASO * PASO)
        self.lotes = self._generar_dia(hoy.isoformat(), minuto, semilla=0)
        self.fecha, self.minuto = hoy.isoformat(), minuto
        self._cargar_dia_actual()

    def _generar_dia(self, fecha, hasta, semilla):
        """Simula un día completo; en el archivo, el operador riega con retraso tras la alerta."""
        rnd = random.Random(1000 + semilla)
        lotes = [nuevo_lote(m, rnd, variar=semilla != 0) for m in LOTES]
        espera = [None] * len(lotes)
        eventos, filas_lec, pos = [], [], []
        res = self.res
        for minuto in range(0, hasta + 1):
            ev = res.minuto()
            if ev:
                eventos.append({'fecha': fecha, 'minuto': minuto, 'lote': -1, 'tipo': ev[0], 'texto': ev[1], 'agua_m3': ev[2]})
            for i, l in enumerate(lotes):
                fisica(l, minuto, rnd)
                l['water'] = res.nivel
                if l['irr'] == 0 and l['soil'] < self.umbral_regla and res.nivel >= NIVEL_MINIMO_RIEGO:
                    if espera[i] is None:
                        espera[i] = minuto + rnd.randint(20, 70)
                    elif minuto >= espera[i]:
                        mm, m3 = agua_requerida(l['soil'], l['temp'], l['ha'])
                        l['irr'] = max(20, min(120, math.ceil((830 - l['soil']) / 3)))
                        res.consumir(m3)
                        l['water'] = res.nivel
                        espera[i] = None
                        eventos.append({'fecha': fecha, 'minuto': minuto, 'lote': i, 'tipo': 'riego',
                                        'texto': f"{LOTES[i]['nombre']}: riego de {round(m3)} m³ ({mm:.1f} mm)", 'agua_m3': m3})
            if minuto % PASO == 0:
                for i, l in enumerate(lotes):
                    filas_lec.append(lectura(l, minuto))
                    pos.append((minuto, i, dict(l)))
        resultados, _ = self.diag.predecir(filas_lec)
        filas, previo = [], ['ok'] * len(lotes)
        for (minuto, i, l), r in zip(pos, resultados):
            aplicar_diagnostico(l, r, self.umbral)
            if l['estado'] == 'riego' and previo[i] != 'riego':
                eventos.append({'fecha': fecha, 'minuto': minuto, 'lote': i, 'tipo': 'alerta',
                                'texto': f"{LOTES[i]['nombre']} necesita riego: {round(l['m3'])} m³", 'agua_m3': 0})
            previo[i] = l['estado']
            filas.append(fila_instantanea(fecha, minuto, i, l))
        eventos.sort(key=lambda e: e['minuto'])
        with db.engine.begin() as cx:
            cx.execute(insert(db.instantaneas), filas)
            if eventos:
                cx.execute(insert(db.eventos), eventos)
        for i, l in enumerate(lotes):
            aplicar_diagnostico(l, resultados[-len(lotes) + i], self.umbral)
        return lotes

    def _restaurar(self, fecha):
        """Tras un reinicio, retoma desde la última instantánea guardada."""
        with db.engine.begin() as cx:
            minuto = cx.execute(select(func.max(db.instantaneas.c.minuto)).where(db.instantaneas.c.fecha == fecha)).scalar()
            filas = cx.execute(select(db.instantaneas).where(db.instantaneas.c.fecha == fecha,
                                                             db.instantaneas.c.minuto == minuto)
                               .order_by(db.instantaneas.c.lote)).mappings().all()
        self.lotes = []
        for meta, f in zip(LOTES, filas):
            l = nuevo_lote(meta, self.rnd)
            l.update(soil=f['soil_moisture'], temp=f['temperature'], hum=f['air_humidity'], water=f['water_level'],
                     n=f['N'], prob=f['prob'], ps=f['prob_suelo'], pa=f['prob_ambiental'], estado=f['estado'],
                     m3=f['agua_m3'], mm=f['agua_mm'], irr=f['riego_restante'])
            self.lotes.append(l)
        self.res = Reservorio(filas[0]['water_level'] if filas else 88.0)
        self.fecha, self.minuto = fecha, minuto
        self._cargar_dia_actual()

    def _cargar_dia_actual(self):
        self.lineas = [['-'] * (MINUTOS_DIA // PASO) for _ in LOTES]
        with db.engine.begin() as cx:
            for f in cx.execute(select(db.instantaneas.c.minuto, db.instantaneas.c.lote, db.instantaneas.c.estado)
                                .where(db.instantaneas.c.fecha == self.fecha)):
                self.lineas[f.lote][f.minuto // PASO] = CODIGO[f.estado]
            self.eventos = [dict(e) for e in cx.execute(
                select(db.eventos).where(db.eventos.c.fecha == self.fecha).order_by(db.eventos.c.minuto)).mappings()]
        self.predicciones = sum(1 for linea in self.lineas for c in linea if c != '-')

    # ---------- ciclo ----------
    def tick(self):
        with self.lock:
            if not self.corriendo:
                return
            ahora = self.reloj()
            fecha, minuto = ahora.date().isoformat(), ahora.hour * 60 + ahora.minute
            if ahora.date() - date.fromisoformat(self.fecha) > timedelta(days=1):
                self._saltar_a(ahora.date(), minuto)     # el servicio estuvo apagado más de un día
                return
            # avanza minuto a minuto hasta la hora real (al despertar, recupera el tiempo que estuvo dormido)
            while (self.fecha, self.minuto) < (fecha, minuto):
                self._avanzar_minuto()

    def _saltar_a(self, hoy, minuto):
        """Genera los días que faltan (como archivo) y retoma desde la hora actual."""
        faltan = (hoy - date.fromisoformat(self.fecha)).days - 1
        for d in range(min(DIAS_ARCHIVO, faltan), 0, -1):
            dia = hoy - timedelta(days=d)
            self._generar_dia(dia.isoformat(), MINUTOS_DIA - PASO, semilla=dia.toordinal())
        self.lotes = self._generar_dia(hoy.isoformat(), max(PASO, minuto // PASO * PASO), semilla=hoy.toordinal())
        self.fecha, self.minuto = hoy.isoformat(), max(PASO, minuto // PASO * PASO)
        self._purgar(hoy)
        self._cargar_dia_actual()

    def _purgar(self, hoy):
        limite = (hoy - timedelta(days=DIAS_GUARDADOS)).isoformat()
        with db.engine.begin() as cx:
            cx.execute(delete(db.instantaneas).where(db.instantaneas.c.fecha < limite))
            cx.execute(delete(db.eventos).where(db.eventos.c.fecha < limite))

    def _avanzar_minuto(self):
        self.minuto += 1
        if self.minuto >= MINUTOS_DIA:
            self._nuevo_dia()
        ev = self.res.minuto()
        if ev:
            self._evento_reservorio(*ev)
        terminaron = []
        for i, l in enumerate(self.lotes):
            regando = l['irr'] > 0
            fisica(l, self.minuto, self.rnd)
            l['water'] = self.res.nivel
            if regando and l['irr'] == 0:
                terminaron.append(i)
        if self.minuto % PASO == 0:
            self._diagnosticar(range(len(self.lotes)), guardar=True)
        elif terminaron:
            self._diagnosticar(terminaron)

    def _nuevo_dia(self):
        siguiente = date.fromisoformat(self.fecha) + timedelta(days=1)
        self.fecha, self.minuto = siguiente.isoformat(), 0
        self.lineas = [['-'] * (MINUTOS_DIA // PASO) for _ in LOTES]
        self.eventos = []
        self._purgar(siguiente)

    def _diagnosticar(self, indices, guardar=False):
        indices = list(indices)
        resultados, lat = self.diag.predecir([lectura(self.lotes[i], self.minuto) for i in indices])
        self.latencias.append(lat)
        self.predicciones += len(indices)
        filas = []
        for i, r in zip(indices, resultados):
            l = self.lotes[i]
            previo = l['estado']
            aplicar_diagnostico(l, r, self.umbral)
            if l['estado'] == 'riego' and previo != 'riego':
                self._alerta(i)
            if l['estado'] == 'riego' and self.auto and self.res.nivel >= NIVEL_MINIMO_RIEGO:
                self._iniciar_riego(i)
            self.registro_api.appendleft({
                'hora': hm(self.minuto), 'lote': LOTES[i]['id'],
                'entrada': f"suelo={l['soil']:.0f} t={l['temp']:.1f} h={l['hum']:.0f} agua={l['water']:.0f} N={l['n']:.0f}",
                'p': round(l['prob'], 3), 'salida': {'riego': 'regar', 'regando': 'regando'}.get(l['estado'], 'no regar'),
                'latencia_ms': round(lat / max(1, len(indices)), 2)})
            if guardar:
                self.lineas[i][self.minuto // PASO] = CODIGO[l['estado']]
                filas.append(fila_instantanea(self.fecha, self.minuto, i, l))
        if filas:
            with db.engine.begin() as cx:
                cx.execute(insert(db.instantaneas), filas)

    def _evento(self, i, tipo, texto, m3=0.0):
        e = {'fecha': self.fecha, 'minuto': self.minuto, 'lote': i, 'tipo': tipo, 'texto': texto, 'agua_m3': m3}
        self.eventos.append(e)
        with db.engine.begin() as cx:
            cx.execute(insert(db.eventos), [e])

    def _alerta(self, i):
        l, meta = self.lotes[i], LOTES[i]
        m3 = round(l['m3'])
        self._evento(i, 'alerta', f"{meta['nombre']} necesita riego: {m3} m³")
        asunto = f"{meta['nombre']} ({meta['cultivo']} {meta['variedad']}) necesita riego"
        parrafos = [f"A las {hm(self.minuto)} del {etiqueta_fecha(self.fecha)}, el {meta['nombre']} "
                    f"({meta['cultivo']} {meta['variedad']}, {meta['ha']} ha) necesita riego.",
                    f"Agua recomendada: {m3} m³ ({l['mm']:.1f} mm). Probabilidad de riego: {round(l['prob'] * 100)} %."]
        if self.notif.avisar('alerta', asunto, parrafos, hm(self.minuto)) is not None:
            self.aviso_id += 1
            self.aviso = f"Aviso por correo a los usuarios registrados: {meta['nombre']} necesita {m3} m³ de agua."

    def _evento_reservorio(self, tipo, texto, m3):
        self._evento(-1, tipo, texto, m3)
        if tipo != 'camiones':
            return
        r = self.res
        asunto = f'Reservorio al {r.nivel:.0f} %: camiones cisterna en camino'
        c = r.cisterna
        parrafos = [f'A las {hm(self.minuto)} del {etiqueta_fecha(self.fecha)}, el reservorio del fundo bajó al '
                    f'{r.nivel:.0f} % ({round(r.m3)} m³ de {CAPACIDAD_M3} m³).',
                    f"Se enviaron {c['camiones']} camiones cisterna de {M3_CAMION} m³ ({c['carga']} m³ en total). "
                    f'Llegan en unos {LLEGADA} minutos y descargan en un solo viaje hasta dejar el reservorio '
                    f'cerca del {NIVEL_LLENO} %.']
        if self.notif.avisar('reservorio', asunto, parrafos, hm(self.minuto)) is not None:
            self.aviso_id += 1
            self.aviso = f"Reservorio al {r.nivel:.0f} %: se enviaron camiones cisterna con {c['carga']} m³. Se avisó por correo."

    def _iniciar_riego(self, i):
        l = self.lotes[i]
        if l['irr'] > 0:
            return 'El lote ya se está regando.'
        if self.res.nivel < NIVEL_MINIMO_RIEGO:
            return f'El reservorio está al {self.res.nivel:.0f} %: espera a los camiones cisterna para regar.'
        m3, mm = round(l['m3']), l['mm']
        l['irr'] = max(20, min(120, math.ceil((830 - l['soil']) / 3)))
        self.res.consumir(m3)
        for x in self.lotes:
            x['water'] = self.res.nivel
        l['estado'] = 'regando'
        self._evento(i, 'riego', f"{LOTES[i]['nombre']}: riego de {m3} m³ ({mm:.1f} mm)", m3)
        return None

    # ---------- acciones de la API ----------
    def controlar(self, corriendo=None, auto=None):
        with self.lock:
            if corriendo is not None:
                self.corriendo = corriendo
            if auto is not None:
                self.auto = auto
                if auto:
                    for i, l in enumerate(self.lotes):
                        if l['estado'] == 'riego' and self.res.nivel >= NIVEL_MINIMO_RIEGO:
                            self._iniciar_riego(i)

    def regar(self, i):
        """Devuelve None si se inició el riego, o el motivo por el que no se pudo."""
        with self.lock:
            return self._iniciar_riego(i)

    def editar(self, i, valores):
        with self.lock:
            l = self.lotes[i]
            if 'temperature' in valores:
                l['tOff'] += valores['temperature'] - l['temp']
                l['temp'] = valores['temperature']
            if 'air_humidity' in valores:
                l['hOff'] += valores['air_humidity'] - l['hum']
                l['hum'] = valores['air_humidity']
            if 'soil_moisture' in valores:
                l['soil'] = valores['soil_moisture']
            if 'water_level' in valores:
                self.res.fijar(valores['water_level'])
                for x in self.lotes:
                    x['water'] = self.res.nivel
            if 'N' in valores:
                l['n'] = valores['N']
            self._diagnosticar([i])

    # ---------- lecturas para la API ----------
    def lote_publico(self, i, l):
        meta = LOTES[i]
        return {'id': meta['id'], 'nombre': meta['nombre'], 'cultivo': meta['cultivo'], 'variedad': meta['variedad'],
                'ha': meta['ha'],
                'soil_moisture': round(l['soil'], 1), 'temperature': round(l['temp'], 1),
                'air_humidity': round(l['hum'], 1), 'water_level': round(l['water'], 1), 'N': round(l['n'], 1),
                'probabilidad': round(l['prob'], 4), 'prob_suelo': round(l['ps'], 4),
                'prob_ambiental': round(l['pa'], 4), 'estado': l['estado'],
                'agua_m3': round(l['m3'], 1), 'agua_mm': round(l['mm'], 2), 'riego_restante': int(l['irr'])}

    def estado(self):
        with self.lock:
            lotes = [self.lote_publico(i, l) for i, l in enumerate(self.lotes)]
            riegos = [e for e in self.eventos if e['tipo'] == 'riego']
            return {
                'fecha': self.fecha, 'fecha_etiqueta': etiqueta_fecha(self.fecha),
                'minuto': self.minuto, 'hora': hm(self.minuto),
                'corriendo': self.corriendo, 'velocidades': [],
                'auto': self.auto, 'aviso': self.aviso, 'aviso_id': self.aviso_id,
                'reservorio': self.res.publico(),
                'lotes': lotes,
                'resumen': {
                    'lotes_riego': sum(1 for l in lotes if l['estado'] == 'riego'),
                    'agua_requerida_m3': round(sum(l['agua_m3'] for l in lotes if l['estado'] == 'riego'), 1),
                    'riegos_hoy': len(riegos),
                    'agua_regada_m3': round(sum(e['agua_m3'] or 0 for e in riegos), 1),
                },
                'lineas': [''.join(x) for x in self.lineas],
                'eventos': [{**e, 'hora': hm(e['minuto'])} for e in reversed(self.eventos[-40:])],
            }
