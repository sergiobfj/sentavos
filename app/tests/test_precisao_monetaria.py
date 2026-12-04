"""Precisão monetária: etapas 1 e 2 do plano em docs/precisao-monetaria.md.

Regra única de centavo: meio-centavo para cima (ROUND_HALF_UP), a mesma de
`em_centavos`, do NUMERIC do PostgreSQL e do `formatMoney` da tela. O `round()`
do Python arredonda o binário (2.675 -> 2.67) e somas em float vazam
0.30000000000000004 para o JSON. Cada teste fixa um desses casos.
"""

import datetime as dt
import json

import pytest

from app.conferencia import _pontos_de_valor
from app.dominio.dinheiro import arredondar, centavos, dec, somar
from app.tests.apoio_planejamento import Montagem

HOJE = dt.date(2026, 10, 10)
AGORA = dt.datetime(2026, 10, 10, 15, tzinfo=dt.timezone.utc)
D = dt.date


@pytest.fixture
def m(client, monkeypatch):
    monkeypatch.setattr("app.planejamento.hoje", lambda: HOJE)
    monkeypatch.setattr("app.dominio.tempo.agora", lambda: AGORA)
    monkeypatch.setattr("app.dominio.tempo.hoje_local", lambda: HOJE)
    monkeypatch.setattr("app.dominio.contas.agora", lambda: AGORA)
    return Montagem(client)


def _json_cru(m, metodo, rota, texto):
    """Corpo escrito à mão: é o único jeito de mandar NaN, que o JSON padrão não tem."""
    return m.c.request(metodo, rota, content=texto, headers={"Content-Type": "application/json"})


# ---------- Etapa 1: a base ----------

def test_arredondar_e_meio_centavo_para_cima_como_em_centavos():
    assert round(2.675, 2) == 2.67 and round(1.005, 2) == 1.0  # o que o round() fazia
    assert arredondar(2.675) == 2.68
    assert arredondar(1.005) == 1.01
    assert arredondar(-2.675) == -2.68
    assert arredondar(0.125) == 0.13
    # Nunca -0.0: a tela mostraria "-R$ 0,00".
    assert str(arredondar(-1e-17)) == "0.0"
    assert str(arredondar(-0.004)) == "0.0"


def test_somar_e_exata_e_fecha_no_centavo():
    assert sum([0.1, 0.2]) != 0.3
    assert somar([0.1, 0.2]) == 0.3
    assert somar([0.1] * 10) == 1.0
    assert somar([33.34, 33.33, 33.33]) == 100.0
    assert somar([1000.01, -0.01, None]) == 1000.0
    assert somar([]) == 0.0
    assert centavos(0.29) == 29 and centavos(10.01) == 1001 and centavos(-2.675) == -268
    with pytest.raises(ValueError):
        dec(float("nan"))


@pytest.mark.parametrize("metodo,rota,corpo", [
    ("POST", "/commitments", '{"description":"x","category_id":%(cat)d,"amount":NaN,"first_due":"2026-10-20"}'),
    ("POST", "/provisions", '{"amount":NaN,"created_on":"2026-10-10"}'),
    ("PUT", "/budgets", '{"category_id":%(cat)d,"year":2026,"month":10,"amount":NaN}'),
    ("PUT", "/assets/snapshots", '{"asset_id":%(ativo)d,"year":2026,"month":10,"value":Infinity}'),
    ("POST", "/scenarios/%(cenario)d/items", '{"kind":"saida","description":"x","amount":NaN,"date":"2026-10-20"}'),
    ("POST", "/planning/simulate", '{"year":2026,"month":10,"extras":[{"kind":"saida","description":"x","amount":NaN,"date":"2026-10-20"}]}'),
    ("POST", "/investments/plans", '{"type":"contribution","amount":NaN,"date":"2026-10-20"}'),
    ("POST", "/investments/movements", '{"asset_id":%(ativo)d,"type":"contribution","amount":NaN,"date":"2026-10-06"}'),
])
def test_entrada_de_dinheiro_recusa_nan_e_infinito(m, metodo, rota, corpo):
    """NaN passava por todo `<= 0` (nan <= 0 é False) e chegava ao banco."""
    ids = {
        "cat": m.categoria("Casa"),
        "ativo": m.c.post("/assets", json={"name": "Caixinha", "asset_class": "fixed_income"}).json()["id"],
        "cenario": m.c.post("/scenarios", json={"name": "Teste"}).json()["id"],
    }
    r = _json_cru(m, metodo, rota % ids, corpo % ids)
    assert r.status_code == 422, (rota, r.status_code, r.text)


