from functools import wraps
from flask import abort, flash, g, redirect, request, url_for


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
