"""Pruebas de las reglas, sobre una base temporal. Uso: python3 tests.py"""
import os, tempfile
from datetime import date, timedelta
from decimal import Decimal as D

import db
import servicio as s

ruta = os.path.join(tempfile.mkdtemp(), "t.duckdb")
con = db.conectar(ruta_dev=ruta)
U = "test@ejemplo.local"
hoy = date.today()
fallas = []


def chequear(nombre, cond, extra=""):
    print(("OK   " if cond else "FALLA"), nombre, extra if not cond else "")
    if not cond:
        fallas.append(nombre)


def debe_fallar(nombre, f, *a, **k):
    try:
        f(*a, **k)
        chequear(nombre, False, "no levantó ErrorRegla")
    except s.ErrorRegla:
        chequear(nombre, True)


def una(sql, p=()):
    return con.filas(sql, p)[0]


# 1. compra directa a una venta, margen exacto
c1 = s.crear_compra(con, U, hoy, "Proveedor A", "A-0001-1", "100000.00", "21000.00", es_prueba=True)
v1 = s.crear_venta(con, U, hoy, "Cliente Uno", "130000.50", es_prueba=True)
chequear("código de venta de prueba", v1.startswith("VP"), v1)
s.asignar_a_venta(con, U, c1, v1, "100000.00")
m = una("SELECT * FROM v_margen_venta WHERE id = ?", [v1])
chequear("margen exacto", m["margen"] == D("30000.50"), m["margen"])
chequear("estado con_costo", m["estado_consolidacion"] == "con_costo")
chequear("compra consolidada al asignar el 100%", una("SELECT estado FROM v_compras_estado WHERE id=?", [c1])["estado"] == "consolidada")

# 2. no se asigna de más ni se duplica
debe_fallar("exceso de asignación", s.asignar_a_venta, con, U, c1, v1, "0.01")
debe_fallar("factura duplicada", s.crear_compra, con, U, hoy, "Proveedor A", "A-0001-1", "1", "0", es_prueba=True)
debe_fallar("compra sin comprobante", s.crear_compra, con, U, hoy, "X", "", "1", "0", es_prueba=True)

# 3. fecha de corte
debe_fallar("antes del corte en modo real", s.crear_venta, con, U, date(2026, 12, 10), "C", "100")
debe_fallar("mezcla prueba/real", s.asignar_a_venta, con, U, c1, s.crear_venta(con, U, date(2027, 1, 5), "Real", "100"), "1")

# 4. stock por factura abierta, más vieja primero, costo de la factura
cA = s.crear_compra(con, U, hoy - timedelta(days=10), "Proveedor B", "B-1", "10000", "2100", es_prueba=True)
cB = s.crear_compra(con, U, hoy - timedelta(days=2), "Proveedor B", "B-2", "6000", "1260", es_prueba=True)
s.ingresar_a_stock(con, U, cA, [("Mouse  Logitech M170", "10", "1000")])
s.ingresar_a_stock(con, U, cB, [("mouse logitech m170", "5", "1200")])
chequear("productos normalizados (uno solo)", una("SELECT COUNT(*) n FROM productos")["n"] == 1)
chequear("compra de stock abierta", una("SELECT estado FROM v_compras_estado WHERE id=?", [cA])["estado"] == "stock_abierto")
v2 = s.crear_venta(con, U, hoy, "Cliente Dos", "20000", es_prueba=True)
partes = s.salida_stock(con, U, v2, "Mouse Logitech M170", "12")
m2 = una("SELECT * FROM v_margen_venta WHERE id = ?", [v2])
chequear("FIFO: 10 a 1000 + 2 a 1200 = 12400", m2["costo_stock"] == D("12400.00"), m2["costo_stock"])
chequear("margen de la venta con stock", m2["margen"] == D("7600.00"), m2["margen"])
chequear("factura vieja cerrada en cero", una("SELECT estado FROM v_compras_estado WHERE id=?", [cA])["estado"] == "consolidada")
chequear("factura nueva sigue abierta con saldo 3", una("SELECT estado FROM v_compras_estado WHERE id=?", [cB])["estado"] == "stock_abierto"
         and una("SELECT SUM(saldo) q FROM v_stock_saldo WHERE compra_id=?", [cB])["q"] == D("3.000"))
debe_fallar("vender más stock del que hay", s.salida_stock, con, U, v2, "mouse logitech m170", "4")
chequear("falla sin dejar restos", una("SELECT SUM(saldo) q FROM v_stock_saldo")["q"] == D("3.000"))

# 5. atomicidad: stock por más de lo que queda no deja asignación a medias
cC = s.crear_compra(con, U, hoy, "Proveedor C", "C-1", "5000", "0", es_prueba=True)
debe_fallar("stock mayor al neto de la compra", s.ingresar_a_stock, con, U, cC, [("teclado", "3", "2000")])
chequear("sin asignaciones a medias", una("SELECT COUNT(*) n FROM asignaciones WHERE compra_id=?", [cC])["n"] == 0)

