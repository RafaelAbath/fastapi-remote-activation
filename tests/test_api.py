import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

TOKEN = "segredo-de-teste"
AUTH = {"Authorization": f"Bearer {TOKEN}"}

SCRIPT = """
import sys, time
mode = sys.argv[1]
if "--arquivo" in sys.argv:
    caminho = sys.argv[sys.argv.index("--arquivo") + 1]
    print("args: " + " ".join(sys.argv[2:]), flush=True)
    print("lista: " + ",".join(open(caminho).read().split()), flush=True)
    sys.exit(0)
if mode == "ok":
    print("login ok", flush=True)
    print("senha=123 token: abc", flush=True)
    print('::metrics {"extraidos": 7}', flush=True)
    sys.exit(0)
if mode == "fail":
    print("erro de login", flush=True)
    sys.exit(3)
if mode == "argv":
    print("args: " + " ".join(sys.argv[2:]), flush=True)
    sys.exit(0)
if mode == "slow":
    print("iniciando", flush=True)
    time.sleep(30)
"""


@pytest.fixture
def client(tmp_path: Path):
    script = tmp_path / "rpa.py"
    script.write_text(SCRIPT)
    settings = Settings(
        api_token=TOKEN,
        scripts={
            "extracao": [sys.executable, str(script), "ok"],
            "designacao": [sys.executable, str(script), "fail"],
            "lento": [sys.executable, str(script), "slow"],
            "envio_aria": [sys.executable, str(script), "argv"],
            "conferencia_aria": [sys.executable, str(script), "argv"],
            "ca_simulacao": [sys.executable, str(script), "argv"],
            "ca_execucao": [sys.executable, str(script), "argv"],
            # Configurado com --enviar por engano: a prévia tem de tirar a flag.
            "previa_envio": [sys.executable, str(script), "argv", "--enviar"],
        },
        data_dir=tmp_path / "data",
        cancel_grace_seconds=1,
        _env_file=None,
    )
    with TestClient(create_app(settings)) as c:
        yield c


def create(client, script="extracao", execution_id="exec-1", **kwargs):
    body = {"script": script, "execution_id": execution_id, **kwargs}
    return client.post(
        "/api/v1/jobs", json=body, headers={**AUTH, "Idempotency-Key": execution_id}
    )


def wait_final(client, job_id, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = client.get(f"/api/v1/jobs/{job_id}", headers=AUTH).json()
        if data["status"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
            return data
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} não terminou: {data}")


def test_health(client):
    resp = client.get("/api/v1/health", headers=AUTH)
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "version": "1.0.0", "running_jobs": 0}


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer errado"}, {"Authorization": "Basic x"}])
def test_invalid_token_is_401(client, headers):
    assert client.get("/api/v1/health", headers=headers).status_code == 401


def test_job_succeeds_with_metrics_and_redacted_log(client):
    resp = create(client, parameters={"limit": 1000})
    assert resp.status_code == 202
    body = resp.json()
    assert body["status"] == "QUEUED"
    assert body["execution_id"] == "exec-1"

    job = wait_final(client, body["job_id"])
    assert job["status"] == "SUCCEEDED"
    assert job["metrics"] == {"extraidos": 7}
    assert job["started_at"] and job["finished_at"]
    assert job["error"] is None
    lines = [line.split(" ", 1)[1] for line in job["log_tail"]]
    assert lines == ["login ok", "senha=*** token: ***"]


def test_idempotency_returns_same_job(client):
    first = create(client).json()
    second = create(client)
    assert second.status_code == 202
    assert second.json()["job_id"] == first["job_id"]


def test_idempotency_conflict_with_other_payload(client):
    create(client)
    assert create(client, script="designacao").status_code == 409


def test_failed_job(client):
    job_id = create(client, script="designacao").json()["job_id"]
    job = wait_final(client, job_id)
    assert job["status"] == "FAILED"
    assert "código 3" in job["error"]


CA = {"roteiro": "glosa-de-valor", "ano": 2025, "filial": "São Paulo"}


