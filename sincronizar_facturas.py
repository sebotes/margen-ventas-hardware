"""Trae de Wispro (solo lectura, GET) las facturas de los clientes ya sincronizados y las carga en la base.
Uso:  python3 sincronizar_facturas.py            -> muestra qué entraría y NO escribe
      python3 sincronizar_facturas.py --aplicar  -> escribe en la base (DATABASE_URL del .env)
Corré antes sincronizar_clientes.py: una factura solo entra si su cliente ya está cargado.
La API ignora filtros de fecha y orden: se bajan todas las páginas y se filtra acá. Si una página falla, no se carga nada."""
import sys
from datetime import date
import requests
import db
import facturas
import sincronizar_clientes as sc

DESDE = date(2026, 11, 1)     # las anteriores no se usan: el control arranca con las pruebas de diciembre


def traer_facturas(token):
    todas, pagina = [], 1
    while True:
        r = requests.get(f"{sc.BASE}/invoicing/invoices", headers={"Authorization": token},
                         params={"per_page": 100, "page": pagina}, timeout=60)
        d = r.json() if r.status_code == 200 else {}
        if r.status_code != 200 or d.get("status", 200) != 200 or "data" not in d:
            sys.exit(f"Wispro falló en la página {pagina} (HTTP {r.status_code}): no se carga nada.")
        todas += d["data"]
        if pagina >= d["meta"]["pagination"]["total_pages"]:
            return todas
        pagina += 1


def main(aplicar):
    con = db.conectar()
    por_uuid = {r["wispro_id"]: r["id"] for r in con.filas("SELECT id, wispro_id FROM clientes WHERE activo")}
    if not por_uuid:
        sys.exit("No hay clientes con UUID de Wispro: corré antes sincronizar_clientes.py --aplicar.")
    todas = traer_facturas(sc._token())
    filas, ignoradas_estado, otros_clientes = [], 0, 0
    for f in todas:
        emitida = date.fromisoformat(f["issued_at"][:10])
        if emitida < DESDE:
            continue
        if f["client_id"] not in por_uuid:
            otros_clientes += 1
            continue
        if f.get("state") == "void":
            ignoradas_estado += 1
            continue
        filas.append({"id": f["id"], "numero": f"{f.get('invoicing_firm_sale_point') or ''}-{f['invoice_number']}",
                      "tipo": f.get("kind_invoice"), "emitida": emitida, "cliente_id": por_uuid[f["client_id"]],
                      "neto": f["net_amount"], "estado": f.get("state"),
                      "descripciones": [i.get("description") for i in f.get("items", [])]})
    rec = sum(1 for f in filas if facturas.es_recurrente(f["descripciones"]))
    print(f"Wispro: {len(todas)} facturas en total. Desde {DESDE:%d/%m/%Y} de nuestros clientes: {len(filas)} "
          f"({rec} recurrentes, {len(filas) - rec} a revisar). Anuladas ignoradas: {ignoradas_estado}.")
    for f in [x for x in filas if not facturas.es_recurrente(x["descripciones"])][:8]:
        print("  ", f["emitida"], f["numero"], f["tipo"], str(f["neto"])[:12], "|", " | ".join(f["descripciones"])[:70])
    if not aplicar:
        print("Vista previa: no se escribió nada. Agregá --aplicar para cargar.")
        return
    print("Resultado:", facturas.sincronizar(con, filas))


if __name__ == "__main__":
    main("--aplicar" in sys.argv)
