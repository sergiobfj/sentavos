"""Regras financeiras que a auditoria de dezembro/2026 encontrou quebradas.

Cada teste reproduz o caso como foi achado (valores conhecidos, conta à mão) e
falharia contra o código anterior:

  - valor monetário na entrada: centavo com arredondamento de pessoa, nada de
    Infinity/NaN, teto;
  - compra prevista paga antes de confirmada nunca virava gasto (409 ao confirmar);
  - pagamento de fatura e baixa de compromisso com data futura contavam como
    dinheiro que já saiu;
  - baixa de compromisso podia perder o valor pago e continuar "paga";
  - reconciliar criava o pagamento sem a conta de origem: o dinheiro "voltava";
  - apagar lançamento com reserva ligada dava 500;
  - campo obrigatório nulo numa edição dava 500.

"Hoje" é fixo (10/10/2026) para nada aqui envelhecer com o calendário.
"""

import datetime as dt

import pytest

from app.models import Provision
from app.tests.apoio_planejamento import HOJE, Montagem


@pytest.fixture(autouse=True)
def hoje_fixo(monkeypatch):
    monkeypatch.setattr("app.planejamento.hoje", lambda: HOJE)
    monkeypatch.setattr("app.rotas_cartao.hoje", lambda: HOJE)
    monkeypatch.setattr("app.dominio.tempo.hoje_local", lambda: HOJE)


def _lancar(client, categoria_id, **campos):
    corpo = {"date": "2026-10-05", "description": "Teste", "category_id": categoria_id,
             "payment_method": "cash", **campos}
    return client.post("/transactions", json=corpo)


# ---------- Dinheiro na entrada ----------


def test_valor_arredonda_ao_centavo_como_uma_pessoa(client):
    m = Montagem(client)
    cat = m.categoria("Mercado")
    # round() do Python daria 1.00 (1.005 é 1.00499… em binário) e 2.67.
    assert _lancar(client, cat, amount_paid=1.005).json()["amount_paid"] == 1.01
    assert _lancar(client, cat, amount_paid=2.675).json()["amount_paid"] == 2.68


@pytest.mark.parametrize("valor", [float("inf"), float("-inf"), float("nan"), 1e12])
def test_valor_infinito_ou_absurdo_e_recusado_sem_gravar(client, valor):
    m = Montagem(client)
    cat = m.categoria("Mercado")
    antes = m.quantos_lancamentos()
    # O httpx não serializa Infinity/NaN; o servidor aceita esses literais no
    # JSON (json.loads), então o corpo vai cru, como um cliente qualquer mandaria.
    numero = {float("inf"): "Infinity", float("-inf"): "-Infinity"}.get(valor, "NaN" if valor != valor else repr(valor))
    corpo = ('{"date": "2026-10-05", "description": "Teste", "category_id": %d, '
             '"payment_method": "cash", "amount_paid": %s}' % (cat, numero))
    r = client.post("/transactions", content=corpo, headers={"Content-Type": "application/json"})
    assert r.status_code == 422, r.text
    assert m.quantos_lancamentos() == antes
    # O mês continua legível (antes: a linha gravada derrubava o relatório com 500).
    assert client.get("/reports/monthly", params={"from": "2026-10", "to": "2026-10"}).status_code == 200


def test_edicao_com_campo_obrigatorio_vazio_e_400_nao_500(client):
    m = Montagem(client)
    cat = m.categoria("Mercado")
    tid = _lancar(client, cat, amount_paid=10).json()["id"]
    for campo in ("description", "date", "category_id"):
        r = client.patch(f"/transactions/{tid}", json={campo: None})
        assert r.status_code == 400, (campo, r.text)


# ---------- Cartão ----------


def _cartao_e_compra(client, planned: bool, valor: float = 300.0):
    m = Montagem(client)
    cat = m.categoria("Eletrônicos")
    card = m.cartao()  # fecha 25, vence 2
    r = client.post("/purchases", json={
        "card_id": card, "category_id": cat, "description": "Fone", "total_amount": valor,
        "installments": 1, "purchase_date": "2026-09-10", "planned": planned,
    })
    assert r.status_code == 200, r.text
    compra = r.json()
    fatura = next(f for f in client.get("/invoices").json()
                  if (f["year"], f["month"]) == (2026, 10))
    return m, compra, fatura


def _gasto_de_setembro(client) -> float:
    linhas = client.get("/transactions", params={"year": 2026, "month": 9}).json()
    return round(sum(t["amount_paid"] or 0 for t in linhas), 2)


def test_compra_prevista_paga_antes_de_confirmar_ainda_vira_gasto(client):
    _, compra, fatura = _cartao_e_compra(client, planned=True)
    assert _gasto_de_setembro(client) == 0  # previsto não é gasto

    pago = client.post(f"/invoices/{fatura['id']}/payments", json={"date": "2026-10-02", "amount": 300})
    assert pago.status_code == 200, pago.text

    r = client.patch(f"/purchases/{compra['id']}", json={"planned": False})
    assert r.status_code == 200, r.text
    assert _gasto_de_setembro(client) == 300  # agora é gasto, uma vez só
    # A fatura não muda: já somava o previsto, e continua paga.
    depois = client.get(f"/invoices/{fatura['id']}").json()
    assert (depois["total"], depois["paid"], depois["status"]) == (300, 300, "paga")


