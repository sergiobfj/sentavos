"""Contas e saldos em Decimal (etapa 3 de docs/precisao-monetaria.md).

O saldo de uma conta é `observado + movimentos posteriores`, e daí saem total,
livre, restrito, a distribuir, a diferença de um novo saldo observado e a
distribuição do saldo agregado. Desde a etapa 3 essas contas são feitas em
Decimal, com um único arredondamento (meio-centavo para cima) no fim.

Cada teste confere o número E o texto do JSON (`json.loads(..., parse_float=
Decimal)`): "0.15" e não "0.15000000000000002". É o que o frontend recebe.
"""

import datetime as dt
import json
import random
from decimal import Decimal

import pytest
from sqlmodel import select

from app.dominio.dinheiro import arredondar
from app.models import AccountBalanceSnapshot, Transaction
from app.tests.apoio_planejamento import Montagem

HOJE = dt.date(2026, 10, 10)
AGORA = dt.datetime(2026, 10, 10, 15, tzinfo=dt.timezone.utc)  # 12h em Brasília
BRT = dt.timezone(dt.timedelta(hours=-3))
D = dt.date
ONTEM_9H = dt.datetime(2026, 10, 9, 9, 0, tzinfo=BRT)


@pytest.fixture
def m(client, monkeypatch):
    monkeypatch.setattr("app.planejamento.hoje", lambda: HOJE)
    monkeypatch.setattr("app.dominio.tempo.agora", lambda: AGORA)
    monkeypatch.setattr("app.dominio.tempo.hoje_local", lambda: HOJE)
    monkeypatch.setattr("app.dominio.contas.agora", lambda: AGORA)
    return Montagem(client)


# ---------- apoio ----------

def exato(resposta, *caminho):
    """O número como veio no texto do JSON, em Decimal (sem passar por float)."""
    corpo = json.loads(resposta.text, parse_float=Decimal)
    for chave in caminho:
        corpo = corpo[chave]
    return corpo


def conta(m, nome, tipo="checking") -> int:
    r = m.c.post("/accounts", json={"name": nome, "type": tipo})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def saldo(m, cid, valor, quando=ONTEM_9H):
    return m.c.post(f"/accounts/{cid}/snapshots", json={"balance": valor, "observed_at": quando.isoformat()})


def lancar(m, cat, valor, cid, data=HOJE):
    r = m.c.post("/transactions", json={"date": data.isoformat(), "description": "x", "amount_paid": valor,
                                        "category_id": cat, "payment_method": "cash", "account_id": cid})
    assert r.status_code == 200, r.text
    return r.json()


def transferir(m, de, para, valor, data=HOJE):
    return m.c.post("/transfers", json={"from_account_id": de, "to_account_id": para, "amount": valor,
                                        "date": data.isoformat()})


# ---------- saldo inicial, entradas e saídas ----------

def test_saldo_inicial_entradas_e_saidas_em_centavos_fecham_exato(m):
    """0,10 + 10 × 0,10 − 3 × 0,30 − aporte 0,07 + resgate 0,02 = 0,15."""
    cid = conta(m, "Banco")
    assert saldo(m, cid, 0.10).status_code == 200
    salario, casa, caixinha = m.categoria("Salário", "income"), m.categoria("Casa"), m.categoria("Caixinha", "investment")
    for _ in range(10):
        lancar(m, salario, 0.1, cid)
    for _ in range(3):
        lancar(m, casa, 0.3, cid)
    lancar(m, caixinha, 0.07, cid)   # aporte: sai da conta
    lancar(m, caixinha, -0.02, cid)  # resgate: volta

    r = m.c.get(f"/accounts/{cid}")
    assert exato(r, "balance") == Decimal("0.15")
    assert exato(r, "observed_balance") == Decimal("0.1")
    assert r.json()["movements_after"] == 15 and r.json()["quality"] == "calculado"
    movimentos = json.loads(m.c.get(f"/accounts/{cid}/movimentos?limite=500").text, parse_float=Decimal)
    assert sum(x["amount"] for x in movimentos) == Decimal("0.05")  # 1,00 − 0,90 − 0,07 + 0,02
    assert {x["amount"] for x in movimentos} == {Decimal("0.1"), Decimal("-0.3"), Decimal("-0.07"), Decimal("0.02")}


