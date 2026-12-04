"""Sobra do mês: um cálculo só (app/dominio/sobra.py) para Meu mês e Planejamento.

O caso que motivou: no mesmo mês, Meu mês dizia "Vai sobrar R$ 1.548,62" e o
Planejamento "Disponível R$ 1.448,72". A diferença (R$ 99,90) era um
compromisso "Internet" com `confirmed=False` (estimado): o Meu mês o tirava da
conta, o Planejamento o descontava. Agora as duas telas recebem o mesmo objeto:

    confirmada  = só itens confirmados
    a conferir  = efeito dos estimados (entrada +, saída −), à parte
    estimada    = confirmada + a conferir

Cada teste confere as duas rotas uma contra a outra e contra a conta à mão.
"""

import datetime as dt

import pytest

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


def _conta(m, saldo):
    conta = m.c.post("/accounts", json={"name": "Banco", "type": "checking"}).json()["id"]
    r = m.c.post(f"/accounts/{conta}/snapshots", json={"balance": saldo, "observed_at": "2026-10-10T09:00:00-03:00"})
    assert r.status_code == 200, r.text
    return conta


def _duas_telas(m, ano=2026, mes=10):
    meu = m.c.get(f"/months/summary?year={ano}&month={mes}")
    assert meu.status_code == 200, meu.text
    plan = m.c.get(f"/planning/month?year={ano}&month={mes}")
    assert plan.status_code == 200, plan.text
    return meu.json(), plan.json()


def _invariantes(s):
    """O que a tela mostra fecha: linhas = confirmada; itens = a conferir."""
    soma_itens = round(sum(i["amount"] for i in s["pending_items"]) + s["pending_reserved"], 2)
    assert abs(soma_itens - s["pending_impact"]) < 0.005, s
    if s["confirmed"] is not None:
        assert abs(round(sum(l["amount"] for l in s["lines"]), 2) - s["confirmed"]) < 0.005, s["lines"]
        assert abs(round(s["confirmed"] + s["pending_impact"], 2) - s["estimated"]) < 0.005, s


def _mesma_sobra(meu, plan):
    a, b = meu["sobra"], plan["sobra"]
    assert a == b, (a, b)
    _invariantes(a)
    # Compatibilidade: o antigo "Vai sobrar" é a sobra confirmada; o
    # "disponível" do plano é a estimada.
    assert meu["projected"] == a["confirmed"]
    if a["estimated"] is not None:
        assert plan["months"][0]["available"] == a["estimated"]
    return a


def test_sem_item_a_conferir_confirmada_e_estimada_sao_iguais(m):
    _conta(m, 1000)
    salario = m.categoria("Salário", "income")
    aluguel = m.categoria("Aluguel")
    m.compromisso(salario, 3000, D(2026, 10, 20), descricao="Salário")
    m.compromisso(aluguel, 1200, D(2026, 10, 15), descricao="Aluguel")
    s = _mesma_sobra(*_duas_telas(m))
    assert s["confirmed"] == s["estimated"] == 2800.0  # 1000 + 3000 − 1200
    assert s["pending_impact"] == 0 and s["pending_items"] == []
    assert "Há contas a conferir" not in s["reasons"]


def test_saida_estimada_fica_fora_da_confirmada_e_aparece_a_parte(m):
    """O caso dos R$ 99,90, com os valores da auditoria."""
    _conta(m, 1000)
    salario = m.categoria("Salário", "income")
    assinatura = m.categoria("Assinaturas")
    m.compromisso(salario, 648.62, D(2026, 10, 20), descricao="Salário")
    m.compromisso(assinatura, 99.90, D(2026, 10, 15), descricao="Internet", confirmed=False)
    meu, plan = _duas_telas(m)
    s = _mesma_sobra(meu, plan)
    assert s["confirmed"] == 1648.62
    assert s["pending_impact"] == -99.90
    assert s["estimated"] == 1548.72
    [item] = s["pending_items"]
    assert (item["description"], item["direction"], item["amount"]) == ("Internet", "saida", -99.90)
    assert "Há contas a conferir" in s["reasons"]
    # "A pagar" é só o confirmado; "A conferir" mostra o estimado.
    assert meu["to_pay"] == 0 and meu["to_check"] == 99.90


def test_entrada_estimada_nao_entra_na_confirmada_nem_em_a_receber(m):
    """Antes, o Meu mês tirava a saída estimada mas somava a entrada estimada."""
    _conta(m, 100)
    salario = m.categoria("Salário", "income")
    m.compromisso(salario, 720, D(2026, 10, 15), descricao="Adiantamento", confirmed=False)
    meu, plan = _duas_telas(m)
    s = _mesma_sobra(meu, plan)
    assert (s["confirmed"], s["pending_impact"], s["estimated"]) == (100.0, 720.0, 820.0)
    assert meu["to_receive"] == 0
    assert next(l for l in s["lines"] if l["key"] == "income")["amount"] == 0


def test_valores_negativos_continuam_fechando(m):
    _conta(m, 100)
    contas = m.categoria("Contas")
    m.compromisso(contas, 300, D(2026, 10, 12), descricao="Cartão antigo")
    m.compromisso(contas, 50.10, D(2026, 10, 20), descricao="Luz", confirmed=False)
    s = _mesma_sobra(*_duas_telas(m))
    assert (s["confirmed"], s["pending_impact"], s["estimated"]) == (-200.0, -50.10, -250.10)
    linhas = {l["key"]: l["amount"] for l in s["lines"]}
    assert (linhas["opening"], linhas["expense"]) == (100.0, -300.0)


