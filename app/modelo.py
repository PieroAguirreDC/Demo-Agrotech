"""Carga de los modelos entrenados y diagnóstico combinado de necesidad de riego."""
import json
import time
from pathlib import Path

import joblib
import numpy as np

RAIZ = Path(__file__).resolve().parent.parent
MODELOS = RAIZ / 'models'

HUMEDAD_SUELO_OBJETIVO = 830   # lectura del sensor a la que se lleva el suelo al regar


class Diagnosticador:
    """Combina el modelo de suelo y el modelo ambiental sobre un mismo juego de variables.

    Variables de entrada (unitarias para cada lote):
      soil_moisture, temperature, air_humidity, water_level, N, hora
    La humedad del aire alimenta a ambos modelos (en el modelo ambiental se llama humidity).
    """

    def __init__(self):
        self.suelo = joblib.load(MODELOS / 'modelo_suelo.pkl')
        self.ambiental = joblib.load(MODELOS / 'modelo_ambiental.pkl')
        self.metricas = json.loads((MODELOS / 'metricas.json').read_text(encoding='utf-8'))
        comb = self.metricas['combinacion']
        self.peso_suelo = comb['peso_suelo']
        self.peso_ambiental = comb['peso_ambiental']
        self.umbral = comb['umbral']
        self.f_suelo = self.metricas['suelo']['features']
        self.f_ambiental = self.metricas['ambiental']['features']
        # Árboles de cada bosque, para promediar sus probabilidades directamente:
        # da el mismo resultado que predict_proba pero ~10 veces más rápido en lotes pequeños.
        self._arboles_suelo = [e.tree_ for e in self.suelo.estimators_]
        self._arboles_ambiental = [e.tree_ for e in self.ambiental.estimators_]
        self._clase_riego_suelo = list(self.suelo.classes_).index(1)
        self._clase_riego_ambiental = list(self.ambiental.classes_).index(1)

    @staticmethod
    def _probabilidad(arboles, clase, X):
        acumulado = 0
        for arbol in arboles:
            v = arbol.predict(X)
            acumulado = acumulado + v / v.sum(axis=1, keepdims=True)
        return (acumulado / len(arboles))[:, clase]

    def predecir(self, lecturas):
        """lecturas: lista de dicts con las 6 variables. Devuelve (resultados, latencia_ms)."""
        t0 = time.perf_counter()
        origen = {'soil_moisture': 'soil_moisture', 'temperature': 'temperature',
                  'air_humidity': 'air_humidity', 'humidity': 'air_humidity',
                  'water_level': 'water_level', 'N': 'N', 'hora': 'hora'}
        X_s = np.array([[float(l[origen[f]]) for f in self.f_suelo] for l in lecturas], dtype=np.float32)
        X_a = np.array([[float(l[origen[f]]) for f in self.f_ambiental] for l in lecturas], dtype=np.float32)
        ps = self._probabilidad(self._arboles_suelo, self._clase_riego_suelo, X_s)
        pa = self._probabilidad(self._arboles_ambiental, self._clase_riego_ambiental, X_a)
        p = self.peso_suelo * ps + self.peso_ambiental * pa
        latencia = (time.perf_counter() - t0) * 1000
        resultados = []
        for i, lec in enumerate(lecturas):
            resultados.append({
                'prob_suelo': float(ps[i]),
                'prob_ambiental': float(pa[i]),
                'probabilidad': float(p[i]),
                'necesita_riego': int(p[i] >= self.umbral),
                'variable_decisiva': 'soil_moisture' if self.peso_suelo * ps[i] >= self.peso_ambiental * pa[i] else 'air_humidity',
            })
        return resultados, latencia


def agua_requerida(soil_moisture, temperature, area_ha):
    """Lámina (mm) y volumen (m³) para llevar el suelo a la humedad objetivo.

    No sale del modelo (que solo clasifica): es una regla agronómica simple
    proporcional al déficit de humedad, con un ajuste por calor.
    """
    mm = max(0.0, (HUMEDAD_SUELO_OBJETIVO - soil_moisture) / 16) * (1 + max(0.0, temperature - 25) * 0.03)
    return round(mm, 2), round(mm * area_ha * 10, 1)


def psi(estadistica, observados):
    """Population Stability Index entre la distribución de entrenamiento y los datos nuevos."""
    cortes = np.array(estadistica['cortes'], dtype=float)
    esperado = np.array(estadistica.get('proporciones') or [], dtype=float)
    if len(cortes) < 3 or len(esperado) != len(cortes) - 1 or len(observados) == 0:
        return 0.0
    bordes = cortes.copy()
    bordes[0], bordes[-1] = -np.inf, np.inf
    obs = np.histogram(observados, bordes)[0] / len(observados)
    esperado, obs = np.clip(esperado, 1e-4, None), np.clip(obs, 1e-4, None)
    return float(np.sum((obs - esperado) * np.log(obs / esperado)))
