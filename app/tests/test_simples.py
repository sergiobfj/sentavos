"""App simples: o começo em um passo e a tela de Início (app/rotas_simples.py).

A rota não tem regra financeira própria; estes testes conferem que o recorte
que ela devolve fecha com o motor: saldo da conta anda com o que se anota,
compra no cartão não mexe no saldo até a fatura ser paga, conta fixa paga sai
do "a pagar", e a sobra é exatamente `saldo - a pagar + a receber`.
"""

import datetime as dt
import json
from decimal import Decimal

import pytest
from sqlmodel import select

from app.models import AccountBalanceSnapshot, Card, Category, Commitment, FinancialAccount

HOJE = dt.date(2026, 12, 4)
BRT = dt.timezone(dt.timedelta(hours=-3))


class Relogio:
    def __init__(self):
        self.agora = dt.datetime(2026, 12, 4, 9, 0, tzinfo=BRT)

    def __call__(self):
        return self.agora.astimezone(dt.timezone.utc)


@pytest.fixture
def relogio(monkeypatch):
    r = Relogio()
    monkeypatch.setattr("app.planejamento.hoje", lambda: HOJE)
    monkeypatch.setattr("app.dominio.tempo.hoje_local", lambda: HOJE)
    monkeypatch.setattr("app.dominio.tempo.agora", r)
    monkeypatch.setattr("app.dominio.contas.agora", r)
    return r


def _comecar(client, **extra):
    corpo = {
        "contas": [{"nome": "Nubank", "saldo": 1000.10}, {"nome": "Carteira", "saldo": 50.20}],
        "cartoes": [{"nome": "Cartão Nubank", "fecha": 25, "vence": 5}],
        "fixas": [
            {"descricao": "Internet", "valor": 99.90, "dia": 15, "tipo": "pagar"},
            {"descricao": "Salário", "valor": 2500, "dia": 20, "tipo": "receber"},
            # Dia que já passou neste mês: começa no mês que vem, não nasce atrasada.
            {"descricao": "Academia", "valor": 120, "dia": 2, "tipo": "pagar"},
        ],
    }
    corpo.update(extra)
    return client.post("/simples/comecar", json=corpo)


def _inicio(client):
    r = client.get("/simples/inicio")
    assert r.status_code == 200, r.text
    return r.json(), json.loads(r.text, parse_float=Decimal)


def _ids(session, dono):
    contas = {c.name: c.id for c in session.exec(select(FinancialAccount).where(FinancialAccount.user_id == dono.id))}
    cats = {c.name: c.id for c in session.exec(select(Category).where(Category.user_id == dono.id))}
    cartao = session.exec(select(Card).where(Card.user_id == dono.id)).first()
    fixas = {c.description: c for c in session.exec(select(Commitment).where(Commitment.user_id == dono.id))}
    return contas, cats, cartao, fixas


def test_antes_de_comecar_a_tela_pede_o_comeco(client, relogio):
    d, _ = _inicio(client)
    assert d["precisa_comecar"] is True
    assert d["saldo"] is None and d["sobra"] is None
    assert d["a_pagar"] == [] and d["a_receber"] == []