def test_saldo_negativo_e_entrada_que_zera_nao_vira_menos_zero(m):
    cid = conta(m, "Cheque especial")
    assert saldo(m, cid, -50.25).status_code == 200
    lancar(m, m.categoria("Salário", "income"), 50.25, cid)
    r = m.c.get(f"/accounts/{cid}")
    assert '"balance":0.0' in r.text.replace(" ", "")  # nunca "-0.0" ("-R$ 0,00" na tela)
    lancar(m, m.categoria("Casa"), 0.01, cid)
    assert exato(m.c.get(f"/accounts/{cid}"), "balance") == Decimal("-0.01")


# ---------- soma e subtração entre contas ----------

def test_total_livre_restrito_e_a_distribuir_somam_e_subtraem_exato(m):
    a, vale, agregado = conta(m, "A"), conta(m, "Vale", "benefit"), conta(m, "Agregado", "reconciliation")
    for cid, valor in ((a, 0.1), (vale, 0.2), (agregado, 0.05)):
        assert saldo(m, cid, valor).status_code == 200
    r = m.c.get("/accounts/summary")
    assert exato(r, "total") == Decimal("0.35")
    assert exato(r, "restricted") == Decimal("0.2")
    assert exato(r, "free") == Decimal("0.15")  # 0,35 − 0,20
    assert exato(r, "to_distribute") == Decimal("0.05")


# ---------- transferências ----------

def test_transferencias_em_centavos_mudam_o_lugar_e_nao_o_total(m):
    a, b = conta(m, "A"), conta(m, "B")
    saldo(m, a, 100.0)
    saldo(m, b, 0.0)
    antes = m.c.get("/accounts/summary").json()["total"]
    patrimonio = m.c.get("/assets/summary?year=2026&month=10").json()["net_worth"]
    for valor in (33.33, 33.33, 33.33, 0.01):
        assert transferir(m, a, b, valor).status_code == 200
    assert exato(m.c.get(f"/accounts/{a}"), "balance") == Decimal("0.0")
    assert exato(m.c.get(f"/accounts/{b}"), "balance") == Decimal("100.0")
    assert m.c.get("/accounts/summary").json()["total"] == antes == 100.0
    assert m.c.get("/assets/summary?year=2026&month=10").json()["net_worth"] == patrimonio
    lista = json.loads(m.c.get("/transfers").text, parse_float=Decimal)
    assert sorted(t["amount"] for t in lista) == [Decimal("0.01")] + [Decimal("33.33")] * 3


def test_transferencia_arredonda_fracao_e_recusa_invalidos(m):
    a, b = conta(m, "A"), conta(m, "B")
    r = transferir(m, a, b, 10.125)
    assert r.status_code == 200 and exato(r, "amount") == Decimal("10.13")  # meio-centavo para cima
    r = transferir(m, a, b, 0.005)
    assert r.status_code == 200 and exato(r, "amount") == Decimal("0.01")
    assert transferir(m, a, b, 0.004).status_code == 400   # vira 0,00: "maior que zero"
    assert transferir(m, a, b, -1).status_code == 400
    assert transferir(m, a, b, 999_999_999.99).status_code == 200
    assert transferir(m, a, b, 1_000_000_000).status_code == 422  # teto
    assert transferir(m, a, b, "dez").status_code == 422
    for cru in ("NaN", "Infinity", "-Infinity"):
        r = m.c.post("/transfers", content=f'{{"from_account_id":{a},"to_account_id":{b},"amount":{cru},'
                                            f'"date":"2026-10-10"}}', headers={"Content-Type": "application/json"})
        assert r.status_code == 422, (cru, r.text)


# ---------- saldo informado: frações, negativos, limites ----------

