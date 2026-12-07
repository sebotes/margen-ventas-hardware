"""Pruebas de las reglas, sobre una base temporal. Uso: python3 tests.py"""
import os, tempfile
from datetime import date, timedelta
from decimal import Decimal as D

# Las pruebas usan SIEMPRE una base temporal (DuckDB). Sin esto, un .env con DATABASE_URL las mandaría a la base real.
# Para probar en Postgres hay que pedirlo (TESTS_EN_POSTGRES=1) y apuntar DATABASE_URL a un esquema descartable.
if os.environ.get("TESTS_EN_POSTGRES") != "1":
    os.environ["DATABASE_URL"] = ""

import db
import servicio as s
import clientes as cl
import facturas as fa

ruta = os.path.join(tempfile.mkdtemp(), "t.duckdb")
con = db.conectar(ruta_dev=ruta)
U = "test@ejemplo.local"
hoy = date.today()
fallas = []
cl.sincronizar(con, [{"id": f"W{i}", "nombre": n, "cuit": None, "email": None, "zona": "Clientes Sequre"}
                     for i, n in enumerate(["Cliente Uno", "Cliente Dos", "Cliente Tres", "Real", "Reciente", "Vieja", "C"], 1)])
CID = {r["nombre"]: r["id"] for r in con.filas("SELECT id, nombre FROM clientes")}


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
v1 = s.crear_venta(con, U, hoy, CID["Cliente Uno"], "130000.50", es_prueba=True)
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
debe_fallar("antes del corte en modo real", s.crear_venta, con, U, date(2026, 12, 10), CID["C"], "100")
debe_fallar("mezcla prueba/real", s.asignar_a_venta, con, U, c1, s.crear_venta(con, U, date(2027, 1, 5), CID["Real"], "100"), "1")

# 4. stock por factura abierta, más vieja primero, costo de la factura
cA = s.crear_compra(con, U, hoy - timedelta(days=10), "Proveedor B", "B-1", "10000", "2100", es_prueba=True)
cB = s.crear_compra(con, U, hoy - timedelta(days=2), "Proveedor B", "B-2", "6000", "1260", es_prueba=True)
s.ingresar_a_stock(con, U, cA, [("Mouse  Logitech M170", "10", "1000")])
s.ingresar_a_stock(con, U, cB, [("mouse logitech m170", "5", "1200")])
chequear("productos normalizados (uno solo)", una("SELECT COUNT(*) n FROM productos")["n"] == 1)
chequear("el nombre del producto queda en mayúsculas", una("SELECT nombre FROM productos")["nombre"] == "MOUSE LOGITECH M170")
chequear("compra de stock abierta", una("SELECT estado FROM v_compras_estado WHERE id=?", [cA])["estado"] == "stock_abierto")
v2 = s.crear_venta(con, U, hoy, CID["Cliente Dos"], "20000", es_prueba=True)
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
v3 = s.crear_venta(con, U, hoy, CID["Cliente Tres"], "500", es_prueba=True)
debe_fallar("consolidar sin costo", s.consolidar_venta, con, U, v3)
s.consolidar_venta(con, U, v1)
chequear("venta consolidada", una("SELECT estado_consolidacion e FROM v_margen_venta WHERE id=?", [v1])["e"] == "consolidada")
debe_fallar("consolidar dos veces", s.consolidar_venta, con, U, v1)
debe_fallar("asignar a venta consolidada", s.asignar_a_venta, con, U, cC, v1, "1")

# 7. regla de los 15 días
va = s.crear_venta(con, U, hoy - timedelta(days=5), CID["Reciente"], "100", es_prueba=True)
vb = s.crear_venta(con, U, hoy - timedelta(days=20), CID["Vieja"], "100", es_prueba=True)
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

# ---- lectura de facturas (sin llamar a la API: cliente simulado) ----
import json
import extraer as ex

chequear("CUIT válido", ex.cuit_valido("20-12345678-6"))
chequear("CUIT inválido", not ex.cuit_valido("20-12345678-5"))
base = {"es_factura": True, "proveedor": "Proveedor A", "cuit_emisor": "20123456786", "cuit_receptor": "30111111118",
        "comprobante": "0001-00000123", "fecha": "2026-12-01", "neto": "1000.00", "iva": "210.00",
        "otros_importes": None, "total": "1210.00", "observaciones": None,
        "items": [{"descripcion": "Memoria DDR4 8GB", "cantidad": "2", "costo_unitario": "500.00"}]}
