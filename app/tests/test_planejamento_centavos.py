"""Planejamento em Decimal (etapa 5 de docs/precisao-monetaria.md).

As regras que não podem mudar, conferidas em centavos exatos:
- o mês fecha: projetado = saldo de partida + entradas − saídas, mês a mês, e o
  último projetado é o primeiro saldo mais a soma exata de tudo;
- as três sobras saem das mesmas parcelas: confirmada + impacto a conferir =
  estimada; os itens a conferir mais a reserva que os cobre = impacto;
- planejado não mexe em saldo real nem grava nada; previsto não é pagamento;
- a baixa de um compromisso não se duplica, nem com dois pedidos ao mesmo tempo;
- cada valor guardado entra ao centavo (política única), e a 0017 não muda
  nenhum número do planejamento (este, só quando a 0017 está na árvore: ela
  espera em migrations/pendentes, fora da publicação das etapas 1–5).

Os números são lidos do TEXTO do JSON como Decimal (`parse_float=Decimal`).
"""

import datetime as dt
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, func, select

import app.rotas_planejamento as rotas_planejamento
from app.auth import gerar_hash, require_user
from app.database import get_session
from app.main import app
from app.models import (AccountBalanceSnapshot, Commitment, Invoice, InvoicePayment, Provision, Scenario, ScenarioItem,
                        Transaction, Transfer, User)
from app.tests.apoio_planejamento import Montagem
from app.tests.test_faturas_concorrencia import motor  # noqa: F401  (fixture: banco de várias conexões)
from app.tests.test_politica_monetaria import com_a_0017, diferencas, gravar_antigo, simular_0017

HOJE = dt.date(2026, 10, 10)
AGORA = dt.datetime(2026, 10, 10, 15, tzinfo=dt.timezone.utc)  # 12h em Brasília
BRT = dt.timezone(dt.timedelta(hours=-3))
DIA_1_9H = dt.datetime(2026, 10, 1, 9, 0, tzinfo=BRT)
D = dt.date


@pytest.fixture
def relogio(monkeypatch):
    monkeypatch.setattr("app.planejamento.hoje", lambda: HOJE)
    monkeypatch.setattr("app.dominio.tempo.agora", lambda: AGORA)
    monkeypatch.setattr("app.dominio.tempo.hoje_local", lambda: HOJE)
    monkeypatch.setattr("app.dominio.contas.agora", lambda: AGORA)
    monkeypatch.setattr("app.rotas_cartao.hoje", lambda: HOJE)


@pytest.fixture
def m(client, relogio):
    return Montagem(client)


# ---------- apoio ----------

def V(valor) -> Decimal:
    return Decimal(str(valor))


def exato(resposta, *caminho):
    assert resposta.status_code == 200, resposta.text
    corpo = json.loads(resposta.text, parse_float=Decimal)
    for chave in caminho:
        corpo = corpo[chave]
    return corpo


def numeros(corpo):
    """Todos os números de uma resposta (para conferir que nenhum passa de 2 casas)."""
    if isinstance(corpo, dict):
        for v in corpo.values():
            yield from numeros(v)
    elif isinstance(corpo, list):
        for v in corpo:
            yield from numeros(v)
    elif isinstance(corpo, Decimal):
        yield corpo


def nova_conta(m, saldo: float) -> int:
    r = m.c.post("/accounts", json={"name": "Banco", "type": "checking"})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    r = m.c.post(f"/accounts/{cid}/snapshots", json={"balance": saldo, "observed_at": DIA_1_9H.isoformat()})
    assert r.status_code == 200, r.text
    return cid


def soma(valores) -> Decimal:
    return sum(valores, Decimal(0))


