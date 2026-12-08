import os
import re
import time
import shutil
import tempfile
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
import polars as pl
import fastexcel
import xlsxwriter
from core.calculos import (
    DIAS_SEMANA,
    FACTOR_CAMINOS_MM_POR_VEZ,
    FACTOR_GOTEO_MM_POR_MIN,
)
from ciclos_modelos import construir_tablas_ciclos_completas, cargar_modelos_bloques

pl.Config.set_tbl_cols(-1)
pl.Config.set_tbl_rows(15)
pl.Config.set_tbl_width_chars(1000)
pl.Config.set_ascii_tables(True)

# Rutas configurables por variables de entorno (con fallback a las rutas locales de Windows)
BASE_DIR = Path(__file__).resolve().parent
ETL_DIR = os.getenv(
    "ESTADOS_CULTIVO_ETL_DIR",
    r"C:\Users\rvelez\OneDrive - Elite Flower\Documentos\Documento RENE VELEZ\ESTADOS DE CULTIVO\archivo etl",
)
RIEGOS_PATH = os.getenv(
    "RIEGOS_EXCEL_PATH",
    r"C:\Users\rvelez\OneDrive - Elite Flower\Documentos\Documento RENE VELEZ\RIEGOS\RIEGOS SEMANAS\NUEVOS\RIEGOS POR SEMANA 2.xlsx",
)
OUTPUT_BASE_PATH = str(BASE_DIR / "base_m3_agua_por_blq.xlsx")
HISTORICO_DIR = BASE_DIR / "data" / "historico"
CACHE_ETL_PARQUET = HISTORICO_DIR / "estados_cultivo_semanal.parquet"

DIAS = DIAS_SEMANA


def extraer_semana_nombre(filename: str):
    """Convierte 'Estado Cultivo PYGAN 2025-01.xlsx' -> 2501."""
    m = re.search(r"(\d{4})-(\d{2})", filename)
    if not m:
        return None
    anio, sem = m.group(1), m.group(2)
    return int(f"{anio[2:]}{sem}")


def procesar_archivo_estado_polars(filepath: str) -> pl.DataFrame | None:
    """
    Lee ultrarrápido la hoja DATOS (fila 5 = header_row=4) con el motor Rust 'fastexcel' (calamine)
    y agrupa con Polars por bloque:
      - Excluye el bloque ZONA 1 / ZONA1
      - Excluye camas con VACIO, MOSTAZA, VICIA y EUCALIPTOS
      - Suma las camas estándar activas del bloque
      - Selecciona el PRODUCTO MAESTRO con mayor número de camas estándar en el bloque
    """
    semana = extraer_semana_nombre(os.path.basename(filepath))
    if semana is None:
        return None

    reader = fastexcel.read_excel(filepath)
    if "DATOS" not in reader.sheet_names:
        return None

    sheet = reader.load_sheet(
        "DATOS",
        header_row=4,
        use_columns=[1, 4, 16, 26, 47],
        dtypes={0: "string", 1: "string", 2: "string", 3: "float", 4: "string"},
    )
    df = pl.from_arrow(sheet.to_arrow())
    df.columns = ["BLOQUE", "Ac", "CULTIVO", "CAMA_EST", "ZONA"]

    df = (
        df.with_columns(
            pl.col("BLOQUE").cast(pl.Utf8).str.strip_chars().str.replace(r"\.0$", ""),
            pl.col("Ac").cast(pl.Utf8).fill_null("VACIO").str.strip_chars(),
            pl.col("CULTIVO").cast(pl.Utf8).fill_null("VACIO").str.strip_chars(),
            pl.col("ZONA").cast(pl.Utf8).fill_null("VACIO").str.strip_chars(),
            pl.col("CAMA_EST").cast(pl.Float64, strict=False).fill_null(0.0),
        )
        .filter(
            pl.col("BLOQUE").is_not_null()
            & (pl.col("BLOQUE") != "")
            & (pl.col("BLOQUE") != "0")
            & (pl.col("BLOQUE").str.replace_all(" ", "").str.to_uppercase() != "ZONA1")
        )
        .filter(
            (pl.col("Ac").str.to_uppercase() != "VACIO")
            & (pl.col("CULTIVO").str.to_uppercase() != "VACIO")
            & (~pl.col("CULTIVO").str.to_uppercase().str.contains("MOSTAZA|VICIA|EUCALIPT"))
            & (pl.col("CAMA_EST") > 0)
        )
    )

    if df.is_empty():
        return None

    por_cultivo = (
        df.group_by(["BLOQUE", "CULTIVO"])
        .agg(
            pl.col("CAMA_EST").sum().alias("CAMAS_CULTIVO"),
            pl.col("ZONA").first().alias("ZONA"),
        )
        .sort(["BLOQUE", "CAMAS_CULTIVO"], descending=[False, True])
    )

    resumen_blq = (
        por_cultivo.group_by("BLOQUE", maintain_order=True)
        .agg(
            pl.col("ZONA").first().alias("ZONA"),
            pl.col("CULTIVO").first().alias("CULTIVO"),
            pl.col("CAMAS_CULTIVO").sum().alias("CAMAS_ACTIVAS"),
        )
        .with_columns(
            pl.lit("PYGAN").alias("FINCA"),
            pl.lit(semana, dtype=pl.Int64).alias("SEMANA"),
        )
        .select(["FINCA", "SEMANA", "ZONA", "BLOQUE", "CULTIVO", "CAMAS_ACTIVAS"])
    )
    return resumen_blq


