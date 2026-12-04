"""Pagamento de fatura sob concorrência e repetição, e itens sem compra no detalhe.

Concorrência de verdade precisa de conexões separadas: o banco da suíte é um
SQLite em memória com UMA conexão. Aqui o banco é um arquivo SQLite (ou o mesmo
PostgreSQL da suíte de ensaio), e cada requisição abre a sua sessão, como em
produção.

Para a corrida acontecer sempre (e não por sorte do agendador), as duas
requisições se esperam numa barreira DEPOIS de calcular o restante. Sem a trava
da fatura, as duas passam da barreira tendo visto o mesmo restante e gravam.
Com a trava, a segunda nem chega a calcular: espera a primeira terminar; a
barreira vence o prazo e a primeira segue sozinha.
"""

import datetime as dt
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import Session, SQLModel, create_engine, func, select

import app.rotas_cartao as rotas_cartao
from app.auth import gerar_hash, require_user
from app.database import get_session
from app.main import app
from app.models import (AuditEvent, Finalidade, Invoice, InvoicePayment, Purchase, Transaction,
                        User)
from app.tests.apoio_planejamento import Montagem

HOJE = dt.date(2026, 10, 10)
AGORA = dt.datetime(2026, 10, 10, 15, tzinfo=dt.timezone.utc)
OUT = dt.date(2026, 10, 5)  # cai na fatura que vence em 02/11 (aberta)
PRAZO_DA_BARREIRA = 2.0


def D(v) -> Decimal:
    return Decimal(str(v))


def exato(resposta, *caminho):
    assert resposta.status_code == 200, resposta.text
    corpo = json.loads(resposta.text, parse_float=Decimal)
    for chave in caminho:
        corpo = corpo[chave]
    return corpo


@pytest.fixture
def relogio(monkeypatch):
    monkeypatch.setattr("app.planejamento.hoje", lambda: HOJE)
    monkeypatch.setattr("app.dominio.tempo.agora", lambda: AGORA)
    monkeypatch.setattr("app.dominio.tempo.hoje_local", lambda: HOJE)
    monkeypatch.setattr("app.dominio.contas.agora", lambda: AGORA)
    monkeypatch.setattr("app.rotas_cartao.hoje", lambda: HOJE)


@pytest.fixture
def motor(session, tmp_path):
    """Banco com conexões separadas: arquivo SQLite, ou o PostgreSQL descartável da suíte."""
    url = session.get_bind().url
    if url.get_backend_name() == "sqlite":
        eng = create_engine(f"sqlite:///{tmp_path / 'concorrencia.sqlite3'}",
                            connect_args={"check_same_thread": False, "timeout": 30})

        @event.listens_for(eng, "connect")
        def chaves(dbapi_connection, _):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        SQLModel.metadata.create_all(eng)
    else:
        # O `session` da suíte de ensaio já recriou o schema neste banco.
        eng = create_engine(url.render_as_string(hide_password=False))
    yield eng
    eng.dispose()


@pytest.fixture
def cenario(motor, relogio):
    """Dono, cartão e uma fatura de R$ 100,00 no banco de várias conexões."""
    with Session(motor) as s:
        dono = User(email="dono@exemplo.com", name="Dono", password_hash=gerar_hash("senha-do-dono-12345"))
        s.add(dono)
        s.commit()
        s.refresh(dono)
        s.expunge(dono)

    def sessao():
        with Session(motor) as s:
            yield s

    app.dependency_overrides[get_session] = sessao
    app.dependency_overrides[require_user] = lambda: dono
    m = Montagem(TestClient(app))
    cat, card = m.categoria("Mercado"), m.cartao("Nubank")
    compra = m.comprar(card, cat, 100.00, OUT)
    with Session(motor) as s:
        inv = s.exec(select(Transaction.invoice_id).where(Transaction.purchase_id == compra["id"])).one()
    yield {"m": m, "inv": inv, "compra": compra, "card": card, "cat": cat}
    app.dependency_overrides.clear()