def test_comecar_cria_tudo_numa_vez_e_a_conta_fecha(client, session, dono, relogio):
    r = _comecar(client)
    assert r.status_code == 200, r.text
    contas, cats, cartao, fixas = _ids(session, dono)
    assert set(contas) == {"Nubank", "Carteira"}
    assert {"Mercado", "Salário", "Contas da casa", "Outras entradas"} <= set(cats)
    assert (cartao.closing_day, cartao.due_day) == (25, 5)
    assert fixas["Internet"].first_due == dt.date(2026, 12, 15)
    assert fixas["Academia"].first_due == dt.date(2027, 1, 2)
    assert fixas["Salário"].category_id == cats["Salário"]
    snaps = session.exec(select(AccountBalanceSnapshot).where(AccountBalanceSnapshot.user_id == dono.id)).all()
    assert len(snaps) == 2

    relogio.agora += dt.timedelta(hours=1)
    d, exato = _inicio(client)
    assert d["precisa_comecar"] is False
    assert exato["saldo"] == Decimal("1050.30")
    assert [i["descricao"] for i in d["a_pagar"]] == ["Internet"]
    assert [i["descricao"] for i in d["a_receber"]] == ["Salário"]
    assert exato["total_a_pagar"] == Decimal("99.90")
    assert exato["total_a_receber"] == Decimal("2500")
    # A sobra é a conta que a tela mostra, e só ela.
    assert exato["sobra"] == Decimal("1050.30") - Decimal("99.90") + Decimal("2500")
    assert d["a_pagar"][0]["atrasada"] is False and d["a_pagar"][0]["tipo"] == "conta_fixa"


def test_comecar_e_uma_vez_so(client, relogio):
    assert _comecar(client).status_code == 200
    r = _comecar(client)
    assert r.status_code == 409


def test_comecar_sem_conta_e_recusado_e_nao_grava_nada(client, session, dono, relogio):
    r = _comecar(client, contas=[])
    assert r.status_code == 400
    assert session.exec(select(Category).where(Category.user_id == dono.id)).first() is None


def test_conta_repetida_e_recusada(client, relogio):
    r = _comecar(client, contas=[{"nome": "Nubank", "saldo": 1}, {"nome": "nubank", "saldo": 2}])
    assert r.status_code == 400


def test_conta_de_demonstracao_nao_comeca(cliente_de, criar_usuario, relogio):
    demo = criar_usuario("demo@exemplo.com", "Demo", "senha-demo-123456", read_only=True)
    assert _comecar(cliente_de(demo)).status_code == 403


def test_gasto_a_vista_e_cartao_e_fatura_paga(client, session, dono, relogio):
    _comecar(client)
    contas, cats, cartao, _ = _ids(session, dono)
    relogio.agora = dt.datetime(2026, 12, 4, 12, 0, tzinfo=BRT)
    # Em UTC, como o navegador manda (toISOString); o SQLite dos testes não guarda o fuso.
    feito = dt.datetime(2026, 12, 4, 11, 0, tzinfo=BRT).astimezone(dt.timezone.utc).isoformat()

    # Mercado no Pix: sai da conta na hora.
    r = client.post("/transactions", json={
        "date": "2026-12-04", "description": "Mercado", "amount_paid": 0.10, "category_id": cats["Mercado"],
        "payment_method": "cash", "account_id": contas["Nubank"], "occurred_at": feito})
    assert r.status_code == 200, r.text
    client.post("/transactions", json={
        "date": "2026-12-04", "description": "Padaria", "amount_paid": 0.20, "category_id": cats["Mercado"],
        "payment_method": "cash", "account_id": contas["Nubank"], "occurred_at": feito})

    # Compra no cartão em novembro, antes do fechamento: fatura que vence 05/12.
    r = client.post("/purchases", json={
        "card_id": cartao.id, "category_id": cats["Compras"], "description": "Tênis",
        "total_amount": 300, "installments": 3, "purchase_date": "2026-11-20"})
    assert r.status_code == 200, r.text

    d, exato = _inicio(client)
    assert exato["saldo"] == Decimal("1050.00")  # 1050,30 − 0,10 − 0,20; o cartão não mexe no saldo
    fatura = next(i for i in d["a_pagar"] if i["tipo"] == "fatura")
    assert fatura["vence"] == "2026-12-05" and exato["total_a_pagar"] == Decimal("199.90")
    # Gasto do mês: o Pix (0,30) e a parcela de dezembro (100) — competência.
    assert exato["gasto_no_mes"] == Decimal("100.30")

    # Paguei a fatura, da conta Nubank.
    r = client.post(f"/invoices/{fatura['invoice_id']}/payments", json={
        "date": "2026-12-04", "amount": 100, "account_id": contas["Nubank"], "occurred_at": feito})
    assert r.status_code == 200, r.text
    d, exato = _inicio(client)
    assert exato["saldo"] == Decimal("950.00")
    assert all(i["tipo"] != "fatura" for i in d["a_pagar"])
    # Pagar a fatura não é gasto de novo.
    assert exato["gasto_no_mes"] == Decimal("100.30")
    assert exato["sobra"] == Decimal("950.00") - Decimal("99.90") + Decimal("2500")


