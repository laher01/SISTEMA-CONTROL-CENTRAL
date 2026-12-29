import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.enums import EstadoExpediente

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

JsonDict = dict[str, object]


def ahora() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {
        JsonDict: JSON().with_variant(JSONB(), "postgresql"),
        datetime: DateTime(timezone=True),
    }


class ConId:
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)


class ConTenant:
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)


class ConCreacion:
    created_at: Mapped[datetime] = mapped_column(default=ahora, server_default=func.now())


class Tenant(ConId, ConCreacion, Base):
    __tablename__ = "tenants"

    nombre: Mapped[str] = mapped_column(String(200), unique=True)
    codigo: Mapped[str | None] = mapped_column(String(40), unique=True, index=True)
    subdominio: Mapped[str | None] = mapped_column(String(63), unique=True, index=True)
    origen_alta: Mapped[str] = mapped_column(String(25), default="LEGADO", server_default="LEGADO")
    plan_demo: Mapped[str | None] = mapped_column(String(24))
    correo_contacto: Mapped[str | None] = mapped_column(String(200))
    dni_contacto: Mapped[str | None] = mapped_column(String(8))
    estado: Mapped[str] = mapped_column(String(20), default="ACTIVO", server_default="ACTIVO")


class Empresa(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "empresas"
    __table_args__ = (UniqueConstraint("tenant_id", "ruc"),)

    ruc: Mapped[str] = mapped_column(String(11))
    fecha_inscripcion: Mapped[date | None]
    razon_social: Mapped[str] = mapped_column(String(300))
    tipo_relacion: Mapped[str] = mapped_column(
        String(20), default="SIN_CLASIFICAR", server_default="SIN_CLASIFICAR", index=True
    )
    clasificacion_proveedor: Mapped[str | None] = mapped_column(String(1), index=True)
    proveedor_activo: Mapped[bool] = mapped_column(default=True, server_default="true")
    autorizada: Mapped[bool] = mapped_column(default=False, server_default="false")
    agente_retencion: Mapped[bool] = mapped_column(default=False, server_default="false")
    updated_at: Mapped[datetime] = mapped_column(
        default=ahora, onupdate=ahora, server_default=func.now()
    )
    recuperar_en_ingesta: Mapped[bool] = mapped_column(default=False, server_default="false")
    deleted_at: Mapped[datetime | None]


class Miembro(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "miembros"
    __table_args__ = (UniqueConstraint("tenant_id", "codigo"),)

    codigo: Mapped[str] = mapped_column(String(50))
    nombre: Mapped[str] = mapped_column(String(200))
    rol: Mapped[str] = mapped_column(String(20), index=True)
    porcentaje_produccion: Mapped[Decimal | None] = mapped_column(Numeric(7, 4))
    porcentaje_con_agente: Mapped[Decimal | None] = mapped_column(Numeric(7, 4))
    porcentaje_sin_agente: Mapped[Decimal | None] = mapped_column(Numeric(7, 4))
    responsable_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("miembros.id"), index=True)
    creado_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cuentas_acceso.id"), index=True
    )
    activo: Mapped[bool] = mapped_column(default=True, server_default="true")
    deleted_at: Mapped[datetime | None]

    gestores: Mapped[list["Gestor"]] = relationship(back_populates="usuario")


class FormulaPagoNexus(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "formulas_pago_nexus"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "responsable_id",
            "usuario_id",
            "version",
            name="uq_nexus_formula_version",
        ),
        Index(
            "uq_nexus_formula_aprobada_usuario",
            "tenant_id",
            "usuario_id",
            unique=True,
            postgresql_where=text("estado = 'APROBADA'"),
        ),
    )

    responsable_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    nombre: Mapped[str] = mapped_column(String(160))
    descripcion: Mapped[str] = mapped_column(String(2000))
    plantilla: Mapped[str] = mapped_column(String(60))
    estado: Mapped[str] = mapped_column(String(20), default="BORRADOR")
    creado_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cuentas_acceso.id"))
    aprobado_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cuentas_acceso.id")
    )
    aprobado_at: Mapped[datetime | None]


class CuentaAcceso(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "cuentas_acceso"
    __table_args__ = (
        UniqueConstraint("tenant_id", "login"),
        UniqueConstraint("tenant_id", "email"),
    )

    login: Mapped[str] = mapped_column(String(100))
    email: Mapped[str | None] = mapped_column(String(320), index=True)
    email_verificado: Mapped[bool] = mapped_column(default=False, server_default="false")
    preferencias_visuales: Mapped[JsonDict | None]
    password_hash: Mapped[str] = mapped_column(String(500))
    miembro_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("miembros.id"), index=True)
    gestor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("gestores.id"), index=True)
    activo: Mapped[bool] = mapped_column(default=True, server_default="true")
    cambio_clave_obligatorio: Mapped[bool] = mapped_column(default=True, server_default="true")
    intentos_fallidos: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    bloqueado_hasta: Mapped[datetime | None]
    ultimo_acceso: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]


