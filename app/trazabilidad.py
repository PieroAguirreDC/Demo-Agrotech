"""Trazabilidad de las jabas de arándano desde la cosecha hasta la salida a planta.

Cada viaje junta las jabas cosechadas en un lote y pasa por cuatro etapas, cada una
entre dos marcajes (lecturas del QR de la jaba o del código del viaje):

  campo      cosecha            -> despacho del lote
  tránsito   despacho del lote  -> recepción en el acopio
  acopio     recepción          -> paletizado
  despacho   paletizado         -> salida a planta

Cada etapa tiene un tiempo límite en amarillo y otro en rojo. Mientras la fruta espera
fuera del frío pierde peso por deshidratación, y lo pierde más rápido con calor y aire
seco; por eso los límites se acortan y la merma sube cuando el déficit de presión de
vapor (VPD) es alto.

Los marcajes son simulados con una semilla por fecha: un mismo día siempre tiene los
mismos viajes, así lo que ya se vio en vivo no cambia al recargar o reiniciar.
"""
import math
import random
import re
from datetime import date
from functools import lru_cache

from .simulacion import LOTES, etiqueta_fecha, hm

JABA_KG = 1.5                     # 12 clamshells de 125 g
VIAJES_POR_LOTE = 10
INICIO_DESPACHOS = 6 * 60 + 30    # primer despacho de campo del día (06:30)
BASE_ACOPIO = 21.0                # °C de referencia bajo el techo del acopio
FIN_DIA = 1439

ETAPAS = [
    {'id': 'campo', 'nombre': 'Campo', 'desde': 'Cosecha', 'hasta': 'Despacho del lote',
     'amarillo': 20, 'rojo': 25, 'merma_h': 0.20},
    {'id': 'transito', 'nombre': 'Tránsito', 'desde': 'Despacho del lote', 'hasta': 'Recepción en acopio',
     'amarillo': 25, 'rojo': 30, 'merma_h': 0.24},
    {'id': 'acopio', 'nombre': 'Acopio y paletizado', 'desde': 'Recepción en acopio', 'hasta': 'Paletizado',
     'amarillo': 20, 'rojo': 30, 'merma_h': 0.29},
    {'id': 'despacho', 'nombre': 'Despacho a planta', 'desde': 'Paletizado', 'hasta': 'Salida a planta',
     'amarillo': 10, 'rojo': 15, 'merma_h': 0.20},
]
MARCAJES = ['Cosecha', 'Despacho del lote', 'Recepción en acopio', 'Paletizado', 'Salida a planta']

# Minutos que dura cada etapa en un viaje normal y en uno con demora (pasa el límite rojo).
NORMAL = [(6, 16), (12, 22), (6, 16), (4, 9)]
DEMORA = [(30, 34), (36, 42), (36, 42), (18, 22)]
PLACAS = ['ARD-101', 'ARD-214', 'ARD-327', 'ARD-438', 'ARD-542', 'ARD-659']
NIVELES = {'ok': 0, 'amarillo': 1, 'rojo': 2}

_ID_LOTE = '|'.join(re.escape(m['id']) for m in LOTES)
RE_JABA = re.compile(rf'^J(\d{{8}})({_ID_LOTE})(\d{{2}})(\d{{2}})$')
RE_VIAJE = re.compile(rf'^V(\d{{8}})-({_ID_LOTE})-(\d{{2}})$')
RE_PALLET = re.compile(r'^PAL(\d{8})-(\d{3})$')
RE_PLACA = re.compile(r'^([A-Z]{3})-?(\d{3})$')


class CodigoInvalido(ValueError):
    pass


# ---------- clima ----------
def clima(base, minuto):
    """Temperatura (°C), humedad relativa (%) y VPD (kPa) con el ciclo diario de los lotes."""
    t = base + 7 * math.sin(((minuto / 60) - 9) / 24 * 2 * math.pi)
    hr = max(10.0, min(100.0, 80 - 2 * (t - 14)))
    vpd = 0.6108 * math.exp(17.27 * t / (t + 237.3)) * (1 - hr / 100)
    return t, hr, vpd


