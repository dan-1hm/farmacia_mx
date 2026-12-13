# Farmacia Salud MX — Sistema Web de Administración de Cadena de Farmacias

Sistema web multi-sucursal construido con **Python (Flask)** y **MySQL / MariaDB** para la operación integral de una cadena de farmacias en México: catálogo global, precios por sucursal, inventario por lotes con despacho FEFO, punto de venta (POS) optimizado para lector de código de barras, control de recetas y medicamentos controlados (COFEPRIS), crédito global multi-sucursal, compras directas y centralizadas, traspasos entre sucursales, cortes de caja y reportes ejecutivos exportables a CSV, Excel (`.xlsx`) y PDF.

---

## Arquitectura general

- **Backend**: Flask 3 + Flask-WTF (CSRF en todos los formularios POST) + PyMySQL (`DictCursor`, consultas parametrizadas y transacciones explícitas con `SELECT ... FOR UPDATE`).
- **Base de datos**: MySQL 8.0+ / MariaDB 10.4+ (`InnoDB`, `utf8mb4`). Esquema y datos semilla en `database/schema.sql` y `database/seed.sql`.
- **Aislamiento multi-sucursal en servidor**:
  - Roles de matriz (`DUENO`, `ADMIN_GENERAL`) operan de forma consolidada y pueden cambiar de sucursal activa desde el selector superior (`/sucursales/seleccionar`).
  - Roles de sucursal (`GERENTE`, `FARMACEUTICO`, `CAJERO`, `ALMACEN`) quedan fijados estrictamente a su `sucursal_id` en servidor (`before_request` + `validar_acceso_sucursal`), bloqueando con `403` cualquier manipulación de parámetros GET/POST o URLs.
- **Módulos (Blueprints)**:
  - `app/auth`: login/logout, panel principal, bitácora de auditoría y gestión de usuarios por sucursal.
  - `app/sucursales`: catálogo de sucursales, folios consecutivos automáticos y selector de sucursal activa.
  - `app/catalogo`: catálogo global, sustitutos sugeridos por sustancia activa y concentración, existencias en todas las sucursales, precios especiales y API `/catalogo/api/buscar`.
  - `app/inventario`: servicio FEFO, bloqueo de lotes caducados, alertas (`v_alertas_caducidad`, `v_alertas_stock_bajo`), entradas manuales, Kardex/mermas y conteo físico.
  - `app/pos`: punto de venta rápido (atajos `F2`, `Enter`, `F4`, `Esc`), cálculo exacto con `Decimal` (IVA 0% y 16%), ticket imprimible, cancelaciones/devoluciones al lote original y apertura/retiros/corte de caja.
  - `app/recetas`: historial de recetas surtidas/retenidas y Libro de Medicamentos Controlados con exportación CSV.
  - `app/clientes`: clientes globales con límite de crédito único de cadena y abonos desde cualquier sucursal.
  - `app/compras`: proveedores, sugerencia de pedido detectando excedentes en otras sucursales, órdenes de compra directas y centralizadas con reparto, recepción de mercancía y cuentas por pagar.
  - `app/traspasos`: envíos directos, solicitudes de abastecimiento, recepción con diferencias y doble autorización sanitaria (`FARMACEUTICO` origen y destino) para controlados.
  - `app/reportes`: panel directivo/gerencial con gráficas Chart.js, 7 reportes multi-sucursal y exportación a CSV, `.xlsx` (`openpyxl`) y `.pdf` (`fpdf2`).

---

## Requisitos previos

- Python 3.11 o superior (probado en Python 3.14).
- MySQL 8.0+ o MariaDB 10.4+ (por ejemplo XAMPP en Windows).
- Git.

---

## Instalación local

1. **Clonar el repositorio y entrar al directorio**:
   ```bash
   git clone https://github.com/dan-1hm/farmacia_mx.git
   cd farmacia_mx
   ```

2. **Crear y activar el entorno virtual**:
   - En Windows (PowerShell):
     ```powershell
     python -m venv .venv
     .\.venv\Scripts\Activate.ps1
     ```
   - En Linux / macOS:
     ```bash
     python3 -m venv .venv
     source .venv/bin/activate
     ```

3. **Instalar dependencias**:
   ```bash
   pip install -r requirements.txt
   ```

4. **Configurar variables de entorno**:
   Copia `.env.example` a `.env` y ajusta las credenciales de tu base de datos y una `SECRET_KEY` aleatoria:
   ```powershell
   Copy-Item .env.example .env
   ```

---

## Base de datos y datos semilla

1. **Crear el esquema y cargar datos de prueba**:
   - Windows (PowerShell con XAMPP):
     ```powershell
     & "C:\xampp\mysql\bin\mysql.exe" -h 127.0.0.1 -u root --default-character-set=utf8mb4 -e "SOURCE database/schema.sql; SOURCE database/seed.sql;"
     ```
   - Linux / macOS:
     ```bash
     mysql -h 127.0.0.1 -u root --default-character-set=utf8mb4 < database/schema.sql
     mysql -h 127.0.0.1 -u root --default-character-set=utf8mb4 < database/seed.sql
     ```

