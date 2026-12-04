"""Faturas em Decimal (etapa 4 de docs/precisao-monetaria.md).

As regras que não podem mudar, e que cada teste aqui confere em centavos exatos:
- compra no cartão é GASTO, não saída de caixa; o pagamento da fatura é SAÍDA,
  sem contar o gasto de novo;
- parcelas somam exatamente o total da compra (a sobra vai na 1ª);
- pagamento parcial preserva o restante ao centavo;
- prevista não é paga; confirmação, pagamento e reconciliação não duplicam nada;
- reconciliação não devolve nem duplica dinheiro na conta.

Os números são lidos do TEXTO do JSON como Decimal (`parse_float=Decimal`):
"1.67" e não "1.6700000000000002" — é o que o frontend recebe.
"""

import datetime as dt
import json
from decimal import Decimal

import pytest
from sqlmodel import select

from app.cartao import dividir_em_parcelas, parcelas_exatas
from app.dominio.dinheiro import ao_centavo
from app.faturas import status_de
from app.models import (Finalidade, Invoice, InvoicePayment, InvoiceStatementItem, InvoiceStatus, Purchase,
                        Transaction)
from app.tests.apoio_planejamento import Montagem

HOJE = dt.date(2026, 10, 10)
AGORA = dt.datetime(2026, 10, 10, 15, tzinfo=dt.timezone.utc)  # 12h em Brasília
BRT = dt.timezone(dt.timedelta(hours=-3))
ONTEM_9H = dt.datetime(2026, 10, 9, 9, 0, tzinfo=BRT)
# Cartão que fecha dia 25 e vence dia 2:
SET = dt.date(2026, 9, 10)  # fatura que venceu em 02/10 (vencida hoje)
OUT = dt.date(2026, 10, 5)  # fatura que vence em 02/11 (aberta)


@pytest.fixture
def m(client, monkeypatch):
    monkeypatch.setattr("app.planejamento.hoje", lambda: HOJE)
    monkeypatch.setattr("app.dominio.tempo.agora", lambda: AGORA)
    monkeypatch.setattr("app.dominio.tempo.hoje_local", lambda: HOJE)
    monkeypatch.setattr("app.dominio.contas.agora", lambda: AGORA)
    monkeypatch.setattr("app.rotas_cartao.hoje", lambda: HOJE)
    return Montagem(client)


# ---------- apoio ----------

def D(valor) -> Decimal:
    return Decimal(str(valor))


def exato(resposta, *caminho):
    """O número como veio no texto do JSON, em Decimal (sem passar por float)."""
    assert resposta.status_code == 200, resposta.text
    corpo = json.loads(resposta.text, parse_float=Decimal)
    for chave in caminho:
        corpo = corpo[chave]
    return corpo


def montar_cartao(m):
    return m.categoria("Mercado"), m.cartao("Nubank")


def fatura_da(session, compra: dict, parcela: int = 1) -> int:
    t = session.exec(select(Transaction).where(Transaction.purchase_id == compra["id"],
                                               Transaction.installment_no == parcela)).one()
    return t.invoice_id


def fatura(m, invoice_id) -> dict:
    return exato(m.c.get(f"/invoices/{invoice_id}"))


def pagar(m, invoice_id, valor, data=HOJE, conta=None):
    corpo = {"amount": valor, "date": data.isoformat()}
    if conta is not None:
        corpo["account_id"] = conta
    return m.c.post(f"/invoices/{invoice_id}/payments", json=corpo)


def conta_com_saldo(m, valor) -> int:
    r = m.c.post("/accounts", json={"name": "Banco", "type": "checking"})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    r = m.c.post(f"/accounts/{cid}/snapshots", json={"balance": valor, "observed_at": ONTEM_9H.isoformat()})
    assert r.status_code == 200, r.text
    return cid


def saldo_da(m, cid) -> Decimal:
    return exato(m.c.get(f"/accounts/{cid}"), "balance")


def caixa(m, ano=2026, mes=10) -> dict:
    return exato(m.c.get(f"/budgets/summary?year={ano}&month={mes}"), "caixa")


def parcelas_no_banco(session, compra: dict) -> list[Transaction]:
    session.expire_all()
    return session.exec(select(Transaction).where(Transaction.purchase_id == compra["id"])
                        .order_by(Transaction.installment_no)).all()


