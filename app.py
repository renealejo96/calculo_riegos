
"""
Aplicación base en Flask para Control y Cálculo de Riegos en mm (L/m²).
Al arrancar en Linux o VPS, verifica e inicializa automáticamente 'data/riegos.db'
con los >108,000 registros históricos empaquetados en 'data/historico/*.parquet'.
"""
import os
from flask import Flask, jsonify, render_template, request
from core.db import (
    get_connection,
    guardar_riego_operario,
    inicializar_db_desde_historico,
)
from core.calculos import DIAS_SEMANA, yyww_actual

app = Flask(__name__)

# Auto-inicializar SQLite desde el histórico Parquet en el primer arranque (Linux / VPS)
inicializar_db_desde_historico(reset=False)


@app.route("/")
def index():
    return render_template("index.html", dias=DIAS_SEMANA, semana_actual=yyww_actual())


@app.route("/api/resumen")
def api_resumen():
    conn = get_connection()
    try:
        stats = conn.execute(
            """
            SELECT
                COUNT(*) AS total_registros,
                MIN(semana) AS semana_min,
                MAX(semana) AS semana_max,
                COUNT(DISTINCT bloque) AS total_bloques,
                COUNT(DISTINCT zona) AS total_zonas
            FROM riegos_diarios
            """
        ).fetchone()
        cultivos = [
            r["cultivo"]
            for r in conn.execute(
                "SELECT DISTINCT cultivo FROM riegos_diarios ORDER BY cultivo"
            ).fetchall()
        ]
        ciclos_cnt = conn.execute("SELECT COUNT(*) FROM ciclos_finca").fetchone()[0]
        return jsonify({**dict(stats), "cultivos": cultivos, "total_ciclos": ciclos_cnt})
    finally:
        conn.close()