@pytest.fixture
def plano_cheio(m):
    """Um mês com um pouco de tudo: conta, recorrências confirmada e estimada,
    parcelado, compra parcelada no cartão, previsto avulso de um centavo,
    aporte previsto, reserva para uma parcela e reserva livre."""
    banco = nova_conta(m, 1000.01)
    salario = m.categoria("Salário", "income")
    aluguel, internet, mercado = m.categoria("Aluguel"), m.categoria("Internet"), m.categoria("Mercado")
    investimento = m.categoria("Investimento", "investment")
    m.compromisso(salario, 3000.33, D(2026, 10, 20), descricao="Salário")
    m.compromisso(aluguel, 1333.33, D(2026, 10, 15), descricao="Aluguel")
    m.compromisso(internet, 99.99, D(2026, 10, 25), descricao="Internet", confirmed=False)
    moto = m.compromisso(aluguel, 142.86, D(2026, 11, 10), parcelas=7, descricao="Moto")
    m.comprar(m.cartao("Nubank"), mercado, 1000.01, D(2026, 10, 5), parcelas=7)
    m.lancar(mercado, D(2026, 11, 3), previsto=0.01, descricao="Previsto de um centavo")
    m.lancar(investimento, D(2026, 11, 5), previsto=250.25, descricao="Aporte")
    m.reservar(100.10, HOJE, cid=moto["id"], numero=2)
    m.reservar(55.55, HOJE, descricao="Viagem")
    return {"banco": banco, "moto": moto["id"]}


# ---------- o mês fecha ----------

def test_outubro_a_mao(m, plano_cheio):
    """Saldo 1000,01; entra 3000,33; sai 1333,33 confirmado e 99,99 estimado;
    as duas reservas (100,10 da Moto 2/7, que vence em dezembro, e 55,55) ainda
    não têm saída neste mês, então descontam."""
    mes = exato(m.c.get("/planning/month?year=2026&month=10"), "months", 0)
    assert (mes["opening"], mes["income"], mes["expense"]) == (V("1000.01"), V("3000.33"), V("1433.32"))
    assert mes["projected"] == V("2567.02")
    assert mes["reserved"] == V("155.65")
    assert (mes["available"], mes["confirmed_available"], mes["pending_impact"]) == \
        (V("2411.37"), V("2511.36"), V("-99.99"))
    assert [p["amount"] for p in mes["pending_items"]] == [V("-99.99")]


def test_horizonte_de_12_meses_fecha_ao_centavo(m, plano_cheio):
    meses = exato(m.c.get("/planning/horizon?months=12"), "months")
    assert len(meses) == 12
    assert all(n == n.quantize(Decimal("0.01")) for n in numeros(meses))  # nunca mais de 2 casas
    saldo, saldo_conf = meses[0]["opening"], meses[0]["confirmed_opening"]
    for mes in meses:
        itens = mes["items"]
        saidas = soma(i["remaining"] for i in itens if i["direction"] == "saida")
        assert mes["income"] == soma(i["remaining"] for i in itens if i["direction"] == "entrada")
        assert mes["expense"] == saidas
        assert soma(mes["by_source"].values()) == soma(mes["by_certainty"].values()) == saidas
        assert soma(mes["expense_groups"].values()) == saidas
        assert mes["opening"] == saldo
        assert mes["projected"] == mes["opening"] + mes["income"] - mes["expense"]
        assert mes["confirmed_opening"] == saldo_conf
        # As três sobras: confirmada + a conferir = estimada, exatamente.
        assert mes["available"] == mes["confirmed_available"] + mes["pending_impact"]
        assert mes["pending_impact"] == soma(p["amount"] for p in mes["pending_items"]) + mes["pending_reserved"]
        assert mes["reserved"] == soma(r["amount"] for r in mes["reserves"])
        assert mes["invest"] == soma(r["amount"] for r in mes["reserves"] if r["source"] == "aporte")
        saldo = mes["projected"]
        saldo_conf = mes["confirmed_opening"] + mes["confirmed_income"] - mes["confirmed_expense"]
    assert meses[-1]["projected"] == V("1000.01") + soma(x["income"] for x in meses) - soma(x["expense"] for x in meses)
    # As parcelas do cartão somam a compra: 142,91 + 6 × 142,85.
    faturas = [i["remaining"] for x in meses for i in x["items"] if i["source"] == "cartao"]
    assert faturas == [V("142.91")] + [V("142.85")] * 6
    # O previsto de um centavo não some e o aporte é "a investir" em novembro.
    nov = meses[1]
    assert [i["remaining"] for i in nov["items"] if i["description"] == "Previsto de um centavo"] == [V("0.01")]
    assert nov["invest"] == V("250.25")


