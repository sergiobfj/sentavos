"""A política monetária única (docs/precisao-monetaria.md, seção 1).

Cada valor de uma operação vale o SEU centavo, também ao ser lido do banco, e
só então entra numa soma. É o que a entrada grava desde a etapa 1, o que a tela
mostra e o que a migração 0017 guardará — por isso nenhum número calculado pode
mudar quando a 0017 rodar.

Os valores com fração de centavo aqui são gravados direto no banco, como um
registro anterior à etapa 1 (o double precision da produção em 0014 os aceita).
O ensaio da 0017 não achou nenhum na cópia da produção; o teste existe para
que, se um aparecer, conta, fatura e tela digam o mesmo número.

Os números são lidos do TEXTO do JSON como Decimal (`parse_float=Decimal`).
"""

import datetime as dt
import importlib.util
import json
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlmodel import select

from app.dominio import dinheiro
from app.dominio.dinheiro import ao_centavo
from app.models import AccountBalanceSnapshot, InvoicePayment, Purchase, Transaction, Transfer
from app.tests.apoio_planejamento import Montagem

HOJE = dt.date(2026, 10, 10)
AGORA = dt.datetime(2026, 10, 10, 15, tzinfo=dt.timezone.utc)  # 12h em Brasília
BRT = dt.timezone(dt.timedelta(hours=-3))
DIA_1_9H = dt.datetime(2026, 10, 1, 9, 0, tzinfo=BRT)
DIA_8_9H = dt.datetime(2026, 10, 8, 9, 0, tzinfo=BRT)
OUT = dt.date(2026, 10, 5)  # cartão que fecha 25 e vence 2: fatura de 02/11 (aberta)
SET = dt.date(2026, 9, 10)  # fatura de 02/10 (vencida)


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
    assert resposta.status_code == 200, resposta.text
    corpo = json.loads(resposta.text, parse_float=Decimal)
    for chave in caminho:
        corpo = corpo[chave]
    return corpo


def nova_conta(m, nome: str, saldo: float, quando: dt.datetime = DIA_1_9H) -> tuple[int, int]:
    r = m.c.post("/accounts", json={"name": nome, "type": "checking"})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    r = m.c.post(f"/accounts/{cid}/snapshots", json={"balance": saldo, "observed_at": quando.isoformat()})
    assert r.status_code == 200, r.text
    return cid, r.json()["snapshot"]["id"]


def lancar(m, categoria: int, data: dt.date, valor: float, conta: int, descricao: str) -> int:
    r = m.c.post("/transactions", json={"date": data.isoformat(), "description": descricao, "amount_paid": valor,
                                        "category_id": categoria, "payment_method": "cash", "account_id": conta})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def transferir(m, de: int, para: int, valor: float, data: dt.date) -> int:
    r = m.c.post("/transfers", json={"from_account_id": de, "to_account_id": para, "amount": valor,
                                     "date": data.isoformat()})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def fatura_da(session, compra: dict) -> int:
    return session.exec(select(Transaction).where(Transaction.purchase_id == compra["id"],
                                                  Transaction.installment_no == 1)).one().invoice_id


def gravar_antigo(session, objeto, **valores):
    """Grava direto no banco, sem a API: como um registro anterior à etapa 1."""
    for campo, valor in valores.items():
        setattr(objeto, campo, valor)
    session.add(objeto)
    session.commit()


def pagamento_antigo(session, dono_id: int, fatura: int, conta: int, valor: float, data: dt.date):
    session.add(InvoicePayment(user_id=dono_id, invoice_id=fatura, date=data, amount=valor, account_id=conta))
    session.commit()


def movimentos(m, cid) -> list[dict]:
    return exato(m.c.get(f"/accounts/{cid}/movimentos?limite=500"))


# ---------- a conta ----------