@pytest.fixture
def barreira(monkeypatch):
    """Faz as duas requisições se encontrarem depois de ler o estado da fatura."""
    b = threading.Barrier(2)

    def esperar():
        try:
            b.wait(timeout=PRAZO_DA_BARREIRA)
        except threading.BrokenBarrierError:
            pass  # a outra está esperando a trava: seguir sozinha é o certo

    def depois(funcao):
        def envolta(*args, **kwargs):
            resultado = funcao(*args, **kwargs)
            esperar()
            return resultado
        return envolta

    monkeypatch.setattr(rotas_cartao, "_restante", depois(rotas_cartao._restante))
    monkeypatch.setattr(rotas_cartao, "_parcelas_pagas", depois(rotas_cartao._parcelas_pagas))
    monkeypatch.setattr(rotas_cartao, "_valor_manual", depois(rotas_cartao._valor_manual))
    return b


def ao_mesmo_tempo(*pedidos):
    """Roda as requisições em threads, cada uma com o seu cliente (e a sua sessão)."""
    with ThreadPoolExecutor(len(pedidos)) as pool:
        return [f.result() for f in [pool.submit(p, TestClient(app)) for p in pedidos]]


def pagar(inv, valor, pedido=None):
    corpo = {"amount": valor, "date": HOJE.isoformat()}
    if pedido:
        corpo["pedido"] = pedido
    return lambda c: c.post(f"/invoices/{inv}/payments", json=corpo)


def pagamentos(motor, inv) -> list[Decimal]:
    with Session(motor) as s:
        return sorted(D(p.amount) for p in s.exec(select(InvoicePayment).where(InvoicePayment.invoice_id == inv)))


# ---------- concorrência ----------

def test_dois_pagamentos_que_juntos_passam_do_restante_nao_passam(cenario, motor, barreira):
    inv = cenario["inv"]
    respostas = ao_mesmo_tempo(pagar(inv, 60.00), pagar(inv, 60.00))
    assert sorted(r.status_code for r in respostas) == [200, 400], [r.text for r in respostas]
    recusa = next(r for r in respostas if r.status_code == 400)
    assert "R$ 40.00 a pagar" in recusa.json()["detail"]  # viu o pagamento da outra
    assert pagamentos(motor, inv) == [D("60.0")]
    f = exato(cenario["m"].c.get(f"/invoices/{inv}"))
    assert (f["paid"], f["remaining"], f["status"]) == (D("60.0"), D("40.0"), "parcial")


def test_parciais_concorrentes_que_cabem_entram_os_dois(cenario, motor, barreira):
    inv = cenario["inv"]
    respostas = ao_mesmo_tempo(pagar(inv, 40.00), pagar(inv, 40.00))
    assert [r.status_code for r in respostas] == [200, 200], [r.text for r in respostas]
    assert pagamentos(motor, inv) == [D("40.0"), D("40.0")]
    assert exato(cenario["m"].c.get(f"/invoices/{inv}"), "remaining") == D("20.0")


def test_quitar_duas_vezes_ao_mesmo_tempo_paga_uma(cenario, motor, barreira):
    inv = cenario["inv"]
    respostas = ao_mesmo_tempo(pagar(inv, 100.00), pagar(inv, 100.00))
    assert sorted(r.status_code for r in respostas) == [200, 400]
    assert pagamentos(motor, inv) == [D("100.0")]


def test_mesmo_pedido_ao_mesmo_tempo_paga_uma_vez(cenario, motor, barreira):
    inv = cenario["inv"]
    respostas = ao_mesmo_tempo(pagar(inv, 30.00, "pedido-123456"), pagar(inv, 30.00, "pedido-123456"))
    assert [r.status_code for r in respostas] == [200, 200], [r.text for r in respostas]
    assert {exato(r, "paid") for r in respostas} == {D("30.0")}
    assert pagamentos(motor, inv) == [D("30.0")]