def test_compra_realizada_e_paga_nao_volta_a_ser_prevista(client):
    _, compra, fatura = _cartao_e_compra(client, planned=False)
    client.post(f"/invoices/{fatura['id']}/payments", json={"date": "2026-10-02", "amount": 300})
    r = client.patch(f"/purchases/{compra['id']}", json={"planned": True})
    assert r.status_code == 409, r.text
    assert _gasto_de_setembro(client) == 300


def test_pagamento_de_fatura_com_data_futura_e_recusado(client):
    _, _, fatura = _cartao_e_compra(client, planned=False)
    amanha = (HOJE + dt.timedelta(days=1)).isoformat()
    r = client.post(f"/invoices/{fatura['id']}/payments", json={"date": amanha, "amount": 300})
    assert r.status_code == 400, r.text
    assert client.get(f"/invoices/{fatura['id']}").json()["paid"] == 0


def test_compra_com_campo_obrigatorio_vazio_e_400(client):
    _, compra, _ = _cartao_e_compra(client, planned=False)
    for campo in ("total_amount", "installments", "purchase_date"):
        r = client.patch(f"/purchases/{compra['id']}", json={campo: None})
        assert r.status_code == 400, (campo, r.text)


def test_reconciliar_leva_a_conta_de_origem_do_lancamento(client):
    m = Montagem(client)
    gasto = m.categoria("Mercado")
    antiga = m.categoria("Fatura do cartão")
    conta = client.post("/accounts", json={"name": "Banco", "type": "checking"}).json()
    snap = client.post(f"/accounts/{conta['id']}/snapshots",
                       json={"balance": 1000, "observed_at": "2026-10-01T09:00:00-03:00"})
    assert snap.status_code == 200, snap.text

    card = m.cartao()
    client.post("/purchases", json={"card_id": card, "category_id": gasto, "description": "Compra",
                                    "total_amount": 100, "installments": 1, "purchase_date": "2026-09-10"})
    fatura = next(f for f in client.get("/invoices").json()
                  if (f["year"], f["month"]) == (2026, 10))
    # O jeito antigo: a fatura lançada como despesa à vista, saindo da conta.
    velho = _lancar(client, antiga, date="2026-10-02", amount_paid=100, account_id=conta["id"],
                    occurred_at="2026-10-02T10:00:00-03:00").json()

    def saldo():
        return next(c for c in client.get("/accounts/summary").json()["accounts"] if c["id"] == conta["id"])["balance"]

    assert saldo() == 900
    r = client.post(f"/invoices/{fatura['id']}/reconciliar", json={"transaction_id": velho["id"]})
    assert r.status_code == 200, r.text
    assert saldo() == 900  # antes da correção: voltava a 1000
    assert client.get("/accounts/summary").json()["unassigned_movements"] == 0


# ---------- Compromisso ----------


def test_baixa_nao_perde_o_valor_pago_e_continua_paga(client):
    m = Montagem(client)
    cat = m.categoria("Internet")
    c = m.compromisso(cat, 100, dt.date(2026, 10, 5), descricao="Internet")
    pago = m.pagar(c["id"], 1, data=dt.date(2026, 10, 5))
    assert pago.status_code == 200, pago.text
    tid = next(t["id"] for t in client.get("/transactions", params={"year": 2026, "month": 10}).json()
               if t["commitment_id"] == c["id"])

    r = client.patch(f"/transactions/{tid}", json={"amount_paid": None})
    assert r.status_code == 409, r.text
    # Desfazer o pagamento continua possível, pelo caminho que devolve a parcela.
    assert client.delete(f"/transactions/{tid}").status_code == 200
    item = next(i for i in m.mes(2026, 10)["months"][0]["items"] if i.get("commitment_id") == c["id"])
    assert item["remaining"] == 100


def test_baixa_com_data_futura_e_recusada(client):
    m = Montagem(client)
    cat = m.categoria("Aluguel")
    c = m.compromisso(cat, 1000, dt.date(2026, 10, 20), descricao="Aluguel")
    r = m.pagar(c["id"], 1, data=dt.date(2026, 10, 20))  # agendado, ainda não saiu
    assert r.status_code == 400, r.text
    assert m.quantos_lancamentos() == 0


# ---------- Exclusão ----------


def test_apagar_lancamento_com_reserva_ligada_e_409_nao_500(client, session, dono):
    m = Montagem(client)
    cat = m.categoria("Dentista")
    tid = _lancar(client, cat, amount_planned=113, date="2026-10-09").json()["id"]
    session.add(Provision(user_id=dono.id, description="Dentista", amount=113,
                          created_on=dt.date(2026, 10, 9), transaction_id=tid))
    session.commit()

    r = client.delete(f"/transactions/{tid}")
    assert r.status_code == 409, r.text
    assert "Dentista" in r.json()["detail"]
