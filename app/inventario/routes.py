from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from flask import abort, flash, g, redirect, render_template, request, url_for

from app.db import execute, query_all, query_one, transaction
from app.inventario import inventario_bp
from app.inventario.services import generar_folio
from app.utils.auditoria import registrar_bitacora
from app.utils.permisos import (
    login_required,
    requiere_sucursal_activa,
    roles_requeridos,
    validar_acceso_sucursal,
)

TIPOS_MOVIMIENTO = (
    "ENTRADA_COMPRA",
    "ENTRADA_TRASPASO",
    "ENTRADA_DEVOLUCION",
    "ENTRADA_AJUSTE",
    "SALIDA_VENTA",
    "SALIDA_TRASPASO",
    "SALIDA_MERMA",
    "SALIDA_CADUCADO",
    "SALIDA_AJUSTE",
)

TIPOS_MOVIMIENTO_MANUAL = (
    ("SALIDA_MERMA", "Salida por merma / daño"),
    ("SALIDA_CADUCADO", "Baja por caducidad"),
    ("SALIDA_AJUSTE", "Salida por ajuste"),
    ("ENTRADA_AJUSTE", "Entrada por ajuste"),
)

TIPOS_MOVIMIENTO_MANUAL_VALIDOS = {clave for clave, _ in TIPOS_MOVIMIENTO_MANUAL}


def _parse_decimal(valor_raw: str):
    try:
        return Decimal(valor_raw.strip())
    except (InvalidOperation, AttributeError):
        return None


def _parse_fecha(valor_raw: str):
    try:
        return datetime.strptime(valor_raw.strip(), "%Y-%m-%d").date()
    except (ValueError, AttributeError):
        return None


@inventario_bp.route("", methods=["GET"])
@inventario_bp.route("/", methods=["GET"])
@login_required
@requiere_sucursal_activa
def listar():
    q = request.args.get("q", "").strip()
    estado = request.args.get("estado", "todos").strip()
    alcance = request.args.get("alcance", "activa").strip()

    es_cajero = g.user["rol_clave"] == "CAJERO"
    es_matriz = bool(g.user.get("acceso_todas_sucursales"))
    puede_operar = g.user["rol_clave"] in ("DUENO", "ADMIN_GENERAL", "GERENTE", "ALMACEN")
    puede_baja_caducado = g.user["rol_clave"] in (
        "DUENO",
        "ADMIN_GENERAL",
        "GERENTE",
        "FARMACEUTICO",
        "ALMACEN",
    )
    puede_ver_movimientos = g.user["rol_clave"] in (
        "DUENO",
        "ADMIN_GENERAL",
        "GERENTE",
        "FARMACEUTICO",
        "ALMACEN",
    )

    if alcance == "todas" and not es_matriz:
        abort(403)
    if alcance not in ("activa", "todas"):
        alcance = "activa"

    filtros = ["l.activo = 1"]
    params = []

    if alcance == "activa":
        filtros.append("l.sucursal_id = %s")
        params.append(g.sucursal_activa_id)

    if q:
        like_q = f"%{q}%"
        filtros.append(
            "(p.codigo_barras LIKE %s OR p.nombre_comercial LIKE %s OR p.sustancia_activa LIKE %s OR l.numero_lote LIKE %s)"
        )
        params.extend([like_q, like_q, like_q, like_q])

    if estado == "vigente":
        filtros.append("l.cantidad_actual > 0 AND l.fecha_caducidad >= CURDATE()")
    elif estado == "30_dias":
        filtros.append("l.cantidad_actual > 0 AND l.fecha_caducidad >= CURDATE() AND DATEDIFF(l.fecha_caducidad, CURDATE()) <= 30")
    elif estado == "60_dias":
        filtros.append("l.cantidad_actual > 0 AND DATEDIFF(l.fecha_caducidad, CURDATE()) BETWEEN 31 AND 60")
    elif estado == "90_dias":
        filtros.append("l.cantidad_actual > 0 AND DATEDIFF(l.fecha_caducidad, CURDATE()) BETWEEN 61 AND 90")
    elif estado == "caducado":
        filtros.append("l.cantidad_actual > 0 AND l.fecha_caducidad < CURDATE()")
    elif estado == "sin_stock":
        filtros.append("l.cantidad_actual = 0")
    else:
        estado = "todos"

    where_clause = "WHERE " + " AND ".join(filtros)

    lotes = query_all(
        f"""
        SELECT
            l.id,
            l.sucursal_id,
            s.clave AS sucursal_clave,
            s.nombre AS sucursal_nombre,
            l.producto_id,
            p.codigo_barras,
            p.nombre_comercial,
            p.sustancia_activa,
            p.control_sanitario,
            l.numero_lote,
            l.fecha_caducidad,
            l.cantidad_inicial,
            l.cantidad_actual,
            l.costo_unitario,
            DATEDIFF(l.fecha_caducidad, CURDATE()) AS dias_restantes
        FROM lotes l
        INNER JOIN sucursales s ON s.id = l.sucursal_id
        INNER JOIN productos p ON p.id = l.producto_id
        {where_clause}
        ORDER BY l.fecha_caducidad ASC, p.nombre_comercial ASC
        """,
        tuple(params),
    )

    if es_cajero:
        for lote in lotes:
            lote.pop("costo_unitario", None)

    return render_template(
        "inventario/listar.html",
        lotes=lotes,
        q=q,
        estado=estado,
        alcance=alcance,
        es_cajero=es_cajero,
        es_matriz=es_matriz,
        puede_operar=puede_operar,
        puede_baja_caducado=puede_baja_caducado,
        puede_ver_movimientos=puede_ver_movimientos,
    )


