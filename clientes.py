"""Clientes de Wispro en la base: carga (sincronización) y consulta. Una venta solo se carga a un cliente de acá."""
from datetime import datetime
import servicio as s


def sincronizar(con, filas, usuario="sincronizacion"):
    """filas: lista de dicts {id, nombre, cuit, email, zona} que HOY vienen de Wispro.
    Inserta o actualiza cada uno y deja inactivos los que ya no vienen (no se borran: las ventas los referencian)."""
    ids = []
    for f in filas:
        if not str(f.get("id") or "").strip() or not str(f.get("nombre") or "").strip():
            raise s.ErrorRegla(f"Cliente sin id o sin nombre: {f!r}")
        ids.append(str(f["id"]))
    if len(set(ids)) != len(ids):
        raise s.ErrorRegla("Hay clientes repetidos en lo que vino de Wispro; no se carga nada.")
    ahora = datetime.now()
    previos = {r["id"]: r["activo"] for r in con.filas("SELECT id, activo FROM clientes")}
    with con.transaccion():
        for f in filas:
            con.execute("""INSERT INTO clientes (id, nombre, cuit, email, zona, wispro_id, activo, sincronizado_el)
                           VALUES (?,?,?,?,?,?,TRUE,?)
                           ON CONFLICT (id) DO UPDATE SET nombre = excluded.nombre, cuit = excluded.cuit,
                           wispro_id = excluded.wispro_id,
                           email = excluded.email, zona = excluded.zona, activo = TRUE,
                           sincronizado_el = excluded.sincronizado_el""",
                        [str(f["id"]), str(f["nombre"]).strip(), f.get("cuit") or None, f.get("email") or None,
                         f.get("zona") or None,
                         f.get("wispro_id") or None, ahora])
        bajas = [i for i, act in previos.items() if act and i not in set(ids)]
        for i in bajas:
            con.execute("UPDATE clientes SET activo = FALSE, sincronizado_el = ? WHERE id = ?", [ahora, i])
        nuevos = sum(1 for i in ids if i not in previos)
        s._auditar(con, usuario, "sincronizar_clientes", "clientes", "-",
                   f"{len(ids)} vigentes, {nuevos} nuevos, {len(bajas)} dados de baja")
    return {"vigentes": len(ids), "nuevos": nuevos, "bajas": len(bajas)}


def activos(con):
    return con.filas("SELECT id, nombre, zona FROM clientes WHERE activo ORDER BY nombre")


def ultima_sincronizacion(con):
    r = con.filas("SELECT MAX(sincronizado_el) AS t FROM clientes")
    return r[0]["t"] if r else None