@pytest.mark.parametrize(
    "kwargs",
    [
        {"script": "rm -rf /"},
        {"parameters": {"limit": 0}},
        {"parameters": {"limit": 10001}},
        {"parameters": {"limit": "10"}},
        {"parameters": {"comando": "ls"}},
        {"parameters": {"lote": "opme"}},
        {"script": "envio_aria", "parameters": {"limit": 10}},
        {"script": "envio_aria", "parameters": {"lote": "opme; rm -rf /"}},
        {"script": "envio_aria", "parameters": {"sem_aria": "sim"}},
        {"script": "envio_aria", "parameters": {"data": "2026-11-14"}},
        {"script": "conferencia_aria", "parameters": {"data": "14/11/2026"}},
        {"script": "conferencia_aria", "parameters": {"data": "2026-11-14; rm -rf /"}},
        {"script": "conferencia_aria", "parameters": {"sem_aria": True}},
        {"script": "conferencia_aria", "parameters": {"limit": 10}},
        {"script": "ca_simulacao", "parameters": {}},
        {"script": "ca_simulacao", "parameters": {"roteiro": "glosa-de-valor", "ano": 2025}},
        {"script": "ca_simulacao", "parameters": {**CA, "roteiro": "glosa; rm -rf /"}},
        {"script": "ca_simulacao", "parameters": {**CA, "filial": "Brasilia; rm -rf /"}},
        {"script": "ca_simulacao", "parameters": {**CA, "filial": "--executar"}},
        {"script": "ca_simulacao", "parameters": {**CA, "ano": "2025"}},
        {"script": "ca_simulacao", "parameters": {**CA, "trabalhadores": 5}},
        {"script": "ca_simulacao", "parameters": {**CA, "limit": 10}},
        {"script": "ca_execucao", "parameters": {**CA, "seguir_acoes": True}},
        {"script": "extracao", "parameters": {"roteiro": "glosa-de-valor"}},
    ],
)
def test_rejects_invalid_payload(client, kwargs):
    resp = create(client, **kwargs)
    assert resp.status_code == 422
    assert isinstance(resp.json()["detail"], str)


def test_cancel_running_job(client):
    job_id = create(client, script="lento").json()["job_id"]
    deadline = time.monotonic() + 5
    while client.get(f"/api/v1/jobs/{job_id}", headers=AUTH).json()["status"] != "RUNNING":
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert client.get("/api/v1/health", headers=AUTH).json()["running_jobs"] == 1

    assert client.post(f"/api/v1/jobs/{job_id}/cancel", headers=AUTH).status_code == 202
    assert wait_final(client, job_id)["status"] == "CANCELLED"


def test_cancel_queued_job(client):
    running = create(client, script="lento", execution_id="exec-a").json()["job_id"]
    queued = create(client, script="extracao", execution_id="exec-b").json()["job_id"]
    resp = client.post(f"/api/v1/jobs/{queued}/cancel", headers=AUTH)
    assert resp.status_code == 202
    assert resp.json()["status"] == "CANCELLED"
    client.post(f"/api/v1/jobs/{running}/cancel", headers=AUTH)


def test_cancel_finished_job_is_409(client):
    job_id = create(client).json()["job_id"]
    wait_final(client, job_id)
    assert client.post(f"/api/v1/jobs/{job_id}/cancel", headers=AUTH).status_code == 409


def test_unknown_job_is_404(client):
    assert client.get("/api/v1/jobs/j-nao-existe", headers=AUTH).status_code == 404
    assert client.post("/api/v1/jobs/j-nao-existe/cancel", headers=AUTH).status_code == 404


@pytest.mark.parametrize(
    ("parameters", "esperado"),
    [
        ({}, "--enviar --sem-confirmacao"),
        ({"lote": "opme"}, "--enviar --sem-confirmacao --lote opme"),
        ({"sem_aria": True}, "--sem-aria"),
        ({"sem_aria": True, "lote": "odonto"}, "--sem-aria --lote odonto"),
        ({"sem_aria": False, "lote": "prazo"}, "--enviar --sem-confirmacao --lote prazo"),
        ({"lote": "opme,prazo"}, "--enviar --sem-confirmacao --lote opme,prazo"),
    ],
)
def test_envio_aria_monta_flags_do_painel(client, parameters, esperado):
    job_id = create(client, script="envio_aria", parameters=parameters).json()["job_id"]
    job = wait_final(client, job_id)
    assert job["status"] == "SUCCEEDED"
    assert job["log_tail"][0].split(" ", 1)[1] == f"args: {esperado}"


@pytest.mark.parametrize(
    ("parameters", "esperado"),
    [
        ({}, ""),
        ({"data": "2026-11-14"}, "--data 2026-11-14"),
        ({"data": "2026-11-14", "lote": "prazo"}, "--data 2026-11-14 --lote prazo"),
        ({"sem_siags": True, "lote": "opme"}, "--lote opme --sem-siags"),
        ({"lote": "opme,prazo"}, "--lote opme,prazo"),
        ({"sem_siags": False}, ""),
    ],
)
def test_conferencia_aria_monta_flags_do_painel(client, parameters, esperado):
    job_id = create(client, script="conferencia_aria", parameters=parameters).json()["job_id"]
    job = wait_final(client, job_id)
    assert job["status"] == "SUCCEEDED"
    assert job["log_tail"][0].split(" ", 1)[1].rstrip() == f"args: {esperado}".rstrip()


