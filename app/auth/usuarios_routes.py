from flask import abort, flash, g, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash

from app.auth import auth_bp
from app.db import execute, query_all, query_one, transaction
from app.utils.auditoria import registrar_bitacora
from app.utils.permisos import login_required, roles_requeridos, validar_acceso_sucursal

ROLES_OPERATIVOS = ("FARMACEUTICO", "CAJERO", "ALMACEN")


def _es_matriz_admin() -> bool:
    return bool(
        g.user
        and g.user.get("rol_clave") in ("DUENO", "ADMIN_GENERAL")
        and g.user.get("acceso_todas_sucursales")
    )


def _cargar_roles_disponibles():
    if _es_matriz_admin():
        return query_all("SELECT id, clave, nombre, es_rol_matriz FROM roles ORDER BY id ASC")
    placeholders = ", ".join(["%s"] * len(ROLES_OPERATIVOS))
    return query_all(
        f"SELECT id, clave, nombre, es_rol_matriz FROM roles WHERE clave IN ({placeholders}) ORDER BY id ASC",
        ROLES_OPERATIVOS,
    )


def _cargar_sucursales_disponibles():
    if _es_matriz_admin():
        return query_all(
            "SELECT id, clave, nombre FROM sucursales WHERE activa = 1 ORDER BY es_matriz DESC, id ASC"
        )
    if g.get("sucursal_activa"):
        return [g.sucursal_activa]
    return []


def _validar_formulario_usuario(form, es_nuevo: bool, excluir_id=None):
    es_matriz = _es_matriz_admin()

    datos = {
        "nombre_completo": form.get("nombre_completo", "").strip(),
        "username": form.get("username", "").strip(),
        "email": form.get("email", "").strip().lower(),
        "cedula_profesional": form.get("cedula_profesional", "").strip() or None,
        "rol_id": form.get("rol_id", "").strip(),
        "sucursal_id": form.get("sucursal_id", "").strip(),
        "password": form.get("password", ""),
    }

    errores = []

    if not datos["nombre_completo"]:
        errores.append("El nombre completo es obligatorio.")
    if not datos["username"]:
        errores.append("El nombre de usuario es obligatorio.")
    if not datos["email"]:
        errores.append("El correo electrónico es obligatorio.")

    if es_nuevo:
        if len(datos["password"]) < 8:
            errores.append("La contraseña es obligatoria y debe tener al menos 8 caracteres.")
    elif datos["password"] and len(datos["password"]) < 8:
        errores.append("Si cambias la contraseña, debe tener al menos 8 caracteres.")

    # Validacion estricta de rol en servidor
    try:
        rol_id = int(datos["rol_id"])
    except (TypeError, ValueError):
        rol_id = None

    rol = (
        query_one(
            "SELECT id, clave, nombre, es_rol_matriz FROM roles WHERE id = %s LIMIT 1",
            (rol_id,),
        )
        if rol_id is not None
        else None
    )
    if rol is None:
        errores.append("Selecciona un rol válido.")
    elif not es_matriz and rol["clave"] not in ROLES_OPERATIVOS:
        abort(403)

    # Validacion estricta de sucursal en servidor
    if es_matriz:
        try:
            sucursal_id = int(datos["sucursal_id"])
        except (TypeError, ValueError):
            sucursal_id = None

        sucursal = (
            query_one("SELECT id, clave FROM sucursales WHERE id = %s LIMIT 1", (sucursal_id,))
            if sucursal_id is not None
            else None
        )
        if sucursal is None:
            errores.append("Selecciona una sucursal válida.")
    else:
        if datos["sucursal_id"]:
            validar_acceso_sucursal(datos["sucursal_id"])
        sucursal_id = g.sucursal_activa_id
        if sucursal_id is None:
            abort(403)

    # Unicidad de username y email
    if datos["username"]:
        if excluir_id is None:
            dup_user = query_one(
                "SELECT id FROM usuarios WHERE username = %s LIMIT 1",
                (datos["username"],),
            )
        else:
            dup_user = query_one(
                "SELECT id FROM usuarios WHERE username = %s AND id <> %s LIMIT 1",
                (datos["username"], excluir_id),
            )
        if dup_user is not None:
            errores.append(f"El usuario '{datos['username']}' ya está registrado.")

    if datos["email"]:
        if excluir_id is None:
            dup_email = query_one(
                "SELECT id FROM usuarios WHERE email = %s LIMIT 1",
                (datos["email"],),
            )
        else:
            dup_email = query_one(
                "SELECT id FROM usuarios WHERE email = %s AND id <> %s LIMIT 1",
                (datos["email"], excluir_id),
            )
        if dup_email is not None:
            errores.append(f"El correo '{datos['email']}' ya está registrado.")

    if es_matriz and rol is not None:
        acceso_global = 1 if (rol["es_rol_matriz"] or form.get("acceso_todas_sucursales") in ("1", "on", "true")) else 0
    else:
        acceso_global = 0

    datos["rol_id"] = rol_id
    datos["sucursal_id"] = sucursal_id
    datos["acceso_todas_sucursales"] = acceso_global
    datos["rol_clave"] = rol["clave"] if rol else None

    return datos, errores


