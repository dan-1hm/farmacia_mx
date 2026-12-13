from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from flask import abort, flash, g, redirect, render_template, request, url_for

from app.clientes import clientes_bp
from app.db import execute, query_all, query_one, transaction
from app.utils.auditoria import registrar_bitacora
from app.utils.permisos import (
    login_required,
    requiere_sucursal_activa,
    roles_requeridos,
    sucursales_permitidas_usuario,
)

Q2 = Decimal("0.01")
ROLES_CREDITO_CONFIG = ("DUENO", "ADMIN_GENERAL", "GERENTE")
FORMAS_PAGO_ABONO = ("EFECTIVO", "TARJETA", "TRANSFERENCIA")


def _parse_decimal(valor_raw):
    try:
        return Decimal(str(valor_raw).strip()).quantize(Q2, rounding=ROUND_HALF_UP)
    except (InvalidOperation, AttributeError, ValueError):
        return None


def _validar_cliente_form(form, puede_config_credito: bool, actual=None):
    # Si el rol no puede configurar credito pero envia parametros de credito, bloquear con 403
    if not puede_config_credito:
        campos_restringidos = ("credito_activo", "limite_credito", "dias_credito")
        if any(campo in form for campo in campos_restringidos):
            abort(403)

    datos = {
        "nombre_completo": form.get("nombre_completo", "").strip(),
        "telefono": form.get("telefono", "").strip(),
        "email": form.get("email", "").strip().lower() or None,
        "direccion": form.get("direccion", "").strip() or None,
        "rfc": form.get("rfc", "").strip().upper() or None,
    }

    errores = []
    if not datos["nombre_completo"]:
        errores.append("El nombre completo es obligatorio.")
    if not datos["telefono"]:
        errores.append("El teléfono es obligatorio.")
    if datos["rfc"] and len(datos["rfc"]) > 13:
        errores.append("El RFC no puede exceder 13 caracteres.")

    if datos["telefono"]:
        if actual is None:
            dup = query_one(
                "SELECT id FROM clientes WHERE telefono = %s LIMIT 1",
                (datos["telefono"],),
            )
        else:
            dup = query_one(
                "SELECT id FROM clientes WHERE telefono = %s AND id <> %s LIMIT 1",
                (datos["telefono"], actual["id"]),
            )
        if dup is not None:
            errores.append(f"Ya existe un cliente registrado con el teléfono '{datos['telefono']}'.")

    if puede_config_credito:
        credito_activo = 1 if form.get("credito_activo") in ("1", "on", "true") else 0
        limite_raw = form.get("limite_credito", "0").strip() or "0"
        dias_raw = form.get("dias_credito", "15").strip() or "15"

        limite_dec = _parse_decimal(limite_raw)
        if limite_dec is None or limite_dec < Decimal("0.00"):
            errores.append("El límite de crédito debe ser mayor o igual a 0.")
            limite_dec = Decimal("0.00")

        try:
            dias_credito = int(dias_raw)
            if dias_credito < 0 or dias_credito > 365:
                raise ValueError
        except ValueError:
            errores.append("Los días de crédito deben estar entre 0 y 365.")
            dias_credito = 15

        datos["credito_activo"] = credito_activo
        datos["limite_credito"] = limite_dec
        datos["dias_credito"] = dias_credito
    elif actual is not None:
        datos["credito_activo"] = actual["credito_activo"]
        datos["limite_credito"] = actual["limite_credito"]
        datos["dias_credito"] = actual["dias_credito"]
    else:
        datos["credito_activo"] = 0
        datos["limite_credito"] = Decimal("0.00")
        datos["dias_credito"] = 15

    return datos, errores