@pytest.fixture
def conta_antiga(m, session, dono):
    """Três contas com saldo observado e movimentos com meio centavo.

    Um meio centavo positivo sozinho arredonda igual lido cru ou ao centavo
    (para cima); por isso a poupança recebe DUAS transferências com fração e a
    conta 2, de saldo observado com fração, fica negativa.
    """
    banco, s1 = nova_conta(m, "Banco", 1000.00)
    poupanca, _ = nova_conta(m, "Poupança", 0.00)
    conta2, s_conta2 = nova_conta(m, "Conta 2", 5.00)
    mercado, salario = m.categoria("Mercado"), m.categoria("Salário", "income")
    gasto = lancar(m, mercado, dt.date(2026, 10, 3), 80.08, banco, "Mercado")
    renda = lancar(m, salario, dt.date(2026, 10, 4), 200.12, banco, "Salário")
    lancar(m, mercado, dt.date(2026, 10, 3), 10.00, conta2, "Padaria")
    tr1 = transferir(m, banco, poupanca, 33.33, dt.date(2026, 10, 5))
    tr2 = transferir(m, banco, poupanca, 10.00, dt.date(2026, 10, 5))
    inv = fatura_da(session, m.comprar(m.cartao("Nubank"), mercado, 50.00, OUT))

    gravar_antigo(session, session.get(AccountBalanceSnapshot, s1), balance=1000.005)
    gravar_antigo(session, session.get(AccountBalanceSnapshot, s_conta2), balance=5.005)
    gravar_antigo(session, session.get(Transaction, gasto), amount_paid=80.085)
    gravar_antigo(session, session.get(Transaction, renda), amount_paid=200.125)
    gravar_antigo(session, session.get(Transfer, tr1), amount=33.335)
    gravar_antigo(session, session.get(Transfer, tr2), amount=10.005)
    for _ in range(2):
        pagamento_antigo(session, dono.id, inv, banco, 0.125, dt.date(2026, 10, 6))
    return {"banco": banco, "poupanca": poupanca, "conta2": conta2, "fatura": inv, "s1": s1}


def test_saldo_e_o_observado_mais_a_soma_dos_movimentos_que_a_tela_mostra(m, conta_antiga):
    banco = conta_antiga["banco"]
    lista = movimentos(m, banco)
    assert sorted(x["amount"] for x in lista) == sorted(
        [D("-80.09"), D("200.13"), D("-33.34"), D("-10.01"), D("-0.13"), D("-0.13")])
    conta = exato(m.c.get(f"/accounts/{banco}"))
    assert conta["observed_balance"] == D("1000.01")
    # 1000,01 − 80,09 + 200,13 − 33,34 − 10,01 − 0,13 − 0,13. Somando os valores
    # crus (1000,005 − 80,085 + 200,125 − 33,335 − 10,005 − 0,25 = 1076,455 →
    # 1076,46) a conta diria dois centavos a mais do que a soma do que a tela mostra.
    assert conta["balance"] == D("1076.44")
    assert conta["balance"] == conta["observed_balance"] + sum(x["amount"] for x in lista if x["after_observation"])
    # A poupança recebe exatamente o que o banco mandou: 33,34 + 10,01 (crus, 43,34).
    poupanca = conta_antiga["poupanca"]
    assert [x["amount"] for x in movimentos(m, poupanca)] == [D("33.34"), D("10.01")] or \
        [x["amount"] for x in movimentos(m, poupanca)] == [D("10.01"), D("33.34")]
    assert exato(m.c.get(f"/accounts/{poupanca}"), "balance") == D("43.35")
    # Saldo observado 5,005 (mostrado 5,01) e um gasto de 10,00: −4,99 (cru, −4,995 → −5,00).
    conta2 = exato(m.c.get(f"/accounts/{conta_antiga['conta2']}"))
    assert (conta2["observed_balance"], conta2["balance"]) == (D("5.01"), D("-4.99"))
    resumo = exato(m.c.get("/accounts/summary"))
    assert resumo["total"] == D("1076.44") + D("43.35") + D("-4.99")