def test_reserva_para_item_estimado_desconta_ate_o_mes_dele(m):
    """Dinheiro separado não está livre, nas duas visões. A reserva de uma
    ocorrência vale até o mês anterior ao vencimento; no mês dele quem
    representa o dinheiro é a própria saída — que, estimada, aparece em
    "a conferir" e não na confirmada."""
    _conta(m, 1000)
    assinatura = m.categoria("Assinaturas")
    c = m.compromisso(assinatura, 99.90, D(2026, 11, 15), parcelas=1, descricao="Internet", confirmed=False)
    m.reservar(99.90, D(2026, 10, 1), cid=c["id"], numero=1, descricao="Internet")
    outubro = _mesma_sobra(*_duas_telas(m, 2026, 10))
    assert outubro["confirmed"] == outubro["estimated"] == 900.10
    assert outubro["pending_impact"] == 0 and outubro["pending_items"] == []
    novembro = _mesma_sobra(*_duas_telas(m, 2026, 11))
    assert (novembro["confirmed"], novembro["pending_impact"], novembro["estimated"]) == (1000.0, -99.90, 900.10)
    assert novembro["pending_reserved"] == 0


def test_mes_futuro_leva_os_estimados_anteriores_pelo_saldo(m):
    _conta(m, 1000)
    assinatura = m.categoria("Assinaturas")
    m.compromisso(assinatura, 99.90, D(2026, 10, 15), descricao="Internet", confirmed=False)
    meu, plan = _duas_telas(m, 2026, 11)
    s = _mesma_sobra(meu, plan)
    assert [i["date"] for i in s["pending_items"]] == ["2026-10-15", "2026-11-15"]
    assert (s["confirmed"], s["pending_impact"], s["estimated"]) == (1000.0, -199.80, 800.20)
    assert next(l for l in s["lines"] if l["key"] == "opening")["label"] == "Começa o mês com"


def test_sem_base_nenhuma_tela_inventa_numero(m):
    assinatura = m.categoria("Assinaturas")
    m.compromisso(assinatura, 99.90, D(2026, 10, 15), descricao="Internet", confirmed=False)
    s = _mesma_sobra(*_duas_telas(m))
    assert s["confirmed"] is None and s["estimated"] is None
    assert s["pending_impact"] == -99.90  # o que falta conferir continua visível
    assert next(l for l in s["lines"] if l["key"] == "opening")["amount"] is None
    assert "Informe o saldo das contas" in s["reasons"]


def test_item_da_conferencia_fica_fora_das_tres_somas(m):
    _conta(m, 1000)
    r = m.c.post("/reconciliation", json={"year": 2026, "month": 10, "kind": "obrigacao",
                                          "description": "Valor a conferir", "amount": 75})
    assert r.status_code == 200, r.text
    meu, plan = _duas_telas(m)
    s = _mesma_sobra(meu, plan)
    assert s["confirmed"] == s["estimated"] == 1000.0
    assert s["review_outside"] == {"count": 1, "amount": 75.0}
    assert meu["to_check"] == 75 and meu["partial"]


def test_simulacao_usa_o_mesmo_calculo(m):
    _conta(m, 1000)
    r = m.c.post("/planning/simulate", json={"year": 2026, "month": 10, "extras": [
        {"kind": "saida", "description": "TV", "amount": 400, "date": "2026-10-20"}]})
    assert r.status_code == 200, r.text
    s = r.json()["sobra"]
    _invariantes(s)
    # Hipótese de cenário é premissa da simulação: entra na confirmada.
    assert (s["confirmed"], s["estimated"]) == (600.0, 600.0)


def test_comparacao_de_simulacao_fala_em_sobra_confirmada(m):
    """A lista de Simulações dizia "nada muda neste mês · R$ 1.448,72 disponível"
    ao lado do herói "R$ 1.548,62 sobra confirmada": mostrava o `available`, que
    inclui o estimado. A comparação agora traz a diferença na sobra confirmada,
    calculada no backend, e a base dela é a mesma sobra das duas telas."""
    _conta(m, 1000)
    salario = m.categoria("Salário", "income")
    assinatura = m.categoria("Assinaturas")
    m.compromisso(salario, 648.62, D(2026, 10, 20), descricao="Salário")
    m.compromisso(assinatura, 99.90, D(2026, 10, 15), descricao="Internet", confirmed=False)
    s = _mesma_sobra(*_duas_telas(m))

    neutro = m.c.post("/scenarios", json={"name": "Freela em novembro"}).json()
    m.c.post(f"/scenarios/{neutro['id']}/items",
             json={"kind": "entrada", "description": "Freela", "amount": 800.0, "date": "2026-11-10"})
    tv = m.c.post("/scenarios", json={"name": "TV"}).json()
    m.c.post(f"/scenarios/{tv['id']}/items",
             json={"kind": "saida", "description": "TV", "amount": 400.0, "date": "2026-10-20"})

    for cenario, efeito in ((neutro, 0.0), (tv, -400.0)):
        r = m.c.get(f"/planning/compare?year=2026&month=10&scenario_id={cenario['id']}")
        assert r.status_code == 200, r.text
        corpo = r.json()
        assert corpo["base"]["confirmed_available"] == s["confirmed"] == 1648.62
        assert corpo["diff"]["confirmed_available"] == efeito
        assert corpo["scenario"]["confirmed_available"] == round(s["confirmed"] + efeito, 2)
        # O estimado continua à parte nos dois lados, sem mudar a diferença.
        assert corpo["diff"]["available"] == efeito
        # E a tela da simulação recebe a mesma sobra pelo /planning/month.
        sim = m.c.get(f"/planning/month?year=2026&month=10&scenario_id={cenario['id']}").json()["sobra"]
        _invariantes(sim)
        assert sim["confirmed"] == corpo["scenario"]["confirmed_available"]
        assert sim["pending_impact"] == -99.90