@clientes_bp.route("", methods=["GET"])
@clientes_bp.route("/", methods=["GET"])
@login_required
@requiere_sucursal_activa
def listar():
    q = request.args.get("q", "").strip()
    solo_credito = request.args.get("solo_credito", "") == "1"

    filtros = ["c.activo = 1"]
    params = []

    if q:
        like_q = f"%{q}%"
        filtros.append("(c.nombre_completo LIKE %s OR c.telefono LIKE %s)")
        params.extend([like_q, like_q])

    if solo_credito:
        filtros.append("c.credito_activo = 1")

    clientes = query_all(
        f"""
        SELECT
            c.id,
            c.nombre_completo,
            c.telefono,
            c.email,
            c.rfc,
            c.credito_activo,
            c.limite_credito,
            c.saldo_actual,
            (c.limite_credito - c.saldo_actual) AS credito_disponible,
            c.dias_credito,
            c.activo,
            s.clave AS sucursal_registro_clave
        FROM clientes c
        INNER JOIN sucursales s ON s.id = c.sucursal_registro_id
        WHERE {' AND '.join(filtros)}
        ORDER BY c.saldo_actual DESC, c.nombre_completo ASC
        """,
        tuple(params),
    )

    return render_template(
        "clientes/listar.html",
        clientes=clientes,
        q=q,
        solo_credito=solo_credito,
    )


