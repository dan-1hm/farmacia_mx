from datetime import date, datetime
from flask import Response, abort, g, render_template, request

from app.db import query_all
from app.reportes import reportes_bp
from app.reportes.services import (
    REPORTES_DISPONIBLES,
    REPORTES_MAPA,
    exportar_csv_bytes,
    exportar_pdf_bytes,
    exportar_xlsx_bytes,
    obtener_reporte,
)
from app.utils.permisos import (
    login_required,
    requiere_sucursal_activa,
    roles_requeridos,
    validar_acceso_sucursal,
)

ROLES_REPORTES = ("DUENO", "ADMIN_GENERAL", "GERENTE")


@reportes_bp.before_request
def restringir_roles_en_reportes():
    if g.get("user") and g.user.get("rol_clave") not in ROLES_REPORTES:
        abort(403)


def _es_matriz_admin() -> bool:
    return bool(
        g.user
        and g.user.get("rol_clave") in ("DUENO", "ADMIN_GENERAL")
        and g.user.get("acceso_todas_sucursales")
    )


def _parse_fecha(valor_raw: str, default: date) -> date:
    if not valor_raw:
        return default
    try:
        return datetime.strptime(valor_raw.strip(), "%Y-%m-%d").date()
    except ValueError:
        return default


def _resolver_filtros_reporte():
    es_matriz = _es_matriz_admin()
    hoy = date.today()
    inicio_mes = hoy.replace(day=1)

    fecha_inicio = _parse_fecha(request.args.get("fecha_inicio", ""), inicio_mes)
    fecha_fin = _parse_fecha(request.args.get("fecha_fin", ""), hoy)
    if fecha_fin < fecha_inicio:
        fecha_inicio, fecha_fin = fecha_fin, fecha_inicio

    sucursales_todas = query_all(
        "SELECT id, clave, nombre FROM sucursales WHERE activa = 1 ORDER BY es_matriz DESC, id ASC"
    )
    mapa_suc = {int(s["id"]): s for s in sucursales_todas}

    raw_suc_list = [v.strip() for v in request.args.getlist("sucursal_id") if v.strip()]

    if es_matriz:
        if not raw_suc_list or "todas" in raw_suc_list:
            sucursal_ids = [int(s["id"]) for s in sucursales_todas]
            todas_seleccionadas = True
        else:
            sucursal_ids = []
            for raw in raw_suc_list:
                try:
                    sid = int(raw)
                except ValueError:
                    continue
                if sid in mapa_suc and sid not in sucursal_ids:
                    sucursal_ids.append(sid)
            if not sucursal_ids:
                sucursal_ids = [int(s["id"]) for s in sucursales_todas]
                todas_seleccionadas = True
            else:
                todas_seleccionadas = len(sucursal_ids) == len(sucursales_todas)
    else:
        # GERENTE: estrictamente bloqueado a su propia sucursal; manipular sucursal_id -> 403
        for raw in raw_suc_list:
            if raw == "todas":
                abort(403)
            validar_acceso_sucursal(raw)
            if int(raw) != g.sucursal_activa_id:
                abort(403)
        sucursal_ids = [int(g.sucursal_activa_id)]
        todas_seleccionadas = False

    etiqueta_sucursales = (
        "Todas las sucursales"
        if (es_matriz and todas_seleccionadas)
        else ", ".join(mapa_suc[sid]["clave"] for sid in sucursal_ids if sid in mapa_suc)
    )

    return {
        "es_matriz": es_matriz,
        "fecha_inicio": fecha_inicio,
        "fecha_fin": fecha_fin,
        "sucursal_ids": sucursal_ids,
        "sucursales_todas": sucursales_todas if es_matriz else [],
        "todas_seleccionadas": todas_seleccionadas,
        "etiqueta_sucursales": etiqueta_sucursales,
    }


@reportes_bp.route("", methods=["GET"])
@reportes_bp.route("/", methods=["GET"])
@login_required
@requiere_sucursal_activa
@roles_requeridos(*ROLES_REPORTES)
def index():
    tipo = request.args.get("tipo", "ventas_producto").strip()
    if tipo not in REPORTES_MAPA:
        tipo = "ventas_producto"

    filtros = _resolver_filtros_reporte()
    reporte = obtener_reporte(
        tipo=tipo,
        sucursal_ids=filtros["sucursal_ids"],
        fecha_inicio=filtros["fecha_inicio"],
        fecha_fin=filtros["fecha_fin"],
    )

    return render_template(
        "reportes/index.html",
        reportes_disponibles=REPORTES_DISPONIBLES,
        reporte=reporte,
        **filtros,
    )


@reportes_bp.route("/exportar/<string:tipo>/<string:formato>", methods=["GET"])
@login_required
@requiere_sucursal_activa
@roles_requeridos(*ROLES_REPORTES)
def exportar(tipo: str, formato: str):
    formato = formato.strip().lower()
    if tipo not in REPORTES_MAPA or formato not in ("csv", "xlsx", "pdf"):
        abort(404)

    filtros = _resolver_filtros_reporte()
    reporte = obtener_reporte(
        tipo=tipo,
        sucursal_ids=filtros["sucursal_ids"],
        fecha_inicio=filtros["fecha_inicio"],
        fecha_fin=filtros["fecha_fin"],
    )

    fi = filtros["fecha_inicio"].isoformat()
    ff = filtros["fecha_fin"].isoformat()
    subtitulo = f"Periodo: {fi} a {ff} | Sucursales: {filtros['etiqueta_sucursales']}"
    filename = f"reporte_{tipo}_{fi}_a_{ff}.{formato}"

    if formato == "csv":
        contenido = exportar_csv_bytes(reporte["columnas"], reporte["filas"])
        mimetype = "text/csv; charset=utf-8"
    elif formato == "xlsx":
        contenido = exportar_xlsx_bytes(
            reporte["titulo"], subtitulo, reporte["columnas"], reporte["filas"]
        )
        mimetype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        contenido = exportar_pdf_bytes(
            reporte["titulo"], subtitulo, reporte["columnas"], reporte["filas"]
        )
        mimetype = "application/pdf"

    return Response(
        contenido,
        mimetype=mimetype,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