def test_total_informado_e_pagamento_juntos_nao_deixam_pago_acima_do_total(cenario, motor, barreira):
    inv = cenario["inv"]
    baixar = lambda c: c.patch(f"/invoices/{inv}", json={"total": "50.00"})  # noqa: E731
    respostas = ao_mesmo_tempo(pagar(inv, 100.00), baixar)
    codigos = [r.status_code for r in respostas]
    # Ou o pagamento entra e o total menor que o pago é recusado (409),
    # ou o total baixa e o pagamento de 100 não cabe (400). Nunca os dois.
    assert codigos in ([200, 409], [400, 200]), [r.text for r in respostas]
    f = exato(cenario["m"].c.get(f"/invoices/{inv}"))
    assert f["paid"] <= f["total"]


def test_editar_compra_durante_pagamento_nao_reescreve_fatura_paga(cenario, motor, barreira):
    inv, compra = cenario["inv"], cenario["compra"]
    reduzir = lambda c: c.patch(f"/purchases/{compra['id']}", json={"total_amount": 50.00})  # noqa: E731
    respostas = ao_mesmo_tempo(pagar(inv, 100.00), reduzir)
    codigos = [r.status_code for r in respostas]
    # Ou paga e a edição é recusada (fatura paga), ou edita e o pagamento não cabe.
    assert codigos in ([200, 409], [400, 200]), [r.text for r in respostas]
    f = exato(cenario["m"].c.get(f"/invoices/{inv}"))
    assert f["paid"] <= f["total"]


def test_apagar_compra_durante_pagamento_nao_apaga_fatura_paga(cenario, motor, barreira):
    inv, compra = cenario["inv"], cenario["compra"]
    apagar = lambda c: c.delete(f"/purchases/{compra['id']}")  # noqa: E731
    respostas = ao_mesmo_tempo(pagar(inv, 100.00), apagar)
    codigos = [r.status_code for r in respostas]
    assert codigos in ([200, 409], [404, 200]), [r.text for r in respostas]
    with Session(motor) as s:
        pago = sum(D(p.amount) for p in s.exec(select(InvoicePayment)))
        itens = sum(D(t.amount_paid) for t in s.exec(select(Transaction).where(Transaction.invoice_id == inv)))
    assert pago <= itens


@pytest.fixture
def primeiro_segura(monkeypatch):
    """A operação de compra trava as faturas e espera um sinal antes de seguir.

    Força a ordem que a barreira deixa ao acaso: a compra pega a trava primeiro
    e o pagamento chega enquanto ela ainda não terminou.
    """
    travou, pode_seguir = threading.Event(), threading.Event()
    original = rotas_cartao._parcelas_pagas

    def segurando(*args, **kwargs):
        resultado = original(*args, **kwargs)
        travou.set()
        pode_seguir.wait(timeout=10)
        return resultado

    monkeypatch.setattr(rotas_cartao, "_parcelas_pagas", segurando)
    return travou, pode_seguir


def em_ordem(primeiro, segundo, sinais):
    travou, pode_seguir = sinais
    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(primeiro, TestClient(app))
        assert travou.wait(timeout=10)
        b = pool.submit(segundo, TestClient(app))
        threading.Event().wait(0.5)  # o pagamento chega e fica esperando a trava
        pode_seguir.set()
        return a.result(), b.result()


def test_pagamento_que_espera_a_exclusao_da_fatura_recebe_404_e_nao_500(cenario, motor, primeiro_segura):
    inv, compra = cenario["inv"], cenario["compra"]
    apagou, pagou = em_ordem(lambda c: c.delete(f"/purchases/{compra['id']}"), pagar(inv, 100.00), primeiro_segura)
    assert (apagou.status_code, pagou.status_code) == (200, 404), pagou.text
    assert "apagada" in pagou.json()["detail"]
    with Session(motor) as s:
        assert s.exec(select(func.count()).select_from(InvoicePayment)).one() == 0


def test_pagamento_que_espera_a_edicao_ve_o_restante_novo(cenario, motor, primeiro_segura):
    inv, compra = cenario["inv"], cenario["compra"]
    editou, pagou = em_ordem(lambda c: c.patch(f"/purchases/{compra['id']}", json={"total_amount": 50.00}),
                             pagar(inv, 100.00), primeiro_segura)
    assert (editou.status_code, pagou.status_code) == (200, 400), pagou.text
    assert "R$ 50.00 a pagar" in pagou.json()["detail"]
    assert pagamentos(motor, inv) == []


