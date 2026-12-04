# RiegoIA · Sistema inteligente de riego

Dashboard web que diagnostica qué lotes de un fundo necesitan riego y cuánta agua aplicar, usando dos modelos **Random Forest** combinados. Proyecto del curso de Machine Learning (UPAO).

- **Campos:** estado en vivo de 6 lotes, línea de tiempo del día (como una cámara de seguridad) con los riegos aplicados, archivo de días anteriores que se va agregando cada día (hasta 90 días, elegibles desde un selector) y panel «Diagnóstico y ajuste» para probar escenarios moviendo las variables.
- **Usuarios y avisos:** los usuarios registran su correo y reciben un aviso cada vez que un lote necesita riego.
- **Dev · Monitoreo:** drift de las variables frente a los datos de entrenamiento, distribución de probabilidades, ficha del modelo y registro de predicciones.

Las lecturas de los sensores son simuladas (con ciclo diario de temperatura, evaporación y riego); el diagnóstico lo calculan los modelos entrenados. La simulación avanza con la fecha y la hora reales de Lima: cada medianoche el día que termina pasa al archivo.

## Cómo funciona el diagnóstico

Cada lote tiene un único juego de variables: humedad del suelo, temperatura, humedad del aire, nivel del reservorio, nitrógeno (N) y hora.

| Modelo | Variables | Peso |
|---|---|---|
| Suelo | humedad del suelo, temperatura, humedad del aire | 60 % |
| Ambiental | temperatura, humedad del aire, nivel del reservorio, N, hora | 40 % |

`probabilidad = 0.6 · p_suelo + 0.4 · p_ambiental`; si es ≥ 0.5 el lote **necesita riego**. Entre 0.3 y 0.5 se marca **vigilar**.

Agua recomendada: `mm = (830 − humedad_suelo) / 16 × (1 + 0.03 × max(0, T − 25))` y `m³ = mm × hectáreas × 10`.

## Reservorio y camiones cisterna

Los 6 lotes se riegan desde un reservorio de 6 000 m³ y cada riego descuenta sus m³. El reservorio solo se llena con camiones cisterna: cuando baja al 20 % se envían los camiones (de 30 m³ cada uno) con el agua necesaria para dejarlo cerca del 90 % y se avisa por correo a los usuarios. Tardan 60 minutos en llegar, descargan en 60 minutos y se retiran. Por debajo del 5 % no se puede regar.

## Estructura

```
app/            API FastAPI, simulación, correo y la interfaz web (app/static)
ml/train.py     entrenamiento de los dos modelos (búsqueda de hiperparámetros, métricas, importancias)
models/         modelos entrenados (.pkl) y metricas.json
data/           datasets usados para entrenar
notebooks/      notebook original de Google Colab exportado a .py
tests/          pruebas de la API (pytest)
render.yaml     despliegue en Render
```

## Ejecutar en local

Requiere Python 3.13.

```bash
python -m venv .venv
source .venv/bin/activate          # en Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
```

Abre http://localhost:8000 (la documentación de la API está en http://localhost:8000/docs). En local se usa una base SQLite (`riegoia.db`) que se crea sola.

Volver a entrenar los modelos (aprox. 1 minuto):

```bash
python -m ml.train
```

Pruebas:

```bash
pytest
```

## API

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/health` | Estado del servicio |
| POST | `/api/predict` | Diagnóstico para una lectura (`soil_moisture`, `temperature`, `air_humidity`, `water_level`, `N`, `hora`, `area_ha` opcional) |
| GET | `/api/estado` | Estado en vivo de los 6 lotes |
| POST | `/api/simulacion` | Pausar/reanudar y riego automático |
| POST | `/api/lotes/{id}/regar` | Iniciar el riego de un lote |
| PATCH | `/api/lotes/{id}` | Editar variables de un lote |
| GET | `/api/dias`, `/api/dias/{fecha}` | Días disponibles y actividad de un día |
| GET/POST/DELETE | `/api/usuarios` | Listar, registrar y dar de baja correos |
| POST | `/api/avisos/prueba` | Enviar un correo de prueba |
| GET | `/api/avisos` | Bandeja de envíos |
| GET | `/api/monitoreo` | Métricas de monitoreo del modelo |

Ejemplo:

```bash
curl -X POST http://localhost:8000/api/predict -H "content-type: application/json" \
  -d '{"soil_moisture": 520, "temperature": 31, "air_humidity": 35, "water_level": 80, "N": 230, "hora": 13, "area_ha": 2.5}'
```

## Despliegue en Render

1. En Render: **New > Blueprint**, conecta este repositorio y confirma. Se crean el servicio web `riegoia` y la base PostgreSQL `riegoia-db` (plan gratuito).
2. Cuando pida `BREVO_API_KEY` y `EMAIL_FROM`, escribe los valores (ver la sección de correo). Si se dejan vacíos la app funciona igual y los avisos quedan registrados como «no enviado».
3. Al terminar el despliegue, la app queda en `https://riegoia.onrender.com` (o el nombre que asigne Render).

Notas del plan gratuito: el servicio se duerme tras 15 minutos sin visitas y tarda cerca de un minuto en despertar; al despertar, la simulación recupera el tiempo que estuvo dormida (si fueron varios días, los genera como archivo) y sigue en la hora actual. La base de datos gratuita de Render vence a los 30 días y hay que recrearla.

## Avisos por correo (Brevo)

1. Crea una cuenta gratuita en https://www.brevo.com (300 correos al día).
2. En **Senders, domains & dedicated IPs > Senders**, agrega y verifica el correo remitente.
3. En **SMTP & API > API Keys**, genera una clave.
4. En Render, en el servicio `riegoia` > **Environment**, define `BREVO_API_KEY` (la clave) y `EMAIL_FROM` (el remitente verificado).

La clave nunca va en el código ni en el repositorio. La app limita los envíos a 60 correos por hora y a 50 usuarios registrados. Si los correos no llegan, revisa la carpeta de spam.

## Fuentes de datos

- *Soil Moisture, Air temperature, humidity, and Motor on/off Monitoring data*, Mendeley Data (licencia CC BY 4.0) → `data/sensor_suelo.csv`.
- *IoT agriculture dataset (IoTProcessed_Data.csv)*, Kaggle → `data/estacion_iot.csv.zip`.

## Limitaciones

Con estos datos una sola regla de umbral ya separa perfectamente las clases (humedad del suelo ≤ 681.99 en el modelo de suelo; humedad del aire ≤ 45.5 en el ambiental), por eso las métricas de prueba son 1.0. El modelo necesitaría datos de campo reales para validarse antes de usarse en producción.
