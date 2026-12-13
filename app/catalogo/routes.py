from decimal import Decimal, InvalidOperation
from flask import abort, flash, g, jsonify, redirect, render_template, request, url_for

from app.catalogo import catalogo_bp
from app.db import execute, query_all, query_one, transaction
from app.utils.auditoria import registrar_bitacora
from app.utils.permisos import login_required, requiere_sucursal_activa, roles_requeridos

TIPOS_ORIGEN = (
    ("GENERICO", "Genérico"),
    ("PATENTE", "Patente"),
    ("INSUMO", "Insumo"),
)

CONTROLES_SANITARIOS = (
    ("VENTA_LIBRE", "Venta libre"),
    ("RECETA", "Requiere receta"),
    ("RECETA_RETENIDA", "Receta retenida (Antibiótico)"),
    ("CONTROLADO_G1", "Controlado Grupo I"),
    ("CONTROLADO_G2", "Controlado Grupo II"),
    ("CONTROLADO_G3", "Controlado Grupo III"),
)

TIPOS_ORIGEN_VALIDOS = {clave for clave, _ in TIPOS_ORIGEN}
CONTROLES_VALIDOS = {clave for clave, _ in CONTROLES_SANITARIOS}


def _parse_decimal(valor_raw: str):
    try:
        return Decimal(valor_raw.strip())
    except (InvalidOperation, AttributeError):
        return None


def _cargar_catalogos_aux():
    categorias = query_all("SELECT id, nombre FROM categorias WHERE activa = 1 ORDER BY nombre ASC")
    laboratorios = query_all("SELECT id, nombre FROM laboratorios WHERE activo = 1 ORDER BY nombre ASC")
    return categorias, laboratorios


def _validar_producto_form(form, excluir_id=None):
    datos = {
        "codigo_barras": form.get("codigo_barras", "").strip(),
        "nombre_comercial": form.get("nombre_comercial", "").strip(),
        "sustancia_activa": form.get("sustancia_activa", "").strip(),
        "presentacion": form.get("presentacion", "").strip(),
        "concentracion": form.get("concentracion", "").strip(),
        "laboratorio_id": form.get("laboratorio_id", "").strip(),
        "categoria_id": form.get("categoria_id", "").strip(),
        "tipo_origen": form.get("tipo_origen", "GENERICO").strip(),
        "control_sanitario": form.get("control_sanitario", "VENTA_LIBRE").strip(),
        "precio_compra_base": form.get("precio_compra_base", "").strip(),
        "precio_venta_base": form.get("precio_venta_base", "").strip(),
        "tasa_iva": form.get("tasa_iva", "0.00").strip(),
    }

    errores = []

    obligatorios = (
        ("codigo_barras", "El código de barras es obligatorio."),
        ("nombre_comercial", "El nombre comercial es obligatorio."),
        ("sustancia_activa", "La sustancia activa es obligatoria."),
        ("presentacion", "La presentación es obligatoria."),
        ("concentracion", "La concentración es obligatoria."),
    )
    for campo, mensaje in obligatorios:
        if not datos[campo]:
            errores.append(mensaje)

    if datos["codigo_barras"]:
        if excluir_id is None:
            dup = query_one(
                "SELECT id FROM productos WHERE codigo_barras = %s LIMIT 1",
                (datos["codigo_barras"],),
            )
        else:
            dup = query_one(
                "SELECT id FROM productos WHERE codigo_barras = %s AND id <> %s LIMIT 1",
                (datos["codigo_barras"], excluir_id),
            )
        if dup is not None:
            errores.append(f"Ya existe un producto con el código de barras '{datos['codigo_barras']}'.")

    try:
        lab_id = int(datos["laboratorio_id"])
    except (TypeError, ValueError):
        lab_id = None
    if lab_id is None or not query_one("SELECT id FROM laboratorios WHERE id = %s LIMIT 1", (lab_id,)):
        errores.append("Selecciona un laboratorio válido.")

    try:
        cat_id = int(datos["categoria_id"])
    except (TypeError, ValueError):
        cat_id = None
    if cat_id is None or not query_one("SELECT id FROM categorias WHERE id = %s LIMIT 1", (cat_id,)):
        errores.append("Selecciona una categoría válida.")

    if datos["tipo_origen"] not in TIPOS_ORIGEN_VALIDOS:
        errores.append("Selecciona un tipo de origen válido.")

    if datos["control_sanitario"] not in CONTROLES_VALIDOS:
        errores.append("Selecciona un control sanitario válido.")

    precio_compra = _parse_decimal(datos["precio_compra_base"])
    if precio_compra is None or precio_compra < Decimal("0.00"):
        errores.append("El precio de compra base debe ser un número mayor o igual a 0.")

    precio_venta = _parse_decimal(datos["precio_venta_base"])
    if precio_venta is None or precio_venta < Decimal("0.00"):
        errores.append("El precio de venta base debe ser un número mayor o igual a 0.")

    tasa_iva = _parse_decimal(datos["tasa_iva"])
    if tasa_iva not in (Decimal("0"), Decimal("0.00"), Decimal("16"), Decimal("16.00")):
        errores.append("La tasa de IVA solo puede ser 0% o 16%.")
    else:
        tasa_iva = Decimal("16.00") if tasa_iva == Decimal("16") else Decimal("0.00")

    parsed = {
        **datos,
        "laboratorio_id": lab_id,
        "categoria_id": cat_id,
        "precio_compra_dec": precio_compra,
        "precio_venta_dec": precio_venta,
        "tasa_iva_dec": tasa_iva,
    }
    return parsed, errores