chequear("lectura sin observaciones", ex.validar(base) == [])
chequear("total que no cierra", any("No cierra" in a for a in ex.validar({**base, "total": "1300.00"})))
chequear("con percepciones cierra", ex.validar({**base, "otros_importes": "30.00", "total": "1240.00"}) == [])
chequear("dato ilegible se avisa", any("No se pudo leer: neto" in a for a in ex.validar({**base, "neto": None})))
chequear("CUIT emisor inválido", any("no es válido" in a for a in ex.validar({**base, "cuit_emisor": "20123456785"})))
chequear("otro CUIT receptor", any("otro CUIT" in a for a in ex.validar(base, cuit_empresa="30999999990")))
chequear("no es una factura", ex.validar({**base, "es_factura": False}) == ["La imagen no parece una factura."])
chequear("fecha futura", any("futura" in a for a in ex.validar({**base, "fecha": "2999-01-01"})))


class _R:  # respuesta simulada de la API
    def __init__(self, texto, stop="end_turn"):
        self.stop_reason = stop
        self.content = [type("B", (), {"type": "text", "text": texto})()]


class _Cli:
    def __init__(self, r):
        self.messages = type("M", (), {"create": staticmethod(lambda **k: r)})()


chequear("extrae y parsea", ex.extraer_factura(b"x", "image/png", cliente=_Cli(_R(json.dumps(base)))) == base)


def debe_fallar_ex(nombre, *a, **k):
    try:
        ex.extraer_factura(*a, **k)
        chequear(nombre, False, "no levantó ErrorExtraccion")
    except ex.ErrorExtraccion:
        chequear(nombre, True)


debe_fallar_ex("formato no admitido", b"x", "text/plain", cliente=_Cli(_R("{}")))
debe_fallar_ex("imagen demasiado pesada", b"x" * (5 * 1024 * 1024 + 1), "image/png", cliente=_Cli(_R("{}")))
debe_fallar_ex("respuesta que no es JSON", b"x", "image/png", cliente=_Cli(_R("no es json")))
debe_fallar_ex("rechazo del modelo", b"x", "image/png", cliente=_Cli(_R("", stop="refusal")))
debe_fallar_ex("respuesta cortada", b"x", "image/png", cliente=_Cli(_R("{", stop="max_tokens")))

# archivo adjunto: se guarda con la compra y desaparece con ella
cf = s.crear_compra(con, U, hoy, "Proveedor F", "F-1", "100", "21", es_prueba=True,
                    archivo=("f.pdf", "application/pdf", b"%PDF-contenido"))
chequear("el archivo queda guardado", bytes(una("SELECT contenido FROM compra_archivos WHERE compra_id = ?", [cf])["contenido"]) == b"%PDF-contenido")
chequear("la auditoría anota el archivo", una("SELECT detalle FROM auditoria WHERE registro_id = ? AND accion = 'crear_compra'", [cf])["detalle"].endswith("con archivo"))
debe_fallar("archivo de más de 10 MB", s.crear_compra, con, U, hoy, "Proveedor G", "G-1", "100", "21", es_prueba=True,
            archivo=("g.pdf", "application/pdf", b"x" * (10 * 1024 * 1024 + 1)))
chequear("compra rechazada no deja archivo huérfano",
         una("SELECT COUNT(*) n FROM compra_archivos WHERE compra_id NOT IN (SELECT id FROM compras)")["n"] == 0)

# ---- ítems de la factura: la compra entra a stock en el mismo paso ----
chequear("ítems que suman el neto: sin avisos", ex.validar(base) == [])
chequear("sin ítems se avisa", any("No se leyeron ítems" in a for a in ex.validar({**base, "items": []})))
chequear("ítems que no suman el neto se avisan",
         any("suman" in a for a in ex.validar({**base, "items": [{"descripcion": "x", "cantidad": "1", "costo_unitario": "900"}]})))
chequear("ítem con cantidad inválida", any("Revisá el ítem" in a for a in
         ex.validar({**base, "items": [{"descripcion": "x", "cantidad": "0", "costo_unitario": "1000"}]})))

ci = s.crear_compra(con, U, hoy, "Proveedor H", "H-1", "1000", "210", es_prueba=True,
                    items=[("Memoria DDR4 8GB", 2, "500.00")])