class ChatMensaje(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "chat_mensajes"

    remitente_cuenta_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cuentas_acceso.id"), index=True
    )
    destinatario_cuenta_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cuentas_acceso.id"), index=True
    )
    texto: Mapped[str] = mapped_column(String(2000), default="", server_default="")
    archivo_nombre: Mapped[str | None] = mapped_column(String(255))
    archivo_mime: Mapped[str | None] = mapped_column(String(100))
    archivo_sha256: Mapped[str | None] = mapped_column(String(64))
    archivo_ruta: Mapped[str | None] = mapped_column(String(500))
    archivo_tamano: Mapped[int | None] = mapped_column(BigInteger)


class SesionAcceso(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "sesiones_acceso"

    cuenta_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cuentas_acceso.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    rol_activo: Mapped[str] = mapped_column(String(20), index=True)
    expira_at: Mapped[datetime]
    ultima_actividad: Mapped[datetime] = mapped_column(default=ahora, server_default=func.now())
    revocada_at: Mapped[datetime | None]


class Gestor(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "gestores"
    __table_args__ = (UniqueConstraint("tenant_id", "codigo"),)

    codigo: Mapped[str] = mapped_column(String(50))
    nombre: Mapped[str] = mapped_column(String(200))
    usuario_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("miembros.id"), index=True)
    porcentaje_comision: Mapped[Decimal | None] = mapped_column(Numeric(7, 4))
    creado_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cuentas_acceso.id"), index=True
    )
    deleted_at: Mapped[datetime | None]

    usuario: Mapped[Miembro | None] = relationship(back_populates="gestores")


class Expediente(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "expedientes"
    __table_args__ = (
        Index(
            "uq_expedientes_identidad_activa",
            "tenant_id",
            "receptor_id",
            "tipo_comprobante",
            "serie",
            "correlativo",
            "emisor_id",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
            sqlite_where=text("deleted_at IS NULL"),
        ),
        Index(
            "uq_expedientes_rhe_identidad_activa",
            "tenant_id",
            "emisor_id",
            "tipo_comprobante",
            "serie",
            "correlativo",
            unique=True,
            postgresql_where=text("tipo_comprobante = 'RHE' AND deleted_at IS NULL"),
            sqlite_where=text("tipo_comprobante = 'RHE' AND deleted_at IS NULL"),
        ),
    )

    pedido_gerencia_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("pedidos_gerencia.id"), index=True
    )
    gerente_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("miembros.id"), index=True)
    receptor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("empresas.id"), index=True)
    emisor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("empresas.id"), index=True)
    tipo_comprobante: Mapped[str] = mapped_column(String(4))
    serie: Mapped[str] = mapped_column(String(4))
    correlativo: Mapped[str] = mapped_column(String(32))
    correlativo_original: Mapped[str | None] = mapped_column(String(32), nullable=True)
    fecha_emision: Mapped[date] = mapped_column(Date)
    moneda: Mapped[str] = mapped_column(String(3))
    importe_total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    cpe_estado: Mapped[str | None] = mapped_column(String(12))
    cpe_identidad: Mapped[str | None] = mapped_column(String(128))
    requiere_guia: Mapped[bool] = mapped_column(default=True, server_default="true")
    guia_no_aplica_confirmada: Mapped[bool] = mapped_column(default=False, server_default="false")
    gestor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("gestores.id"), index=True)
    usuario_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("miembros.id"), index=True)
    creado_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cuentas_acceso.id"), index=True
    )
    estado: Mapped[str] = mapped_column(String(10), default=EstadoExpediente.NARANJA, index=True)
    pendiente_aprobacion: Mapped[bool] = mapped_column(default=False, server_default="false")
    updated_at: Mapped[datetime] = mapped_column(
        default=ahora, onupdate=ahora, server_default=func.now()
    )
    deleted_at: Mapped[datetime | None]

    receptor: Mapped[Empresa] = relationship(foreign_keys=[receptor_id])
    emisor: Mapped[Empresa] = relationship(foreign_keys=[emisor_id])
    documentos: Mapped[list["Documento"]] = relationship(back_populates="expediente")
    alertas: Mapped[list["Alerta"]] = relationship(back_populates="expediente")


class Documento(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "documentos"
    __table_args__ = (
        Index(
            "uq_documentos_sha_activo",
            "tenant_id",
            "sha256",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
            sqlite_where=text("deleted_at IS NULL"),
        ),
        Index(
            "uq_documentos_huella_activa",
            "tenant_id",
            "huella_comercial",
            unique=True,
            postgresql_where=text("deleted_at IS NULL AND huella_comercial IS NOT NULL"),
            sqlite_where=text("deleted_at IS NULL AND huella_comercial IS NOT NULL"),
        ),
    )

    expediente_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("expedientes.id"), index=True
    )
    tipo_documento: Mapped[str | None] = mapped_column(String(6))
    estado: Mapped[str] = mapped_column(String(30), index=True)
    sha256: Mapped[str] = mapped_column(String(64))
    huella_comercial: Mapped[str | None] = mapped_column(String(64))
    nombre_original: Mapped[str] = mapped_column(String(500))
    mime_type: Mapped[str] = mapped_column(String(100))
    tamano_bytes: Mapped[int] = mapped_column(BigInteger)
    ruta_storage: Mapped[str] = mapped_column(String(500))
    datos_extraidos: Mapped[JsonDict | None]
    formato_origen: Mapped[str | None] = mapped_column(String(30), index=True)
    gestor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("gestores.id"), index=True)
    usuario_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("miembros.id"), index=True)
    creado_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cuentas_acceso.id"), index=True
    )
    deleted_at: Mapped[datetime | None]

    expediente: Mapped[Expediente | None] = relationship(back_populates="documentos")

    @property
    def fecha_emision(self) -> date | None:
        return self.expediente.fecha_emision if self.expediente is not None else None

    @property
    def serie(self) -> str | None:
        return self.expediente.serie if self.expediente is not None else None

    @property
    def correlativo(self) -> str | None:
        return self.expediente.correlativo if self.expediente is not None else None

    @property
    def moneda(self) -> str | None:
        return self.expediente.moneda if self.expediente is not None else None

    @property
    def importe_total(self) -> Decimal | None:
        return self.expediente.importe_total if self.expediente is not None else None

    @property
    def cpe_estado(self) -> str | None:
        if self.tipo_documento != "FACT" or self.expediente is None:
            return None
        return self.expediente.cpe_estado

    @property
    def emisor(self) -> Empresa | None:
        return self.expediente.emisor if self.expediente is not None else None

    @property
    def receptor(self) -> Empresa | None:
        return self.expediente.receptor if self.expediente is not None else None