@catalogo_bp.route("", methods=["GET"])
@catalogo_bp.route("/", methods=["GET"])
@login_required
@requiere_sucursal_activa
def listar():
    q = request.args.get("q", "").strip()
    categoria_raw = request.args.get("categoria_id", "").strip()
    control = request.args.get("control_sanitario", "").strip()
    ver_inactivos = request.args.get("inactivos", "") == "1"

    es_cajero = g.user["rol_clave"] == "CAJERO"
    puede_admin_catalogo = g.user["rol_clave"] in ("DUENO", "ADMIN_GENERAL")

    categoria_id = None
    if categoria_raw:
        try:
            categoria_id = int(categoria_raw)
        except ValueError:
            categoria_id = None

    if control and control not in CONTROLES_VALIDOS:
        control = ""

    filtros_sql = []
    params = [g.sucursal_activa_id, g.sucursal_activa_id, g.sucursal_activa_id]

    if not (ver_inactivos and puede_admin_catalogo):
        filtros_sql.append("p.activo = 1")

    if q:
        like_q = f"%{q}%"
        filtros_sql.append(
            "(p.codigo_barras LIKE %s OR p.nombre_comercial LIKE %s OR p.sustancia_activa LIKE %s)"
        )
        params.extend([like_q, like_q, like_q])

    if categoria_id is not None:
        filtros_sql.append("p.categoria_id = %s")
        params.append(categoria_id)

    if control:
        filtros_sql.append("p.control_sanitario = %s")
        params.append(control)

    where_clause = f"WHERE {' AND '.join(filtros_sql)}" if filtros_sql else ""

    productos = query_all(
        f"""
        SELECT
            p.id,
            p.codigo_barras,
            p.nombre_comercial,
            p.sustancia_activa,
            p.presentacion,
            p.concentracion,
            p.tipo_origen,
            p.control_sanitario,
            p.precio_compra_base,
            p.precio_venta_base,
            COALESCE(ps.precio_venta, p.precio_venta_base) AS precio_venta_vigente,
            ps.precio_venta AS precio_especial,
            p.tasa_iva,
            p.activo,
            c.nombre AS categoria_nombre,
            lab.nombre AS laboratorio_nombre,
            COALESCE(psc.stock_minimo, 5) AS stock_minimo,
            psc.ubicacion_anaquel,
            COALESCE(SUM(CASE WHEN l.fecha_caducidad >= CURDATE() AND l.activo = 1 THEN l.cantidad_actual ELSE 0 END), 0) AS stock_disponible,
            COALESCE(SUM(CASE WHEN l.fecha_caducidad < CURDATE() AND l.activo = 1 THEN l.cantidad_actual ELSE 0 END), 0) AS stock_caducado
        FROM productos p
        INNER JOIN categorias c ON c.id = p.categoria_id
        INNER JOIN laboratorios lab ON lab.id = p.laboratorio_id
        LEFT JOIN producto_sucursal_config psc
            ON psc.producto_id = p.id AND psc.sucursal_id = %s
        LEFT JOIN precios_sucursal ps
            ON ps.producto_id = p.id AND ps.sucursal_id = %s AND ps.activo = 1
        LEFT JOIN lotes l
            ON l.producto_id = p.id AND l.sucursal_id = %s
        {where_clause}
        GROUP BY
            p.id, p.codigo_barras, p.nombre_comercial, p.sustancia_activa,
            p.presentacion, p.concentracion, p.tipo_origen, p.control_sanitario,
            p.precio_compra_base, p.precio_venta_base, ps.precio_venta, p.tasa_iva,
            p.activo, c.nombre, lab.nombre, psc.stock_minimo, psc.ubicacion_anaquel
        ORDER BY p.nombre_comercial ASC
        """,
        tuple(params),
    )

    if es_cajero:
        for prod in productos:
            prod.pop("precio_compra_base", None)

    categorias, _ = _cargar_catalogos_aux()
    return render_template(
        "catalogo/listar.html",
        productos=productos,
        categorias=categorias,
        controles=CONTROLES_SANITARIOS,
        q=q,
        categoria_id=categoria_id,
        control=control,
        ver_inactivos=ver_inactivos,
        es_cajero=es_cajero,
        puede_admin_catalogo=puede_admin_catalogo,
    )