def test_saldo_informado_frações_negativos_e_limites(m):
    cid = conta(m, "Banco")
    r = saldo(m, cid, -2.675)
    assert r.status_code == 200 and exato(r, "snapshot", "balance") == Decimal("-2.68")
    assert exato(saldo(m, cid, -0.004, ONTEM_9H.replace(hour=10)), "snapshot", "balance") == Decimal("0.0")
    assert saldo(m, cid, 999_999_999.99, ONTEM_9H.replace(hour=11)).status_code == 200
    assert saldo(m, cid, -999_999_999.99, ONTEM_9H.replace(hour=12)).status_code == 200
    assert saldo(m, cid, 1_000_000_000).status_code == 422
    assert saldo(m, cid, "doze").status_code == 422
    for cru in ("NaN", "Infinity"):
        r = m.c.post(f"/accounts/{cid}/snapshots", content=f'{{"balance":{cru}}}',
                     headers={"Content-Type": "application/json"})
        assert r.status_code == 422


def test_valor_antigo_com_fracao_de_centavo_sai_pela_regra_do_banco(m, session, dono):
    """Linha gravada antes da validação (ou por script), com fração de centavo.

    O `round()` antigo arredondava o binário: 2,675 → 2,67 e 1,005 + 1,00 → 2,00.
    O NUMERIC(14,2) do PostgreSQL guarda 2,68 e 1,01; a tela agora mostra o mesmo.
    (No PostgreSQL a fração já some ao gravar; no SQLite ela fica e é o cálculo
    que precisa acertar.)
    """
    a, b = conta(m, "A"), conta(m, "B")
    session.add(AccountBalanceSnapshot(user_id=dono.id, account_id=a, observed_at=ONTEM_9H, balance=2.675))
    session.add(AccountBalanceSnapshot(user_id=dono.id, account_id=b, observed_at=ONTEM_9H, balance=1.005))
    session.commit()
    lancar(m, m.categoria("Salário", "income"), 1.0, b)
    ra, rb = m.c.get(f"/accounts/{a}"), m.c.get(f"/accounts/{b}")
    assert exato(ra, "balance") == Decimal("2.68") and exato(ra, "observed_balance") == Decimal("2.68")
    assert exato(rb, "balance") == Decimal("2.01")
    assert exato(m.c.get(f"/accounts/{a}/snapshots"), 0, "balance") == Decimal("2.68")
    assert exato(m.c.get("/accounts/summary"), "total") == Decimal("4.69")


# ---------- ajustes de saldo: diferença, aceite, distribuição ----------

def test_diferenca_de_um_centavo_aceite_e_pendencia_em_centavos(m):
    cid = conta(m, "Banco")
    casa = m.categoria("Casa")
    saldo(m, cid, 100.0, dt.datetime(2026, 10, 8, 9, tzinfo=BRT))
    lancar(m, casa, 0.1, cid, D(2026, 10, 9))
    lancar(m, casa, 0.2, cid, D(2026, 10, 9))
    r = saldo(m, cid, 99.69, dt.datetime(2026, 10, 10, 9, tzinfo=BRT))  # esperado 99,70
    snap = r.json()["snapshot"]
    assert exato(r, "snapshot", "difference") == Decimal("-0.01")
    assert exato(r, "snapshot", "pending_difference") == Decimal("-0.01")
    r = m.c.post(f"/accounts/{cid}/snapshots/{snap['id']}/aceitar")
    assert exato(r, "accepted_difference") == Decimal("-0.01") and r.json()["pending_difference"] is None
    # O gasto de 0,01 que faltava aparece depois: a diferença zera e o aceite vira sobra.
    lancar(m, casa, 0.01, cid, D(2026, 10, 9))
    lista = m.c.get(f"/accounts/{cid}/snapshots")
    assert '"difference":0.0' in lista.text.replace(" ", "")
    assert exato(lista, 0, "pending_difference") == Decimal("0.01")


