"""Conexión: Postgres si hay DATABASE_URL; si no, DuckDB local de desarrollo.
En Postgres la conexión se renueva sola si la base la cortó por inactividad (Neon suspende el cómputo)."""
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


def _errores_conexion():
    import psycopg
    return (psycopg.OperationalError, psycopg.InterfaceError)


class Conn:
    def __init__(self, raw, kind, url=None):
        self.raw, self.kind, self.url, self._en_tx = raw, kind, url, False

    def _reconectar(self):
        import psycopg
        try:
            self.raw.close()
        except Exception:
            pass
        self.raw = psycopg.connect(self.url)

    def _asegurar(self):
        """Postgres: comprueba que la conexión siga viva; si no, abre otra."""
        try:
            self.raw.execute("SELECT 1")
            self.raw.rollback()
        except _errores_conexion():
            self._reconectar()

    def execute(self, sql, params=()):
        if self.kind == "pg":
            sql = sql.replace("?", "%s")
            for intento in (1, 2):
                try:
                    cur = self.raw.cursor()
                    cur.execute(sql, params or None)
                    return cur
                except _errores_conexion():
                    # Dentro de una transacción no se reintenta: se perdería lo ya ejecutado.
                    if self._en_tx or intento == 2:
                        raise
                    self._reconectar()
        return self.raw.execute(sql, list(params))

    def filas(self, sql, params=()):
        cur = self.execute(sql, params)
        cols = [d[0] for d in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        if self.kind == "pg" and not self._en_tx:
            self.raw.commit()        # termina la lectura: no dejar una transacción abierta e inactiva
        return rows

    def df(self, sql, params=()):
        return pd.DataFrame(self.filas(sql, params))

    @contextlib.contextmanager
    def transaccion(self):
        if self.kind == "duck":
            self.raw.execute("BEGIN")
        else:
            self._asegurar()
            self._en_tx = True
        try:
            yield
            self.raw.execute("COMMIT") if self.kind == "duck" else self.raw.commit()
        except BaseException:
            self.raw.execute("ROLLBACK") if self.kind == "duck" else self.raw.rollback()
            raise
        finally:
            self._en_tx = False


def conectar(url=None, ruta_dev=None):
    url = url or os.environ.get("DATABASE_URL")
    if url:
        import psycopg
        return Conn(psycopg.connect(url), "pg", url)
    import duckdb
    con = Conn(duckdb.connect(ruta_dev or os.environ.get("DEV_DB") or os.path.join(AQUI, "dev.duckdb")), "duck")
    con.execute(open(os.path.join(AQUI, "schema.sql")).read())
    return con
