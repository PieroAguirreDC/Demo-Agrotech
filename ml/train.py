"""Entrenamiento de los dos modelos Random Forest del sistema de riego.

Reproduce las secciones 4 a 8 del notebook (preparación, selección, entrenamiento,
evaluación e interpretabilidad) y guarda en models/:

  - modelo_suelo.pkl      (humedad del suelo, temperatura, humedad del aire)
  - modelo_ambiental.pkl  (temperatura, humedad, nivel de agua, N, hora)
  - metricas.json         (métricas de prueba, comparación, importancias y
                           estadísticas de entrenamiento para detectar drift)

Uso:  python -m ml.train
"""
import json
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (accuracy_score, average_precision_score, confusion_matrix,
                             f1_score, fbeta_score, make_scorer, precision_score,
                             recall_score, roc_auc_score)
from sklearn.model_selection import (RandomizedSearchCV, StratifiedKFold,
                                     cross_validate, train_test_split)
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier

RAIZ = Path(__file__).resolve().parent.parent
DATOS = RAIZ / 'data'
MODELOS = RAIZ / 'models'

FEATURES_SUELO = ['soil_moisture', 'temperature', 'air_humidity']
FEATURES_AMBIENTAL = ['temperature', 'humidity', 'water_level', 'N', 'hora']

# F2: combina precision y recall, con el doble de peso para el recall
F2 = make_scorer(fbeta_score, beta=2)
CV = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)


# ---------- 4. Preparación de los datos ----------
def cargar_suelo():
    df = pd.read_csv(DATOS / 'sensor_suelo.csv')
    df = df.rename(columns={'Soil Moisture': 'soil_moisture', 'Temperature': 'temperature',
                            'Air Humidity': 'air_humidity', 'Pump Data': 'riego'})
    df = df.drop_duplicates()
    return df[FEATURES_SUELO], df['riego'].astype(int)


def cargar_ambiental():
    df = pd.read_csv(DATOS / 'estacion_iot.csv.zip')
    df = df.rename(columns={'tempreature': 'temperature'})
    df = df.dropna(subset=['date']).drop_duplicates()
    df['date'] = pd.to_datetime(df['date'])
    df['hora'] = df['date'].dt.hour
    # Se descartan Watering_plant_pump_OFF (complemento del objetivo), los otros
    # actuadores, y P y K (correlación 1.00 con N).
    return df[FEATURES_AMBIENTAL], df['Watering_plant_pump_ON'].astype(int)


# ---------- 5. Selección del modelo ----------
MODELOS_BASE = {
    'Base (clase mayoritaria)': DummyClassifier(strategy='most_frequent'),
    'Regresión logística': make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000)),
    'KNN (k=5)': make_pipeline(StandardScaler(), KNeighborsClassifier()),
    'Árbol de decisión': DecisionTreeClassifier(random_state=42),
    'Random Forest': RandomForestClassifier(random_state=42),
}

# ---------- 6. Entrenamiento ----------
PARAM_DIST = {
    'n_estimators': [100, 200, 300],
    'max_depth': [None, 5, 10, 20],
    'min_samples_split': [2, 5, 10],
    'min_samples_leaf': [1, 2, 4],
    'max_features': ['sqrt', 'log2', None],
    'class_weight': [None, 'balanced'],
}


def metricas(y, y_pred, y_prob=None):
    out = {
        'accuracy': accuracy_score(y, y_pred),
        'precision': precision_score(y, y_pred, zero_division=0),
        'recall': recall_score(y, y_pred, zero_division=0),
        'f1': f1_score(y, y_pred, zero_division=0),
        'f2': fbeta_score(y, y_pred, beta=2, zero_division=0),
    }
    if y_prob is not None:
        out['roc_auc'] = roc_auc_score(y, y_prob)
        out['pr_auc'] = average_precision_score(y, y_prob)
    return {k: round(float(v), 4) for k, v in out.items()}


def estadisticas_entrenamiento(X):
    """Media, desviación y deciles de cada variable: referencia para el drift (PSI)."""
    est = {}
    for col in X.columns:
        v = X[col].astype(float).values
        cortes = np.unique(np.quantile(v, np.linspace(0, 1, 11)))
        bordes = cortes.copy()
        if len(bordes) >= 3:
            bordes[0], bordes[-1] = -np.inf, np.inf
            proporciones = (np.histogram(v, bordes)[0] / len(v)).round(6).tolist()
        else:
            proporciones = []
        est[col] = {
            'media': round(float(v.mean()), 4),
            'desv': round(float(v.std()), 4),
            'cortes': [float(c) for c in cortes],
            'proporciones': proporciones,
        }
    return est


