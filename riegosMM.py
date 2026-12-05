import os
import pandas as pd
import numpy as np
import openpyxl

pd.set_option("display.max_columns", None)
pd.set_option("display.width", 1000)

path = r"C:\Users\rvelez\OneDrive - Elite Flower\Documentos\Documento RENE VELEZ\RIEGOS\RIEGOS SEMANAS\NUEVOS\RIEGOS POR SEMANA 2.xlsx"
output_dir = os.path.dirname(os.path.abspath(__file__))
output_path = os.path.join(output_dir, "bq modelo.xlsx")

def normalizar_bloque(serie):
    return (
        serie.astype(str)
        .str.strip()
        .str.replace(r"\.0$", "", regex=True)
    )

# 1. Leer la tabla madre: hoja 'm3 DE AGUA POR BLQ' con encabezado en la fila 2 (header=1)
df = pd.read_excel(
    path,
    sheet_name="m3 DE AGUA POR BLQ",
    header=1,
    usecols="A:N"
)

# Limpiar nombres de columnas (ej. 'SEMANA ' -> 'SEMANA')
df.columns = df.columns.astype(str).str.strip()

# Filtrar filas válidas de la tabla madre
df = df[df["FINCA"].notna()].copy()
df["SEMANA"] = df["SEMANA"].astype(int)
df["BLOQUE"] = normalizar_bloque(df["BLOQUE"])

dias = ["LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES", "SABADO", "DOMINGO"]
for dia in dias:
    df[dia] = pd.to_numeric(df[dia], errors="coerce").fillna(0.0)

df["SUBTOTAL"] = df[dias].sum(axis=1)

# 2. Leer la hoja 'modelos' con el listado de bloques modelo
df_modelos = pd.read_excel(path, sheet_name="modelos")
df_modelos.columns = df_modelos.columns.astype(str).str.strip()
df_modelos = df_modelos[df_modelos["Bloques"].notna()].copy()
df_modelos["BLOQUE"] = normalizar_bloque(df_modelos["Bloques"])

# 3. Hacer JOIN entre la tabla madre y los bloques modelo (sin ZONA)
df_join = df.merge(df_modelos[["BLOQUE"]], on="BLOQUE", how="inner")

# Pasar los días (+ SUBTOTAL) a filas y la DEESCRIPCION a columnas
orden_dias = dias + ["SUBTOTAL"]
orden_desc = [
    "PRECIPITACION",
    "RIEGO CAMINOS/M3 BLOQUE",
    "RIEGO GOTEO/M3 BLOQUE",
    "EVAPORACION",
]

df_largo = df_join.melt(
    id_vars=["FINCA", "SEMANA", "BLOQUE", "CULTIVO", "DEESCRIPCION"],
    value_vars=orden_dias,
    var_name="DIA",
    value_name="VALOR",
)

df_largo["DIA"] = pd.Categorical(df_largo["DIA"], categories=orden_dias, ordered=True)

df_consolidado = (
    df_largo.pivot_table(
        index=["FINCA", "SEMANA", "BLOQUE", "CULTIVO", "DIA"],
        columns="DEESCRIPCION",
        values="VALOR",
        aggfunc="sum",
        observed=True,
    )
    .reindex(columns=orden_desc)
    .reset_index()
)

df_consolidado.columns.name = None

print("=== TABLA BLOQUES MODELO (DÍAS EN FILAS, DESCRIPCIÓN EN COLUMNAS) ===")
print(df_consolidado.head(24))
print(f"\nTotal de filas en bq modelo: {len(df_consolidado):,}")

# 4. Guardar archivo de salida 'bq modelo.xlsx'
df_consolidado.to_excel(output_path, index=False, sheet_name="BQ_MODELO")
print(f"\nArchivo generado exitosamente en: {output_path}")
