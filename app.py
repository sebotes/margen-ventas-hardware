"""App Streamlit: margen real por venta de hardware. Las reglas viven en servicio.py."""
import hashlib
import os
from datetime import date, datetime

import pandas as pd
import streamlit as st

import auth
import clientes
import db
import extraer as ex
import servicio as s

st.set_page_config(page_title="Margen de ventas", layout="wide")


@st.cache_resource
def conexion():
    return db.conectar()


def usuario(con):
    """Email de quien entró. En producción (APP_AUTH=login) pide email y contraseña; en local usa DEV_USER."""
    if os.environ.get("APP_AUTH") != "login":
        return os.environ.get("DEV_USER", "local@dev")
    if st.session_state.get("usuario"):
        return st.session_state["usuario"]
    st.title("Margen de ventas")
    with st.form("login"):
        email = st.text_input("Email")
        clave = st.text_input("Contraseña", type="password")
        if st.form_submit_button("Entrar"):
            try:
                st.session_state["usuario"] = auth.login(con, email, clave)
                st.rerun()
            except auth.ErrorAuth as e:
                st.error(str(e))
    st.stop()


con = conexion()
user = usuario(con)

with st.sidebar:
    st.markdown(f"**Usuario:** {user}")
    if os.environ.get("APP_AUTH") == "login":
        with st.expander("Cambiar mi contraseña"):
            with st.form("cambio_clave", clear_on_submit=True):
                actual = st.text_input("Actual", type="password")
                nueva = st.text_input(f"Nueva (mínimo {auth.MIN_PASSWORD} caracteres)", type="password")
                if st.form_submit_button("Cambiar"):
                    try:
                        auth.cambiar_password(con, user, actual, nueva)
                        st.success("Contraseña cambiada.")
                    except auth.ErrorAuth as e:
                        st.error(str(e))
        if st.button("Salir"):
            st.session_state.pop("usuario", None)
            st.rerun()
    prueba = st.toggle("Modo prueba", value=date.today() < s.FECHA_CORTE,
                       help=f"Los datos de prueba se borran antes del {s.FECHA_CORTE:%d/%m/%Y}. "
                            "Con el modo apagado se cargan datos reales (solo desde esa fecha).")
    if prueba:
        st.warning("MODO PRUEBA: nada de esto cuenta.")

if "flash" in st.session_state:
    st.success(st.session_state.pop("flash"))


def accion(texto_ok, fn, *args, **kw):
    """Ejecuta una regla; si falla muestra el motivo, si anda recarga la pantalla."""
    try:
        r = fn(con, user, *args, **kw)
    except s.ErrorRegla as e:
        st.error(str(e))
        return None
    st.session_state["flash"] = texto_ok
    st.rerun()
    return r


def consulta(sql, extra=()):
    return con.df(sql, [prueba, *extra])


st.title("Margen real por venta de hardware")
tabs = st.tabs(["Compras", "Ventas", "Asignar costo", "Stock", "Consolidar", "Alertas", "Auditoría"])