@inventario_bp.route("/alertas", methods=["GET"])
@login_required
@requiere_sucursal_activa
def alertas():
    es_matriz = bool(g.user.get("acceso_todas_sucursales"))
    alcance = request.args.get("alcance", "activa").strip()

    if alcance == "todas" and not es_matriz:
        abort(403)
    if alcance not in ("activa", "todas"):
        alcance = "activa"

    if alcance == "todas":
        alertas_caducidad = query_all(
            """
            SELECT *
            FROM v_alertas_caducidad
            ORDER BY dias_restantes ASC, sucursal_clave ASC
            """
        )
        alertas_stock_bajo = query_all(
            """
            SELECT *
            FROM v_alertas_stock_bajo
            ORDER BY stock_disponible ASC, sucursal_clave ASC, nombre_comercial ASC
            """
        )
    else:
        alertas_caducidad = query_all(
            """
            SELECT *
            FROM v_alertas_caducidad
            WHERE sucursal_id = %s
            ORDER BY dias_restantes ASC
            """,
            (g.sucursal_activa_id,),
        )
        alertas_stock_bajo = query_all(
            """
            SELECT *
            FROM v_alertas_stock_bajo
            WHERE sucursal_id = %s
            ORDER BY stock_disponible ASC, nombre_comercial ASC
            """,
            (g.sucursal_activa_id,),
        )

    resumen = {
        "caducados": sum(1 for a in alertas_caducidad if a["nivel_alerta"] == "CADUCADO"),
        "dias_30": sum(1 for a in alertas_caducidad if a["nivel_alerta"] == "30_DIAS"),
        "dias_60": sum(1 for a in alertas_caducidad if a["nivel_alerta"] == "60_DIAS"),
        "dias_90": sum(1 for a in alertas_caducidad if a["nivel_alerta"] == "90_DIAS"),
        "stock_bajo": len(alertas_stock_bajo),
    }

    puede_baja_caducado = g.user["rol_clave"] in (
        "DUENO",
        "ADMIN_GENERAL",
        "GERENTE",
        "FARMACEUTICO",
        "ALMACEN",
    )

    return render_template(
        "inventario/alertas.html",
        alertas_caducidad=alertas_caducidad,
        alertas_stock_bajo=alertas_stock_bajo,
        resumen=resumen,
        alcance=alcance,
        es_matriz=es_matriz,
        puede_baja_caducado=puede_baja_caducado,
    )


