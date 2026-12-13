from functools import wraps
from flask import abort, flash, g, redirect, request, url_for

from app.db import query_all


def sucursales_permitidas_usuario(user) -> list[int]:
    """Devuelve la lista de sucursal_id activas a las que el usuario tiene acceso."""
    if not user:
        return []

    if user.get("acceso_todas_sucursales"):
        rows = query_all(
            "SELECT id FROM sucursales WHERE activa = 1 ORDER BY es_matriz DESC, id ASC"
        )
        return [int(row["id"]) for row in rows]

    asignadas = query_all(
        """
        SELECT us.sucursal_id
        FROM usuario_sucursales us
        INNER JOIN sucursales s ON s.id = us.sucursal_id
        WHERE us.usuario_id = %s AND s.activa = 1
        ORDER BY s.es_matriz DESC, s.id ASC
        """,
        (user["id"],),
    )
    if asignadas:
        ids = [int(row["sucursal_id"]) for row in asignadas]
        sucursal_propia = user.get("sucursal_id")
        if sucursal_propia is not None and int(sucursal_propia) not in ids:
            ids.insert(0, int(sucursal_propia))
        return ids

    if user.get("sucursal_id") is not None:
        return [int(user["sucursal_id"])]

    return []


def validar_acceso_sucursal(sucursal_id) -> int:
    """Valida en servidor que el usuario actual pueda acceder a sucursal_id; aborta con 403 si no."""
    user = g.get("user")
    if user is None:
        abort(403)

    try:
        target_id = int(sucursal_id)
    except (TypeError, ValueError):
        abort(403)

    if target_id not in sucursales_permitidas_usuario(user):
        abort(403)

    return target_id


def login_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if g.get("user") is None:
            flash("Inicia sesión para continuar.", "warning")
            return redirect(url_for("auth.login", next=request.path))
        return view(*args, **kwargs)

    return wrapped_view


def roles_requeridos(*roles_permitidos):
    def decorator(view):
        @wraps(view)
        def wrapped_view(*args, **kwargs):
            user = g.get("user")
            if user is None:
                flash("Inicia sesión para continuar.", "warning")
                return redirect(url_for("auth.login", next=request.path))

            if user.get("rol_clave") not in roles_permitidos:
                abort(403)

            return view(*args, **kwargs)

        return wrapped_view

    return decorator


def requiere_sucursal_activa(view):
    """Garantiza que exista una sucursal activa valida antes de operar."""
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        user = g.get("user")
        if user is None:
            flash("Inicia sesión para continuar.", "warning")
            return redirect(url_for("auth.login", next=request.path))

        if g.get("sucursal_activa_id") is None or g.get("sucursal_activa") is None:
            if user.get("acceso_todas_sucursales") or user.get("es_rol_matriz"):
                flash("Selecciona una sucursal activa para continuar.", "warning")
                return redirect(url_for("sucursales.seleccionar", next=request.path))
            abort(403)

        validar_acceso_sucursal(g.sucursal_activa_id)
        return view(*args, **kwargs)

    return wrapped_view
