from flask import abort, flash, g, redirect, render_template, request, session, url_for

from app.db import execute, query_all, query_one, transaction
from app.sucursales import sucursales_bp
from app.utils.auditoria import registrar_bitacora
from app.utils.permisos import (
    login_required,
    roles_requeridos,
    sucursales_permitidas_usuario,
    validar_acceso_sucursal,
)

TIPOS_DOCUMENTO_FOLIO = (
    "VENTA",
    "CORTE",
    "TRASPASO",
    "ORDEN_COMPRA",
    "RECEPCION",
    "CONTEO",
)


def _es_url_local_segura(url: str | None) -> bool:
    return bool(url and url.startswith("/") and not url.startswith("//"))


def _extraer_y_validar_sucursal(form, excluir_id=None):
    datos = {
        "clave": form.get("clave", "").strip().upper(),
        "nombre": form.get("nombre", "").strip(),
        "direccion": form.get("direccion", "").strip(),
        "telefono": form.get("telefono", "").strip(),
        "responsable_sanitario": form.get("responsable_sanitario", "").strip(),
        "cedula_responsable": form.get("cedula_responsable", "").strip(),
        "aviso_funcionamiento": form.get("aviso_funcionamiento", "").strip(),
        "es_matriz": 1 if form.get("es_matriz") in ("1", "on", "true") else 0,
    }

    errores = []
    campos_obligatorios = (
        ("clave", "La clave de sucursal es obligatoria."),
        ("nombre", "El nombre de la sucursal es obligatorio."),
        ("direccion", "La dirección es obligatoria."),
        ("telefono", "El teléfono es obligatorio."),
        ("responsable_sanitario", "El responsable sanitario es obligatorio."),
        ("cedula_responsable", "La cédula del responsable sanitario es obligatoria."),
        ("aviso_funcionamiento", "El aviso de funcionamiento es obligatorio."),
    )
    for campo, mensaje in campos_obligatorios:
        if not datos[campo]:
            errores.append(mensaje)

    if datos["clave"] and len(datos["clave"]) > 10:
        errores.append("La clave no puede exceder 10 caracteres.")

    if datos["clave"]:
        if excluir_id is None:
            existente = query_one(
                "SELECT id FROM sucursales WHERE clave = %s LIMIT 1",
                (datos["clave"],),
            )
        else:
            existente = query_one(
                "SELECT id FROM sucursales WHERE clave = %s AND id <> %s LIMIT 1",
                (datos["clave"], excluir_id),
            )
        if existente is not None:
            errores.append(f"Ya existe una sucursal con la clave '{datos['clave']}'.")

    return datos, errores


@sucursales_bp.route("", methods=["GET"])
@sucursales_bp.route("/", methods=["GET"])
@login_required
@roles_requeridos("DUENO", "ADMIN_GENERAL")
def listar():
    sucursales = query_all(
        """
        SELECT
            id,
            clave,
            nombre,
            direccion,
            telefono,
            responsable_sanitario,
            cedula_responsable,
            aviso_funcionamiento,
            es_matriz,
            activa,
            creado_en
        FROM sucursales
        ORDER BY es_matriz DESC, id ASC
        """
    )
    return render_template("sucursales/listar.html", sucursales=sucursales)


