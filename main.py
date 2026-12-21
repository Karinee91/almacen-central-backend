from datetime import datetime, timedelta
import io
import os
import re
import time
from typing import Optional
from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session
from passlib.context import CryptContext
from pypdf import PdfReader
import jwt

from database import Base, engine, get_db
import models

Base.metadata.create_all(bind=engine)

app = FastAPI(title="Almacén Central ERP API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "https://almacen-central-erp.onrender.com",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
JWT_SECRET = os.getenv("JWT_SECRET", "clave_secreta_erp_local_2026")


def actualizar_esquema_db(db: Session):
    """Agrega columnas nuevas y la tabla historial_bajas en PostgreSQL si aún no existen."""
    sentencias = [
        "ALTER TABLE ordenes_compra ADD COLUMN IF NOT EXISTS regimen_proveedor VARCHAR(40) DEFAULT 'GENERAL_PM'",
        "ALTER TABLE ordenes_compra ADD COLUMN IF NOT EXISTS tipo_operacion VARCHAR(30) DEFAULT 'MERCANCIA'",
        "ALTER TABLE ordenes_compra ADD COLUMN IF NOT EXISTS fecha_autorizacion VARCHAR(40)",
        "ALTER TABLE ordenes_compra ADD COLUMN IF NOT EXISTS retencion_isr FLOAT DEFAULT 0.0",
        "ALTER TABLE ordenes_compra ADD COLUMN IF NOT EXISTS retencion_iva FLOAT DEFAULT 0.0",
        "ALTER TABLE ordenes_compra ADD COLUMN IF NOT EXISTS neto_a_pagar FLOAT DEFAULT 0.0",
        "ALTER TABLE articulos ADD COLUMN IF NOT EXISTS activo BOOLEAN DEFAULT TRUE",
        "ALTER TABLE articulos ALTER COLUMN stock_actual TYPE DOUBLE PRECISION USING stock_actual::double precision",
        "ALTER TABLE articulos ALTER COLUMN stock_minimo TYPE DOUBLE PRECISION USING stock_minimo::double precision",
        """
        CREATE TABLE IF NOT EXISTS historial_bajas (
            id VARCHAR(80) PRIMARY KEY,
            sku VARCHAR(120) NOT NULL,
            descripcion VARCHAR(255) NOT NULL,
            stock_al_momento DOUBLE PRECISION DEFAULT 0.0,
            motivo TEXT NOT NULL,
            solicitado_por VARCHAR(150) NOT NULL,
            fecha_solicitud VARCHAR(40) NOT NULL,
            estatus VARCHAR(30) DEFAULT 'PENDIENTE',
            autorizado_por VARCHAR(150),
            fecha_autorizacion VARCHAR(40),
            comentario_resolucion TEXT
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS historial_usuarios (
            id VARCHAR(80) PRIMARY KEY,
            usuario_id VARCHAR(80) NOT NULL,
            nombre VARCHAR(150) NOT NULL,
            correo VARCHAR(150) NOT NULL,
            rol_etiqueta VARCHAR(100),
            accion VARCHAR(30) NOT NULL,
            motivo TEXT,
            realizado_por VARCHAR(150) NOT NULL,
            fecha VARCHAR(40) NOT NULL
        )
        """,
    ]
    for sql in sentencias:
        try:
            db.execute(text(sql))
            db.commit()
        except Exception:
            db.rollback()


def asegurar_datos_iniciales(db: Session):
    actualizar_esquema_db(db)

    admin = db.query(models.Usuario).filter(models.Usuario.id == "usr-admin-central").first()
    if not admin:
        db.add(
            models.Usuario(
                id="usr-admin-central",
                nombre="Administrador Central",
                correo="admin@almacencentral.mx",
                password_hash=pwd_context.hash("123"),
                rol_codigo="GERENTE_CENTRAL",
                rol_etiqueta="Gerente Central",
                sede_id=None,
                activo=True,
                es_principal=True,
            )
        )

    if db.query(models.CategoriaSat).count() == 0:
        categorias_seed = [
            models.CategoriaSat(
                id="cat-1",
                nombre="Mercancía General / Insumos Gravados (16%)",
                prefijo_sku="GEN",
                clave_sat="01010101",
                clave_unidad_default="H87",
                tasa_iva_default=0.16,
                tasa_ieps_default=0.0,
                ubicacion_default="Almacén General - Rack A1",
                requiere_caducidad_default=False,
            ),
            models.CategoriaSat(
                id="cat-2",
                nombre="Alimentos / Perecederos / Insumos Tasa 0%",
                prefijo_sku="ALI",
                clave_sat="50111500",
                clave_unidad_default="KGM",
                tasa_iva_default=0.0,
                tasa_ieps_default=0.0,
                ubicacion_default="Zona Controlada / Cámara - Z1",
                requiere_caducidad_default=True,
            ),
            models.CategoriaSat(
                id="cat-3",
                nombre="Bebidas y Productos con IEPS (16% + 8%)",
                prefijo_sku="BEB",
                clave_sat="50202306",
                clave_unidad_default="XBX",
                tasa_iva_default=0.16,
                tasa_ieps_default=0.08,
                ubicacion_default="Bodega Tarimas - B1",
                requiere_caducidad_default=True,
            ),
            models.CategoriaSat(
                id="cat-4",
                nombre="Refacciones / Equipo Industrial / Mantenimiento",
                prefijo_sku="REF",
                clave_sat="26101100",
                clave_unidad_default="H87",
                tasa_iva_default=0.16,
                tasa_ieps_default=0.0,
                ubicacion_default="Zona Técnica - P01",
                requiere_caducidad_default=False,
            ),
            models.CategoriaSat(
                id="cat-5",
                nombre="Empaques / Desechables / Material de Limpieza",
                prefijo_sku="SUM",
                clave_sat="47131800",
                clave_unidad_default="XBX",
                tasa_iva_default=0.16,
                tasa_ieps_default=0.0,
                ubicacion_default="Estantería Suministros - C1",
                requiere_caducidad_default=False,
            ),
            models.CategoriaSat(
                id="cat-6",
                nombre="Insumos Médicos / Curación / Farmacia (0%)",
                prefijo_sku="MED",
                clave_sat="42142900",
                clave_unidad_default="XBX",
                tasa_iva_default=0.0,
                tasa_ieps_default=0.0,
                ubicacion_default="Anaquel Clínico - M1",
                requiere_caducidad_default=True,
            ),
        ]
        db.add_all(categorias_seed)

    if db.query(models.Articulo).count() == 0:
        articulos_seed = [
            models.Articulo(
                sku="SAT-50404100-HEM-01",
                descripcion="Suero Rehidratante Solución 500ml",
                marca="Baxter",
                empaque="Caja c/24 pzas",
                clave_sat_esperada="50404100",
                clave_unidad_esperada="XBX",
                tasa_iva_esperada=0.0,
                tasa_ieps_esperada=0.0,
                stock_actual=120,
                stock_minimo=40,
                ubicacion_default="Pasillo A - Rack 02",
                requiere_caducidad=True,
                ultimo_precio=315.0,
            ),
            models.Articulo(
                sku="SAT-42142900-GLV-08",
                descripcion="Guante Nitrilo Resistente Talla M",
                marca="3M",
                empaque="Caja c/100 pzas",
                clave_sat_esperada="42142900",
                clave_unidad_esperada="XBX",
                tasa_iva_esperada=0.16,
                tasa_ieps_esperada=0.0,
                stock_actual=85,
                stock_minimo=30,
                ubicacion_default="Pasillo B - Rack 04",
                requiere_caducidad=True,
                ultimo_precio=180.0,
            ),
            models.Articulo(
                sku="MOT-001-A",
                descripcion="Motor Eléctrico Industrial 5HP Trifásico",
                marca="Siemens",
                empaque="Pallet Indiv. Emplayado",
                clave_sat_esperada="26101100",
                clave_unidad_esperada="H87",
                tasa_iva_esperada=0.16,
                tasa_ieps_esperada=0.0,
                stock_actual=4,
                stock_minimo=5,
                ubicacion_default="Zona Pesada - P01",
                requiere_caducidad=False,
                ultimo_precio=8400.0,
            ),
            models.Articulo(
                sku="VAL-IND-04",
                descripcion='Válvula de Control Neumática 2"',
                marca="Festo",
                empaque="Caja Individual",
                clave_sat_esperada="40141600",
                clave_unidad_esperada="H87",
                tasa_iva_esperada=0.16,
                tasa_ieps_esperada=0.0,
                stock_actual=18,
                stock_minimo=10,
                ubicacion_default="Pasillo C - Rack 01",
                requiere_caducidad=False,
                ultimo_precio=4200.0,
            ),
        ]
        db.add_all(articulos_seed)

    if db.query(models.ProveedorFiscal).count() == 0:
        proveedores_seed = [
            models.ProveedorFiscal(
                id="prov-1",
                nombre="TECHSUPPLY INDUSTRIES",
                rfc="TSI180302XYZ",
                codigo_postal_fiscal="72000",
                tipo_persona="MORAL",
                regimen_fiscal="GENERAL_PM",
                tipo_operacion_default="MERCANCIA",
                estatus_sat="ACTIVO",
                opinion_cumplimiento_32d="POSITIVA",
                situacion_69b="LIMPIO",
                banco="BBVA México",
                clabe_interbancaria="012180001928374651",
                validado_por_contabilidad=True,
            ),
            models.ProveedorFiscal(
                id="prov-2",
                nombre="INSUMOS MÉDICOS DEL CENTRO",
                rfc="IMC200514AB9",
                codigo_postal_fiscal="06600",
                tipo_persona="MORAL",
                regimen_fiscal="GENERAL_PM",
                tipo_operacion_default="MERCANCIA",
                estatus_sat="ACTIVO",
                opinion_cumplimiento_32d="POSITIVA",
                situacion_69b="LIMPIO",
                banco="Banorte",
                clabe_interbancaria="072580004512983410",
                validado_por_contabilidad=True,
            ),
            models.ProveedorFiscal(
                id="prov-3",
                nombre="JORGE RAMÍREZ TORRES",
                rfc="RATJ850412H90",
                codigo_postal_fiscal="72495",
                tipo_persona="FISICA",
                regimen_fiscal="RESICO",
                tipo_operacion_default="MERCANCIA",
                estatus_sat="ACTIVO",
                opinion_cumplimiento_32d="POSITIVA",
                situacion_69b="LIMPIO",
                banco="Santander",
                clabe_interbancaria="014650605123456789",
                validado_por_contabilidad=True,
            ),
        ]
        db.add_all(proveedores_seed)

    db.commit()


@app.on_event("startup")
def startup_event():
    db = next(get_db())
    try:
        asegurar_datos_iniciales(db)
    finally:
        db.close()


class LoginRequest(BaseModel):
    correo: str
    password: str


class SedeCreate(BaseModel):
    codigo: str
    nombre: str


class UsuarioCreate(BaseModel):
    nombre: str
    correo: str
    password: str
    rolCodigo: str
    rolEtiqueta: str
    sedeId: Optional[str] = None

class CambioEstadoUsuarioRequest(BaseModel):
    motivo: Optional[str] = ""
    realizadoPor: str = "Sistema"    


class UsuarioUpdate(BaseModel):
    nombre: str
    correo: str
    password: Optional[str] = None
    rolCodigo: str
    rolEtiqueta: str
    sedeId: Optional[str] = None


class CategoriaSatCreate(BaseModel):
    nombre: str
    prefijoSku: str
    claveSat: str
    claveUnidadDefault: str = "H87"
    tasaIvaDefault: float = 0.16
    tasaIepsDefault: float = 0.0
    ubicacionDefault: str = "Almacén General"
    requiereCaducidadDefault: bool = False


class ArticuloCreate(BaseModel):
    sku: str
    descripcion: str
    marca: str = "Genérico"
    empaque: str = "Pieza individual"
    claveSatEsperada: str = "01010101"
    claveUnidadEsperada: str = "H87"
    tasaIvaEsperada: float = 0.16
    tasaIepsEsperada: float = 0.0
    stockActual: float = 0.0
    stockMinimo: float = 0.0
    ubicacionDefault: str = "Almacén General"
    requiereCaducidad: bool = False
    ultimoPrecio: float = 0.0


class ArticuloLoteRequest(BaseModel):
    articulos: list[ArticuloCreate]


class FusionarArticuloRequest(BaseModel):
    skuOrigen: str
    skuDestino: str


class SolicitarBajaRequest(BaseModel):
    motivo: str
    solicitadoPor: str


class ResolverBajaRequest(BaseModel):
    autorizadoPor: str
    comentario: Optional[str] = ""


class ReactivarArticuloRequest(BaseModel):
    reactivadoPor: str
    motivo: Optional[str] = "Reactivación autorizada"


class ProveedorCreate(BaseModel):
    nombre: str
    rfc: str
    codigoPostalFiscal: str
    tipoPersona: str = "MORAL"
    regimenFiscal: str = "GENERAL_PM"
    tipoOperacionDefault: str = "MERCANCIA"
    estatusSat: str = "ACTIVO"
    opinionCumplimiento32D: str = "POSITIVA"
    situacion69B: str = "LIMPIO"
    banco: Optional[str] = None
    clabeInterbancaria: Optional[str] = None
    validadoPorContabilidad: bool = False


class OrdenPartidaIn(BaseModel):
    sku: str
    descripcion: str
    cantidadSolicitada: int
    precioCotizado: float
    sedeDestinoId: Optional[str] = None
    folioRequisicion: Optional[str] = None


class OrdenCompraCreate(BaseModel):
    folio: str
    fechaCreacion: str
    origen: str = "COMPRA_DIRECTA"
    proveedorId: str
    proveedorNombre: str
    proveedorRfc: str
    regimenProveedor: str = "GENERAL_PM"
    tipoOperacion: str = "MERCANCIA"
    esCompraCredito: bool = True
    diasCredito: int = 30
    estatus: str = "PENDIENTE_FIRMA"
    creadoPor: str
    notas: Optional[str] = ""
    partidas: list[OrdenPartidaIn]
    subtotal: float = 0.0
    iepsTotal: float = 0.0
    ivaTotal: float = 0.0
    retencionIsr: float = 0.0
    retencionIva: float = 0.0
    total: float = 0.0
    netoAPagar: float = 0.0


class AutorizarOrdenRequest(BaseModel):
    autorizadoPor: str


class PartidaRecepcionIn(BaseModel):
    sku: str
    cantidadRecibida: float
    precioFinalUnitario: float
    ubicacionDestino: str


class RecepcionEntradaRequest(BaseModel):
    folioOC: str
    partidasRecibidas: list[PartidaRecepcionIn]


MESES_SAT = {
    "ENERO": "01",
    "FEBRERO": "02",
    "MARZO": "03",
    "ABRIL": "04",
    "MAYO": "05",
    "JUNIO": "06",
    "JULIO": "07",
    "AGOSTO": "08",
    "SEPTIEMBRE": "09",
    "SETIEMBRE": "09",
    "OCTUBRE": "10",
    "NOVIEMBRE": "11",
    "DICIEMBRE": "12",
}


def extraer_datos_csf_texto(texto_crudo: str) -> dict:
    lineas = [re.sub(r"\s+", " ", l).strip() for l in texto_crudo.splitlines() if l.strip()]
    texto_plano = " ".join(lineas)

    rfc = ""
    m_rfc = re.search(r"R\.?F\.?C\.?:\s*([A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3})", texto_plano, re.IGNORECASE)
    if m_rfc:
        rfc = m_rfc.group(1).upper()
    else:
        m_rfc_alt = re.search(r"\b([A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3})\b", texto_plano)
        if m_rfc_alt:
            rfc = m_rfc_alt.group(1).upper()

    tipo_persona = "FISICA" if len(rfc) == 13 else "MORAL"

    nombre = ""
    if tipo_persona == "MORAL":
        m_razon = re.search(
            r"Denominaci[oó]n\s*/\s*Raz[oó]n\s*Social:\s*(.+?)(?=\s*(?:R[eé]gimen\s*Capital|Nombre\s*Comercial|Fecha\s*inicio|Datos\s*del\s*domicilio))",
            texto_plano,
            re.IGNORECASE,
        )
        if m_razon and "RÉGIMEN CAPITAL" not in m_razon.group(1).upper():
            nombre = m_razon.group(1).strip().upper()
    else:
        m_nom = re.search(r"Nombre\s*\(s\):\s*(.+?)(?=\s*Primer\s*Apellido:)", texto_plano, re.IGNORECASE)
        m_ap1 = re.search(r"Primer\s*Apellido:\s*(.+?)(?=\s*(?:Segundo\s*Apellido:|Fecha\s*inicio))", texto_plano, re.IGNORECASE)
        m_ap2 = re.search(r"Segundo\s*Apellido:\s*(.+?)(?=\s*(?:Fecha\s*inicio|Estatus\s*en\s*el\s*padr[oó]n))", texto_plano, re.IGNORECASE)
        partes = [
            m_nom.group(1).strip() if m_nom else "",
            m_ap1.group(1).strip() if m_ap1 else "",
            m_ap2.group(1).strip() if m_ap2 else "",
        ]
        candidato = " ".join([p for p in partes if p]).upper()
        if candidato and "PRIMER APELLIDO" not in candidato:
            nombre = candidato

    if not nombre:
        for i, linea in enumerate(lineas):
            if re.search(r"^(Denominaci[oó]n/Raz[oó]n Social|Nombre\s*\(s\)):?$", linea, re.IGNORECASE):
                if i + 1 < len(lineas):
                    nombre = lineas[i + 1].upper()
                    break

    cp = ""
    m_cp = re.search(r"C[oó]digo\s*Postal:\s*(\d{5})", texto_plano, re.IGNORECASE)
    if m_cp:
        cp = m_cp.group(1)
    else:
        for i, linea in enumerate(lineas):
            if re.search(r"^C[oó]digo\s*Postal:?$", linea, re.IGNORECASE) and i + 1 < len(lineas):
                m_num = re.search(r"\b(\d{5})\b", lineas[i + 1])
                if m_num:
                    cp = m_num.group(1)
                    break

    estatus_sat = "ACTIVO"
    m_est = re.search(r"Estatus\s*en\s*el\s*padr[oó]n:\s*([A-ZÁÉÍÓÚÑ]+)", texto_plano, re.IGNORECASE)
    if m_est:
        val_est = m_est.group(1).upper()
        if any(p in val_est for p in ["SUSPEND", "CANCEL", "BAJA"]):
            estatus_sat = "SUSPENDIDO"

    fecha_emision = ""
    m_fecha = re.search(r"A\s+(\d{1,2})\s+DE\s+([A-Z]+)\s+DE\s+(20\d{2})", texto_plano, re.IGNORECASE)
    if m_fecha:
        dia = m_fecha.group(1).zfill(2)
        mes_txt = m_fecha.group(2).upper()
        anio = m_fecha.group(3)
        mes_num = MESES_SAT.get(mes_txt, "01")
        fecha_emision = f"{anio}-{mes_num}-{dia}"

    if tipo_persona == "MORAL":
        regimen = "GENERAL_PM"
    else:
        regimen = "ACT_EMPRESARIAL"
        m_sec = re.search(r"Reg[ií]menes:\s*(.+?)(?=\s*(?:Obligaciones:|Sus\s*datos\s*personales))", texto_plano, re.IGNORECASE)
        sec_upper = (m_sec.group(1) if m_sec else texto_plano).upper()

        if "SIMPLIFICADO DE CONFIANZA" in sec_upper or "626" in sec_upper:
            if any(w in sec_upper for w in ["AGRÍCOLAS", "AGRICOLAS", "GANADERAS", "SILVÍCOLAS", "SILVICOLAS", "PESQUERAS"]):
                regimen = "RESICO_AGAPE"
            else:
                regimen = "RESICO"
        elif "ACTIVIDADES EMPRESARIALES" in sec_upper or "612" in sec_upper:
            regimen = "ACT_EMPRESARIAL"

    return {
        "rfc": rfc,
        "nombre": nombre,
        "tipoPersona": tipo_persona,
        "codigoPostalFiscal": cp,
        "regimenFiscal": regimen,
        "fechaEmisionCsf": fecha_emision,
        "estatusSat": estatus_sat,
    }


def obtener_historial_90_dias(db: Session, art: models.Articulo) -> list[float]:
    limite_90d = datetime.utcnow() - timedelta(days=90)
    registros = (
        db.query(models.HistorialPrecio)
        .filter(
            models.HistorialPrecio.sku == art.sku,
            models.HistorialPrecio.fecha_compra >= limite_90d,
        )
        .order_by(models.HistorialPrecio.fecha_compra.desc())
        .all()
    )
    if registros:
        return [r.precio_unitario for r in registros]
    return [art.ultimo_precio] if art.ultimo_precio else [0.0]


@app.get("/health")
def health_check():
    return {"status": "ok", "database": "almacen_central_erp"}


@app.post("/auth/login")
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = (
        db.query(models.Usuario)
        .filter(models.Usuario.correo == payload.correo.strip().lower())
        .first()
    )
    if not user or not pwd_context.verify(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Correo o contraseña incorrectos.")
    if not user.activo:
        raise HTTPException(status_code=403, detail="Usuario suspendido.")

    token = jwt.encode(
        {
            "sub": user.id,
            "rolCodigo": user.rol_codigo,
            "sedeId": user.sede_id,
        },
        JWT_SECRET,
        algorithm="HS256",
    )

    sede_nombre = user.sede.nombre if user.sede else "Almacén Central (Nodo Principal)"

    return {
        "token": token,
        "usuario": {
            "id": user.id,
            "nombre": user.nombre,
            "email": user.correo,
            "rol": user.rol_etiqueta,
            "rolCodigo": user.rol_codigo,
            "sedeId": user.sede_id,
            "sede": {
                "nombre": sede_nombre,
                "muelle": "Operación Local en Piso" if user.sede_id else "Andén Central - Distribución",
            },
        },
    }


@app.get("/sedes")
def listar_sedes(db: Session = Depends(get_db)):
    sedes = db.query(models.SedeSubalmacen).filter(models.SedeSubalmacen.activa == True).all()
    return [{"id": s.id, "codigo": s.codigo, "nombre": s.nombre} for s in sedes]


@app.post("/sedes")
def crear_sede(payload: SedeCreate, db: Session = Depends(get_db)):
    codigo_limpio = payload.codigo.strip().upper()
    if db.query(models.SedeSubalmacen).filter(models.SedeSubalmacen.codigo == codigo_limpio).first():
        raise HTTPException(status_code=400, detail=f"El código {codigo_limpio} ya existe.")

    nueva = models.SedeSubalmacen(
        id=f"sub-{int(time.time() * 1000)}",
        codigo=codigo_limpio,
        nombre=payload.nombre.strip(),
    )
    db.add(nueva)
    db.commit()
    db.refresh(nueva)
    return {"id": nueva.id, "codigo": nueva.codigo, "nombre": nueva.nombre}


@app.get("/usuarios")
def listar_usuarios(db: Session = Depends(get_db)):
    usuarios = db.query(models.Usuario).order_by(models.Usuario.creado_en.asc()).all()
    return [
        {
            "id": u.id,
            "nombre": u.nombre,
            "correo": u.correo,
            "rolCodigo": u.rol_codigo,
            "rolEtiqueta": u.rol_etiqueta,
            "sedeId": u.sede_id,
            "sedeNombre": u.sede.nombre if u.sede else "Almacén Central (Nodo Principal)",
            "activo": u.activo,
            "esPrincipal": u.es_principal,
        }
        for u in usuarios
    ]


@app.post("/usuarios")
def crear_usuario(payload: UsuarioCreate, db: Session = Depends(get_db)):
    correo_limpio = payload.correo.strip().lower()
    if db.query(models.Usuario).filter(models.Usuario.correo == correo_limpio).first():
        raise HTTPException(status_code=400, detail="Ese correo ya está registrado.")

    nuevo = models.Usuario(
        id=f"usr-{int(time.time() * 1000)}",
        nombre=payload.nombre.strip(),
        correo=correo_limpio,
        password_hash=pwd_context.hash(payload.password),
        rol_codigo=payload.rolCodigo,
        rol_etiqueta=payload.rolEtiqueta,
        sede_id=payload.sedeId,
        activo=True,
        es_principal=False,
    )
    db.add(nuevo)
    db.commit()
    db.refresh(nuevo)
    return {"id": nuevo.id, "nombre": nuevo.nombre, "correo": nuevo.correo}


@app.put("/usuarios/{usuario_id}")
def actualizar_usuario(usuario_id: str, payload: UsuarioUpdate, db: Session = Depends(get_db)):
    user = db.query(models.Usuario).filter(models.Usuario.id == usuario_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")

    correo_limpio = payload.correo.strip().lower()
    duplicado = (
        db.query(models.Usuario)
        .filter(models.Usuario.correo == correo_limpio, models.Usuario.id != usuario_id)
        .first()
    )
    if duplicado:
        raise HTTPException(status_code=400, detail="Ese correo ya está asignado a otro usuario.")

    user.nombre = payload.nombre.strip()
    user.correo = correo_limpio

    if not user.es_principal:
        user.rol_codigo = payload.rolCodigo
        user.rol_etiqueta = payload.rolEtiqueta
        user.sede_id = payload.sedeId

    if payload.password and payload.password.strip():
        user.password_hash = pwd_context.hash(payload.password.strip())

    db.commit()
    db.refresh(user)
    return {"id": user.id, "nombre": user.nombre, "correo": user.correo}


@app.get("/usuarios/historial")
def listar_historial_usuarios(db: Session = Depends(get_db)):
    rows = db.execute(
        text(
            """
            SELECT id, usuario_id, nombre, correo, rol_etiqueta,
                   accion, motivo, realizado_por, fecha
            FROM historial_usuarios
            ORDER BY id DESC
            """
        )
    ).fetchall()
    return [
        {
            "id": r[0],
            "usuarioId": r[1],
            "nombre": r[2],
            "correo": r[3],
            "rolEtiqueta": r[4] or "",
            "accion": r[5],
            "motivo": r[6] or "",
            "realizadoPor": r[7],
            "fecha": r[8],
        }
        for r in rows
    ]


@app.patch("/usuarios/{usuario_id}/estado")
def cambiar_estado_usuario(
    usuario_id: str,
    payload: Optional[CambioEstadoUsuarioRequest] = None,
    db: Session = Depends(get_db),
):
    user = db.query(models.Usuario).filter(models.Usuario.id == usuario_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    if user.es_principal:
        raise HTTPException(
            status_code=400, detail="No se puede suspender al administrador principal."
        )

    user.activo = not user.activo
    accion = "REACTIVADO" if user.activo else "DESACTIVADO"
    motivo = (
        payload.motivo.strip()
        if payload and payload.motivo
        else ("Reactivación de acceso" if user.activo else "Desactivación de acceso")
    )
    realizado_por = (
        payload.realizadoPor.strip()
        if payload and payload.realizadoPor
        else "Administrador Central"
    )
    ahora = datetime.now().strftime("%d/%m/%Y %H:%M")

    db.execute(
        text(
            """
            INSERT INTO historial_usuarios (
                id, usuario_id, nombre, correo, rol_etiqueta,
                accion, motivo, realizado_por, fecha
            ) VALUES (
                :id, :usuario_id, :nombre, :correo, :rol_etiqueta,
                :accion, :motivo, :realizado_por, :fecha
            )
            """
        ),
        {
            "id": f"husr-{int(time.time() * 1000)}",
            "usuario_id": user.id,
            "nombre": user.nombre,
            "correo": user.correo,
            "rol_etiqueta": user.rol_etiqueta,
            "accion": accion,
            "motivo": motivo,
            "realizado_por": realizado_por,
            "fecha": ahora,
        },
    )
    db.commit()
    return {"id": user.id, "activo": user.activo, "accion": accion, "fecha": ahora}


@app.delete("/usuarios/{usuario_id}")
def eliminar_usuario(
    usuario_id: str,
    motivo: str = "Baja definitiva / eliminación",
    realizadoPor: str = "Administrador Central",
    db: Session = Depends(get_db),
):
    user = db.query(models.Usuario).filter(models.Usuario.id == usuario_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    if user.es_principal:
        raise HTTPException(
            status_code=400, detail="No se puede eliminar al administrador principal."
        )

    ahora = datetime.now().strftime("%d/%m/%Y %H:%M")
    db.execute(
        text(
            """
            INSERT INTO historial_usuarios (
                id, usuario_id, nombre, correo, rol_etiqueta,
                accion, motivo, realizado_por, fecha
            ) VALUES (
                :id, :usuario_id, :nombre, :correo, :rol_etiqueta,
                'ELIMINADO', :motivo, :realizado_por, :fecha
            )
            """
        ),
        {
            "id": f"husr-{int(time.time() * 1000)}",
            "usuario_id": user.id,
            "nombre": user.nombre,
            "correo": user.correo,
            "rol_etiqueta": user.rol_etiqueta,
            "motivo": motivo.strip() or "Baja definitiva / eliminación",
            "realizado_por": realizadoPor.strip() or "Administrador Central",
            "fecha": ahora,
        },
    )

    db.delete(user)
    db.commit()
    return {"ok": True}


@app.get("/categorias-sat")
def listar_categorias_sat(db: Session = Depends(get_db)):
    cats = db.query(models.CategoriaSat).all()
    return [
        {
            "id": c.id,
            "nombre": c.nombre,
            "prefijoSku": c.prefijo_sku,
            "claveSat": c.clave_sat,
            "claveUnidadDefault": c.clave_unidad_default,
            "tasaIvaDefault": c.tasa_iva_default,
            "tasaIepsDefault": c.tasa_ieps_default,
            "ubicacionDefault": c.ubicacion_default,
            "requiereCaducidadDefault": c.requiere_caducidad_default,
        }
        for c in cats
    ]


@app.post("/categorias-sat")
def crear_categoria_sat(payload: CategoriaSatCreate, db: Session = Depends(get_db)):
    nueva = models.CategoriaSat(
        id=f"cat-{int(time.time() * 1000)}",
        nombre=payload.nombre.strip(),
        prefijo_sku=payload.prefijoSku.strip().upper(),
        clave_sat=payload.claveSat.strip(),
        clave_unidad_default=payload.claveUnidadDefault,
        tasa_iva_default=payload.tasaIvaDefault,
        tasa_ieps_default=payload.tasaIepsDefault,
        ubicacion_default=payload.ubicacionDefault,
        requiere_caducidad_default=payload.requiereCaducidadDefault,
    )
    db.add(nueva)
    db.commit()
    db.refresh(nueva)
    return {
        "id": nueva.id,
        "nombre": nueva.nombre,
        "prefijoSku": nueva.prefijo_sku,
        "claveSat": nueva.clave_sat,
        "claveUnidadDefault": nueva.clave_unidad_default,
        "tasaIvaDefault": nueva.tasa_iva_default,
        "tasaIepsDefault": nueva.tasa_ieps_default,
        "ubicacionDefault": nueva.ubicacion_default,
        "requiereCaducidadDefault": nueva.requiere_caducidad_default,
    }


@app.delete("/categorias-sat/{cat_id}")
def eliminar_categoria_sat(cat_id: str, db: Session = Depends(get_db)):
    cat = db.query(models.CategoriaSat).filter(models.CategoriaSat.id == cat_id).first()
    if cat:
        db.delete(cat)
        db.commit()
    return {"ok": True}


@app.get("/articulos")
def listar_articulos(incluir_inactivos: bool = False, db: Session = Depends(get_db)):
    arts = db.query(models.Articulo).all()
    estados_rows = db.execute(text("SELECT sku, COALESCE(activo, TRUE) FROM articulos")).fetchall()
    activos_map = {r[0]: bool(r[1]) for r in estados_rows}

    pendientes_rows = db.execute(
        text("SELECT sku FROM historial_bajas WHERE estatus = 'PENDIENTE'")
    ).fetchall()
    bajas_pendientes = {r[0] for r in pendientes_rows}

    resultado = []
    for a in arts:
        es_activo = activos_map.get(a.sku, True)
        if not incluir_inactivos and not es_activo:
            continue
        resultado.append(
            {
                "sku": a.sku,
                "descripcion": a.descripcion,
                "marca": a.marca,
                "empaque": a.empaque,
                "claveSatEsperada": a.clave_sat_esperada,
                "claveUnidadEsperada": a.clave_unidad_esperada,
                "tasaIvaEsperada": a.tasa_iva_esperada,
                "tasaIepsEsperada": a.tasa_ieps_esperada,
                "stockActual": a.stock_actual,
                "stockMinimo": a.stock_minimo,
                "ubicacionDefault": a.ubicacion_default,
                "requiereCaducidad": a.requiere_caducidad,
                "activo": es_activo,
                "bajaPendiente": a.sku in bajas_pendientes,
                "historialPrecios": obtener_historial_90_dias(db, a),
            }
        )
    return resultado


@app.get("/articulos/bajas/historico")
def listar_historico_bajas(db: Session = Depends(get_db)):
    rows = db.execute(
        text(
            """
            SELECT id, sku, descripcion, stock_al_momento, motivo,
                   solicitado_por, fecha_solicitud, estatus,
                   autorizado_por, fecha_autorizacion, comentario_resolucion
            FROM historial_bajas
            ORDER BY id DESC
            """
        )
    ).fetchall()
    return [
        {
            "id": r[0],
            "sku": r[1],
            "descripcion": r[2],
            "stockAlMomento": r[3],
            "motivo": r[4],
            "solicitadoPor": r[5],
            "fechaSolicitud": r[6],
            "estatus": r[7],
            "autorizadoPor": r[8],
            "fechaAutorizacion": r[9],
            "comentarioResolucion": r[10] or "",
        }
        for r in rows
    ]


@app.post("/articulos/{sku}/solicitar-baja")
def solicitar_baja_articulo(sku: str, payload: SolicitarBajaRequest, db: Session = Depends(get_db)):
    sku_limpio = sku.strip().upper()
    art = db.query(models.Articulo).filter(models.Articulo.sku == sku_limpio).first()
    if not art:
        raise HTTPException(status_code=404, detail="Artículo no encontrado.")

    if not payload.motivo.strip():
        raise HTTPException(status_code=400, detail="Debes escribir el motivo de la baja.")

    ya_pendiente = db.execute(
        text("SELECT id FROM historial_bajas WHERE sku = :sku AND estatus = 'PENDIENTE'"),
        {"sku": sku_limpio},
    ).fetchone()
    if ya_pendiente:
        raise HTTPException(status_code=400, detail="Este artículo ya tiene una solicitud de baja pendiente.")

    baja_id = f"baja-{int(time.time() * 1000)}"
    ahora = datetime.now().strftime("%d/%m/%Y %H:%M")

    db.execute(
        text(
            """
            INSERT INTO historial_bajas (
                id, sku, descripcion, stock_al_momento, motivo,
                solicitado_por, fecha_solicitud, estatus
            ) VALUES (
                :id, :sku, :descripcion, :stock, :motivo,
                :solicitado_por, :fecha_solicitud, 'PENDIENTE'
            )
            """
        ),
        {
            "id": baja_id,
            "sku": art.sku,
            "descripcion": art.descripcion,
            "stock": float(art.stock_actual or 0.0),
            "motivo": payload.motivo.strip(),
            "solicitado_por": payload.solicitadoPor.strip(),
            "fecha_solicitud": ahora,
        },
    )
    db.commit()
    return {"id": baja_id, "sku": art.sku, "estatus": "PENDIENTE", "fechaSolicitud": ahora}


@app.patch("/articulos/bajas/{baja_id}/autorizar")
def autorizar_baja_articulo(baja_id: str, payload: ResolverBajaRequest, db: Session = Depends(get_db)):
    row = db.execute(
        text("SELECT id, sku, estatus FROM historial_bajas WHERE id = :id"),
        {"id": baja_id},
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Solicitud de baja no encontrada.")
    if row[2] != "PENDIENTE":
        raise HTTPException(status_code=400, detail="Esta solicitud ya fue resuelta.")

    ahora = datetime.now().strftime("%d/%m/%Y %H:%M")
    db.execute(
        text(
            """
            UPDATE historial_bajas
            SET estatus = 'APROBADA',
                autorizado_por = :autorizado_por,
                fecha_autorizacion = :fecha_autorizacion,
                comentario_resolucion = :comentario
            WHERE id = :id
            """
        ),
        {
            "id": baja_id,
            "autorizado_por": payload.autorizadoPor.strip(),
            "fecha_autorizacion": ahora,
            "comentario": (payload.comentario or "").strip(),
        },
    )
    db.execute(
        text("UPDATE articulos SET activo = FALSE WHERE sku = :sku"),
        {"sku": row[1]},
    )
    db.commit()
    return {"id": baja_id, "sku": row[1], "estatus": "APROBADA", "fechaAutorizacion": ahora}


@app.patch("/articulos/bajas/{baja_id}/rechazar")
def rechazar_baja_articulo(baja_id: str, payload: ResolverBajaRequest, db: Session = Depends(get_db)):
    row = db.execute(
        text("SELECT id, sku, estatus FROM historial_bajas WHERE id = :id"),
        {"id": baja_id},
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Solicitud de baja no encontrada.")
    if row[2] != "PENDIENTE":
        raise HTTPException(status_code=400, detail="Esta solicitud ya fue resuelta.")

    ahora = datetime.now().strftime("%d/%m/%Y %H:%M")
    db.execute(
        text(
            """
            UPDATE historial_bajas
            SET estatus = 'RECHAZADA',
                autorizado_por = :autorizado_por,
                fecha_autorizacion = :fecha_autorizacion,
                comentario_resolucion = :comentario
            WHERE id = :id
            """
        ),
        {
            "id": baja_id,
            "autorizado_por": payload.autorizadoPor.strip(),
            "fecha_autorizacion": ahora,
            "comentario": (payload.comentario or "").strip(),
        },
    )
    db.commit()
    return {"id": baja_id, "sku": row[1], "estatus": "RECHAZADA", "fechaAutorizacion": ahora}


@app.patch("/articulos/{sku}/reactivar")
def reactivar_articulo(sku: str, payload: ReactivarArticuloRequest, db: Session = Depends(get_db)):
    sku_limpio = sku.strip().upper()
    art = db.query(models.Articulo).filter(models.Articulo.sku == sku_limpio).first()
    if not art:
        raise HTTPException(status_code=404, detail="Artículo no encontrado.")

    ahora = datetime.now().strftime("%d/%m/%Y %H:%M")
    db.execute(
        text("UPDATE articulos SET activo = TRUE WHERE sku = :sku"),
        {"sku": sku_limpio},
    )
    db.execute(
        text(
            """
            INSERT INTO historial_bajas (
                id, sku, descripcion, stock_al_momento, motivo,
                solicitado_por, fecha_solicitud, estatus,
                autorizado_por, fecha_autorizacion, comentario_resolucion
            ) VALUES (
                :id, :sku, :descripcion, :stock, :motivo,
                :usuario, :fecha, 'REACTIVADO',
                :usuario, :fecha, 'Artículo vuelto a habilitar en catálogo activo.'
            )
            """
        ),
        {
            "id": f"reac-{int(time.time() * 1000)}",
            "sku": art.sku,
            "descripcion": art.descripcion,
            "stock": float(art.stock_actual or 0.0),
            "motivo": (payload.motivo or "Reactivación autorizada").strip(),
            "usuario": payload.reactivadoPor.strip(),
            "fecha": ahora,
        },
    )
    db.commit()
    return {"ok": True, "sku": sku_limpio, "activo": True}


@app.post("/articulos")
def crear_articulo(payload: ArticuloCreate, db: Session = Depends(get_db)):
    sku_limpio = payload.sku.strip().upper()
    if db.query(models.Articulo).filter(models.Articulo.sku == sku_limpio).first():
        raise HTTPException(status_code=400, detail=f"Ya existe un artículo con el SKU {sku_limpio}.")

    nuevo = models.Articulo(
        sku=sku_limpio,
        descripcion=payload.descripcion.strip(),
        marca=payload.marca.strip(),
        empaque=payload.empaque.strip(),
        clave_sat_esperada=payload.claveSatEsperada,
        clave_unidad_esperada=payload.claveUnidadEsperada,
        tasa_iva_esperada=payload.tasaIvaEsperada,
        tasa_ieps_esperada=payload.tasaIepsEsperada,
        stock_actual=payload.stockActual,
        stock_minimo=payload.stockMinimo,
        ubicacion_default=payload.ubicacionDefault,
        requiere_caducidad=payload.requiereCaducidad,
        ultimo_precio=payload.ultimoPrecio,
    )
    db.add(nuevo)
    if payload.ultimoPrecio > 0:
        db.add(
            models.HistorialPrecio(
                sku=sku_limpio,
                precio_unitario=payload.ultimoPrecio,
                fecha_compra=datetime.utcnow(),
                folio_referencia="ALTA_INICIAL",
            )
        )
    db.commit()
    db.execute(text("UPDATE articulos SET activo = TRUE WHERE sku = :sku"), {"sku": sku_limpio})
    db.commit()
    return {"sku": nuevo.sku, "descripcion": nuevo.descripcion}


@app.post("/articulos/importar-lote")
def importar_articulos_lote(payload: ArticuloLoteRequest, db: Session = Depends(get_db)):
    insertados = 0
    actualizados = 0

    for item in payload.articulos:
        sku_limpio = item.sku.strip().upper()
        if not sku_limpio or not item.descripcion.strip():
            continue

        existente = db.query(models.Articulo).filter(models.Articulo.sku == sku_limpio).first()
        if existente:
            existente.descripcion = item.descripcion.strip()
            existente.marca = item.marca.strip()
            existente.empaque = item.empaque.strip()
            existente.clave_sat_esperada = item.claveSatEsperada
            existente.clave_unidad_esperada = item.claveUnidadEsperada
            existente.tasa_iva_esperada = item.tasaIvaEsperada
            existente.tasa_ieps_esperada = item.tasaIepsEsperada
            existente.stock_actual = item.stockActual
            existente.stock_minimo = item.stockMinimo
            existente.ubicacion_default = item.ubicacionDefault
            existente.requiere_caducidad = item.requiereCaducidad
            if item.ultimoPrecio > 0:
                existente.ultimo_precio = item.ultimoPrecio
            actualizados += 1
        else:
            nuevo = models.Articulo(
                sku=sku_limpio,
                descripcion=item.descripcion.strip(),
                marca=item.marca.strip(),
                empaque=item.empaque.strip(),
                clave_sat_esperada=item.claveSatEsperada,
                clave_unidad_esperada=item.claveUnidadEsperada,
                tasa_iva_esperada=item.tasaIvaEsperada,
                tasa_ieps_esperada=item.tasaIepsEsperada,
                stock_actual=item.stockActual,
                stock_minimo=item.stockMinimo,
                ubicacion_default=item.ubicacionDefault,
                requiere_caducidad=item.requiereCaducidad,
                ultimo_precio=item.ultimoPrecio,
            )
            db.add(nuevo)
            if item.ultimoPrecio > 0:
                db.add(
                    models.HistorialPrecio(
                        sku=sku_limpio,
                        precio_unitario=item.ultimoPrecio,
                        fecha_compra=datetime.utcnow(),
                        folio_referencia="IMPORTACION_EXCEL",
                    )
                )
            insertados += 1

    db.commit()
    return {
        "insertados": insertados,
        "actualizados": actualizados,
        "totalProcesados": insertados + actualizados,
    }


@app.post("/articulos/fusionar")
def fusionar_articulos(payload: FusionarArticuloRequest, db: Session = Depends(get_db)):
    sku_orig = payload.skuOrigen.strip().upper()
    sku_dest = payload.skuDestino.strip().upper()

    if not sku_orig or not sku_dest or sku_orig == sku_dest:
        raise HTTPException(status_code=400, detail="Selecciona dos SKUs distintos para fusionar.")

    art_orig = db.query(models.Articulo).filter(models.Articulo.sku == sku_orig).first()
    art_dest = db.query(models.Articulo).filter(models.Articulo.sku == sku_dest).first()

    if not art_orig or not art_dest:
        raise HTTPException(status_code=404, detail="Uno de los SKUs seleccionados ya no existe.")

    art_dest.stock_actual = (art_dest.stock_actual or 0) + (art_orig.stock_actual or 0)
    if (not art_dest.ultimo_precio or art_dest.ultimo_precio <= 0) and art_orig.ultimo_precio > 0:
        art_dest.ultimo_precio = art_orig.ultimo_precio

    inventarios_orig = (
        db.query(models.InventarioSede)
        .filter(models.InventarioSede.sku == sku_orig)
        .all()
    )
    for inv_o in inventarios_orig:
        inv_d = (
            db.query(models.InventarioSede)
            .filter(
                models.InventarioSede.sede_id == inv_o.sede_id,
                models.InventarioSede.sku == sku_dest,
            )
            .first()
        )
        if inv_d:
            inv_d.stock_actual = (inv_d.stock_actual or 0) + (inv_o.stock_actual or 0)
            db.delete(inv_o)
        else:
            inv_o.sku = sku_dest

    db.query(models.HistorialPrecio).filter(models.HistorialPrecio.sku == sku_orig).update(
        {"sku": sku_dest}, synchronize_session=False
    )
    db.query(models.RequisicionPartida).filter(models.RequisicionPartida.sku == sku_orig).update(
        {"sku": sku_dest}, synchronize_session=False
    )
    db.query(models.OrdenCompraPartida).filter(models.OrdenCompraPartida.sku == sku_orig).update(
        {"sku": sku_dest}, synchronize_session=False
    )

    db.flush()
    db.expire(art_orig)
    db.delete(art_orig)
    db.commit()

    return {
        "ok": True,
        "skuEliminado": sku_orig,
        "skuMaestro": sku_dest,
        "stockConsolidado": art_dest.stock_actual,
    }


@app.delete("/articulos/{sku}")
def eliminar_articulo(sku: str, db: Session = Depends(get_db)):
    art = db.query(models.Articulo).filter(models.Articulo.sku == sku).first()
    if art:
        db.delete(art)
        db.commit()
    return {"ok": True}


@app.post("/proveedores/parsear-csf")
async def parsear_csf_pdf(archivo: UploadFile = File(...)):
    if not archivo.filename or not archivo.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="El archivo debe ser un PDF de Constancia de Situación Fiscal.")

    contenido = await archivo.read()
    try:
        reader = PdfReader(io.BytesIO(contenido))
        texto_total = "\n".join([page.extract_text() or "" for page in reader.pages])
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo leer el PDF: {exc}")

    if not texto_total.strip():
        raise HTTPException(
            status_code=400,
            detail="El PDF no contiene texto seleccionable (puede ser un escaneo en imagen). Descárgalo directamente del portal SAT.",
        )

    return extraer_datos_csf_texto(texto_total)


@app.get("/proveedores")
def listar_proveedores(db: Session = Depends(get_db)):
    provs = db.query(models.ProveedorFiscal).all()
    return [
        {
            "id": p.id,
            "nombre": p.nombre,
            "rfc": p.rfc,
            "codigoPostalFiscal": p.codigo_postal_fiscal,
            "tipoPersona": p.tipo_persona,
            "regimenFiscal": p.regimen_fiscal,
            "tipoOperacionDefault": p.tipo_operacion_default,
            "estatusSat": p.estatus_sat,
            "opinionCumplimiento32D": p.opinion_cumplimiento_32d,
            "noListado69B": p.situacion_69b not in ("DEFINITIVO", "PRESUNTO"),
            "situacion69B": p.situacion_69b,
            "banco": p.banco,
            "clabeInterbancaria": p.clabe_interbancaria,
            "validadoPorContabilidad": p.validado_por_contabilidad,
        }
        for p in provs
    ]


@app.post("/proveedores")
def crear_proveedor(payload: ProveedorCreate, db: Session = Depends(get_db)):
    rfc_limpio = payload.rfc.strip().upper()
    if db.query(models.ProveedorFiscal).filter(models.ProveedorFiscal.rfc == rfc_limpio).first():
        raise HTTPException(status_code=400, detail=f"Ya existe un proveedor con el RFC {rfc_limpio}.")

    nuevo = models.ProveedorFiscal(
        id=f"prov-{int(time.time() * 1000)}",
        nombre=payload.nombre.strip().upper(),
        rfc=rfc_limpio,
        codigo_postal_fiscal=payload.codigoPostalFiscal.strip(),
        tipo_persona=payload.tipoPersona,
        regimen_fiscal=payload.regimenFiscal,
        tipo_operacion_default=payload.tipoOperacionDefault,
        estatus_sat=payload.estatusSat,
        opinion_cumplimiento_32d=payload.opinionCumplimiento32D,
        situacion_69b=payload.situacion69B,
        banco=payload.banco,
        clabe_interbancaria=payload.clabeInterbancaria,
        validado_por_contabilidad=payload.validadoPorContabilidad,
    )
    db.add(nuevo)
    db.commit()
    db.refresh(nuevo)
    return {"id": nuevo.id, "rfc": nuevo.rfc, "nombre": nuevo.nombre}


@app.put("/proveedores/{prov_id}")
def actualizar_proveedor(prov_id: str, payload: ProveedorCreate, db: Session = Depends(get_db)):
    prov = db.query(models.ProveedorFiscal).filter(models.ProveedorFiscal.id == prov_id).first()
    if not prov:
        raise HTTPException(status_code=404, detail="Proveedor no encontrado.")

    rfc_limpio = payload.rfc.strip().upper()
    duplicado = (
        db.query(models.ProveedorFiscal)
        .filter(models.ProveedorFiscal.rfc == rfc_limpio, models.ProveedorFiscal.id != prov_id)
        .first()
    )
    if duplicado:
        raise HTTPException(status_code=400, detail=f"Ya existe otro proveedor con el RFC {rfc_limpio}.")

    prov.nombre = payload.nombre.strip().upper()
    prov.rfc = rfc_limpio
    prov.codigo_postal_fiscal = payload.codigoPostalFiscal.strip()
    prov.tipo_persona = payload.tipoPersona
    prov.regimen_fiscal = payload.regimenFiscal
    prov.tipo_operacion_default = payload.tipoOperacionDefault
    prov.estatus_sat = payload.estatusSat
    prov.opinion_cumplimiento_32d = payload.opinionCumplimiento32D
    prov.situacion_69b = payload.situacion69B
    prov.banco = payload.banco
    prov.clabe_interbancaria = payload.clabeInterbancaria
    prov.validado_por_contabilidad = payload.validadoPorContabilidad

    db.commit()
    db.refresh(prov)
    return {"id": prov.id, "rfc": prov.rfc, "nombre": prov.nombre}


@app.delete("/proveedores/{prov_id}")
def eliminar_proveedor(prov_id: str, db: Session = Depends(get_db)):
    prov = db.query(models.ProveedorFiscal).filter(models.ProveedorFiscal.id == prov_id).first()
    if prov:
        db.delete(prov)
        db.commit()
    return {"ok": True}


@app.get("/ordenes-compra")
def listar_ordenes_compra(db: Session = Depends(get_db)):
    ordenes = db.query(models.OrdenCompra).all()
    articulos_map = {a.sku: a for a in db.query(models.Articulo).all()}
    sedes_map = {s.id: s for s in db.query(models.SedeSubalmacen).all()}

    resultado = []
    for oc in reversed(ordenes):
        partidas_out = []
        for p in oc.partidas:
            art = articulos_map.get(p.sku)
            sede = sedes_map.get(p.sede_destino_id) if p.sede_destino_id else None
            partidas_out.append(
                {
                    "sku": p.sku,
                    "descripcion": p.descripcion,
                    "marca": art.marca if art else "Genérica",
                    "empaque": art.empaque if art else "Unidad",
                    "claveSatEsperada": art.clave_sat_esperada if art else "01010101",
                    "claveUnidadEsperada": art.clave_unidad_esperada if art else "H87",
                    "tasaIvaEsperada": art.tasa_iva_esperada if art else 0.16,
                    "tasaIepsEsperada": art.tasa_ieps_esperada if art else 0.0,
                    "cantidadSolicitada": p.cantidad_solicitada,
                    "precioCotizado": p.precio_cotizado,
                    "historialPrecios": obtener_historial_90_dias(db, art) if art else [p.precio_cotizado],
                    "subalmacenDestino": (
                        {"id": sede.id, "codigo": sede.codigo, "nombre": sede.nombre}
                        if sede
                        else None
                    ),
                    "folioRequisicion": p.folio_requisicion,
                }
            )

        resultado.append(
            {
                "folio": oc.folio,
                "fechaCreacion": oc.fecha_creacion,
                "origen": oc.origen,
                "proveedorId": oc.proveedor_id,
                "proveedorNombre": oc.proveedor_nombre,
                "proveedorRfc": oc.proveedor_rfc,
                "regimenProveedor": oc.regimen_proveedor,
                "tipoOperacion": oc.tipo_operacion,
                "esCompraCredito": oc.es_compra_credito,
                "diasCredito": oc.dias_credito,
                "estatus": oc.estatus,
                "creadoPor": oc.creado_por,
                "autorizadoPor": oc.autorizado_por,
                "fechaAutorizacion": oc.fecha_autorizacion,
                "notas": oc.notas or "",
                "partidas": partidas_out,
                "subtotal": oc.subtotal,
                "iepsTotal": oc.ieps_total,
                "ivaTotal": oc.iva_total,
                "retencionIsr": oc.retencion_isr,
                "retencionIva": oc.retencion_iva,
                "total": oc.total,
                "netoAPagar": oc.neto_a_pagar if oc.neto_a_pagar else oc.total,
            }
        )
    return resultado


@app.post("/ordenes-compra")
def crear_orden_compra(payload: OrdenCompraCreate, db: Session = Depends(get_db)):
    if db.query(models.OrdenCompra).filter(models.OrdenCompra.folio == payload.folio).first():
        raise HTTPException(status_code=400, detail=f"Ya existe una Orden de Compra con folio {payload.folio}.")

    nueva_oc = models.OrdenCompra(
        folio=payload.folio,
        fecha_creacion=payload.fechaCreacion,
        origen=payload.origen,
        proveedor_id=payload.proveedorId,
        proveedor_nombre=payload.proveedorNombre,
        proveedor_rfc=payload.proveedorRfc,
        regimen_proveedor=payload.regimenProveedor,
        tipo_operacion=payload.tipoOperacion,
        es_compra_credito=payload.esCompraCredito,
        dias_credito=payload.diasCredito,
        estatus=payload.estatus,
        creado_por=payload.creadoPor,
        notas=payload.notas,
        subtotal=payload.subtotal,
        ieps_total=payload.iepsTotal,
        iva_total=payload.ivaTotal,
        retencion_isr=payload.retencionIsr,
        retencion_iva=payload.retencionIva,
        total=payload.total,
        neto_a_pagar=payload.netoAPagar,
    )
    db.add(nueva_oc)
    db.flush()

    for p in payload.partidas:
        db.add(
            models.OrdenCompraPartida(
                orden_folio=nueva_oc.folio,
                sku=p.sku,
                descripcion=p.descripcion,
                cantidad_solicitada=p.cantidadSolicitada,
                precio_cotizado=p.precioCotizado,
                sede_destino_id=p.sedeDestinoId,
                folio_requisicion=p.folioRequisicion,
            )
        )

    db.commit()
    return {"folio": nueva_oc.folio, "estatus": nueva_oc.estatus}


@app.patch("/ordenes-compra/{folio}/autorizar")
def autorizar_orden_compra(folio: str, payload: AutorizarOrdenRequest, db: Session = Depends(get_db)):
    oc = db.query(models.OrdenCompra).filter(models.OrdenCompra.folio == folio).first()
    if not oc:
        raise HTTPException(status_code=404, detail="Orden de compra no encontrada.")

    ahora = datetime.now().strftime("%d/%m/%Y %H:%M")
    oc.estatus = "AUTORIZADA"
    oc.autorizado_por = payload.autorizadoPor
    oc.fecha_autorizacion = ahora
    db.commit()
    return {"folio": oc.folio, "estatus": oc.estatus, "fechaAutorizacion": ahora}


@app.post("/recepciones/confirmar")
def confirmar_recepcion_almacen(payload: RecepcionEntradaRequest, db: Session = Depends(get_db)):
    oc = db.query(models.OrdenCompra).filter(models.OrdenCompra.folio == payload.folioOC).first()
    if oc:
        oc.estatus = "COMPLETADA"

    ahora = datetime.utcnow()
    for p in payload.partidasRecibidas:
        if p.cantidadRecibida <= 0:
            continue
        art = db.query(models.Articulo).filter(models.Articulo.sku == p.sku).first()
        if not art:
            continue

        art.stock_actual = (art.stock_actual or 0) + p.cantidadRecibida
        if p.ubicacionDestino:
            art.ubicacion_default = p.ubicacionDestino

        if p.precioFinalUnitario > 0:
            art.ultimo_precio = p.precioFinalUnitario
            db.add(
                models.HistorialPrecio(
                    sku=art.sku,
                    precio_unitario=p.precioFinalUnitario,
                    fecha_compra=ahora,
                    folio_referencia=payload.folioOC,
                    proveedor_rfc=oc.proveedor_rfc if oc else None,
                )
            )

    db.commit()
    return {"ok": True, "folioOC": payload.folioOC}