# ---------- compra à vista e parcelada ----------

def test_compra_a_vista_no_cartao_e_gasto_e_nao_saida_de_caixa(m, session):
    cid = conta_com_saldo(m, 1000.00)
    cat, card = montar_cartao(m)
    compra = m.comprar(card, cat, 123.45, OUT)
    f = fatura(m, fatura_da(session, compra))

    assert (f["total"], f["paid"], f["remaining"], f["status"], f["item_count"]) == (
        D("123.45"), D("0.0"), D("123.45"), "aberta", 1)
    assert f["items"][0]["amount"] == D("123.45") and f["items"][0]["installment_no"] is None
    c = caixa(m)
    assert c["no_cartao"] == D("123.45") and c["faturas_pagas"] == D("0.0")
    # Gasto agora, saída de caixa depois: a conta não se mexe com a compra.
    assert saldo_da(m, cid) == D("1000.0")
    [t] = parcelas_no_banco(session, compra)
    assert (D(t.amount_paid), t.amount_planned, t.payment_method.value, t.account_id) == (
        D("123.45"), None, "credit", None)


def test_compra_parcelada_espalha_parcelas_que_somam_o_total(m, session):
    cat, card = montar_cartao(m)
    compra = m.comprar(card, cat, 1000.01, SET, parcelas=7)
    lida = exato(m.c.get(f"/purchases/{compra['id']}"))

    assert lida["total_amount"] == D("1000.01")
    assert lida["installment_amounts"] == [D("142.91")] + [D("142.85")] * 6
    assert sum(lida["installment_amounts"]) == D("1000.01")
    gravadas = parcelas_no_banco(session, compra)
    assert [t.installment_no for t in gravadas] == list(range(1, 8))
    assert sum(D(t.amount_paid) for t in gravadas) == D("1000.01")
    # Uma parcela por fatura, cada fatura com o valor exato da sua parcela.
    faturas = [fatura(m, t.invoice_id) for t in gravadas]
    assert len({f["id"] for f in faturas}) == 7
    assert [f["total"] for f in faturas] == lida["installment_amounts"]
    assert sum(f["total"] for f in faturas) == D("1000.01")


@pytest.mark.parametrize("total, n, primeira, demais", [
    ("100", 3, "33.34", "33.33"),
    ("0.10", 3, "0.04", "0.03"),
    ("0.01", 2, "0.01", "0.00"),
    ("1000.01", 7, "142.91", "142.85"),
    ("10.00", 12, "0.87", "0.83"),
    ("999999999.99", 12, "83333333.36", "83333333.33"),
])
def test_divisao_em_centavos_soma_exatamente_o_total(total, n, primeira, demais):
    partes = parcelas_exatas(Decimal(total), n)
    assert partes == [Decimal(primeira)] + [Decimal(demais)] * (n - 1)
    assert sum(partes) == Decimal(total)
    assert all(p.as_tuple().exponent >= -2 for p in partes)
    # A versão float é a mesma, valor a valor (é o que se grava e o que a API devolve).
    assert dividir_em_parcelas(float(total), n) == [float(p) for p in partes]


@pytest.mark.parametrize("total, n", [(100, 3), (0.10, 3), (1000.01, 7), (49.99, 4), (12345.67, 10)])
def test_parcelas_gravadas_e_mostradas_fecham_com_a_compra(m, session, total, n):
    cat, card = montar_cartao(m)
    compra = m.comprar(card, cat, total, OUT, parcelas=n)
    lida = exato(m.c.get(f"/purchases/{compra['id']}"))
    gravadas = parcelas_no_banco(session, compra)
    assert sum(lida["installment_amounts"]) == D(total) == lida["total_amount"]
    assert sum(D(t.amount_paid) for t in gravadas) == D(total)
    assert [D(t.amount_paid) for t in gravadas] == lida["installment_amounts"]


# ---------- várias compras na mesma fatura ----------

