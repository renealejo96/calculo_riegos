"""
Script auxiliar para sincronizar tablas, relaciones y medidas DAX de Ciclos Productivos
directamente contra la instancia abierta de Power BI Desktop (riegos mm.pbix).
Nota: Como las tablas CICLOS_MODELO y CICLOS_SEMANAL ya quedaron inyectadas como consultas M
apuntando a 'base_m3_agua_por_blq.xlsx', en el día a día basta con:
  1. Ejecutar: python base.py
  2. Dar clic en 'Actualizar' (Refresh) en Power BI Desktop.
"""
import os
import glob
import subprocess

EXCEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "base_m3_agua_por_blq.xlsx")


def encontrar_puerto_powerbi() -> str:
    for base_dir in [
        os.path.expandvars(r"%USERPROFILE%\Microsoft\Power BI Desktop Store App\AnalysisServicesWorkspaces"),
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Power BI Desktop\AnalysisServicesWorkspaces"),
    ]:
        if os.path.exists(base_dir):
            for root, _, files in os.walk(base_dir):
                if "msmdsrv.port.txt" in files:
                    with open(os.path.join(root, "msmdsrv.port.txt"), "rb") as f:
                        raw = f.read()
                    txt = raw.decode("utf-16-le", errors="ignore").strip() or raw.decode("utf-8", errors="ignore").strip()
                    if txt.isdigit():
                        return txt
    raise RuntimeError("No se encontró ninguna instancia abierta de Power BI Desktop.")


if __name__ == "__main__":
    puerto = encontrar_puerto_powerbi()
    print(f"Instancia abierta de Power BI Desktop detectada en localhost:{puerto}")
