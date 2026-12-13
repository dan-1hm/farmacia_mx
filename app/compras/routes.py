from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from flask import abort, flash, g, redirect, render_template, request, url_for

from app.compras import compras_bp
from app.db import execute, query_all, query_one, transaction
from app.inventario.services import generar_folio
from app.utils.auditoria import registrar_bitacora
from app.utils.permisos import (
    login_required,
    requiere_sucursal_activa,
    roles_requeridos,
    validar_acceso_sucursal,
)

Q2 = Decimal("0.01")
CONTROLES_CONTROLADOS = ("CONTROLADO_G1", "CONTROLADO_G2", "CONTROLADO_G3")
FORMAS_PAGO_CXP = ("EFECTIVO", "TRANSFERENCIA", "CHEQUE", "TARJETA")


@compras_bp.before_request
def bloquear_cajero_en_compras():
    if g.get("user") and g.user.get("rol_clave") == "CAJERO":
        abort(403)


def _parse_decimal(valor_raw):
    try:
        return Decimal(str(valor_raw).strip()).quantize(Q2, rounding=ROUND_HALF_UP)
    except (InvalidOperation, AttributeError, ValueError):
        return None


def _parse_fecha(valor_raw: str):
    try:
        return datetime.strptime(valor_raw.strip(), "%Y-%m-%d").date()
    except (ValueError, AttributeError):
        return None


def _es_matriz_admin() -> bool:
    return bool(
        g.user
        and g.user.get("rol_clave") in ("DUENO", "ADMIN_GENERAL")
        and g.user.get("acceso_todas_sucursales")
    )


def _saldo_producto_sucursal(conn, sucursal_id: int, producto_id: int) -> int:
    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT COALESCE(SUM(cantidad_actual), 0) AS saldo
            FROM lotes
            WHERE sucursal_id = %s AND producto_id = %s
              AND activo = 1 AND fecha_caducidad >= CURDATE()
            """,
            (sucursal_id, producto_id),
        )
        row = cursor.fetchone()
    return int(row["saldo"]) if row else 0


# ----------------------------------------------------------------------------
# 1. PROVEEDORES
# ----------------------------------------------------------------------------

def _validar_proveedor_form(form, excluir_id=None):
    datos = {
        "razon_social": form.get("razon_social", "").strip(),
        "nombre_comercial": form.get("nombre_comercial", "").strip(),
        "rfc": form.get("rfc", "").strip().upper(),
        "contacto_nombre": form.get("contacto_nombre", "").strip() or None,
        "telefono": form.get("telefono", "").strip(),
        "email": form.get("email", "").strip().lower() or None,
        "dias_credito": form.get("dias_credito", "0").strip() or "0",
        "condiciones": form.get("condiciones", "").strip() or None,
    }
    errores = []

    if not datos["razon_social"]:
        errores.append("La razón social es obligatoria.")
    if not datos["nombre_comercial"]:
        errores.append("El nombre comercial es obligatorio.")
    if not datos["rfc"] or len(datos["rfc"]) > 13:
        errores.append("El RFC es obligatorio (máximo 13 caracteres).")
    if not datos["telefono"]:
        errores.append("El teléfono es obligatorio.")

    try:
        dias = int(datos["dias_credito"])
        if dias < 0 or dias > 365:
            raise ValueError
    except ValueError:
        errores.append("Los días de crédito deben estar entre 0 y 365.")
        dias = 0
    datos["dias_credito"] = dias

    if datos["rfc"]:
        if excluir_id is None:
            dup = query_one("SELECT id FROM proveedores WHERE rfc = %s LIMIT 1", (datos["rfc"],))
        else:
            dup = query_one(
                "SELECT id FROM proveedores WHERE rfc = %s AND id <> %s LIMIT 1",
                (datos["rfc"], excluir_id),
            )
        if dup is not None:
            errores.append(f"Ya existe un proveedor con el RFC '{datos['rfc']}'.")

    return datos, errores


@compras_bp.route("/proveedores", methods=["GET"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE", "ALMACEN")
def proveedores_listar():
    proveedores = query_all(
        """
        SELECT id, razon_social, nombre_comercial, rfc, contacto_nombre,
               telefono, email, dias_credito, condiciones, activo
        FROM proveedores
        ORDER BY activo DESC, nombre_comercial ASC
        """
    )
    puede_admin = g.user["rol_clave"] in ("DUENO", "ADMIN_GENERAL")
    return render_template(
        "compras/proveedores_listar.html",
        proveedores=proveedores,
        puede_admin=puede_admin,
    )


@compras_bp.route("/proveedores/nuevo", methods=["GET", "POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL")
def proveedores_nuevo():
    prov_form = {
        "razon_social": "",
        "nombre_comercial": "",
        "rfc": "",
        "contacto_nombre": "",
        "telefono": "",
        "email": "",
        "dias_credito": 15,
        "condiciones": "",
    }
    if request.method == "POST":
        datos, errores = _validar_proveedor_form(request.form)
        if errores:
            for err in errores:
                flash(err, "error")
            return render_template("compras/proveedores_form.html", modo="nuevo", proveedor=datos)

        with transaction():
            nuevo_id = execute(
                """
                INSERT INTO proveedores (
                    razon_social, nombre_comercial, rfc, contacto_nombre,
                    telefono, email, dias_credito, condiciones
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    datos["razon_social"],
                    datos["nombre_comercial"],
                    datos["rfc"],
                    datos["contacto_nombre"],
                    datos["telefono"],
                    datos["email"],
                    datos["dias_credito"],
                    datos["condiciones"],
                ),
                commit=False,
            )
            registrar_bitacora(
                modulo="COMPRAS",
                accion="CREAR_PROVEEDOR",
                entidad="proveedores",
                entidad_id=nuevo_id,
                detalle=f"Alta de proveedor {datos['nombre_comercial']} (RFC {datos['rfc']})",
                sucursal_id=g.sucursal_activa_id,
                commit=False,
            )

        flash(f"Proveedor '{datos['nombre_comercial']}' creado correctamente.", "success")
        return redirect(url_for("compras.proveedores_listar"))

    return render_template("compras/proveedores_form.html", modo="nuevo", proveedor=prov_form)


