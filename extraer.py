"""Lectura de facturas de compra (foto o PDF) con Claude y validación de lo leído.
La lectura solo PROPONE campos: la app nunca guarda sin que una persona los revise.
La clave se toma de la variable de entorno ANTHROPIC_API_KEY (Secrets de Streamlit); nunca va en el código."""
import base64
import json
import os
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

MODELO = "claude-opus-5-5"
IMAGENES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
TIPOS = IMAGENES | {"application/pdf"}
MAX_IMAGEN = 5 * 1024 * 1024      # límite de la API para imágenes
MAX_PDF = 10 * 1024 * 1024
TOLERANCIA = Decimal("0.01")

_NULL_STR = {"anyOf": [{"type": "string"}, {"type": "null"}]}
ESQUEMA = {
    "type": "object",
    "properties": {
        "es_factura": {"type": "boolean"},
        "proveedor": _NULL_STR,
        "cuit_emisor": _NULL_STR,
        "cuit_receptor": _NULL_STR,
        "comprobante": _NULL_STR,
        "fecha": _NULL_STR,
        "neto": _NULL_STR,
        "iva": _NULL_STR,
        "otros_importes": _NULL_STR,
        "total": _NULL_STR,
        "observaciones": _NULL_STR,
        "items": {"type": "array", "items": {
            "type": "object",
            "properties": {"descripcion": {"type": "string"}, "cantidad": {"type": "string"},
                           "costo_unitario": {"type": "string"}},
            "required": ["descripcion", "cantidad", "costo_unitario"], "additionalProperties": False}},
    },
    "required": ["es_factura", "proveedor", "cuit_emisor", "cuit_receptor", "comprobante", "fecha", "neto",
                 "iva", "otros_importes", "total", "observaciones", "items"],
    "additionalProperties": False,
}

INSTRUCCIONES = """Leés facturas argentinas de compra (A, B o C, en foto o PDF) y devolvés los datos en el formato pedido.
Reglas:
- Copiá cada valor tal como está impreso. Si un dato no se ve o no está seguro, devolvé null; nunca lo inventes ni lo calcules.
- proveedor: razón social del EMISOR (quien vende). cuit_emisor y cuit_receptor: solo los 11 dígitos, sin guiones.
- comprobante: punto de venta y número como figuran, por ejemplo 0001-00001234.
- fecha: fecha de emisión en formato AAAA-MM-DD.
- Importes: texto con punto decimal, sin separador de miles ni símbolo de moneda, por ejemplo 123456.78.
- neto: importe neto gravado (suma de los netos gravados si hay varias alícuotas). iva: suma de todo el IVA discriminado.
  otros_importes: percepciones, impuestos internos, no gravado o exento, si los hay (suma). total: importe total impreso.
- items: un elemento por renglón de producto de la factura, en el mismo orden. descripcion: nombre corto y claro del producto, en este orden: tipo de producto, capacidad o
  especificaciones principales y marca (por ejemplo "Memoria SODIMM DDR4 8 GB 3200 MHz Hiksemi"). NO incluyas códigos de fabricante,
  números de parte, SKU ni códigos internos del proveedor (por ejemplo HSC408S32Z1), ni repitas un dato que ya dijiste. cantidad: unidades del renglón. costo_unitario: precio unitario NETO del renglón, antes de IVA y
  ya con la bonificación del renglón si la tiene (es decir, el importe neto del renglón dividido la cantidad).
  No incluyas como ítems fletes, seguros, descuentos globales ni impuestos: esos no son productos. Si no se ven los
  renglones, items = [].
- Si la imagen no es una factura, es_factura = false y el resto null.
- observaciones: solo si algo es dudoso (borroso, cortado, varias alícuotas, tachaduras); si no, null."""


class ErrorExtraccion(RuntimeError):
    pass


def _dec(x):
    if x is None or str(x).strip() == "":
        return None
    try:
        return Decimal(str(x).strip())
    except InvalidOperation:
        return None


def cuit_valido(cuit):
    d = re.sub(r"\D", "", cuit or "")
    if len(d) != 11:
        return False
    pesos = [5, 4, 3, 2, 7, 6, 5, 4, 3, 2]
    r = 11 - sum(int(a) * b for a, b in zip(d[:10], pesos)) % 11
    r = {11: 0, 10: 9}.get(r, r)
    return r == int(d[10])