# 6. consolidar: acto explícito
v3 = s.crear_venta(con, U, hoy, "Cliente Tres", "500", es_prueba=True)
debe_fallar("consolidar sin costo", s.consolidar_venta, con, U, v3)
s.consolidar_venta(con, U, v1)
chequear("venta consolidada", una("SELECT estado_consolidacion e FROM v_margen_venta WHERE id=?", [v1])["e"] == "consolidada")
debe_fallar("consolidar dos veces", s.consolidar_venta, con, U, v1)
debe_fallar("asignar a venta consolidada", s.asignar_a_venta, con, U, cC, v1, "1")

# 7. regla de los 15 días
va = s.crear_venta(con, U, hoy - timedelta(days=5), "Reciente", "100", es_prueba=True)
vb = s.crear_venta(con, U, hoy - timedelta(days=20), "Vieja", "100", es_prueba=True)
est = {r["id"]: r["estado_consolidacion"] for r in con.filas("SELECT id, estado_consolidacion FROM v_margen_venta")}
chequear("venta de 5 días: pendiente de compra", est[va] == "pendiente_de_compra")
chequear("venta de 20 días: sin compra", est[vb] == "sin_compra")
al = {(r["alerta"], r["registro"]) for r in con.filas("SELECT alerta, registro FROM v_alertas")}
chequear("alerta venta_sin_compra solo la vieja", ("venta_sin_compra", vb) in al and ("venta_sin_compra", va) not in al)
chequear("alerta compra_sin_destino", ("compra_sin_destino", cC) in al)

# 8. auditoría
chequear("todo queda en auditoría", una("SELECT COUNT(*) n FROM auditoria WHERE usuario=?", [U])["n"] >= 12)

# 9. login propio
import auth
from datetime import datetime, timedelta
temp = auth.crear_usuario(con, "Ana@Ejemplo.com ", "admin:test")
chequear("la contraseña no se guarda en claro", temp not in una("SELECT password_hash h FROM usuarios")["h"])
chequear("login correcto devuelve el email en minúsculas", auth.login(con, "ana@ejemplo.com", temp) == "ana@ejemplo.com")


def debe_fallar_auth(nombre, f, *a, **k):
    try:
        f(*a, **k)
        chequear(nombre, False, "no levantó ErrorAuth")
    except auth.ErrorAuth as e:
        chequear(nombre, True)
        return str(e)


m1 = debe_fallar_auth("contraseña incorrecta", auth.login, con, "ana@ejemplo.com", "mal")
m2 = debe_fallar_auth("usuario inexistente", auth.login, con, "nadie@x.com", "mal")
chequear("mismo mensaje para ambos casos (no revela quién existe)", m1 == m2, (m1, m2))
for _ in range(4):   # con el de arriba suman 5 fallos
    debe_fallar_auth("fallo previo al bloqueo", auth.login, con, "ana@ejemplo.com", "mal")
msg = debe_fallar_auth("bloqueo tras 5 fallos (aun con la clave correcta)", auth.login, con, "ana@ejemplo.com", temp)
chequear("mensaje de bloqueo", msg and "Esperá" in msg, msg)
chequear("pasados 15 minutos vuelve a andar",
         auth.login(con, "ana@ejemplo.com", temp, ahora=datetime.now() + timedelta(minutes=16)) == "ana@ejemplo.com")
nueva = auth.resetear(con, "ana@ejemplo.com", "admin:test")
chequear("reset desbloquea y cambia la clave", auth.login(con, "ana@ejemplo.com", nueva) and True)
debe_fallar_auth("la clave vieja ya no sirve", auth.login, con, "ana@ejemplo.com", temp)
debe_fallar_auth("cambio con clave actual incorrecta", auth.cambiar_password, con, "ana@ejemplo.com", "x", "una-clave-larga-123")
debe_fallar_auth("clave nueva muy corta", auth.cambiar_password, con, "ana@ejemplo.com", nueva, "corta")
auth.cambiar_password(con, "ana@ejemplo.com", nueva, "una-clave-larga-123")
chequear("login con la clave cambiada", auth.login(con, "ana@ejemplo.com", "una-clave-larga-123") == "ana@ejemplo.com")
auth.desactivar(con, "ana@ejemplo.com", "admin:test")
debe_fallar_auth("usuario desactivado no entra", auth.login, con, "ana@ejemplo.com", "una-clave-larga-123")
chequear("login y altas quedan en auditoría",
         una("SELECT COUNT(*) n FROM auditoria WHERE accion IN ('login_ok','login_fallido','usuario_alta','usuario_baja')")["n"] >= 8)

print("\nFALLARON:" if fallas else "\nTodo OK", fallas or "")
raise SystemExit(1 if fallas else 0)