# ---------- repetição do mesmo pedido (em sequência) ----------

@pytest.fixture
def m(client, relogio):
    return Montagem(client)


def fatura_de_100(m, session):
    compra = m.comprar(m.cartao("Nubank"), m.categoria("Mercado"), 100.00, OUT)
    return session.exec(select(Transaction.invoice_id).where(Transaction.purchase_id == compra["id"])).one()


def test_mesmo_pedido_repetido_responde_igual_e_nao_paga_de_novo(m, session):
    inv = fatura_de_100(m, session)
    primeira = m.c.post(f"/invoices/{inv}/payments", json={"amount": 30, "date": HOJE.isoformat(), "pedido": "abc-12345"})
    segunda = m.c.post(f"/invoices/{inv}/payments", json={"amount": 30, "date": HOJE.isoformat(), "pedido": "abc-12345"})
    assert (primeira.status_code, segunda.status_code) == (200, 200)
    assert exato(primeira) == exato(segunda)
    assert exato(segunda, "paid") == D("30.0")
    assert session.exec(select(func.count()).select_from(InvoicePayment)).one() == 1
    eventos = session.exec(select(AuditEvent).where(AuditEvent.action == "pagamento_de_fatura")).all()
    assert len(eventos) == 1 and eventos[0].details["pedido"] == "abc-12345"
    assert eventos[0].details["centavos"] == 3000


def test_mesmo_pedido_com_outro_valor_e_recusado(m, session):
    inv = fatura_de_100(m, session)
    assert m.c.post(f"/invoices/{inv}/payments",
                    json={"amount": 30, "date": HOJE.isoformat(), "pedido": "abc-12345"}).status_code == 200
    r = m.c.post(f"/invoices/{inv}/payments", json={"amount": 31, "date": HOJE.isoformat(), "pedido": "abc-12345"})
    assert r.status_code == 409 and "outro valor" in r.json()["detail"]
    assert session.exec(select(func.count()).select_from(InvoicePayment)).one() == 1


def test_pedido_de_pagamento_desfeito_nao_refaz_o_pagamento(m, session):
    inv = fatura_de_100(m, session)
    corpo = {"amount": 30, "date": HOJE.isoformat(), "pedido": "abc-12345"}
    assert m.c.post(f"/invoices/{inv}/payments", json=corpo).status_code == 200
    pagamento = session.exec(select(InvoicePayment)).one()
    assert m.c.delete(f"/invoice_payments/{pagamento.id}").status_code == 200
    r = m.c.post(f"/invoices/{inv}/payments", json=corpo)
    assert r.status_code == 409 and "desfeito" in r.json()["detail"]
    assert session.exec(select(func.count()).select_from(InvoicePayment)).one() == 0


def test_pedidos_diferentes_de_mesmo_valor_sao_dois_pagamentos(m, session):
    inv = fatura_de_100(m, session)
    for pedido in ("pedido-aaaa1", "pedido-bbbb2"):
        assert m.c.post(f"/invoices/{inv}/payments",
                        json={"amount": 30, "date": HOJE.isoformat(), "pedido": pedido}).status_code == 200
    assert exato(m.c.get(f"/invoices/{inv}"), "remaining") == D("40.0")


def test_sem_pedido_cada_envio_e_um_pagamento_como_antes(m, session):
    inv = fatura_de_100(m, session)
    for _ in range(3):
        assert m.c.post(f"/invoices/{inv}/payments", json={"amount": 33.33, "date": HOJE.isoformat()}).status_code == 200
    assert exato(m.c.get(f"/invoices/{inv}"), "remaining") == D("0.01")
    assert session.exec(select(AuditEvent)).all() == []  # sem pedido, sem rastro novo