class RelacionDocumento(ConId, ConTenant, ConCreacion, Base):
    """N:M entre documentos del mismo tenant, con evidencia de la asociación."""

    __tablename__ = "relaciones_documentos"
    __table_args__ = (UniqueConstraint("tenant_id", "origen_id", "destino_id", "tipo"),)

    origen_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documentos.id"), index=True)
    destino_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documentos.id"), index=True)
    tipo: Mapped[str] = mapped_column(String(40))
    evidencia: Mapped[str] = mapped_column(String(500))
    confirmado_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cuentas_acceso.id")
    )


class PagoDocumental(ConId, ConTenant, ConCreacion, Base):
    """Un movimiento bancario sustentado por un voucher documental."""

    __tablename__ = "pagos_documentales"
    __table_args__ = (
        UniqueConstraint("tenant_id", "documento_id", name="uq_pago_documental_documento"),
        UniqueConstraint("tenant_id", "huella_operacion", name="uq_pago_documental_operacion"),
        Index("ix_pagos_documentales_tenant_estado", "tenant_id", "estado"),
    )

    documento_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documentos.id"), index=True)
    huella_operacion: Mapped[str | None] = mapped_column(String(64))
    banco: Mapped[str | None] = mapped_column(String(80))
    tipo_operacion: Mapped[str] = mapped_column(String(30), default="OTRO")
    fecha_hora: Mapped[datetime | None]
    numero_operacion: Mapped[str | None] = mapped_column(String(40))
    beneficiario: Mapped[str | None] = mapped_column(String(300))
    cuenta_beneficiario: Mapped[str | None] = mapped_column(String(80))
    agencia: Mapped[str | None] = mapped_column(String(80))
    moneda: Mapped[str | None] = mapped_column(String(3))
    importe: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    remitente: Mapped[str | None] = mapped_column(String(300))
    cuenta_remitente: Mapped[str | None] = mapped_column(String(80))
    estado: Mapped[str] = mapped_column(String(30), default="PENDIENTE_REVISION", index=True)
    conciliado: Mapped[bool] = mapped_column(default=False, server_default="false")


class AsignacionPagoDocumental(ConId, ConTenant, ConCreacion, Base):
    """Distribuye un pago bancario entre expedientes fiscales sin fusionarlos."""

    __tablename__ = "asignaciones_pagos_documentales"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "pago_id", "expediente_id", name="uq_asignacion_pago_expediente"
        ),
    )

    pago_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pagos_documentales.id"), index=True)
    expediente_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("expedientes.id"), index=True)
    importe_asignado: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    evidencia: Mapped[str] = mapped_column(String(500))
    confianza: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    referencia_confirmada: Mapped[bool] = mapped_column(default=False, server_default="false")


class ReferenciaGRE(ConId, ConTenant, ConCreacion, Base):
    """Expediente provisional identificado por GRE, pendiente de factura.

    No almacena importes ni fechas de facturas no recibidas.
    """

    __tablename__ = "referencias_gre"
    __table_args__ = (
        UniqueConstraint("tenant_id", "documento_id"),
        Index(
            "ix_referencias_gre_busqueda_factura",
            "tenant_id",
            "serie",
            "correlativo",
            "emisor_ruc",
            "receptor_ruc",
        ),
    )

    documento_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documentos.id"), index=True)
    serie: Mapped[str] = mapped_column(String(4))
    correlativo: Mapped[str] = mapped_column(String(32))
    emisor_ruc: Mapped[str] = mapped_column(String(11))
    receptor_ruc: Mapped[str] = mapped_column(String(11))
    usuario_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("miembros.id"))
    gestor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("gestores.id"))
    expediente_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("expedientes.id"), index=True
    )
    resuelta_at: Mapped[datetime | None]


