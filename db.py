"""Conexión: Postgres si hay DATABASE_URL; si no, DuckDB local de desarrollo.
La rama Postgres no está probada todavía (no hay base creada)."""
import contextlib, os
import pandas as pd

AQUI = os.path.dirname(os.path.abspath(__file__))


def _cargar_env(ruta=os.path.join(AQUI, ".env")):
    """Lee KEY=valor (con o sin comillas) de .env sin pisar variables ya definidas. Nunca imprime valores."""
    if not os.path.exists(ruta):
        return
    for linea in open(ruta, encoding="utf-8"):
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        clave, valor = linea.split("=", 1)
        os.environ.setdefault(clave.strip(), valor.strip().strip('"').strip("'"))


_cargar_env()


class Conn:
    def __init__(self, raw, kind):
        self.raw, self.kind = raw, kind

    def execute(self, sql, params=()):
        if self.kind == "pg":
            sql = sql.replace("?", "%s")
            cur = self.raw.cursor()
            cur.execute(sql, params or None)
            return cur
        return self.raw.execute(sql, list(params))

    def filas(self, sql, params=()):
        cur = self.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

    def df(self, sql, params=()):
        return pd.DataFrame(self.filas(sql, params))

    @contextlib.contextmanager
    def transaccion(self):
        if self.kind == "duck":
            self.raw.execute("BEGIN")
        try:
            yield
            self.raw.execute("COMMIT") if self.kind == "duck" else self.raw.commit()
        except BaseException:
            self.raw.execute("ROLLBACK") if self.kind == "duck" else self.raw.rollback()
            raise


def conectar(url=None, ruta_dev=None):
    url = url or os.environ.get("DATABASE_URL")
    if url:
        import psycopg
        return Conn(psycopg.connect(url), "pg")
    import duckdb
    con = Conn(duckdb.connect(ruta_dev or os.environ.get("DEV_DB") or os.path.join(AQUI, "dev.duckdb")), "duck")
    con.execute(open(os.path.join(AQUI, "schema.sql")).read())
    return con