@pytest.mark.parametrize(
    ("script", "parameters", "esperado"),
    [
        ("ca_simulacao", CA, ["--roteiro", "glosa-de-valor", "--ano", "2025", "--filial", "São Paulo"]),
        (
            "ca_simulacao",
            {**CA, "bloco": 2, "limite": 5, "trabalhadores": 3, "seguir_acoes": True, "taxas": False},
            ["--roteiro", "glosa-de-valor", "--ano", "2025", "--filial", "São Paulo", "--maquina", "2",
             "--limite", "5", "--trabalhadores", "3", "--seguir-acoes"],
        ),
        (
            "ca_execucao",
            {**CA, "roteiro": "glosa-de-quantidade", "diarias": True},
            ["--roteiro", "glosa-de-quantidade", "--ano", "2025", "--filial", "São Paulo", "--diarias",
             "--executar", "--sim"],
        ),
    ],
)
def test_contra_auditoria_monta_flags_do_painel(script, parameters, esperado):
    from app.runner import montar_argv

    assert montar_argv(["python", "-m", "siags"], script, parameters) == ["python", "-m", "siags", *esperado]


def test_contra_auditoria_roda_com_a_filial_num_argumento_so(client):
    job_id = create(client, script="ca_execucao", parameters={**CA, "limite": 1}).json()["job_id"]
    job = wait_final(client, job_id)
    assert job["status"] == "SUCCEEDED"
    assert job["log_tail"][0].split(" ", 1)[1] == (
        "args: --roteiro glosa-de-valor --ano 2025 --filial São Paulo --limite 1 --executar --sim"
    )


def test_previa_envio_roda_sem_nenhuma_flag_de_envio(client):
    job_id = create(client, script="previa_envio").json()["job_id"]
    job = wait_final(client, job_id)
    assert job["status"] == "SUCCEEDED"
    assert job["log_tail"][0].split(" ", 1)[1] == "args: "


def test_previa_envio_de_um_lote_passa_o_lote_e_nenhuma_flag_de_envio(client):
    job_id = create(client, script="previa_envio", parameters={"lote": "opme"}).json()["job_id"]
    job = wait_final(client, job_id)
    assert job["status"] == "SUCCEEDED"
    assert job["log_tail"][0].split(" ", 1)[1] == "args: --lote opme"


@pytest.mark.parametrize("parameters", [{"limit": 5}, {"sem_aria": True}, {"lote": "opme", "sem_aria": True}])
def test_previa_envio_so_aceita_lote(client, parameters):
    assert create(client, script="previa_envio", parameters=parameters).status_code == 422


def test_extracao_com_senhas_roda_com_arquivo_e_apaga_o_arquivo(client, tmp_path):
    senhas = ["94482290", "93936110", "94482290"]
    job_id = create(client, parameters={"senhas": senhas, "limit": 5}).json()["job_id"]
    job = wait_final(client, job_id)
    assert job["status"] == "SUCCEEDED"
    args, lista = (linha.split(" ", 1)[1] for linha in job["log_tail"][:2])
    caminho = tmp_path / "data" / "senhas" / f"{job_id}.txt"
    # Só --arquivo: o limit não vale para a lista.
    assert args == f"args: --arquivo {caminho.resolve()}"
    assert lista == "lista: 94482290,93936110"
    assert not caminho.exists()


def test_extracao_sem_senhas_continua_com_limit():
    from app.runner import montar_argv

    assert montar_argv(["py", "extracao.py"], "extracao", {"limit": 5}) == ["py", "extracao.py", "--limit", "5"]


@pytest.mark.parametrize(
    "senhas",
    [[], ["1234"], ["94482290a"], ["94.482.290"], [94482290], ["9" * 16], ["94482290"] * 5001],
)
def test_extracao_recusa_lista_de_senhas_invalida(client, senhas):
    assert create(client, parameters={"senhas": senhas}).status_code == 422


@pytest.mark.parametrize("script", ["designacao", "envio_aria", "previa_envio", "conferencia_aria"])
def test_senhas_so_na_extracao(client, script):
    assert create(client, script=script, parameters={"senhas": ["94482290"]}).status_code == 422
