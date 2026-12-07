"""Reglas del negocio. La app solo llama a estas funciones; todo cambio queda en `auditoria`.
Cada función abre su propia transacción y levanta ErrorRegla si algo no cierra."""
import re
import uuid
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP

FECHA_CORTE = date(2027, 1, 1)   # el control real arranca acá; antes solo se admiten pruebas
TOLERANCIA = Decimal("0.005")


class ErrorRegla(ValueError):
    pass


def dinero(x):
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def cantidad(x):
    return Decimal(str(x)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def nombre_producto(txt):
    n = re.sub(r"\s+", " ", (txt or "").strip().upper())
    if not n:
        raise ErrorRegla("El producto necesita un nombre.")
    return n


def _id(prefijo):
    return f"{prefijo}-{uuid.uuid4().hex[:10]}"


def _auditar(con, usuario, accion, tabla, registro_id, detalle=""):
    con.execute("INSERT INTO auditoria (id, usuario, accion, tabla, registro_id, detalle) VALUES (?,?,?,?,?,?)",
                [_id("aud"), usuario, accion, tabla, registro_id, detalle])


def _chequear_fecha(fecha, es_prueba):
    if not es_prueba and fecha < FECHA_CORTE:
        raise ErrorRegla(f"El control real arranca el {FECHA_CORTE:%d/%m/%Y}; antes de esa fecha solo en modo prueba.")


MAX_ARCHIVO = 10 * 1024 * 1024


def crear_compra(con, usuario, fecha, proveedor, comprobante, neto, iva, cuit=None, nota=None, es_prueba=False,
                 archivo=None, items=None):
    """archivo: (nombre, tipo_mime, bytes) de la factura. items: lista de (producto, cantidad, costo_unitario);
    si vienen, la compra entra a stock en el mismo paso. Todo se guarda junto o no se guarda nada."""
    proveedor, comprobante = (proveedor or "").strip(), (comprobante or "").strip()
    if not proveedor or not comprobante:
        raise ErrorRegla("Toda compra lleva proveedor y número de comprobante.")
    neto, iva = dinero(neto), dinero(iva)
    if neto <= 0 or iva < 0:
        raise ErrorRegla("El neto debe ser mayor a cero y el IVA no puede ser negativo.")
    _chequear_fecha(fecha, es_prueba)
    if archivo is not None and len(archivo[2]) > MAX_ARCHIVO:
        raise ErrorRegla("El archivo de la factura pesa más de 10 MB.")
    lineas, total_items = _preparar_items(items) if items else (None, None)
    cid = _id("cpr")
    with con.transaccion():
        if con.filas("SELECT 1 FROM compras WHERE proveedor = ? AND comprobante = ?", [proveedor, comprobante]):
            raise ErrorRegla(f"Ya está cargada la factura {comprobante} de {proveedor}.")
        con.execute("""INSERT INTO compras (id, fecha, proveedor, cuit, comprobante, neto, iva, total, nota,
                       es_prueba, creado_por) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    [cid, fecha, proveedor, cuit or None, comprobante, neto, iva, neto + iva, nota or None,
                     es_prueba, usuario])
        if lineas:
            _insertar_stock(con, usuario, cid, es_prueba, lineas, total_items, neto)
        if archivo is not None:
            con.execute("INSERT INTO compra_archivos (compra_id, nombre, tipo_mime, contenido) VALUES (?,?,?,?)",
                        [cid, archivo[0], archivo[1], archivo[2]])
        _auditar(con, usuario, "crear_compra", "compras", cid,
                 f"{proveedor} {comprobante} neto {neto}" + (" con archivo" if archivo is not None else ""))
    return cid


def crear_venta(con, usuario, fecha, cliente_id, neto, descripcion=None, factura_tipo=None, factura_numero=None,
                es_prueba=False):
    """cliente_id: id del cliente en Wispro. Si no está en la tabla de clientes (o ya no está activo), no se carga."""
    if not cliente_id:
        raise ErrorRegla("La venta necesita cliente.")
    fila = con.filas("SELECT nombre, activo FROM clientes WHERE id = ?", [cliente_id])
    if not fila:
        raise ErrorRegla("Ese cliente no está cargado en Wispro. Dalo de alta en Wispro y sincronizá los clientes.")
    if not fila[0]["activo"]:
        raise ErrorRegla("Ese cliente ya no figura como activo en Wispro (baja, otra zona o marcado \"no usar\").")
    cliente = fila[0]["nombre"]
    neto = dinero(neto)
    if neto <= 0:
        raise ErrorRegla("El neto debe ser mayor a cero.")
    _chequear_fecha(fecha, es_prueba)
    facturada = bool(factura_numero)
    with con.transaccion():
        pref = ("VP" if es_prueba else "V") + str(fecha.year)
        n = con.filas("SELECT COUNT(*) AS n FROM ventas WHERE id LIKE ?", [pref + "-%"])[0]["n"] + 1
        vid = f"{pref}-{n:04d}"
        con.execute("""INSERT INTO ventas (id, fecha, cliente, cliente_id, descripcion, neto, facturacion, factura_tipo,
                       factura_numero, es_prueba, creado_por) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    [vid, fecha, cliente, cliente_id, descripcion or None, neto, "facturada" if facturada else "abierta",
                     factura_tipo if facturada else None, factura_numero or None, es_prueba, usuario])
        _auditar(con, usuario, "crear_venta", "ventas", vid, f"{cliente} neto {neto}")
    return vid


def facturar_venta(con, usuario, venta_id, factura_tipo, factura_numero):
    if not factura_numero:
        raise ErrorRegla("Falta el número de factura.")
    with con.transaccion():
        _venta(con, venta_id)
        con.execute("UPDATE ventas SET facturacion='facturada', factura_tipo=?, factura_numero=? WHERE id=?",
                    [factura_tipo, factura_numero, venta_id])
        _auditar(con, usuario, "facturar_venta", "ventas", venta_id, f"{factura_tipo} {factura_numero}")


def _venta(con, venta_id):
    r = con.filas("SELECT * FROM ventas WHERE id = ?", [venta_id])
    if not r:
        raise ErrorRegla(f"No existe la venta {venta_id}.")
    return r[0]


def _compra(con, compra_id):
    r = con.filas("SELECT * FROM v_compras_estado WHERE id = ?", [compra_id])
    if not r:
        raise ErrorRegla(f"No existe la compra {compra_id}.")
    return r[0]


def _validar_monto(compra, monto):
    if monto <= 0:
        raise ErrorRegla("El monto debe ser mayor a cero.")
    if monto > Decimal(compra["sin_asignar"]) + TOLERANCIA:
        raise ErrorRegla(f"Solo quedan {Decimal(compra['sin_asignar']):.2f} sin asignar de esa compra.")


def asignar_a_venta(con, usuario, compra_id, venta_id, monto):
    monto = dinero(monto)
    with con.transaccion():
        compra, venta = _compra(con, compra_id), _venta(con, venta_id)
        if compra["es_prueba"] != venta["es_prueba"]:
            raise ErrorRegla("No se mezclan datos de prueba con datos reales.")
        if venta["consolidada_el"] is not None:
            raise ErrorRegla("La venta ya está consolidada.")
        _validar_monto(compra, monto)
        aid = _id("asg")
        con.execute("""INSERT INTO asignaciones (id, compra_id, destino, venta_id, monto_neto, creado_por)
                       VALUES (?,?,?,?,?,?)""", [aid, compra_id, "venta", venta_id, monto, usuario])
        _auditar(con, usuario, "asignar_a_venta", "asignaciones", aid, f"{compra_id} -> {venta_id} {monto}")
    return aid


def _preparar_items(items):
    """items: lista de (producto, cantidad, costo_unitario). Devuelve (líneas normalizadas, total)."""
    if not items:
        raise ErrorRegla("Cargá al menos un ítem.")
    lineas = []
    for prod, cant, costo in items:
        c, u = cantidad(cant), dinero(costo)
        if c <= 0 or u < 0:
            raise ErrorRegla("Cantidad mayor a cero y costo unitario sin signo negativo.")
        lineas.append((nombre_producto(prod), c, u))
    return lineas, sum((dinero(c * u) for _, c, u in lineas), Decimal("0"))


def _tolerancia_items(lineas):
    """El costo unitario tiene 2 decimales, así que cada línea puede redondear hasta un centavo."""
    return max(TOLERANCIA, Decimal("0.01") * len(lineas))


def _insertar_stock(con, usuario, compra_id, es_prueba, lineas, total, sin_asignar):
    """Dentro de una transacción abierta: ingresa las líneas a stock y asigna a STOCK hasta lo que quedaba sin asignar."""
    if total <= 0:
        raise ErrorRegla("El monto debe ser mayor a cero.")
    if total > Decimal(sin_asignar) + _tolerancia_items(lineas):
        raise ErrorRegla(f"Solo quedan {Decimal(sin_asignar):.2f} sin asignar de esa compra.")
    monto = min(total, Decimal(sin_asignar))      # un redondeo de centavos nunca deja la compra "excedida"
    aid = _id("asg")
    con.execute("""INSERT INTO asignaciones (id, compra_id, destino, venta_id, monto_neto, creado_por)
                   VALUES (?,?,?,?,?,?)""", [aid, compra_id, "stock", None, monto, usuario])
    for nombre, c, u in lineas:
        p = con.filas("SELECT id FROM productos WHERE nombre = ?", [nombre])
        pid = p[0]["id"] if p else _id("prd")
        if not p:
            con.execute("INSERT INTO productos (id, nombre, es_prueba) VALUES (?,?,?)", [pid, nombre, es_prueba])
        con.execute("""INSERT INTO stock_entradas (id, compra_id, producto_id, cantidad, costo_unitario, creado_por)
                       VALUES (?,?,?,?,?,?)""", [_id("ent"), compra_id, pid, c, u, usuario])
    _auditar(con, usuario, "ingresar_a_stock", "stock_entradas", compra_id, f"{len(lineas)} ítems, neto {total}")


def ingresar_a_stock(con, usuario, compra_id, items):
    """items: lista de (producto, cantidad, costo_unitario). La suma debe entrar en lo que queda sin asignar."""
    lineas, total = _preparar_items(items)
    with con.transaccion():
        compra = _compra(con, compra_id)
        _insertar_stock(con, usuario, compra_id, compra["es_prueba"], lineas, total, compra["sin_asignar"])
    return total


def _lotes(con, nombre, es_prueba):
    return con.filas("""SELECT entrada_id, saldo, costo_unitario FROM v_stock_saldo
                        WHERE producto = ? AND saldo > 0 AND es_prueba = ?
                        ORDER BY fecha_compra, entrada_id""", [nombre, es_prueba])


def _tomar(lotes, nombre, cant):
    """Reparte la cantidad entre las facturas abiertas, la más vieja primero. Devuelve [(entrada_id, cantidad, costo_unitario)]."""
    disponible = sum((Decimal(l["saldo"]) for l in lotes), Decimal("0"))
    if disponible < cant:
        raise ErrorRegla(f"Hay {disponible} de '{nombre}' en stock y se piden {cant}: "
                         "no se puede vender lo que no se compró. Revisá si falta cargar una compra.")
    falta, partes = cant, []
    for l in lotes:
        toma = min(Decimal(l["saldo"]), falta)
        partes.append((l["entrada_id"], toma, dinero(l["costo_unitario"])))
        falta -= toma
        if falta <= 0:
            break
    return partes


def costo_fifo(con, salidas, es_prueba):
    """Costo de sacar de stock sin escribir nada. salidas: lista de (producto, cantidad). Devuelve el costo total."""
    total = Decimal("0")
    for prod, cant in salidas:
        c, nombre = cantidad(cant), nombre_producto(prod)
        if c <= 0:
            raise ErrorRegla("La cantidad debe ser mayor a cero.")
        total += sum((dinero(q * u) for _, q, u in _tomar(_lotes(con, nombre, es_prueba), nombre, c)), Decimal("0"))
    return total


def _salir(con, usuario, venta_id, es_prueba, producto, cant):
    """Dentro de una transacción abierta: descuenta de la factura abierta más vieja primero, con el costo de esa factura."""
    cant, nombre = cantidad(cant), nombre_producto(producto)
    if cant <= 0:
        raise ErrorRegla("La cantidad debe ser mayor a cero.")
    partes = _tomar(_lotes(con, nombre, es_prueba), nombre, cant)
    for entrada_id, toma, costo in partes:
        con.execute("""INSERT INTO stock_salidas (id, venta_id, entrada_id, cantidad, costo_unitario, creado_por)
                       VALUES (?,?,?,?,?,?)""", [_id("sal"), venta_id, entrada_id, toma, costo, usuario])
    detalle = [f"{toma} a {costo}" for _, toma, costo in partes]
    _auditar(con, usuario, "salida_stock", "stock_salidas", venta_id, f"{nombre}: " + "; ".join(detalle))
    return detalle


def salida_stock(con, usuario, venta_id, producto, cant):
    with con.transaccion():
        venta = _venta(con, venta_id)
        if venta["consolidada_el"] is not None:
            raise ErrorRegla("La venta ya está consolidada.")
        return _salir(con, usuario, venta_id, venta["es_prueba"], producto, cant)


def consolidar_factura(con, usuario, factura_id, salidas, es_prueba=False):
    """Une una factura de Wispro con el stock entregado y la consolida, todo en un paso.
    salidas: lista de (producto, cantidad). Si algo falla no queda nada. Devuelve el margen de la venta."""
    if not salidas:
        raise ErrorRegla("Elegí al menos un producto de stock.")
    with con.transaccion():
        f = con.filas("SELECT * FROM facturas_wispro WHERE id = ?", [factura_id])
        if not f:
            raise ErrorRegla("No existe esa factura.")
        f = f[0]
        if f["venta_id"]:
            raise ErrorRegla("Esa factura ya está consolidada.")
        if f["descartada_el"] is not None:
            raise ErrorRegla("Esa factura fue descartada (sin hardware).")
        fecha = f["emitida"].date() if hasattr(f["emitida"], "date") else f["emitida"]
        _chequear_fecha(fecha, es_prueba)
        cli = con.filas("SELECT nombre FROM clientes WHERE id = ?", [f["cliente_id"]])[0]["nombre"]
        pref = ("VP" if es_prueba else "V") + str(fecha.year)
        n = con.filas("SELECT COUNT(*) AS n FROM ventas WHERE id LIKE ?", [pref + "-%"])[0]["n"] + 1
        vid = f"{pref}-{n:04d}"
        con.execute("""INSERT INTO ventas (id, fecha, cliente, cliente_id, descripcion, neto, facturacion, factura_tipo,
                       factura_numero, es_prueba, creado_por) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    [vid, fecha, cli, f["cliente_id"], (f["detalle"] or None), dinero(f["neto"]), "facturada",
                     f["tipo"], f["numero"], es_prueba, usuario])
        for prod, cant in salidas:
            _salir(con, usuario, vid, es_prueba, prod, cant)
        v = con.filas("SELECT * FROM v_margen_venta WHERE id = ?", [vid])[0]
        con.execute("UPDATE ventas SET consolidada_por = ?, consolidada_el = ? WHERE id = ?", [usuario, datetime.now(), vid])
        con.execute("UPDATE facturas_wispro SET venta_id = ? WHERE id = ?", [vid, factura_id])
        _auditar(con, usuario, "consolidar_factura", "ventas", vid,
                 f"factura {f['numero']} neto {v['neto']} margen {Decimal(v['margen']):.2f}")
    return v


def consolidar_venta(con, usuario, venta_id):
    """Acto explícito: la persona declara que ya están todos los costos de la venta."""
    with con.transaccion():
        v = con.filas("SELECT * FROM v_margen_venta WHERE id = ?", [venta_id])
        if not v:
            raise ErrorRegla(f"No existe la venta {venta_id}.")
        v = v[0]
        if v["consolidada_el"] is not None:
            raise ErrorRegla("La venta ya está consolidada.")
        if not v["tiene_costo"]:
            raise ErrorRegla("No se puede consolidar una venta sin compras asignadas.")
        con.execute("UPDATE ventas SET consolidada_por = ?, consolidada_el = ? WHERE id = ?",
                    [usuario, datetime.now(), venta_id])
        _auditar(con, usuario, "consolidar_venta", "ventas", venta_id,
                 f"neto {v['neto']} margen {Decimal(v['margen']):.2f}")
    return v
