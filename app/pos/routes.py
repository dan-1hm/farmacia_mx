import json
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from flask import abort, flash, g, jsonify, redirect, render_template, request, url_for

from app.db import execute, query_all, query_one, transaction
from app.inventario.services import generar_folio
from app.pos import pos_bp
from app.pos.services import (
    PosError,
    ROLES_CANCELACION,
    ROLES_DESCUENTO,
    cancelar_o_devolver_venta,
    procesar_venta,
)
from app.utils.auditoria import registrar_bitacora
from app.utils.permisos import (
    login_required,
    requiere_sucursal_activa,
    roles_requeridos,
    validar_acceso_sucursal,
)

Q2 = Decimal("0.01")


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


def _obtener_turnos_abiertos_sucursal(sucursal_id: int):
    return query_all(
        """
        SELECT
            tc.id,
            tc.sucursal_id,
            tc.caja_id,
            tc.folio,
            tc.usuario_id,
            tc.fecha_apertura,
            tc.fondo_inicial,
            tc.total_efectivo_esperado,
            tc.total_tarjeta_esperado,
            tc.total_transferencia_esperado,
            tc.total_credito_esperado,
            tc.total_retiros,
            tc.estado,
            c.nombre AS caja_nombre,
            u.username,
            u.nombre_completo AS usuario_nombre
        FROM turnos_caja tc
        INNER JOIN cajas c ON c.id = tc.caja_id
        INNER JOIN usuarios u ON u.id = tc.usuario_id
        WHERE tc.sucursal_id = %s AND tc.estado = 'ABIERTO'
        ORDER BY (tc.usuario_id = %s) DESC, tc.id DESC
        """,
        (sucursal_id, g.user["id"]),
    )


@pos_bp.route("", methods=["GET"])
@pos_bp.route("/", methods=["GET"])
@login_required
@requiere_sucursal_activa
def index():
    turnos_abiertos = _obtener_turnos_abiertos_sucursal(g.sucursal_activa_id)
    turno_activo = turnos_abiertos[0] if turnos_abiertos else None

    clientes = query_all(
        """
        SELECT
            id,
            nombre_completo,
            telefono,
            credito_activo,
            limite_credito,
            saldo_actual,
            (limite_credito - saldo_actual) AS credito_disponible,
            dias_credito
        FROM clientes
        WHERE activo = 1
        ORDER BY credito_activo DESC, nombre_completo ASC
        """
    )

    puede_descuento = g.user["rol_clave"] in ROLES_DESCUENTO
    es_farmaceutico = g.user["rol_clave"] == "FARMACEUTICO"

    return render_template(
        "pos/index.html",
        turnos_abiertos=turnos_abiertos,
        turno_activo=turno_activo,
        clientes=clientes,
        puede_descuento=puede_descuento,
        es_farmaceutico=es_farmaceutico,
    )


