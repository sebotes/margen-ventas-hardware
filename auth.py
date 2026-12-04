"""Login propio (email + contraseña). Sin dependencias externas: PBKDF2-SHA256 de la librería estándar
(scrypt no se usa porque no está en todos los Python, p. ej. el de macOS).
Los usuarios se administran con usuarios.py; la app solo verifica y deja registro en `auditoria`."""
import hashlib
import hmac
import os
import secrets
import uuid
from datetime import datetime, timedelta

ITERACIONES = 600_000   # recomendación OWASP para PBKDF2-HMAC-SHA256
MAX_INTENTOS = 5
VENTANA = timedelta(minutes=15)
MIN_PASSWORD = 10


class ErrorAuth(ValueError):
    pass


def _email(e):
    return (e or "").strip().lower()


def hashear(password, iteraciones=ITERACIONES):
    salt = os.urandom(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iteraciones, dklen=32)
    return f"pbkdf2_sha256${iteraciones}${salt.hex()}${h.hex()}"


def _coincide(password, guardado):
    try:
        alg, it, salt, h = guardado.split("$")
        if alg != "pbkdf2_sha256":
            return False
        calc = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(it), dklen=32)
        return hmac.compare_digest(calc.hex(), h)
    except Exception:
        return False


def _auditar(con, usuario, accion, detalle=""):
    con.execute("INSERT INTO auditoria (id, usuario, accion, tabla, registro_id, detalle) VALUES (?,?,?,?,?,?)",
                [f"aud-{uuid.uuid4().hex[:10]}", usuario, accion, "usuarios", usuario, detalle])


def login(con, email, password, ahora=None):
    """Devuelve el email si las credenciales son válidas; si no, ErrorAuth con un mensaje que no distingue
    entre 'no existe' y 'contraseña incorrecta'. Bloquea tras 5 fallos en 15 minutos."""
    email, ahora = _email(email), ahora or datetime.now()
    fallos = con.filas("SELECT COUNT(*) AS n FROM intentos_login WHERE email = ? AND NOT ok AND ts > ?",
                       [email, ahora - VENTANA])[0]["n"]
    if fallos >= MAX_INTENTOS:
        raise ErrorAuth("Demasiados intentos fallidos. Esperá 15 minutos.")
    u = con.filas("SELECT password_hash, activo FROM usuarios WHERE email = ?", [email])
    guardado = u[0]["password_hash"] if u else hashear("relleno-para-igualar-tiempos")
    ok = _coincide(password or "", guardado) and bool(u) and bool(u[0]["activo"])
    with con.transaccion():
        con.execute("INSERT INTO intentos_login (id, email, ts, ok) VALUES (?,?,?,?)",
                    [f"int-{uuid.uuid4().hex[:10]}", email, ahora, ok])
        _auditar(con, email or "(vacío)", "login_ok" if ok else "login_fallido")
    if not ok:
        raise ErrorAuth("Email o contraseña incorrectos.")
    return email


def crear_usuario(con, email, creado_por):
    """Crea el usuario con una contraseña temporal (se muestra una sola vez) y la devuelve."""
    email = _email(email)
    if "@" not in email:
        raise ErrorAuth("Email inválido.")
    if con.filas("SELECT 1 FROM usuarios WHERE email = ?", [email]):
        raise ErrorAuth(f"{email} ya existe (usá reset para darle otra contraseña).")
    temporal = secrets.token_urlsafe(9)
    with con.transaccion():
        con.execute("INSERT INTO usuarios (email, password_hash, creado_por) VALUES (?,?,?)",
                    [email, hashear(temporal), creado_por])
        _auditar(con, creado_por, "usuario_alta", email)
    return temporal


def resetear(con, email, hecho_por):
    email = _email(email)
    if not con.filas("SELECT 1 FROM usuarios WHERE email = ?", [email]):
        raise ErrorAuth(f"No existe {email}.")
    temporal = secrets.token_urlsafe(9)
    with con.transaccion():
        con.execute("UPDATE usuarios SET password_hash = ?, activo = TRUE WHERE email = ?", [hashear(temporal), email])
        con.execute("DELETE FROM intentos_login WHERE email = ?", [email])
        _auditar(con, hecho_por, "usuario_reset", email)
    return temporal


def desactivar(con, email, hecho_por):
    email = _email(email)
    if not con.filas("SELECT 1 FROM usuarios WHERE email = ?", [email]):
        raise ErrorAuth(f"No existe {email}.")
    with con.transaccion():
        con.execute("UPDATE usuarios SET activo = FALSE WHERE email = ?", [email])
        _auditar(con, hecho_por, "usuario_baja", email)


def cambiar_password(con, email, actual, nueva):
    email = _email(email)
    if len(nueva or "") < MIN_PASSWORD:
        raise ErrorAuth(f"La contraseña nueva necesita al menos {MIN_PASSWORD} caracteres.")
    u = con.filas("SELECT password_hash FROM usuarios WHERE email = ? AND activo", [email])
    if not u or not _coincide(actual or "", u[0]["password_hash"]):
        raise ErrorAuth("La contraseña actual no coincide.")
    with con.transaccion():
        con.execute("UPDATE usuarios SET password_hash = ? WHERE email = ?", [hashear(nueva), email])
        _auditar(con, email, "usuario_cambio_password")