@inventario_bp.route("/lotes/<int:lote_id>/baja-caducado", methods=["POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE", "FARMACEUTICO", "ALMACEN")
def baja_caducado(lote_id: int):
    next_url = request.form.get("next", "").strip()
    destino_redirect = (
        next_url
        if next_url.startswith("/") and not next_url.startswith("//")
        else url_for("inventario.alertas")
    )
    motivo = request.form.get("motivo", "").strip() or "Baja por caducidad"

    with transaction() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    l.id,
                    l.sucursal_id,
                    l.producto_id,
                    l.numero_lote,
                    l.fecha_caducidad,
                    l.cantidad_actual,
                    l.costo_unitario,
                    l.activo,
                    p.nombre_comercial,
                    p.control_sanitario
                FROM lotes l
                INNER JOIN productos p ON p.id = l.producto_id
                WHERE l.id = %s
                FOR UPDATE
                """,
                (lote_id,),
            )
            lote = cursor.fetchone()

        if lote is None:
            abort(404)

        validar_acceso_sucursal(lote["sucursal_id"])
        if lote["sucursal_id"] != g.sucursal_activa_id:
            abort(403)

        es_controlado = lote["control_sanitario"] in (
            "CONTROLADO_G1",
            "CONTROLADO_G2",
            "CONTROLADO_G3",
        )
        if es_controlado and g.user["rol_clave"] != "FARMACEUTICO":
            abort(403)

        cantidad_actual = int(lote["cantidad_actual"])
        if cantidad_actual <= 0:
            flash("El lote no tiene existencias disponibles para dar de baja.", "error")
            return redirect(destino_redirect)

        if lote["fecha_caducidad"] >= date.today():
            flash(
                f"El lote {lote['numero_lote']} aún está vigente y no puede darse de baja como caducado.",
                "error",
            )
            return redirect(destino_redirect)

        if es_controlado:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT COALESCE(SUM(cantidad_actual), 0) AS saldo_total
                    FROM lotes
                    WHERE sucursal_id = %s AND producto_id = %s AND activo = 1
                    """,
                    (g.sucursal_activa_id, lote["producto_id"]),
                )
                saldo_antes = int(cursor.fetchone()["saldo_total"] or 0)
            saldo_resultante = max(0, saldo_antes - cantidad_actual)

        execute(
            """
            INSERT INTO movimientos_inventario (
                sucursal_id,
                lote_id,
                producto_id,
                tipo,
                cantidad,
                stock_anterior,
                stock_nuevo,
                costo_unitario,
                referencia_tipo,
                referencia_id,
                motivo,
                usuario_id
            ) VALUES (%s, %s, %s, 'SALIDA_CADUCADO', %s, %s, 0, %s, 'BAJA_CADUCIDAD', %s, %s, %s)
            """,
            (
                g.sucursal_activa_id,
                lote_id,
                lote["producto_id"],
                cantidad_actual,
                cantidad_actual,
                lote["costo_unitario"],
                lote_id,
                motivo,
                g.user["id"],
            ),
            commit=False,
        )

        if es_controlado:
            execute(
                """
                INSERT INTO libro_controlados (
                    sucursal_id,
                    producto_id,
                    lote_id,
                    tipo_movimiento,
                    cantidad,
                    saldo_anterior,
                    saldo_resultante,
                    responsable_sanitario_id,
                    observaciones
                ) VALUES (%s, %s, %s, 'BAJA_CADUCIDAD', %s, %s, %s, %s, %s)
                """,
                (
                    g.sucursal_activa_id,
                    lote["producto_id"],
                    lote_id,
                    cantidad_actual,
                    saldo_antes,
                    saldo_resultante,
                    g.user["id"],
                    f"Baja por caducidad lote {lote['numero_lote']}: {motivo}",
                ),
                commit=False,
            )

        execute(
            "UPDATE lotes SET cantidad_actual = 0, activo = 0 WHERE id = %s",
            (lote_id,),
            commit=False,
        )

        registrar_bitacora(
            modulo="INVENTARIO",
            accion="BAJA_CADUCADO",
            entidad="lotes",
            entidad_id=lote_id,
            detalle=(
                f"Baja directa por caducidad de {cantidad_actual} uds de {lote['nombre_comercial']} "
                f"(lote {lote['numero_lote']}, cad. {lote['fecha_caducidad']}). Motivo: {motivo}"
            ),
            sucursal_id=g.sucursal_activa_id,
            commit=False,
        )

    flash(
        f"Lote caducado {lote['numero_lote']} ({cantidad_actual} uds) dado de baja correctamente.",
        "success",
    )
    return redirect(destino_redirect)