def factor_clima(vpd):
    """Con aire más seco la fruta se deshidrata antes: el factor baja, los límites se acortan y la merma sube."""
    return max(0.75, min(1.1, 1.1 - 0.12 * vpd))


def nivel(minutos, amarillo, rojo):
    """Nivel de una etapa en curso según los minutos que lleva en ella."""
    return 'rojo' if minutos >= rojo else ('amarillo' if minutos >= amarillo else 'ok')


def nivel_hecha(minutos, amarillo, rojo):
    """Una etapa terminada pasó un límite solo si duró más que él: al llegar justo al límite ya había salido."""
    return 'rojo' if minutos > rojo else ('amarillo' if minutos > amarillo else 'ok')


def peor(niveles):
    return max(niveles, key=NIVELES.get, default='ok')


# ---------- viajes simulados ----------
@lru_cache(maxsize=16)
def viajes_del_dia(fecha):
    """Genera los viajes de un día. Uno de cada cuatro viajes se demora en una etapa que va rotando."""
    d = date.fromisoformat(fecha)
    ymd = d.strftime('%Y%m%d')
    rnd = random.Random(d.toordinal() * 7919)
    viajes = []
    for i, meta in enumerate(LOTES):
        for k in range(VIAJES_POR_LOTE):
            despacho = INICIO_DESPACHOS + i * 8 + k * 60 + rnd.randint(-4, 4)
            demora = (i + k // 4) % 4 if k % 4 == 0 else None
            duraciones = [rnd.randint(*(DEMORA[e] if e == demora else NORMAL[e])) for e in range(4)]
            jabas = rnd.randint(18, 30)
            marcas = [despacho - duraciones[0]]
            for x in duraciones:
                marcas.append(marcas[-1] + x)
            etapas = []
            for e, et in enumerate(ETAPAS):
                base = meta['base'] if e < 2 else BASE_ACOPIO
                t, hr, vpd = clima(base, marcas[e])
                f = factor_clima(vpd)
                etapas.append({'id': et['id'], 'inicio': marcas[e], 'fin': marcas[e + 1], 'minutos': duraciones[e],
                               'amarillo': round(et['amarillo'] * f), 'rojo': round(et['rojo'] * f),
                               'merma_h': et['merma_h'] / f, 'temperatura': round(t, 1), 'humedad': round(hr),
                               'vpd': round(vpd, 2)})
            viajes.append({'lote': i, 'k': k + 1, 'codigo': f'V{ymd}-{meta["id"]}-{k + 1:02d}',
                           'placa': PLACAS[(i + k) % len(PLACAS)], 'jabas': jabas, 'kg': jabas * JABA_KG,
                           'marcas': marcas, 'etapas': etapas, 'ymd': ymd})
    viajes.sort(key=lambda v: (v['marcas'][0], v['lote']))
    for n, v in enumerate(viajes, 1):
        v['n'] = n
        v['pallet'] = f'PAL{ymd}-{n:03d}'
    return tuple(viajes)


def alertas_del_dia(fecha):
    """Momento en que cada viaje llega al límite amarillo o rojo de una etapa, ordenado por hora."""
    alertas = []
    for v in viajes_del_dia(fecha):
        for e, et in enumerate(v['etapas']):
            for niv in ('amarillo', 'rojo'):
                momento = et['inicio'] + et[niv]
                if momento < et['fin']:
                    alertas.append({'minuto': momento, 'nivel': niv, 'viaje': v, 'etapa': e})
    alertas.sort(key=lambda a: (a['minuto'], a['viaje']['n']))
    return alertas


# ---------- estado de un viaje en un minuto ----------
def etapa_actual(v, m):
    """Índice de la etapa en curso (0-3), 4 si ya salió a planta o None si aún no se cosecha."""
    if m < v['marcas'][0]:
        return None
    for e in range(4):
        if m < v['marcas'][e + 1]:
            return e
    return 4


def merma_pct(v, m):
    total = 0.0
    for et in v['etapas']:
        if m <= et['inicio']:
            break
        total += (min(m, et['fin']) - et['inicio']) / 60 * et['merma_h']
    return total


def resumen_viaje(v, m):
    e = etapa_actual(v, m)
    meta = LOTES[v['lote']]
    niveles = []
    for x, et in enumerate(v['etapas']):
        if x < e:
            niveles.append(nivel_hecha(et['minutos'], et['amarillo'], et['rojo']))
        elif x == e:
            niveles.append(nivel(m - et['inicio'], et['amarillo'], et['rojo']))
    merma = merma_pct(v, m)
    r = {'codigo': v['codigo'], 'n': v['n'], 'lote': meta['id'], 'lote_nombre': meta['nombre'],
         'variedad': meta['variedad'], 'placa': v['placa'], 'pallet': v['pallet'], 'jabas': v['jabas'],
         'kg': round(v['kg'], 1), 'cosecha': hm(v['marcas'][0]), 'nivel': peor(niveles),
         'merma_pct': round(merma, 3), 'merma_kg': round(v['kg'] * merma / 100, 2)}
    if e == 4:
        r.update(etapa='planta', etapa_nombre='En planta', llegada=hm(v['marcas'][4]),
                 total_min=v['marcas'][4] - v['marcas'][0])
    else:
        et = v['etapas'][e]
        r.update(etapa=et['id'], etapa_nombre=ETAPAS[e]['nombre'], minutos=m - et['inicio'],
                 amarillo=et['amarillo'], rojo=et['rojo'], nivel_etapa=niveles[-1],
                 total_min=m - v['marcas'][0])
    return r


def detalle_viaje(v, m):
    """Resumen más la línea de tiempo de los cinco marcajes y las cuatro etapas."""
    e = etapa_actual(v, m)
    r = resumen_viaje(v, m)
    r['marcajes'] = [{'nombre': MARCAJES[x], 'hora': hm(v['marcas'][x]) if x <= e else None, 'hecho': x <= e}
                     for x in range(5)]
    etapas = []
    for x, et in enumerate(v['etapas']):
        base = {'id': et['id'], 'nombre': ETAPAS[x]['nombre'], 'desde': ETAPAS[x]['desde'],
                'hasta': ETAPAS[x]['hasta'], 'amarillo': et['amarillo'], 'rojo': et['rojo'],
                'temperatura': et['temperatura'], 'humedad': et['humedad'], 'vpd': et['vpd']}
        if x < e:
            base.update(estado='hecha', minutos=et['minutos'],
                        nivel=nivel_hecha(et['minutos'], et['amarillo'], et['rojo']))
        elif x == e:
            base.update(estado='en curso', minutos=m - et['inicio'],
                        nivel=nivel(m - et['inicio'], et['amarillo'], et['rojo']))
        else:
            base.update(estado='pendiente', minutos=None, nivel=None)
        etapas.append(base)
    r['etapas'] = etapas
    r['qr_desde'] = f"J{v['ymd']}{r['lote']}{v['k']:02d}01"
    r['qr_hasta'] = f"J{v['ymd']}{r['lote']}{v['k']:02d}{v['jabas']:02d}"
    return r


def texto_alerta(a):
    v, et = a['viaje'], ETAPAS[a['etapa']]
    lim = v['etapas'][a['etapa']][a['nivel']]
    lote = LOTES[v['lote']]['nombre']
    if a['nivel'] == 'rojo':
        return f"{v['codigo']} ({lote}) pasó el límite rojo de {lim} min en {et['nombre'].lower()}"
    return f"{v['codigo']} ({lote}) lleva {lim} min en {et['nombre'].lower()}"


# ---------- vista de un día ----------
def tablero(fecha, m):
    """Todo lo que muestra la pestaña Trazabilidad para un día visto en el minuto m."""
    viajes = viajes_del_dia(fecha)
    iniciados = [v for v in viajes if v['marcas'][0] <= m]
    resumenes = [resumen_viaje(v, m) for v in iniciados]
    en_planta = [r for r in resumenes if r['etapa'] == 'planta']
    en_curso = [r for r in resumenes if r['etapa'] != 'planta']

    columnas = {et['id']: [] for et in ETAPAS}
    for r in sorted(en_curso, key=lambda r: -r['minutos'] / r['rojo']):
        columnas[r['etapa']].append(r)

    alertas = []
    for a in alertas_del_dia(fecha):
        if a['minuto'] > m:
            break
        fin = a['viaje']['etapas'][a['etapa']]['fin']
        alertas.append({'minuto': a['minuto'], 'hora': hm(a['minuto']), 'nivel': a['nivel'],
                        'viaje': a['viaje']['codigo'], 'lote': LOTES[a['viaje']['lote']]['id'],
                        'etapa': ETAPAS[a['etapa']]['id'], 'texto': texto_alerta(a),
                        'resuelta': fin <= m, 'resuelta_hora': hm(fin) if fin <= m else None})
    alertas.reverse()

    tiempos = []
    for e, et in enumerate(ETAPAS):
        hechas = [v['etapas'][e] for v in iniciados if v['etapas'][e]['fin'] <= m]
        dur = [x['minutos'] for x in hechas]
        tiempos.append({'etapa': et['id'], 'nombre': et['nombre'], 'amarillo': et['amarillo'], 'rojo': et['rojo'],
                        'viajes': len(dur), 'promedio': round(sum(dur) / len(dur), 1) if dur else None,
                        'maximo': max(dur) if dur else None,
                        'sobre_amarillo': sum(1 for x in hechas if x['amarillo'] < x['minutos'] <= x['rojo']),
                        'sobre_rojo': sum(1 for x in hechas if x['minutos'] > x['rojo'])})

    kg = sum(r['kg'] for r in resumenes)
    kg_perdidos = sum(r['merma_kg'] for r in resumenes)
    kpis = {
        'viajes_dia': len(viajes), 'viajes_iniciados': len(resumenes), 'viajes_en_curso': len(en_curso),
        'viajes_en_planta': len(en_planta), 'en_rojo_ahora': sum(1 for r in en_curso if r['nivel_etapa'] == 'rojo'),
        'jabas': sum(r['jabas'] for r in resumenes), 'kg': round(kg, 1),
        'kg_en_planta': round(sum(r['kg'] for r in en_planta), 1),
        'merma_pct': round(kg_perdidos / kg * 100, 3) if kg else 0.0, 'kg_perdidos': round(kg_perdidos, 1),
        'alertas_amarillas': sum(1 for a in alertas if a['nivel'] == 'amarillo'),
        'alertas_rojas': sum(1 for a in alertas if a['nivel'] == 'rojo'),
        'tiempo_promedio_min': round(sum(r['total_min'] for r in en_planta) / len(en_planta), 1) if en_planta else None,
        'a_tiempo_pct': round(sum(1 for r in en_planta if r['nivel'] != 'rojo') / len(en_planta) * 100, 1)
        if en_planta else None,
    }
    return {
        'fecha': fecha, 'fecha_etiqueta': etiqueta_fecha(fecha), 'minuto': m, 'hora': hm(m),
        'primer_marcaje': hm(viajes[0]['marcas'][0]) if viajes else None,
        'etapas': [{k: et[k] for k in ('id', 'nombre', 'desde', 'hasta', 'amarillo', 'rojo', 'merma_h')} for et in ETAPAS],
        'kpis': kpis, 'columnas': columnas, 'alertas': alertas, 'tiempos': tiempos,
        'viajes': sorted(resumenes, key=lambda r: -r['n']),
    }


# ---------- búsqueda por código ----------
def interpretar(codigo):
    """Reconoce el código y devuelve (tipo, fecha o None, función que dice si un viaje coincide)."""
    c = re.sub(r'\s+', '', codigo or '').upper()

    def fecha_de(ymd):
        try:
            return date(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:])).isoformat()
        except ValueError:
            raise CodigoInvalido('La fecha dentro del código no es válida.')

    if (g := RE_JABA.match(c)):
        lote, k, j = g.group(2), int(g.group(3)), int(g.group(4))
        return 'jaba', fecha_de(g.group(1)), lambda v: (LOTES[v['lote']]['id'] == lote and v['k'] == k
                                                        and 1 <= j <= v['jabas'])
    if (g := RE_VIAJE.match(c)):
        lote, k = g.group(2), int(g.group(3))
        return 'viaje', fecha_de(g.group(1)), lambda v: LOTES[v['lote']]['id'] == lote and v['k'] == k
    if (g := RE_PALLET.match(c)):
        n = int(g.group(2))
        return 'pallet', fecha_de(g.group(1)), lambda v: v['n'] == n
    if (g := RE_PLACA.match(c)):
        placa = f'{g.group(1)}-{g.group(2)}'
        return 'placa', None, lambda v: v['placa'] == placa
    raise CodigoInvalido('Escribe el QR de una jaba, el código de un viaje, un pallet o una placa.')