def test_meu_mes_e_planejamento_dizem_o_mesmo(m, plano_cheio):
    for mes in (10, 11):
        meu = exato(m.c.get(f"/months/summary?year=2026&month={mes}"))
        plan = exato(m.c.get(f"/planning/month?year=2026&month={mes}"))
        assert meu["sobra"] == plan["sobra"]
        s, pm = plan["sobra"], plan["months"][0]
        # A sobra estimada é a confirmada mais o que está a conferir — e diz isso.
        assert s["estimated"] == s["confirmed"] + s["pending_impact"]
        assert s["confirmed"] == soma(l["amount"] for l in s["lines"])
        if s["pending_items"]:
            assert "Há contas a conferir" in s["reasons"]
        # O "a investir" é um número só: plano, linha da sobra e Meu mês.
        linha = next(l["amount"] for l in s["lines"] if l["key"] == "invest")
        assert meu["to_invest"] == pm["invest"] == -linha
    # A sobra confirmada não leva o estimado: a Internet (99,99) fica à parte.
    out = exato(m.c.get("/planning/month?year=2026&month=10"), "sobra")
    assert out["confirmed"] - out["estimated"] == V("99.99")


def test_linha_zerada_nao_vira_menos_zero(m):
    """Mês sem nada a pagar: a linha "A pagar" é 0,00, não −0,00 (a tela
    mostrava "-R$ 0,00")."""
    nova_conta(m, 100.00)
    r = m.c.get("/planning/month?year=2026&month=10")
    linhas = {l["key"]: l["amount"] for l in exato(r, "sobra", "lines")}
    assert linhas["expense"] == 0 and linhas["reserved"] == 0
    assert "-0.0" not in r.text



def test_fatura_paga_a_mais_fica_zerada_e_nao_aumenta_a_sobra(m, session):
    """Pago maior que o total (registro antigo ou editado fora da API, que
    recusa total abaixo do pago): o restante é 0,00 no plano e na fatura. Um
    restante de −40,00 diminuiria as saídas e aumentaria a sobra com dinheiro
    que não existe."""
    banco = nova_conta(m, 1000.00)
    compra = m.comprar(m.cartao("Nubank"), m.categoria("Mercado"), 100.00, D(2026, 9, 20))
    session.expire_all()
    fid = session.exec(select(Transaction).where(Transaction.purchase_id == compra["id"])).one().invoice_id
    r = m.c.post(f"/invoices/{fid}/payments", json={"amount": 100.00, "date": "2026-10-05", "account_id": banco})
    assert r.status_code == 200, r.text
    fatura = exato(m.c.get(f"/invoices/{fid}"))
    assert (fatura["year"], fatura["month"]) == (2026, 10)
    rota = "/planning/month?year=2026&month=10"
    antes = exato(m.c.get(rota), "months", 0)

    gravar_antigo(session, session.get(Invoice, fid), manual_total=60.00)

    fatura = exato(m.c.get(f"/invoices/{fid}"))
    assert (fatura["total"], fatura["paid"], fatura["remaining"]) == (V("60.00"), V("100.00"), V("0.00"))
    depois = exato(m.c.get(rota), "months", 0)
    item = next(i for i in depois["items"] if i["invoice_id"] == fid)
    assert (item["status"], item["remaining"]) == ("pago", V("0.00"))
    for chave in ("expense", "confirmed_expense", "projected", "available", "confirmed_available"):
        assert depois[chave] == antes[chave], chave
    meu = exato(m.c.get("/months/summary?year=2026&month=10"))
    assert meu["to_pay"] == V("0.00")