def test_fatura_com_varias_compras_soma_exata_em_todas_as_telas(m, session):
    cat, card = montar_cartao(m)
    compras = [m.comprar(card, cat, 0.10, OUT) for _ in range(10)]
    compras += [m.comprar(card, cat, 0.20, OUT) for _ in range(3)]
    compras.append(m.comprar(card, cat, 0.07, OUT))
    inv = fatura_da(session, compras[0])
    assert {fatura_da(session, c) for c in compras} == {inv}

    f = fatura(m, inv)
    assert f["total"] == f["items_total"] == f["remaining"] == D("1.67")
    assert sum(i["amount"] for i in f["items"]) == D("1.67") and f["item_count"] == 14
    resumo = exato(m.c.get("/invoices/summary?year=2026&month=11"))
    assert resumo["cards"][0]["current"]["total"] == resumo["due_this_month"] == resumo["open_total"] == D("1.67")
    assert next(x for x in exato(m.c.get("/invoices")) if x["id"] == inv)["total"] == D("1.67")
    c = caixa(m, 2026, 11)
    assert c["faturas_do_mes"] == c["faturas_em_aberto"] == D("1.67")
    assert "1.6700000000000002" not in m.c.get(f"/invoices/{inv}").text


# ---------- pagamentos ----------

def test_pagamento_integral_quita_e_recusa_um_centavo_a_mais(m, session):
    cat, card = montar_cartao(m)
    inv = fatura_da(session, m.comprar(card, cat, 250.75, SET))
    assert fatura(m, inv)["status"] == "atrasada"

    demais = pagar(m, inv, 250.76)
    assert demais.status_code == 400 and "R$ 250.75 a pagar" in demais.json()["detail"]
    f = exato(pagar(m, inv, 250.75))
    assert (f["status"], f["paid"], f["remaining"]) == ("paga", D("250.75"), D("0.0"))
    assert pagar(m, inv, 0.01).status_code == 400
    assert len(session.exec(select(InvoicePayment)).all()) == 1


def test_pagamento_parcial_preserva_o_restante_ao_centavo(m, session):
    cat, card = montar_cartao(m)
    inv = fatura_da(session, m.comprar(card, cat, 100.00, OUT))
    for esperado in ("66.67", "33.34", "0.01"):
        f = exato(pagar(m, inv, 33.33))
        assert f["remaining"] == D(esperado)
    assert (f["status"], f["paid"]) == ("parcial", D("99.99"))
    assert pagar(m, inv, 0.02).status_code == 400       # um centavo a mais que o restante
    f = exato(pagar(m, inv, 0.01))
    assert (f["status"], f["paid"], f["remaining"]) == ("paga", D("100.0"), D("0.0"))

    outra = fatura_da(session, m.comprar(m.cartao("Outro"), cat, 50.00, OUT))
    f = exato(pagar(m, outra, 0.01))
    assert (f["status"], f["paid"], f["remaining"]) == ("parcial", D("0.01"), D("49.99"))


def test_pagamento_sai_da_conta_uma_vez_e_nao_conta_o_gasto_de_novo(m, session):
    cid = conta_com_saldo(m, 1000.00)
    cat, card = montar_cartao(m)
    inv = fatura_da(session, m.comprar(card, cat, 300.30, SET))
    gasto_set = caixa(m, 2026, 9)["gasto_total"]
    assert gasto_set == D("300.3")

    f = exato(pagar(m, inv, 300.30, conta=cid))
    assert f["status"] == "paga"
    assert saldo_da(m, cid) == D("699.7")
    movimentos = exato(m.c.get(f"/accounts/{cid}/movimentos?limite=500"))
    assert [x["amount"] for x in movimentos] == [D("-300.3")]
    c = caixa(m)
    assert c["faturas_pagas"] == D("300.3") and c["gasto_total"] == D("0.0")
    assert caixa(m, 2026, 9)["gasto_total"] == gasto_set  # o gasto continua no mês da compra, uma vez

    # Desfazer o pagamento devolve o dinheiro e a fatura volta a dever.
    pagamento = session.exec(select(InvoicePayment)).one()
    assert m.c.delete(f"/invoice_payments/{pagamento.id}").status_code == 200
    assert saldo_da(m, cid) == D("1000.0")
    assert caixa(m)["faturas_pagas"] == D("0.0")
    f = fatura(m, inv)
    assert (f["status"], f["paid"], f["remaining"]) == ("atrasada", D("0.0"), D("300.3"))


