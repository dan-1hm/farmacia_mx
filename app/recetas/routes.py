import csv
import io
from datetime import datetime
from flask import Response, g, render_template, request

from app.db import query_all
from app.recetas import recetas_bp
from app.utils.permisos import (
    login_required,
    requiere_sucursal_activa,
    roles_requeridos,
    validar_acceso_sucursal,
)


def _parse_fecha(valor_raw: str):
    try:
        return datetime.strptime(valor_raw.strip(), "%Y-%m-%d").date()
    except (ValueError, AttributeError):
        return None


def _consultar_libro_controlados():
    es_matriz = bool(g.user.get("acceso_todas_sucursales"))
    sucursal_filtro_raw = request.args.get("sucursal_id", "").strip()
    producto_filtro_raw = request.args.get("producto_id", "").strip()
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
            filtros.append("lc.sucursal_id = %s")
            params.append(sucursal_filtro_id)
    else:
        if sucursal_filtro_raw:
            validar_acceso_sucursal(sucursal_filtro_raw)
        filtros.append("lc.sucursal_id = %s")
        params.append(g.sucursal_activa_id)

    producto_filtro_id = None
    if producto_filtro_raw:
        try:
            producto_filtro_id = int(producto_filtro_raw)
            filtros.append("lc.producto_id = %s")
            params.append(producto_filtro_id)
        except ValueError:
            producto_filtro_id = None

    if fecha_inicio and _parse_fecha(fecha_inicio):
        filtros.append("DATE(lc.fecha) >= %s")
        params.append(fecha_inicio)
    else:
        fecha_inicio = ""

    if fecha_fin and _parse_fecha(fecha_fin):
        filtros.append("DATE(lc.fecha) <= %s")
        params.append(fecha_fin)
    else:
        fecha_fin = ""

    where_clause = f"WHERE {' AND '.join(filtros)}" if filtros else ""

    registros = query_all(
        f"""
        SELECT
            lc.id,
            lc.fecha,
            s.clave AS sucursal_clave,
            s.nombre AS sucursal_nombre,
            p.codigo_barras,
            p.nombre_comercial,
            p.sustancia_activa,
            p.concentracion,
            p.control_sanitario,
            l.numero_lote,
            l.fecha_caducidad,
            lc.tipo_movimiento,
            lc.cantidad,
            lc.saldo_anterior,
            lc.saldo_resultante,
            r.folio_receta,
            r.nombre_medico,
            r.cedula_profesional AS cedula_medico,
            r.nombre_paciente,
            u.nombre_completo AS responsable_nombre,
            u.cedula_profesional AS cedula_responsable,
            lc.observaciones
        FROM libro_controlados lc
        INNER JOIN sucursales s ON s.id = lc.sucursal_id
        INNER JOIN productos p ON p.id = lc.producto_id
        INNER JOIN lotes l ON l.id = lc.lote_id
        INNER JOIN usuarios u ON u.id = lc.responsable_sanitario_id
        LEFT JOIN recetas r ON r.id = lc.receta_id
        {where_clause}
        ORDER BY lc.fecha DESC, lc.id DESC
        LIMIT 300
        """,
        tuple(params),
    )

    return {
        "registros": registros,
        "es_matriz": es_matriz,
        "sucursal_filtro_id": sucursal_filtro_id,
        "producto_filtro_id": producto_filtro_id,
        "fecha_inicio": fecha_inicio,
        "fecha_fin": fecha_fin,
    }


