from datetime import datetime
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from database import Base


class SedeSubalmacen(Base):
    __tablename__ = "sedes_subalmacenes"

    id = Column(String(60), primary_key=True, index=True)
    codigo = Column(String(30), unique=True, nullable=False, index=True)
    nombre = Column(String(120), nullable=False)
    activa = Column(Boolean, default=True)
    creado_en = Column(DateTime, default=datetime.utcnow)


class Usuario(Base):
    __tablename__ = "usuarios"

    id = Column(String(60), primary_key=True, index=True)
    nombre = Column(String(120), nullable=False)
    correo = Column(String(120), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    rol_codigo = Column(String(40), nullable=False)
    rol_etiqueta = Column(String(80), nullable=False)
    sede_id = Column(String(60), ForeignKey("sedes_subalmacenes.id", ondelete="SET NULL"), nullable=True)
    activo = Column(Boolean, default=True)
    es_principal = Column(Boolean, default=False)
    creado_en = Column(DateTime, default=datetime.utcnow)

    sede = relationship("SedeSubalmacen")


class CategoriaSat(Base):
    __tablename__ = "categorias_sat"

    id = Column(String(60), primary_key=True)
    nombre = Column(String(150), nullable=False)
    prefijo_sku = Column(String(20), nullable=False)
    clave_sat = Column(String(20), nullable=False)
    clave_unidad_default = Column(String(10), default="H87")
    tasa_iva_default = Column(Float, default=0.16)
    tasa_ieps_default = Column(Float, default=0.0)
    ubicacion_default = Column(String(120), default="Almacén General")
    requiere_caducidad_default = Column(Boolean, default=False)


class Articulo(Base):
    __tablename__ = "articulos"

    sku = Column(String(60), primary_key=True, index=True)
    descripcion = Column(String(200), nullable=False)
    marca = Column(String(80), default="Genérica")
    empaque = Column(String(80), default="Unidad")
    clave_sat_esperada = Column(String(20), default="01010101")
    clave_unidad_esperada = Column(String(10), default="H87")
    tasa_iva_esperada = Column(Float, default=0.16)
    tasa_ieps_esperada = Column(Float, default=0.0)
    stock_actual = Column(Integer, default=0)
    stock_minimo = Column(Integer, default=10)
    ubicacion_default = Column(String(120), default="Almacén General")
    requiere_caducidad = Column(Boolean, default=False)
    ultimo_precio = Column(Float, default=0.0)

    historial_precios = relationship(
        "HistorialPrecio",
        back_populates="articulo",
        cascade="all, delete-orphan",
        order_by="desc(HistorialPrecio.fecha_compra)",
    )


class HistorialPrecio(Base):
    __tablename__ = "historial_precios"

    id = Column(Integer, primary_key=True, autoincrement=True)
    sku = Column(String(60), ForeignKey("articulos.sku", ondelete="CASCADE"), nullable=False, index=True)
    precio_unitario = Column(Float, nullable=False)
    fecha_compra = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    folio_referencia = Column(String(60), nullable=True)
    proveedor_rfc = Column(String(13), nullable=True)

    articulo = relationship("Articulo", back_populates="historial_precios")


class InventarioSede(Base):
    __tablename__ = "inventario_sedes"
    __table_args__ = (UniqueConstraint("sede_id", "sku", name="uq_sede_sku"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    sede_id = Column(String(60), ForeignKey("sedes_subalmacenes.id", ondelete="CASCADE"), nullable=False)
    sku = Column(String(60), ForeignKey("articulos.sku", ondelete="CASCADE"), nullable=False)
    stock_actual = Column(Integer, default=0)
    stock_minimo = Column(Integer, default=10)


class ProveedorFiscal(Base):
    __tablename__ = "proveedores_fiscales"

    id = Column(String(60), primary_key=True)
    nombre = Column(String(180), nullable=False)
    rfc = Column(String(13), unique=True, nullable=False, index=True)
    codigo_postal_fiscal = Column(String(10), nullable=False)
    tipo_persona = Column(String(20), default="MORAL")
    regimen_fiscal = Column(String(40), default="GENERAL_PM")
    tipo_operacion_default = Column(String(30), default="MERCANCIA")
    estatus_sat = Column(String(20), default="ACTIVO")
    opinion_cumplimiento_32d = Column(String(20), default="POSITIVA")
    situacion_69b = Column(String(30), default="LIMPIO")
    banco = Column(String(80), nullable=True)
    clabe_interbancaria = Column(String(18), nullable=True)
    validado_por_contabilidad = Column(Boolean, default=False)


class Requisicion(Base):
    __tablename__ = "requisiciones"

    id = Column(String(60), primary_key=True)
    folio = Column(String(40), unique=True, nullable=False, index=True)
    fecha_solicitud = Column(String(30), nullable=False)
    sede_id = Column(String(60), ForeignKey("sedes_subalmacenes.id", ondelete="CASCADE"), nullable=False)
    solicitante = Column(String(120), nullable=False)
    prioridad = Column(String(20), default="NORMAL")
    notas = Column(Text, nullable=True)
    creado_en = Column(DateTime, default=datetime.utcnow)

    sede = relationship("SedeSubalmacen")
    partidas = relationship("RequisicionPartida", back_populates="requisicion", cascade="all, delete-orphan")


class RequisicionPartida(Base):
    __tablename__ = "requisicion_partidas"

    id = Column(String(60), primary_key=True)
    requisicion_id = Column(String(60), ForeignKey("requisiciones.id", ondelete="CASCADE"), nullable=False)
    sku = Column(String(60), ForeignKey("articulos.sku"), nullable=False)
    cantidad_solicitada = Column(Integer, nullable=False)
    estatus = Column(String(30), default="PENDIENTE")
    folio_oc_asociada = Column(String(40), nullable=True)

    requisicion = relationship("Requisicion", back_populates="partidas")


class OrdenCompra(Base):
    __tablename__ = "ordenes_compra"

    folio = Column(String(40), primary_key=True, index=True)
    fecha_creacion = Column(String(30), nullable=False)
    origen = Column(String(40), default="COMPRA_DIRECTA")
    proveedor_id = Column(String(60), ForeignKey("proveedores_fiscales.id"), nullable=False)
    proveedor_nombre = Column(String(180), nullable=False)
    proveedor_rfc = Column(String(13), nullable=False)
    regimen_proveedor = Column(String(40), default="GENERAL_PM")
    tipo_operacion = Column(String(30), default="MERCANCIA")
    es_compra_credito = Column(Boolean, default=True)
    dias_credito = Column(Integer, default=30)
    estatus = Column(String(30), default="PENDIENTE_FIRMA")
    creado_por = Column(String(120), nullable=False)
    autorizado_por = Column(String(120), nullable=True)
    fecha_autorizacion = Column(String(40), nullable=True)
    notas = Column(Text, nullable=True)
    subtotal = Column(Float, default=0.0)
    ieps_total = Column(Float, default=0.0)
    iva_total = Column(Float, default=0.0)
    retencion_isr = Column(Float, default=0.0)
    retencion_iva = Column(Float, default=0.0)
    total = Column(Float, default=0.0)
    neto_a_pagar = Column(Float, default=0.0)

    partidas = relationship("OrdenCompraPartida", back_populates="orden", cascade="all, delete-orphan")


class OrdenCompraPartida(Base):
    __tablename__ = "orden_compra_partidas"

    id = Column(Integer, primary_key=True, autoincrement=True)
    orden_folio = Column(String(40), ForeignKey("ordenes_compra.folio", ondelete="CASCADE"), nullable=False)
    sku = Column(String(60), nullable=False)
    descripcion = Column(String(200), nullable=False)
    cantidad_solicitada = Column(Integer, nullable=False)
    precio_cotizado = Column(Float, nullable=False)
    sede_destino_id = Column(String(60), nullable=True)
    folio_requisicion = Column(String(40), nullable=True)

    orden = relationship("OrdenCompra", back_populates="partidas")