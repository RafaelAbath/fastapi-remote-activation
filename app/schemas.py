from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class JobStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"

    @property
    def is_final(self) -> bool:
        return self in (JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED)


class HealthResponse(BaseModel):
    status: str = "ok"
    version: str
    running_jobs: int


class JobParameters(BaseModel):
    # Só parâmetros declarados; qualquer outro vira 422.
    model_config = ConfigDict(extra="forbid")

    limit: int | None = Field(default=None, ge=1, le=10000, strict=True)
    # envio_aria, previa_envio e conferencia_aria: um ou mais lotes da Aria separados por vírgula
    # (ex.: "opme" ou "opme,prazo"); o --lote dos scripts aceita vários.
    lote: str | None = Field(default=None, min_length=1, max_length=40, pattern=r"^[\w .,-]+$")
    sem_aria: bool | None = Field(default=None, strict=True)
    # conferencia_aria (Relatório Aria): dia do envio (AAAA-MM-DD) e sem a consulta ao SIAGS nas pendências.
    data: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    sem_siags: bool | None = Field(default=None, strict=True)
    # ca_simulacao / ca_execucao (contra auditoria do ca-http). Viram flags do `python -m siags
    # contra-auditoria`; a filial vai como um item só do argv (sem shell), e ainda assim só letras.
    roteiro: str | None = Field(default=None, min_length=1, max_length=40, pattern=r"^[a-z]+(-[a-z]+)*$")
    ano: int | None = Field(default=None, ge=2015, le=2100, strict=True)
    filial: str | None = Field(default=None, min_length=1, max_length=60, pattern=r"^[^\W\d_](?:[^\W\d_]|[ .'-])*$")
    bloco: int | None = Field(default=None, ge=1, le=20, strict=True)
    # De onde vêm os itens: "fila" (fila de CA no painel, `--fila`) ou "planilha" (blocos PEGS N).
    origem: Literal["fila", "planilha"] | None = None
    # Teto geral; os scripts de rodada de CA têm teto menor (runner.TETOS_POR_SCRIPT: 500 e 4).
    # ca_fases (botão "Atualizar fases"): PEGs a ler e sessões do SIAGS.
    limite: int | None = Field(default=None, ge=1, le=20000, strict=True)
    trabalhadores: int | None = Field(default=None, ge=1, le=10, strict=True)
    taxas: bool | None = Field(default=None, strict=True)
    diarias: bool | None = Field(default=None, strict=True)
    seguir_acoes: bool | None = Field(default=None, strict=True)


class JobCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    script: str = Field(min_length=1, max_length=64)
    execution_id: str = Field(min_length=1, max_length=64)
    parameters: JobParameters = Field(default_factory=JobParameters)


class JobCreatedResponse(BaseModel):
    job_id: str
    execution_id: str
    status: JobStatus


class JobResponse(BaseModel):
    job_id: str
    execution_id: str
    script: str
    status: JobStatus
    started_at: str | None
    finished_at: str | None
    metrics: dict[str, Any]
    log_tail: list[str]
    error: str | None
    # Envio dos resultados ao painel: {"pendentes", "enviados", "rejeitados"}.
    ingestao: dict[str, int]