chequear("la compra con ítems queda consolidada o con stock", una("SELECT estado FROM v_compras_estado WHERE id = ?", [ci])["estado"] in ("stock_abierto", "consolidada"))
chequear("los ítems se ven en stock", una("SELECT saldo FROM v_stock_saldo WHERE compra_id = ?", [ci])["saldo"] == D("2"))
chequear("el costo unitario queda por ítem", una("SELECT costo_unitario FROM v_stock_saldo WHERE compra_id = ?", [ci])["costo_unitario"] == D("500"))

antes = una("SELECT COUNT(*) n FROM compras")["n"]
debe_fallar("ítems que superan el neto no guardan nada", s.crear_compra, con, U, hoy, "Proveedor I", "I-1", "1000", "210",
            es_prueba=True, items=[("Memoria", 1, "5000")])
chequear("sin restos tras el fallo", una("SELECT COUNT(*) n FROM compras")["n"] == antes)
debe_fallar("ítem inválido no guarda nada", s.crear_compra, con, U, hoy, "Proveedor J", "J-1", "1000", "210",
            es_prueba=True, items=[("Memoria", 0, "100")])
chequear("sin restos tras ítem inválido", una("SELECT COUNT(*) n FROM compras")["n"] == antes)

# redondeo: 3 unidades de 85156.17 = 255468.51 contra un neto de 255468.50 no debe rechazarse ni dejar la compra excedida
cr = s.crear_compra(con, U, hoy, "Proveedor K", "K-1", "255468.50", "53648.39", es_prueba=True,
                    items=[("Memoria DDR4 8GB", 3, "85156.17")])
fila = una("SELECT estado, sin_asignar FROM v_compras_estado WHERE id = ?", [cr])
chequear("redondeo de centavos no deja la compra excedida", fila["estado"] != "excedida" and fila["sin_asignar"] >= 0, str(fila))
chequear("el stock conserva las 3 unidades", una("SELECT saldo FROM v_stock_saldo WHERE compra_id = ?", [cr])["saldo"] == D("3"))

# compra con diferencia (flete): lo no asignado queda a la vista
cf2 = s.crear_compra(con, U, hoy, "Proveedor L", "L-1", "1100", "231", es_prueba=True, items=[("Mouse", 1, "1000")])
chequear("la diferencia por flete queda sin asignar", una("SELECT sin_asignar FROM v_compras_estado WHERE id = ?", [cf2])["sin_asignar"] == D("100"))

# ---- clientes de Wispro: no se vende a quien no esté cargado ----
debe_fallar("cliente inexistente en Wispro", s.crear_venta, con, U, hoy, "W999", "100", es_prueba=True)
debe_fallar("venta sin cliente", s.crear_venta, con, U, hoy, "", "100", es_prueba=True)
r1 = cl.sincronizar(con, [{"id": "W1", "nombre": "Cliente Uno SA", "zona": "Clientes Hosting"}])
chequear("sincronizar: nombre actualizado, el resto de baja", r1["vigentes"] == 1 and r1["bajas"] == 6, str(r1))
chequear("la venta guarda el nombre del cliente", una("SELECT cliente_id FROM ventas WHERE id = ?", [v1])["cliente_id"] == "W1")
debe_fallar("cliente dado de baja", s.crear_venta, con, U, hoy, "W2", "100", es_prueba=True)
debe_fallar("clientes repetidos al sincronizar", cl.sincronizar, con, [{"id": "X", "nombre": "a"}, {"id": "X", "nombre": "b"}])
cl.sincronizar(con, [{"id": "W1", "nombre": "Cliente Uno SA"}, {"id": "W2", "nombre": "Cliente Dos"}])
chequear("cliente reactivado vuelve a poder venderse", s.crear_venta(con, U, hoy, "W2", "100", es_prueba=True) is not None)

