"""App Streamlit: margen real por venta de hardware. Las reglas viven en servicio.py."""
import hashlib
import os
from datetime import date, datetime

import pandas as pd
import streamlit as st

import auth
import facturas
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
tabs = st.tabs(["Compras", "Stock", "Consolidar", "Alertas", "Auditoría"])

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

# ---------------------------------------------------------------- Stock
with tabs[1]:
    saldo = consulta("""SELECT fecha_compra, proveedor, comprobante, producto, cantidad, saldo, costo_unitario, valor_saldo
                        FROM v_stock_saldo WHERE es_prueba = ? ORDER BY fecha_compra, producto""")
    st.subheader("Stock en mano (por factura)")
    st.caption("La compra entra acá sola al cargarla. El costo sale de la factura más vieja con saldo, en el momento de consolidar.")
    st.dataframe(saldo[saldo["saldo"] > 0] if not saldo.empty else saldo, width='stretch', hide_index=True)

# ---------------------------------------------------------------- Consolidar
with tabs[2]:
    st.caption("Del lado izquierdo, las facturas de venta de Wispro; del derecho, el stock. Al consolidar queda el margen, "
               "registrado con tu email, y no se modifica más.")
    sync = con.filas("SELECT MAX(sincronizado_el) AS t FROM facturas_wispro")[0]["t"]
    st.caption(f"Facturas de Wispro sincronizadas: {sync:%d/%m/%Y %H:%M}" if sync
               else "Todavía no hay facturas sincronizadas desde Wispro.")
    pend = [f for f in facturas.pendientes(con)]
    izq, der = st.columns([3, 2])
    with izq:
        st.subheader("Facturas por consolidar")
        if not pend:
            st.info("No hay facturas pendientes.")
            fsel = None
        else:
            fsel = st.selectbox("Factura", [f["id"] for f in pend], key="cf",
                                format_func=lambda i: next(f"{f['emitida']:%d/%m} · {f['cliente']} · {f['numero']} · ${f['neto']:,.2f}"
                                                           for f in pend if f["id"] == i))
            fx = next(f for f in pend if f["id"] == fsel)
            st.write(f"**Neto:** ${fx['neto']:,.2f}  ·  **Detalle:** {fx['detalle'] or '—'}")
    with der:
        st.subheader("Stock entregado")
        prods = consulta("""SELECT producto, SUM(saldo) AS saldo FROM v_stock_saldo
                            WHERE es_prueba = ? AND saldo > 0 GROUP BY producto ORDER BY producto""")
        if prods.empty:
            st.info("No hay stock: cargá primero la compra.")
        base = pd.DataFrame({"producto": pd.Series(dtype="str"), "cantidad": pd.Series(dtype="float")})
        ent = st.data_editor(base, num_rows="dynamic", width='stretch', key="ent",
                             column_config={"producto": st.column_config.SelectboxColumn(
                                 "Producto", options=list(prods["producto"]) if not prods.empty else [], required=True),
                                 "cantidad": st.column_config.NumberColumn("Cantidad", min_value=0.0, step=1.0, format="%.3f")})
    salidas = [(r.producto, r.cantidad) for r in ent.itertuples() if r.producto and r.cantidad and r.cantidad > 0]
    if fsel and salidas:
        try:
            costo = s.costo_fifo(con, salidas, prueba)
            margen = s.dinero(fx["neto"]) - costo
            m = st.columns(3)
            m[0].metric("Neto de la factura", f"${s.dinero(fx['neto']):,.2f}")
            m[1].metric("Costo del stock", f"${costo:,.2f}")
            m[2].metric("Margen", f"${margen:,.2f}", f"{margen / s.dinero(fx['neto']) * 100:,.1f}%" if fx["neto"] else None)
            if st.button("Consolidar venta", type="primary"):
                accion("Venta consolidada.", s.consolidar_factura, fsel, salidas, prueba)
        except s.ErrorRegla as e:
            st.error(str(e))
    if fsel and st.button("Esta factura no lleva hardware (descartar)"):
        accion("Factura descartada.", facturas.descartar, fsel)
    st.subheader("Ventas consolidadas")
    st.dataframe(consulta("""SELECT id, fecha, cliente, neto, costo_directo, costo_stock, margen, margen_pct, consolidada_por
                             FROM v_margen_venta WHERE es_prueba = ? AND consolidada_el IS NOT NULL ORDER BY fecha DESC"""),
                 width='stretch', hide_index=True)

# ---------------------------------------------------------------- Alertas / Auditoría
with tabs[3]:
    al = consulta("SELECT alerta, registro, tabla, monto, dias, detalle FROM v_alertas WHERE es_prueba = ? ORDER BY dias DESC")
    if al.empty:
        st.success("Todo cierra: no hay alertas.")
    else:
        st.dataframe(al.groupby("alerta").size().rename("cantidad").reset_index(), hide_index=True)
        st.dataframe(al, width='stretch', hide_index=True)

with tabs[4]:
    st.dataframe(con.df("SELECT ts, usuario, accion, tabla, registro_id, detalle FROM auditoria ORDER BY ts DESC LIMIT 300"),
                 width='stretch', hide_index=True)
