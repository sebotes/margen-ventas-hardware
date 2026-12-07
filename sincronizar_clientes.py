"""Trae de Wispro (solo lectura, GET) los clientes de las zonas "Clientes Sequre" y "Clientes Hosting" y los carga en la base.
Uso:  python3 sincronizar_clientes.py            -> muestra qué cambiaría y NO escribe
      python3 sincronizar_clientes.py --aplicar  -> escribe en la base (DATABASE_URL del .env)
El token de Wispro se toma de WISPRO_API_TOKEN (entorno) o, si no está, del .env de wispro-mesa-trabajo. Nunca se imprime.
Si la API falla (429, timeout, 5xx) o una página no llega, no se carga nada."""
import os, sys
import requests
import db
import clientes

BASE = "https://app.wispro.co/api/v1"
ZONAS = {"Clientes Sequre", "Clientes Hosting"}
ENV_FINTECH = os.path.join(db.AQUI, "..", "..", "Wispro Fintech", "wispro-mesa-trabajo", ".env")


def _token():
    t = os.environ.get("WISPRO_API_TOKEN", "")
    if not t and os.path.exists(ENV_FINTECH):
        for l in open(ENV_FINTECH, encoding="utf-8"):
            if l.strip().startswith("WISPRO_API_TOKEN="):
                t = l.split("=", 1)[1].strip().strip('"').strip("'")
    if not t:
        sys.exit("Falta WISPRO_API_TOKEN (entorno o .env de wispro-mesa-trabajo).")
    return t


def traer_todos(token):
    todos, pagina = [], 1
    while True:
        r = requests.get(f"{BASE}/clients", headers={"Authorization": token},
                         params={"per_page": 100, "page": pagina}, timeout=30)
        if r.status_code != 200:
            sys.exit(f"Wispro respondió {r.status_code} en la página {pagina}: no se carga nada.")
        d = r.json()
        todos += d["data"]
        if pagina >= d["meta"]["pagination"]["total_pages"]:
            return todos
        pagina += 1


def main(aplicar):
    todos = traer_todos(_token())
    zonas_vistas = sorted({str(c.get("zone_name")) for c in todos})
    filas, excluidos = [], 0
    for c in todos:
        if c.get("zone_name") not in ZONAS:
            continue
        if "NO USAR" in (c.get("name") or "").upper():
            excluidos += 1
            continue
        filas.append({"id": c.get("public_id") or c.get("id"), "nombre": c.get("name"),
                      "cuit": c.get("taxpayer_identification_number"), "email": c.get("email"),
                      "zona": c.get("zone_name"), "wispro_id": c.get("id")})
    print(f"Wispro: {len(todos)} clientes en total. Zonas vistas: {zonas_vistas}")
    print(f"Entran {len(filas)} (zonas Sequre y Hosting); excluidos por 'NO USAR': {excluidos}.")
    if not filas:
        sys.exit("No quedó ningún cliente: algo no coincide con las zonas esperadas. No se carga nada.")
    if not aplicar:
        print("Vista previa: no se escribió nada. Agregá --aplicar para cargar.")
        return
    print("Resultado:", clientes.sincronizar(db.conectar(), filas))


if __name__ == "__main__":
    main("--aplicar" in sys.argv)