def entrenar(nombre, X, y, variable_clave):
    print(f'\n===== Modelo {nombre} =====')
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.20, stratify=y, random_state=42)

    comparacion = {}
    for nombre_m, modelo in MODELOS_BASE.items():
        r = cross_validate(modelo, X_train, y_train, cv=CV,
                           scoring=['accuracy', 'precision', 'recall', 'f1'], n_jobs=-1)
        ajustado = clone(modelo).fit(X_train, y_train)
        comparacion[nombre_m] = {
            'cv': {m: round(float(r[f'test_{m}'].mean()), 4) for m in ['accuracy', 'precision', 'recall', 'f1']},
            'test': metricas(y_test, ajustado.predict(X_test)),
        }
        print(f"  {nombre_m:26s} CV f1={comparacion[nombre_m]['cv']['f1']:.4f}  test acc={comparacion[nombre_m]['test']['accuracy']:.4f}")

    busqueda = RandomizedSearchCV(
        RandomForestClassifier(random_state=42), param_distributions=PARAM_DIST, n_iter=20,
        scoring={'f2': F2, 'recall': 'recall', 'f1': 'f1', 'accuracy': 'accuracy'},
        refit='f2', cv=CV, return_train_score=True, random_state=42, n_jobs=-1)
    inicio = time.time()
    busqueda.fit(X_train, y_train)
    duracion = time.time() - inicio
    modelo = busqueda.best_estimator_
    modelo.set_params(n_jobs=1)
    i = busqueda.best_index_
    cvr = busqueda.cv_results_

    y_pred = modelo.predict(X_test)
    y_prob = modelo.predict_proba(X_test)[:, 1]
    tn, fp, fn, tp = confusion_matrix(y_test, y_pred).ravel()

    imp_gini = dict(zip(X.columns, modelo.feature_importances_.round(4).tolist()))
    perm = permutation_importance(modelo, X_test, y_test, scoring=F2, n_repeats=10,
                                  random_state=42, n_jobs=-1)
    imp_perm = dict(zip(X.columns, perm.importances_mean.round(4).tolist()))

    # ¿Una sola regla de umbral basta? (árbol de profundidad 1)
    stump = DecisionTreeClassifier(max_depth=1, random_state=42).fit(X_train[[variable_clave]], y_train)
    regla = metricas(y_test, stump.predict(X_test[[variable_clave]]))

    params = {k: (v if v is None or isinstance(v, (int, float, str)) else str(v))
              for k, v in busqueda.best_params_.items()}
    resultado = {
        'features': list(X.columns),
        'n_train': int(len(y_train)), 'n_test': int(len(y_test)),
        'pct_riego': round(float(y.mean()), 4),
        'mejores_hiperparametros': params,
        'cv': {'f2': round(float(cvr['mean_test_f2'][i]), 4), 'f2_train': round(float(cvr['mean_train_f2'][i]), 4),
               'recall': round(float(cvr['mean_test_recall'][i]), 4), 'f1': round(float(cvr['mean_test_f1'][i]), 4),
               'accuracy': round(float(cvr['mean_test_accuracy'][i]), 4)},
        'tiempo_busqueda_s': round(duracion, 1),
        'test': metricas(y_test, y_pred, y_prob),
        'matriz_confusion': {'TN': int(tn), 'FP': int(fp), 'FN': int(fn), 'TP': int(tp)},
        'importancia_gini': imp_gini,
        'importancia_permutacion': imp_perm,
        'comparacion': comparacion,
        'regla_umbral': {'variable': variable_clave, 'umbral': round(float(stump.tree_.threshold[0]), 2), **regla},
        'estadisticas': estadisticas_entrenamiento(X_train),
    }
    print('  Mejores hiperparámetros:', params)
    print('  Prueba:', resultado['test'], resultado['matriz_confusion'])
    print('  Regla de un umbral:', resultado['regla_umbral'])
    return modelo, resultado


def main():
    MODELOS.mkdir(exist_ok=True)
    X_s, y_s = cargar_suelo()
    X_a, y_a = cargar_ambiental()
    modelo_s, res_s = entrenar('suelo', X_s, y_s, 'soil_moisture')
    modelo_a, res_a = entrenar('ambiental', X_a, y_a, 'humidity')
    joblib.dump(modelo_s, MODELOS / 'modelo_suelo.pkl', compress=3)
    joblib.dump(modelo_a, MODELOS / 'modelo_ambiental.pkl', compress=3)
    import sklearn
    meta = {
        'version_sklearn': sklearn.__version__,
        'combinacion': {'peso_suelo': 0.6, 'peso_ambiental': 0.4, 'umbral': 0.5},
        'suelo': res_s,
        'ambiental': res_a,
    }
    (MODELOS / 'metricas.json').write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding='utf-8')
    print('\nModelos y métricas guardados en', MODELOS)


if __name__ == '__main__':
    main()