@app.route("/api/bloques")
def api_bloques():
    cultivo = request.args.get("cultivo")
    conn = get_connection()
    try:
        if cultivo:
            rows = conn.execute(
                "SELECT * FROM bloques_catalogo WHERE cultivo = ? ORDER BY bloque",
                (cultivo.upper(),),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM bloques_catalogo ORDER BY bloque").fetchall()
        return jsonify([dict(r) for r in rows])
    finally:
        conn.close()


@app.route("/api/ciclos")
def api_ciclos():
    cultivo = request.args.get("cultivo")
    solo_modelos = request.args.get("solo_modelos") == "1"
    conn = get_connection()
    try:
        conds = []
        params = []
        if cultivo:
            conds.append("cultivo_ciclo = ?")
            params.append(cultivo.upper())
        if solo_modelos:
            conds.append("tipo_bloque = 'bq_modelo'")
        where_sql = f"WHERE {' AND '.join(conds)}" if conds else ""
        rows = conn.execute(
            f"SELECT * FROM ciclos_finca {where_sql} ORDER BY bloque, orden_ciclo",
            params,
        ).fetchall()
        return jsonify([dict(r) for r in rows])
    finally:
        conn.close()


@app.route("/api/comparativo")
def api_comparativo():
    """
    Compara semana a semana del ciclo (Sem 01 vs Sem 01, Sem 02 vs Sem 02...)
    un ciclo evaluado de la finca (id_ciclo_bloque) contra un ciclo modelo meta (id_ciclo_modelo, ej. 103_2026_C1).
    """
    id_blq = request.args.get("id_ciclo_bloque", "101_2026_C1")
    id_mod = request.args.get("id_ciclo_modelo", "103_2026_C1")
    conn = get_connection()
    try:
        def serie_ciclo(id_ciclo: str) -> dict[int, dict]:
            rows = conn.execute(
                """
                SELECT
                    cs.num_semana_ciclo,
                    cs.semana_ciclo_txt,
                    cs.semana,
                    cs.etapa_semana,
                    cs.tallos_semana,
                    ROUND(COALESCE(SUM(rd.precipitacion_mm), 0), 2) AS precipitacion_mm,
                    ROUND(COALESCE(SUM(rd.riego_caminos_mm), 0), 2) AS riego_caminos_mm,
                    ROUND(COALESCE(SUM(rd.riego_goteo_mm), 0), 2) AS riego_goteo_mm,
                    ROUND(COALESCE(SUM(rd.aporte_total_mm), 0), 2) AS aporte_total_mm,
                    ROUND(COALESCE(SUM(rd.evaporacion_mm), 0), 2) AS evaporacion_mm
                FROM ciclos_semanal cs
                LEFT JOIN riegos_diarios rd
                    ON rd.bloque = cs.bloque AND rd.semana = cs.semana
                WHERE cs.id_ciclo = ?
                GROUP BY cs.num_semana_ciclo, cs.semana_ciclo_txt, cs.semana, cs.etapa_semana, cs.tallos_semana
                ORDER BY cs.num_semana_ciclo
                """,
                (id_ciclo,),
            ).fetchall()
            return {int(r["num_semana_ciclo"]): dict(r) for r in rows}

        s_blq = serie_ciclo(id_blq)
        s_mod = serie_ciclo(id_mod)
        todas_sem = sorted(set(s_blq.keys()) | set(s_mod.keys()))

        comparativo = []
        for n in todas_sem:
            b = s_blq.get(n)
            m = s_mod.get(n)
            comparativo.append({
                "num_semana_ciclo": n,
                "semana_ciclo": f"Sem {n:02d}",
                "semana_real_bloque": b["semana"] if b else None,
                "precipitacion_mm": b["precipitacion_mm"] if b else None,
                "riego_caminos_mm": b["riego_caminos_mm"] if b else None,
                "riego_goteo_mm": b["riego_goteo_mm"] if b else None,
                "aporte_bloque_mm": b["aporte_total_mm"] if b else None,
                "meta_modelo_mm": m["aporte_total_mm"] if m else None,
            })

        return jsonify({
            "id_ciclo_bloque": id_blq,
            "id_ciclo_modelo": id_mod,
            "semanas": comparativo,
        })
    finally:
        conn.close()


@app.route("/api/riegos", methods=["GET", "POST"])
def api_riegos():
    """
    GET:  Consulta riegos diarios filtrados por semana, bloque o zona.
    POST: Endpoint listo para recibir el formulario de operarios en campo y calcular los mm automáticamente.
    """
    if request.method == "POST":
        data = request.get_json(force=True)
        guardado = guardar_riego_operario(
            semana=int(data["semana"]),
            bloque=str(data["bloque"]),
            dia=str(data["dia"]),
            veces_caminos=float(data.get("veces_caminos", 0)),
            min_goteo=float(data.get("min_goteo", 0)),
            precipitacion_mm=data.get("precipitacion_mm"),
            evaporacion_mm=data.get("evaporacion_mm"),
        )
        return jsonify({"ok": True, "registro": guardado}), 201

    semana = request.args.get("semana", type=int)
    bloque = request.args.get("bloque")
    zona = request.args.get("zona")
    limit = min(request.args.get("limit", 100, type=int), 1000)

    conn = get_connection()
    try:
        conds, params = [], []
        if semana:
            conds.append("semana = ?")
            params.append(semana)
        if bloque:
            conds.append("bloque = ?")
            params.append(bloque.strip())
        if zona:
            conds.append("zona = ?")
            params.append(zona.strip().upper())
        where_sql = f"WHERE {' AND '.join(conds)}" if conds else ""
        rows = conn.execute(
            f"SELECT * FROM riegos_diarios {where_sql} ORDER BY semana DESC, bloque ASC, orden_dia ASC LIMIT ?",
            [*params, limit],
        ).fetchall()
        return jsonify([dict(r) for r in rows])
    finally:
        conn.close()


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    debug = os.getenv("FLASK_DEBUG", "1") == "1"
    app.run(host="0.0.0.0", port=port, debug=debug)