# ---------- reconciliação ----------

def test_reconciliacao_troca_a_despesa_antiga_pelo_pagamento_sem_mexer_no_saldo(m, session):
    cid = conta_com_saldo(m, 1000.00)
    cat, card = montar_cartao(m)
    inv = fatura_da(session, m.comprar(card, cat, 80.08, SET))
    jeito_antigo = m.categoria("Fatura do cartão")
    r = m.c.post("/transactions", json={"date": HOJE.isoformat(), "description": "Fatura Nubank",
                                        "amount_paid": 80.08, "category_id": jeito_antigo,
                                        "payment_method": "cash", "account_id": cid})
    assert r.status_code == 200, r.text
    antigo = r.json()["id"]
    assert saldo_da(m, cid) == D("919.92")
    assert caixa(m)["gasto_total"] == D("80.08")  # a despesa antiga conta como gasto

    candidatos = exato(m.c.get(f"/invoices/{inv}/candidatos-a-pagamento"))
    assert candidatos[0]["id"] == antigo and candidatos[0]["amount"] == D("80.08")

    f = exato(m.c.post(f"/invoices/{inv}/reconciliar", json={"transaction_id": antigo}))
    assert (f["status"], f["paid"], f["remaining"]) == ("paga", D("80.08"), D("0.0"))
    # O dinheiro saiu UMA vez: o saldo não volta nem desce de novo.
    assert saldo_da(m, cid) == D("919.92")
    movimentos = exato(m.c.get(f"/accounts/{cid}/movimentos?limite=500"))
    assert [x["amount"] for x in movimentos] == [D("-80.08")]
    c = caixa(m)
    assert c["gasto_total"] == D("0.0") and c["faturas_pagas"] == D("80.08")

    # De novo, com o mesmo lançamento: ele não existe mais, e nada se duplica.
    assert m.c.post(f"/invoices/{inv}/reconciliar", json={"transaction_id": antigo}).status_code == 404
    assert len(session.exec(select(InvoicePayment)).all()) == 1
    assert saldo_da(m, cid) == D("919.92")


def test_reconciliar_valor_antigo_com_fracao_nao_mexe_no_saldo_nem_meio_centavo(m, session):
    """Política monetária única (docs/precisao-monetaria.md, seção 1): cada valor
    vale o seu centavo, também ao ser lido. O lançamento antigo de 80,085 já sai
    da conta como 80,09 (é o que a tela mostra e o que a 0017 guardará), então o
    saldo é 919,91 antes; o pagamento que o substitui grava 80,09 e o saldo
    continua 919,91. Antes da política, a conta somava 80,085 cru e dava 919,92;
    trocar pelo centavo mexia no saldo de quem reconciliava."""
    cid = conta_com_saldo(m, 1000.00)
    cat, card = montar_cartao(m)
    inv = fatura_da(session, m.comprar(card, cat, 80.09, SET))
    r = m.c.post("/transactions", json={"date": HOJE.isoformat(), "description": "Fatura Nubank",
                                        "amount_paid": 80.08, "category_id": m.categoria("Fatura do cartão"),
                                        "payment_method": "cash", "account_id": cid})
    assert r.status_code == 200, r.text
    antigo = session.get(Transaction, r.json()["id"])
    antigo.amount_paid = 80.085  # gravado antes da etapa 1
    session.add(antigo)
    session.commit()
    session.refresh(antigo)
    # SQLite e o double precision da produção (0014) guardam 80,085; o NUMERIC(14,2)
    # da 0017 já guarda 80,09. Pela política, as duas leituras dão o mesmo saldo.
    guardado = D(antigo.amount_paid)
    saldo_antes = saldo_da(m, cid)
    movimentos_antes = exato(m.c.get(f"/accounts/{cid}/movimentos?limite=500"))
    assert saldo_antes == Decimal("1000") - ao_centavo(guardado) == D("919.91")

    f = exato(m.c.post(f"/invoices/{inv}/reconciliar", json={"transaction_id": antigo.id}))
    assert (f["status"], f["paid"], f["remaining"]) == ("paga", D("80.09"), D("0.0"))
    assert saldo_da(m, cid) == saldo_antes
    assert [x["amount"] for x in exato(m.c.get(f"/accounts/{cid}/movimentos?limite=500"))] == \
        [x["amount"] for x in movimentos_antes]
    session.expire_all()
    gravado = session.exec(select(InvoicePayment).where(InvoicePayment.invoice_id == inv)).one()
    assert D(gravado.amount) == D("80.09")  # o valor registrado é o centavo, não 80,085


