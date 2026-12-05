import os
import io
import re
import tempfile
import shutil
import urllib.request
import fastexcel
import polars as pl
from core.calculos import yyww_to_monday, weeks_between, iter_yyww_range

TPSR_BASE_2403 = os.getenv(
    "TPSR_BASE_PATH",
    r"C:\Users\rvelez\OneDrive - Elite Flower\Documentos\Documento RENE VELEZ\TPSR\2024\Copia de TPSR LETREROS 2403.xlsx",
)
TPSR_2026_DIR = os.getenv(
    "TPSR_2026_DIR",
    r"C:\Users\rvelez\OneDrive - Elite Flower\Documentos\Documento RENE VELEZ\TPSR\2026",
)
RIEGOS_PATH = os.getenv(
    "RIEGOS_EXCEL_PATH",
    r"C:\Users\rvelez\OneDrive - Elite Flower\Documentos\Documento RENE VELEZ\RIEGOS\RIEGOS SEMANAS\NUEVOS\RIEGOS POR SEMANA 2.xlsx",
)
COSECHAS_API_URL = os.getenv(
    "COSECHAS_API_URL",
    "https://velezrapp.cloud/cosechas/api/datos-semanales.csv?api_key=florsani2026",
)

# Lag biológico mínimo (semanas desde inicio de Siembra/Poda hasta 1ra cosecha de ese ciclo)
MIN_LAG_POR_CULTIVO = {
    "SUNFLOWER": 6,
    "VERONICA": 7,
    "SOLIDAGO": 8,
    "GYPSOPHILA": 9,
    "HYPERICUM": 14,
    "LYSIMACHIA": 8,
    "RUMEX": 8,
}


def norm_prod_maestro(prod: str, area_prod: str = "") -> str:
    p = (prod or "").upper().strip()
    ap = (area_prod or "").upper().strip()
    if any(x in p or x in ap for x in ("MOSTAZA", "VICIA", "EUCALIPT", "AVENA")):
        return "EXCLUIR"
    if "HYPER" in p or "HYPER" in ap:
        return "HYPERICUM"
    if "VERONICA" in p or "VERONICA" in ap:
        return "VERONICA"
    if "GYPSO" in p or "GYPSO" in ap:
        return "GYPSOPHILA"
    if "SOLIDAGO" in p or "SOLIDAGO" in ap:
        return "SOLIDAGO"
    if "SUNFLOWER" in p or "SUNFLOWER" in ap:
        return "SUNFLOWER"
    if "LYSIMACHIA" in p or "LYSIMACHIA" in ap:
        return "LYSIMACHIA"
    if "RUMEX" in p or "RUMEX" in ap:
        return "RUMEX"
    return ap or p


def leer_excel_seguro_fast(filepath: str):
    try:
        with open(filepath, "rb"):
            return fastexcel.read_excel(filepath), None
    except PermissionError:
        tmp_dir = tempfile.mkdtemp()
        tmp_path = os.path.join(tmp_dir, os.path.basename(filepath))
        if os.name == "nt":
            import subprocess
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", f"Copy-Item -LiteralPath '{filepath}' -Destination '{tmp_path}' -Force"],
                check=True,
            )
        else:
            shutil.copy2(filepath, tmp_path)
        return fastexcel.read_excel(tmp_path), tmp_dir


def cargar_modelos_bloques() -> dict[str, float]:
    reader, tmp_dir = leer_excel_seguro_fast(RIEGOS_PATH)
    try:
        df_mod = pl.from_arrow(reader.load_sheet("modelos").to_arrow())
        out = {}
        for r in df_mod.to_dicts():
            b = str(r.get("Bloques") or "").strip().removesuffix(".0")
            if b:
                out[b] = float(r.get("Camas") or 0.0)
        return out
    finally:
        if tmp_dir and os.path.exists(tmp_dir):
            shutil.rmtree(tmp_dir, ignore_errors=True)