class Alerta(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "alertas"
    __table_args__ = (UniqueConstraint("expediente_id", "tipo"),)

    expediente_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("expedientes.id"), index=True)
    tipo: Mapped[str] = mapped_column(String(40))
    mensaje: Mapped[str] = mapped_column(String(500))
    resuelta: Mapped[bool] = mapped_column(default=False, server_default="false", index=True)
    resuelta_at: Mapped[datetime | None]

    expediente: Mapped[Expediente] = relationship(back_populates="alertas")


class PerfilExtraccion(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "perfiles_extraccion"
    __table_args__ = (UniqueConstraint("tenant_id", "ruc", "tipo_parte", "formato"),)

    ruc: Mapped[str] = mapped_column(String(11), index=True)
    tipo_parte: Mapped[str] = mapped_column(String(10))
    formato: Mapped[str] = mapped_column(String(30), index=True)
    razon_social: Mapped[str] = mapped_column(String(300))
    confianza: Mapped[Decimal] = mapped_column(Numeric(5, 4), default=Decimal("0.95"))
    usos: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    activo: Mapped[bool] = mapped_column(default=True, server_default="true")
    updated_at: Mapped[datetime] = mapped_column(
        default=ahora, onupdate=ahora, server_default=func.now()
    )


class ConversacionNexus(ConId, ConTenant, ConCreacion, Base):
    """Memoria acotada, sin copias de datos transaccionales ni credenciales."""

    __tablename__ = "conversaciones_nexus"
    __table_args__ = (Index("ix_nexus_conversacion_actor", "tenant_id", "cuenta_id", "alcance"),)

    cuenta_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cuentas_acceso.id", ondelete="CASCADE")
    )
    alcance: Mapped[str] = mapped_column(String(180))
    expira_at: Mapped[datetime] = mapped_column(index=True)
    estado: Mapped[JsonDict]


class PerfilDocumentalNexus(ConId, ConTenant, ConCreacion, Base):
    """Regla estructural por tenant: jamás contiene valores fiscales aprendidos."""

    __tablename__ = "perfiles_documentales_nexus"
    __table_args__ = (
        UniqueConstraint("tenant_id", "huella", "campo"),
        UniqueConstraint("tenant_id", "id"),
    )

    huella: Mapped[str] = mapped_column(String(64))
    tipo_documento: Mapped[str] = mapped_column(String(6))
    campo: Mapped[str] = mapped_column(String(40))
    regla: Mapped[str] = mapped_column(String(80))
    estado: Mapped[str] = mapped_column(String(20))


class MuestraPerfilNexus(ConId, ConTenant, ConCreacion, Base):
    """Trazabilidad sin importar texto ni valores; una evidencia por identidad."""

    __tablename__ = "muestras_perfil_nexus"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "perfil_id"],
            ["perfiles_documentales_nexus.tenant_id", "perfiles_documentales_nexus.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("tenant_id", "perfil_id", "hash_identidad"),
        UniqueConstraint("tenant_id", "perfil_id", "sha256"),
        UniqueConstraint("tenant_id", "perfil_id", "documento_id"),
    )

    perfil_id: Mapped[uuid.UUID] = mapped_column(index=True)
    # Sin FK a documentos: MISD conserva su política de retirada; el servicio
    # excluye muestras retiradas o inexistentes al reutilizar un perfil.
    documento_id: Mapped[uuid.UUID] = mapped_column()
    sha256: Mapped[str] = mapped_column(String(64))
    hash_identidad: Mapped[str] = mapped_column(String(64))


class CorreccionIA(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "correcciones_ia"

    documento_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documentos.id"), index=True)
    actor_codigo: Mapped[str] = mapped_column(String(100))
    actor_rol: Mapped[str] = mapped_column(String(20))
    formato: Mapped[str | None] = mapped_column(String(30), index=True)
    resultado_original: Mapped[JsonDict | None]
    resultado_corregido: Mapped[JsonDict]
    motivo: Mapped[str | None] = mapped_column(String(500))


class AsignacionEmpresaGestor(ConId, ConTenant, ConCreacion, Base):
    """Titularidad operativa formal, única por empresa dentro de cada tenant."""

    __tablename__ = "asignaciones_empresas_gestores"
    __table_args__ = (
        UniqueConstraint("tenant_id", "empresa_id", name="uq_asignacion_empresa_tenant"),
    )

    empresa_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("empresas.id"), index=True)
    gestor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gestores.id"), index=True)
    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"))
    responsable_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"))
    creado_por_cuenta_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cuentas_acceso.id"))
    activo: Mapped[bool] = mapped_column(default=True, server_default="true")
    updated_at: Mapped[datetime] = mapped_column(
        default=ahora, onupdate=ahora, server_default=func.now()
    )


class SolicitudCargaEmisor(ConId, ConTenant, ConCreacion, Base):
    """Autorización puntual previa a incorporación fiscal y contable."""

    __tablename__ = "solicitudes_carga_emisor"
    __tablename__ = "solicitudes_carga_emisor"
    __table_args__ = (Index("ix_solicitudes_emisor_pendientes", "tenant_id", "estado"),)

    ruc_emisor: Mapped[str] = mapped_column(String(11), index=True)
    empresa_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("empresas.id"))
    solicitante_cuenta_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cuentas_acceso.id"))
    usuario_solicitante_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("miembros.id"))
    gestor_solicitante_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("gestores.id"))
    gestor_propietario_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("gestores.id"))
    responsable_propietario_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("miembros.id"))
    sha256_archivo: Mapped[str] = mapped_column(String(64))
    ruta_temporal: Mapped[str | None] = mapped_column(String(500))
    estado: Mapped[str] = mapped_column(String(20), default="PENDIENTE", server_default="PENDIENTE")
    decidido_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cuentas_acceso.id")
    )
    decidido_at: Mapped[datetime | None]
    observacion: Mapped[str | None] = mapped_column(String(500))