# ---------------------------------------------------------------- Compras
with tabs[0]:
    st.subheader("Cargar factura de compra")
    n_up = st.session_state.setdefault("up_n", 0)
    archivo = st.file_uploader("Subí la foto o el PDF de la factura (se lee sola; después la revisás)",
                               type=["jpg", "jpeg", "png", "webp", "pdf"], key=f"up{n_up}")
    avisos = []
    if archivo is not None:
        contenido = archivo.getvalue()
        huella = hashlib.sha256(contenido).hexdigest()
        if st.session_state.get("up_huella") != huella:      # se lee una sola vez por archivo
            st.session_state["up_huella"], st.session_state["lectura"], st.session_state["lectura_error"] = huella, None, None
            try:
                with st.spinner("Leyendo la factura…"):
                    lectura = ex.extraer_factura(contenido, archivo.type)
                st.session_state["lectura"] = lectura
                for k, v in (("c_prov", lectura.get("proveedor")), ("c_cuit", lectura.get("cuit_emisor")),
                             ("c_comp", lectura.get("comprobante"))):
                    st.session_state[k] = v or ""
                try:
                    st.session_state["c_fecha"] = datetime.strptime(lectura["fecha"], "%Y-%m-%d").date()
                except (KeyError, TypeError, ValueError):
                    pass
                filas = []
                for it in lectura.get("items") or []:
                    c, u = ex._dec(it.get("cantidad")), ex._dec(it.get("costo_unitario"))
                    filas.append({"producto": it.get("descripcion", ""), "cantidad": float(c or 0),
                                  "costo_unitario": float(u or 0)})
                st.session_state["items_df"] = pd.DataFrame(filas or [{"producto": "", "cantidad": 1.0, "costo_unitario": 0.0}])
                for k, campo in (("c_neto", "neto"), ("c_iva", "iva")):
                    try:
                        st.session_state[k] = float(ex._dec(lectura.get(campo)) or 0)
                    except (TypeError, ValueError):
                        st.session_state[k] = 0.0
            except ex.ErrorExtraccion as e:
                st.session_state["lectura_error"] = str(e)
        if st.session_state.get("lectura_error"):
            st.error(st.session_state["lectura_error"])
        elif st.session_state.get("lectura"):
            avisos = ex.validar(st.session_state["lectura"], os.environ.get("CUIT_EMPRESA"))
            if avisos:
                st.warning("Revisá estos puntos antes de guardar:\n\n" + "\n".join(f"- {a}" for a in avisos))
            else:
                st.info("Lectura sin observaciones. Igual, confirmá los datos contra la factura.")
        if archivo.type in ex.IMAGENES:
            st.image(contenido, width=320)
    with st.form("compra", clear_on_submit=True):
        c = st.columns(4)
        f_fecha = c[0].date_input("Fecha", key="c_fecha")
        f_prov = c[1].text_input("Proveedor", key="c_prov")
        f_cuit = c[2].text_input("CUIT (opcional)", key="c_cuit")
        f_comp = c[3].text_input("Nº de comprobante", key="c_comp")
        c = st.columns(3)
        f_neto = c[0].number_input("Neto", min_value=0.0, step=0.01, format="%.2f", key="c_neto")
        f_iva = c[1].number_input("IVA", min_value=0.0, step=0.01, format="%.2f", key="c_iva")
        f_nota = c[2].text_input("Nota (opcional)", key="c_nota")
        st.caption("Ítems de la factura (producto, cantidad y costo unitario neto). Con ítems la compra entra sola a Stock; "
                   "sin ítems queda como compra sin destino, para asignarla a una venta.")
        base_items = st.session_state.get("items_df", pd.DataFrame({"producto": [""], "cantidad": [1.0], "costo_unitario": [0.0]}))
        tabla_items = st.data_editor(base_items, num_rows="dynamic", width='stretch',
                                     key=f"c_items_{st.session_state.get('up_huella', 'manual')[:10]}")
        f_ok = st.checkbox("Revisé los datos contra la factura", key="c_ok") if archivo is not None else True
        if st.form_submit_button("Guardar compra"):
            if not f_ok:
                st.error("Marcá que revisaste los datos contra la factura.")
            else:
                try:
                    items = [(r.producto, r.cantidad, r.costo_unitario) for r in tabla_items.itertuples()
                             if str(r.producto).strip()]
                    s.crear_compra(con, user, f_fecha, f_prov, f_comp, f_neto, f_iva, cuit=f_cuit, nota=f_nota,
                                   es_prueba=prueba, items=items or None,
                                   archivo=(archivo.name, archivo.type, archivo.getvalue()) if archivo is not None else None)
                except s.ErrorRegla as e:
                    st.error(str(e))
                else:
                    st.session_state["up_n"] += 1
                    for k in ("up_huella", "lectura", "lectura_error", "items_df"):
                        st.session_state.pop(k, None)
                    st.session_state["flash"] = ("Compra guardada y entrada a Stock." if items else
                                                 "Compra guardada (sin ítems: queda sin destino).")
                    st.rerun()
    st.dataframe(consulta("""SELECT fecha, proveedor, comprobante, neto, iva, asignado, sin_asignar, estado
                             FROM v_compras_estado WHERE es_prueba = ? ORDER BY fecha DESC, proveedor"""),
                 width='stretch', hide_index=True)