def test_paguei_a_conta_fixa(client, session, dono, relogio):
    _comecar(client)
    contas, _, _, _ = _ids(session, dono)
    relogio.agora = dt.datetime(2026, 12, 4, 12, 0, tzinfo=BRT)
    d, _ = _inicio(client)
    internet = d["a_pagar"][0]
    r = client.post(f"/commitments/{internet['commitment_id']}/ocorrencias/{internet['commitment_no']}/pagar",
                    json={"account_id": contas["Carteira"],
                          "occurred_at": dt.datetime(2026, 12, 4, 14, 0, tzinfo=dt.timezone.utc).isoformat()})
    assert r.status_code == 200, r.text
    d, exato = _inicio(client)
    assert d["a_pagar"] == []
    assert exato["saldo"] == Decimal("950.40")  # 1050,30 − 99,90
    assert exato["gasto_no_mes"] == Decimal("99.90")
    assert exato["recebido_no_mes"] == 0


def test_quem_ve_e_so_o_dono(client, cliente_de, criar_usuario, relogio):
    _comecar(client)
    outra = criar_usuario("outra@exemplo.com", "Outra", "senha-outra-12345")
    d, _ = _inicio(cliente_de(outra))
    assert d["precisa_comecar"] is True and d["contas"] == []


def test_ano_sem_mes_e_recusado(client, relogio):
    assert client.get("/simples/inicio?year=2026").status_code == 400


def test_mes_passado_nao_tem_a_pagar(client, relogio):
    _comecar(client)
    d = client.get("/simples/inicio?year=2026&month=11").json()
    assert d["a_pagar"] == [] and d["a_receber"] == []


def test_categorias_padrao_nao_duplicam(client, session, dono, relogio):
    assert client.post("/simples/categorias-padrao").status_code == 200
    assert client.post("/simples/categorias-padrao").status_code == 200
    nomes = [c.name for c in session.exec(select(Category).where(Category.user_id == dono.id))]
    assert len(nomes) == len(set(nomes))


def test_contas_antigas_sem_saldo_sao_reaproveitadas_no_comeco(client, session, dono, relogio):
    # Contas criadas no app antigo, sem saldo nenhum: o app novo ainda pede o começo.
    for nome in ("Nubank", "Itaú"):
        assert client.post("/accounts", json={"name": nome, "type": "checking"}).status_code == 200
    d, _ = _inicio(client)
    assert d["precisa_comecar"] is True
    assert {c["nome"] for c in d["contas"]} == {"Itaú", "Nubank"}

    r = _comecar(client, contas=[{"nome": "nubank", "saldo": 10}, {"nome": "Carteira", "saldo": 5}])
    assert r.status_code == 200, r.text
    contas = session.exec(select(FinancialAccount).where(FinancialAccount.user_id == dono.id)).all()
    assert sorted(c.name for c in contas) == ["Carteira", "Itaú", "Nubank"]  # sem gêmea
    relogio.agora += dt.timedelta(hours=1)
    d, exato = _inicio(client)
    assert d["precisa_comecar"] is False
    assert exato["saldo"] == Decimal("15")
    # O Itaú, que ficou de fora, continua lá sem saldo (não se apaga nada).
    assert next(c for c in d["contas"] if c["nome"] == "Itaú")["saldo"] is None
    assert _comecar(client).status_code == 409