class AlertaManual(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "alertas_manuales"

    expediente_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("expedientes.id"), index=True
    )
    creado_por_codigo: Mapped[str] = mapped_column(String(100))
    creado_por_rol: Mapped[str] = mapped_column(String(20))
    destinatario_usuario_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("miembros.id"), index=True
    )
    destinatario_gestor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("gestores.id"), index=True
    )
    para_administracion: Mapped[bool] = mapped_column(default=True, server_default="true")
    asunto: Mapped[str] = mapped_column(String(200))
    mensaje: Mapped[str] = mapped_column(String(1000))
    resuelta: Mapped[bool] = mapped_column(default=False, server_default="false", index=True)
    resuelta_at: Mapped[datetime | None]


class ConfiguracionConsultasEmpresa(Base):
    __tablename__ = "configuracion_consultas_empresa"

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    token_cifrado: Mapped[str | None] = mapped_column(Text)
    endpoints: Mapped[dict[str, str]] = mapped_column(JSON)


class ConfiguracionAcceso(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "configuracion_acceso"
    __table_args__ = (UniqueConstraint("tenant_id"),)

    registro_publico: Mapped[bool] = mapped_column(default=False, server_default="false")
    requiere_aprobacion: Mapped[bool] = mapped_column(default=True, server_default="true")
    solo_correos_autorizados: Mapped[bool] = mapped_column(default=True, server_default="true")
    requiere_email_verificado: Mapped[bool] = mapped_column(default=False, server_default="false")
    proveedor_email_configurado: Mapped[bool] = mapped_column(default=False, server_default="false")
    acceso_cloudflare_activo: Mapped[bool] = mapped_column(default=True, server_default="true")
    duracion_sesion_horas: Mapped[int] = mapped_column(Integer, default=12, server_default="12")
    intentos_fallidos_max: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    bloqueo_minutos: Mapped[int] = mapped_column(Integer, default=15, server_default="15")
    clave_min_longitud: Mapped[int] = mapped_column(Integer, default=10, server_default="10")
    clave_requiere_letra: Mapped[bool] = mapped_column(default=True, server_default="true")
    clave_requiere_numero: Mapped[bool] = mapped_column(default=True, server_default="true")
    updated_at: Mapped[datetime] = mapped_column(
        default=ahora, onupdate=ahora, server_default=func.now()
    )


class CorreoAutorizado(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "correos_autorizados"
    __table_args__ = (UniqueConstraint("tenant_id", "email"),)

    email: Mapped[str] = mapped_column(String(320), index=True)
    rol_sugerido: Mapped[str | None] = mapped_column(String(20))
    activo: Mapped[bool] = mapped_column(default=True, server_default="true")


class SolicitudAcceso(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "solicitudes_acceso"
    __table_args__ = (UniqueConstraint("tenant_id", "email"),)

    email: Mapped[str] = mapped_column(String(320), index=True)
    nombre: Mapped[str] = mapped_column(String(200))
    codigo_solicitado: Mapped[str] = mapped_column(String(50))
    estado: Mapped[str] = mapped_column(String(30), default="PENDIENTE", index=True)
    rol_asignado: Mapped[str | None] = mapped_column(String(20))
    resuelta_at: Mapped[datetime | None]


class PermisoConfigurado(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "permisos_configurados"
    __table_args__ = (UniqueConstraint("tenant_id", "rol", "permiso"),)

    rol: Mapped[str] = mapped_column(String(20), index=True)
    permiso: Mapped[str] = mapped_column(String(80), index=True)
    habilitado: Mapped[bool] = mapped_column(default=False, server_default="false")


class PlanLiquidacion(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "planes_liquidacion"

    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    creado_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cuentas_acceso.id"), index=True
    )
    nombre: Mapped[str] = mapped_column(String(120))
    porcentaje: Mapped[Decimal] = mapped_column(Numeric(7, 4))
    vigencia_desde: Mapped[date] = mapped_column(Date)
    vigencia_hasta: Mapped[date | None] = mapped_column(Date)
    activo: Mapped[bool] = mapped_column(default=True, server_default="true")


class CuentaPagoERP(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "cuentas_pago_erp"

    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    creado_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cuentas_acceso.id"), index=True
    )
    titular: Mapped[str] = mapped_column(String(200))
    banco: Mapped[str] = mapped_column(String(120))
    tipo_cuenta: Mapped[str] = mapped_column(String(50))
    moneda: Mapped[str] = mapped_column(String(3))
    numero_cuenta: Mapped[str | None] = mapped_column(String(80))
    cci: Mapped[str | None] = mapped_column(String(40))
    porcentaje_distribucion: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=Decimal("100"))
    activa: Mapped[bool] = mapped_column(default=False, server_default="false")


class AdelantoERP(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "adelantos_erp"

    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    creado_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cuentas_acceso.id"), index=True
    )
    fecha: Mapped[date] = mapped_column(Date)
    moneda: Mapped[str] = mapped_column(String(3))
    monto: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    descripcion: Mapped[str | None] = mapped_column(String(500))
    aplicado: Mapped[bool] = mapped_column(default=False, server_default="false")


class SaldoCompraERP(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "saldos_compras_erp"

    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    periodo_mes: Mapped[date] = mapped_column(Date, index=True)
    moneda: Mapped[str] = mapped_column(String(3))
    monto: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    detalle: Mapped[str] = mapped_column(String(500))
    pago_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pagos_erp.id"), index=True)
    creado_por_cuenta_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cuentas_acceso.id"))


class AplicacionAdelantoERP(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "aplicaciones_adelantos_erp"
    __table_args__ = (UniqueConstraint("tenant_id", "adelanto_id"),)

    adelanto_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("adelantos_erp.id"), index=True)
    pago_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pagos_erp.id"), index=True)
    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    monto: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    creado_por_cuenta_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cuentas_acceso.id"))


class AbonoClienteERP(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "abonos_cliente_erp"

    cliente_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("empresas.id"), index=True)
    creado_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cuentas_acceso.id"), index=True
    )
    fecha: Mapped[date] = mapped_column(Date, index=True)
    moneda: Mapped[str] = mapped_column(String(3), index=True)
    monto: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    descripcion: Mapped[str | None] = mapped_column(String(500))
    referencia: Mapped[str | None] = mapped_column(String(120))


class GerenteEmpresa(ConId, ConTenant, ConCreacion, Base):
    """Cartera de empresas por Gerente; el RUC existe una sola vez por tenant."""

    __tablename__ = "gerentes_empresas"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "gerente_id",
            "empresa_id",
            name="uq_gerentes_empresas_tenant_gerente_empresa",
        ),
    )

    gerente_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    empresa_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("empresas.id"), index=True)
    alias_comercial: Mapped[str | None] = mapped_column(String(200))
    rol_comercial: Mapped[str | None] = mapped_column(String(20))
    activo: Mapped[bool] = mapped_column(default=True, server_default="true")