def test_diferenca_do_saldo_informado_e_a_conta_da_tela(m, session, conta_antiga):
    """Saldo informado em 08/10 (1076,445, gravado antes da etapa 1): a diferença
    é 1076,45 − (1000,01 + 76,43) = 0,01. Com os valores crus seria
    1076,445 − 1076,455 = −0,01: o sinal trocado de uma conta que a tela mostra."""
    banco = conta_antiga["banco"]
    r = m.c.post(f"/accounts/{banco}/snapshots", json={"balance": 1076.44, "observed_at": DIA_8_9H.isoformat()})
    assert r.status_code == 200, r.text
    s2 = r.json()["snapshot"]["id"]
    gravar_antigo(session, session.get(AccountBalanceSnapshot, s2), balance=1076.445)
    lido = next(s for s in exato(m.c.get(f"/accounts/{banco}/snapshots")) if s["id"] == s2)
    assert (lido["balance"], lido["difference"], lido["pending_difference"]) == (D("1076.45"), D("0.01"), D("0.01"))
    aceito = exato(m.c.post(f"/accounts/{banco}/snapshots/{s2}/aceitar"))
    assert (aceito["accepted_difference"], aceito["pending_difference"]) == (D("0.01"), None)  # nada pendente
    assert exato(m.c.get(f"/accounts/{banco}"), "balance") == D("1076.45")


def test_fatura_e_conta_veem_o_mesmo_pagamento(m, conta_antiga):
    """Dois pagamentos antigos de 0,125 do mesmo banco: a fatura soma 0,26 pagos
    (0,13 + 0,13, o que mostra) e o banco perde exatamente 0,26 — não 0,25."""
    f = exato(m.c.get(f"/invoices/{conta_antiga['fatura']}"))
    assert [p["amount"] for p in f["payments"]] == [D("0.13"), D("0.13")]
    assert (f["paid"], f["remaining"]) == (D("0.26"), D("49.74"))
    saidas = [x["amount"] for x in movimentos(m, conta_antiga["banco"]) if x["kind"] == "fatura"]
    assert saidas == [D("-0.13"), D("-0.13")]
    assert -sum(saidas) == f["paid"]


# ---------- a 0017 não muda nenhum número ----------

# A 0017 espera em migrations/pendentes, fora do caminho que o Alembic descobre
# (o startup roda `upgrade head`); promovida, estará em migrations/versions. Numa
# árvore sem ela (a publicação das etapas 1–5), só os testes que a simulam são
# pulados: os que conferem os valores antigos ao centavo rodam sempre.
# Pela pasta do código (`app` não tem __init__.py), não pela do teste.
_RAIZ = Path(dinheiro.__file__).resolve().parents[2]
MIGRACAO_0017 = next((p for p in (_RAIZ / "migrations" / pasta / "0017_dinheiro_numeric.py"
                                  for pasta in ("pendentes", "versions")) if p.exists()), None)
com_a_0017 = pytest.mark.skipif(MIGRACAO_0017 is None,
                                reason="migração 0017 fora desta árvore (pendente, não publicada)")


def _colunas_da_0017() -> dict[str, tuple[str, ...]]:
    """As colunas que a migração converte, lidas da própria migração."""
    spec = importlib.util.spec_from_file_location("migracao_0017_para_teste", MIGRACAO_0017)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo.COLUNAS


def simular_0017(session) -> int:
    """Faz com cada valor o que a 0017 faz: `round(col::text::numeric, 2)`, que é
    `ao_centavo` do texto curto do float. Devolve quantos valores mudaram."""
    con = session.connection()
    mudaram = 0
    for tabela, colunas in _colunas_da_0017().items():
        for coluna in colunas:
            linhas = con.execute(text(f"SELECT id, {coluna} FROM {tabela} WHERE {coluna} IS NOT NULL")).all()
            for id_, valor in linhas:
                novo = float(ao_centavo(valor))
                if novo != float(valor):
                    con.execute(text(f"UPDATE {tabela} SET {coluna} = :v WHERE id = :id"), {"v": novo, "id": id_})
                    mudaram += 1
    session.commit()
    session.expire_all()
    return mudaram


def fotografar(m) -> dict:
    """As respostas da API que dependem dos valores: lançamentos, contas, faturas
    e o caixa das faturas."""
    foto = {}
    for rota in ("/accounts", "/accounts/summary", "/transfers?year=2026&month=10",
                 "/invoices", "/invoices/summary?year=2026&month=10",
                 "/transactions?year=2026&month=9", "/transactions?year=2026&month=10"):
        foto[rota] = exato(m.c.get(rota))
    for conta in foto["/accounts"]:
        for sufixo in ("", "/movimentos?limite=500", "/snapshots"):
            rota = f"/accounts/{conta['id']}{sufixo}"
            foto[rota] = exato(m.c.get(rota))
    for f in foto["/invoices"]:
        foto[f"/invoices/{f['id']}"] = exato(m.c.get(f"/invoices/{f['id']}"))
        for item in foto[f"/invoices/{f['id']}"]["items"]:
            rota = f"/purchases/{item['purchase_id']}"
            foto[rota] = exato(m.c.get(rota))
    caixa = exato(m.c.get("/budgets/summary?year=2026&month=10"), "caixa")
    foto["caixa (faturas)"] = {k: caixa[k] for k in ("faturas_pagas", "faturas_do_mes", "faturas_em_aberto")}
    return foto