@pytest.mark.parametrize("pedido", ["curto", "x" * 65, "com espaço 123", "acentuação-1", "<script>1234"])
def test_pedido_invalido_e_recusado(m, session, pedido):
    inv = fatura_de_100(m, session)
    r = m.c.post(f"/invoices/{inv}/payments", json={"amount": 30, "date": HOJE.isoformat(), "pedido": pedido})
    assert r.status_code == 422
    assert session.exec(select(func.count()).select_from(InvoicePayment)).one() == 0


def test_pedido_de_uma_fatura_nao_vale_para_outra(m, session):
    card, cat = m.cartao("Nubank"), m.categoria("Mercado")
    a = m.comprar(card, cat, 100.00, OUT)
    b = m.comprar(card, cat, 100.00, dt.date(2026, 10, 30))  # fatura seguinte
    ia, ib = (session.exec(select(Transaction.invoice_id).where(Transaction.purchase_id == c["id"])).one()
              for c in (a, b))
    assert ia != ib
    for inv in (ia, ib):
        assert m.c.post(f"/invoices/{inv}/payments",
                        json={"amount": 10, "date": HOJE.isoformat(), "pedido": "mesmo-pedido"}).status_code == 200
    assert session.exec(select(func.count()).select_from(InvoicePayment)).one() == 2


# ---------- lançamento sem compra no detalhe da fatura ----------

def test_detalhe_mostra_lancamento_sem_compra_que_entra_no_total(m, session, dono):
    cat = m.categoria("Mercado")
    compra = m.comprar(m.cartao("Nubank"), cat, 100.00, OUT)
    inv = session.exec(select(Transaction.invoice_id).where(Transaction.purchase_id == compra["id"])).one()
    # Só por script ou edição direta: a API não deixa criar isto.
    session.add(Transaction(user_id=dono.id, date=OUT, description="Linha solta", amount_paid=12.34,
                            category_id=cat, invoice_id=inv, finalidade=Finalidade.PESSOAL))
    session.commit()

    d = exato(m.c.get(f"/invoices/{inv}"))
    assert d["total"] == d["items_total"] == D("112.34")
    assert sum(i["amount"] for i in d["items"]) == D("100.0")
    assert d["unlinked_total"] == D("12.34")
    [solto] = d["unlinked_items"]
    assert (solto["description"], solto["amount"], solto["reason"]) == ("Linha solta", D("12.34"), "sem_compra")
    assert sum(d["responsibility_totals"].values()) == D("112.34")
    # A lista e o resumo contam o mesmo total.
    assert next(x for x in exato(m.c.get("/invoices")) if x["id"] == inv)["total"] == D("112.34")


def test_lancamento_apontando_compra_de_outra_conta_aparece_como_nao_encontrada(m, session, dono, criar_usuario):
    cat = m.categoria("Mercado")
    compra = m.comprar(m.cartao("Nubank"), cat, 100.00, OUT)
    inv = session.exec(select(Transaction.invoice_id).where(Transaction.purchase_id == compra["id"])).one()
    outro = criar_usuario("outro@exemplo.com", "Outro", "senha-do-outro-12345")
    alheia = Purchase(user_id=outro.id, card_id=session.get(Invoice, inv).card_id, category_id=cat,
                      description="De outra conta", total_amount=5.0, installments=1, purchase_date=OUT)
    session.add(alheia)
    session.commit()
    session.add(Transaction(user_id=dono.id, date=OUT, description="Aponta errado", amount_paid=5.00,
                            category_id=cat, invoice_id=inv, purchase_id=alheia.id, installment_no=1))
    session.commit()

    d = exato(m.c.get(f"/invoices/{inv}"))
    assert d["total"] == d["items_total"] == D("105.0")
    assert [(i["reason"], i["amount"]) for i in d["unlinked_items"]] == [("compra_nao_encontrada", D("5.0"))]
    assert "De outra conta" not in m.c.get(f"/invoices/{inv}").text  # nada da outra conta vaza


def test_fatura_integra_nao_tem_lancamento_solto(m, session):
    inv = fatura_de_100(m, session)
    d = exato(m.c.get(f"/invoices/{inv}"))
    assert d["unlinked_items"] == [] and d["total"] == d["items_total"] == D("100.0")