@catalogo_bp.route("/<int:producto_id>", methods=["GET"])
@login_required
@requiere_sucursal_activa
def detalle(producto_id: int):
    es_cajero = g.user["rol_clave"] == "CAJERO"
    puede_admin_catalogo = g.user["rol_clave"] in ("DUENO", "ADMIN_GENERAL")
    puede_config_sucursal = g.user["rol_clave"] in ("DUENO", "ADMIN_GENERAL", "GERENTE", "ALMACEN")
    puede_precio_especial = g.user["rol_clave"] in ("DUENO", "ADMIN_GENERAL", "GERENTE")

    producto = query_one(
        """
        SELECT
            p.id,
            p.codigo_barras,
            p.nombre_comercial,
            p.sustancia_activa,
            p.presentacion,
            p.concentracion,
            p.tipo_origen,
            p.control_sanitario,
            p.precio_compra_base,
            p.precio_venta_base,
            COALESCE(ps.precio_venta, p.precio_venta_base) AS precio_venta_vigente,
            ps.precio_venta AS precio_especial,
            p.tasa_iva,
            p.activo,
            c.nombre AS categoria_nombre,
            lab.nombre AS laboratorio_nombre,
            COALESCE(psc.stock_minimo, 5) AS stock_minimo,
            psc.ubicacion_anaquel
        FROM productos p
        INNER JOIN categorias c ON c.id = p.categoria_id
        INNER JOIN laboratorios lab ON lab.id = p.laboratorio_id
        LEFT JOIN producto_sucursal_config psc
            ON psc.producto_id = p.id AND psc.sucursal_id = %s
        LEFT JOIN precios_sucursal ps
            ON ps.producto_id = p.id AND ps.sucursal_id = %s AND ps.activo = 1
        WHERE p.id = %s
        LIMIT 1
        """,
        (g.sucursal_activa_id, g.sucursal_activa_id, producto_id),
    )
    if producto is None:
        abort(404)

    if es_cajero:
        producto.pop("precio_compra_base", None)

    # 1. Sustitutos sugeridos: misma sustancia activa y concentracion, ordenados por precio vigente ASC
    sustitutos = query_all(
        """
        SELECT
            p.id,
            p.codigo_barras,
            p.nombre_comercial,
            p.sustancia_activa,
            p.concentracion,
            p.presentacion,
            p.tipo_origen,
            p.control_sanitario,
            lab.nombre AS laboratorio_nombre,
            COALESCE(ps.precio_venta, p.precio_venta_base) AS precio_venta_vigente,
            COALESCE(SUM(CASE WHEN l.fecha_caducidad >= CURDATE() AND l.activo = 1 THEN l.cantidad_actual ELSE 0 END), 0) AS stock_disponible
        FROM productos p
        INNER JOIN laboratorios lab ON lab.id = p.laboratorio_id
        LEFT JOIN precios_sucursal ps
            ON ps.producto_id = p.id AND ps.sucursal_id = %s AND ps.activo = 1
        LEFT JOIN lotes l
            ON l.producto_id = p.id AND l.sucursal_id = %s
        WHERE p.activo = 1
          AND p.id <> %s
          AND p.sustancia_activa = %s
          AND p.concentracion = %s
        GROUP BY
            p.id, p.codigo_barras, p.nombre_comercial, p.sustancia_activa,
            p.concentracion, p.presentacion, p.tipo_origen, p.control_sanitario,
            lab.nombre, ps.precio_venta, p.precio_venta_base
        ORDER BY precio_venta_vigente ASC, p.nombre_comercial ASC
        """,
        (
            g.sucursal_activa_id,
            g.sucursal_activa_id,
            producto_id,
            producto["sustancia_activa"],
            producto["concentracion"],
        ),
    )

    for sub in sustitutos:
        sub["es_mas_barato"] = sub["precio_venta_vigente"] < producto["precio_venta_vigente"]
        sub["ahorro"] = (
            producto["precio_venta_vigente"] - sub["precio_venta_vigente"]
            if sub["es_mas_barato"]
            else Decimal("0.00")
        )

    # 2. Existencias en todas las sucursales desde v_existencias_por_sucursal
    existencias_sucursales = query_all(
        """
        SELECT
            sucursal_id,
            sucursal_clave,
            sucursal_nombre,
            precio_venta_vigente,
            stock_minimo,
            ubicacion_anaquel,
            stock_disponible,
            stock_caducado
        FROM v_existencias_por_sucursal
        WHERE producto_id = %s
        ORDER BY sucursal_id ASC
        """,
        (producto_id,),
    )

    # 3. Lotes vigentes de la sucursal activa (en orden FEFO)
    lotes_vigentes = query_all(
        """
        SELECT
            id,
            numero_lote,
            fecha_caducidad,
            cantidad_inicial,
            cantidad_actual,
            costo_unitario,
            DATEDIFF(fecha_caducidad, CURDATE()) AS dias_restantes
        FROM lotes
        WHERE sucursal_id = %s
          AND producto_id = %s
          AND activo = 1
          AND cantidad_actual > 0
          AND fecha_caducidad >= CURDATE()
        ORDER BY fecha_caducidad ASC, id ASC
        """,
        (g.sucursal_activa_id, producto_id),
    )

    if es_cajero:
        for lote in lotes_vigentes:
            lote.pop("costo_unitario", None)

    lotes_caducados = query_all(
        """
        SELECT id, numero_lote, fecha_caducidad, cantidad_actual
        FROM lotes
        WHERE sucursal_id = %s
          AND producto_id = %s
          AND activo = 1
          AND cantidad_actual > 0
          AND fecha_caducidad < CURDATE()
        ORDER BY fecha_caducidad ASC
        """,
        (g.sucursal_activa_id, producto_id),
    )

    return render_template(
        "catalogo/detalle.html",
        producto=producto,
        sustitutos=sustitutos,
        existencias_sucursales=existencias_sucursales,
        lotes_vigentes=lotes_vigentes,
        lotes_caducados=lotes_caducados,
        es_cajero=es_cajero,
        puede_admin_catalogo=puede_admin_catalogo,
        puede_config_sucursal=puede_config_sucursal,
        puede_precio_especial=puede_precio_especial,
    )