@recetas_bp.route("", methods=["GET"])
@recetas_bp.route("/", methods=["GET"])
@login_required
@requiere_sucursal_activa
def listar():
    es_matriz = bool(g.user.get("acceso_todas_sucursales"))
    sucursal_filtro_raw = request.args.get("sucursal_id", "").strip()
    tipo = request.args.get("tipo", "todos").strip()
    cedula = request.args.get("cedula", "").strip()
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
            filtros.append("r.sucursal_id = %s")
            params.append(sucursal_filtro_id)
    else:
        if sucursal_filtro_raw:
            validar_acceso_sucursal(sucursal_filtro_raw)
        filtros.append("r.sucursal_id = %s")
        params.append(g.sucursal_activa_id)

    if tipo == "retenidas":
        filtros.append("r.es_retenida = 1")
    elif tipo == "surtidas":
        filtros.append("r.es_retenida = 0")
    else:
        tipo = "todos"

    if cedula:
        filtros.append("r.cedula_profesional LIKE %s")
        params.append(f"%{cedula}%")

    if fecha_inicio and _parse_fecha(fecha_inicio):
        filtros.append("r.fecha_emision >= %s")
        params.append(fecha_inicio)
    else:
        fecha_inicio = ""

    if fecha_fin and _parse_fecha(fecha_fin):
        filtros.append("r.fecha_emision <= %s")
        params.append(fecha_fin)
    else:
        fecha_fin = ""

    where_clause = f"WHERE {' AND '.join(filtros)}" if filtros else ""

    recetas = query_all(
        f"""
        SELECT
            r.id,
            r.venta_id,
            r.folio_receta,
            r.nombre_medico,
            r.cedula_profesional,
            r.institucion,
            r.fecha_emision,
            r.nombre_paciente,
            r.es_retenida,
            r.estado,
            r.creado_en,
            s.clave AS sucursal_clave,
            v.folio AS venta_folio,
            u.username,
            GROUP_CONCAT(
                CONCAT(p.nombre_comercial, ' (x', rd.cantidad_surtida, ', Lote ', l.numero_lote, ')')
                SEPARATOR '; '
            ) AS medicamentos
        FROM recetas r
        INNER JOIN sucursales s ON s.id = r.sucursal_id
        INNER JOIN ventas v ON v.id = r.venta_id
        INNER JOIN usuarios u ON u.id = r.usuario_id
        LEFT JOIN recetas_detalle rd ON rd.receta_id = r.id
        LEFT JOIN productos p ON p.id = rd.producto_id
        LEFT JOIN lotes l ON l.id = rd.lote_id
        {where_clause}
        GROUP BY
            r.id, r.venta_id, r.folio_receta, r.nombre_medico, r.cedula_profesional,
            r.institucion, r.fecha_emision, r.nombre_paciente, r.es_retenida,
            r.estado, r.creado_en, s.clave, v.folio, u.username
        ORDER BY r.creado_en DESC, r.id DESC
        LIMIT 150
        """,
        tuple(params),
    )

    sucursales = (
        query_all("SELECT id, clave, nombre FROM sucursales ORDER BY es_matriz DESC, id ASC")
        if es_matriz
        else []
    )
    puede_ver_controlados = g.user["rol_clave"] in (
        "DUENO",
        "ADMIN_GENERAL",
        "GERENTE",
        "FARMACEUTICO",
    )

    return render_template(
        "recetas/listar.html",
        recetas=recetas,
        sucursales=sucursales,
        sucursal_filtro_id=sucursal_filtro_id,
        tipo=tipo,
        cedula=cedula,
        fecha_inicio=fecha_inicio,
        fecha_fin=fecha_fin,
        es_matriz=es_matriz,
        puede_ver_controlados=puede_ver_controlados,
    )


@recetas_bp.route("/controlados", methods=["GET"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE", "FARMACEUTICO")
def controlados():
    ctx = _consultar_libro_controlados()

    productos_controlados = query_all(
        """
        SELECT id, nombre_comercial, sustancia_activa, concentracion, control_sanitario
        FROM productos
        WHERE control_sanitario IN ('CONTROLADO_G1', 'CONTROLADO_G2', 'CONTROLADO_G3')
        ORDER BY nombre_comercial ASC
        """
    )
    sucursales = (
        query_all("SELECT id, clave, nombre FROM sucursales ORDER BY es_matriz DESC, id ASC")
        if ctx["es_matriz"]
        else []
    )

    return render_template(
        "recetas/controlados.html",
        **ctx,
        productos_controlados=productos_controlados,
        sucursales=sucursales,
    )


@recetas_bp.route("/controlados/exportar-csv", methods=["GET"])
@login_required
@requiere_sucursal_activa
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE", "FARMACEUTICO")
def controlados_exportar_csv():
    ctx = _consultar_libro_controlados()
    registros = ctx["registros"]

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "ID",
            "Fecha",
            "Sucursal",
            "Codigo Barras",
            "Producto",
            "Sustancia Activa",
            "Grupo Control",
            "Lote",
            "Caducidad",
            "Tipo Movimiento",
            "Cantidad",
            "Saldo Anterior",
            "Saldo Resultante",
            "Folio Receta",
            "Medico",
            "Cedula Medico",
            "Paciente",
            "Responsable Sanitario",
            "Cedula Responsable",
            "Observaciones",
        ]
    )

    for reg in registros:
        writer.writerow(
            [
                reg["id"],
                reg["fecha"].strftime("%Y-%m-%d %H:%M:%S") if reg["fecha"] else "",
                reg["sucursal_clave"],
                reg["codigo_barras"],
                reg["nombre_comercial"],
                f"{reg['sustancia_activa']} {reg['concentracion']}",
                reg["control_sanitario"],
                reg["numero_lote"],
                str(reg["fecha_caducidad"]) if reg["fecha_caducidad"] else "",
                reg["tipo_movimiento"],
                reg["cantidad"],
                reg["saldo_anterior"],
                reg["saldo_resultante"],
                reg["folio_receta"] or "",
                reg["nombre_medico"] or "",
                reg["cedula_medico"] or "",
                reg["nombre_paciente"] or "",
                reg["responsable_nombre"],
                reg["cedula_responsable"] or "",
                reg["observaciones"] or "",
            ]
        )

    csv_bytes = buffer.getvalue().encode("utf-8-sig")
    sufijo = "todas" if ctx["sucursal_filtro_id"] == "todas" else g.sucursal_activa["clave"]
    filename = f"libro_controlados_{sufijo}.csv"

    return Response(
        csv_bytes,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