# ---------------------------------------------------------------- Ventas
with tabs[1]:
    _sync = clientes.ultima_sincronizacion(con)
    st.caption(f"Clientes de Wispro (zonas Sequre y Hosting) sincronizados: {_sync:%d/%m/%Y %H:%M}" if _sync
               else "Todavía no hay clientes sincronizados desde Wispro: no se pueden cargar ventas.")
    with st.form("venta", clear_on_submit=True):
        st.subheader("Nueva venta (con hardware)")
        c = st.columns(4)
        v_fecha = c[0].date_input("Fecha", value=date.today(), key="vf")
        lista_cli = clientes.activos(con)
        v_cli = c[1].selectbox("Cliente (de Wispro)", [x["id"] for x in lista_cli], index=None,
                               format_func=lambda i: next(x["nombre"] for x in lista_cli if x["id"] == i),
                               placeholder="Elegí un cliente" if lista_cli else "Sin clientes: falta sincronizar")
        v_desc = c[2].text_input("Descripción")
        v_neto = c[3].number_input("Neto (precio sin IVA)", min_value=0.0, step=0.01, format="%.2f", key="vn")
        c = st.columns(2)
        v_tipo = c[0].selectbox("Factura tipo (si ya está facturada)", ["", "A", "B", "C"])
        v_num = c[1].text_input("Factura número (vacío si todavía no se factura)")
        if st.form_submit_button("Guardar venta"):
            accion("Venta guardada.", s.crear_venta, v_fecha, v_cli, v_neto, descripcion=v_desc,
                   factura_tipo=v_tipo or None, factura_numero=v_num, es_prueba=prueba)
    abiertas = consulta("SELECT id, cliente, neto FROM v_margen_venta WHERE es_prueba = ? AND facturacion = 'abierta' ORDER BY fecha")
    if not abiertas.empty:
        with st.form("facturar"):
            st.subheader("Marcar una venta como facturada")
            c = st.columns(3)
            sel = c[0].selectbox("Venta abierta", abiertas["id"], format_func=lambda i: f"{i} · {abiertas.set_index('id').loc[i, 'cliente']}")
            t = c[1].selectbox("Tipo", ["A", "B", "C"], key="ft")
            n = c[2].text_input("Número")
            if st.form_submit_button("Facturar"):
                accion("Venta facturada.", s.facturar_venta, sel, t, n)
    st.dataframe(consulta("""SELECT id, fecha, cliente, facturacion, neto, costo_directo, costo_stock, margen,
                                    margen_pct, estado_consolidacion, dias
                             FROM v_margen_venta WHERE es_prueba = ? ORDER BY fecha DESC"""),
                 width='stretch', hide_index=True)

