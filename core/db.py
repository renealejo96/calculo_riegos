"""
Capa de acceso a datos SQLite para Linux / VPS / Flask.
Si 'data/riegos.db' no existe al iniciar (ej. recién clonado el repo en Linux),
lo construye automáticamente en < 1 segundo a partir de los archivos Parquet históricos
incluidos en 'data/historico/'.
"""
from pathlib import Path
import sqlite3
import polars as pl
from core.calculos import calcular_registro_diario_mm, MAPA_ORDEN_DIA

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
HISTORICO_DIR = DATA_DIR / "historico"
DB_PATH = DATA_DIR / "riegos.db"

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS bloques_catalogo (
    bloque TEXT PRIMARY KEY,
    zona TEXT NOT NULL,
    cultivo TEXT NOT NULL,
    camas_activas REAL NOT NULL DEFAULT 0,
    es_modelo INTEGER NOT NULL DEFAULT 0,
    semana_ref INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS clima_diario (
    semana INTEGER NOT NULL,
    dia TEXT NOT NULL,
    orden_dia INTEGER NOT NULL,
    precipitacion_mm REAL NOT NULL DEFAULT 0,
    evaporacion_mm REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (semana, dia)
);

CREATE TABLE IF NOT EXISTS riegos_diarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    finca TEXT NOT NULL DEFAULT 'PYGAN',
    semana INTEGER NOT NULL,
    zona TEXT NOT NULL,
    bloque TEXT NOT NULL,
    cultivo TEXT NOT NULL,
    dia TEXT NOT NULL,
    orden_dia INTEGER NOT NULL,
    veces_caminos REAL NOT NULL DEFAULT 0,
    min_goteo REAL NOT NULL DEFAULT 0,
    precipitacion_mm REAL NOT NULL DEFAULT 0,
    riego_caminos_mm REAL NOT NULL DEFAULT 0,
    riego_goteo_mm REAL NOT NULL DEFAULT 0,
    evaporacion_mm REAL NOT NULL DEFAULT 0,
    aporte_total_mm REAL NOT NULL DEFAULT 0,
    balance_mm REAL NOT NULL DEFAULT 0,
    origen TEXT NOT NULL DEFAULT 'HISTORICO_EXCEL',
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(semana, bloque, dia)
);

CREATE INDEX IF NOT EXISTS idx_riegos_sem_blq ON riegos_diarios(semana, bloque);
CREATE INDEX IF NOT EXISTS idx_riegos_blq ON riegos_diarios(bloque);
CREATE INDEX IF NOT EXISTS idx_riegos_zona ON riegos_diarios(zona);
CREATE INDEX IF NOT EXISTS idx_riegos_cultivo ON riegos_diarios(cultivo);