@compras_bp.route("/proveedores/<int:proveedor_id>/editar", methods=["GET", "POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL")
def proveedores_editar(proveedor_id: int):
    proveedor = query_one(
        """
        SELECT id, razon_social, nombre_comercial, rfc, contacto_nombre,
               telefono, email, dias_credito, condiciones, activo
        FROM proveedores
        WHERE id = %s
        LIMIT 1
        """,
        (proveedor_id,),
    )
    if proveedor is None:
        abort(404)

    if request.method == "POST":
        datos, errores = _validar_proveedor_form(request.form, excluir_id=proveedor_id)
        if errores:
            for err in errores:
                flash(err, "error")
            datos["id"] = proveedor_id
            return render_template("compras/proveedores_form.html", modo="editar", proveedor=datos)

        with transaction():
            execute(
                """
                UPDATE proveedores
                SET
                    razon_social = %s,
                    nombre_comercial = %s,
                    rfc = %s,
                    contacto_nombre = %s,
                    telefono = %s,
                    email = %s,
                    dias_credito = %s,
                    condiciones = %s
                WHERE id = %s
                """,
                (
                    datos["razon_social"],
                    datos["nombre_comercial"],
                    datos["rfc"],
                    datos["contacto_nombre"],
                    datos["telefono"],
                    datos["email"],
                    datos["dias_credito"],
                    datos["condiciones"],
                    proveedor_id,
                ),
                commit=False,
            )
            registrar_bitacora(
                modulo="COMPRAS",
                accion="EDITAR_PROVEEDOR",
                entidad="proveedores",
                entidad_id=proveedor_id,
                detalle=f"Actualización de proveedor {datos['nombre_comercial']} (RFC {datos['rfc']})",
                sucursal_id=g.sucursal_activa_id,
                commit=False,
            )

        flash(f"Proveedor '{datos['nombre_comercial']}' actualizado correctamente.", "success")
        return redirect(url_for("compras.proveedores_listar"))

    return render_template("compras/proveedores_form.html", modo="editar", proveedor=proveedor)


@compras_bp.route("/proveedores/<int:proveedor_id>/toggle", methods=["POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL")
def proveedores_toggle(proveedor_id: int):
    prov = query_one(
        "SELECT id, nombre_comercial, activo FROM proveedores WHERE id = %s LIMIT 1",
        (proveedor_id,),
    )
    if prov is None:
        abort(404)

    nuevo_estado = 0 if prov["activo"] else 1
    accion = "ACTIVAR_PROVEEDOR" if nuevo_estado == 1 else "DESACTIVAR_PROVEEDOR"
    etiqueta = "activado" if nuevo_estado == 1 else "desactivado"

    with transaction():
        execute(
            "UPDATE proveedores SET activo = %s WHERE id = %s",
            (nuevo_estado, proveedor_id),
            commit=False,
        )
        registrar_bitacora(
            modulo="COMPRAS",
            accion=accion,
            entidad="proveedores",
            entidad_id=proveedor_id,
            detalle=f"Proveedor '{prov['nombre_comercial']}' {etiqueta}",
            sucursal_id=g.sucursal_activa_id,
            commit=False,
        )

    flash(f"Proveedor '{prov['nombre_comercial']}' {etiqueta} correctamente.", "success")
    return redirect(url_for("compras.proveedores_listar"))


# ----------------------------------------------------------------------------
# 2. SUGERENCIA DE PEDIDO (CON DETECCION DE EXCESO EN OTRAS SUCURSALES)
# ----------------------------------------------------------------------------

@compras_bp.route("/sugerencia", methods=["GET"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE", "ALMACEN")
def sugerencia():
    es_matriz = _es_matriz_admin()
    sucursal_obj_id = g.sucursal_activa_id
    sucursal_raw = request.args.get("sucursal_id", "").strip()

    if sucursal_raw:
        if es_matriz:
            try:
                sucursal_obj_id = int(sucursal_raw)
            except ValueError:
                sucursal_obj_id = g.sucursal_activa_id
        else:
            validar_acceso_sucursal(sucursal_raw)

    sucursal_objetivo = query_one(
        "SELECT id, clave, nombre FROM sucursales WHERE id = %s AND activa = 1 LIMIT 1",
        (sucursal_obj_id,),
    )
    if sucursal_objetivo is None:
        sucursal_objetivo = g.sucursal_activa
        sucursal_obj_id = g.sucursal_activa_id

    candidatos = query_all(
        """
        SELECT
            ve.producto_id,
            ve.codigo_barras,
            ve.nombre_comercial,
            ve.sustancia_activa,
            ve.concentracion,
            ve.stock_disponible,
            ve.stock_minimo,
            p.precio_compra_base,
            COALESCE(rot.ventas_30d, 0) AS ventas_30d
        FROM v_existencias_por_sucursal ve
        INNER JOIN productos p ON p.id = ve.producto_id
        LEFT JOIN (
            SELECT
                vd.producto_id,
                SUM(vd.cantidad - vd.cantidad_devuelta) AS ventas_30d
            FROM ventas_detalle vd
            INNER JOIN ventas v ON v.id = vd.venta_id
            WHERE v.sucursal_id = %s
              AND v.estado <> 'CANCELADA'
              AND v.fecha >= DATE_SUB(NOW(), INTERVAL 30 DAY)
            GROUP BY vd.producto_id
        ) rot ON rot.producto_id = ve.producto_id
        WHERE ve.sucursal_id = %s
          AND (
              ve.stock_disponible <= ve.stock_minimo
              OR (COALESCE(rot.ventas_30d, 0) > 0 AND ve.stock_disponible < COALESCE(rot.ventas_30d, 0))
          )
        ORDER BY ve.stock_disponible ASC, COALESCE(rot.ventas_30d, 0) DESC, ve.nombre_comercial ASC
        """,
        (sucursal_obj_id, sucursal_obj_id),
    )

    excesos_raw = query_all(
        """
        SELECT
            producto_id,
            sucursal_id,
            sucursal_clave,
            sucursal_nombre,
            stock_disponible,
            stock_minimo
        FROM v_existencias_por_sucursal
        WHERE sucursal_id <> %s
          AND stock_disponible > (stock_minimo * 2)
        ORDER BY stock_disponible DESC
        """,
        (sucursal_obj_id,),
    )

    mapa_excesos: dict[int, list[dict]] = {}
    for ex in excesos_raw:
        pid = ex["producto_id"]
        ex["excedente"] = int(ex["stock_disponible"]) - (int(ex["stock_minimo"]) * 2)
        mapa_excesos.setdefault(pid, []).append(ex)

    sugerencias = []
    for item in candidatos:
        stock_disp = int(item["stock_disponible"])
        stock_min = int(item["stock_minimo"])
        ventas_30d = int(item["ventas_30d"])
        meta_stock = max(stock_min * 2, ventas_30d)
        cantidad_sugerida = max(1, meta_stock - stock_disp)

        excesos = mapa_excesos.get(item["producto_id"], [])
        if excesos:
            accion = "TRASPASO"
        else:
            accion = "COMPRAR"

        sugerencias.append(
            {
                **item,
                "stock_disponible": stock_disp,
                "stock_minimo": stock_min,
                "ventas_30d": ventas_30d,
                "cantidad_sugerida": cantidad_sugerida,
                "accion_sugerida": accion,
                "sucursales_exceso": excesos,
            }
        )

    sucursales = (
        query_all("SELECT id, clave, nombre FROM sucursales WHERE activa = 1 ORDER BY es_matriz DESC, id ASC")
        if es_matriz
        else []
    )

    return render_template(
        "compras/sugerencia.html",
        sugerencias=sugerencias,
        sucursal_objetivo=sucursal_objetivo,
        sucursales=sucursales,
        es_matriz=es_matriz,
    )


# ----------------------------------------------------------------------------
# 3. ORDENES DE COMPRA (DIRECTA Y CENTRALIZADA CON REPARTO)
# ----------------------------------------------------------------------------

@compras_bp.route("/ordenes", methods=["GET"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE", "ALMACEN")
def ordenes_listar():
    es_matriz = _es_matriz_admin()
    estado = request.args.get("estado", "").strip()
    proveedor_raw = request.args.get("proveedor_id", "").strip()

    filtros = []
    params = []

    if not es_matriz:
        filtros.append(
            "(oc.sucursal_id = %s OR EXISTS ("
            "SELECT 1 FROM ordenes_compra_detalle ocd "
            "WHERE ocd.orden_compra_id = oc.id AND ocd.sucursal_destino_id = %s))"
        )
        params.extend([g.sucursal_activa_id, g.sucursal_activa_id])

    if estado in ("BORRADOR", "ENVIADA", "PARCIAL", "RECIBIDA", "CANCELADA"):
        filtros.append("oc.estado = %s")
        params.append(estado)
    else:
        estado = ""

    proveedor_id = None
    if proveedor_raw:
        try:
            proveedor_id = int(proveedor_raw)
            filtros.append("oc.proveedor_id = %s")
            params.append(proveedor_id)
        except ValueError:
            proveedor_id = None

    where_clause = f"WHERE {' AND '.join(filtros)}" if filtros else ""

    ordenes = query_all(
        f"""
        SELECT
            oc.id,
            oc.folio,
            oc.sucursal_id,
            oc.es_centralizada,
            oc.estado,
            oc.subtotal,
            oc.iva,
            oc.total,
            oc.fecha_emision,
            oc.fecha_esperada,
            s.clave AS sucursal_clave,
            p.nombre_comercial AS proveedor_nombre,
            u.username AS creador_username
        FROM ordenes_compra oc
        INNER JOIN sucursales s ON s.id = oc.sucursal_id
        INNER JOIN proveedores p ON p.id = oc.proveedor_id
        INNER JOIN usuarios u ON u.id = oc.creado_por_id
        {where_clause}
        ORDER BY oc.fecha_emision DESC, oc.id DESC
        LIMIT 150
        """,
        tuple(params),
    )

    proveedores = query_all(
        "SELECT id, nombre_comercial FROM proveedores WHERE activo = 1 ORDER BY nombre_comercial ASC"
    )

    return render_template(
        "compras/ordenes_listar.html",
        ordenes=ordenes,
        proveedores=proveedores,
        estado=estado,
        proveedor_id=proveedor_id,
        es_matriz=es_matriz,
    )


@compras_bp.route("/ordenes/nueva", methods=["GET", "POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE", "ALMACEN")
def ordenes_nueva():
    es_matriz = _es_matriz_admin()
    proveedores = query_all(
        "SELECT id, nombre_comercial, dias_credito FROM proveedores WHERE activo = 1 ORDER BY nombre_comercial ASC"
    )
    productos = query_all(
        """
        SELECT id, codigo_barras, nombre_comercial, concentracion, precio_compra_base, tasa_iva
        FROM productos
        WHERE activo = 1
        ORDER BY nombre_comercial ASC
        """
    )
    sucursales = (
        query_all("SELECT id, clave, nombre FROM sucursales WHERE activa = 1 ORDER BY es_matriz DESC, id ASC")
        if es_matriz
        else [g.sucursal_activa]
    )

    if request.method == "POST":
        proveedor_raw = request.form.get("proveedor_id", "").strip()
        es_centralizada_req = request.form.get("es_centralizada") in ("1", "on", "true")
        fecha_esperada_raw = request.form.get("fecha_esperada", "").strip()
        observaciones = request.form.get("observaciones", "").strip() or None
        estado_inicial = request.form.get("estado_inicial", "BORRADOR").strip().upper()
        if estado_inicial not in ("BORRADOR", "ENVIADA"):
            estado_inicial = "BORRADOR"

        # Solo DUENO y ADMIN_GENERAL pueden crear OC centralizadas con reparto
        if es_centralizada_req and not es_matriz:
            abort(403)

        es_centralizada = 1 if (es_centralizada_req and es_matriz) else 0

        try:
            proveedor_id = int(proveedor_raw)
        except ValueError:
            proveedor_id = None
        proveedor = (
            query_one(
                "SELECT id, nombre_comercial FROM proveedores WHERE id = %s AND activo = 1 LIMIT 1",
                (proveedor_id,),
            )
            if proveedor_id is not None
            else None
        )
        if proveedor is None:
            flash("Selecciona un proveedor activo válido.", "error")
            return redirect(url_for("compras.ordenes_nueva"))

        fecha_esperada = _parse_fecha(fecha_esperada_raw) if fecha_esperada_raw else None

        productos_ids = request.form.getlist("producto_id")
        destinos_ids = request.form.getlist("sucursal_destino_id")
        cantidades = request.form.getlist("cantidad_pedida")
        costos = request.form.getlist("costo_unitario")

        lineas = []
        for idx in range(len(productos_ids)):
            pid_raw = productos_ids[idx].strip()
            if not pid_raw:
                continue
            try:
                pid = int(pid_raw)
                cant = int(cantidades[idx].strip())
                if cant <= 0:
                    raise ValueError
            except (IndexError, ValueError):
                flash(f"Producto o cantidad inválida en la partida #{idx + 1}.", "error")
                return redirect(url_for("compras.ordenes_nueva"))

            costo_dec = _parse_decimal(costos[idx] if idx < len(costos) else "")
            if costo_dec is None or costo_dec < Decimal("0.00"):
                flash(f"Costo unitario inválido en la partida #{idx + 1}.", "error")
                return redirect(url_for("compras.ordenes_nueva"))

            if es_centralizada:
                try:
                    dest_id = int(destinos_ids[idx].strip())
                except (IndexError, ValueError):
                    flash(f"Sucursal destino inválida en la partida #{idx + 1}.", "error")
                    return redirect(url_for("compras.ordenes_nueva"))
                if not query_one("SELECT id FROM sucursales WHERE id = %s AND activa = 1", (dest_id,)):
                    flash(f"La sucursal destino de la partida #{idx + 1} no está activa.", "error")
                    return redirect(url_for("compras.ordenes_nueva"))
            else:
                if idx < len(destinos_ids) and destinos_ids[idx].strip():
                    validar_acceso_sucursal(destinos_ids[idx].strip())
                    if int(destinos_ids[idx].strip()) != g.sucursal_activa_id:
                        abort(403)
                dest_id = g.sucursal_activa_id

            prod = query_one(
                "SELECT id, tasa_iva FROM productos WHERE id = %s AND activo = 1 LIMIT 1",
                (pid,),
            )
            if prod is None:
                flash(f"El producto de la partida #{idx + 1} no existe o está inactivo.", "error")
                return redirect(url_for("compras.ordenes_nueva"))

            lineas.append(
                {
                    "producto_id": pid,
                    "sucursal_destino_id": dest_id,
                    "cantidad_pedida": cant,
                    "costo_unitario": costo_dec,
                    "tasa_iva": prod["tasa_iva"],
                }
            )

        if not lineas:
            flash("Agrega al menos una partida válida a la orden de compra.", "error")
            return redirect(url_for("compras.ordenes_nueva"))

        subtotal = Decimal("0.00")
        iva = Decimal("0.00")
        for l in lineas:
            imp = (l["costo_unitario"] * Decimal(l["cantidad_pedida"])).quantize(
                Q2, rounding=ROUND_HALF_UP
            )
            iva_l = (imp * l["tasa_iva"] / Decimal("100")).quantize(Q2, rounding=ROUND_HALF_UP)
            subtotal += imp
            iva += iva_l
        total = (subtotal + iva).quantize(Q2, rounding=ROUND_HALF_UP)

        with transaction() as conn:
            folio = generar_folio(g.sucursal_activa_id, "ORDEN_COMPRA", conn=conn)
            orden_id = execute(
                """
                INSERT INTO ordenes_compra (
                    folio, sucursal_id, proveedor_id, es_centralizada,
                    estado, subtotal, iva, total, observaciones,
                    creado_por_id, fecha_esperada
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    folio,
                    g.sucursal_activa_id,
                    proveedor_id,
                    es_centralizada,
                    estado_inicial,
                    subtotal,
                    iva,
                    total,
                    observaciones,
                    g.user["id"],
                    fecha_esperada,
                ),
                commit=False,
            )

            for l in lineas:
                execute(
                    """
                    INSERT INTO ordenes_compra_detalle (
                        orden_compra_id, producto_id, sucursal_destino_id,
                        cantidad_pedida, costo_unitario, tasa_iva
                    ) VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        orden_id,
                        l["producto_id"],
                        l["sucursal_destino_id"],
                        l["cantidad_pedida"],
                        l["costo_unitario"],
                        l["tasa_iva"],
                    ),
                    commit=False,
                )

            registrar_bitacora(
                modulo="COMPRAS",
                accion="CREAR_ORDEN_COMPRA",
                entidad="ordenes_compra",
                entidad_id=orden_id,
                detalle=(
                    f"OC {folio} ({'CENTRALIZADA' if es_centralizada else 'DIRECTA'}) "
                    f"con {proveedor['nombre_comercial']} por ${total:.2f} ({len(lineas)} partidas)"
                ),
                sucursal_id=g.sucursal_activa_id,
                commit=False,
            )

        flash(f"Orden de compra {folio} creada ({estado_inicial}) por ${total:.2f}.", "success")
        return redirect(url_for("compras.ordenes_detalle", orden_id=orden_id))

    prefill_producto_id = request.args.get("producto_id", "")
    prefill_cantidad = request.args.get("cantidad", "10")
    return render_template(
        "compras/ordenes_nueva.html",
        proveedores=proveedores,
        productos=productos,
        sucursales=sucursales,
        es_matriz=es_matriz,
        prefill_producto_id=prefill_producto_id,
        prefill_cantidad=prefill_cantidad,
    )


@compras_bp.route("/ordenes/<int:orden_id>", methods=["GET"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE", "ALMACEN")
def ordenes_detalle(orden_id: int):
    es_matriz = _es_matriz_admin()
    orden = query_one(
        """
        SELECT
            oc.*,
            s.clave AS sucursal_clave,
            s.nombre AS sucursal_nombre,
            p.nombre_comercial AS proveedor_nombre,
            p.rfc AS proveedor_rfc,
            p.dias_credito AS proveedor_dias_credito,
            u.nombre_completo AS creador_nombre
        FROM ordenes_compra oc
        INNER JOIN sucursales s ON s.id = oc.sucursal_id
        INNER JOIN proveedores p ON p.id = oc.proveedor_id
        INNER JOIN usuarios u ON u.id = oc.creado_por_id
        WHERE oc.id = %s
        LIMIT 1
        """,
        (orden_id,),
    )
    if orden is None:
        abort(404)

    detalles_todos = query_all(
        """
        SELECT
            ocd.id,
            ocd.producto_id,
            ocd.sucursal_destino_id,
            ocd.cantidad_pedida,
            ocd.cantidad_recibida,
            (ocd.cantidad_pedida - ocd.cantidad_recibida) AS pendiente,
            ocd.costo_unitario,
            ocd.tasa_iva,
            p.codigo_barras,
            p.nombre_comercial,
            s.clave AS sucursal_destino_clave,
            s.nombre AS sucursal_destino_nombre
        FROM ordenes_compra_detalle ocd
        INNER JOIN productos p ON p.id = ocd.producto_id
        INNER JOIN sucursales s ON s.id = ocd.sucursal_destino_id
        WHERE ocd.orden_compra_id = %s
        ORDER BY ocd.sucursal_destino_id ASC, ocd.id ASC
        """,
        (orden_id,),
    )

    if not es_matriz:
        tiene_partidas_propias = any(
            d["sucursal_destino_id"] == g.sucursal_activa_id for d in detalles_todos
        )
        if orden["sucursal_id"] != g.sucursal_activa_id and not tiene_partidas_propias:
            abort(403)
        detalles = [d for d in detalles_todos if d["sucursal_destino_id"] == g.sucursal_activa_id]
    else:
        detalles = detalles_todos

    pendientes_sucursal_activa = any(
        d["sucursal_destino_id"] == g.sucursal_activa_id and d["pendiente"] > 0
        for d in detalles
    )

    recepciones = query_all(
        """
        SELECT
            rc.id, rc.folio, rc.numero_factura, rc.fecha_recepcion,
            s.clave AS sucursal_clave, u.username
        FROM recepciones_compra rc
        INNER JOIN sucursales s ON s.id = rc.sucursal_id
        INNER JOIN usuarios u ON u.id = rc.recibido_por_id
        WHERE rc.orden_compra_id = %s
        ORDER BY rc.fecha_recepcion DESC
        """,
        (orden_id,),
    )
    if not es_matriz:
        recepciones = [r for r in recepciones if r["sucursal_clave"] == g.sucursal_activa["clave"]]

    puede_cambiar_estado = es_matriz or (
        not orden["es_centralizada"] and orden["sucursal_id"] == g.sucursal_activa_id
    )

    return render_template(
        "compras/ordenes_detalle.html",
        orden=orden,
        detalles=detalles,
        recepciones=recepciones,
        pendientes_sucursal_activa=pendientes_sucursal_activa,
        puede_cambiar_estado=puede_cambiar_estado,
    )


@compras_bp.route("/ordenes/<int:orden_id>/estado", methods=["POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE", "ALMACEN")
def ordenes_cambiar_estado(orden_id: int):
    es_matriz = _es_matriz_admin()
    nuevo_estado = request.form.get("estado", "").strip().upper()
    if nuevo_estado not in ("ENVIADA", "CANCELADA"):
        flash("Transición de estado no permitida.", "error")
        return redirect(url_for("compras.ordenes_detalle", orden_id=orden_id))

    with transaction() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT id, folio, sucursal_id, es_centralizada, estado FROM ordenes_compra WHERE id = %s FOR UPDATE",
                (orden_id,),
            )
            orden = cursor.fetchone()

        if orden is None:
            abort(404)

        if not es_matriz:
            if orden["es_centralizada"] or orden["sucursal_id"] != g.sucursal_activa_id:
                abort(403)

        if nuevo_estado == "ENVIADA" and orden["estado"] != "BORRADOR":
            flash("Solo las órdenes en BORRADOR pueden marcarse como ENVIADA.", "error")
            return redirect(url_for("compras.ordenes_detalle", orden_id=orden_id))

        if nuevo_estado == "CANCELADA":
            if orden["estado"] not in ("BORRADOR", "ENVIADA"):
                flash("No se puede cancelar una orden con recepciones o ya cerrada.", "error")
                return redirect(url_for("compras.ordenes_detalle", orden_id=orden_id))
            recibido = query_one(
                "SELECT COALESCE(SUM(cantidad_recibida), 0) AS total_rec FROM ordenes_compra_detalle WHERE orden_compra_id = %s",
                (orden_id,),
            )
            if recibido and int(recibido["total_rec"]) > 0:
                flash("No se puede cancelar una orden que ya tiene unidades recibidas.", "error")
                return redirect(url_for("compras.ordenes_detalle", orden_id=orden_id))

        execute(
            "UPDATE ordenes_compra SET estado = %s WHERE id = %s",
            (nuevo_estado, orden_id),
            commit=False,
        )
        registrar_bitacora(
            modulo="COMPRAS",
            accion="CAMBIO_ESTADO_OC",
            entidad="ordenes_compra",
            entidad_id=orden_id,
            detalle=f"OC {orden['folio']} cambió de {orden['estado']} a {nuevo_estado}",
            sucursal_id=g.sucursal_activa_id,
            commit=False,
        )

    flash(f"Orden {orden['folio']} actualizada a {nuevo_estado}.", "success")
    return redirect(url_for("compras.ordenes_detalle", orden_id=orden_id))


# ----------------------------------------------------------------------------
# 4. RECEPCION DE MERCANCIA (CON AISLAMIENTO ESTRICTO POR SUCURSAL DESTINO)
# ----------------------------------------------------------------------------

@compras_bp.route("/ordenes/<int:orden_id>/recibir", methods=["GET", "POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE", "ALMACEN")
def ordenes_recibir(orden_id: int):
    orden = query_one(
        """
        SELECT
            oc.*,
            p.nombre_comercial AS proveedor_nombre,
            p.dias_credito AS proveedor_dias_credito
        FROM ordenes_compra oc
        INNER JOIN proveedores p ON p.id = oc.proveedor_id
        WHERE oc.id = %s
        LIMIT 1
        """,
        (orden_id,),
    )
    if orden is None:
        abort(404)

    if orden["estado"] not in ("ENVIADA", "PARCIAL"):
        flash("Solo se puede recibir mercancía de órdenes en estado ENVIADA o PARCIAL.", "error")
        return redirect(url_for("compras.ordenes_detalle", orden_id=orden_id))

    partidas_sucursal = query_all(
        """
        SELECT
            ocd.id,
            ocd.producto_id,
            ocd.sucursal_destino_id,
            ocd.cantidad_pedida,
            ocd.cantidad_recibida,
            (ocd.cantidad_pedida - ocd.cantidad_recibida) AS pendiente,
            ocd.costo_unitario,
            ocd.tasa_iva,
            p.codigo_barras,
            p.nombre_comercial,
            p.control_sanitario
        FROM ordenes_compra_detalle ocd
        INNER JOIN productos p ON p.id = ocd.producto_id
        WHERE ocd.orden_compra_id = %s
          AND ocd.sucursal_destino_id = %s
          AND ocd.cantidad_pedida > ocd.cantidad_recibida
        ORDER BY ocd.id ASC
        """,
        (orden_id, g.sucursal_activa_id),
    )

    if request.method == "GET":
        if not partidas_sucursal and not _es_matriz_admin():
            abort(403)
        return render_template(
            "compras/recibir.html",
            orden=orden,
            partidas=partidas_sucursal,
            min_date=date.today().isoformat(),
        )

    # POST: validar TODAS las partidas enviadas (incluyendo deteccion de manipulacion de otra sucursal)
    numero_factura = request.form.get("numero_factura", "").strip() or None
    observaciones = request.form.get("observaciones", "").strip() or None

    partidas_enviadas = []
    for key, val in request.form.items():
        if not key.startswith("cantidad_"):
            continue
        val_str = val.strip()
        if val_str == "" or val_str == "0":
            continue
        try:
            ocd_id = int(key.replace("cantidad_", "", 1))
            cant = int(val_str)
            if cant <= 0:
                raise ValueError
        except ValueError:
            flash("Cantidad inválida en recepción.", "error")
            return redirect(url_for("compras.ordenes_recibir", orden_id=orden_id))

        num_lote = request.form.get(f"numero_lote_{ocd_id}", "").strip().upper()
        fecha_cad_raw = request.form.get(f"fecha_caducidad_{ocd_id}", "").strip()
        costo_raw = request.form.get(f"costo_unitario_{ocd_id}", "").strip()

        partidas_enviadas.append((ocd_id, cant, num_lote, fecha_cad_raw, costo_raw))

    if not partidas_enviadas:
        flash("Captura al menos una partida con cantidad mayor a 0 para recibir.", "error")
        return redirect(url_for("compras.ordenes_recibir", orden_id=orden_id))

    with transaction() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT id, folio, proveedor_id, estado FROM ordenes_compra WHERE id = %s FOR UPDATE",
                (orden_id,),
            )
            oc_locked = cursor.fetchone()

        if oc_locked is None or oc_locked["estado"] not in ("ENVIADA", "PARCIAL"):
            flash("La orden ya no admite recepciones.", "error")
            return redirect(url_for("compras.ordenes_detalle", orden_id=orden_id))

        partidas_validadas = []
        for ocd_id, cant, num_lote, fecha_cad_raw, costo_raw in partidas_enviadas:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT
                        ocd.id, ocd.orden_compra_id, ocd.producto_id, ocd.sucursal_destino_id,
                        ocd.cantidad_pedida, ocd.cantidad_recibida, ocd.costo_unitario, ocd.tasa_iva,
                        p.nombre_comercial, p.control_sanitario
                    FROM ordenes_compra_detalle ocd
                    INNER JOIN productos p ON p.id = ocd.producto_id
                    WHERE ocd.id = %s
                    FOR UPDATE
                    """,
                    (ocd_id,),
                )
                det = cursor.fetchone()

            if det is None or det["orden_compra_id"] != orden_id:
                abort(404)

            # Aislamiento estricto: solo puede recibir partidas cuya sucursal_destino sea su sucursal activa
            validar_acceso_sucursal(det["sucursal_destino_id"])
            if det["sucursal_destino_id"] != g.sucursal_activa_id:
                abort(403)

            pendiente = int(det["cantidad_pedida"]) - int(det["cantidad_recibida"])
            if cant > pendiente:
                flash(
                    f"La cantidad recibida ({cant}) de '{det['nombre_comercial']}' "
                    f"supera lo pendiente ({pendiente}).",
                    "error",
                )
                return redirect(url_for("compras.ordenes_recibir", orden_id=orden_id))

            if not num_lote or len(num_lote) > 60:
                flash(f"Ingresa un número de lote válido para '{det['nombre_comercial']}'.", "error")
                return redirect(url_for("compras.ordenes_recibir", orden_id=orden_id))

            fecha_cad = _parse_fecha(fecha_cad_raw)
            if fecha_cad is None or fecha_cad <= date.today():
                flash(
                    f"La fecha de caducidad para '{det['nombre_comercial']}' debe ser una fecha futura.",
                    "error",
                )
                return redirect(url_for("compras.ordenes_recibir", orden_id=orden_id))

            costo_dec = _parse_decimal(costo_raw) if costo_raw else det["costo_unitario"]
            if costo_dec is None or costo_dec < Decimal("0.00"):
                flash(f"Costo unitario inválido para '{det['nombre_comercial']}'.", "error")
                return redirect(url_for("compras.ordenes_recibir", orden_id=orden_id))

            partidas_validadas.append((det, cant, num_lote, fecha_cad, costo_dec))

        folio_rec = generar_folio(g.sucursal_activa_id, "RECEPCION", conn=conn)
        recepcion_id = execute(
            """
            INSERT INTO recepciones_compra (
                folio, orden_compra_id, sucursal_id, numero_factura,
                recibido_por_id, observaciones
            ) VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                folio_rec,
                orden_id,
                g.sucursal_activa_id,
                numero_factura,
                g.user["id"],
                observaciones,
            ),
            commit=False,
        )

        # Responsable sanitario de la sucursal para libro_controlados
        farma_sucursal = query_one(
            """
            SELECT u.id
            FROM usuarios u
            INNER JOIN roles r ON r.id = u.rol_id
            WHERE u.sucursal_id = %s AND r.clave = 'FARMACEUTICO' AND u.activo = 1
            LIMIT 1
            """,
            (g.sucursal_activa_id,),
        )
        responsable_controlados_id = farma_sucursal["id"] if farma_sucursal else g.user["id"]

        monto_recepcion = Decimal("0.00")

        for det, cant, num_lote, fecha_cad, costo_dec in partidas_validadas:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, fecha_caducidad, cantidad_actual
                    FROM lotes
                    WHERE sucursal_id = %s AND producto_id = %s AND numero_lote = %s
                    FOR UPDATE
                    """,
                    (g.sucursal_activa_id, det["producto_id"], num_lote),
                )
                lote_ex = cursor.fetchone()

            if lote_ex is not None:
                lote_id = lote_ex["id"]
                stock_ant = int(lote_ex["cantidad_actual"])
                stock_nvo = stock_ant + cant
                execute(
                    """
                    UPDATE lotes
                    SET
                        cantidad_inicial = cantidad_inicial + %s,
                        cantidad_actual = %s,
                        costo_unitario = %s,
                        activo = 1
                    WHERE id = %s
                    """,
                    (cant, stock_nvo, costo_dec, lote_id),
                    commit=False,
                )
            else:
                stock_ant = 0
                stock_nvo = cant
                lote_id = execute(
                    """
                    INSERT INTO lotes (
                        sucursal_id, producto_id, numero_lote, fecha_caducidad,
                        cantidad_inicial, cantidad_actual, costo_unitario
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        g.sucursal_activa_id,
                        det["producto_id"],
                        num_lote,
                        fecha_cad,
                        cant,
                        cant,
                        costo_dec,
                    ),
                    commit=False,
                )

            execute(
                """
                INSERT INTO recepciones_compra_detalle (
                    recepcion_id, producto_id, lote_id, cantidad, costo_unitario
                ) VALUES (%s, %s, %s, %s, %s)
                """,
                (recepcion_id, det["producto_id"], lote_id, cant, costo_dec),
                commit=False,
            )

            execute(
                """
                INSERT INTO movimientos_inventario (
                    sucursal_id, lote_id, producto_id, tipo, cantidad,
                    stock_anterior, stock_nuevo, costo_unitario,
                    referencia_tipo, referencia_id, motivo, usuario_id
                ) VALUES (%s, %s, %s, 'ENTRADA_COMPRA', %s, %s, %s, %s, 'RECEPCION', %s, %s, %s)
                """,
                (
                    g.sucursal_activa_id,
                    lote_id,
                    det["producto_id"],
                    cant,
                    stock_ant,
                    stock_nvo,
                    costo_dec,
                    recepcion_id,
                    f"Recepción {folio_rec} de OC {oc_locked['folio']}",
                    g.user["id"],
                ),
                commit=False,
            )

            if det["control_sanitario"] in CONTROLES_CONTROLADOS:
                saldo_resultante = _saldo_producto_sucursal(
                    conn, g.sucursal_activa_id, det["producto_id"]
                )
                saldo_anterior = max(0, saldo_resultante - cant)
                execute(
                    """
                    INSERT INTO libro_controlados (
                        sucursal_id, producto_id, lote_id, tipo_movimiento,
                        cantidad, saldo_anterior, saldo_resultante,
                        responsable_sanitario_id, observaciones
                    ) VALUES (%s, %s, %s, 'ENTRADA_COMPRA', %s, %s, %s, %s, %s)
                    """,
                    (
                        g.sucursal_activa_id,
                        det["producto_id"],
                        lote_id,
                        cant,
                        saldo_anterior,
                        saldo_resultante,
                        responsable_controlados_id,
                        f"Recepción {folio_rec} / OC {oc_locked['folio']} / Fact. {numero_factura or '-'}",
                    ),
                    commit=False,
                )

            execute(
                "UPDATE ordenes_compra_detalle SET cantidad_recibida = cantidad_recibida + %s WHERE id = %s",
                (cant, det["id"]),
                commit=False,
            )

            imp_linea = (costo_dec * Decimal(cant)).quantize(Q2, rounding=ROUND_HALF_UP)
            iva_linea = (imp_linea * det["tasa_iva"] / Decimal("100")).quantize(
                Q2, rounding=ROUND_HALF_UP
            )
            monto_recepcion = (monto_recepcion + imp_linea + iva_linea).quantize(
                Q2, rounding=ROUND_HALF_UP
            )

        # Recalcular estado global de la orden de compra
        pend_global = query_one(
            """
            SELECT SUM(CASE WHEN cantidad_recibida < cantidad_pedida THEN 1 ELSE 0 END) AS pendientes
            FROM ordenes_compra_detalle
            WHERE orden_compra_id = %s
            """,
            (orden_id,),
        )
        nuevo_estado_oc = "RECIBIDA" if (pend_global and int(pend_global["pendientes"] or 0) == 0) else "PARCIAL"
        execute(
            "UPDATE ordenes_compra SET estado = %s WHERE id = %s",
            (nuevo_estado_oc, orden_id),
            commit=False,
        )

        # Generar cuenta por pagar automaticamente
        dias_credito = int(orden["proveedor_dias_credito"] or 0)
        fecha_emision = date.today()
        fecha_vencimiento = fecha_emision + timedelta(days=dias_credito)

        cxp_id = execute(
            """
            INSERT INTO cuentas_por_pagar (
                sucursal_id, proveedor_id, recepcion_id, numero_factura,
                monto_total, saldo_pendiente, fecha_emision, fecha_vencimiento, estado
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'PENDIENTE')
            """,
            (
                g.sucursal_activa_id,
                oc_locked["proveedor_id"],
                recepcion_id,
                numero_factura,
                monto_recepcion,
                monto_recepcion,
                fecha_emision,
                fecha_vencimiento,
            ),
            commit=False,
        )

        registrar_bitacora(
            modulo="COMPRAS",
            accion="RECIBIR_COMPRA",
            entidad="recepciones_compra",
            entidad_id=recepcion_id,
            detalle=(
                f"Recepción {folio_rec} de OC {oc_locked['folio']} ({nuevo_estado_oc}) "
                f"por ${monto_recepcion:.2f}, CxP #{cxp_id} vence {fecha_vencimiento}"
            ),
            sucursal_id=g.sucursal_activa_id,
            commit=False,
        )

    flash(
        f"Recepción {folio_rec} registrada. OC ahora {nuevo_estado_oc} y CxP generada "
        f"por ${monto_recepcion:.2f} (vence {fecha_vencimiento}).",
        "success",
    )
    return redirect(url_for("compras.ordenes_detalle", orden_id=orden_id))


# ----------------------------------------------------------------------------
# 5. CUENTAS POR PAGAR (CxP)
# ----------------------------------------------------------------------------

@compras_bp.route("/cxp", methods=["GET"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE")
def cxp_listar():
    es_matriz = _es_matriz_admin()
    sucursal_filtro_raw = request.args.get("sucursal_id", "").strip()
    estado = request.args.get("estado", "").strip()

    filtros = []
    params = []
    sucursal_filtro_id = g.sucursal_activa_id

    if es_matriz:
        if sucursal_filtro_raw == "todas":
            sucursal_filtro_id = "todas"
        elif sucursal_filtro_raw:
            try:
                sucursal_filtro_id = int(sucursal_filtro_raw)
            except ValueError:
                sucursal_filtro_id = g.sucursal_activa_id
        if sucursal_filtro_id != "todas":
            filtros.append("cxp.sucursal_id = %s")
            params.append(sucursal_filtro_id)
    else:
        if sucursal_filtro_raw:
            validar_acceso_sucursal(sucursal_filtro_raw)
        filtros.append("cxp.sucursal_id = %s")
        params.append(g.sucursal_activa_id)

    if estado in ("PENDIENTE", "PARCIAL", "PAGADA", "CANCELADA"):
        filtros.append("cxp.estado = %s")
        params.append(estado)
    else:
        estado = ""

    where_clause = f"WHERE {' AND '.join(filtros)}" if filtros else ""

    cuentas = query_all(
        f"""
        SELECT
            cxp.id,
            cxp.sucursal_id,
            s.clave AS sucursal_clave,
            p.nombre_comercial AS proveedor_nombre,
            rc.folio AS recepcion_folio,
            oc.folio AS orden_folio,
            cxp.numero_factura,
            cxp.monto_total,
            cxp.saldo_pendiente,
            cxp.fecha_emision,
            cxp.fecha_vencimiento,
            cxp.estado
        FROM cuentas_por_pagar cxp
        INNER JOIN sucursales s ON s.id = cxp.sucursal_id
        INNER JOIN proveedores p ON p.id = cxp.proveedor_id
        INNER JOIN recepciones_compra rc ON rc.id = cxp.recepcion_id
        INNER JOIN ordenes_compra oc ON oc.id = rc.orden_compra_id
        {where_clause}
        ORDER BY FIELD(cxp.estado, 'PENDIENTE', 'PARCIAL', 'PAGADA', 'CANCELADA'), cxp.fecha_vencimiento ASC
        LIMIT 150
        """,
        tuple(params),
    )

    sucursales = (
        query_all("SELECT id, clave, nombre FROM sucursales ORDER BY es_matriz DESC, id ASC")
        if es_matriz
        else []
    )

    return render_template(
        "compras/cxp_listar.html",
        cuentas=cuentas,
        sucursales=sucursales,
        sucursal_filtro_id=sucursal_filtro_id,
        estado=estado,
        es_matriz=es_matriz,
        formas_pago=FORMAS_PAGO_CXP,
    )


@compras_bp.route("/cxp/<int:cxp_id>/pagar", methods=["POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE")
def cxp_pagar(cxp_id: int):
    monto_dec = _parse_decimal(request.form.get("monto", ""))
    forma_pago = request.form.get("forma_pago", "TRANSFERENCIA").strip().upper()
    referencia = request.form.get("referencia", "").strip() or None

    if monto_dec is None or monto_dec <= Decimal("0.00"):
        flash("El monto del pago debe ser mayor a 0.", "error")
        return redirect(url_for("compras.cxp_listar"))

    if forma_pago not in FORMAS_PAGO_CXP:
        flash("Forma de pago no válida.", "error")
        return redirect(url_for("compras.cxp_listar"))

    with transaction() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, sucursal_id, numero_factura, monto_total, saldo_pendiente, estado
                FROM cuentas_por_pagar
                WHERE id = %s
                FOR UPDATE
                """,
                (cxp_id,),
            )
            cxp = cursor.fetchone()

        if cxp is None:
            abort(404)

        validar_acceso_sucursal(cxp["sucursal_id"])
        if not _es_matriz_admin() and cxp["sucursal_id"] != g.sucursal_activa_id:
            abort(403)

        if cxp["estado"] not in ("PENDIENTE", "PARCIAL"):
            flash("Esta cuenta por pagar ya no acepta pagos.", "error")
            return redirect(url_for("compras.cxp_listar"))

        if monto_dec > cxp["saldo_pendiente"]:
            flash(
                f"El pago (${monto_dec:.2f}) excede el saldo pendiente (${cxp['saldo_pendiente']:.2f}).",
                "error",
            )
            return redirect(url_for("compras.cxp_listar"))

        nuevo_saldo = (cxp["saldo_pendiente"] - monto_dec).quantize(Q2, rounding=ROUND_HALF_UP)
        nuevo_estado = "PAGADA" if nuevo_saldo == Decimal("0.00") else "PARCIAL"

        pago_id = execute(
            """
            INSERT INTO pagos_proveedores (
                cuenta_por_pagar_id, sucursal_id, monto, forma_pago, referencia, usuario_id
            ) VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (cxp_id, cxp["sucursal_id"], monto_dec, forma_pago, referencia, g.user["id"]),
            commit=False,
        )

        execute(
            "UPDATE cuentas_por_pagar SET saldo_pendiente = %s, estado = %s WHERE id = %s",
            (nuevo_saldo, nuevo_estado, cxp_id),
            commit=False,
        )

        registrar_bitacora(
            modulo="COMPRAS",
            accion="PAGO_PROVEEDOR",
            entidad="pagos_proveedores",
            entidad_id=pago_id,
            detalle=(
                f"Pago de ${monto_dec:.2f} ({forma_pago}) a CxP #{cxp_id} "
                f"(Fact. {cxp['numero_factura'] or '-'}). Saldo: ${nuevo_saldo:.2f} ({nuevo_estado})"
            ),
            sucursal_id=cxp["sucursal_id"],
            commit=False,
        )

    flash(f"Pago de ${monto_dec:.2f} registrado. Estado CxP: {nuevo_estado}.", "success")
    return redirect(url_for("compras.cxp_listar"))