class GerenteResponsable(ConId, ConTenant, ConCreacion, Base):
    """Vínculo operativo entre Gerencia y Responsable sin duplicar equipos."""

    __tablename__ = "gerentes_responsables"
    __table_args__ = (UniqueConstraint("tenant_id", "gerente_id", "responsable_id"),)

    gerente_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    responsable_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    activo: Mapped[bool] = mapped_column(default=True, server_default="true")


class PedidoGerencia(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "pedidos_gerencia"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "gerente_id",
            "cliente_id",
            "periodo_mes",
            "moneda",
            name="uq_pedidos_gerente_cliente_mes_moneda",
        ),
    )

    gerente_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("miembros.id"), index=True)
    cliente_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("empresas.id"), index=True)
    responsable_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("miembros.id"), index=True)
    creado_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cuentas_acceso.id"), index=True
    )
    periodo_mes: Mapped[date] = mapped_column(Date, index=True)
    moneda: Mapped[str] = mapped_column(String(3), index=True)
    monto_solicitado: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    modalidad: Mapped[str] = mapped_column(String(30), default="POR_PEDIDO", index=True)
    modo_distribucion: Mapped[str] = mapped_column(String(30), default="MANUAL", index=True)
    estado: Mapped[str] = mapped_column(String(20), default="ACTIVO", index=True)
    observacion: Mapped[str | None] = mapped_column(String(500))


class AsignacionPedidoGerencia(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "asignaciones_pedido_gerencia"

    pedido_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pedidos_gerencia.id"), index=True)
    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    gestor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("gestores.id"), index=True)
    proveedor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("empresas.id"), index=True)
    monto_asignado: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    creado_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cuentas_acceso.id"), index=True
    )


class ComisionResponsableRegla(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "comisiones_responsable_reglas"
    __table_args__ = (UniqueConstraint("tenant_id", "responsable_id", "cliente_id"),)

    responsable_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    cliente_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("empresas.id"), index=True)
    porcentaje: Mapped[Decimal] = mapped_column(Numeric(7, 4))
    creado_por_cuenta_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cuentas_acceso.id"))
    actualizado_por_cuenta_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cuentas_acceso.id"))
    updated_at: Mapped[datetime] = mapped_column(default=ahora, onupdate=ahora)


class PagoResponsableERP(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "pagos_responsables_erp"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "gerente_id",
            "responsable_id",
            "periodo_desde",
            "periodo_hasta",
            "moneda",
            name="uq_pagos_resp_gerente_periodo_moneda",
        ),
    )

    gerente_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("miembros.id"), index=True)
    responsable_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    periodo_desde: Mapped[date] = mapped_column(Date)
    periodo_hasta: Mapped[date] = mapped_column(Date)
    moneda: Mapped[str] = mapped_column(String(3))
    produccion_total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    comision_total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    detalle: Mapped[JsonDict] = mapped_column(default=dict)
    estado: Mapped[str] = mapped_column(String(20), default="PROGRAMADO", index=True)
    fecha_pago: Mapped[date | None] = mapped_column(Date)
    observacion: Mapped[str | None] = mapped_column(String(500))
    creado_por_cuenta_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cuentas_acceso.id"))
    pagado_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cuentas_acceso.id"))
    referencia_pago: Mapped[str | None] = mapped_column(String(160))
    fecha_reprogramada: Mapped[date | None] = mapped_column(Date)