# ---------- planejado não é real ----------

def _estado_real(m, session, banco) -> dict:
    session.expire_all()
    contagem = {modelo.__name__: session.exec(select(func.count()).select_from(modelo)).one()
                for modelo in (Transaction, InvoicePayment, AccountBalanceSnapshot, Transfer, Provision,
                               Commitment, Scenario, ScenarioItem)}
    return {"conta": exato(m.c.get(f"/accounts/{banco}")),
            "movimentos": exato(m.c.get(f"/accounts/{banco}/movimentos?limite=500")),
            "linhas": contagem}


def test_planejar_e_simular_nao_mexem_em_saldo_nem_gravam(m, session, plano_cheio):
    banco = plano_cheio["banco"]
    antes = _estado_real(m, session, banco)
    assert antes["conta"]["balance"] == V("1000.01") and antes["movimentos"] == []
    for rota in ("/planning/horizon?months=12", "/planning/month?year=2026&month=10",
                 "/planning/month?year=2026&month=11", "/months/summary?year=2026&month=10",
                 "/commitments", "/provisions", f"/commitments/{plano_cheio['moto']}"):
        exato(m.c.get(rota))
    r = m.c.post("/planning/simulate", json={"year": 2026, "month": 11, "extras": [
        {"kind": "saida", "description": "E se", "amount": 5000.00, "date": "2026-11-10", "repeat_months": 3}]})
    simulado = exato(r, "months", 0)
    assert simulado["expense"] > exato(m.c.get("/planning/month?year=2026&month=11"), "months", 0)["expense"]
    assert _estado_real(m, session, banco) == antes


def test_previsto_nao_e_pagamento_nem_sai_da_conta(m, session):
    banco = nova_conta(m, 500.00)
    mercado = m.categoria("Mercado")
    r = m.c.post("/transactions", json={"date": "2026-10-20", "description": "Feira", "amount_planned": 120.50,
                                        "amount_paid": None, "category_id": mercado, "payment_method": "cash",
                                        "account_id": banco})
    assert r.status_code == 200, r.text
    tid = r.json()["id"]
    assert exato(m.c.get(f"/accounts/{banco}"), "balance") == V("500.00")
    assert exato(m.c.get(f"/accounts/{banco}/movimentos?limite=500")) == []
    item = next(i for i in exato(m.c.get("/planning/month?year=2026&month=10"), "months", 0, "items")
                if i["transaction_id"] == tid)
    assert (item["status"], item["remaining"], item["certainty"]) == ("pendente", V("120.50"), "confirmado")
    meu = exato(m.c.get("/months/summary?year=2026&month=10"))
    assert meu["to_pay"] == V("120.50") and tid not in meu["paid_cash_ids"]
    assert meu["money_now"] == V("500.00")


def test_aviso_do_saldo_lista_ao_centavo_no_caminho_dos_ativos(m, session):
    """Sem contas cadastradas, o saldo vem dos ativos e o aviso lista o que foi
    lançado depois dele, sem somar ao saldo. Um gasto antigo de 100,005 aparece
    como 100,01 na lista e no total (o `round()` dava 100,00 no total e a lista
    mostrava 100,005 cru)."""
    m.conta("Conta", 800.00, dia=D(2026, 10, 2))
    mercado = m.categoria("Mercado")
    t = m.lancar(mercado, D(2026, 10, 5), pago=100.00, descricao="Padaria")
    gravar_antigo(session, session.get(Transaction, t["id"]), amount_paid=100.005)
    plano = exato(m.c.get("/planning/month?year=2026&month=10"))
    aviso = plano["balance_warning"]
    assert (aviso["saidas"], [x["amount"] for x in aviso["movimentos"]]) == (V("100.01"), [V("100.01")])
    assert plano["months"][0]["opening"] == V("800.00")  # listado, nunca somado


# ---------- baixa de compromisso: uma só ----------

