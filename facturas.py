"""Facturas de venta de Wispro en la base: carga (sincronización), consulta y descarte."""
import re
from datetime import datetime
import servicio as s

# Plan de mantenimiento, abono, hosting o plan de Internet: se repiten todos los meses, no son ventas de hardware.
RECURRENTE = re.compile(r"^\s*(plan\b|abono\b)", re.IGNORECASE)


def es_recurrente(descripciones):
    return bool(descripciones) and all(RECURRENTE.match(d or "") for d in descripciones)


def sincronizar(con, filas, usuario="sincronizacion"):
    """filas: dicts {id, numero, tipo, emitida (date), cliente_id, neto, estado, descripciones[]}.
    Inserta o actualiza; nunca pisa lo que ya se decidió (descartada, venta_id)."""
    ids = [str(f["id"]) for f in filas]
    if len(set(ids)) != len(ids):
        raise s.ErrorRegla("Hay facturas repetidas en lo que vino de Wispro; no se carga nada.")
    previos = {r["id"] for r in con.filas("SELECT id FROM facturas_wispro")}
    ahora = datetime.now()
    with con.transaccion():
        for f in filas:
            det = " | ".join(d for d in f["descripciones"] if d)
            con.execute("""INSERT INTO facturas_wispro (id, numero, tipo, emitida, cliente_id, neto, estado, detalle,
                           recurrente, sincronizado_el) VALUES (?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT (id) DO UPDATE SET numero = excluded.numero, tipo = excluded.tipo,
                           emitida = excluded.emitida, cliente_id = excluded.cliente_id, neto = excluded.neto,
                           estado = excluded.estado, detalle = excluded.detalle, recurrente = excluded.recurrente,
                           sincronizado_el = excluded.sincronizado_el""",
                        [str(f["id"]), f["numero"], f.get("tipo"), f["emitida"], f["cliente_id"],
                         s.dinero(f["neto"]), f.get("estado"), det or None, es_recurrente(f["descripciones"]), ahora])
        nuevos = sum(1 for i in ids if i not in previos)
        s._auditar(con, usuario, "sincronizar_facturas", "facturas_wispro", "-", f"{len(ids)} facturas, {nuevos} nuevas")
    return {"facturas": len(ids), "nuevas": nuevos}


def pendientes(con):
    """Facturas que no son recurrentes, no están descartadas y todavía no se consolidaron."""
    return con.filas("""SELECT f.id, f.numero, f.tipo, f.emitida, c.nombre AS cliente, f.neto, f.estado, f.detalle
                        FROM facturas_wispro f JOIN clientes c ON c.id = f.cliente_id
                        WHERE NOT f.recurrente AND f.descartada_el IS NULL AND f.venta_id IS NULL
                        ORDER BY f.emitida, f.numero""")


def descartar(con, usuario, factura_id):
    """'Sin hardware': la factura sale de la lista de pendientes. Queda registrado quién y cuándo."""
    with con.transaccion():
        f = con.filas("SELECT venta_id, descartada_el FROM facturas_wispro WHERE id = ?", [factura_id])
        if not f:
            raise s.ErrorRegla("No existe esa factura.")
        if f[0]["venta_id"]:
            raise s.ErrorRegla("Esa factura ya está consolidada.")
        con.execute("UPDATE facturas_wispro SET descartada_por = ?, descartada_el = ? WHERE id = ?",
                    [usuario, datetime.now(), factura_id])
        s._auditar(con, usuario, "descartar_factura", "facturas_wispro", factura_id, "sin hardware")
