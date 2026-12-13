from math import ceil
from typing import Literal
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator


MAX_CONTENEDORES_20 = 24000  # Hasta 552.000 t (24.000 x 23 t)
MAX_CONTENEDORES_40 = 12000  # Hasta 300.000 t (12.000 x 25 t)
CAPACIDAD_TON_20 = 23.0
CAPACIDAD_TON_40 = 25.0
CAPACIDAD_VOL_20 = 28.0
CAPACIDAD_VOL_40 = 58.0

Roles = Literal[
    "Analista COMEX",
    "Jefatura COMEX",
    "Administrador",
]


def calcular_contenedores(
    peso_toneladas: float,
    tipo_contenedor: Literal["20'", "40'"],
    volumen_m3: float | None = None,
) -> int:
    cap_ton = CAPACIDAD_TON_20 if tipo_contenedor == "20'" else CAPACIDAD_TON_40
    cap_vol = CAPACIDAD_VOL_20 if tipo_contenedor == "20'" else CAPACIDAD_VOL_40
    por_peso = ceil(peso_toneladas / cap_ton)
    por_volumen = ceil(volumen_m3 / cap_vol) if volumen_m3 else 0
    return max(1, por_peso, por_volumen)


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
    tipo_contenedor: Literal["auto", "20'", "40'"] = "auto"

    peso_toneladas: float = Field(gt=0, le=552000)
    volumen_m3: float | None = Field(default=None, gt=0, le=700000)
    piezas_largas: bool = False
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
        cant_20 = calcular_contenedores(self.peso_toneladas, "20'", self.volumen_m3)
        cant_40 = calcular_contenedores(self.peso_toneladas, "40'", self.volumen_m3)

        if self.tipo_contenedor == "20'":
            if self.piezas_largas:
                raise ValueError(
                    "Piezas de más de 5,8 m requieren contenedor de 40' (no caben en 20')."
                )
            if cant_20 > MAX_CONTENEDORES_20:
                raise ValueError(
                    "Supera el máximo de un barco para 20' (24.000 contenedores / 552.000 ton)."
                )
        elif self.tipo_contenedor == "40'":
            if cant_40 > MAX_CONTENEDORES_40:
                raise ValueError(
                    "Supera el máximo de un barco para 40' (12.000 contenedores / 300.000 ton)."
                )
        else:
            valido_20 = (not self.piezas_largas) and (cant_20 <= MAX_CONTENEDORES_20)
            valido_40 = cant_40 <= MAX_CONTENEDORES_40
            if not valido_20 and not valido_40:
                if self.piezas_largas:
                    raise ValueError(
                        "Supera el máximo de un barco para 40' requerido por piezas > 5,8 m (12.000 contenedores / 300.000 ton)."
                    )
                raise ValueError(
                    "La carga supera el máximo permitido por barco tanto en 20' (24.000) como en 40' (12.000)."
                )
        return self