# ---- facturas de Wispro: consolidar contra stock en un solo paso ----
chequear("plan y abono son recurrentes", fa.es_recurrente(["Plan de mantenimiento mensual para X (2026-12)", "ABONO MENSUAL DE HOSTING"]))
chequear("infraestructura no es recurrente", not fa.es_recurrente(["Infraestructura Puestos de trabajo"]))
chequear("mezcla plan + hardware no es recurrente", not fa.es_recurrente(["Plan de mantenimiento", "Switch POE"]))
cl.sincronizar(con, [{"id": "W1", "nombre": "Cliente Uno SA", "wispro_id": "uuid-1"}, {"id": "W2", "nombre": "Cliente Dos"}])
d1 = date(2026, 12, 3)
fa.sincronizar(con, [
    {"id": "f1", "numero": "0004-100", "tipo": "B", "emitida": d1, "cliente_id": "W1", "neto": "9000.00", "estado": "pending",
     "descripciones": ["Infraestructura Puestos de trabajo"]},
    {"id": "f2", "numero": "0004-101", "tipo": "B", "emitida": d1, "cliente_id": "W1", "neto": "500.00", "estado": "paid",
     "descripciones": ["Plan de mantenimiento mensual para X"]},
    {"id": "f3", "numero": "0004-102", "tipo": "A", "emitida": d1, "cliente_id": "W2", "neto": "700.00", "estado": "paid",
     "descripciones": ["Reparación Notebook"]}])
chequear("pendientes: solo las no recurrentes", {f["id"] for f in fa.pendientes(con)} == {"f1", "f3"})
fa.sincronizar(con, [{"id": "f1", "numero": "0004-100", "tipo": "B", "emitida": d1, "cliente_id": "W1", "neto": "9000.00",
                      "estado": "paid", "descripciones": ["Infraestructura Puestos de trabajo"]}])
chequear("resincronizar actualiza sin duplicar", una("SELECT COUNT(*) n FROM facturas_wispro")["n"] == 3
         and una("SELECT estado FROM facturas_wispro WHERE id='f1'")["estado"] == "paid")
cp = s.crear_compra(con, U, hoy, "Proveedor M", "M-1", "5000", "1050", es_prueba=True,
                    items=[("SSD 480 GB KINGSTON", 5, "1000")])
chequear("costo_fifo sin escribir", s.costo_fifo(con, [("ssd 480 gb kingston", 2)], True) == D("2000")
         and una("SELECT saldo FROM v_stock_saldo WHERE compra_id = ?", [cp])["saldo"] == D("5"))
debe_fallar("consolidar sin productos", s.consolidar_factura, con, U, "f1", [], True)
antes = una("SELECT COUNT(*) n FROM ventas")["n"]
debe_fallar("consolidar más stock del que hay", s.consolidar_factura, con, U, "f1", [("SSD 480 GB KINGSTON", 9)], True)
chequear("falla sin dejar restos (venta ni salidas)", una("SELECT COUNT(*) n FROM ventas")["n"] == antes
         and una("SELECT saldo FROM v_stock_saldo WHERE compra_id = ?", [cp])["saldo"] == D("5")
         and una("SELECT venta_id FROM facturas_wispro WHERE id='f1'")["venta_id"] is None)
debe_fallar("producto inexistente", s.consolidar_factura, con, U, "f1", [("NO EXISTE", 1)], True)
v = s.consolidar_factura(con, U, "f1", [("SSD 480 GB KINGSTON", 3)], True)
chequear("margen = neto - costo del stock", D(str(v["margen"])) == D("6000"), str(v["margen"]))
chequear("la venta queda consolidada con el usuario", una("SELECT consolidada_por FROM ventas WHERE id = ?", [v["id"]])["consolidada_por"] == U)
chequear("el stock baja", una("SELECT saldo FROM v_stock_saldo WHERE compra_id = ?", [cp])["saldo"] == D("2"))
chequear("la factura queda ligada a la venta", una("SELECT venta_id FROM facturas_wispro WHERE id='f1'")["venta_id"] == v["id"])
debe_fallar("consolidar dos veces la misma factura", s.consolidar_factura, con, U, "f1", [("SSD 480 GB KINGSTON", 1)], True)
chequear("ya no aparece como pendiente", {f["id"] for f in fa.pendientes(con)} == {"f3"})
fa.descartar(con, U, "f3")
chequear("descartar la saca de pendientes", fa.pendientes(con) == [])
debe_fallar("consolidar una descartada", s.consolidar_factura, con, U, "f3", [("SSD 480 GB KINGSTON", 1)], True)
debe_fallar("descartar una consolidada", fa.descartar, con, U, "f1")
debe_fallar("antes del corte en modo real", s.consolidar_factura, con, U, "f2", [("SSD 480 GB KINGSTON", 1)], False)

print("\nFALLARON:" if fallas else "\nTodo OK", fallas or "")
raise SystemExit(1 if fallas else 0)