@inventario_bp.route("/entrada", methods=["GET", "POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE", "ALMACEN")
def entrada():
    productos = query_all(
        """
        SELECT id, codigo_barras, nombre_comercial, concentracion, precio_compra_base
        FROM productos
        WHERE activo = 1
        ORDER BY nombre_comercial ASC
        """
    )

    form_data = {
        "producto_id": "",
        "numero_lote": "",
        "fecha_caducidad": "",
        "cantidad": "",
        "costo_unitario": "",
        "tipo_entrada": "ENTRADA_AJUSTE",
        "motivo": "",
    }

    if request.method == "POST":
        form_data = {
            "producto_id": request.form.get("producto_id", "").strip(),
            "numero_lote": request.form.get("numero_lote", "").strip().upper(),
            "fecha_caducidad": request.form.get("fecha_caducidad", "").strip(),
            "cantidad": request.form.get("cantidad", "").strip(),
            "costo_unitario": request.form.get("costo_unitario", "").strip(),
            "tipo_entrada": request.form.get("tipo_entrada", "ENTRADA_AJUSTE").strip(),
            "motivo": request.form.get("motivo", "").strip(),
        }

        errores = []

        try:
            producto_id = int(form_data["producto_id"])
        except ValueError:
            producto_id = None
        producto = (
            query_one(
                "SELECT id, nombre_comercial FROM productos WHERE id = %s AND activo = 1 LIMIT 1",
                (producto_id,),
            )
            if producto_id is not None
            else None
        )
        if producto is None:
            errores.append("Selecciona un producto activo válido.")

        if not form_data["numero_lote"] or len(form_data["numero_lote"]) > 60:
            errores.append("El número de lote es obligatorio (máximo 60 caracteres).")

        fecha_cad = _parse_fecha(form_data["fecha_caducidad"])
        if fecha_cad is None or fecha_cad <= date.today():
            errores.append("La fecha de caducidad debe ser una fecha futura válida.")

        try:
            cantidad = int(form_data["cantidad"])
            if cantidad <= 0:
                raise ValueError
        except ValueError:
            cantidad = None
            errores.append("La cantidad debe ser un número entero mayor a 0.")

        costo_dec = _parse_decimal(form_data["costo_unitario"])
        if costo_dec is None or costo_dec < Decimal("0.00"):
            errores.append("El costo unitario debe ser un número mayor o igual a 0.")

        if form_data["tipo_entrada"] not in ("ENTRADA_AJUSTE", "ENTRADA_COMPRA"):
            form_data["tipo_entrada"] = "ENTRADA_AJUSTE"

        motivo = form_data["motivo"] or "Entrada manual de lote"

        if errores:
            for err in errores:
                flash(err, "error")
            return render_template(
                "inventario/entrada.html",
                productos=productos,
                form_data=form_data,
                min_date=date.today().isoformat(),
            )

        with transaction() as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, fecha_caducidad, cantidad_inicial, cantidad_actual
                    FROM lotes
                    WHERE sucursal_id = %s AND producto_id = %s AND numero_lote = %s
                    FOR UPDATE
                    """,
                    (g.sucursal_activa_id, producto_id, form_data["numero_lote"]),
                )
                existente = cursor.fetchone()

            if existente is not None:
                if existente["fecha_caducidad"] != fecha_cad:
                    flash(
                        f"El lote '{form_data['numero_lote']}' ya existe en esta sucursal "
                        f"con fecha de caducidad {existente['fecha_caducidad']}. Usa otro número de lote.",
                        "error",
                    )
                    return render_template(
                        "inventario/entrada.html",
                        productos=productos,
                        form_data=form_data,
                        min_date=date.today().isoformat(),
                    )
                lote_id = existente["id"]
                stock_anterior = int(existente["cantidad_actual"])
                stock_nuevo = stock_anterior + cantidad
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
                    (cantidad, stock_nuevo, costo_dec, lote_id),
                    commit=False,
                )
            else:
                stock_anterior = 0
                stock_nuevo = cantidad
                lote_id = execute(
                    """
                    INSERT INTO lotes (
                        sucursal_id,
                        producto_id,
                        numero_lote,
                        fecha_caducidad,
                        cantidad_inicial,
                        cantidad_actual,
                        costo_unitario
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        g.sucursal_activa_id,
                        producto_id,
                        form_data["numero_lote"],
                        fecha_cad,
                        cantidad,
                        cantidad,
                        costo_dec,
                    ),
                    commit=False,
                )

            execute(
                """
                INSERT INTO movimientos_inventario (
                    sucursal_id,
                    lote_id,
                    producto_id,
                    tipo,
                    cantidad,
                    stock_anterior,
                    stock_nuevo,
                    costo_unitario,
                    referencia_tipo,
                    motivo,
                    usuario_id
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'ENTRADA_MANUAL', %s, %s)
                """,
                (
                    g.sucursal_activa_id,
                    lote_id,
                    producto_id,
                    form_data["tipo_entrada"],
                    cantidad,
                    stock_anterior,
                    stock_nuevo,
                    costo_dec,
                    motivo,
                    g.user["id"],
                ),
                commit=False,
            )

            registrar_bitacora(
                modulo="INVENTARIO",
                accion="ENTRADA_LOTE",
                entidad="lotes",
                entidad_id=lote_id,
                detalle=(
                    f"Entrada de {cantidad} uds de {producto['nombre_comercial']} "
                    f"(lote {form_data['numero_lote']}, cad. {fecha_cad}, costo {costo_dec})"
                ),
                sucursal_id=g.sucursal_activa_id,
                commit=False,
            )

        flash(
            f"Entrada registrada: {cantidad} unidades de '{producto['nombre_comercial']}' "
            f"(lote {form_data['numero_lote']}).",
            "success",
        )
        return redirect(url_for("inventario.listar"))

    return render_template(
        "inventario/entrada.html",
        productos=productos,
        form_data=form_data,
        min_date=date.today().isoformat(),
    )