@auth_bp.route("/usuarios", methods=["GET"])
@login_required
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE")
def usuarios_listar():
    es_matriz = _es_matriz_admin()
    sucursal_filtro_raw = request.args.get("sucursal_id", "").strip()
    sucursal_filtro_id = None

    base_sql = """
        SELECT
            u.id,
            u.sucursal_id,
            u.nombre_completo,
            u.username,
            u.email,
            u.cedula_profesional,
            u.acceso_todas_sucursales,
            u.activo,
            u.ultimo_acceso,
            r.clave AS rol_clave,
            r.nombre AS rol_nombre,
            s.clave AS sucursal_clave,
            s.nombre AS sucursal_nombre
        FROM usuarios u
        INNER JOIN roles r ON r.id = u.rol_id
        LEFT JOIN sucursales s ON s.id = u.sucursal_id
    """

    if es_matriz:
        if sucursal_filtro_raw:
            try:
                sucursal_filtro_id = int(sucursal_filtro_raw)
            except ValueError:
                sucursal_filtro_id = None

        if sucursal_filtro_id is not None:
            usuarios = query_all(
                f"{base_sql} WHERE u.sucursal_id = %s ORDER BY u.activo DESC, u.id ASC",
                (sucursal_filtro_id,),
            )
        else:
            usuarios = query_all(
                f"{base_sql} ORDER BY u.sucursal_id ASC, u.rol_id ASC, u.id ASC"
            )
        sucursales = query_all(
            "SELECT id, clave, nombre FROM sucursales ORDER BY es_matriz DESC, id ASC"
        )
    else:
        if sucursal_filtro_raw:
            validar_acceso_sucursal(sucursal_filtro_raw)

        usuarios = query_all(
            f"{base_sql} WHERE u.sucursal_id = %s ORDER BY u.rol_id ASC, u.id ASC",
            (g.sucursal_activa_id,),
        )
        sucursales = []

    return render_template(
        "usuarios/listar.html",
        usuarios=usuarios,
        sucursales=sucursales,
        sucursal_filtro_id=sucursal_filtro_id,
        es_matriz=es_matriz,
        roles_operativos=ROLES_OPERATIVOS,
    )