def cargar_eventos_tpsr(bloques_set: set[str]) -> pl.DataFrame:
    rows_tpsr = []
    reader, tmp_dir = leer_excel_seguro_fast(TPSR_BASE_2403)
    try:
        df_base = pl.from_arrow(reader.load_sheet("BASE", use_columns=list(range(15))).to_arrow())
        df_base.columns = [
            "ANIO", "SEMANA_6", "SEM2", "FECHA", "NUM_PODA_SIEM", "NOVEDAD",
            "AREA_PROD", "PRODUCTO", "VARIEDAD", "COLOR", "PROCEDENCIA",
            "BLOQUE", "UBIC_CAMA", "TOTAL_CAMAS", "PLANTAS",
        ]
        for r in df_base.to_dicts():
            blq = str(r["BLOQUE"] or "").strip().removesuffix(".0")
            if blq not in bloques_set or r["SEMANA_6"] is None:
                continue
            try:
                yyww = int(float(r["SEMANA_6"])) % 10000
            except Exception:
                continue
            if yyww < 2440:
                continue
            pm = norm_prod_maestro(str(r["PRODUCTO"] or ""), str(r["AREA_PROD"] or ""))
            if pm == "EXCLUIR" or not pm:
                continue
            rows_tpsr.append({
                "BLOQUE": blq,
                "YYWW": yyww,
                "NOVEDAD": str(r["NOVEDAD"] or "").strip().capitalize(),
                "NUM_PS": str(r["NUM_PODA_SIEM"] or "").strip().removesuffix(".0"),
                "PROD_MAESTRO": pm,
                "CAMAS": float(r["TOTAL_CAMAS"] or 0.0),
                "PLANTAS": float(r["PLANTAS"] or 0.0),
            })
    finally:
        if tmp_dir and os.path.exists(tmp_dir):
            shutil.rmtree(tmp_dir, ignore_errors=True)

    max_yyww_base = max((x["YYWW"] for x in rows_tpsr), default=0)

    if os.path.exists(TPSR_2026_DIR):
        archivos_26 = sorted(
            os.path.join(TPSR_2026_DIR, f)
            for f in os.listdir(TPSR_2026_DIR)
            if f.upper().startswith("TPSR LETREROS") and f.lower().endswith(".xlsx") and not f.startswith("~$")
        )
        if archivos_26:
            ult_tpsr = archivos_26[-1]
            r_ult, tmp_u = leer_excel_seguro_fast(ult_tpsr)
            try:
                if "DATOS" in r_ult.sheet_names:
                    df_u = pl.from_arrow(r_ult.load_sheet("DATOS", header_row=3, use_columns=list(range(19))).to_arrow())
                    for r in df_u.to_dicts():
                        blq = str(r.get("Bloque") or "").strip().removesuffix(".0")
                        sem_ok = r.get("SEMANA OK")
                        if blq not in bloques_set or sem_ok is None:
                            continue
                        try:
                            yyww = int(float(sem_ok)) % 10000
                        except Exception:
                            continue
                        if yyww <= max_yyww_base:
                            continue
                        pm = norm_prod_maestro(str(r.get("PRODUCTO") or ""), str(r.get("AREA PRODUCTO") or ""))
                        if pm == "EXCLUIR" or not pm:
                            continue
                        rows_tpsr.append({
                            "BLOQUE": blq,
                            "YYWW": yyww,
                            "NOVEDAD": str(r.get("Novedad") or "").strip().capitalize(),
                            "NUM_PS": str(r.get("# Poda / Siembra ") or r.get("# Poda / Siembra") or "").strip().removesuffix(".0"),
                            "PROD_MAESTRO": pm,
                            "CAMAS": float(r.get("Total camas") or 0.0),
                            "PLANTAS": float(r.get("PLANTAS") or 0.0),
                        })
            finally:
                if tmp_u and os.path.exists(tmp_u):
                    shutil.rmtree(tmp_u, ignore_errors=True)

    return (
        pl.DataFrame(rows_tpsr)
        .group_by(["BLOQUE", "YYWW", "NOVEDAD", "NUM_PS", "PROD_MAESTRO"])
        .agg(pl.col("CAMAS").sum(), pl.col("PLANTAS").sum())
        .sort(["BLOQUE", "YYWW"])
    )


