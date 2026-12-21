# Demo Agrotech · RiegoIA y trazabilidad de arándano

Dashboard web para un fundo demostrativo de **arándano** con 6 lotes (15 ha). Une dos partes:

- **Riego inteligente:** diagnostica qué lotes necesitan riego y cuánta agua aplicar, usando dos modelos **Random Forest** combinados. Proyecto del curso de Machine Learning (UPAO).
- **Trazabilidad de jabas:** sigue cada viaje de fruta desde la cosecha hasta la salida a planta y avisa cuando una etapa pasa su tiempo límite. Es la mecánica que se diseñó en el bootcamp para reducir la deshidratación del arándano entre la cosecha y el ingreso al frío.

Pestañas del dashboard:

- **Campos:** estado en vivo de los 6 lotes (cada uno con su variedad de arándano), línea de tiempo del día (como una cámara de seguridad) con los riegos aplicados, archivo de días anteriores que se va agregando cada día (hasta 90 días, elegibles desde un selector) y panel «Diagnóstico y ajuste» para probar escenarios moviendo las variables.
- **Trazabilidad:** dónde está cada viaje ahora (campo, tránsito, acopio o despacho), alertas amarillas y rojas, tiempo por etapa, merma estimada y búsqueda por QR de jaba, viaje, pallet o placa con la línea de tiempo de sus marcajes. Se puede revisar cualquier hora de cualquier día guardado.
- **Usuarios y avisos:** los usuarios registran su correo y reciben un aviso cada vez que un lote necesita riego y cada vez que un viaje pasa el límite rojo.
- **Dev · Monitoreo:** drift de las variables frente a los datos de entrenamiento, distribución de probabilidades, ficha del modelo y registro de predicciones.

Las lecturas de los sensores y los marcajes de las jabas son simulados; el diagnóstico de riego lo calculan los modelos entrenados. La simulación avanza con la fecha y la hora reales de Lima: cada medianoche el día que termina pasa al archivo.

| Lote | Variedad | Área |
|---|---|---|
| A1 | Biloxi | 2.5 ha |
| A2 | Ventura | 3.0 ha |
| B1 | Emerald | 1.8 ha |
| B2 | Sekoya Pop | 4.2 ha |
| C1 | Atlas Blue | 2.0 ha |
| C2 | Ventura | 1.5 ha |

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

## Trazabilidad de las jabas

Cada viaje junta las jabas de un lote (de 18 a 30 jabas de 1.5 kg: 12 clamshells de 125 g) y pasa por cinco marcajes que delimitan cuatro etapas:

| Etapa | Desde → hasta | Límite amarillo / rojo | Merma de referencia |
|---|---|---|---|
| Campo | Cosecha → despacho del lote | 20 / 25 min | 0.20 % por hora |
| Tránsito | Despacho del lote → recepción en acopio | 25 / 30 min | 0.24 % por hora |
| Acopio y paletizado | Recepción → paletizado | 20 / 30 min | 0.29 % por hora |
| Despacho a planta | Paletizado → salida a planta | 10 / 15 min | 0.20 % por hora |

- **Clima:** con calor y aire seco la fruta pierde agua más rápido. Por eso en cada etapa se calcula el déficit de presión de vapor (VPD) a partir de la temperatura y la humedad, y los límites se multiplican por un factor entre 0.75 y 1.1 (`1.1 − 0.12 · VPD`); la merma por hora se divide por ese mismo factor.
- **Alertas:** una etapa pasa a amarillo o a rojo cuando el viaje lleva en ella los minutos del límite. Cada alerta roja se envía por correo a los usuarios registrados en el momento en que ocurre; al reiniciar el servidor no se reenvían las que ya pasaron.
- **Códigos:** QR de jaba `J20261221A10305` (fecha, lote, viaje y jaba), viaje `V20261221-A1-03`, pallet `PAL20261221-013` y placa `ARD-101`. Con la fecha dentro del código, la búsqueda encuentra el viaje en el día que corresponde.
- **Simulación:** cada lote despacha un viaje por hora desde las 06:30 (60 viajes al día). Uno de cada cuatro viajes se demora en una etapa que va rotando y pasa el límite rojo, para que siempre haya alertas que mostrar. Los viajes se generan con una semilla por fecha, así un mismo día siempre muestra los mismos marcajes. Las placas son ficticias.

## Estructura

```
app/            API FastAPI, simulación de riego, trazabilidad (app/trazabilidad.py), correo y la interfaz web (app/static)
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
| GET | `/api/trazabilidad?fecha=&minuto=` | Viajes del día a una hora: tablero por etapa, alertas, tiempos y merma (por defecto, en vivo) |
| GET | `/api/trazabilidad/buscar?codigo=&fecha=&minuto=` | Recorrido de un viaje buscado por QR de jaba, viaje, pallet o placa |
| GET/POST/DELETE | `/api/usuarios` | Listar, registrar y dar de baja correos |
| POST | `/api/avisos/prueba` | Enviar un correo de prueba |
| GET | `/api/avisos` | Bandeja de envíos |
| GET | `/api/monitoreo` | Métricas de monitoreo del modelo |

Ejemplos:

```bash
curl "http://localhost:8000/api/trazabilidad/buscar?codigo=ARD-101"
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

En la trazabilidad, los marcajes, las placas y los tiempos son simulados, y los límites y tasas de merma son valores de referencia del prototipo del bootcamp: para usarlos en un fundo real hay que conectarlos a los marcajes reales y calibrarlos con pesadas de jabas. Con unos 18 viajes en rojo al día, cada usuario registrado recibe unos 18 correos diarios de trazabilidad además de los de riego.
