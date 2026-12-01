from math import ceil
from typing import Literal
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator


MAX_CONTENEDORES_20 = 24000  # Hasta 552.000 t (24.000 x 23 t)
MAX_CONTENEDORES_40 = 12000  # Hasta 300.000 t (12.000 x 25 t)

Roles = Literal[
    "Analista COMEX",
    "Jefatura COMEX",
    "Administrador",
]


class UsuarioLogin(BaseModel):
    email: EmailStr
    password: str = Field(
        min_length=8,
        max_length=72,
    )


class UsuarioAdminCreate(BaseModel):
    nombre: str = Field(
        min_length=2,
        max_length=100,
    )

    email: EmailStr

    password: str = Field(
        min_length=10,
        max_length=72,
    )

    rol: Roles

    @field_validator("nombre")
    @classmethod
    def limpiar_nombre(cls, value: str) -> str:
        return " ".join(value.strip().split())


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    rol: str
    nombre: str


class UsuarioPublico(BaseModel):
    id: int
    nombre: str
    email: EmailStr
    rol: str

    model_config = {
        "from_attributes": True
    }


class CotizacionRequest(BaseModel):
    tipo_operacion: Literal["Importación", "Exportación"] | None = None

    puerto_origen: str = Field(min_length=2, max_length=120)
    puerto_destino: str = Field(min_length=2, max_length=120)
    tipo_contenedor: Literal["20'", "40'"]

    peso_toneladas: float = Field(gt=0, le=552000)
    contingencia_dias: int = Field(default=0, ge=0, le=30)
    tipo_cambio_clp_usd: float | None = Field(default=None, gt=0, le=100000)
    valor_carga_usd: float | None = Field(default=None, ge=0, le=100000000)
    flete_local_usd: float | None = Field(default=None, ge=0, le=100000000)
    gastos_puerto_usd: float | None = Field(default=None, ge=0, le=100000000)

    @field_validator("puerto_origen", "puerto_destino")
    @classmethod
    def limpiar_puerto(cls, value: str) -> str:
        return " ".join(value.strip().split())

    @model_validator(mode="after")
    def validar_tope_barco(self):
        if self.tipo_contenedor == "20'":
            contenedores = ceil(self.peso_toneladas / 23.0)
            if contenedores > MAX_CONTENEDORES_20:
                raise ValueError(
                    "Supera el máximo de un barco para 20' (24.000 contenedores / 552.000 ton)."
                )
        else:
            contenedores = ceil(self.peso_toneladas / 25.0)
            if contenedores > MAX_CONTENEDORES_40:
                raise ValueError(
                    "Supera el máximo de un barco para 40' (12.000 contenedores / 300.000 ton)."
                )
        return self