@clientes_bp.route("/nuevo", methods=["GET", "POST"])
@login_required
@requiere_sucursal_activa
def nuevo():
    puede_config_credito = g.user["rol_clave"] in ROLES_CREDITO_CONFIG
    cliente_form = {
        "nombre_completo": "",
        "telefono": "",
        "email": "",
        "direccion": "",
        "rfc": "",
        "credito_activo": 0,
        "limite_credito": Decimal("0.00"),
        "dias_credito": 15,
    }

    if request.method == "POST":
        datos, errores = _validar_cliente_form(request.form, puede_config_credito)
        if errores:
            for err in errores:
                flash(err, "error")
            return render_template(
                "clientes/form.html",
                modo="nuevo",
                cliente=datos,
                puede_config_credito=puede_config_credito,
            )

        with transaction():
            nuevo_id = execute(
                """
                INSERT INTO clientes (
                    sucursal_registro_id,
                    nombre_completo,
                    telefono,
                    email,
                    direccion,
                    rfc,
                    credito_activo,
                    limite_credito,
                    dias_credito
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    g.sucursal_activa_id,
                    datos["nombre_completo"],
                    datos["telefono"],
                    datos["email"],
                    datos["direccion"],
                    datos["rfc"],
                    datos["credito_activo"],
                    datos["limite_credito"],
                    datos["dias_credito"],
                ),
                commit=False,
            )

            registrar_bitacora(
                modulo="CLIENTES",
                accion="CREAR_CLIENTE",
                entidad="clientes",
                entidad_id=nuevo_id,
                detalle=(
                    f"Alta de cliente '{datos['nombre_completo']}' (tel: {datos['telefono']}, "
                    f"crédito={'SI' if datos['credito_activo'] else 'NO'}, límite=${datos['limite_credito']:.2f})"
                ),
                sucursal_id=g.sucursal_activa_id,
                commit=False,
            )

        flash(f"Cliente '{datos['nombre_completo']}' registrado correctamente.", "success")
        return redirect(url_for("clientes.detalle", cliente_id=nuevo_id))

    return render_template(
        "clientes/form.html",
        modo="nuevo",
        cliente=cliente_form,
        puede_config_credito=puede_config_credito,
    )


@clientes_bp.route("/<int:cliente_id>/editar", methods=["GET", "POST"])
@login_required
@requiere_sucursal_activa
def editar(cliente_id: int):
    cliente = query_one(
        """
        SELECT
            id, sucursal_registro_id, nombre_completo, telefono, email,
            direccion, rfc, credito_activo, limite_credito, saldo_actual,
            dias_credito, activo
        FROM clientes
        WHERE id = %s
        LIMIT 1
        """,
        (cliente_id,),
    )
    if cliente is None:
        abort(404)

    puede_config_credito = g.user["rol_clave"] in ROLES_CREDITO_CONFIG

    if request.method == "POST":
        datos, errores = _validar_cliente_form(request.form, puede_config_credito, actual=cliente)
        if errores:
            for err in errores:
                flash(err, "error")
            datos["id"] = cliente_id
            return render_template(
                "clientes/form.html",
                modo="editar",
                cliente=datos,
                puede_config_credito=puede_config_credito,
            )

        cambio_credito = (
            datos["credito_activo"] != cliente["credito_activo"]
            or datos["limite_credito"] != cliente["limite_credito"]
            or datos["dias_credito"] != cliente["dias_credito"]
        )

        with transaction():
            execute(
                """
                UPDATE clientes
                SET
                    nombre_completo = %s,
                    telefono = %s,
                    email = %s,
                    direccion = %s,
                    rfc = %s,
                    credito_activo = %s,
                    limite_credito = %s,
                    dias_credito = %s
                WHERE id = %s
                """,
                (
                    datos["nombre_completo"],
                    datos["telefono"],
                    datos["email"],
                    datos["direccion"],
                    datos["rfc"],
                    datos["credito_activo"],
                    datos["limite_credito"],
                    datos["dias_credito"],
                    cliente_id,
                ),
                commit=False,
            )

            registrar_bitacora(
                modulo="CLIENTES",
                accion="EDITAR_CLIENTE",
                entidad="clientes",
                entidad_id=cliente_id,
                detalle=f"Actualización de cliente '{datos['nombre_completo']}'",
                sucursal_id=g.sucursal_activa_id,
                commit=False,
            )

            if puede_config_credito and cambio_credito:
                registrar_bitacora(
                    modulo="CLIENTES",
                    accion="CONFIGURAR_CREDITO_CLIENTE",
                    entidad="clientes",
                    entidad_id=cliente_id,
                    detalle=(
                        f"Crédito actualizado para '{datos['nombre_completo']}': "
                        f"activo {cliente['credito_activo']} -> {datos['credito_activo']}, "
                        f"límite ${cliente['limite_credito']:.2f} -> ${datos['limite_credito']:.2f}, "
                        f"días {cliente['dias_credito']} -> {datos['dias_credito']}"
                    ),
                    sucursal_id=g.sucursal_activa_id,
                    commit=False,
                )

        flash(f"Cliente '{datos['nombre_completo']}' actualizado correctamente.", "success")
        return redirect(url_for("clientes.detalle", cliente_id=cliente_id))

    return render_template(
        "clientes/form.html",
        modo="editar",
        cliente=cliente,
        puede_config_credito=puede_config_credito,
    )


@clientes_bp.route("/<int:cliente_id>", methods=["GET"])
@login_required
@requiere_sucursal_activa
def detalle(cliente_id: int):
    cliente = query_one(
        """
        SELECT
            c.id,
            c.nombre_completo,
            c.telefono,
            c.email,
            c.direccion,
            c.rfc,
            c.credito_activo,
            c.limite_credito,
            c.saldo_actual,
            (c.limite_credito - c.saldo_actual) AS credito_disponible,
            c.dias_credito,
            c.activo,
            c.creado_en,
            s.clave AS sucursal_registro_clave,
            s.nombre AS sucursal_registro_nombre
        FROM clientes c
        INNER JOIN sucursales s ON s.id = c.sucursal_registro_id
        WHERE c.id = %s
        LIMIT 1
        """,
        (cliente_id,),
    )
    if cliente is None:
        abort(404)

    compras_cadena = query_all(
        """
        SELECT
            v.id,
            v.sucursal_id,
            s.clave AS sucursal_clave,
            s.nombre AS sucursal_nombre,
            v.folio,
            v.fecha,
            v.forma_pago,
            v.total,
            v.fecha_vencimiento_credito,
            v.estado,
            u.username AS cajero_username
        FROM ventas v
        INNER JOIN sucursales s ON s.id = v.sucursal_id
        INNER JOIN usuarios u ON u.id = v.usuario_id
        WHERE v.cliente_id = %s
        ORDER BY v.fecha DESC, v.id DESC
        LIMIT 100
        """,
        (cliente_id,),
    )

    abonos = query_all(
        """
        SELECT
            a.id,
            a.fecha,
            a.monto,
            a.forma_pago,
            a.observaciones,
            s.clave AS sucursal_clave,
            s.nombre AS sucursal_nombre,
            tc.folio AS turno_folio,
            u.username
        FROM abonos_credito a
        INNER JOIN sucursales s ON s.id = a.sucursal_id
        INNER JOIN usuarios u ON u.id = a.usuario_id
        LEFT JOIN turnos_caja tc ON tc.id = a.turno_caja_id
        WHERE a.cliente_id = %s
        ORDER BY a.fecha DESC, a.id DESC
        LIMIT 100
        """,
        (cliente_id,),
    )

    puede_abonar = g.user["rol_clave"] in ("DUENO", "ADMIN_GENERAL", "GERENTE", "CAJERO")
    permitidas_set = set(sucursales_permitidas_usuario(g.user))

    return render_template(
        "clientes/detalle.html",
        cliente=cliente,
        compras_cadena=compras_cadena,
        abonos=abonos,
        puede_abonar=puede_abonar,
        permitidas_set=permitidas_set,
    )


@clientes_bp.route("/<int:cliente_id>/abono", methods=["POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE", "CAJERO")
def registrar_abono(cliente_id: int):
    monto_dec = _parse_decimal(request.form.get("monto", ""))
    forma_pago = request.form.get("forma_pago", "EFECTIVO").strip().upper()
    observaciones = request.form.get("observaciones", "").strip() or None

    if monto_dec is None or monto_dec <= Decimal("0.00"):
        flash("El monto del abono debe ser mayor a 0.", "error")
        return redirect(url_for("clientes.detalle", cliente_id=cliente_id))

    if forma_pago not in FORMAS_PAGO_ABONO:
        flash("Forma de pago no válida para abono.", "error")
        return redirect(url_for("clientes.detalle", cliente_id=cliente_id))

    with transaction() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, nombre_completo, activo, saldo_actual
                FROM clientes
                WHERE id = %s
                FOR UPDATE
                """,
                (cliente_id,),
            )
            cliente = cursor.fetchone()

        if cliente is None or not cliente["activo"]:
            abort(404)

        saldo_anterior = cliente["saldo_actual"]
        if monto_dec > saldo_anterior:
            flash(
                f"El abono (${monto_dec:.2f}) excede el saldo actual del cliente (${saldo_anterior:.2f}).",
                "error",
            )
            return redirect(url_for("clientes.detalle", cliente_id=cliente_id))

        turno_abierto = query_one(
            """
            SELECT id
            FROM turnos_caja
            WHERE sucursal_id = %s AND usuario_id = %s AND estado = 'ABIERTO'
            ORDER BY id DESC
            LIMIT 1
            """,
            (g.sucursal_activa_id, g.user["id"]),
        )
        turno_caja_id = turno_abierto["id"] if turno_abierto else None

        nuevo_saldo = (saldo_anterior - monto_dec).quantize(Q2, rounding=ROUND_HALF_UP)

        abono_id = execute(
            """
            INSERT INTO abonos_credito (
                cliente_id,
                sucursal_id,
                turno_caja_id,
                monto,
                forma_pago,
                observaciones,
                usuario_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                cliente_id,
                g.sucursal_activa_id,
                turno_caja_id,
                monto_dec,
                forma_pago,
                observaciones,
                g.user["id"],
            ),
            commit=False,
        )

        execute(
            "UPDATE clientes SET saldo_actual = %s WHERE id = %s",
            (nuevo_saldo, cliente_id),
            commit=False,
        )

        registrar_bitacora(
            modulo="CLIENTES",
            accion="ABONO_CREDITO",
            entidad="abonos_credito",
            entidad_id=abono_id,
            detalle=(
                f"Abono de ${monto_dec:.2f} ({forma_pago}) en {g.sucursal_activa['clave']} "
                f"para '{cliente['nombre_completo']}'. Saldo: ${saldo_anterior:.2f} -> ${nuevo_saldo:.2f}"
            ),
            sucursal_id=g.sucursal_activa_id,
            commit=False,
        )

    flash(
        f"Abono de ${monto_dec:.2f} registrado en {g.sucursal_activa['clave']}. "
        f"Saldo restante: ${nuevo_saldo:.2f}.",
        "success",
    )
    return redirect(url_for("clientes.detalle", cliente_id=cliente_id))