@catalogo_bp.route("/nuevo", methods=["GET", "POST"])
@login_required
@roles_requeridos("DUENO", "ADMIN_GENERAL")
def nuevo():
    categorias, laboratorios = _cargar_catalogos_aux()
    producto_form = {
        "codigo_barras": "",
        "nombre_comercial": "",
        "sustancia_activa": "",
        "presentacion": "",
        "concentracion": "",
        "laboratorio_id": laboratorios[0]["id"] if laboratorios else "",
        "categoria_id": categorias[0]["id"] if categorias else "",
        "tipo_origen": "GENERICO",
        "control_sanitario": "VENTA_LIBRE",
        "precio_compra_base": "",
        "precio_venta_base": "",
        "tasa_iva": "0.00",
    }

    if request.method == "POST":
        datos, errores = _validar_producto_form(request.form)
        if errores:
            for err in errores:
                flash(err, "error")
            return render_template(
                "catalogo/form.html",
                modo="nuevo",
                producto=datos,
                categorias=categorias,
                laboratorios=laboratorios,
                tipos_origen=TIPOS_ORIGEN,
                controles=CONTROLES_SANITARIOS,
            )

        stock_min_inicial = 3 if datos["control_sanitario"].startswith("CONTROLADO") else 10

        with transaction():
            nuevo_id = execute(
                """
                INSERT INTO productos (
                    codigo_barras,
                    nombre_comercial,
                    sustancia_activa,
                    presentacion,
                    concentracion,
                    laboratorio_id,
                    categoria_id,
                    tipo_origen,
                    control_sanitario,
                    precio_compra_base,
                    precio_venta_base,
                    tasa_iva
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    datos["codigo_barras"],
                    datos["nombre_comercial"],
                    datos["sustancia_activa"],
                    datos["presentacion"],
                    datos["concentracion"],
                    datos["laboratorio_id"],
                    datos["categoria_id"],
                    datos["tipo_origen"],
                    datos["control_sanitario"],
                    datos["precio_compra_dec"],
                    datos["precio_venta_dec"],
                    datos["tasa_iva_dec"],
                ),
                commit=False,
            )

            sucursales_activas = query_all("SELECT id FROM sucursales WHERE activa = 1")
            for suc in sucursales_activas:
                execute(
                    """
                    INSERT INTO producto_sucursal_config (sucursal_id, producto_id, stock_minimo)
                    VALUES (%s, %s, %s)
                    """,
                    (suc["id"], nuevo_id, stock_min_inicial),
                    commit=False,
                )

            registrar_bitacora(
                modulo="CATALOGO",
                accion="CREAR_PRODUCTO",
                entidad="productos",
                entidad_id=nuevo_id,
                detalle=(
                    f"Alta de producto {datos['codigo_barras']} - {datos['nombre_comercial']} "
                    f"(compra: {datos['precio_compra_dec']}, venta base: {datos['precio_venta_dec']})"
                ),
                commit=False,
            )

        flash(f"Producto '{datos['nombre_comercial']}' creado correctamente.", "success")
        return redirect(url_for("catalogo.detalle", producto_id=nuevo_id))

    return render_template(
        "catalogo/form.html",
        modo="nuevo",
        producto=producto_form,
        categorias=categorias,
        laboratorios=laboratorios,
        tipos_origen=TIPOS_ORIGEN,
        controles=CONTROLES_SANITARIOS,
    )


@catalogo_bp.route("/<int:producto_id>/editar", methods=["GET", "POST"])
@login_required
@roles_requeridos("DUENO", "ADMIN_GENERAL")
def editar(producto_id: int):
    producto = query_one(
        """
        SELECT
            id, codigo_barras, nombre_comercial, sustancia_activa,
            presentacion, concentracion, laboratorio_id, categoria_id,
            tipo_origen, control_sanitario, precio_compra_base,
            precio_venta_base, tasa_iva, activo
        FROM productos
        WHERE id = %s
        LIMIT 1
        """,
        (producto_id,),
    )
    if producto is None:
        abort(404)

    categorias, laboratorios = _cargar_catalogos_aux()

    if request.method == "POST":
        datos, errores = _validar_producto_form(request.form, excluir_id=producto_id)
        if errores:
            for err in errores:
                flash(err, "error")
            datos["id"] = producto_id
            return render_template(
                "catalogo/form.html",
                modo="editar",
                producto=datos,
                categorias=categorias,
                laboratorios=laboratorios,
                tipos_origen=TIPOS_ORIGEN,
                controles=CONTROLES_SANITARIOS,
            )

        cambio_precio_compra = datos["precio_compra_dec"] != producto["precio_compra_base"]
        cambio_precio_venta = datos["precio_venta_dec"] != producto["precio_venta_base"]

        with transaction():
            execute(
                """
                UPDATE productos
                SET
                    codigo_barras = %s,
                    nombre_comercial = %s,
                    sustancia_activa = %s,
                    presentacion = %s,
                    concentracion = %s,
                    laboratorio_id = %s,
                    categoria_id = %s,
                    tipo_origen = %s,
                    control_sanitario = %s,
                    precio_compra_base = %s,
                    precio_venta_base = %s,
                    tasa_iva = %s
                WHERE id = %s
                """,
                (
                    datos["codigo_barras"],
                    datos["nombre_comercial"],
                    datos["sustancia_activa"],
                    datos["presentacion"],
                    datos["concentracion"],
                    datos["laboratorio_id"],
                    datos["categoria_id"],
                    datos["tipo_origen"],
                    datos["control_sanitario"],
                    datos["precio_compra_dec"],
                    datos["precio_venta_dec"],
                    datos["tasa_iva_dec"],
                    producto_id,
                ),
                commit=False,
            )

            registrar_bitacora(
                modulo="CATALOGO",
                accion="EDITAR_PRODUCTO",
                entidad="productos",
                entidad_id=producto_id,
                detalle=f"Actualización de producto {datos['codigo_barras']} - {datos['nombre_comercial']}",
                commit=False,
            )

            if cambio_precio_compra or cambio_precio_venta:
                registrar_bitacora(
                    modulo="CATALOGO",
                    accion="CAMBIO_PRECIO_BASE",
                    entidad="productos",
                    entidad_id=producto_id,
                    detalle=(
                        f"Cambio de precios base en {datos['nombre_comercial']}: "
                        f"compra {producto['precio_compra_base']} -> {datos['precio_compra_dec']}, "
                        f"venta {producto['precio_venta_base']} -> {datos['precio_venta_dec']}"
                    ),
                    commit=False,
                )

        flash(f"Producto '{datos['nombre_comercial']}' actualizado correctamente.", "success")
        return redirect(url_for("catalogo.detalle", producto_id=producto_id))

    return render_template(
        "catalogo/form.html",
        modo="editar",
        producto=producto,
        categorias=categorias,
        laboratorios=laboratorios,
        tipos_origen=TIPOS_ORIGEN,
        controles=CONTROLES_SANITARIOS,
    )


@catalogo_bp.route("/<int:producto_id>/toggle", methods=["POST"])
@login_required
@roles_requeridos("DUENO", "ADMIN_GENERAL")
def toggle(producto_id: int):
    producto = query_one(
        "SELECT id, codigo_barras, nombre_comercial, activo FROM productos WHERE id = %s LIMIT 1",
        (producto_id,),
    )
    if producto is None:
        abort(404)

    nuevo_estado = 0 if producto["activo"] else 1
    accion = "ACTIVAR_PRODUCTO" if nuevo_estado == 1 else "DESACTIVAR_PRODUCTO"
    etiqueta = "activado" if nuevo_estado == 1 else "desactivado"

    with transaction():
        execute(
            "UPDATE productos SET activo = %s WHERE id = %s",
            (nuevo_estado, producto_id),
            commit=False,
        )
        registrar_bitacora(
            modulo="CATALOGO",
            accion=accion,
            entidad="productos",
            entidad_id=producto_id,
            detalle=f"Producto {producto['codigo_barras']} - {producto['nombre_comercial']} {etiqueta}",
            commit=False,
        )

    flash(f"Producto '{producto['nombre_comercial']}' {etiqueta} correctamente.", "success")
    return redirect(url_for("catalogo.listar"))


@catalogo_bp.route("/<int:producto_id>/sucursal-config", methods=["POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE", "ALMACEN")
def sucursal_config(producto_id: int):
    producto = query_one(
        "SELECT id, nombre_comercial, precio_venta_base FROM productos WHERE id = %s LIMIT 1",
        (producto_id,),
    )
    if producto is None:
        abort(404)

    puede_precio_especial = g.user["rol_clave"] in ("DUENO", "ADMIN_GENERAL", "GERENTE")

    # Bloquear manipulacion de precio especial por ALMACEN
    if not puede_precio_especial and (
        request.form.get("precio_especial", "").strip() != ""
        or request.form.get("quitar_precio_especial") in ("1", "on", "true")
    ):
        abort(403)

    stock_min_raw = request.form.get("stock_minimo", "").strip()
    ubicacion = request.form.get("ubicacion_anaquel", "").strip() or None

    try:
        stock_minimo = int(stock_min_raw)
        if stock_minimo < 0:
            raise ValueError
    except ValueError:
        flash("El stock mínimo debe ser un número entero mayor o igual a 0.", "error")
        return redirect(url_for("catalogo.detalle", producto_id=producto_id))

    if ubicacion and len(ubicacion) > 60:
        flash("La ubicación en anaquel no puede exceder 60 caracteres.", "error")
        return redirect(url_for("catalogo.detalle", producto_id=producto_id))

    precio_especial_raw = request.form.get("precio_especial", "").strip()
    quitar_precio = request.form.get("quitar_precio_especial") in ("1", "on", "true")
    precio_especial_dec = None

    if puede_precio_especial and not quitar_precio and precio_especial_raw != "":
        precio_especial_dec = _parse_decimal(precio_especial_raw)
        if precio_especial_dec is None or precio_especial_dec < Decimal("0.00"):
            flash("El precio especial debe ser un número mayor o igual a 0.", "error")
            return redirect(url_for("catalogo.detalle", producto_id=producto_id))

    with transaction():
        execute(
            """
            INSERT INTO producto_sucursal_config (sucursal_id, producto_id, stock_minimo, ubicacion_anaquel)
            VALUES (%s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                stock_minimo = VALUES(stock_minimo),
                ubicacion_anaquel = VALUES(ubicacion_anaquel)
            """,
            (g.sucursal_activa_id, producto_id, stock_minimo, ubicacion),
            commit=False,
        )

        registrar_bitacora(
            modulo="CATALOGO",
            accion="CONFIG_SUCURSAL_PRODUCTO",
            entidad="producto_sucursal_config",
            entidad_id=f"{g.sucursal_activa_id}:{producto_id}",
            detalle=(
                f"Configuración en {g.sucursal_activa['clave']} para {producto['nombre_comercial']}: "
                f"stock_minimo={stock_minimo}, anaquel={ubicacion or 'Sin asignar'}"
            ),
            sucursal_id=g.sucursal_activa_id,
            commit=False,
        )

        if puede_precio_especial:
            precio_actual = query_one(
                """
                SELECT id, precio_venta, activo
                FROM precios_sucursal
                WHERE sucursal_id = %s AND producto_id = %s
                LIMIT 1
                """,
                (g.sucursal_activa_id, producto_id),
            )

            if quitar_precio or precio_especial_raw == "":
                if precio_actual and precio_actual["activo"]:
                    execute(
                        """
                        UPDATE precios_sucursal
                        SET activo = 0, actualizado_por_id = %s
                        WHERE id = %s
                        """,
                        (g.user["id"], precio_actual["id"]),
                        commit=False,
                    )
                    registrar_bitacora(
                        modulo="CATALOGO",
                        accion="QUITAR_PRECIO_SUCURSAL",
                        entidad="precios_sucursal",
                        entidad_id=precio_actual["id"],
                        detalle=(
                            f"Precio especial eliminado en {g.sucursal_activa['clave']} "
                            f"para {producto['nombre_comercial']} (anterior: {precio_actual['precio_venta']}, "
                            f"vuelve a base: {producto['precio_venta_base']})"
                        ),
                        sucursal_id=g.sucursal_activa_id,
                        commit=False,
                    )
            elif precio_especial_dec is not None:
                anterior_txt = (
                    str(precio_actual["precio_venta"])
                    if precio_actual and precio_actual["activo"]
                    else f"base ({producto['precio_venta_base']})"
                )
                execute(
                    """
                    INSERT INTO precios_sucursal (sucursal_id, producto_id, precio_venta, activo, actualizado_por_id)
                    VALUES (%s, %s, %s, 1, %s)
                    ON DUPLICATE KEY UPDATE
                        precio_venta = VALUES(precio_venta),
                        activo = 1,
                        actualizado_por_id = VALUES(actualizado_por_id)
                    """,
                    (g.sucursal_activa_id, producto_id, precio_especial_dec, g.user["id"]),
                    commit=False,
                )
                registrar_bitacora(
                    modulo="CATALOGO",
                    accion="CAMBIO_PRECIO_SUCURSAL",
                    entidad="precios_sucursal",
                    entidad_id=f"{g.sucursal_activa_id}:{producto_id}",
                    detalle=(
                        f"Precio especial en {g.sucursal_activa['clave']} para {producto['nombre_comercial']}: "
                        f"{anterior_txt} -> {precio_especial_dec}"
                    ),
                    sucursal_id=g.sucursal_activa_id,
                    commit=False,
                )

    flash("Configuración de sucursal actualizada correctamente.", "success")
    return redirect(url_for("catalogo.detalle", producto_id=producto_id))


@catalogo_bp.route("/api/buscar", methods=["GET"])
@login_required
@requiere_sucursal_activa
def api_buscar():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify([])

    like_q = f"%{q}%"
    rows = query_all(
        """
        SELECT
            p.id,
            p.codigo_barras,
            p.nombre_comercial,
            p.sustancia_activa,
            p.presentacion,
            p.concentracion,
            p.tipo_origen,
            p.control_sanitario,
            COALESCE(ps.precio_venta, p.precio_venta_base) AS precio_venta_vigente,
            p.tasa_iva,
            psc.ubicacion_anaquel,
            COALESCE(SUM(CASE WHEN l.fecha_caducidad >= CURDATE() AND l.activo = 1 THEN l.cantidad_actual ELSE 0 END), 0) AS stock_disponible
        FROM productos p
        LEFT JOIN producto_sucursal_config psc
            ON psc.producto_id = p.id AND psc.sucursal_id = %s
        LEFT JOIN precios_sucursal ps
            ON ps.producto_id = p.id AND ps.sucursal_id = %s AND ps.activo = 1
        LEFT JOIN lotes l
            ON l.producto_id = p.id AND l.sucursal_id = %s
        WHERE p.activo = 1
          AND (
              p.codigo_barras = %s
              OR p.codigo_barras LIKE %s
              OR p.nombre_comercial LIKE %s
              OR p.sustancia_activa LIKE %s
          )
        GROUP BY
            p.id, p.codigo_barras, p.nombre_comercial, p.sustancia_activa,
            p.presentacion, p.concentracion, p.tipo_origen, p.control_sanitario,
            ps.precio_venta, p.precio_venta_base, p.tasa_iva, psc.ubicacion_anaquel
        ORDER BY (p.codigo_barras = %s) DESC, p.nombre_comercial ASC
        LIMIT 20
        """,
        (
            g.sucursal_activa_id,
            g.sucursal_activa_id,
            g.sucursal_activa_id,
            q,
            like_q,
            like_q,
            like_q,
            q,
        ),
    )

    resultados = [
        {
            "id": r["id"],
            "codigo_barras": r["codigo_barras"],
            "nombre_comercial": r["nombre_comercial"],
            "sustancia_activa": r["sustancia_activa"],
            "presentacion": r["presentacion"],
            "concentracion": r["concentracion"],
            "tipo_origen": r["tipo_origen"],
            "control_sanitario": r["control_sanitario"],
            "precio_venta_vigente": float(r["precio_venta_vigente"]),
            "tasa_iva": float(r["tasa_iva"]),
            "ubicacion_anaquel": r["ubicacion_anaquel"],
            "stock_disponible": int(r["stock_disponible"]),
        }
        for r in rows
    ]
    return jsonify(resultados)


@catalogo_bp.route("/api/alternativas/<int:producto_id>", methods=["GET"])
@login_required
@requiere_sucursal_activa
def api_alternativas(producto_id: int):
    producto = query_one(
        """
        SELECT id, nombre_comercial, sustancia_activa, concentracion
        FROM productos
        WHERE id = %s AND activo = 1
        LIMIT 1
        """,
        (producto_id,),
    )
    if producto is None:
        return jsonify({"error": "Producto no encontrado"}), 404

    sustitutos = query_all(
        """
        SELECT
            p.id,
            p.codigo_barras,
            p.nombre_comercial,
            p.presentacion,
            p.tipo_origen,
            p.control_sanitario,
            p.tasa_iva,
            COALESCE(ps.precio_venta, p.precio_venta_base) AS precio_venta_vigente,
            COALESCE(SUM(CASE WHEN l.fecha_caducidad >= CURDATE() AND l.activo = 1 THEN l.cantidad_actual ELSE 0 END), 0) AS stock_disponible
        FROM productos p
        LEFT JOIN precios_sucursal ps
            ON ps.producto_id = p.id AND ps.sucursal_id = %s AND ps.activo = 1
        LEFT JOIN lotes l
            ON l.producto_id = p.id AND l.sucursal_id = %s
        WHERE p.activo = 1
          AND p.id <> %s
          AND p.sustancia_activa = %s
          AND p.concentracion = %s
        GROUP BY
            p.id, p.codigo_barras, p.nombre_comercial, p.presentacion,
            p.tipo_origen, p.control_sanitario, p.tasa_iva,
            ps.precio_venta, p.precio_venta_base
        ORDER BY precio_venta_vigente ASC
        """,
        (
            g.sucursal_activa_id,
            g.sucursal_activa_id,
            producto_id,
            producto["sustancia_activa"],
            producto["concentracion"],
        ),
    )

    otras_sucursales = query_all(
        """
        SELECT sucursal_clave, sucursal_nombre, stock_disponible, precio_venta_vigente
        FROM v_existencias_por_sucursal
        WHERE producto_id = %s AND sucursal_id <> %s AND stock_disponible > 0
        ORDER BY stock_disponible DESC
        """,
        (producto_id, g.sucursal_activa_id),
    )

    return jsonify(
        {
            "producto": producto["nombre_comercial"],
            "sustitutos": [
                {
                    "id": s["id"],
                    "codigo_barras": s["codigo_barras"],
                    "nombre_comercial": s["nombre_comercial"],
                    "presentacion": s["presentacion"],
                    "tipo_origen": s["tipo_origen"],
                    "control_sanitario": s["control_sanitario"],
                    "tasa_iva": float(s["tasa_iva"]),
                    "precio_venta_vigente": float(s["precio_venta_vigente"]),
                    "stock_disponible": int(s["stock_disponible"]),
                }
                for s in sustitutos
            ],
            "otras_sucursales": [
                {
                    "sucursal_clave": o["sucursal_clave"],
                    "sucursal_nombre": o["sucursal_nombre"],
                    "stock_disponible": int(o["stock_disponible"]),
                    "precio_venta_vigente": float(o["precio_venta_vigente"]),
                }
                for o in otras_sucursales
            ],
        }
    )