@sucursales_bp.route("/nueva", methods=["GET", "POST"])
@login_required
@roles_requeridos("DUENO", "ADMIN_GENERAL")
def nueva():
    datos = {
        "clave": "",
        "nombre": "",
        "direccion": "",
        "telefono": "",
        "responsable_sanitario": "",
        "cedula_responsable": "",
        "aviso_funcionamiento": "",
        "es_matriz": 0,
    }

    if request.method == "POST":
        datos, errores = _extraer_y_validar_sucursal(request.form)
        if errores:
            for err in errores:
                flash(err, "error")
            return render_template("sucursales/form.html", modo="nueva", sucursal=datos)

        with transaction():
            nueva_id = execute(
                """
                INSERT INTO sucursales (
                    clave,
                    nombre,
                    direccion,
                    telefono,
                    responsable_sanitario,
                    cedula_responsable,
                    aviso_funcionamiento,
                    es_matriz
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    datos["clave"],
                    datos["nombre"],
                    datos["direccion"],
                    datos["telefono"],
                    datos["responsable_sanitario"],
                    datos["cedula_responsable"],
                    datos["aviso_funcionamiento"],
                    datos["es_matriz"],
                ),
                commit=False,
            )

            for tipo_doc in TIPOS_DOCUMENTO_FOLIO:
                execute(
                    """
                    INSERT INTO folios_consecutivos (sucursal_id, tipo_documento, ultimo_numero)
                    VALUES (%s, %s, 0)
                    """,
                    (nueva_id, tipo_doc),
                    commit=False,
                )

            registrar_bitacora(
                modulo="SUCURSALES",
                accion="CREAR_SUCURSAL",
                entidad="sucursales",
                entidad_id=nueva_id,
                detalle=f"Alta de sucursal {datos['clave']} - {datos['nombre']} (6 folios inicializados)",
                sucursal_id=nueva_id,
                commit=False,
            )

        flash(f"Sucursal {datos['clave']} creada correctamente.", "success")
        return redirect(url_for("sucursales.listar"))

    return render_template("sucursales/form.html", modo="nueva", sucursal=datos)


@sucursales_bp.route("/<int:sucursal_id>/editar", methods=["GET", "POST"])
@login_required
@roles_requeridos("DUENO", "ADMIN_GENERAL")
def editar(sucursal_id: int):
    sucursal = query_one(
        """
        SELECT
            id,
            clave,
            nombre,
            direccion,
            telefono,
            responsable_sanitario,
            cedula_responsable,
            aviso_funcionamiento,
            es_matriz,
            activa
        FROM sucursales
        WHERE id = %s
        LIMIT 1
        """,
        (sucursal_id,),
    )
    if sucursal is None:
        abort(404)

    if request.method == "POST":
        datos, errores = _extraer_y_validar_sucursal(request.form, excluir_id=sucursal_id)
        if errores:
            for err in errores:
                flash(err, "error")
            datos["id"] = sucursal_id
            return render_template("sucursales/form.html", modo="editar", sucursal=datos)

        with transaction():
            execute(
                """
                UPDATE sucursales
                SET
                    clave = %s,
                    nombre = %s,
                    direccion = %s,
                    telefono = %s,
                    responsable_sanitario = %s,
                    cedula_responsable = %s,
                    aviso_funcionamiento = %s,
                    es_matriz = %s
                WHERE id = %s
                """,
                (
                    datos["clave"],
                    datos["nombre"],
                    datos["direccion"],
                    datos["telefono"],
                    datos["responsable_sanitario"],
                    datos["cedula_responsable"],
                    datos["aviso_funcionamiento"],
                    datos["es_matriz"],
                    sucursal_id,
                ),
                commit=False,
            )
            registrar_bitacora(
                modulo="SUCURSALES",
                accion="EDITAR_SUCURSAL",
                entidad="sucursales",
                entidad_id=sucursal_id,
                detalle=f"Actualización de sucursal {datos['clave']} - {datos['nombre']}",
                sucursal_id=sucursal_id,
                commit=False,
            )

        flash(f"Sucursal {datos['clave']} actualizada correctamente.", "success")
        return redirect(url_for("sucursales.listar"))

    return render_template("sucursales/form.html", modo="editar", sucursal=sucursal)


@sucursales_bp.route("/<int:sucursal_id>/toggle", methods=["POST"])
@login_required
@roles_requeridos("DUENO", "ADMIN_GENERAL")
def toggle(sucursal_id: int):
    sucursal = query_one(
        "SELECT id, clave, nombre, activa FROM sucursales WHERE id = %s LIMIT 1",
        (sucursal_id,),
    )
    if sucursal is None:
        abort(404)

    nuevo_estado = 0 if sucursal["activa"] else 1
    if nuevo_estado == 0:
        activas = query_one("SELECT COUNT(*) AS total FROM sucursales WHERE activa = 1")
        if activas and activas["total"] <= 1:
            flash("No se puede desactivar la única sucursal activa.", "error")
            return redirect(url_for("sucursales.listar"))

    accion = "ACTIVAR_SUCURSAL" if nuevo_estado == 1 else "DESACTIVAR_SUCURSAL"
    etiqueta = "activada" if nuevo_estado == 1 else "desactivada"

    with transaction():
        execute(
            "UPDATE sucursales SET activa = %s WHERE id = %s",
            (nuevo_estado, sucursal_id),
            commit=False,
        )
        registrar_bitacora(
            modulo="SUCURSALES",
            accion=accion,
            entidad="sucursales",
            entidad_id=sucursal_id,
            detalle=f"Sucursal {sucursal['clave']} ({sucursal['nombre']}) {etiqueta}",
            sucursal_id=sucursal_id,
            commit=False,
        )

    if nuevo_estado == 0 and session.get("sucursal_activa_id") == sucursal_id:
        session.pop("sucursal_activa_id", None)
        session["sucursal_elegida"] = False

    flash(f"Sucursal {sucursal['clave']} {etiqueta} correctamente.", "success")
    return redirect(url_for("sucursales.listar"))


@sucursales_bp.route("/seleccionar", methods=["GET", "POST"])
@login_required
def seleccionar():
    puede_cambiar = bool(
        g.user.get("acceso_todas_sucursales")
        or g.user.get("es_rol_matriz")
        or len(sucursales_permitidas_usuario(g.user)) > 1
    )

    if not puede_cambiar:
        abort(403)

    permitidas = sucursales_permitidas_usuario(g.user)

    if request.method == "POST":
        sucursal_id_raw = request.form.get("sucursal_id")
        target_id = validar_acceso_sucursal(sucursal_id_raw)

        sucursal_destino = query_one(
            """
            SELECT id, clave, nombre
            FROM sucursales
            WHERE id = %s AND activa = 1
            LIMIT 1
            """,
            (target_id,),
        )
        if sucursal_destino is None:
            abort(403)

        anterior = g.get("sucursal_activa")
        anterior_texto = (
            f"{anterior['clave']} ({anterior['nombre']})" if anterior else "Sin selección"
        )

        session["sucursal_activa_id"] = sucursal_destino["id"]
        session["sucursal_elegida"] = True
        g.sucursal_activa_id = sucursal_destino["id"]
        g.sucursal_activa = sucursal_destino

        registrar_bitacora(
            modulo="SUCURSALES",
            accion="CAMBIO_SUCURSAL",
            entidad="sucursales",
            entidad_id=sucursal_destino["id"],
            detalle=(
                f"Cambio de sucursal activa de {anterior_texto} "
                f"a {sucursal_destino['clave']} ({sucursal_destino['nombre']})"
            ),
            sucursal_id=sucursal_destino["id"],
        )

        flash(
            f"Sucursal activa cambiada a {sucursal_destino['clave']} - {sucursal_destino['nombre']}.",
            "success",
        )

        next_url = request.form.get("next", "")
        if _es_url_local_segura(next_url) and not next_url.startswith("/sucursales/seleccionar"):
            return redirect(next_url)
        return redirect(url_for("auth.dashboard"))

    if not permitidas:
        sucursales = []
    else:
        placeholders = ", ".join(["%s"] * len(permitidas))
        sucursales = query_all(
            f"""
            SELECT
                id,
                clave,
                nombre,
                direccion,
                telefono,
                responsable_sanitario,
                es_matriz
            FROM sucursales
            WHERE activa = 1 AND id IN ({placeholders})
            ORDER BY es_matriz DESC, id ASC
            """,
            tuple(permitidas),
        )

    next_url = request.args.get("next", "")
    return render_template(
        "sucursales/seleccionar.html",
        sucursales=sucursales,
        next_url=next_url,
    )
