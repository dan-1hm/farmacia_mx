import re
import pytest

from app import create_app


def _extraer_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match is not None, "No se encontró csrf_token en el HTML."
    return match.group(1)


def _login(client, username: str, password: str = "Farmacia2026!"):
    resp_get = client.get("/login")
    assert resp_get.status_code == 200
    csrf_token = _extraer_csrf(resp_get.get_data(as_text=True))
    return client.post(
        "/login",
        data={
            "csrf_token": csrf_token,
            "username": username,
            "password": password,
        },
        follow_redirects=False,
    )


@pytest.fixture()
def app():
    application = create_app()
    application.config["TESTING"] = True
    return application


@pytest.fixture()
def client(app):
    return app.test_client()


def test_1_aislamiento_reportes_gerente_y_403_cajero(app, client):
    # cajero1 recibe 403 en /reportes y en exportaciones
    assert _login(client, "cajero1").status_code == 302
    assert client.get("/reportes").status_code == 403
    assert client.get("/reportes/exportar/utilidad/csv").status_code == 403

    # gerente1 (SUC01) accede a /reportes de su sucursal, pero recibe 403 si manipula sucursal_id
    client_g1 = app.test_client()
    assert _login(client_g1, "gerente1").status_code == 302
    resp_ok = client_g1.get("/reportes?tipo=utilidad")
    assert resp_ok.status_code == 200
    html_g1 = resp_ok.get_data(as_text=True)
    assert "SUC01" in html_g1
    assert "SUC02" not in html_g1

    assert client_g1.get("/reportes?tipo=utilidad&sucursal_id=2").status_code == 403
    assert client_g1.get("/reportes?tipo=utilidad&sucursal_id=todas").status_code == 403
    assert client_g1.get("/reportes/exportar/utilidad/csv?sucursal_id=2").status_code == 403


def test_2_panel_directivo_dueno_comparativa_3_sucursales(app, client):
    assert _login(client, "dueno").status_code == 302
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert "Panel de Dirección" in html
    assert "Comparativa entre sucursales" in html
    assert "SUC01" in html
    assert "SUC02" in html
    assert "SUC03" in html
    assert "chart-ventas-dias" in html
    assert "chart-top5-productos" in html

    # Confirmar que cajero1 ve panel operativo resumido sin comparativa directiva
    client_c1 = app.test_client()
    assert _login(client_c1, "cajero1").status_code == 302
    resp_c1 = client_c1.get("/")
    assert resp_c1.status_code == 200
    html_c1 = resp_c1.get_data(as_text=True)
    assert "Panel Operativo" in html_c1
    assert "Comparativa entre sucursales" not in html_c1


def test_3_exportaciones_csv_xlsx_pdf(client):
    assert _login(client, "dueno").status_code == 302

    # CSV
    resp_csv = client.get("/reportes/exportar/utilidad/csv")
    assert resp_csv.status_code == 200
    assert "text/csv" in resp_csv.headers["Content-Type"]
    assert "attachment" in resp_csv.headers.get("Content-Disposition", "")
    assert len(resp_csv.data) > 20
    assert "SUC01" in resp_csv.get_data(as_text=True)

    # XLSX (openpyxl)
    resp_xlsx = client.get("/reportes/exportar/utilidad/xlsx")
    assert resp_xlsx.status_code == 200
    assert (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        in resp_xlsx.headers["Content-Type"]
    )
    assert "attachment" in resp_xlsx.headers.get("Content-Disposition", "")
    assert resp_xlsx.data[:2] == b"PK"
    assert len(resp_xlsx.data) > 500

    # PDF (fpdf2)
    resp_pdf = client.get("/reportes/exportar/utilidad/pdf")
    assert resp_pdf.status_code == 200
    assert "application/pdf" in resp_pdf.headers["Content-Type"]
    assert "attachment" in resp_pdf.headers.get("Content-Disposition", "")
    assert resp_pdf.data[:4] == b"%PDF"
    assert len(resp_pdf.data) > 500


def test_4_reporte_traspasos_una_sucursal_y_todas(app, client):
    assert _login(client, "dueno").status_code == 302

    # Todas las sucursales
    resp_todas = client.get("/reportes?tipo=traspasos")
    assert resp_todas.status_code == 200
    assert "Traspasos y diferencias" in resp_todas.get_data(as_text=True)

    # Una sola sucursal
    resp_una = client.get("/reportes?tipo=traspasos&sucursal_id=1")
    assert resp_una.status_code == 200

    # Varias sucursales seleccionadas
    resp_multi = client.get("/reportes?tipo=traspasos&sucursal_id=1&sucursal_id=2")
    assert resp_multi.status_code == 200

    # Exportar traspasos en los 3 formatos sin error SQL
    assert client.get("/reportes/exportar/traspasos/csv?sucursal_id=1").status_code == 200
    assert client.get("/reportes/exportar/traspasos/xlsx").status_code == 200
    assert client.get("/reportes/exportar/traspasos/pdf").status_code == 200

    # Verificar los 7 tipos de reporte para dueno sin errores SQL
    for tipo in (
        "ventas_producto",
        "ventas_cajero",
        "ventas_pago",
        "utilidad",
        "mermas",
        "cuentas",
        "traspasos",
    ):
        assert client.get(f"/reportes?tipo={tipo}").status_code == 200

    # Verificar gerente1 en reporte de traspasos
    client_g1 = app.test_client()
    assert _login(client_g1, "gerente1").status_code == 302
    assert client_g1.get("/reportes?tipo=traspasos").status_code == 200
