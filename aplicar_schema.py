"""Aplica schema.sql en la base Postgres (DATABASE_URL). Es idempotente: se puede correr más de una vez.
Uso: python3 aplicar_schema.py"""
import os
import db

AQUI = os.path.dirname(os.path.abspath(__file__))


def aplicar(con):
    with con.transaccion():          # en Postgres el DDL es transaccional: o se aplica todo o nada
        con.execute(open(os.path.join(AQUI, "schema.sql"), encoding="utf-8").read())
        if con.kind == "pg":   # bases creadas antes de la tabla de clientes
            con.execute("ALTER TABLE ventas ADD COLUMN IF NOT EXISTS cliente_id TEXT REFERENCES clientes(id)")
            con.execute("ALTER TABLE clientes ADD COLUMN IF NOT EXISTS wispro_id TEXT")


if __name__ == "__main__":
    con = db.conectar()
    if con.kind != "pg":
        raise SystemExit("No hay DATABASE_URL: esto es solo para Postgres (en local la base se arma sola).")
    aplicar(con)
    tablas = [t["table_name"] for t in con.filas(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' ORDER BY 1")]
    print("Esquema aplicado. Tablas y vistas:", ", ".join(tablas))
