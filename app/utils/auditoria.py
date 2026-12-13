from flask import g, has_request_context, request
from app.db import execute


def _obtener_ip_origen():
    if not has_request_context():
        return None
    forwarded = request.headers.get("X-Forwarded-For", "").strip()
    if forwarded:
        ip = forwarded.split(",")[0].strip()
    else:
        ip = request.remote_addr
    return ip[:45] if ip else None


def registrar_bitacora(
    modulo: str,
    accion: str,
    entidad=None,
    entidad_id=None,
    detalle=None,
    sucursal_id=None,
    usuario_id=None,
    commit: bool = True,
):
    if usuario_id is None and has_request_context():
        user = g.get("user")
        if user:
            usuario_id = user.get("id")

    if sucursal_id is None and has_request_context():
        sucursal_id = g.get("sucursal_activa_id")

    entidad_id_str = str(entidad_id) if entidad_id is not None else None
    ip_origen = _obtener_ip_origen()

    sql = """
        INSERT INTO bitacora_auditoria (
            sucursal_id,
            usuario_id,
            modulo,
            accion,
            entidad,
            entidad_id,
            detalle,
            ip_origen
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    """
    return execute(
        sql,
        (
            sucursal_id,
            usuario_id,
            modulo,
            accion,
            entidad,
            entidad_id_str,
            detalle,
            ip_origen,
        ),
        commit=commit,
    )