def cargar_cosechas_api(bloques_set: set[str]) -> pl.DataFrame:
    req = urllib.request.Request(COSECHAS_API_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        raw = resp.read().decode("utf-8-sig")
    df_cos = pl.read_csv(io.StringIO(raw), separator=";", infer_schema_length=20000, ignore_errors=True)
    return (
        df_cos.with_columns(
            pl.col("bloque").cast(pl.Utf8).str.strip_chars().str.replace(r"\.0$", "").alias("BLOQUE"),
            ((pl.col("anio") % 100) * 100 + pl.col("semana")).cast(pl.Int64).alias("YYWW"),
            pl.col("producto_maestro").cast(pl.Utf8).str.strip_chars().str.to_uppercase().alias("PROD_COS"),
        )
        .filter(pl.col("BLOQUE").is_in(list(bloques_set)))
        .group_by(["BLOQUE", "YYWW", "PROD_COS"])
        .agg(
            pl.col("total_tallos").sum().alias("TALLOS"),
            pl.col("mallas").sum().alias("MALLAS"),
        )
        .sort(["BLOQUE", "YYWW"])
    )


def _orden_natural_bloque(b: str):
    m = re.match(r"(\d+)(.*)", b)
    return (int(m.group(1)), m.group(2)) if m else (9999, b)


def construir_tablas_ciclos_completas(
    df_ec: pl.DataFrame, max_sem_riego: int
) -> tuple[pl.DataFrame, pl.DataFrame, pl.DataFrame, pl.DataFrame]:
    """
    Construye los ciclos productivos (TPSR vs API Cosechas) en milímetros (mm):
      - df_finca_res y df_finca_sem: TODOS los bloques activos de la finca (para elegir cualquier bloque X a evaluar)
      - df_mod_res y df_mod_sem: Los 14 bloques modelo (las metas / benchmarks contra los cuales comparar)
    """
    modelos_camas = cargar_modelos_bloques()
    modelos_set = set(modelos_camas.keys())

    # Camas de referencia y zona por bloque de toda la finca desde df_ec
    info_ec = (
        df_ec.group_by("BLOQUE")
        .agg(
            pl.col("CAMAS_ACTIVAS").median().alias("CAMAS_REF"),
            pl.col("ZONA").last().alias("ZONA"),
        )
    )
    camas_ref_map = {r["BLOQUE"]: float(r["CAMAS_REF"]) for r in info_ec.to_dicts()}
    zona_map = {r["BLOQUE"]: str(r["ZONA"]) for r in info_ec.to_dicts()}
    for b, c in modelos_camas.items():
        camas_ref_map.setdefault(b, c)

    todos_bloques = sorted(set(camas_ref_map.keys()) | modelos_set, key=_orden_natural_bloque)
    todos_set = set(todos_bloques)

    df_tw = cargar_eventos_tpsr(todos_set)
    df_cos_all = cargar_cosechas_api(todos_set)

    # Indexar eventos y cosechas por bloque para ejecución ultrarrápida
    ev_por_blq = {}
    for r in df_tw.to_dicts():
        ev_por_blq.setdefault(r["BLOQUE"], []).append(r)

    cos_por_blq = {}
    for r in df_cos_all.to_dicts():
        cos_por_blq.setdefault(r["BLOQUE"], []).append(r)

    finca_resumen = []
    finca_semanal = []

    for b in todos_bloques:
        ref_camas = modelos_camas.get(b, camas_ref_map.get(b, 10.0))
        zona_b = zona_map.get(b, "SIN ZONA")
        es_modelo = "bq_modelo" if b in modelos_set else "bq_normal"
        ev_list = ev_por_blq.get(b, [])
        if not ev_list:
            continue

        clusters = []
        for ev in ev_list:
            placed = False
            for cl in reversed(clusters):
                if (
                    cl["NOVEDAD"] == ev["NOVEDAD"]
                    and cl["PROD_MAESTRO"] == ev["PROD_MAESTRO"]
                    and (ev["NOVEDAD"] == "Siembra" or cl["NUM_PS"] == ev["NUM_PS"])
                    and weeks_between(cl["YYWW_LAST_EV"], ev["YYWW"]) <= 7
                ):
                    cl["YYWW_LAST_EV"] = max(cl["YYWW_LAST_EV"], ev["YYWW"])
                    cl["CAMAS"] += ev["CAMAS"]
                    cl["PLANTAS"] += ev["PLANTAS"]
                    placed = True
                    break
            if not placed:
                clusters.append({
                    "BLOQUE": b,
                    "YYWW_INICIO": ev["YYWW"],
                    "YYWW_LAST_EV": ev["YYWW"],
                    "NOVEDAD": ev["NOVEDAD"],
                    "NUM_PS": ev["NUM_PS"],
                    "PROD_MAESTRO": ev["PROD_MAESTRO"],
                    "CAMAS": ev["CAMAS"],
                    "PLANTAS": ev["PLANTAS"],
                    "COSECHAS": {},
                })

        clusters = [c for c in clusters if c["CAMAS"] >= 0.15 * ref_camas]
        clusters.sort(key=lambda x: x["YYWW_INICIO"])
        if not clusters:
            continue

        for h in cos_por_blq.get(b, []):
            h_sem = int(h["YYWW"])
            h_prod = norm_prod_maestro(h["PROD_COS"])
            min_lag = MIN_LAG_POR_CULTIVO.get(h_prod, 6)
            cands = [
                c for c in clusters
                if c["PROD_MAESTRO"] == h_prod and weeks_between(c["YYWW_INICIO"], h_sem) >= min_lag
            ]
            if cands:
                elegido = cands[-1]
                elegido["COSECHAS"][h_sem] = elegido["COSECHAS"].get(h_sem, 0) + int(h["TALLOS"])

        clusters_validos = [
            c for c in clusters
            if c["COSECHAS"] or c["YYWW_INICIO"] >= 2601
        ]

        conteo_por_anio = {}
        for idx, c in enumerate(clusters_validos):
            sem_ini = int(c["YYWW_INICIO"])
            anio_ini = 2000 + (sem_ini // 100)

            if c["COSECHAS"]:
                sem_1ra_cos = min(c["COSECHAS"].keys())
                sem_ult_cos = max(c["COSECHAS"].keys())
                tallos_tot = sum(c["COSECHAS"].values())
                sig = clusters_validos[idx + 1] if idx + 1 < len(clusters_validos) else None
                min_lag_sig = MIN_LAG_POR_CULTIVO.get(sig["PROD_MAESTRO"], 6) if sig else 99
                if sem_ult_cos >= max_sem_riego and (sig is None or weeks_between(sig["YYWW_INICIO"], max_sem_riego) < min_lag_sig):
                    estado = "En cosecha"
                    sem_fin = max(sem_ult_cos, max_sem_riego)
                else:
                    estado = "Cerrado"
                    sem_fin = sem_ult_cos
            else:
                # Si hubo un nuevo evento posterior en el mismo bloque y este nunca registró cosecha, cerrarlo antes del siguiente
                sig = clusters_validos[idx + 1] if idx + 1 < len(clusters_validos) else None
                sem_1ra_cos = None
                sem_ult_cos = None
                tallos_tot = 0
                if sig is not None and sig["YYWW_INICIO"] > sem_ini:
                    estado = "Cerrado sin cosecha API"
                    sem_fin = sig["YYWW_INICIO"]
                else:
                    estado = "En desarrollo"
                    sem_fin = max(sem_ini, max_sem_riego)

            conteo_por_anio[anio_ini] = conteo_por_anio.get(anio_ini, 0) + 1
            num_ciclo_anio = conteo_por_anio[anio_ini]

            tipo_ev = "Siembra" if c["NOVEDAD"] == "Siembra" else f"Poda {c['NUM_PS']}"
            id_ciclo = f"{b}_{anio_ini}_C{num_ciclo_anio}"
            semanas_lista = iter_yyww_range(sem_ini, sem_fin)
            total_semanas = len(semanas_lista)

            rango_txt = (
                f"{sem_ini} - {sem_ult_cos}"
                if sem_ult_cos is not None and estado == "Cerrado"
                else f"{sem_ini} - {sem_fin} ({estado})"
            )
            etiqueta_ciclo = f"Blq {b} | {anio_ini} - Ciclo {num_ciclo_anio} | {rango_txt} | {c['PROD_MAESTRO']} ({tipo_ev})"

            finca_resumen.append({
                "ID_CICLO": id_ciclo,
                "BLOQUE": b,
                "ZONA": zona_b,
                "TIPO_BLOQUE": es_modelo,
                "ANIO_INICIO": anio_ini,
                "NUM_CICLO_ANIO": num_ciclo_anio,
                "CICLO_CORTO": f"{anio_ini} - Ciclo {num_ciclo_anio}",
                "ETIQUETA_CICLO": etiqueta_ciclo,
                "RANGO_SEMANAS": rango_txt,
                "TIPO_EVENTO": tipo_ev,
                "CULTIVO_CICLO": c["PROD_MAESTRO"],
                "SEM_INICIO": sem_ini,
                "SEM_FIN_SIEMBRA_PODA": int(c["YYWW_LAST_EV"]),
                "SEM_PRIMERA_COSECHA": sem_1ra_cos,
                "SEM_ULTIMA_COSECHA": sem_ult_cos,
                "SEM_FIN_CICLO": sem_fin,
                "TOTAL_SEMANAS_CICLO": total_semanas,
                "TALLOS_COSECHADOS": tallos_tot,
                "PLANTAS_TPSR": int(round(c["PLANTAS"])),
                "ESTADO_CICLO": estado,
                "ORDEN_CICLO": sem_ini,
            })

            for idx_sem, sem_yyww in enumerate(semanas_lista, start=1):
                tallos_sem = c["COSECHAS"].get(sem_yyww, 0)
                etapa_sem = (
                    "Cosecha"
                    if sem_1ra_cos is not None and sem_yyww >= sem_1ra_cos
                    else "Vegetativo"
                )
                finca_semanal.append({
                    "ID_CICLO": id_ciclo,
                    "BLOQUE": b,
                    "SEMANA": sem_yyww,
                    "BLOQUE_SEMANA": f"{b}_{sem_yyww}",
                    "NUM_SEMANA_CICLO": idx_sem,
                    "SEMANA_CICLO_TXT": f"Sem {idx_sem:02d}",
                    "DETALLE_SEMANA_CICLO": f"Sem {idx_sem:02d} ({sem_yyww})",
                    "ETAPA_SEMANA": etapa_sem,
                    "TALLOS_SEMANA": tallos_sem,
                })

    df_finca_res = pl.DataFrame(finca_resumen)
    df_finca_sem = pl.DataFrame(finca_semanal)

    df_mod_res = df_finca_res.filter(pl.col("TIPO_BLOQUE") == "bq_modelo")
    ids_mod = set(df_mod_res["ID_CICLO"].to_list())
    df_mod_sem = df_finca_sem.filter(pl.col("ID_CICLO").is_in(list(ids_mod)))

    return df_finca_res, df_finca_sem, df_mod_res, df_mod_sem