def validar(datos, cuit_empresa=None):
    """Devuelve una lista de avisos (texto) sobre lo leído. Lista vacía = sin observaciones.
    cuit_empresa: CUIT con el que deben estar emitidas todas las compras (opcional)."""
    avisos = []
    if not datos.get("es_factura"):
        return ["La imagen no parece una factura."]
    for campo, nombre in (("proveedor", "proveedor"), ("comprobante", "número de comprobante"),
                          ("fecha", "fecha"), ("neto", "neto"), ("iva", "IVA"), ("total", "total")):
        if datos.get(campo) in (None, ""):
            avisos.append(f"No se pudo leer: {nombre}.")
    ce = datos.get("cuit_emisor")
    if ce and not cuit_valido(ce):
        avisos.append(f"El CUIT del emisor ({ce}) no es válido: revisalo contra la factura.")
    if cuit_empresa:
        cr = re.sub(r"\D", "", datos.get("cuit_receptor") or "")
        if not cr:
            avisos.append("No se pudo leer el CUIT del receptor: verificá que la factura sea a nombre de la empresa.")
        elif cr != re.sub(r"\D", "", cuit_empresa):
            avisos.append(f"La factura está a nombre de otro CUIT ({cr}), no de la empresa.")
    neto, iva, tot = _dec(datos.get("neto")), _dec(datos.get("iva")), _dec(datos.get("total"))
    otros = _dec(datos.get("otros_importes")) or Decimal("0")
    for campo, v in (("neto", neto), ("iva", iva), ("total", tot)):
        if datos.get(campo) not in (None, "") and v is None:
            avisos.append(f"El valor leído de {campo} no es un número ({datos.get(campo)}).")
    if None not in (neto, iva, tot) and abs(neto + iva + otros - tot) > TOLERANCIA:
        avisos.append(f"No cierra: neto {neto} + IVA {iva}" + (f" + otros {otros}" if otros else "")
                      + f" = {neto + iva + otros}, pero el total leído es {tot}.")
    f = datos.get("fecha")
    if f:
        try:
            if datetime.strptime(f, "%Y-%m-%d").date() > date.today():
                avisos.append(f"La fecha leída ({f}) es futura.")
        except ValueError:
            avisos.append(f"La fecha leída ({f}) no tiene formato válido.")
    items, suma = datos.get("items") or [], Decimal("0")
    for it in items:
        c, u = _dec(it.get("cantidad")), _dec(it.get("costo_unitario"))
        if c is None or u is None or c <= 0 or u < 0:
            avisos.append(f"Revisá el ítem «{it.get('descripcion', '')}»: cantidad o costo unitario no válidos.")
        else:
            suma += c * u
    if not items:
        avisos.append("No se leyeron ítems: sin ellos la compra no entra a stock con costo por unidad.")
    elif neto is not None and abs(suma - neto) > Decimal("0.01") * max(len(items), 1):
        avisos.append(f"Los ítems suman {suma.quantize(Decimal('0.01'))} y el neto es {neto}: "
                      "la diferencia (flete, descuento global o un renglón mal leído) queda sin asignar.")
    if datos.get("observaciones"):
        avisos.append(f"Nota de la lectura: {datos['observaciones']}")
    return avisos


def chequear_archivo(contenido, mime):
    if mime not in TIPOS:
        raise ErrorExtraccion("Formato no admitido: usá una foto (JPG, PNG, WEBP) o un PDF.")
    limite = MAX_PDF if mime == "application/pdf" else MAX_IMAGEN
    if len(contenido) > limite:
        raise ErrorExtraccion(f"El archivo pesa más de {limite // (1024 * 1024)} MB: sacá la foto con menos resolución.")


def extraer_factura(contenido, mime, cliente=None):
    """Lee la factura y devuelve un dict con los campos de ESQUEMA. Levanta ErrorExtraccion si no se pudo."""
    chequear_archivo(contenido, mime)
    if cliente is None:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise ErrorExtraccion("Falta configurar ANTHROPIC_API_KEY en los Secrets: se puede cargar la factura a mano.")
        import anthropic
        cliente = anthropic.Anthropic()
    dato = base64.standard_b64encode(contenido).decode("ascii")
    bloque = ({"type": "document", "source": {"type": "base64", "media_type": mime, "data": dato}}
              if mime == "application/pdf" else
              {"type": "image", "source": {"type": "base64", "media_type": mime, "data": dato}})
    try:
        r = cliente.messages.create(
            model=MODELO, max_tokens=2000, system=INSTRUCCIONES,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": ESQUEMA}},
            messages=[{"role": "user", "content": [bloque, {"type": "text", "text": "Extraé los datos de esta factura."}]}],
        )
    except Exception as e:   # error de red, clave inválida, límite: se informa tal cual, sin esconderlo
        raise ErrorExtraccion(f"No se pudo leer la factura ({type(e).__name__}). Probá de nuevo o cargala a mano.") from e
    if r.stop_reason == "refusal":
        raise ErrorExtraccion("El modelo no aceptó leer este archivo. Cargala a mano.")
    if r.stop_reason == "max_tokens":
        raise ErrorExtraccion("La lectura quedó cortada. Probá de nuevo o cargala a mano.")
    texto = next((b.text for b in r.content if b.type == "text"), "")
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError as e:
        raise ErrorExtraccion("La respuesta de la lectura no se pudo interpretar. Cargala a mano.") from e
    return datos