# ---------- ajustes existentes ----------

def test_total_informado_substitui_os_itens_e_nao_fica_abaixo_do_pago(m, session):
    cat, card = montar_cartao(m)
    inv = fatura_da(session, m.comprar(card, cat, 100.00, OUT))
    f = exato(m.c.patch(f"/invoices/{inv}", json={"total": "120.50"}))
    assert (f["total"], f["remaining"], f["manual"]) == (D("120.5"), D("120.5"), True)
    d = fatura(m, inv)
    assert (d["items_total"], d["discrepancy"]) == (D("100.0"), D("-20.5"))

    assert exato(pagar(m, inv, 50.25))["remaining"] == D("70.25")
    assert m.c.patch(f"/invoices/{inv}", json={"total": "50.24"}).status_code == 409
    assert m.c.patch(f"/invoices/{inv}", json={"total": None}).status_code == 409
    # Três casas: recusado (422), para a pessoa ver o erro em vez de outro valor.
    assert m.c.patch(f"/invoices/{inv}", json={"total": "50.255"}).status_code == 422
    f = exato(m.c.patch(f"/invoices/{inv}", json={"total": "50.25"}))
    assert (f["status"], f["remaining"]) == ("paga", D("0.0"))
    session.expire_all()
    assert session.get(Invoice, inv).manual_total == Decimal("50.25")


def test_credito_na_composicao_observada_abate_ao_centavo(m, session, dono):
    """Estorno lançado pelo banco na fatura (composição observada, valor negativo)."""
    cat, card = montar_cartao(m)
    inv = fatura_da(session, m.comprar(card, cat, 100.00, OUT))
    session.add(InvoiceStatementItem(user_id=dono.id, invoice_id=inv, source_key="estorno-1",
                                     description="Estorno", amount=Decimal("-15.10"),
                                     finalidade=Finalidade.PESSOAL))
    session.add(InvoiceStatementItem(user_id=dono.id, invoice_id=inv, source_key="tarifa-1",
                                     description="Anuidade", amount=Decimal("0.03"),
                                     finalidade=Finalidade.PESSOAL))
    session.commit()
    d = fatura(m, inv)
    assert d["total"] == d["items_total"] == d["remaining"] == D("84.93")
    assert d["item_count"] == 3
    assert [i["amount"] for i in d["statement_items"]] == [D("-15.1"), D("0.03")]
    assert sum(d["responsibility_totals"].values()) == D("84.93")


def test_estorno_depois_de_paga_nao_vira_restante_negativo(m, session, dono):
    """Paga por inteiro e depois o banco credita um estorno: pago > total.
    Fica paga, com restante zero, e o crédito não abate o que outras faturas devem."""
    cat, card = montar_cartao(m)
    inv = fatura_da(session, m.comprar(card, cat, 100.00, OUT))
    outra = fatura_da(session, m.comprar(card, cat, 40.04, SET))
    assert exato(pagar(m, inv, 100.00))["status"] == "paga"
    session.add(InvoiceStatementItem(user_id=dono.id, invoice_id=inv, source_key="estorno-2",
                                     description="Estorno", amount=Decimal("-15.10"),
                                     finalidade=Finalidade.PESSOAL))
    session.commit()
    f = fatura(m, inv)
    assert (f["total"], f["paid"], f["remaining"], f["status"]) == (D("84.9"), D("100.0"), D("0.0"), "paga")
    assert exato(m.c.get("/invoices/summary?year=2026&month=11"), "open_total") == D("40.04")
    assert caixa(m)["faturas_em_aberto"] == D("40.04") == fatura(m, outra)["remaining"]