CREATE TABLE IF NOT EXISTS ciclos_finca (
    id_ciclo TEXT PRIMARY KEY,
    bloque TEXT NOT NULL,
    zona TEXT NOT NULL,
    tipo_bloque TEXT NOT NULL,
    anio_inicio INTEGER NOT NULL,
    num_ciclo_anio INTEGER NOT NULL,
    ciclo_corto TEXT NOT NULL,
    etiqueta_ciclo TEXT NOT NULL,
    rango_semanas TEXT NOT NULL,
    tipo_evento TEXT NOT NULL,
    cultivo_ciclo TEXT NOT NULL,
    sem_inicio INTEGER NOT NULL,
    sem_fin_siembra_poda INTEGER,
    sem_primera_cosecha INTEGER,
    sem_ultima_cosecha INTEGER,
    sem_fin_ciclo INTEGER NOT NULL,
    total_semanas_ciclo INTEGER NOT NULL,
    tallos_cosechados INTEGER NOT NULL DEFAULT 0,
    plantas_tpsr INTEGER NOT NULL DEFAULT 0,
    estado_ciclo TEXT NOT NULL,
    orden_ciclo INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ciclos_blq ON ciclos_finca(bloque);
CREATE INDEX IF NOT EXISTS idx_ciclos_cultivo ON ciclos_finca(cultivo_ciclo);
CREATE INDEX IF NOT EXISTS idx_ciclos_tipo ON ciclos_finca(tipo_bloque);

CREATE TABLE IF NOT EXISTS ciclos_semanal (
    id_ciclo TEXT NOT NULL,
    bloque TEXT NOT NULL,
    semana INTEGER NOT NULL,
    bloque_semana TEXT NOT NULL,
    num_semana_ciclo INTEGER NOT NULL,
    semana_ciclo_txt TEXT NOT NULL,
    detalle_semana_ciclo TEXT NOT NULL,
    etapa_semana TEXT NOT NULL,
    tallos_semana INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (id_ciclo, num_semana_ciclo)
);

CREATE INDEX IF NOT EXISTS idx_csem_id ON ciclos_semanal(id_ciclo);
CREATE INDEX IF NOT EXISTS idx_csem_blq_sem ON ciclos_semanal(bloque, semana);
"""


def get_connection(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def inicializar_db_desde_historico(
    reset: bool = False, sync: bool = False, db_path: Path = DB_PATH
) -> dict[str, int]:
    """
    Crea las tablas en SQLite y:
      - Si están vacías o reset=True: carga todo el histórico limpio desde data/historico/*.parquet.
      - Si sync=True: actualiza/inserta los datos históricos desde Parquet SIN sobrescribir
        ningún registro que ya haya sido ingresado por la app web (origen = 'FORMULARIO_WEB').
    """
    if reset and db_path.exists():
        db_path.unlink()

    conn = get_connection(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        cur = conn.execute("SELECT COUNT(*) FROM riegos_diarios")
        existentes = cur.fetchone()[0]
        if existentes > 0 and not reset and not sync:
            return {"riegos_diarios": existentes, "cargado_desde_parquet": 0}

        resumen = {"cargado_desde_parquet": 1, "modo": "sync" if (sync and not reset) else "full"}

        # 1. Catálogo de bloques
        p_blq = HISTORICO_DIR / "bloques_catalogo.parquet"
        if p_blq.exists():
            df_b = pl.read_parquet(p_blq)
            conn.executemany(
                """
                INSERT OR REPLACE INTO bloques_catalogo
                (bloque, zona, cultivo, camas_activas, es_modelo, semana_ref)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                df_b.select(["BLOQUE", "ZONA", "CULTIVO", "CAMAS_ACTIVAS", "ES_MODELO", "SEMANA"]).rows(),
            )
            resumen["bloques_catalogo"] = df_b.height

        # 2. Clima diario
        p_cli = HISTORICO_DIR / "clima_diario_mm.parquet"
        if p_cli.exists():
            df_c = pl.read_parquet(p_cli)
            conn.executemany(
                """
                INSERT OR REPLACE INTO clima_diario
                (semana, dia, orden_dia, precipitacion_mm, evaporacion_mm)
                VALUES (?, ?, ?, ?, ?)
                """,
                df_c.select(["SEMANA", "DIA", "ORDEN_DIA", "PREC_MM", "EVAP_MM"]).rows(),
            )
            resumen["clima_diario"] = df_c.height

        # 3. Histórico completo de riegos diarios en mm (respetando FORMULARIO_WEB en modo sync)
        p_rie = HISTORICO_DIR / "riegos_diarios_mm.parquet"
        if p_rie.exists():
            df_r = pl.read_parquet(p_rie)
            conn.executemany(
                """
                INSERT INTO riegos_diarios (
                    finca, semana, zona, bloque, cultivo, dia, orden_dia,
                    veces_caminos, min_goteo, precipitacion_mm,
                    riego_caminos_mm, riego_goteo_mm, evaporacion_mm,
                    aporte_total_mm, balance_mm, origen
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'HISTORICO_EXCEL')
                ON CONFLICT(semana, bloque, dia) DO UPDATE SET
                    zona = excluded.zona,
                    cultivo = excluded.cultivo,
                    veces_caminos = excluded.veces_caminos,
                    min_goteo = excluded.min_goteo,
                    precipitacion_mm = excluded.precipitacion_mm,
                    riego_caminos_mm = excluded.riego_caminos_mm,
                    riego_goteo_mm = excluded.riego_goteo_mm,
                    evaporacion_mm = excluded.evaporacion_mm,
                    aporte_total_mm = excluded.aporte_total_mm,
                    balance_mm = excluded.balance_mm
                WHERE riegos_diarios.origen != 'FORMULARIO_WEB'
                """,
                df_r.select([
                    "FINCA", "SEMANA", "ZONA", "BLOQUE", "CULTIVO", "DIA", "ORDEN_DIA",
                    "VECES_CAMINOS", "MIN_GOTEO", "PRECIPITACION",
                    "RIEGO CAMINOS/MM BLOQUE", "RIEGO GOTEO/MM BLOQUE", "EVAPORACION",
                    "APORTE_TOTAL_MM", "BALANCE_MM",
                ]).rows(),
            )
            resumen["riegos_diarios"] = df_r.height

        # 4. Ciclos productivos de la finca y bloques modelo
        p_cf = HISTORICO_DIR / "ciclos_finca.parquet"
        if p_cf.exists():
            df_cf = pl.read_parquet(p_cf)
            conn.executemany(
                """
                INSERT OR REPLACE INTO ciclos_finca (
                    id_ciclo, bloque, zona, tipo_bloque, anio_inicio, num_ciclo_anio,
                    ciclo_corto, etiqueta_ciclo, rango_semanas, tipo_evento, cultivo_ciclo,
                    sem_inicio, sem_fin_siembra_poda, sem_primera_cosecha, sem_ultima_cosecha,
                    sem_fin_ciclo, total_semanas_ciclo, tallos_cosechados, plantas_tpsr,
                    estado_ciclo, orden_ciclo
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                df_cf.rows(),
            )
            resumen["ciclos_finca"] = df_cf.height

        # 5. Semanas 1..N de cada ciclo
        p_cs = HISTORICO_DIR / "ciclos_finca_semanal.parquet"
        if p_cs.exists():
            df_cs = pl.read_parquet(p_cs)
            conn.executemany(
                """
                INSERT OR REPLACE INTO ciclos_semanal (
                    id_ciclo, bloque, semana, bloque_semana, num_semana_ciclo,
                    semana_ciclo_txt, detalle_semana_ciclo, etapa_semana, tallos_semana
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                df_cs.rows(),
            )
            resumen["ciclos_semanal"] = df_cs.height

        conn.commit()
        return resumen
    finally:
        conn.close()


def guardar_riego_operario(
    semana: int,
    bloque: str,
    dia: str,
    veces_caminos: float,
    min_goteo: float,
    precipitacion_mm: float | None = None,
    evaporacion_mm: float | None = None,
    db_path: Path = DB_PATH,
) -> dict:
    """
    Guarda o actualiza un registro diario de riego enviado desde el futuro formulario web de Flask,
    calculando automáticamente las láminas en mm.
    """
    dia_up = dia.strip().upper()
    orden_dia = MAPA_ORDEN_DIA.get(dia_up, 0)
    bloque_norm = str(bloque).strip()

    conn = get_connection(db_path)
    try:
        blq_row = conn.execute(
            "SELECT zona, cultivo FROM bloques_catalogo WHERE bloque = ?", (bloque_norm,)
        ).fetchone()
        zona = blq_row["zona"] if blq_row else "SIN ZONA"
        cultivo = blq_row["cultivo"] if blq_row else "SIN CULTIVO"

        if precipitacion_mm is None or evaporacion_mm is None:
            cli = conn.execute(
                "SELECT precipitacion_mm, evaporacion_mm FROM clima_diario WHERE semana = ? AND dia = ?",
                (int(semana), dia_up),
            ).fetchone()
            if precipitacion_mm is None:
                precipitacion_mm = cli["precipitacion_mm"] if cli else 0.0
            if evaporacion_mm is None:
                evaporacion_mm = cli["evaporacion_mm"] if cli else 0.0

        calc = calcular_registro_diario_mm(
            veces_caminos=veces_caminos,
            min_goteo=min_goteo,
            precipitacion_mm=precipitacion_mm,
            evaporacion_mm=evaporacion_mm,
        )

        conn.execute(
            """
            INSERT INTO riegos_diarios (
                finca, semana, zona, bloque, cultivo, dia, orden_dia,
                veces_caminos, min_goteo, precipitacion_mm,
                riego_caminos_mm, riego_goteo_mm, evaporacion_mm,
                aporte_total_mm, balance_mm, origen, updated_at
            ) VALUES ('PYGAN', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'FORMULARIO_WEB', CURRENT_TIMESTAMP)
            ON CONFLICT(semana, bloque, dia) DO UPDATE SET
                zona = excluded.zona,
                cultivo = excluded.cultivo,
                veces_caminos = excluded.veces_caminos,
                min_goteo = excluded.min_goteo,
                precipitacion_mm = excluded.precipitacion_mm,
                riego_caminos_mm = excluded.riego_caminos_mm,
                riego_goteo_mm = excluded.riego_goteo_mm,
                evaporacion_mm = excluded.evaporacion_mm,
                aporte_total_mm = excluded.aporte_total_mm,
                balance_mm = excluded.balance_mm,
                origen = 'FORMULARIO_WEB',
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                int(semana),
                zona,
                bloque_norm,
                cultivo,
                dia_up,
                orden_dia,
                calc["veces_caminos"],
                calc["min_goteo"],
                calc["precipitacion_mm"],
                calc["riego_caminos_mm"],
                calc["riego_goteo_mm"],
                calc["evaporacion_mm"],
                calc["aporte_total_mm"],
                calc["balance_mm"],
            ),
        )
        conn.commit()
        return {"semana": int(semana), "bloque": bloque_norm, "dia": dia_up, "zona": zona, "cultivo": cultivo, **calc}
    finally:
        conn.close()