def test_distribuicao_do_agregado_em_centavos_fecha_ou_e_recusada(m):
    agregado, a, b, c = conta(m, "Agregado", "reconciliation"), conta(m, "A"), conta(m, "B"), conta(m, "C")
    saldo(m, agregado, 100.01)
    saldo(m, a, 0.1)
    curto = [{"account_id": a, "amount": 33.33}, {"account_id": b, "amount": 33.33}, {"account_id": c, "amount": 33.34}]
    r = m.c.post(f"/accounts/{agregado}/distribuir", json={"destinos": curto})
    assert r.status_code == 400 and "100.00" in r.json()["detail"] and "100.01" in r.json()["detail"]
    assert m.c.post(f"/accounts/{agregado}/distribuir", json={"destinos": [
        {"account_id": a, "amount": 0.004}, {"account_id": b, "amount": 100.01}]}).status_code == 400
    certo = [{"account_id": a, "amount": 33.34}, {"account_id": b, "amount": 33.33}, {"account_id": c, "amount": 33.34}]
    r = m.c.post(f"/accounts/{agregado}/distribuir", json={"destinos": certo})
    assert r.status_code == 200, r.text
    por_nome = {x["name"]: x["balance"] for x in json.loads(r.text, parse_float=Decimal)["accounts"]}
    assert por_nome == {"Agregado": Decimal("0.0"), "A": Decimal("33.44"), "B": Decimal("33.33"), "C": Decimal("33.34")}
    assert exato(r, "total") == Decimal("100.11")  # 100,01 + 0,10, igual a antes


# ---------- calculado × persistido × apresentado ----------

def test_saldo_calculado_persistido_e_apresentado_batem_em_todas_as_telas(m, session):
    a, b = conta(m, "A"), conta(m, "B")
    saldo(m, a, 1234.56)
    saldo(m, b, 0.07)
    lancar(m, m.categoria("Casa"), 0.33, a)
    transferir(m, a, b, 0.11)
    # Persistido: o que está na linha do banco.
    gravados = {s.account_id: s.balance for s in session.exec(select(AccountBalanceSnapshot)).all()}
    assert gravados == {a: 1234.56, b: 0.07}
    for cid, observado, calculado in ((a, "1234.56", "1234.12"), (b, "0.07", "0.18")):
        r = m.c.get(f"/accounts/{cid}/snapshots")
        assert exato(r, 0, "balance") == Decimal(observado) == Decimal(str(gravados[cid]))
        uma = m.c.get(f"/accounts/{cid}")
        assert exato(uma, "observed_balance") == Decimal(observado)
        assert exato(uma, "balance") == Decimal(calculado)
        lista = json.loads(m.c.get("/accounts").text, parse_float=Decimal)
        assert next(x for x in lista if x["id"] == cid)["balance"] == Decimal(calculado)
    resumo = m.c.get("/accounts/summary")
    assert exato(resumo, "total") == Decimal("1234.30") == sum(x["balance"] for x in exato(resumo, "accounts"))
    # Outras telas que mostram o dinheiro em conta.
    assert exato(m.c.get("/assets/summary?year=2026&month=10"), "accounts_total") == Decimal("1234.30")
    assert exato(m.c.get("/months/summary?year=2026&month=10"), "money_now") == Decimal("1234.30")
    assert m.c.get("/planning/month?year=2026&month=10").json()["sobra"]["confirmed"] == 1234.30


def test_movimento_gravado_com_valor_cru_continua_igual_na_lista(m, session):
    """A lista de movimentos mostra o valor da linha, só passado ao centavo."""
    cid = conta(m, "Banco")
    saldo(m, cid, 10.0)
    t = lancar(m, m.categoria("Casa"), 3.33, cid)
    assert session.get(Transaction, t["id"]).amount_paid == 3.33
    assert exato(m.c.get(f"/accounts/{cid}/movimentos"), 0, "amount") == Decimal("-3.33")


# ---------- serialização ----------

def test_float_ao_centavo_sai_no_json_exatamente_como_o_decimal():
    """A saída do Decimal é `float(arredondar(x))`. Para todo valor com 2 casas
    até o teto (R$ 999.999.999,99), o JSON do float é o próprio decimal: a
    conversão não acrescenta nem tira centavo."""
    gerador = random.Random(20261203)
    amostra = list(range(-100_000, 100_001))  # de -1.000,00 a 1.000,00, centavo a centavo
    amostra += [gerador.randrange(-99_999_999_999, 99_999_999_999) for _ in range(200_000)]
    amostra += [99_999_999_999, -99_999_999_999, 1, -1, 0]
    for c in amostra:
        valor = Decimal(c) / 100
        assert Decimal(json.dumps(arredondar(valor))) == valor, c