@pos_bp.route("/vender", methods=["POST"])
@login_required
@requiere_sucursal_activa
def vender():
    es_json = request.is_json
    payload = request.get_json(silent=True) if es_json else None

    if payload is not None:
        items_solicitados = payload.get("items") or []
        forma_pago = payload.get("forma_pago", "EFECTIVO")
        cliente_id = payload.get("cliente_id")
        monto_recibido = payload.get("monto_recibido")
        descuento_global = payload.get("descuento_global", 0)
        turno_caja_id = payload.get("turno_caja_id")
        datos_receta = payload.get("receta")
    else:
        items_raw = request.form.get("items_json", "[]")
        try:
            items_solicitados = json.loads(items_raw)
        except json.JSONDecodeError:
            items_solicitados = []
        forma_pago = request.form.get("forma_pago", "EFECTIVO")
        cliente_id = request.form.get("cliente_id")
        monto_recibido = request.form.get("monto_recibido")
        descuento_global = request.form.get("descuento_global", "0")
        turno_caja_id = request.form.get("turno_caja_id")

        receta_fields = {
            "folio_receta": request.form.get("folio_receta", "").strip(),
            "nombre_medico": request.form.get("nombre_medico", "").strip(),
            "cedula_profesional": request.form.get("cedula_profesional", "").strip(),
            "institucion": request.form.get("institucion", "").strip(),
            "fecha_emision": request.form.get("fecha_emision", "").strip(),
            "nombre_paciente": request.form.get("nombre_paciente", "").strip(),
        }
        datos_receta = receta_fields if any(receta_fields.values()) else None

    if not turno_caja_id:
        turnos_abiertos = _obtener_turnos_abiertos_sucursal(g.sucursal_activa_id)
        if turnos_abiertos:
            turno_caja_id = turnos_abiertos[0]["id"]

    try:
        turno_id_int = int(turno_caja_id)
    except (TypeError, ValueError):
        msg = "No existe un turno de caja abierto en la sucursal activa."
        if es_json:
            return jsonify({"ok": False, "error": msg}), 400
        flash(msg, "error")
        return redirect(url_for("pos.index"))

    try:
        resultado = procesar_venta(
            sucursal_id=g.sucursal_activa_id,
            turno_caja_id=turno_id_int,
            usuario=g.user,
            items_solicitados=items_solicitados,
            forma_pago=forma_pago,
            cliente_id=cliente_id,
            monto_recibido=monto_recibido,
            descuento_global=descuento_global,
            datos_receta=datos_receta,
        )
    except PosError as err:
        if es_json:
            return jsonify({"ok": False, "error": str(err)}), err.status_code
        flash(str(err), "error")
        return redirect(url_for("pos.index"))
    except ValueError as err:
        if es_json:
            return jsonify({"ok": False, "error": str(err)}), 400
        flash(str(err), "error")
        return redirect(url_for("pos.index"))

    ticket_url = url_for("pos.ticket", venta_id=resultado["venta_id"])
    if es_json:
        return jsonify(
            {
                "ok": True,
                "venta_id": resultado["venta_id"],
                "folio": resultado["folio"],
                "total": float(resultado["total"]),
                "cambio": float(resultado["cambio"]),
                "ticket_url": ticket_url,
            }
        )

    flash(f"Venta {resultado['folio']} completada por ${resultado['total']:.2f}.", "success")
    return redirect(ticket_url)


@pos_bp.route("/ticket/<int:venta_id>", methods=["GET"])
@login_required
@requiere_sucursal_activa
def ticket(venta_id: int):
    venta = query_one(
        """
        SELECT
            v.id,
            v.sucursal_id,
            v.folio,
            v.fecha,
            v.subtotal,
            v.descuento_total,
            v.iva_total,
            v.total,
            v.forma_pago,
            v.monto_recibido,
            v.cambio,
            v.fecha_vencimiento_credito,
            v.estado,
            v.motivo_cancelacion,
            s.clave AS sucursal_clave,
            s.nombre AS sucursal_nombre,
            s.direccion AS sucursal_direccion,
            s.telefono AS sucursal_telefono,
            s.responsable_sanitario,
            s.cedula_responsable,
            s.aviso_funcionamiento,
            u.username AS cajero_username,
            u.nombre_completo AS cajero_nombre,
            c.nombre_completo AS cliente_nombre,
            tc.folio AS turno_folio
        FROM ventas v
        INNER JOIN sucursales s ON s.id = v.sucursal_id
        INNER JOIN usuarios u ON u.id = v.usuario_id
        INNER JOIN turnos_caja tc ON tc.id = v.turno_caja_id
        LEFT JOIN clientes c ON c.id = v.cliente_id
        WHERE v.id = %s
        LIMIT 1
        """,
        (venta_id,),
    )
    if venta is None:
        abort(404)

    validar_acceso_sucursal(venta["sucursal_id"])

    detalles = query_all(
        """
        SELECT
            vd.id,
            vd.cantidad,
            vd.cantidad_devuelta,
            vd.precio_unitario,
            vd.descuento_linea,
            vd.tasa_iva,
            vd.iva_linea,
            vd.subtotal_linea,
            p.codigo_barras,
            p.nombre_comercial,
            p.presentacion,
            p.control_sanitario,
            l.numero_lote,
            l.fecha_caducidad
        FROM ventas_detalle vd
        INNER JOIN productos p ON p.id = vd.producto_id
        INNER JOIN lotes l ON l.id = vd.lote_id
        WHERE vd.venta_id = %s
        ORDER BY vd.id ASC
        """,
        (venta_id,),
    )

    receta = query_one(
        """
        SELECT
            folio_receta,
            nombre_medico,
            cedula_profesional,
            institucion,
            fecha_emision,
            nombre_paciente,
            es_retenida,
            estado
        FROM recetas
        WHERE venta_id = %s
        LIMIT 1
        """,
        (venta_id,),
    )

    return render_template(
        "pos/ticket.html",
        venta=venta,
        detalles=detalles,
        receta=receta,
    )


