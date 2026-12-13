from flask import abort, flash, g, redirect, render_template, request, url_for

from app.db import query_all, query_one
from app.traspasos import traspasos_bp
from app.traspasos.services import (
    TraspasoError,
    aprobar_traspaso,
    autorizar_controlado,
    cancelar_traspaso,
    crear_traspaso,
    enviar_traspaso,
    recibir_traspaso,
)
from app.utils.permisos import (
    login_required,
    requiere_sucursal_activa,
    roles_requeridos,
    validar_acceso_sucursal,
)

ROLES_TRASPASOS = ("DUENO", "ADMIN_GENERAL", "GERENTE", "FARMACEUTICO", "ALMACEN")


@traspasos_bp.before_request
def bloquear_cajero_en_traspasos():
    if g.get("user") and g.user.get("rol_clave") == "CAJERO":
        abort(403)


def _es_matriz_admin() -> bool:
    return bool(
        g.user
        and g.user.get("rol_clave") in ("DUENO", "ADMIN_GENERAL")
        and g.user.get("acceso_todas_sucursales")
    )


@traspasos_bp.route("", methods=["GET"])
@traspasos_bp.route("/", methods=["GET"])
@login_required
@requiere_sucursal_activa
@roles_requeridos(*ROLES_TRASPASOS)
def listar():
    es_matriz = _es_matriz_admin()
    vista = request.args.get("vista", "todos").strip()
    estado = request.args.get("estado", "").strip()
    sucursal_filtro_raw = request.args.get("sucursal_id", "").strip()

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
    else:
        if sucursal_filtro_raw:
            validar_acceso_sucursal(sucursal_filtro_raw)

    if vista == "entrantes":
        if sucursal_filtro_id != "todas":
            filtros.append("t.sucursal_destino_id = %s")
            params.append(sucursal_filtro_id)
    elif vista == "salientes":
        if sucursal_filtro_id != "todas":
            filtros.append("t.sucursal_origen_id = %s")
            params.append(sucursal_filtro_id)
    elif vista == "solicitudes":
        filtros.append("t.estado = 'SOLICITADO'")
        if sucursal_filtro_id != "todas":
            filtros.append("(t.sucursal_origen_id = %s OR t.sucursal_destino_id = %s)")
            params.extend([sucursal_filtro_id, sucursal_filtro_id])
    elif vista == "con_diferencia":
        filtros.append("t.estado = 'CON_DIFERENCIA'")
        if sucursal_filtro_id != "todas":
            filtros.append("(t.sucursal_origen_id = %s OR t.sucursal_destino_id = %s)")
            params.extend([sucursal_filtro_id, sucursal_filtro_id])
    else:
        vista = "todos"
        if sucursal_filtro_id != "todas":
            filtros.append("(t.sucursal_origen_id = %s OR t.sucursal_destino_id = %s)")
            params.extend([sucursal_filtro_id, sucursal_filtro_id])

    if estado in ("SOLICITADO", "APROBADO", "EN_TRANSITO", "RECIBIDO", "CON_DIFERENCIA", "CANCELADO"):
        filtros.append("t.estado = %s")
        params.append(estado)
    else:
        estado = ""

    where_clause = f"WHERE {' AND '.join(filtros)}" if filtros else ""

    traspasos = query_all(
        f"""
        SELECT
            t.id,
            t.folio,
            t.sucursal_origen_id,
            t.sucursal_destino_id,
            t.estado,
            t.es_solicitud,
            t.contiene_controlados,
            t.autorizacion_farm_origen_id,
            t.autorizacion_farm_destino_id,
            t.fecha_solicitud,
            t.fecha_envio,
            t.fecha_recepcion,
            so.clave AS origen_clave,
            so.nombre AS origen_nombre,
            sd.clave AS destino_clave,
            sd.nombre AS destino_nombre,
            uc.username AS creador_username,
            COUNT(td.id) AS total_partidas
        FROM traspasos t
        INNER JOIN sucursales so ON so.id = t.sucursal_origen_id
        INNER JOIN sucursales sd ON sd.id = t.sucursal_destino_id
        INNER JOIN usuarios uc ON uc.id = t.creado_por_id
        LEFT JOIN traspasos_detalle td ON td.traspaso_id = t.id
        {where_clause}
        GROUP BY
            t.id, t.folio, t.sucursal_origen_id, t.sucursal_destino_id, t.estado,
            t.es_solicitud, t.contiene_controlados, t.autorizacion_farm_origen_id,
            t.autorizacion_farm_destino_id, t.fecha_solicitud, t.fecha_envio,
            t.fecha_recepcion, so.clave, so.nombre, sd.clave, sd.nombre, uc.username
        ORDER BY t.fecha_solicitud DESC, t.id DESC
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
        "traspasos/listar.html",
        traspasos=traspasos,
        sucursales=sucursales,
        sucursal_filtro_id=sucursal_filtro_id,
        vista=vista,
        estado=estado,
        es_matriz=es_matriz,
    )


@traspasos_bp.route("/nuevo", methods=["GET", "POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos(*ROLES_TRASPASOS)
def nuevo():
    otras_sucursales = query_all(
        """
        SELECT id, clave, nombre, es_matriz
        FROM sucursales
        WHERE activa = 1 AND id <> %s
        ORDER BY es_matriz DESC, id ASC
        """,
        (g.sucursal_activa_id,),
    )

    lotes_vigentes = query_all(
        """
        SELECT
            l.id,
            l.producto_id,
            l.numero_lote,
            l.fecha_caducidad,
            l.cantidad_actual,
            l.costo_unitario,
            p.codigo_barras,
            p.nombre_comercial,
            p.concentracion,
            p.control_sanitario
        FROM lotes l
        INNER JOIN productos p ON p.id = l.producto_id
        WHERE l.sucursal_id = %s
          AND l.activo = 1
          AND l.cantidad_actual > 0
          AND l.fecha_caducidad >= CURDATE()
          AND p.activo = 1
        ORDER BY p.nombre_comercial ASC, l.fecha_caducidad ASC
        """,
        (g.sucursal_activa_id,),
    )

    productos = query_all(
        """
        SELECT id, codigo_barras, nombre_comercial, concentracion, control_sanitario
        FROM productos
        WHERE activo = 1
        ORDER BY nombre_comercial ASC
        """
    )

    if request.method == "POST":
        modo = request.form.get("modo", "envio").strip().lower()
        es_solicitud = modo == "solicitud"
        otra_sucursal_id = request.form.get("otra_sucursal_id", "").strip()
        observaciones = request.form.get("observaciones", "").strip() or None

        partidas = []
        if es_solicitud:
            prod_ids = request.form.getlist("producto_id")
            cantidades = request.form.getlist("cantidad_solicitada")
            for idx in range(len(prod_ids)):
                pid = prod_ids[idx].strip()
                if not pid:
                    continue
                cant = cantidades[idx].strip() if idx < len(cantidades) else "0"
                partidas.append({"producto_id": pid, "cantidad_solicitada": cant})
        else:
            lote_ids = request.form.getlist("lote_origen_id")
            cantidades = request.form.getlist("cantidad_envio")
            for idx in range(len(lote_ids)):
                lid = lote_ids[idx].strip()
                if not lid:
                    continue
                cant = cantidades[idx].strip() if idx < len(cantidades) else "0"
                partidas.append({"lote_origen_id": lid, "cantidad_solicitada": cant})

        try:
            res = crear_traspaso(
                sucursal_activa_id=g.sucursal_activa_id,
                usuario=g.user,
                es_solicitud=es_solicitud,
                otra_sucursal_id=otra_sucursal_id,
                partidas=partidas,
                observaciones=observaciones,
            )
        except TraspasoError as err:
            if err.status_code == 403:
                abort(403)
            flash(str(err), "error")
            return redirect(url_for("traspasos.nuevo", modo=modo))

        flash(f"Traspaso {res['folio']} creado ({res['estado']}).", "success")
        return redirect(url_for("traspasos.detalle", traspaso_id=res["traspaso_id"]))

    modo_inicial = request.args.get("modo", "envio").strip().lower()
    if modo_inicial not in ("envio", "solicitud"):
        modo_inicial = "envio"

    return render_template(
        "traspasos/nuevo.html",
        modo=modo_inicial,
        otras_sucursales=otras_sucursales,
        lotes_vigentes=lotes_vigentes,
        productos=productos,
        prefill_origen_id=request.args.get("origen_id", ""),
        prefill_producto_id=request.args.get("producto_id", ""),
        prefill_cantidad=request.args.get("cantidad", "5"),
    )


@traspasos_bp.route("/<int:traspaso_id>", methods=["GET"])
@login_required
@requiere_sucursal_activa
@roles_requeridos(*ROLES_TRASPASOS)
def detalle(traspaso_id: int):
    es_matriz = _es_matriz_admin()
    traspaso = query_one(
        """
        SELECT
            t.*,
            so.clave AS origen_clave,
            so.nombre AS origen_nombre,
            sd.clave AS destino_clave,
            sd.nombre AS destino_nombre,
            uc.nombre_completo AS creador_nombre,
            ua.nombre_completo AS aprobador_nombre,
            ue.nombre_completo AS enviador_nombre,
            ur.nombre_completo AS recibidor_nombre,
            ufo.nombre_completo AS farm_origen_nombre,
            ufo.cedula_profesional AS farm_origen_cedula,
            ufd.nombre_completo AS farm_destino_nombre,
            ufd.cedula_profesional AS farm_destino_cedula
        FROM traspasos t
        INNER JOIN sucursales so ON so.id = t.sucursal_origen_id
        INNER JOIN sucursales sd ON sd.id = t.sucursal_destino_id
        INNER JOIN usuarios uc ON uc.id = t.creado_por_id
        LEFT JOIN usuarios ua ON ua.id = t.aprobado_por_id
        LEFT JOIN usuarios ue ON ue.id = t.enviado_por_id
        LEFT JOIN usuarios ur ON ur.id = t.recibido_por_id
        LEFT JOIN usuarios ufo ON ufo.id = t.autorizacion_farm_origen_id
        LEFT JOIN usuarios ufd ON ufd.id = t.autorizacion_farm_destino_id
        WHERE t.id = %s
        LIMIT 1
        """,
        (traspaso_id,),
    )
    if traspaso is None:
        abort(404)

    if not es_matriz and g.sucursal_activa_id not in (
        traspaso["sucursal_origen_id"],
        traspaso["sucursal_destino_id"],
    ):
        abort(403)

    detalles = query_all(
        """
        SELECT
            td.*,
            p.codigo_barras,
            p.nombre_comercial,
            p.sustancia_activa,
            p.concentracion,
            p.control_sanitario,
            lo.numero_lote AS lote_origen_numero,
            ld.numero_lote AS lote_destino_numero
        FROM traspasos_detalle td
        INNER JOIN productos p ON p.id = td.producto_id
        LEFT JOIN lotes lo ON lo.id = td.lote_origen_id
        LEFT JOIN lotes ld ON ld.id = td.lote_destino_id
        WHERE td.traspaso_id = %s
        ORDER BY td.id ASC
        """,
        (traspaso_id,),
    )

    en_origen = g.sucursal_activa_id == traspaso["sucursal_origen_id"]
    en_destino = g.sucursal_activa_id == traspaso["sucursal_destino_id"]

    lotes_por_producto: dict[int, list[dict]] = {}
    if traspaso["estado"] == "APROBADO" and en_origen:
        prod_ids = list({d["producto_id"] for d in detalles})
        if prod_ids:
            placeholders = ", ".join(["%s"] * len(prod_ids))
            lotes_disp = query_all(
                f"""
                SELECT id, producto_id, numero_lote, fecha_caducidad, cantidad_actual, costo_unitario
                FROM lotes
                WHERE sucursal_id = %s
                  AND producto_id IN ({placeholders})
                  AND activo = 1
                  AND cantidad_actual > 0
                  AND fecha_caducidad >= CURDATE()
                ORDER BY fecha_caducidad ASC, id ASC
                """,
                tuple([traspaso["sucursal_origen_id"], *prod_ids]),
            )
            for l in lotes_disp:
                lotes_por_producto.setdefault(l["producto_id"], []).append(l)

    puede_autorizar_origen = (
        bool(traspaso["contiene_controlados"])
        and traspaso["estado"] in ("SOLICITADO", "APROBADO")
        and traspaso["autorizacion_farm_origen_id"] is None
        and g.user["rol_clave"] == "FARMACEUTICO"
        and g.user["sucursal_id"] == traspaso["sucursal_origen_id"]
        and en_origen
    )
    puede_autorizar_destino = (
        bool(traspaso["contiene_controlados"])
        and traspaso["estado"] == "EN_TRANSITO"
        and traspaso["autorizacion_farm_destino_id"] is None
        and g.user["rol_clave"] == "FARMACEUTICO"
        and g.user["sucursal_id"] == traspaso["sucursal_destino_id"]
        and en_destino
    )

    return render_template(
        "traspasos/detalle.html",
        traspaso=traspaso,
        detalles=detalles,
        lotes_por_producto=lotes_por_producto,
        en_origen=en_origen,
        en_destino=en_destino,
        puede_autorizar_origen=puede_autorizar_origen,
        puede_autorizar_destino=puede_autorizar_destino,
        es_matriz=es_matriz,
    )


@traspasos_bp.route("/<int:traspaso_id>/aprobar", methods=["POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos(*ROLES_TRASPASOS)
def aprobar(traspaso_id: int):
    try:
        res = aprobar_traspaso(traspaso_id, g.sucursal_activa_id, g.user)
    except TraspasoError as err:
        if err.status_code in (403, 404):
            abort(err.status_code)
        flash(str(err), "error")
        return redirect(url_for("traspasos.detalle", traspaso_id=traspaso_id))

    flash(f"Traspaso {res['folio']} aprobado.", "success")
    return redirect(url_for("traspasos.detalle", traspaso_id=traspaso_id))


@traspasos_bp.route("/<int:traspaso_id>/autorizar-controlado", methods=["POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos(*ROLES_TRASPASOS)
def autorizar_controlado_route(traspaso_id: int):
    lado = request.form.get("lado", "").strip()
    try:
        res = autorizar_controlado(traspaso_id, g.sucursal_activa_id, g.user, lado)
    except TraspasoError as err:
        if err.status_code in (403, 404):
            abort(err.status_code)
        flash(str(err), "error")
        return redirect(url_for("traspasos.detalle", traspaso_id=traspaso_id))

    flash(
        f"Autorización sanitaria de {res['lado']} registrada para traspaso {res['folio']}.",
        "success",
    )
    return redirect(url_for("traspasos.detalle", traspaso_id=traspaso_id))


@traspasos_bp.route("/<int:traspaso_id>/enviar", methods=["POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos(*ROLES_TRASPASOS)
def enviar(traspaso_id: int):
    asignaciones = {}
    for key, val in request.form.items():
        if key.startswith("lote_origen_"):
            det_id = int(key.replace("lote_origen_", "", 1))
            asignaciones.setdefault(det_id, {})["lote_origen_id"] = val.strip()
        elif key.startswith("cantidad_enviada_"):
            det_id = int(key.replace("cantidad_enviada_", "", 1))
            asignaciones.setdefault(det_id, {})["cantidad_enviada"] = val.strip()

    try:
        res = enviar_traspaso(traspaso_id, g.sucursal_activa_id, g.user, asignaciones)
    except TraspasoError as err:
        if err.status_code in (403, 404):
            abort(err.status_code)
        flash(str(err), "error")
        return redirect(url_for("traspasos.detalle", traspaso_id=traspaso_id))

    flash(f"Traspaso {res['folio']} enviado (EN_TRANSITO).", "success")
    return redirect(url_for("traspasos.detalle", traspaso_id=traspaso_id))


@traspasos_bp.route("/<int:traspaso_id>/recibir", methods=["POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos(*ROLES_TRASPASOS)
def recibir(traspaso_id: int):
    recepciones = {}
    for key, val in request.form.items():
        if key.startswith("cantidad_recibida_"):
            det_id = int(key.replace("cantidad_recibida_", "", 1))
            recepciones.setdefault(det_id, {})["cantidad_recibida"] = val.strip()
        elif key.startswith("motivo_diferencia_"):
            det_id = int(key.replace("motivo_diferencia_", "", 1))
            recepciones.setdefault(det_id, {})["motivo_diferencia"] = val.strip()

    try:
        res = recibir_traspaso(traspaso_id, g.sucursal_activa_id, g.user, recepciones)
    except TraspasoError as err:
        if err.status_code in (403, 404):
            abort(err.status_code)
        flash(str(err), "error")
        return redirect(url_for("traspasos.detalle", traspaso_id=traspaso_id))

    flash(f"Traspaso {res['folio']} confirmado con estado {res['estado']}.", "success")
    return redirect(url_for("traspasos.detalle", traspaso_id=traspaso_id))


@traspasos_bp.route("/<int:traspaso_id>/cancelar", methods=["POST"])
@login_required
@requiere_sucursal_activa
@roles_requeridos(*ROLES_TRASPASOS)
def cancelar(traspaso_id: int):
    motivo = request.form.get("motivo", "").strip() or None
    try:
        res = cancelar_traspaso(traspaso_id, g.sucursal_activa_id, g.user, motivo=motivo)
    except TraspasoError as err:
        if err.status_code in (403, 404):
            abort(err.status_code)
        flash(str(err), "error")
        return redirect(url_for("traspasos.detalle", traspaso_id=traspaso_id))

    flash(f"Traspaso {res['folio']} cancelado.", "info")
    return redirect(url_for("traspasos.detalle", traspaso_id=traspaso_id))