def buscar(codigo, fecha, m):
    """Viajes que coinciden con el código en el día dado y hasta el minuto m (los futuros no aparecen)."""
    tipo, _, coincide = interpretar(codigo)
    viajes = [detalle_viaje(v, m) for v in viajes_del_dia(fecha) if coincide(v) and v['marcas'][0] <= m]
    r = {'codigo': re.sub(r'\s+', '', codigo).upper(), 'tipo': tipo, 'fecha': fecha,
         'fecha_etiqueta': etiqueta_fecha(fecha), 'viajes': viajes}
    if tipo == 'jaba' and viajes:
        r['jaba'] = {'qr': r['codigo'], 'numero': int(r['codigo'][-2:]), 'de': viajes[0]['jabas'], 'kg': JABA_KG}
    return r


# ---------- avisos por correo ----------
class AvisosTrazabilidad:
    """Manda por correo cada alerta roja a medida que ocurre en la simulación."""
    VENTANA = 15   # minutos: tras un apagado largo no se mandan alertas viejas de golpe

    def __init__(self, notificador, fecha, minuto):
        self.notif = notificador
        self.visto = (fecha, minuto)

    def revisar(self, fecha, minuto):
        if (fecha, minuto) <= self.visto:
            return 0
        desde = self.visto[1] if self.visto[0] == fecha else -1
        self.visto = (fecha, minuto)
        enviadas = 0
        for a in alertas_del_dia(fecha):
            if a['nivel'] != 'rojo' or not (desde < a['minuto'] <= minuto) or minuto - a['minuto'] > self.VENTANA:
                continue
            v, et = a['viaje'], ETAPAS[a['etapa']]
            meta = LOTES[v['lote']]
            lim = v['etapas'][a['etapa']]['rojo']
            merma = merma_pct(v, a['minuto'])
            asunto = f"Alerta roja: viaje {v['codigo']} en {et['nombre'].lower()}"
            parrafos = [
                f"A las {hm(a['minuto'])} del {etiqueta_fecha(fecha)}, el viaje {v['codigo']} del {meta['nombre']} "
                f"(arándano {meta['variedad']}, {v['jabas']} jabas, placa {v['placa']}) pasó el límite rojo de "
                f"{lim} min en la etapa {et['nombre'].lower()} ({et['desde'].lower()} a {et['hasta'].lower()}).",
                f"Merma estimada del viaje hasta ahora: {merma:.2f} % ({v['kg'] * merma / 100:.2f} kg). "
                f"Revisa la pestaña Trazabilidad del dashboard.",
            ]
            if self.notif.avisar('trazabilidad', asunto, parrafos, hm(a['minuto'])) is not None:
                enviadas += 1
        return enviadas