@pos_bp.route("/ventas", methods=["GET"])
@login_required
@requiere_sucursal_activa
def ventas_listar():
    folio_q = request.args.get("folio", "").strip()
    forma_pago = request.args.get("forma_pago", "").strip()
    estado = request.args.get("estado", "").strip()
    fecha_inicio = request.args.get("fecha_inicio", "").strip()
    fecha_fin = request.args.get("fecha_fin", "").strip()

    filtros = ["v.sucursal_id = %s"]
    params = [g.sucursal_activa_id]

    if folio_q:
        filtros.append("v.folio LIKE %s")
        params.append(f"%{folio_q}%")
    if forma_pago in ("EFECTIVO", "TARJETA", "TRANSFERENCIA", "CREDITO"):
        filtros.append("v.forma_pago = %s")
        params.append(forma_pago)
    else:
        forma_pago = ""
    if estado in ("COMPLETADA", "CANCELADA", "DEVOLUCION_PARCIAL"):
        filtros.append("v.estado = %s")
        params.append(estado)
    else:
        estado = ""
    if fecha_inicio and _parse_fecha(fecha_inicio):
        filtros.append("DATE(v.fecha) >= %s")
        params.append(fecha_inicio)
    else:
        fecha_inicio = ""
    if fecha_fin and _parse_fecha(fecha_fin):
        filtros.append("DATE(v.fecha) <= %s")
        params.append(fecha_fin)
    else:
        fecha_fin = ""

    ventas = query_all(
        f"""
        SELECT
            v.id,
            v.folio,
            v.fecha,
            v.subtotal,
            v.descuento_total,
            v.iva_total,
            v.total,
            v.forma_pago,
            v.estado,
            u.username AS cajero_username,
            c.nombre_completo AS cliente_nombre
        FROM ventas v
        INNER JOIN usuarios u ON u.id = v.usuario_id
        LEFT JOIN clientes c ON c.id = v.cliente_id
        WHERE {' AND '.join(filtros)}
        ORDER BY v.fecha DESC, v.id DESC
        LIMIT 150
        """,
        tuple(params),
    )

    puede_cancelar = g.user["rol_clave"] in ROLES_CANCELACION
    return render_template(
        "pos/ventas.html",
        ventas=ventas,
        folio_q=folio_q,
        forma_pago=forma_pago,
        estado=estado,
        fecha_inicio=fecha_inicio,
        fecha_fin=fecha_fin,
        puede_cancelar=puede_cancelar,
    )