def diferencas(antes, depois, caminho="") -> list[str]:
    if isinstance(antes, dict) and isinstance(depois, dict):
        return [d for k in sorted(set(antes) | set(depois), key=str)
                for d in diferencas(antes.get(k), depois.get(k), f"{caminho}.{k}")]
    if isinstance(antes, list) and isinstance(depois, list) and len(antes) == len(depois):
        return [d for i, (a, b) in enumerate(zip(antes, depois)) for d in diferencas(a, b, f"{caminho}[{i}]")]
    return [] if antes == depois else [f"{caminho}: {antes!r} → {depois!r}"]


def _conta_mais_antiga(m, session, conta_antiga, dono) -> int:
    """Mais o que a conta_antiga não tem: compra parcelada antiga, fatura vencida
    com pagamento antigo e saldo informado com diferença aceita. Devolve o id
    desse saldo informado."""
    mercado = m.categoria("Farmácia")
    card = m.cartao("Inter")
    antiga = m.comprar(card, mercado, 2.67, SET)
    gravar_antigo(session, session.get(Purchase, antiga["id"]), total_amount=2.675)
    parcela = session.exec(select(Transaction).where(Transaction.purchase_id == antiga["id"])).one()
    gravar_antigo(session, parcela, amount_paid=2.675)
    pagamento_antigo(session, dono.id, fatura_da(session, antiga), conta_antiga["banco"], 1.005, dt.date(2026, 10, 2))
    m.comprar(card, mercado, 100.00, OUT, parcelas=3)  # 33,34 + 33,33 + 33,33, já ao centavo
    r = m.c.post(f"/accounts/{conta_antiga['banco']}/snapshots",
                 json={"balance": 1074.00, "observed_at": DIA_8_9H.isoformat()})
    assert r.status_code == 200, r.text
    s2 = r.json()["snapshot"]["id"]
    gravar_antigo(session, session.get(AccountBalanceSnapshot, s2), balance=1074.005, accepted_difference=-0.445)
    return s2


def test_saldo_informado_antigo_entra_ao_centavo(m, session, conta_antiga, dono):
    s2 = _conta_mais_antiga(m, session, conta_antiga, dono)
    # Calculado: 1076,44 da conta_antiga − 1,01 do pagamento de 02/10 = 1075,43;
    # informado 1074,01: diferença −1,42. Pendente: −1,42 − (−0,45) = −0,97. Lendo
    # a aceita crua (−0,445), seria −0,975 → −0,98 — e viraria −0,97 com a 0017.
    lido = next(s for s in exato(m.c.get(f"/accounts/{conta_antiga['banco']}/snapshots")) if s["id"] == s2)
    assert (lido["difference"], lido["accepted_difference"], lido["pending_difference"]) == \
        (D("-1.42"), D("-0.45"), D("-0.97"))


@com_a_0017
def test_a_0017_nao_muda_nenhum_numero_de_conta_nem_de_fatura(m, session, conta_antiga, dono):
    _conta_mais_antiga(m, session, conta_antiga, dono)
    antes = fotografar(m)
    mudaram = simular_0017(session)
    depois = fotografar(m)

    # No SQLite (como no double precision da produção) os valores antigos têm
    # fração e a simulação os muda; no NUMERIC(14,2) eles já entraram ao centavo.
    if session.get_bind().dialect.name == "sqlite":
        assert mudaram == 13
    assert diferencas(antes, depois) == []
    # E a foto não está vazia: há faturas, compras e movimentos nela.
    assert len([k for k in antes if k.startswith("/invoices/") and not k.startswith("/invoices/summary")]) >= 3
    assert len([k for k in antes if k.startswith("/purchases/")]) >= 3