def test_saldo_informado_usa_a_mesma_regra_do_lancamento(m):
    """Antes: saldo 2.675 virava 2.67 (round) e lançamento 2.675 virava 2.68."""
    conta = m.c.post("/accounts", json={"name": "Banco", "type": "checking"}).json()["id"]
    r = m.c.post(f"/accounts/{conta}/snapshots", json={"balance": 2.675, "observed_at": "2026-10-10T09:00:00-03:00"})
    assert r.status_code == 200, r.text
    assert m.c.get(f"/accounts/{conta}").json()["balance"] == 2.68
    r = _json_cru(m, "POST", f"/accounts/{conta}/snapshots", '{"balance":NaN}')
    assert r.status_code == 422


def test_movimento_de_investimento_e_lancamento_arredondam_igual(m):
    """O movimento usava round() (2.675 -> 2.67) e o lançamento em_centavos (2.68):
    ligar os dois dava 400 por "valores diferentes"."""
    ativo = m.c.post("/assets", json={"name": "Caixinha", "asset_class": "fixed_income"}).json()["id"]
    cat = m.categoria("Caixinha", "investment")
    lanc = m.lancar(cat, D(2026, 10, 6), pago=2.675, descricao="Aporte")
    assert lanc["amount_paid"] == 2.68
    r = m.c.post("/investments/movements", json={
        "asset_id": ativo, "type": "contribution", "amount": 2.675, "date": "2026-10-06",
        "transaction_id": lanc["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["amount"] == 2.68


def test_hipotese_de_simulacao_entra_ao_centavo(m):
    m.conta("Banco", 1000.0)
    r = m.c.post("/planning/simulate", json={"year": 2026, "month": 10, "extras": [
        {"kind": "saida", "description": "TV", "amount": 0.125, "date": "2026-10-20"}]})
    assert r.status_code == 200, r.text
    assert r.json()["sobra"]["confirmed"] == 999.87  # 1000 − 0,13


# ---------- Etapa 2: somas exatas onde se agrega ----------

@pytest.mark.parametrize("total,n,esperado", [
    (100.0, 3, [33.34, 33.33, 33.33]),
    (0.10, 3, [0.04, 0.03, 0.03]),
    (1000.01, 7, None),
    (0.01, 2, [0.01, 0.0]),
])
def test_parcelas_gravadas_somam_o_total_da_compra(m, total, n, esperado):
    cat = m.categoria("Casa")
    compra = m.comprar(m.cartao(), cat, total, D(2026, 10, 5), parcelas=n)
    linhas = [t for t in m.c.get("/transactions").json() if t["purchase_id"] == compra["id"]]
    valores = [t["amount_paid"] if t["amount_paid"] is not None else t["amount_planned"]
               for t in sorted(linhas, key=lambda t: t["installment_no"])]
    assert len(valores) == n
    assert somar(valores) == total
    assert sum(centavos(v) for v in valores) == centavos(total)
    assert compra["installment_amounts"] == valores
    if esperado is not None:
        assert valores == esperado


def test_total_da_fatura_e_exato_na_origem_e_igual_no_resumo_e_no_detalhe(m, session, dono):
    """A soma do SQL em float entrega 0,10 + 0,20 = 0.30000000000000004 a
    `totais()`. O JSON nunca mostrou isso (o `montar` arredonda na saída e o
    status compara com tolerância); agora o valor já sai exato da origem, e
    quem o usar cru (restante, comparação com pagamento) recebe 0,30."""
    from app.faturas import totais
    cat = m.categoria("Casa")
    cartao = m.cartao(fecha=25, vence=2)
    assert 0.1 + 0.2 == 0.30000000000000004  # o que a soma em float entregava
    for valor in (0.1, 0.2):
        m.comprar(cartao, cat, valor, D(2026, 10, 5))
    resumo = m.c.get("/invoices/summary?year=2026&month=11").json()
    fatura = next(f for c in resumo["cards"] for f in (c["current"], c["next"]) if f and f["total"])
    assert json.dumps(fatura["total"]) == "0.3"
    detalhe = m.c.get(f"/invoices/{fatura['id']}").json()
    assert detalhe["total"] == fatura["total"] == 0.3
    total_cru, pago, qtd = totais(session, dono)[fatura["id"]]
    assert (repr(total_cru), pago, qtd) == ("0.3", 0.0, 2)


def test_conferencia_compara_em_centavos_e_nao_depende_da_magnitude():
    """|0,30 − 0,29| em float é 0.010000000000000009 e não passava; |10,01 − 10,00| passava."""
    assert _pontos_de_valor(0.29, 0.30)[0] == 3.0
    assert _pontos_de_valor(10.00, 10.01)[0] == 3.0
    assert _pontos_de_valor(1000.00, -1000.01)[0] == 3.0
    assert _pontos_de_valor(10.00, 10.02)[0] < 3.0


def test_patrimonio_e_orcamento_saem_ao_centavo_no_json(m):
    for nome in ("A", "B", "C"):
        m.conta(nome, 0.1, classe="fixed_income")
    resumo = m.c.get("/assets/summary?year=2026&month=10").json()
    assert resumo["assets"] == 0.3 and resumo["net_worth"] == 0.3
    assert resumo["by_class"]["fixed_income"]["value"] == 0.3
    cat_a, cat_b = m.categoria("A"), m.categoria("B")
    for cat, valor in ((cat_a, 0.1), (cat_b, 0.2)):
        assert m.c.put("/budgets", json={"category_id": cat, "year": 2026, "month": 10, "amount": valor}).status_code == 200
    totais = m.c.get("/budgets/summary?year=2026&month=10").json()["totals"]["expense"]
    assert totais["budgeted"] == 0.3


def test_sobra_com_centavos_igual_nas_duas_telas_e_exata(m):
    """Consistência entre telas com valores que o float soma mal."""
    conta = m.c.post("/accounts", json={"name": "Banco", "type": "checking"}).json()["id"]
    m.c.post(f"/accounts/{conta}/snapshots", json={"balance": 1000.01, "observed_at": "2026-10-10T09:00:00-03:00"})
    salario = m.categoria("Salário", "income")
    casa = m.categoria("Casa")
    m.compromisso(salario, 0.1, D(2026, 10, 20), descricao="Entrada 1")
    m.compromisso(salario, 0.2, D(2026, 10, 21), descricao="Entrada 2")
    for i, valor in enumerate((33.33, 33.33, 33.34)):
        m.compromisso(casa, valor, D(2026, 10, 15 + i), descricao=f"Conta {i}")
    m.compromisso(casa, 0.07, D(2026, 10, 25), descricao="Estimado", confirmed=False)
    meu = m.c.get("/months/summary?year=2026&month=10").json()
    plan = m.c.get("/planning/month?year=2026&month=10").json()
    assert meu["sobra"] == plan["sobra"]
    s = plan["sobra"]
    assert s["confirmed"] == 900.31  # 1000,01 + 0,30 − 100,00
    assert s["pending_impact"] == -0.07
    assert s["estimated"] == 900.24
    assert json.dumps([s["confirmed"], s["estimated"]]) == "[900.31, 900.24]"


def test_conferencia_ignora_fatura_sem_valor_informado(m):
    """Fatura criada sem valor ("informar depois") tem total None. A comparação
    fazia `None - pago`: criar ou listar um item de saída do mês dava 500."""
    cartao = m.cartao(fecha=25, vence=2)
    r = m.c.post("/invoices", json={"card_id": cartao, "year": 2026, "month": 10})
    assert r.status_code == 200 and r.json()["total"] is None, r.text
    r = m.c.post("/reconciliation", json={"year": 2026, "month": 10, "description": "Fatura do cartão",
                                          "amount": 300.0, "kind": "saida"})
    assert r.status_code == 200, r.text
    lista = m.c.get("/reconciliation?year=2026&month=10")
    assert lista.status_code == 200, lista.text
    [item] = lista.json()["items"]
    assert [c for c in item["candidates"] if c["kind"] == "fatura"] == []