class SolicitudCobroResponsableERP(ConId, ConTenant, ConCreacion, Base):
    """Solicitud de cobro emitida por Responsable a cada Gerente seleccionado."""

    __tablename__ = "solicitudes_cobro_responsables_erp"
    gerente_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    responsable_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    periodo_desde: Mapped[date] = mapped_column(Date)
    periodo_hasta: Mapped[date] = mapped_column(Date)
    moneda: Mapped[str] = mapped_column(String(3))
    produccion_total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    comision_total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    detalle: Mapped[JsonDict] = mapped_column(default=dict)
    estado: Mapped[str] = mapped_column(String(20), default="SOLICITADA", index=True)
    observacion: Mapped[str | None] = mapped_column(String(500))
    creado_por_cuenta_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cuentas_acceso.id"))


class MovimientoPagoResponsable(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "movimientos_pagos_responsables"
    __table_args__ = (UniqueConstraint("pago_id", "referencia"),)

    pago_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pagos_responsables_erp.id"), index=True)
    monto: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    fecha: Mapped[date] = mapped_column(Date)
    referencia: Mapped[str] = mapped_column(String(160))
    comprobante_archivo: Mapped[str] = mapped_column(String(255))
    creado_por_cuenta_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cuentas_acceso.id"))


class PagoERP(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "pagos_erp"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "usuario_id",
            "periodo_desde",
            "periodo_hasta",
            "moneda",
        ),
    )

    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    creado_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cuentas_acceso.id"), index=True
    )
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planes_liquidacion.id"), index=True
    )
    periodo_desde: Mapped[date] = mapped_column(Date)
    periodo_hasta: Mapped[date] = mapped_column(Date)
    moneda: Mapped[str] = mapped_column(String(3))
    produccion_total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    porcentaje: Mapped[Decimal] = mapped_column(Numeric(7, 4))
    bruto: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    adelantos: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    ajustes: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    saldo: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    estado: Mapped[str] = mapped_column(String(20), default="PROGRAMADO", index=True)
    fecha_programada: Mapped[date | None] = mapped_column(Date)
    fecha_pago: Mapped[date | None] = mapped_column(Date)
    voucher_documento_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documentos.id"), index=True
    )
    conciliado: Mapped[bool] = mapped_column(default=False, server_default="false")
    referencia_pago: Mapped[str | None] = mapped_column(String(160))
    observacion_adelantos: Mapped[str | None] = mapped_column(String(500))


class PlanDepositosERP(ConId, ConTenant, ConCreacion, Base):
    """Asignaciones bancarias previstas; no constituyen pagos ni movimientos contables."""

    __tablename__ = "planes_depositos_erp"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "responsable_id",
            "beneficiario_id",
            "periodo_mes",
            "moneda",
            name="uq_planes_depositos_periodo",
        ),
    )

    responsable_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    beneficiario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"))
    periodo_mes: Mapped[date] = mapped_column(Date)
    moneda: Mapped[str] = mapped_column(String(3))
    distribucion: Mapped[JsonDict] = mapped_column(default=dict)
    version: Mapped[int] = mapped_column(Integer, default=1)


class DevengoComisionUsuarioERP(ConId, ConTenant, ConCreacion, Base):
    """Comisión calculada una vez por factura y pendiente hasta asignarla a un pago."""

    __tablename__ = "devengos_comision_usuario_erp"
    __table_args__ = (
        UniqueConstraint("tenant_id", "expediente_id", name="uq_devengo_comision_expediente"),
    )

    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    expediente_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("expedientes.id"), index=True)
    fecha_emision: Mapped[date] = mapped_column(Date, index=True)
    moneda: Mapped[str] = mapped_column(String(3), index=True)
    agente_retencion: Mapped[bool] = mapped_column(default=False, server_default="false")
    base_factura: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    porcentaje: Mapped[Decimal] = mapped_column(Numeric(7, 4))
    monto_comision: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    pago_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("pagos_erp.id", ondelete="SET NULL"), index=True
    )
    creado_por_cuenta_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cuentas_acceso.id"))


class PagoGestor(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "pagos_gestores"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "gestor_id",
            "periodo_desde",
            "periodo_hasta",
            "moneda",
            name="uq_pagos_gestores_periodo",
        ),
    )

    gestor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gestores.id"), index=True)
    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    creado_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cuentas_acceso.id"), index=True
    )
    periodo_desde: Mapped[date] = mapped_column(Date)
    periodo_hasta: Mapped[date] = mapped_column(Date)
    moneda: Mapped[str] = mapped_column(String(3))
    produccion_total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    porcentaje: Mapped[Decimal] = mapped_column(Numeric(7, 4))
    bruto: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    saldo: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    estado: Mapped[str] = mapped_column(String(20), default="PROGRAMADO")