def cargar_estados_cultivo_polars(etl_dir: str) -> pl.DataFrame:
    HISTORICO_DIR.mkdir(parents=True, exist_ok=True)
    legacy_cache = BASE_DIR / "cache_etl_polars.parquet"
    if not CACHE_ETL_PARQUET.exists() and legacy_cache.exists():
        shutil.copy2(legacy_cache, CACHE_ETL_PARQUET)

    if not os.path.exists(etl_dir):
        if CACHE_ETL_PARQUET.exists():
            print(f"Carpeta ETL no disponible en este entorno; cargando desde {CACHE_ETL_PARQUET}...")
            return pl.read_parquet(CACHE_ETL_PARQUET)
        raise FileNotFoundError(f"No existe {etl_dir} ni caché {CACHE_ETL_PARQUET}")

    archivos_por_sem = {}
    for f in sorted(os.listdir(etl_dir)):
        if f.lower().endswith(".xlsx") and not f.startswith("~$"):
            sem = extraer_semana_nombre(f)
            if sem is not None:
                archivos_por_sem[sem] = os.path.join(etl_dir, f)

    semanas_disponibles = set(archivos_por_sem.keys())
    df_cache = None
    semanas_cacheadas = set()
    semanas_modificadas = set()

    if CACHE_ETL_PARQUET.exists():
        cache_mtime = os.path.getmtime(CACHE_ETL_PARQUET)
        semanas_modificadas = {
            sem
            for sem, fpath in archivos_por_sem.items()
            if os.path.getmtime(fpath) > cache_mtime
        }
        df_cache = pl.read_parquet(CACHE_ETL_PARQUET)
        df_cache = df_cache.filter(
            pl.col("SEMANA").is_in(list(semanas_disponibles - semanas_modificadas))
        )
        semanas_cacheadas = set(df_cache["SEMANA"].unique().to_list())

    semanas_faltantes = sorted((semanas_disponibles - semanas_cacheadas) | semanas_modificadas)
    if not semanas_faltantes and df_cache is not None:
        print(f"Cargando ETL Polars desde Parquet ({len(semanas_disponibles)} semanas)...")
        return df_cache.sort(["SEMANA", "BLOQUE"])

    archivos_nuevos = [archivos_por_sem[s] for s in semanas_faltantes]
    print(f"Procesando {len(archivos_nuevos)} archivo(s) nuevo(s) de Estado de Cultivo: {semanas_faltantes}...")
    dfs = [df_cache] if df_cache is not None and not df_cache.is_empty() else []
    with ProcessPoolExecutor() as executor:
        for res in executor.map(procesar_archivo_estado_polars, archivos_nuevos):
            if res is not None:
                dfs.append(res)

    df_ec = pl.concat(dfs).sort(["SEMANA", "BLOQUE"])
    df_ec.write_parquet(CACHE_ETL_PARQUET, compression="zstd")
    return df_ec


