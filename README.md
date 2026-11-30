<div align="center">

# 🌱 Mi Campo Contactar · Backend

**Acompaña al pequeño productor desde que siembra hasta que vende, y le dice si ganó.**

Plataforma de [Banco Contactar](https://www.bancocontactar.com) para campesinos colombianos: inventario por foto,
costos y cuentas de cada siembra, precios de mercado con pronóstico y el clima de su municipio.

![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![LightGBM](https://img.shields.io/badge/LightGBM-ML-9ACD32)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)

</div>

---

## Contenido

- [Qué hace](#qué-hace)
- [Arquitectura](#arquitectura)
- [Fuentes de datos](#fuentes-de-datos)
- [Puesta en marcha](#puesta-en-marcha)
- [Procesos programados](#procesos-programados)
- [Comandos útiles](#comandos-útiles)
- [API](#api)
- [Decisiones y documentación](#decisiones-y-documentación)

---

## Qué hace

Cada función responde una pregunta del campesino en un momento de su ciclo:

| Momento | La pregunta | Módulo |
|---|---|---|
| 🌾 **Sembrar** | ¿Cuánto me va a costar? | Siembras, recetas de cultivo, insumos y gastos |
| 🌦️ **Cuidar** | ¿Cómo va mi cultivo? | **Mi clima**: anoche, esta semana, próximos días y lo normal del mes |
| 📦 **Cosechar y guardar** | ¿Cuánto tengo? | Inventario por foto (visión por computador), lotes y movimientos |
| 💰 **Vender** | ¿Cuándo y dónde vendo mejor? | Precios SIPSA, tendencias, pronóstico con LightGBM, panorama del mercado |
| 📒 **Mis cuentas** | ¿Gané o perdí? | Fiados, abonos, deudas y costo por siembra |

El **asistente** (microservicio RAG aparte) atraviesa todo el ciclo: responde en palabras del campesino con sus
propios datos. Y un **panel de administración** muestra el estado de cada fuente, las alarmas y las tareas.

### Cuatro reglas del producto

1. Cada función responde una pregunta de un momento del ciclo.
2. **Primero lo verificable:** datos medidos y con su fuente visible, antes que predicciones.
3. La IA solo donde ahorra trabajo o interpreta algo difícil; nunca para inventar lo que no sabemos.
4. Pocas puertas de entrada: Inicio, la siembra y el asistente.

> Por eso **no hay alertas de helada**: se validaron contra 35.000 mediciones reales y no alcanzaron la confiabilidad
> necesaria. Ver [`docs/decisiones/0002`](docs/decisiones/0002-sin-alertas-predictivas-de-helada.md).

---

## Arquitectura

Arquitectura hexagonal (puertos y adaptadores): el dominio no conoce ni la base de datos ni las fuentes externas.

```mermaid
flowchart LR
    subgraph Entrada
        API[FastAPI<br/>rutas HTTP]
        JOBS[Programador<br/>y comandos]
    end
    subgraph Núcleo
        APP[application<br/>casos de uso]
        DOM[domain<br/>entidades y reglas]
    end
    subgraph Salida
        DB[(PostgreSQL)]
        EXT[Fuentes externas<br/>SIPSA · GFS · IDEAM · DEM]
        IA[LLM y visión<br/>Gemini · YOLO]
    end
    API --> APP
    JOBS --> APP
    APP --> DOM
    APP --> DB
    APP --> EXT
    APP --> IA
```

```text
src/
├── domain/                 Entidades y reglas puras (geo, clima, inventario…)
├── application/            Casos de uso: Mi clima, validación, observaciones, municipios…
├── adapters/
│   ├── inbound/http/       Rutas de la API (públicas y de administración)
│   └── outbound/
│       ├── database/       Repositorios PostgreSQL y candados de proceso
│       ├── clima/          GFS (Herbie + eccodes) e IDEAM (Socrata)
│       └── geo/            Altitud con Copernicus DEM
├── ml/                     Pronóstico de precios y experimentos de clima
├── jobs/                   Programador y comandos de consola
└── core/                   Configuración y registro
migraciones/                SQL fechado, se aplica en orden
docs/                       Producto, plan, fuentes de datos y decisiones
```

### Esquemas de la base de datos

| Esquema | Contenido |
|---|---|
| `seguridad` | Usuarios, roles y municipio de la finca |
| `inventario` | Lotes, productos, movimientos, siembras, gastos y alertas |
| `mercado` | Precios SIPSA y ONI (El Niño / La Niña) |
| `analitica` | Ciudades SIPSA y agregados |
| `ml` | Modelos, ejecuciones y monitoreo semanal |
| `asistente` · `auditores` | Asistente y auditoría |
| `geo` | 1.122 municipios con altitud, piso térmico y ciudad SIPSA cercana |
| `clima` | Pronósticos, estaciones, observaciones, validaciones, Mi clima y cola de tareas |

Convenciones: códigos DIVIPOLA como `char(5)`, horas en UTC y el día agrícola en hora de Colombia.

---

## Fuentes de datos

Solo datos abiertos que permiten uso comercial. El registro completo está en
[`docs/fuentes_de_datos.md`](docs/fuentes_de_datos.md).

| Fuente | Para qué | Licencia |
|---|---|---|
| **DANE · SIPSA** | Precios mayoristas | Datos abiertos del DANE |
| **DANE · DIVIPOLA** | Municipios y sus códigos | Datos abiertos del DANE |
| **NOAA · GFS** | Pronóstico del tiempo, dos veces al día | Dominio público |
| **NOAA · ONI** | El Niño / La Niña | Dominio público |
| **IDEAM** | Temperatura y lluvia medidas en estaciones | CC BY-SA 4.0 |
| **Copernicus DEM GLO-90** | Altitud de municipios y estaciones | Uso libre con atribución |

> Dos particularidades del IDEAM que el control de calidad ya resuelve: el dataset **no publica temperaturas
> negativas** y usa el **0 cuando el sensor falla**; además, algunas estaciones tienen coordenadas erróneas.

---

## Puesta en marcha

### Requisitos

- Python 3.11
- PostgreSQL 16
- Salida a internet hacia `noaa-gfs-bdp-pds.s3.amazonaws.com`, `copernicus-dem-90m.s3.amazonaws.com` y `www.datos.gov.co`

### Instalación

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Verifica las librerías de clima (GRIB); --red descarga un archivo real de GFS
python scripts/verificar_entorno_clima.py --red
```

### Base de datos

Las migraciones son archivos SQL fechados en `migraciones/`. Se aplican en orden y todas se pueden correr más de una vez:

```bash
for f in migraciones/*.sql; do psql "$DATABASE_URL" -f "$f"; done
```

### Variables de entorno

| Variable | Para qué | Por defecto |
|---|---|---|
| `DATABASE_URL` | Conexión a PostgreSQL | — |
| `CLIMA_ACTIVO` | Enciende el pronóstico, el IDEAM y Mi clima en el programador | `true` |
| `HORA_MI_CLIMA` | Hora diaria de la carga del IDEAM y el recálculo de Mi clima | `07:30` |
| `GRIB_DIR` | Carpeta temporal de los archivos de GFS | `/app/datos/grib` |
| `SOCRATA_APP_TOKEN` | Token de datos.gov.co (opcional, evita límites) | — |
| `IDEAM_HORA` | Zona de las fechas del IDEAM (`local` o `utc`) | `local` |
| `IDEAM_DATASET_LLUVIA` · `IDEAM_DATASET_TEMPERATURA` | Datasets del IDEAM | `s54a-sgyg` · `sbwg-7ju4` |

### Ejecutar

```bash
uvicorn src.main:app --reload            # API (documentación en /docs)
python -m src.jobs.programador           # procesos programados (una sola copia)
```

Con Docker:

```bash
docker build -f Dockerfile.local -t mi-campo-back .
```

---

## Procesos programados

El programador corre **en una sola copia**: un candado de PostgreSQL (`pg_try_advisory_lock`) garantiza que dos
instancias nunca trabajen a la vez, y si la que trabaja se cae, otra toma el relevo.

| Tarea | Cuándo | Qué hace |
|---|---|---|
| Precios SIPSA | Una vez al día | Ingesta incremental del DANE |
| Pronóstico GFS | Cada 30 minutos | Procesa la corrida nueva (00 y 12 UTC) para los 1.122 municipios |
| Mi clima | Cada día a las 07:30 | Trae el IDEAM, recalcula normales, el error de cada estación y el resumen por municipio |
| Cola de tareas | Cada minuto | Ejecuta en segundo plano lo que el admin pidió desde el panel |

Las cargas largas (historia del IDEAM, pronósticos pasados) **no se corren a mano en producción**: se piden a la cola.

```bash
curl -X POST "$API/api/v1/admin/clima/tareas" -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"tipo": "historia_ideam", "departamentos": ["66"], "desde": "2015-12-01", "hasta": "2026-11-13"}'
```

---

## Comandos útiles

| Comando | Para qué |
|---|---|
| `python -m src.jobs.programador --una-vez` | Corre todo una vez y termina |
| `python -m src.jobs.cargar_municipios cargar <csv>` | Carga el DIVIPOLA y calcula altitudes |
| `python -m src.jobs.pronostico_clima procesar --corrida 2026-11-08T00` | Procesa una corrida de GFS |
| `python -m src.jobs.pronostico_clima rellenar --desde … --hasta …` | Rellena pronósticos pasados |
| `python -m src.jobs.observaciones_ideam diagnostico` | Revisa los datasets del IDEAM sin escribir nada |
| `python -m src.jobs.observaciones_ideam todo --departamentos 15 66` | Estaciones, mediciones y días |
| `python -m src.jobs.validar_pronostico informe` | Informe de validación con la regla de paso |
| `python -m src.jobs.validar_pronostico asignar` | Estación de referencia por municipio (distancia **y** altitud) |
| `python -m src.jobs.mi_clima` | Recalcula Mi clima |
| `python -m src.ml.experimento_helada` | Experimentos de noche fría por varios años |

---

## API

La documentación interactiva está en `/docs`. Grupos principales:

| Ruta | Para qué |
|---|---|
| `/api/v1/auth/…` | Registro, sesión y ubicación de la finca |
| `/api/v1/geo/…` | Departamentos y municipios (público, en caché) |
| `/api/v1/clima/mi-clima` | La tarjeta Mi clima del campesino |
| `/api/v1/admin/geo/…` | Carga del DIVIPOLA, altitudes y ciudades SIPSA |
| `/api/v1/admin/clima/…` | Estado del pronóstico, alarmas, validación, cobertura y cola de tareas |

---

## Decisiones y documentación

| Documento | Contenido |
|---|---|
| [`docs/producto.md`](docs/producto.md) | La historia del producto y sus cuatro reglas |
| [`docs/plan.md`](docs/plan.md) | Qué está hecho y qué sigue |
| [`docs/fuentes_de_datos.md`](docs/fuentes_de_datos.md) | Cada fuente, su licencia y sus particularidades |
| [`0001`](docs/decisiones/0001-esquemas-geo-y-clima.md) | Esquemas `geo` y `clima` |
| [`0002`](docs/decisiones/0002-sin-alertas-predictivas-de-helada.md) | Por qué no hay alertas de helada |
| [`0003`](docs/decisiones/0003-sin-satelite-por-ahora.md) | Por qué no hay imágenes satelitales por ahora |

---

<div align="center">

Hecho para Banco Contactar por **María Carolina Niño Rivera**

*Datos medidos: IDEAM (CC BY-SA 4.0). Pronóstico: GFS de NOAA. Precios: DANE.*

</div>
