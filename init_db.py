"""
Script CLI para inicializar, sincronizar o reconstruir la base de datos SQLite (data/riegos.db)
a partir de los archivos Parquet históricos empaquetados en data/historico/.
Uso en Linux / VPS:
    python init_db.py           # Inicializa solo si no existe
    python init_db.py --sync    # Actualiza histórico desde Parquet SIN borrar lo llenado en la app web
    python init_db.py --reset   # Reconstruye desde cero con el histórico limpio
"""
import sys
import time
from core.db import inicializar_db_desde_historico, DB_PATH

if __name__ == "__main__":
    reset = "--reset" in sys.argv
    sync = "--sync" in sys.argv
    t0 = time.perf_counter()
    res = inicializar_db_desde_historico(reset=reset, sync=sync)
    dt = time.perf_counter() - t0
    print(f"Base SQLite lista en {dt:.2f} s -> {DB_PATH}")
    print("Resumen de tablas:", res)
