# Cálculo y Monitoreo de Riegos en mm (`calculo_riegos`)

Base lógica, paquete histórico en milímetros por metro cuadrado ($\text{mm} = \text{L/m}^2$) y aplicación web en **Flask + SQLite + Polars** para la gestión de riegos diarios en campo y comparación por ciclo productivo frente a bloques modelo.

---

## Qué incluye este repositorio

1. **Histórico completo precargado (`data/historico/*.parquet`)**:
   - Más de **108,000 registros diarios** validados en $\text{mm}$ (`riegos_diarios_mm.parquet`), incluyendo tanto los datos crudos de campo (`veces_caminos`, `min_goteo`) como las láminas calculadas (`precipitacion_mm`, `riego_caminos_mm`, `riego_goteo_mm`, `evaporacion_mm`, `aporte_total_mm`, `balance_mm`).
   - Catálogo de bloques activos y bloques modelo (`bloques_catalogo.parquet`, `modelos_meta.parquet`).
   - Ciclos productivos cruzados entre TPSR y la API de cosechas del VPS (`ciclos_finca.parquet` y `ciclos_finca_semanal.parquet`), alineados de `Sem 01` a `Sem N` y compatibles con años ISO de 52 y 53 semanas (`2653`).

2. **Motor agronómico multiplataforma (`core/calculos.py`)**:
   - Área de cama estándar: $33\text{ m}^2$
   - Riego de caminos / ducha: $\text{veces} \times \frac{60}{33} = \text{veces} \times 1.8182\text{ mm}$
   - Riego por goteo: $\text{minutos} \times \frac{(2.31 \times 206)/60}{33} = \text{minutos} \times 0.24033\text{ mm}$

3. **Auto-inicialización en Linux y VPS (`core/db.py` + `init_db.py`)**:
   - La primera vez que ejecutas `python app.py` (o `python init_db.py`) después de hacer `git clone` en Linux, se construye automáticamente la base SQLite local `data/riegos.db` en menos de 1 segundo con todo el histórico listo para consultar y probar.

---

## Uso rápido en Linux (Local o VPS)

```bash
git clone https://github.com/renealejo96/calculo_riegos.git
cd calculo_riegos

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Arrancar la app Flask (auto-crea data/riegos.db desde data/historico/ en el primer inicio)
python app.py
```

Abre `http://localhost:5000` en tu navegador.

### Reconstruir la base SQLite limpia después de hacer pruebas locales
```bash
python init_db.py --reset
```

### Despliegue en VPS con Gunicorn
```bash
gunicorn -w 2 -b 0.0.0.0:5000 app:app
```

---

## Endpoints listos para el formulario de operarios

- `GET /api/resumen` — KPIs generales del histórico cargado.
- `GET /api/bloques?cultivo=GYPSOPHILA` — Listado de bloques, zonas y camas para poblar selectores del formulario.
- `GET /api/ciclos?cultivo=GYPSOPHILA` — Ciclos productivos de bloques de la finca y bloques modelo.
- `GET /api/comparativo?id_ciclo_bloque=101_2026_C1&id_ciclo_modelo=103_2026_C1` — Comparativo `Sem 01..Sem N` de cualquier bloque frente a la meta del bloque modelo.
- `GET /api/riegos?semana=2648&bloque=103` — Consulta de riegos diarios.
- `POST /api/riegos` — Guarda o actualiza el riego reportado por un operario calculando automáticamente los $\text{mm}$:
  ```json
  {
    "semana": 2649,
    "bloque": "103",
    "dia": "LUNES",
    "veces_caminos": 1,
    "min_goteo": 10
  }
  ```