def test_corte_da_fatura_deixa_itens_e_pagamentos_antigos_no_historico(m, session):
    cat, card = montar_cartao(m)
    inv = fatura_da(session, m.comprar(card, cat, 40.40, SET))
    assert exato(pagar(m, inv, 10.10, data=dt.date(2026, 9, 30)))["remaining"] == D("30.3")
    f = session.get(Invoice, inv)
    f.reset_on, f.manual_total = dt.date(2026, 10, 1), None
    session.add(f)
    session.commit()

    d = fatura(m, inv)
    assert (d["total"], d["paid"], d["status"]) == (None, D("0.0"), "a_preencher")
    assert d["items"] == [] and d["payments"] == []
    f = exato(m.c.patch(f"/invoices/{inv}", json={"total": "55.55"}))
    assert (f["total"], f["paid"], f["remaining"]) == (D("55.55"), D("0.0"), D("55.55"))


def test_editar_e_apagar_compra_refaz_parcelas_sem_duplicar(m, session):
    cat, card = montar_cartao(m)
    compra = m.comprar(card, cat, 100.00, OUT, parcelas=3)
    for valor, n in ((200.02, 3), (200.02, 3), (99.99, 2)):
        r = m.c.patch(f"/purchases/{compra['id']}", json={"total_amount": valor, "installments": n})
        assert r.status_code == 200, r.text
        gravadas = parcelas_no_banco(session, compra)
        assert len(gravadas) == n
        assert sum(D(t.amount_paid) for t in gravadas) == D(valor)
    # A 3ª fatura ficou sem item e sem pagamento: some, em vez de "R$ 0,00".
    assert len(session.exec(select(Invoice)).all()) == 2

    assert m.c.delete(f"/purchases/{compra['id']}").status_code == 200
    session.expire_all()
    assert session.exec(select(Transaction)).all() == [] and session.exec(select(Invoice)).all() == []


# ---------- prevista × confirmada ----------

def test_fatura_prevista_nao_e_paga_e_confirmar_nao_duplica(m, session):
    cid = conta_com_saldo(m, 500.00)
    cat, card = montar_cartao(m)
    r = m.c.post("/purchases", json={"card_id": card, "category_id": cat, "description": "Prevista",
                                     "total_amount": 60.60, "installments": 2,
                                     "purchase_date": OUT.isoformat(), "planned": True})
    assert r.status_code == 200, r.text
    compra = r.json()
    gravadas = parcelas_no_banco(session, compra)
    assert [(D(t.amount_planned), t.amount_paid) for t in gravadas] == [(D("30.3"), None)] * 2
    inv = gravadas[0].invoice_id
    f = fatura(m, inv)
    assert (f["total"], f["paid"], f["status"], f["items"][0]["planned"]) == (D("30.3"), D("0.0"), "aberta", True)
    assert caixa(m)["no_cartao"] == D("0.0") and caixa(m)["faturas_pagas"] == D("0.0")

    for _ in range(2):  # confirmar duas vezes
        assert m.c.patch(f"/purchases/{compra['id']}", json={"planned": False}).status_code == 200
    gravadas = parcelas_no_banco(session, compra)
    assert [(D(t.amount_paid), t.amount_planned) for t in gravadas] == [(D("30.3"), None)] * 2
    f = fatura(m, inv)
    # Confirmar a compra é gasto, não pagamento: a fatura continua devendo tudo.
    assert (f["total"], f["paid"], f["remaining"], f["items"][0]["planned"]) == (
        D("30.3"), D("0.0"), D("30.3"), False)
    assert caixa(m)["no_cartao"] == D("30.3")
    assert session.exec(select(InvoicePayment)).all() == []
    assert saldo_da(m, cid) == D("500.0")


# ---------- frações, limites e entradas inválidas ----------

def test_fracao_de_centavo_na_entrada_segue_a_regra_unica(m, session):
    cat, card = montar_cartao(m)
    compra = m.comprar(card, cat, 10.005, OUT, parcelas=3)
    lida = exato(m.c.get(f"/purchases/{compra['id']}"))
    assert lida["total_amount"] == D("10.01")
    assert lida["installment_amounts"] == [D("3.35"), D("3.33"), D("3.33")]
    inv = fatura_da(session, compra)
    assert exato(pagar(m, inv, 0.005))["paid"] == D("0.01")   # meio centavo para cima
    assert pagar(m, inv, 0.004).status_code == 400            # vira 0,00: não é pagamento
    r = m.c.post("/purchases", json={"card_id": card, "category_id": cat, "description": "x",
                                     "total_amount": 0.004, "installments": 1, "purchase_date": OUT.isoformat()})
    assert r.status_code == 400