@pos_bp.route("/ventas/<int:venta_id>/devolver", methods=["GET", "POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE")
def venta_devolver(venta_id: int):
    venta = query_one(
        """
        SELECT
            v.id,
            v.sucursal_id,
            v.folio,
            v.fecha,
            v.subtotal,
            v.descuento_total,
            v.iva_total,
            v.total,
            v.forma_pago,
            v.estado,
            v.motivo_cancelacion,
            u.nombre_completo AS cajero_nombre,
            c.nombre_completo AS cliente_nombre
        FROM ventas v
        INNER JOIN usuarios u ON u.id = v.usuario_id
        LEFT JOIN clientes c ON c.id = v.cliente_id
        WHERE v.id = %s
        LIMIT 1
        """,
        (venta_id,),
    )
    if venta is None:
        abort(404)

    validar_acceso_sucursal(venta["sucursal_id"])
    if venta["sucursal_id"] != g.sucursal_activa_id:
        abort(403)

    detalles = query_all(
        """
        SELECT
            vd.id,
            vd.producto_id,
            vd.lote_id,
            vd.cantidad,
            vd.cantidad_devuelta,
            (vd.cantidad - vd.cantidad_devuelta) AS pendiente_devolver,
            vd.precio_unitario,
            vd.subtotal_linea,
            vd.iva_linea,
            p.nombre_comercial,
            l.numero_lote
        FROM ventas_detalle vd
        INNER JOIN productos p ON p.id = vd.producto_id
        INNER JOIN lotes l ON l.id = vd.lote_id
        WHERE vd.venta_id = %s
        ORDER BY vd.id ASC
        """,
        (venta_id,),
    )

    if request.method == "POST":
        modo = request.form.get("modo", "total").strip()
        motivo = request.form.get("motivo", "").strip()

        devoluciones = None
        if modo == "parcial":
            devoluciones = {}
            for d in detalles:
                raw_qty = request.form.get(f"devolver_{d['id']}", "0").strip()
                if raw_qty == "":
                    raw_qty = "0"
                try:
                    qty = int(raw_qty)
                except ValueError:
                    flash("Cantidad inválida en devolución parcial.", "error")
                    return render_template("pos/devolver.html", venta=venta, detalles=detalles)
                if qty > 0:
                    devoluciones[d["id"]] = qty

        try:
            res = cancelar_o_devolver_venta(
                venta_id=venta_id,
                sucursal_id=g.sucursal_activa_id,
                usuario=g.user,
                motivo=motivo,
                devoluciones=devoluciones,
            )
        except PosError as err:
            if err.status_code == 403:
                abort(403)
            flash(str(err), "error")
            return render_template("pos/devolver.html", venta=venta, detalles=detalles)

        flash(
            f"Operación aplicada en venta {res['folio']} ({res['estado']}): "
            f"{res['unidades_devueltas']} unidades regresadas al lote original "
            f"(${res['monto_devuelto']:.2f}).",
            "success",
        )
        return redirect(url_for("pos.ventas_listar"))

    return render_template("pos/devolver.html", venta=venta, detalles=detalles)


@pos_bp.route("/turnos", methods=["GET", "POST"])
@login_required
@requiere_sucursal_activa
def turnos():
    if request.method == "POST":
        accion = request.form.get("accion", "").strip()

        if accion == "abrir":
            caja_id_raw = request.form.get("caja_id", "").strip()
            fondo_dec = _parse_decimal(request.form.get("fondo_inicial", "0"))
            observaciones = request.form.get("observaciones", "").strip() or None

            try:
                caja_id = int(caja_id_raw)
            except ValueError:
                flash("Selecciona una caja válida.", "error")
                return redirect(url_for("pos.turnos"))

            if fondo_dec is None or fondo_dec < Decimal("0.00"):
                flash("El fondo inicial debe ser un monto mayor o igual a 0.", "error")
                return redirect(url_for("pos.turnos"))

            caja = query_one(
                "SELECT id, sucursal_id, nombre, activa FROM cajas WHERE id = %s LIMIT 1",
                (caja_id,),
            )
            if caja is None or not caja["activa"]:
                flash("La caja seleccionada no está disponible.", "error")
                return redirect(url_for("pos.turnos"))

            validar_acceso_sucursal(caja["sucursal_id"])
            if caja["sucursal_id"] != g.sucursal_activa_id:
                abort(403)

            with transaction() as conn:
                with conn.cursor() as cursor:
                    cursor.execute(
                        """
                        SELECT id, folio
                        FROM turnos_caja
                        WHERE caja_id = %s AND estado = 'ABIERTO'
                        FOR UPDATE
                        """,
                        (caja_id,),
                    )
                    turno_existente = cursor.fetchone()

                if turno_existente is not None:
                    flash(
                        f"La caja '{caja['nombre']}' ya tiene un turno abierto ({turno_existente['folio']}).",
                        "error",
                    )
                    return redirect(url_for("pos.turnos"))

                folio = generar_folio(g.sucursal_activa_id, "CORTE", conn=conn)
                turno_id = execute(
                    """
                    INSERT INTO turnos_caja (
                        sucursal_id,
                        caja_id,
                        folio,
                        usuario_id,
                        fondo_inicial,
                        estado,
                        observaciones
                    ) VALUES (%s, %s, %s, %s, %s, 'ABIERTO', %s)
                    """,
                    (
                        g.sucursal_activa_id,
                        caja_id,
                        folio,
                        g.user["id"],
                        fondo_dec,
                        observaciones,
                    ),
                    commit=False,
                )

                registrar_bitacora(
                    modulo="POS",
                    accion="APERTURA_TURNO",
                    entidad="turnos_caja",
                    entidad_id=turno_id,
                    detalle=f"Apertura de turno {folio} en {caja['nombre']} con fondo ${fondo_dec:.2f}",
                    sucursal_id=g.sucursal_activa_id,
                    commit=False,
                )

            flash(f"Turno {folio} abierto correctamente en {caja['nombre']}.", "success")
            return redirect(url_for("pos.turnos"))

        if accion == "retiro":
            turno_id_raw = request.form.get("turno_caja_id", "").strip()
            monto_dec = _parse_decimal(request.form.get("monto", ""))
            motivo = request.form.get("motivo", "").strip()

            try:
                turno_id = int(turno_id_raw)
            except ValueError:
                flash("Turno de caja inválido.", "error")
                return redirect(url_for("pos.turnos"))

            if monto_dec is None or monto_dec <= Decimal("0.00"):
                flash("El monto del retiro debe ser mayor a 0.", "error")
                return redirect(url_for("pos.turnos"))
            if not motivo:
                flash("El motivo del retiro es obligatorio.", "error")
                return redirect(url_for("pos.turnos"))

            with transaction() as conn:
                with conn.cursor() as cursor:
                    cursor.execute(
                        """
                        SELECT id, sucursal_id, folio, estado
                        FROM turnos_caja
                        WHERE id = %s
                        FOR UPDATE
                        """,
                        (turno_id,),
                    )
                    turno = cursor.fetchone()

                if turno is None:
                    abort(404)
                validar_acceso_sucursal(turno["sucursal_id"])
                if turno["sucursal_id"] != g.sucursal_activa_id:
                    abort(403)
                if turno["estado"] != "ABIERTO":
                    flash("No se pueden registrar retiros en un turno cerrado.", "error")
                    return redirect(url_for("pos.turnos"))

                retiro_id = execute(
                    """
                    INSERT INTO retiros_caja (
                        sucursal_id,
                        turno_caja_id,
                        monto,
                        motivo,
                        usuario_id
                    ) VALUES (%s, %s, %s, %s, %s)
                    """,
                    (g.sucursal_activa_id, turno_id, monto_dec, motivo, g.user["id"]),
                    commit=False,
                )
                execute(
                    "UPDATE turnos_caja SET total_retiros = total_retiros + %s WHERE id = %s",
                    (monto_dec, turno_id),
                    commit=False,
                )
                registrar_bitacora(
                    modulo="POS",
                    accion="RETIRO_CAJA",
                    entidad="retiros_caja",
                    entidad_id=retiro_id,
                    detalle=f"Retiro de ${monto_dec:.2f} en turno {turno['folio']}. Motivo: {motivo}",
                    sucursal_id=g.sucursal_activa_id,
                    commit=False,
                )

            flash(f"Retiro de ${monto_dec:.2f} registrado correctamente.", "success")
            return redirect(url_for("pos.turnos"))

        if accion == "cerrar":
            turno_id_raw = request.form.get("turno_caja_id", "").strip()
            contado_dec = _parse_decimal(request.form.get("efectivo_contado", ""))
            observaciones = request.form.get("observaciones", "").strip() or None

            try:
                turno_id = int(turno_id_raw)
            except ValueError:
                flash("Turno de caja inválido.", "error")
                return redirect(url_for("pos.turnos"))

            if contado_dec is None or contado_dec < Decimal("0.00"):
                flash("El efectivo contado debe ser un monto mayor o igual a 0.", "error")
                return redirect(url_for("pos.turnos"))

            with transaction() as conn:
                with conn.cursor() as cursor:
                    cursor.execute(
                        """
                        SELECT
                            id, sucursal_id, folio, estado, fondo_inicial,
                            total_efectivo_esperado, total_retiros
                        FROM turnos_caja
                        WHERE id = %s
                        FOR UPDATE
                        """,
                        (turno_id,),
                    )
                    turno = cursor.fetchone()

                if turno is None:
                    abort(404)
                validar_acceso_sucursal(turno["sucursal_id"])
                if turno["sucursal_id"] != g.sucursal_activa_id:
                    abort(403)
                if turno["estado"] != "ABIERTO":
                    flash("Este turno ya se encuentra cerrado.", "error")
                    return redirect(url_for("pos.turnos"))

                efectivo_esperado = (
                    turno["fondo_inicial"]
                    + turno["total_efectivo_esperado"]
                    - turno["total_retiros"]
                ).quantize(Q2, rounding=ROUND_HALF_UP)
                diferencia = (contado_dec - efectivo_esperado).quantize(Q2, rounding=ROUND_HALF_UP)

                execute(
                    """
                    UPDATE turnos_caja
                    SET
                        efectivo_contado = %s,
                        diferencia = %s,
                        estado = 'CERRADO',
                        fecha_cierre = NOW(),
                        observaciones = COALESCE(%s, observaciones)
                    WHERE id = %s
                    """,
                    (contado_dec, diferencia, observaciones, turno_id),
                    commit=False,
                )

                registrar_bitacora(
                    modulo="POS",
                    accion="CORTE_CAJA",
                    entidad="turnos_caja",
                    entidad_id=turno_id,
                    detalle=(
                        f"Corte de turno {turno['folio']}: esperado ${efectivo_esperado:.2f}, "
                        f"contado ${contado_dec:.2f}, diferencia ${diferencia:.2f}"
                    ),
                    sucursal_id=g.sucursal_activa_id,
                    commit=False,
                )

            flash(
                f"Corte {turno['folio']} cerrado. Efectivo esperado: ${efectivo_esperado:.2f}, "
                f"contado: ${contado_dec:.2f}, diferencia: ${diferencia:.2f}.",
                "success",
            )
            return redirect(url_for("pos.turnos"))

        flash("Acción de turno no reconocida.", "error")
        return redirect(url_for("pos.turnos"))

    # GET /pos/turnos
    cajas = query_all(
        """
        SELECT id, nombre
        FROM cajas
        WHERE sucursal_id = %s AND activa = 1
        ORDER BY id ASC
        """,
        (g.sucursal_activa_id,),
    )

    turnos_abiertos = _obtener_turnos_abiertos_sucursal(g.sucursal_activa_id)
    for t in turnos_abiertos:
        t["efectivo_en_caja_esperado"] = (
            t["fondo_inicial"] + t["total_efectivo_esperado"] - t["total_retiros"]
        ).quantize(Q2, rounding=ROUND_HALF_UP)
        t["retiros"] = query_all(
            """
            SELECT r.id, r.monto, r.motivo, r.fecha, u.username
            FROM retiros_caja r
            INNER JOIN usuarios u ON u.id = r.usuario_id
            WHERE r.turno_caja_id = %s
            ORDER BY r.fecha DESC
            """,
            (t["id"],),
        )

    cajas_abiertas_ids = {t["caja_id"] for t in turnos_abiertos}

    turnos_cerrados = query_all(
        """
        SELECT
            tc.id,
            tc.folio,
            tc.fecha_apertura,
            tc.fecha_cierre,
            tc.fondo_inicial,
            tc.total_efectivo_esperado,
            tc.total_tarjeta_esperado,
            tc.total_transferencia_esperado,
            tc.total_credito_esperado,
            tc.total_retiros,
            tc.efectivo_contado,
            tc.diferencia,
            tc.observaciones,
            c.nombre AS caja_nombre,
            u.username
        FROM turnos_caja tc
        INNER JOIN cajas c ON c.id = tc.caja_id
        INNER JOIN usuarios u ON u.id = tc.usuario_id
        WHERE tc.sucursal_id = %s AND tc.estado = 'CERRADO'
        ORDER BY tc.fecha_cierre DESC, tc.id DESC
        LIMIT 25
        """,
        (g.sucursal_activa_id,),
    )

    return render_template(
        "pos/turnos.html",
        cajas=cajas,
        cajas_abiertas_ids=cajas_abiertas_ids,
        turnos_abiertos=turnos_abiertos,
        turnos_cerrados=turnos_cerrados,
    )