# ---------------------------------------------------------------- Asignar costo
with tabs[2]:
    pend = consulta("""SELECT id, proveedor, comprobante, sin_asignar FROM v_compras_estado
                       WHERE es_prueba = ? AND estado IN ('sin_destino', 'parcial') ORDER BY fecha""")
    if pend.empty:
        st.info("No hay compras sin destino.")
    else:
        ref = pend.set_index("id")
        cid = st.selectbox("Compra", pend["id"], format_func=lambda i: f"{ref.loc[i,'proveedor']} {ref.loc[i,'comprobante']} · sin asignar {ref.loc[i,'sin_asignar']}")
        falta = float(ref.loc[cid, "sin_asignar"])
        a, b = st.columns(2)
        with a:
            ventas = consulta("SELECT id, cliente FROM v_margen_venta WHERE es_prueba = ? AND consolidada_el IS NULL ORDER BY fecha DESC")
            with st.form("a_venta"):
                st.subheader("A una venta")
                vsel = st.selectbox("Venta", ventas["id"] if not ventas.empty else [],
                                    format_func=lambda i: f"{i} · {ventas.set_index('id').loc[i, 'cliente']}")
                monto = st.number_input("Monto neto", min_value=0.0, value=falta, step=0.01, format="%.2f")
                if st.form_submit_button("Asignar a la venta"):
                    accion("Costo asignado a la venta.", s.asignar_a_venta, cid, vsel, monto)
        with b:
            st.subheader("A stock (factura abierta)")
            st.caption("Un renglón por ítem, con el costo unitario neto de la factura.")
            tabla = st.data_editor(pd.DataFrame({"producto": [""], "cantidad": [1.0], "costo_unitario": [0.0]}),
                                   num_rows="dynamic", width='stretch', key="items")
            if st.button("Ingresar a stock"):
                items = [(r.producto, r.cantidad, r.costo_unitario) for r in tabla.itertuples() if str(r.producto).strip()]
                accion("Factura ingresada a stock.", s.ingresar_a_stock, cid, items)

# ---------------------------------------------------------------- Stock
with tabs[3]:
    saldo = consulta("""SELECT fecha_compra, proveedor, comprobante, producto, cantidad, saldo, costo_unitario, valor_saldo
                        FROM v_stock_saldo WHERE es_prueba = ? ORDER BY fecha_compra, producto""")
    st.subheader("Stock en mano (por factura)")
    st.dataframe(saldo[saldo["saldo"] > 0] if not saldo.empty else saldo, width='stretch', hide_index=True)
    ventas = consulta("SELECT id, cliente FROM v_margen_venta WHERE es_prueba = ? AND consolidada_el IS NULL ORDER BY fecha DESC")
    prods = consulta("SELECT DISTINCT producto FROM v_stock_saldo WHERE es_prueba = ? AND saldo > 0 ORDER BY producto")
    with st.form("salida"):
        st.subheader("Sacar de stock para una venta")
        c = st.columns(3)
        sv = c[0].selectbox("Venta", ventas["id"] if not ventas.empty else [],
                            format_func=lambda i: f"{i} · {ventas.set_index('id').loc[i, 'cliente']}", key="sv")
        sp = c[1].selectbox("Producto", prods["producto"] if not prods.empty else [])
        sc = c[2].number_input("Cantidad", min_value=0.0, value=1.0, step=1.0, format="%.3f")
        if st.form_submit_button("Descontar del stock"):
            accion("Salida registrada.", s.salida_stock, sv, sp, sc)

# ---------------------------------------------------------------- Consolidar
with tabs[4]:
    listas = consulta("""SELECT id, fecha, cliente, neto, costo_directo, costo_stock, margen, margen_pct, dias
                         FROM v_margen_venta WHERE es_prueba = ? AND estado_consolidacion = 'con_costo' ORDER BY fecha""")
    st.caption("Consolidar es declarar que ya están TODOS los costos de la venta. Queda registrado con tu email.")
    if listas.empty:
        st.info("No hay ventas con costo para consolidar.")
    else:
        st.dataframe(listas, width='stretch', hide_index=True)
        csel = st.selectbox("Venta a consolidar", listas["id"])
        if st.button("Consolidar venta"):
            accion("Venta consolidada.", s.consolidar_venta, csel)

# ---------------------------------------------------------------- Alertas / Auditoría
with tabs[5]:
    al = consulta("SELECT alerta, registro, tabla, monto, dias, detalle FROM v_alertas WHERE es_prueba = ? ORDER BY dias DESC")
    if al.empty:
        st.success("Todo cierra: no hay alertas.")
    else:
        st.dataframe(al.groupby("alerta").size().rename("cantidad").reset_index(), hide_index=True)
        st.dataframe(al, width='stretch', hide_index=True)

with tabs[6]:
    st.dataframe(con.df("SELECT ts, usuario, accion, tabla, registro_id, detalle FROM auditoria ORDER BY ts DESC LIMIT 300"),
                 width='stretch', hide_index=True)