def test_valor_antigo_com_fracao_de_centavo_sai_pela_regra_do_banco(m, session):
    """Gravado antes da etapa 1 (ou direto no banco): entra ao centavo, como o
    NUMERIC(14,2) da 0017 o guardaria. O total é a soma do que a fatura mostra."""
    cat, card = montar_cartao(m)
    a = m.comprar(card, cat, 1.00, OUT)
    b = m.comprar(card, cat, 1.00, OUT)
    inv = fatura_da(session, a)
    ta, tb = parcelas_no_banco(session, a)[0], parcelas_no_banco(session, b)[0]
    ta.amount_paid, tb.amount_paid = 2.675, 1.005
    compra = session.get(Purchase, a["id"])
    compra.total_amount = 2.675
    session.add_all([ta, tb, compra])
    for _ in range(2):  # dois pagamentos de 0,125: a fatura mostra 0,13 + 0,13
        session.add(InvoicePayment(user_id=ta.user_id, invoice_id=inv, date=HOJE, amount=0.125))
    session.commit()

    f = fatura(m, inv)
    assert [i["amount"] for i in f["items"]] == [D("2.68"), D("1.01")] or \
        [i["amount"] for i in f["items"]] == [D("1.01"), D("2.68")]
    assert f["total"] == f["items_total"] == D("3.69")
    assert [p["amount"] for p in f["payments"]] == [D("0.13"), D("0.13")]
    assert (f["paid"], f["remaining"]) == (D("0.26"), D("3.43"))  # pago = soma do que se mostra
    lida = exato(m.c.get(f"/purchases/{a['id']}"))
    assert lida["total_amount"] == D("2.68") and lida["installment_amounts"] == [D("2.68")]
    # As outras telas contam do mesmo jeito: pagos do mês, fatura do mês, em aberto.
    assert exato(m.c.get("/invoices/summary?year=2026&month=10"), "paid_this_month") == D("0.26")
    resumo = exato(m.c.get("/invoices/summary?year=2026&month=11"))
    assert (resumo["due_this_month"], resumo["open_total"]) == (D("3.69"), D("3.43"))
    assert caixa(m)["faturas_pagas"] == D("0.26")
    c = caixa(m, 2026, 11)
    assert (c["faturas_do_mes"], c["faturas_em_aberto"]) == (D("3.69"), D("3.43"))
    # E a divisão parte do mesmo centavo (o `round(total*100)` antigo dava 2,67).
    assert dividir_em_parcelas(2.675, 1) == [2.68] and dividir_em_parcelas(1.005, 2) == [0.51, 0.5]


def test_limites_e_entradas_invalidas(m, session):
    cat, card = montar_cartao(m)
    teto = m.comprar(card, cat, 999999999.99, OUT, parcelas=12)
    lida = exato(m.c.get(f"/purchases/{teto['id']}"))
    assert sum(lida["installment_amounts"]) == D("999999999.99")
    assert fatura(m, fatura_da(session, teto))["total"] == D("83333333.36")

    def compra(valor):
        return m.c.post("/purchases", content=(
            '{"card_id": %d, "category_id": %d, "description": "x", "total_amount": %s, '
            '"installments": 1, "purchase_date": "%s"}' % (card, cat, valor, OUT.isoformat())),
            headers={"Content-Type": "application/json"})

    for valor in ("1000000000", "NaN", "Infinity", '"dez"'):
        assert compra(valor).status_code == 422, valor
    assert compra("-5").status_code == 400
    inv = fatura_da(session, m.comprar(card, cat, 10.00, OUT))
    for valor in (0, -1):
        assert pagar(m, inv, valor).status_code == 400
    assert m.c.post(f"/invoices/{inv}/payments", content='{"amount": NaN, "date": "2026-10-10"}',
                    headers={"Content-Type": "application/json"}).status_code == 422
    assert m.c.patch(f"/invoices/{inv}", json={"total": "-1"}).status_code == 422
    assert m.c.patch(f"/invoices/{inv}", json={"total": "1000000000000.00"}).status_code == 422
    # Pagamento no futuro não é pagamento: o dinheiro ainda não saiu.
    assert pagar(m, inv, 1.00, data=HOJE + dt.timedelta(days=1)).status_code == 400
    assert session.exec(select(InvoicePayment)).all() == []