@auth_bp.route("/usuarios/nuevo", methods=["GET", "POST"])
@login_required
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE")
def usuarios_nuevo():
    es_matriz = _es_matriz_admin()
    roles = _cargar_roles_disponibles()
    sucursales = _cargar_sucursales_disponibles()

    usuario_form = {
        "nombre_completo": "",
        "username": "",
        "email": "",
        "cedula_profesional": "",
        "rol_id": roles[0]["id"] if roles else None,
        "sucursal_id": g.sucursal_activa_id,
        "acceso_todas_sucursales": 0,
    }

    if request.method == "POST":
        datos, errores = _validar_formulario_usuario(request.form, es_nuevo=True)
        if errores:
            for err in errores:
                flash(err, "error")
            return render_template(
                "usuarios/form.html",
                modo="nuevo",
                usuario=datos,
                roles=roles,
                sucursales=sucursales,
                es_matriz=es_matriz,
            )

        password_hash = generate_password_hash(datos["password"])

        with transaction():
            nuevo_id = execute(
                """
                INSERT INTO usuarios (
                    sucursal_id,
                    rol_id,
                    nombre_completo,
                    username,
                    email,
                    password_hash,
                    cedula_profesional,
                    acceso_todas_sucursales
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    datos["sucursal_id"],
                    datos["rol_id"],
                    datos["nombre_completo"],
                    datos["username"],
                    datos["email"],
                    password_hash,
                    datos["cedula_profesional"],
                    datos["acceso_todas_sucursales"],
                ),
                commit=False,
            )

            registrar_bitacora(
                modulo="USUARIOS",
                accion="CREAR_USUARIO",
                entidad="usuarios",
                entidad_id=nuevo_id,
                detalle=f"Alta de usuario '{datos['username']}' con rol {datos['rol_clave']}",
                sucursal_id=datos["sucursal_id"],
                commit=False,
            )

        flash(f"Usuario '{datos['username']}' creado correctamente.", "success")
        return redirect(url_for("auth.usuarios_listar"))

    return render_template(
        "usuarios/form.html",
        modo="nuevo",
        usuario=usuario_form,
        roles=roles,
        sucursales=sucursales,
        es_matriz=es_matriz,
    )


@auth_bp.route("/usuarios/<int:usuario_id>/editar", methods=["GET", "POST"])
@login_required
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE")
def usuarios_editar(usuario_id: int):
    es_matriz = _es_matriz_admin()
    objetivo = query_one(
        """
        SELECT
            u.id,
            u.sucursal_id,
            u.rol_id,
            u.nombre_completo,
            u.username,
            u.email,
            u.cedula_profesional,
            u.acceso_todas_sucursales,
            u.activo,
            r.clave AS rol_clave
        FROM usuarios u
        INNER JOIN roles r ON r.id = u.rol_id
        WHERE u.id = %s
        LIMIT 1
        """,
        (usuario_id,),
    )
    if objetivo is None:
        abort(404)

    if not es_matriz:
        validar_acceso_sucursal(objetivo["sucursal_id"])
        if objetivo["rol_clave"] not in ROLES_OPERATIVOS:
            abort(403)

    roles = _cargar_roles_disponibles()
    sucursales = _cargar_sucursales_disponibles()

    if request.method == "POST":
        datos, errores = _validar_formulario_usuario(
            request.form, es_nuevo=False, excluir_id=usuario_id
        )
        if errores:
            for err in errores:
                flash(err, "error")
            datos["id"] = usuario_id
            return render_template(
                "usuarios/form.html",
                modo="editar",
                usuario=datos,
                roles=roles,
                sucursales=sucursales,
                es_matriz=es_matriz,
            )

        with transaction():
            if datos["password"]:
                password_hash = generate_password_hash(datos["password"])
                execute(
                    """
                    UPDATE usuarios
                    SET
                        sucursal_id = %s,
                        rol_id = %s,
                        nombre_completo = %s,
                        username = %s,
                        email = %s,
                        password_hash = %s,
                        cedula_profesional = %s,
                        acceso_todas_sucursales = %s
                    WHERE id = %s
                    """,
                    (
                        datos["sucursal_id"],
                        datos["rol_id"],
                        datos["nombre_completo"],
                        datos["username"],
                        datos["email"],
                        password_hash,
                        datos["cedula_profesional"],
                        datos["acceso_todas_sucursales"],
                        usuario_id,
                    ),
                    commit=False,
                )
            else:
                execute(
                    """
                    UPDATE usuarios
                    SET
                        sucursal_id = %s,
                        rol_id = %s,
                        nombre_completo = %s,
                        username = %s,
                        email = %s,
                        cedula_profesional = %s,
                        acceso_todas_sucursales = %s
                    WHERE id = %s
                    """,
                    (
                        datos["sucursal_id"],
                        datos["rol_id"],
                        datos["nombre_completo"],
                        datos["username"],
                        datos["email"],
                        datos["cedula_profesional"],
                        datos["acceso_todas_sucursales"],
                        usuario_id,
                    ),
                    commit=False,
                )

            registrar_bitacora(
                modulo="USUARIOS",
                accion="EDITAR_USUARIO",
                entidad="usuarios",
                entidad_id=usuario_id,
                detalle=f"Actualización de usuario '{datos['username']}' (rol {datos['rol_clave']})",
                sucursal_id=datos["sucursal_id"],
                commit=False,
            )

        flash(f"Usuario '{datos['username']}' actualizado correctamente.", "success")
        return redirect(url_for("auth.usuarios_listar"))

    return render_template(
        "usuarios/form.html",
        modo="editar",
        usuario=objetivo,
        roles=roles,
        sucursales=sucursales,
        es_matriz=es_matriz,
    )


@auth_bp.route("/usuarios/<int:usuario_id>/toggle", methods=["POST"])
@login_required
@roles_requeridos("DUENO", "ADMIN_GENERAL", "GERENTE")
def usuarios_toggle(usuario_id: int):
    es_matriz = _es_matriz_admin()
    objetivo = query_one(
        """
        SELECT u.id, u.sucursal_id, u.username, u.activo, r.clave AS rol_clave
        FROM usuarios u
        INNER JOIN roles r ON r.id = u.rol_id
        WHERE u.id = %s
        LIMIT 1
        """,
        (usuario_id,),
    )
    if objetivo is None:
        abort(404)

    if not es_matriz:
        validar_acceso_sucursal(objetivo["sucursal_id"])
        if objetivo["rol_clave"] not in ROLES_OPERATIVOS:
            abort(403)

    if usuario_id == g.user["id"]:
        flash("No puedes desactivar tu propio usuario en sesión.", "error")
        return redirect(url_for("auth.usuarios_listar"))

    nuevo_estado = 0 if objetivo["activo"] else 1
    accion = "ACTIVAR_USUARIO" if nuevo_estado == 1 else "DESACTIVAR_USUARIO"
    etiqueta = "activado" if nuevo_estado == 1 else "desactivado"

    with transaction():
        execute(
            "UPDATE usuarios SET activo = %s WHERE id = %s",
            (nuevo_estado, usuario_id),
            commit=False,
        )
        registrar_bitacora(
            modulo="USUARIOS",
            accion=accion,
            entidad="usuarios",
            entidad_id=usuario_id,
            detalle=f"Usuario '{objetivo['username']}' {etiqueta}",
            sucursal_id=objetivo["sucursal_id"],
            commit=False,
        )

    flash(f"Usuario '{objetivo['username']}' {etiqueta} correctamente.", "success")
    return redirect(url_for("auth.usuarios_listar"))