2. **Verificar carga inicial (opcional)**:
   ```powershell
   & "C:\xampp\mysql\bin\mysql.exe" -h 127.0.0.1 -u root --default-character-set=utf8mb4 --table -e "SOURCE database/verify.sql;"
   ```

3. **Inicializar hashes seguros de contraseñas (`Farmacia2026!`)**:
   ```bash
   flask seed-passwords
   ```

4. **Ejecutar la aplicación**:
   ```bash
   python run.py
   ```
   Abre `http://127.0.0.1:5000` en tu navegador.

5. **Ejecutar la suite completa de pruebas (`pytest`)**:
   ```bash
   pytest -v
   ```

---

## Usuarios de prueba (Contraseña común: `Farmacia2026!`)

| Usuario | Rol | Sucursal | Alcance |
|---|---|---|---|
| `dueno` | Dueño / Dirección (`DUENO`) | SUC01 (Matriz) | Todas las sucursales |
| `admin` | Administrador General (`ADMIN_GENERAL`) | SUC01 (Matriz) | Todas las sucursales |
| `gerente1` | Gerente de Sucursal (`GERENTE`) | SUC01 | Solo SUC01 |
| `farma1` | Farmacéutico Responsable (`FARMACEUTICO`) | SUC01 | Solo SUC01 |
| `cajero1` | Cajero (`CAJERO`) | SUC01 | Solo SUC01 |
| `almacen1` | Almacén (`ALMACEN`) | SUC01 | Solo SUC01 |
| `gerente2` | Gerente de Sucursal (`GERENTE`) | SUC02 | Solo SUC02 |
| `farma2` | Farmacéutico Responsable (`FARMACEUTICO`) | SUC02 | Solo SUC02 |
| `cajero2` | Cajero (`CAJERO`) | SUC02 | Solo SUC02 |
| `almacen2` | Almacén (`ALMACEN`) | SUC02 | Solo SUC02 |
| `gerente3` | Gerente de Sucursal (`GERENTE`) | SUC03 | Solo SUC03 |
| `farma3` | Farmacéutico Responsable (`FARMACEUTICO`) | SUC03 | Solo SUC03 |
| `cajero3` | Cajero (`CAJERO`) | SUC03 | Solo SUC03 |
| `almacen3` | Almacén (`ALMACEN`) | SUC03 | Solo SUC03 |

---

## Despliegue en Alwaysdata (Python WSGI + MySQL)

1. **Base de datos MySQL**:
   - Desde el panel de Alwaysdata, crea una base de datos MySQL y un usuario con permisos sobre ella.
   - Importa `database/schema.sql` y `database/seed.sql` (o solo `schema.sql` en producción).

2. **Código y entorno virtual por SSH**:
   ```bash
   git clone https://github.com/dan-1hm/farmacia_mx.git ~/www/farmacia_mx
   cd ~/www/farmacia_mx
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

3. **Archivo `.env` en producción**:
   Crea `~/www/farmacia_mx/.env` con:
   ```dotenv
   FLASK_APP=run.py
   FLASK_DEBUG=0
   SECRET_KEY=<genera-una-clave-larga-aleatoria>
   SESSION_COOKIE_SECURE=true
   DB_HOST=mysql-<tu-cuenta>.alwaysdata.net
   DB_PORT=3306
   DB_USER=<usuario-mysql>
   DB_PASSWORD=<password-mysql>
   DB_NAME=<nombre-bd>
   ```
   Si cargaste el seed inicial, ejecuta `flask seed-passwords` una vez y cambia las contraseñas desde el módulo de Usuarios.

4. **Sitio WSGI en el panel de Alwaysdata**:
   - Tipo: **Python WSGI**.
   - Directorio de trabajo: `/home/<cuenta>/www/farmacia_mx`.
   - Archivo WSGI: `/home/<cuenta>/www/farmacia_mx/wsgi.py` (expone `application = create_app()`).
   - Entorno virtual: `/home/<cuenta>/www/farmacia_mx/.venv`.
   - Fuerza HTTPS para proteger las cookies `Secure` + `HttpOnly`.

---

## Respaldo de base de datos

- **Linux / macOS / Git Bash / Alwaysdata** (usando `scripts/backup.sh`):
  ```bash
  chmod +x scripts/backup.sh
  ./scripts/backup.sh
  ```
  Genera un respaldo comprimido en `./backups/farmacia_mx_YYYYMMDD_HHMMSS.sql.gz` tomando las credenciales desde `.env`.

- **Windows (PowerShell con XAMPP)**:
  ```powershell
  New-Item -ItemType Directory -Force -Path .\backups | Out-Null
  $stamp = Get-Date -Format "yyyyMMdd_HHmmss"
  & "C:\xampp\mysql\bin\mysqldump.exe" --host=127.0.0.1 --port=3306 --user=root --single-transaction --routines --triggers farmacia_mx > ".\backups\farmacia_mx_$stamp.sql"
  Compress-Archive -Path ".\backups\farmacia_mx_$stamp.sql" -DestinationPath ".\backups\farmacia_mx_$stamp.zip"
  Remove-Item ".\backups\farmacia_mx_$stamp.sql"
  ```