def abrir_excel_seguro(filepath: str):
    try:
        with open(filepath, "rb"):
            return filepath, None
    except PermissionError:
        tmp_dir = tempfile.mkdtemp()
        tmp_path = os.path.join(tmp_dir, os.path.basename(filepath))
        if os.name == "nt":
            os.system(
                f'powershell -NoProfile -Command "Copy-Item -LiteralPath \'{filepath}\' -Destination \'{tmp_path}\' -Force"'
            )
        else:
            shutil.copy2(filepath, tmp_path)
        return tmp_path, tmp_dir


def construir_base_powerbi_y_paquete_historico():
    t0 = time.perf_counter()
    HISTORICO_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Cargar ETL de Estados de Cultivo en Polars
    df_ec = cargar_estados_cultivo_polars(ETL_DIR)
    max_sem_ec = int(df_ec["SEMANA"].max())

    # 2. Leer PRECIPITACION, EVAPORACION y RIEGO POR BLQ con fastexcel (Calamine) + Polars
    ruta_lectura, tmp_dir = abrir_excel_seguro(RIEGOS_PATH)
    try:
        reader = fastexcel.read_excel(ruta_lectura)

        sh_prec = reader.load_sheet("PRECIPITACION", use_columns=list(range(8)))
        df_prec_raw = pl.from_arrow(sh_prec.to_arrow())
        df_prec_raw.columns = ["SEMANA"] + DIAS
        df_prec_raw = (
            df_prec_raw.with_columns(
                pl.col("SEMANA").cast(pl.Float64, strict=False).cast(pl.Int64, strict=False),
                *[pl.col(d).cast(pl.Float64, strict=False) for d in DIAS],
            )
            .filter(pl.col("SEMANA").is_not_null())
            .unique(subset=["SEMANA"], keep="last")
        )
        semanas_con_prec = set(
            df_prec_raw.filter(pl.any_horizontal([pl.col(d).is_not_null() for d in DIAS]))["SEMANA"].to_list()
        )
        df_prec = df_prec_raw.with_columns(*[pl.col(d).fill_null(0.0) for d in DIAS])

        sh_evap = reader.load_sheet("EVAPORACION", use_columns=list(range(8)))
        df_evap_raw = pl.from_arrow(sh_evap.to_arrow())
        df_evap_raw.columns = ["SEMANA"] + DIAS
        df_evap_raw = (
            df_evap_raw.with_columns(
                pl.col("SEMANA").cast(pl.Float64, strict=False).cast(pl.Int64, strict=False),
                *[pl.col(d).cast(pl.Float64, strict=False) for d in DIAS],
            )
            .filter(pl.col("SEMANA").is_not_null())
            .unique(subset=["SEMANA"], keep="last")
        )
        semanas_con_evap = set(
            df_evap_raw.filter(pl.any_horizontal([pl.col(d).is_not_null() for d in DIAS]))["SEMANA"].to_list()
        )
        df_evap = df_evap_raw.with_columns(*[pl.col(d).fill_null(0.0) for d in DIAS])

        sh_riego = reader.load_sheet("RIEGO POR BLQ", use_columns=list(range(1, 12)))
        df_riego = pl.from_arrow(sh_riego.to_arrow())
        df_riego.columns = ["SEMANA", "ZONA_R", "BLOQUE", "DEESCRIPCION"] + DIAS
        df_riego = (
            df_riego.with_columns(
                pl.col("SEMANA").cast(pl.Float64, strict=False).cast(pl.Int64, strict=False),
                pl.col("BLOQUE").cast(pl.Utf8).str.strip_chars().str.replace(r"\.0$", ""),
                pl.col("DEESCRIPCION").cast(pl.Utf8).str.strip_chars(),
                *[pl.col(d).cast(pl.Float64, strict=False).fill_null(0.0) for d in DIAS],
            )
            .filter(pl.col("SEMANA").is_not_null())
            .unique(subset=["SEMANA", "BLOQUE", "DEESCRIPCION"], keep="last")
        )
        semanas_con_riego = set(df_riego["SEMANA"].unique().to_list())
    finally:
        if tmp_dir and os.path.exists(tmp_dir):
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # Proyectar semanas en curso posteriores al último archivo de Estado de Cultivo
    semanas_registradas = semanas_con_riego | semanas_con_prec | semanas_con_evap
    semanas_en_curso = sorted(s for s in semanas_registradas if s > max_sem_ec)

    if semanas_en_curso:
        print(
            f"\n[INFO] Semanas en curso sin archivo de Estado de Cultivo aún: {semanas_en_curso}. "
            f"Usando el mapeo de bloques de la última semana disponible ({max_sem_ec})."
        )
        df_ultima_sem = df_ec.filter(pl.col("SEMANA") == max_sem_ec)
        copias = [
            df_ultima_sem.with_columns(pl.lit(sem_nueva, dtype=pl.Int64).alias("SEMANA"))
            for sem_nueva in semanas_en_curso
        ]
        df_ec = pl.concat([df_ec, *copias]).sort(["SEMANA", "BLOQUE"])

    # 3. Unpivot de los 7 días y cálculo en Polars
    df_dias = pl.DataFrame({"DIA": DIAS, "ORDEN_DIA": list(range(7))})
    prec_largo = df_prec.unpivot(index=["SEMANA"], on=DIAS, variable_name="DIA", value_name="PREC_MM")
    evap_largo = df_evap.unpivot(index=["SEMANA"], on=DIAS, variable_name="DIA", value_name="EVAP_MM")
    cam_largo = (
        df_riego.filter(pl.col("DEESCRIPCION") == "RIEGO CAMINOS/M3 BLOQUE")
        .unpivot(index=["SEMANA", "BLOQUE"], on=DIAS, variable_name="DIA", value_name="VECES_CAMINOS")
    )
    got_largo = (
        df_riego.filter(pl.col("DEESCRIPCION") == "RIEGO GOTEO/M3 BLOQUE")
        .unpivot(index=["SEMANA", "BLOQUE"], on=DIAS, variable_name="DIA", value_name="MIN_GOTEO")
    )

    df_base = (
        df_ec.join(df_dias, how="cross")
        .join(prec_largo, on=["SEMANA", "DIA"], how="left")
        .join(evap_largo, on=["SEMANA", "DIA"], how="left")
        .join(cam_largo, on=["SEMANA", "BLOQUE", "DIA"], how="left")
        .join(got_largo, on=["SEMANA", "BLOQUE", "DIA"], how="left")
        .with_columns(
            pl.col("PREC_MM").fill_null(0.0),
            pl.col("EVAP_MM").fill_null(0.0),
            pl.col("VECES_CAMINOS").fill_null(0.0),
            pl.col("MIN_GOTEO").fill_null(0.0),
        )
        .with_columns(
            (pl.col("VECES_CAMINOS") * FACTOR_CAMINOS_MM_POR_VEZ).alias("CAMINOS_MM"),
            (pl.col("MIN_GOTEO") * FACTOR_GOTEO_MM_POR_MIN).alias("GOTEO_MM"),
        )
        .with_columns(
            (pl.col("PREC_MM") + pl.col("CAMINOS_MM") + pl.col("GOTEO_MM")).alias("APORTE_TOTAL_MM"),
        )
        .with_columns(
            (pl.col("APORTE_TOTAL_MM") - pl.col("EVAP_MM")).alias("BALANCE_MM"),
        )
        .sort(["SEMANA", "BLOQUE", "ORDEN_DIA"])
    )

    df_mm = df_base.select(
        pl.col("FINCA"),
        pl.col("SEMANA"),
        pl.col("ZONA"),
        pl.col("BLOQUE"),
        pl.col("CULTIVO"),
        pl.col("DIA"),
        pl.col("PREC_MM").alias("PRECIPITACION"),
        pl.col("CAMINOS_MM").alias("RIEGO CAMINOS/MM BLOQUE"),
        pl.col("GOTEO_MM").alias("RIEGO GOTEO/MM BLOQUE"),
        pl.col("EVAP_MM").alias("EVAPORACION"),
    )

    # 4. Construir tablas de ciclos productivos en mm
    max_sem_actual = int(df_mm["SEMANA"].max())
    df_finca_res, df_finca_sem, df_mod_res, df_mod_sem = construir_tablas_ciclos_completas(
        df_ec, max_sem_actual
    )

    # 5. Guardar paquete histórico portable en Parquet (para Linux / Flask / VPS)
    modelos_dict = cargar_modelos_bloques()
    modelos_set = set(modelos_dict.keys())

    df_hist_riegos = df_base.select([
        "FINCA", "SEMANA", "ZONA", "BLOQUE", "CULTIVO", "DIA", "ORDEN_DIA",
        "VECES_CAMINOS", "MIN_GOTEO",
        pl.col("PREC_MM").alias("PRECIPITACION"),
        pl.col("CAMINOS_MM").alias("RIEGO CAMINOS/MM BLOQUE"),
        pl.col("GOTEO_MM").alias("RIEGO GOTEO/MM BLOQUE"),
        pl.col("EVAP_MM").alias("EVAPORACION"),
        "APORTE_TOTAL_MM", "BALANCE_MM",
    ])
    df_hist_clima = (
        prec_largo.join(evap_largo, on=["SEMANA", "DIA"], how="full", coalesce=True)
        .join(df_dias, on="DIA", how="left")
        .filter(pl.col("SEMANA") <= max_sem_actual)
        .with_columns(pl.col("PREC_MM").fill_null(0.0), pl.col("EVAP_MM").fill_null(0.0))
        .sort(["SEMANA", "ORDEN_DIA"])
    )
    df_catalogo_bloques = (
        df_ec.sort("SEMANA")
        .group_by("BLOQUE")
        .agg(
            pl.col("ZONA").last().alias("ZONA"),
            pl.col("CULTIVO").last().alias("CULTIVO"),
            pl.col("CAMAS_ACTIVAS").last().alias("CAMAS_ACTIVAS"),
            pl.col("SEMANA").last().alias("SEMANA"),
        )
        .with_columns(
            pl.col("BLOQUE").is_in(list(modelos_set)).cast(pl.Int64).alias("ES_MODELO")
        )
        .sort("BLOQUE")
    )
    df_modelos_meta = pl.DataFrame(
        [{"BLOQUE": k, "CAMAS_MODELO": v} for k, v in sorted(modelos_dict.items())]
    )

    df_hist_riegos.write_parquet(HISTORICO_DIR / "riegos_diarios_mm.parquet", compression="zstd")
    df_hist_clima.write_parquet(HISTORICO_DIR / "clima_diario_mm.parquet", compression="zstd")
    df_catalogo_bloques.write_parquet(HISTORICO_DIR / "bloques_catalogo.parquet", compression="zstd")
    df_modelos_meta.write_parquet(HISTORICO_DIR / "modelos_meta.parquet", compression="zstd")
    df_finca_res.write_parquet(HISTORICO_DIR / "ciclos_finca.parquet", compression="zstd")
    df_finca_sem.write_parquet(HISTORICO_DIR / "ciclos_finca_semanal.parquet", compression="zstd")

    print(
        f"\n=== PAQUETE HISTÓRICO PORTABLE GUARDADO EN {HISTORICO_DIR} ===\n"
        f"  - riegos_diarios_mm.parquet:    {df_hist_riegos.height:,} filas\n"
        f"  - bloques_catalogo.parquet:     {df_catalogo_bloques.height:,} bloques\n"
        f"  - ciclos_finca.parquet:         {df_finca_res.height:,} ciclos ({df_mod_res.height} modelo)\n"
        f"  - ciclos_finca_semanal.parquet: {df_finca_sem.height:,} semanas-ciclo"
    )

    # 6. Exportar Excel local para Power BI Desktop
    with xlsxwriter.Workbook(OUTPUT_BASE_PATH) as wb:
        df_mm.write_excel(workbook=wb, worksheet="mm DE AGUA POR BLQ")
        df_mod_res.write_excel(workbook=wb, worksheet="CICLOS_MODELO")
        df_mod_sem.write_excel(workbook=wb, worksheet="CICLOS_SEMANAL")
        df_finca_res.write_excel(workbook=wb, worksheet="CICLOS_FINCA")
        df_finca_sem.write_excel(workbook=wb, worksheet="CICLOS_FINCA_SEMANAL")

    print(f"Tiempo total de corrida: {time.perf_counter() - t0:.2f} s")


if __name__ == "__main__":
    construir_base_powerbi_y_paquete_historico()