@pytest.fixture
def compromisso_em_varias_conexoes(motor, relogio):  # noqa: F811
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
    c = m.compromisso(m.categoria("Moto"), 618.08, D(2026, 10, 5), parcelas=48, descricao="Hunter")
    yield {"m": m, "cid": c["id"]}
    app.dependency_overrides.clear()


def _baixas(motor, cid) -> list[Transaction]:  # noqa: F811
    with Session(motor) as s:
        return list(s.exec(select(Transaction).where(Transaction.commitment_id == cid)).all())


def test_duas_baixas_ao_mesmo_tempo_viram_um_lancamento(compromisso_em_varias_conexoes, motor, monkeypatch):  # noqa: F811
    """As duas conferem "em aberto" antes de qualquer uma gravar (barreira); o
    índice único (commitment_id, commitment_no) barra a segunda: 409, e um
    lançamento só sai da conta."""
    barreira = threading.Barrier(2)
    original = rotas_planejamento._exigir_em_aberto

    def conferir_e_esperar(*args, **kwargs):
        original(*args, **kwargs)
        try:
            barreira.wait(timeout=2.0)
        except threading.BrokenBarrierError:
            pass

    monkeypatch.setattr(rotas_planejamento, "_exigir_em_aberto", conferir_e_esperar)
    cid = compromisso_em_varias_conexoes["cid"]

    def pagar(c):
        return c.post(f"/commitments/{cid}/ocorrencias/1/pagar", json={"date": HOJE.isoformat()})

    with ThreadPoolExecutor(2) as pool:
        respostas = [f.result() for f in [pool.submit(pagar, TestClient(app)) for _ in range(2)]]
    assert sorted(r.status_code for r in respostas) == [200, 409], [r.text for r in respostas]
    baixas = _baixas(motor, cid)
    assert [(t.commitment_no, V(t.amount_paid), V(t.amount_planned)) for t in baixas] == \
        [(1, V("618.08"), V("618.08"))]


def test_baixa_repetida_e_recusada_e_a_parcela_antiga_paga_o_seu_centavo(compromisso_em_varias_conexoes, motor):  # noqa: F811
    m, cid = compromisso_em_varias_conexoes["m"], compromisso_em_varias_conexoes["cid"]
    with Session(motor) as s:
        gravar_antigo(s, s.get(Commitment, cid), amount=618.085)  # gravado antes da etapa 1
    assert m.pagar(cid, 1, HOJE).status_code == 200
    assert m.pagar(cid, 1, HOJE).status_code == 409
    # O valor registrado é o centavo que a tela mostrava (618,09), não 618,085.
    assert [(V(t.amount_paid), V(t.amount_planned)) for t in _baixas(motor, cid)] == [(V("618.09"), V("618.09"))]


# ---------- valores antigos e a 0017 ----------

def _fotografar_plano(m, cenario: int) -> dict:
    foto = {}
    rotas = ["/planning/horizon?months=12", f"/planning/horizon?months=12&scenario_id={cenario}",
             "/commitments", "/provisions", "/scenarios", f"/scenarios/{cenario}",
             f"/planning/compare?year=2026&month=11&scenario_id={cenario}"]
    for mes in (10, 11, 12):
        rotas += [f"/planning/month?year=2026&month={mes}", f"/planning/month?year=2026&month={mes}&scenario_id={cenario}",
                  f"/months/summary?year=2026&month={mes}"]
    for rota in rotas:
        foto[rota] = exato(m.c.get(rota))
    for c in foto["/commitments"]:
        foto[f"/commitments/{c['id']}"] = exato(m.c.get(f"/commitments/{c['id']}"))
    foto["simulate"] = exato(m.c.post("/planning/simulate", json={"year": 2026, "month": 11, "extras": [
        {"kind": "saida", "description": "E se", "amount": 333.33, "date": "2026-11-10", "repeat_months": 3}]}))
    return foto