class SolicitudRetiroMISD(ConId, ConTenant, ConCreacion, Base):
    """Solicitud auditable; aprobar no borra sin una ejecución segura posterior."""

    __tablename__ = "solicitudes_retiro_misd"
    __table_args__ = (Index("ix_solicitudes_retiro_misd_tenant_estado", "tenant_id", "estado"),)

    # UUID conservado como rastro MISD aunque el expediente se elimine físicamente.
    expediente_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    solicitante_cuenta_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cuentas_acceso.id"), index=True
    )
    solicitante_rol: Mapped[str] = mapped_column(String(20))
    solicitante_miembro_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("miembros.id"))
    solicitante_gestor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("gestores.id"))
    motivo: Mapped[str] = mapped_column(String(500))
    estado: Mapped[str] = mapped_column(String(20), default="PENDIENTE")
    notificado_a: Mapped[JsonDict] = mapped_column(default=dict)
    aprobado_por_cuenta_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cuentas_acceso.id")
    )
    decidido_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_motivo: Mapped[str | None] = mapped_column(String(500))


class Auditoria(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "auditoria"

    accion: Mapped[str] = mapped_column(String(60))
    entidad: Mapped[str] = mapped_column(String(40))
    entidad_id: Mapped[uuid.UUID] = mapped_column(index=True)
    datos: Mapped[JsonDict | None]


# Recepción documental: entidades de infraestructura, sin modificar Expediente/Documento.
class CorreoBuzon(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "correo_buzones"
    __table_args__ = (UniqueConstraint("tenant_id", "direccion"),)

    direccion: Mapped[str] = mapped_column(String(320))
    proveedor: Mapped[str] = mapped_column(String(20))
    responsable_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("miembros.id"), index=True)
    activo: Mapped[bool] = mapped_column(default=False, server_default="false")
    cursor: Mapped[str | None] = mapped_column(String(500))
    importar_desde: Mapped[date | None] = mapped_column(Date, nullable=True)
    ultimo_error: Mapped[str | None] = mapped_column(String(500))


class CorreoOAuthIntento(ConId, ConTenant, ConCreacion, Base):
    """Estado OAuth temporal vinculado a tenant, buzón y cuenta administradora."""

    __tablename__ = "correo_oauth_intentos"

    buzon_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("correo_buzones.id"), index=True)
    cuenta_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cuentas_acceso.id"), index=True)
    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    pkce_verifier: Mapped[str] = mapped_column(String(180))
    vence_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumido_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CorreoOAuthCredencial(ConId, ConTenant, ConCreacion, Base):
    """Refresh token de correo cifrado; nunca se entrega al cliente."""

    __tablename__ = "correo_oauth_credenciales"
    __table_args__ = (UniqueConstraint("buzon_id"),)

    buzon_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("correo_buzones.id"), index=True)
    proveedor: Mapped[str] = mapped_column(String(20))
    token_cifrado: Mapped[str] = mapped_column(String(4096))
    permisos: Mapped[str] = mapped_column(String(1000))
    verificado_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CorreoRemitente(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "correo_remitentes"
    __table_args__ = (UniqueConstraint("tenant_id", "gestor_id", "direccion"),)

    direccion: Mapped[str] = mapped_column(String(320))
    gestor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gestores.id"), index=True)
    activo: Mapped[bool] = mapped_column(default=True, server_default="true")


class CorreoMensaje(ConId, ConTenant, ConCreacion, Base):
    __tablename__ = "correo_mensajes"
    __table_args__ = (UniqueConstraint("buzon_id", "identificador_externo"),)

    buzon_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("correo_buzones.id"), index=True)
    identificador_externo: Mapped[str] = mapped_column(String(500))
    remitente: Mapped[str] = mapped_column(String(320))
    gestor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("gestores.id"), index=True)
    estado: Mapped[str] = mapped_column(String(32), default="PENDIENTE", server_default="PENDIENTE")
    error: Mapped[str | None] = mapped_column(String(500))


class EliminacionArchivoPendiente(ConId, ConTenant, ConCreacion, Base):
    """Cola transaccional de archivos cuyo documento se elimina por mantenimiento."""

    __tablename__ = "eliminaciones_archivos_pendientes"

    ruta_storage: Mapped[str] = mapped_column(String(500))
    estado: Mapped[str] = mapped_column(String(20), default="PENDIENTE", server_default="PENDIENTE")
    intentos: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    ultimo_error: Mapped[str | None] = mapped_column(String(500))
    completado_at: Mapped[datetime | None]


class ConfiguracionLandingGlobal(Base):
    """Estado único de la landing pública, ajeno a los tenants."""

    __tablename__ = "configuracion_landing_global"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    activa: Mapped[bool] = mapped_column(default=True, server_default="true")
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    actualizado_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cuentas_acceso.id"))
    updated_at: Mapped[datetime] = mapped_column(
        default=ahora, onupdate=ahora, server_default=func.now()
    )


class AuditoriaLandingGlobal(ConId, Base):
    """Bitácora inmutable de transiciones de publicación."""

    __tablename__ = "auditoria_landing_global"

    cuenta_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cuentas_acceso.id"))
    anterior: Mapped[bool] = mapped_column()
    nuevo: Mapped[bool] = mapped_column()
    version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(default=ahora, server_default=func.now())