@inventario_bp.route("/movimientos", methods=["GET", "POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE", "FARMACEUTICO", "ALMACEN")
def movimientos():
    es_matriz = bool(g.user.get("acceso_todas_sucursales"))

    if request.method == "POST":
        lote_id_raw = request.form.get("lote_id", "").strip()
        tipo = request.form.get("tipo", "").strip()
        cantidad_raw = request.form.get("cantidad", "").strip()
        motivo = request.form.get("motivo", "").strip()

        errores = []
        try:
            lote_id = int(lote_id_raw)
        except ValueError:
            lote_id = None
            errores.append("Selecciona un lote válido.")

        if tipo not in TIPOS_MOVIMIENTO_MANUAL_VALIDOS:
            errores.append("Selecciona un tipo de movimiento manual válido.")

        try:
            cantidad = int(cantidad_raw)
            if cantidad <= 0:
                raise ValueError
        except ValueError:
            cantidad = None
            errores.append("La cantidad debe ser un entero mayor a 0.")

        if not motivo:
            errores.append("El motivo es obligatorio para mermas, caducados y ajustes.")

        if errores:
            for err in errores:
                flash(err, "error")
            return redirect(url_for("inventario.movimientos"))

        with transaction() as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT l.id, l.sucursal_id, l.producto_id, l.numero_lote,
                           l.cantidad_actual, l.costo_unitario, p.nombre_comercial
                    FROM lotes l
                    INNER JOIN productos p ON p.id = l.producto_id
                    WHERE l.id = %s
                    FOR UPDATE
                    """,
                    (lote_id,),
                )
                lote = cursor.fetchone()

            if lote is None:
                abort(404)

            validar_acceso_sucursal(lote["sucursal_id"])
            if lote["sucursal_id"] != g.sucursal_activa_id:
                abort(403)

            stock_anterior = int(lote["cantidad_actual"])
            if tipo.startswith("SALIDA_"):
                if cantidad > stock_anterior:
                    flash(
                        f"Stock insuficiente en el lote {lote['numero_lote']} "
                        f"(disponible: {stock_anterior}).",
                        "error",
                    )
                    return redirect(url_for("inventario.movimientos"))
                stock_nuevo = stock_anterior - cantidad
            else:
                stock_nuevo = stock_anterior + cantidad

            execute(
                "UPDATE lotes SET cantidad_actual = %s WHERE id = %s",
                (stock_nuevo, lote_id),
                commit=False,
            )

            mov_id = execute(
                """
                INSERT INTO movimientos_inventario (
                    sucursal_id,
                    lote_id,
                    producto_id,
                    tipo,
                    cantidad,
                    stock_anterior,
                    stock_nuevo,
                    costo_unitario,
                    referencia_tipo,
                    motivo,
                    usuario_id
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'AJUSTE_MANUAL', %s, %s)
                """,
                (
                    g.sucursal_activa_id,
                    lote_id,
                    lote["producto_id"],
                    tipo,
                    cantidad,
                    stock_anterior,
                    stock_nuevo,
                    lote["costo_unitario"],
                    motivo,
                    g.user["id"],
                ),
                commit=False,
            )

            registrar_bitacora(
                modulo="INVENTARIO",
                accion=tipo,
                entidad="movimientos_inventario",
                entidad_id=mov_id,
                detalle=(
                    f"{tipo} de {cantidad} uds en {lote['nombre_comercial']} "
                    f"(lote {lote['numero_lote']}, {stock_anterior} -> {stock_nuevo}). Motivo: {motivo}"
                ),
                sucursal_id=g.sucursal_activa_id,
                commit=False,
            )

        flash(f"Movimiento {tipo} registrado correctamente.", "success")
        return redirect(url_for("inventario.movimientos"))

    # Filtros GET para el Kardex
    sucursal_filtro_raw = request.args.get("sucursal_id", "").strip()
    producto_filtro_raw = request.args.get("producto_id", "").strip()
    tipo_filtro = request.args.get("tipo", "").strip()
    fecha_inicio = request.args.get("fecha_inicio", "").strip()
    fecha_fin = request.args.get("fecha_fin", "").strip()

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
            filtros.append("m.sucursal_id = %s")
            params.append(sucursal_filtro_id)
    else:
        if sucursal_filtro_raw:
            validar_acceso_sucursal(sucursal_filtro_raw)
        filtros.append("m.sucursal_id = %s")
        params.append(g.sucursal_activa_id)

    producto_filtro_id = None
    if producto_filtro_raw:
        try:
            producto_filtro_id = int(producto_filtro_raw)
            filtros.append("m.producto_id = %s")
            params.append(producto_filtro_id)
        except ValueError:
            producto_filtro_id = None

    if tipo_filtro in TIPOS_MOVIMIENTO:
        filtros.append("m.tipo = %s")
        params.append(tipo_filtro)
    else:
        tipo_filtro = ""

    if fecha_inicio and _parse_fecha(fecha_inicio):
        filtros.append("DATE(m.fecha) >= %s")
        params.append(fecha_inicio)
    else:
        fecha_inicio = ""

    if fecha_fin and _parse_fecha(fecha_fin):
        filtros.append("DATE(m.fecha) <= %s")
        params.append(fecha_fin)
    else:
        fecha_fin = ""

    where_clause = f"WHERE {' AND '.join(filtros)}" if filtros else ""

    historial = query_all(
        f"""
        SELECT
            m.id,
            m.fecha,
            s.clave AS sucursal_clave,
            p.nombre_comercial,
            l.numero_lote,
            m.tipo,
            m.cantidad,
            m.stock_anterior,
            m.stock_nuevo,
            m.costo_unitario,
            m.referencia_tipo,
            m.referencia_id,
            m.motivo,
            u.username
        FROM movimientos_inventario m
        INNER JOIN sucursales s ON s.id = m.sucursal_id
        INNER JOIN productos p ON p.id = m.producto_id
        INNER JOIN lotes l ON l.id = m.lote_id
        INNER JOIN usuarios u ON u.id = m.usuario_id
        {where_clause}
        ORDER BY m.fecha DESC, m.id DESC
        LIMIT 200
        """,
        tuple(params),
    )

    lotes_sucursal = query_all(
        """
        SELECT
            l.id,
            l.numero_lote,
            l.fecha_caducidad,
            l.cantidad_actual,
            p.nombre_comercial,
            DATEDIFF(l.fecha_caducidad, CURDATE()) AS dias_restantes
        FROM lotes l
        INNER JOIN productos p ON p.id = l.producto_id
        WHERE l.sucursal_id = %s AND l.activo = 1
        ORDER BY p.nombre_comercial ASC, l.fecha_caducidad ASC
        """,
        (g.sucursal_activa_id,),
    )

    productos = query_all(
        "SELECT id, nombre_comercial FROM productos ORDER BY nombre_comercial ASC"
    )
    sucursales = (
        query_all("SELECT id, clave, nombre FROM sucursales ORDER BY es_matriz DESC, id ASC")
        if es_matriz
        else []
    )

    return render_template(
        "inventario/movimientos.html",
        historial=historial,
        lotes_sucursal=lotes_sucursal,
        productos=productos,
        sucursales=sucursales,
        tipos_movimiento=TIPOS_MOVIMIENTO,
        tipos_manuales=TIPOS_MOVIMIENTO_MANUAL,
        sucursal_filtro_id=sucursal_filtro_id,
        producto_filtro_id=producto_filtro_id,
        tipo_filtro=tipo_filtro,
        fecha_inicio=fecha_inicio,
        fecha_fin=fecha_fin,
        es_matriz=es_matriz,
    )


@inventario_bp.route("/conteo", methods=["GET", "POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE", "ALMACEN")
def conteo():
    if request.method == "POST":
        observaciones = request.form.get("observaciones", "").strip() or None
        entradas_conteo = []

        for key, value in request.form.items():
            if not key.startswith("fisica_"):
                continue
            valor_str = value.strip()
            if valor_str == "":
                continue
            try:
                lote_id = int(key.replace("fisica_", "", 1))
                cantidad_fisica = int(valor_str)
                if cantidad_fisica < 0:
                    raise ValueError
            except ValueError:
                flash("Las cantidades físicas deben ser enteros mayores o iguales a 0.", "error")
                return redirect(url_for("inventario.conteo"))

            motivo_lote = request.form.get(f"motivo_{lote_id}", "").strip() or None
            entradas_conteo.append((lote_id, cantidad_fisica, motivo_lote))

        if not entradas_conteo:
            flash("Captura al menos una cantidad física para aplicar el conteo.", "error")
            return redirect(url_for("inventario.conteo"))

        ajustes_aplicados = 0
        with transaction() as conn:
            lotes_verificados = []
            with conn.cursor() as cursor:
                for lote_id, cantidad_fisica, motivo_lote in entradas_conteo:
                    cursor.execute(
                        """
                        SELECT l.id, l.sucursal_id, l.producto_id, l.numero_lote,
                               l.cantidad_actual, l.costo_unitario, p.nombre_comercial
                        FROM lotes l
                        INNER JOIN productos p ON p.id = l.producto_id
                        WHERE l.id = %s
                        FOR UPDATE
                        """,
                        (lote_id,),
                    )
                    lote = cursor.fetchone()
                    if lote is None:
                        abort(404)
                    validar_acceso_sucursal(lote["sucursal_id"])
                    if lote["sucursal_id"] != g.sucursal_activa_id:
                        abort(403)
                    lotes_verificados.append((lote, cantidad_fisica, motivo_lote))

            folio = generar_folio(g.sucursal_activa_id, "CONTEO", conn=conn)

            conteo_id = execute(
                """
                INSERT INTO conteos_fisicos (
                    sucursal_id,
                    folio,
                    usuario_id,
                    estado,
                    observaciones,
                    fecha_aplicacion
                ) VALUES (%s, %s, %s, 'APLICADO', %s, NOW())
                """,
                (g.sucursal_activa_id, folio, g.user["id"], observaciones),
                commit=False,
            )

            for lote, cantidad_fisica, motivo_lote in lotes_verificados:
                cantidad_sistema = int(lote["cantidad_actual"])
                diferencia = cantidad_fisica - cantidad_sistema
                motivo_final = motivo_lote or observaciones or f"Conteo físico {folio}"

                execute(
                    """
                    INSERT INTO conteos_fisicos_detalle (
                        conteo_id,
                        lote_id,
                        cantidad_sistema,
                        cantidad_fisica,
                        diferencia,
                        motivo
                    ) VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        conteo_id,
                        lote["id"],
                        cantidad_sistema,
                        cantidad_fisica,
                        diferencia,
                        motivo_final,
                    ),
                    commit=False,
                )

                if diferencia != 0:
                    ajustes_aplicados += 1
                    tipo_ajuste = "ENTRADA_AJUSTE" if diferencia > 0 else "SALIDA_AJUSTE"
                    execute(
                        "UPDATE lotes SET cantidad_actual = %s WHERE id = %s",
                        (cantidad_fisica, lote["id"]),
                        commit=False,
                    )
                    execute(
                        """
                        INSERT INTO movimientos_inventario (
                            sucursal_id,
                            lote_id,
                            producto_id,
                            tipo,
                            cantidad,
                            stock_anterior,
                            stock_nuevo,
                            costo_unitario,
                            referencia_tipo,
                            referencia_id,
                            motivo,
                            usuario_id
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'CONTEO', %s, %s, %s)
                        """,
                        (
                            g.sucursal_activa_id,
                            lote["id"],
                            lote["producto_id"],
                            tipo_ajuste,
                            abs(diferencia),
                            cantidad_sistema,
                            cantidad_fisica,
                            lote["costo_unitario"],
                            conteo_id,
                            motivo_final,
                            g.user["id"],
                        ),
                        commit=False,
                    )

            registrar_bitacora(
                modulo="INVENTARIO",
                accion="APLICAR_CONTEO_FISICO",
                entidad="conteos_fisicos",
                entidad_id=conteo_id,
                detalle=(
                    f"Conteo físico {folio} aplicado en {g.sucursal_activa['clave']}: "
                    f"{len(lotes_verificados)} lotes revisados, {ajustes_aplicados} ajustes generados"
                ),
                sucursal_id=g.sucursal_activa_id,
                commit=False,
            )

        flash(
            f"Conteo físico {folio} aplicado ({len(lotes_verificados)} lotes revisados, "
            f"{ajustes_aplicados} ajustes aplicados).",
            "success",
        )
        return redirect(url_for("inventario.conteo"))

    q = request.args.get("q", "").strip()
    filtros = ["l.sucursal_id = %s", "l.activo = 1"]
    params = [g.sucursal_activa_id]
    if q:
        like_q = f"%{q}%"
        filtros.append(
            "(p.codigo_barras LIKE %s OR p.nombre_comercial LIKE %s OR l.numero_lote LIKE %s)"
        )
        params.extend([like_q, like_q, like_q])

    lotes = query_all(
        f"""
        SELECT
            l.id,
            l.numero_lote,
            l.fecha_caducidad,
            l.cantidad_actual,
            p.codigo_barras,
            p.nombre_comercial,
            p.presentacion,
            psc.ubicacion_anaquel
        FROM lotes l
        INNER JOIN productos p ON p.id = l.producto_id
        LEFT JOIN producto_sucursal_config psc
            ON psc.sucursal_id = l.sucursal_id AND psc.producto_id = l.producto_id
        WHERE {' AND '.join(filtros)}
        ORDER BY p.nombre_comercial ASC, l.fecha_caducidad ASC
        """,
        tuple(params),
    )

    conteos_recientes = query_all(
        """
        SELECT
            cf.id,
            cf.folio,
            cf.estado,
            cf.observaciones,
            cf.fecha_aplicacion,
            u.username,
            COUNT(cfd.id) AS total_lotes,
            SUM(CASE WHEN cfd.diferencia <> 0 THEN 1 ELSE 0 END) AS lotes_con_diferencia
        FROM conteos_fisicos cf
        INNER JOIN usuarios u ON u.id = cf.usuario_id
        LEFT JOIN conteos_fisicos_detalle cfd ON cfd.conteo_id = cf.id
        WHERE cf.sucursal_id = %s
        GROUP BY cf.id, cf.folio, cf.estado, cf.observaciones, cf.fecha_aplicacion, u.username
        ORDER BY cf.id DESC
        LIMIT 15
        """,
        (g.sucursal_activa_id,),
    )

    return render_template(
        "inventario/conteo.html",
        lotes=lotes,
        conteos_recientes=conteos_recientes,
        q=q,
    )