def _plano_com_valores_antigos(m, session) -> dict:
    """Compromissos, reserva, previsto e item de cenário gravados antes da
    etapa 1, com meio centavo."""
    nova_conta(m, 1000.00)
    aluguel, mercado, salario = m.categoria("Aluguel"), m.categoria("Mercado"), m.categoria("Salário", "income")
    curso = m.compromisso(aluguel, 33.33, D(2026, 10, 20), parcelas=12, descricao="Curso",
                          total_amount=400.00, down_payment=0.01)
    salario_c = m.compromisso(salario, 2000.00, D(2026, 10, 25), descricao="Salário")
    reserva = m.reservar(100.00, HOJE, cid=curso["id"], numero=1)
    feira = m.lancar(mercado, D(2026, 11, 3), previsto=50.00, descricao="Feira")
    cen = exato(m.c.post("/scenarios", json={"name": "E se"}))["id"]
    r = m.c.post(f"/scenarios/{cen}/items", json={"kind": "saida", "description": "Academia", "amount": 10.00,
                                                  "date": "2026-11-10", "repeat_months": 3})
    assert r.status_code == 200, r.text
    item = session.exec(select(ScenarioItem).where(ScenarioItem.scenario_id == cen)).one()

    # Gravados antes da etapa 1, com meio centavo:
    gravar_antigo(session, session.get(Commitment, curso["id"]), amount=33.345, total_amount=400.025,
                  down_payment=0.005)
    gravar_antigo(session, session.get(Commitment, salario_c["id"]), amount=1999.995)
    gravar_antigo(session, session.get(Provision, reserva["id"]), amount=100.005)
    gravar_antigo(session, session.get(Transaction, feira["id"]), amount_planned=50.005)
    gravar_antigo(session, item, amount=10.045)
    return {"curso": curso, "salario": salario_c, "cenario": cen}


def test_valores_antigos_entram_ao_centavo(m, session):
    plano = _plano_com_valores_antigos(m, session)
    curso, salario_c, cen = plano["curso"], plano["salario"], plano["cenario"]
    # Cada um entra pelo seu centavo, meio centavo para cima. Os valores foram
    # escolhidos onde o `round()` do float erra: 33,345 -> 33,34; 400,025 -> 400,02;
    # 1999,995 -> 1999,99; 100,005 -> 100,00; 10,045 -> 10,04.
    detalhe = exato(m.c.get(f"/commitments/{curso['id']}"))
    assert (detalhe["amount"], detalhe["total_amount"], detalhe["down_payment"]) == (V("33.35"), V("400.03"), V("0.01"))
    assert (detalhe["schedule"][0]["amount"], detalhe["schedule"][0]["provisioned"]) == (V("33.35"), V("100.01"))
    assert detalhe["remaining_nominal"] == V("33.35") * 12
    out = exato(m.c.get("/planning/month?year=2026&month=10"), "months", 0)
    por_chave = {i["key"]: i for i in out["items"]}
    assert por_chave[f"compromisso:{curso['id']}:1"]["remaining"] == V("33.35")
    assert por_chave[f"compromisso:{curso['id']}:1"]["provisioned"] == V("100.01")
    assert por_chave[f"compromisso:{salario_c['id']}:1"]["remaining"] == V("2000.00")
    nov = exato(m.c.get(f"/planning/month?year=2026&month=11&scenario_id={cen}"), "months", 0)
    assert [i["remaining"] for i in nov["items"] if i["description"] in ("Feira", "Academia")] == [V("50.01"), V("10.05")]
    assert [p["amount"] for p in exato(m.c.get("/provisions"))] == [V("100.01")]
    assert [i["amount"] for i in exato(m.c.get(f"/scenarios/{cen}"), "items")] == [V("10.05")]


@com_a_0017
def test_a_0017_nao_muda_o_plano(m, session):
    cen = _plano_com_valores_antigos(m, session)["cenario"]
    antes = _fotografar_plano(m, cen)
    mudaram = simular_0017(session)
    depois = _fotografar_plano(m, cen)
    if session.get_bind().dialect.name == "sqlite":
        assert mudaram == 7
    assert diferencas(antes, depois) == []