# ---------- idempotência e consistência ----------

def test_nada_se_duplica_por_pagamento_total_manual_ou_fatura_repetida(m, session):
    cat, card = montar_cartao(m)
    inv = fatura_da(session, m.comprar(card, cat, 70.07, OUT))
    assert pagar(m, inv, 70.07).status_code == 200
    assert pagar(m, inv, 70.07).status_code == 400   # o segundo clique não paga de novo
    for _ in range(2):
        assert exato(m.c.patch(f"/invoices/{inv}", json={"total": "70.07"}), "status") == "paga"
    f = session.get(Invoice, inv)
    assert m.c.post("/invoices", json={"card_id": card, "year": f.year, "month": f.month}).status_code == 409
    session.expire_all()
    assert len(session.exec(select(InvoicePayment)).all()) == 1
    assert len(session.exec(select(Invoice)).all()) == 1
    assert len(session.exec(select(Transaction)).all()) == 1


def test_calculado_persistido_e_apresentado_batem_em_todas_as_telas(m, session):
    cat, card = montar_cartao(m)
    compras = [m.comprar(card, cat, v, OUT, parcelas=n) for v, n in ((10.01, 3), (0.1, 1), (0.2, 1), (99.99, 2))]
    inv = fatura_da(session, compras[0])
    exato(pagar(m, inv, 33.33))
    session.expire_all()
    itens = session.exec(select(Transaction).where(Transaction.invoice_id == inv)).all()
    total = sum(D(t.amount_paid) for t in itens)
    pago = sum(D(p.amount) for p in session.exec(select(InvoicePayment)).all())
    assert (total, pago) == (D("53.65"), D("33.33"))  # 3,35 + 0,10 + 0,20 + 50,00; pagos 33,33

    d = fatura(m, inv)
    assert (d["total"], d["paid"], d["remaining"], d["items_total"]) == (total, pago, total - pago, total)
    assert sum(i["amount"] for i in d["items"]) == total
    resumo = exato(m.c.get("/invoices/summary?year=2026&month=11"))
    atual = resumo["cards"][0]["current"]
    assert (atual["total"], atual["paid"], atual["remaining"]) == (total, pago, total - pago)
    assert resumo["due_this_month"] == total
    lista = next(x for x in exato(m.c.get("/invoices")) if x["id"] == inv)
    assert (lista["total"], lista["remaining"]) == (total, total - pago)
    c = caixa(m, 2026, 11)
    assert c["faturas_do_mes"] == total
    # Em aberto soma esta e as parcelas futuras (dez e jan), cada uma exata.
    futuras = sum(D(t.amount_paid) for t in session.exec(select(Transaction)).all()
                  if t.invoice_id != inv)
    assert c["faturas_em_aberto"] == resumo["open_total"] == total - pago + futuras


@pytest.mark.parametrize("total, pago, esperado", [
    (Decimal("0.01"), Decimal("0.01"), InvoiceStatus.PAGA),
    (Decimal("0.01"), Decimal("0"), InvoiceStatus.ABERTA),
    (Decimal("100.00"), Decimal("99.99"), InvoiceStatus.PARCIAL),
    (0.30000000000000004, 0.3, InvoiceStatus.PAGA),      # float com resíduo: compara em centavos
    (Decimal("0"), Decimal("0"), InvoiceStatus.ABERTA),
    (None, Decimal("5"), InvoiceStatus.A_PREENCHER),
    # Valores antigos com fração: o status concorda com o que a tela mostra.
    (0.014, 0.008, InvoiceStatus.PAGA),                  # mostra "pago 0,01 de 0,01"
    (Decimal("10.00"), 0.005, InvoiceStatus.PARCIAL),     # mostra "pago 0,01"
    (Decimal("10.00"), 0.004, InvoiceStatus.ABERTA),      # mostra "pago 0,00"
])
def test_status_compara_centavos_inteiros(total, pago, esperado):
    assert status_de(total, pago, dt.date(2026, 11, 2), HOJE) == esperado
