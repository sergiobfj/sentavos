# Proposta de navegação: Carteira (03/12/2026)

> **Aprovada e implementada em 03/12/2026 (working tree, sem commit).** As
> cinco decisões foram aceitas como recomendado. O que saiu diferente do texto
> abaixo está na seção "Como ficou", no fim.

## Problema

Hoje o dinheiro "parado" está espalhado em 5 lugares diferentes, e no celular
três deles não têm porta direta:

| O quê | Onde mora hoje | No celular |
|---|---|---|
| Contas e saldos | `/contas`: lateral do desktop e Configurações › Financeiro | só por Configurações ou pelo "Tenho agora" do Meu mês |
| Cartões e faturas | `/faturas`: lateral do desktop e "Faturas ›" dentro de A pagar | dentro de A pagar |
| Gestão de cartões | Configurações › Cartões (seção recolhida) | por Configurações |
| Investimentos | `/investimentos`: aba "Investir" | aba |
| Patrimônio | `/patrimonio`: lateral do desktop e Configurações › Dados | por Configurações |

## Proposta

**Estrutura:** a 5ª aba deixa de ser "Investir" e vira **Carteira**. Ela reúne,
sem tela-resumo nova e sem número novo, as quatro visões que já existem:

```
Meu mês · Lançamentos · A pagar · Relatórios · Carteira
                                                 ├─ Contas      /carteira/contas        (= /contas hoje)
                                                 ├─ Cartões     /carteira/cartoes       (= /faturas hoje + gestão de cartões)
                                                 ├─ Investimentos /carteira/investimentos (= /investimentos hoje)
                                                 └─ Patrimônio  /carteira/patrimonio    (= /patrimonio hoje)
```

- **Hierarquia:**
  - um cabeçalho "Carteira" e uma barra de sub-abas (o mesmo componente segmentado que já existe);
  - o conteúdo de cada visão continua sendo a página atual, sem reescrita;
  - `/carteira` abre em Contas.
- **Nomes:**
  - "Carteira" para a aba (já usa o `IconCarteira`);
  - "Contas", "Cartões", "Investimentos" e "Patrimônio" para as sub-abas;
  - "Cartões" inclui as faturas: o título da visão continua "Cartões e faturas".
- **Faturas:**
  - o pagamento e o detalhe ficam em Carteira › Cartões (`?fatura=<id>`);
  - A pagar continua mostrando a linha da fatura que vence, com link para lá;
  - nada sai de A pagar.
- **Gestão de cartões:**
  - sai de Configurações e vira o botão "Gerenciar cartões" em Carteira › Cartões (`?gerenciar=1`);
  - o atalho `/configuracoes?secao=cartoes` continua funcionando, por redirecionamento.
- **Configurações:**
  - ficam Categorias, Histórico e reconciliação (`/rever`), Rendimento e CDI, Conta e Sair;
  - saem os links "Contas e saldos" e "Patrimônio completo", que passam a estar na Carteira.
- **Lateral do desktop:** `Meu mês · Lançamentos · A pagar · Relatórios · Carteira` | `Planejamento · Configurações`.
  Os itens "Cartões e faturas", "Contas e saldos" e "Patrimônio" entram na Carteira.
- **Planejamento no celular:** continua sem aba própria. A porta é o link
  "Abrir o planejamento do mês" na folha "Sobra do mês" do Meu mês (já existe).
- **Endereços antigos** (`/contas`, `/faturas`, `/investimentos`, `/investir`,
  `/patrimonio`) redirecionam e **preservam a query**. O `<Navigate>` atual a
  descarta, e `?transferir=1` e `?fatura=` dependem dela.

O que não muda:
- a identidade visual;
- o conteúdo das páginas;
- as funcionalidades: nenhuma é duplicada ou escondida, só muda de endereço.

## Tamanho da mudança (medido)

- **Código:**
  - `App.tsx` (rotas e redirecionamentos);
  - `Layout.tsx` (aba e lateral);
  - um componente novo de cabeçalho com sub-abas;
  - `Settings.tsx` (tirar 2 links e mover Cartões);
  - links internos: `/contas` (7), `/faturas` (9), `/investimentos` (8) e `/patrimonio` (9).
  Com redirecionamento, os links antigos continuam funcionando; trocá-los é
  limpeza, não requisito.
- **Testes de navegador que citam a aba "Investir" e mudariam de seletor:**
  - experience.spec.ts:237
  - refino.spec.ts:82
  - reset.spec.ts:32
  - saldos.spec.ts:61 e :96
  - visual.spec.ts:89

  Também há 4 `goto("/investimentos")` e 1 `/patrimonio`, que seguem valendo pelo redirecionamento.

## Defeito encontrado no caminho (anterior, não corrigido)

`Planejamento.tsx:245` e `:262` ("Ver 6 meses") linkam para
`/planejamento/proximos`, mas `App.tsx:71` redireciona essa rota para `/`
desde f9fcb7a (19/10/2026). Hoje o link leva ao Meu mês, e a página
`PlanejamentoProximos.tsx` está órfã. Os testes experience.spec.ts:238 e :240
esperam a página.

## Decisões para você

1. **Nome da aba:** Carteira *(recomendado)*, ou outro nome.
2. **Faturas:** dentro de Carteira › Cartões, com link a partir de A pagar *(recomendado)*, ou continuar em A pagar como hoje.
3. **Gestão de cartões:** mover para Carteira › Cartões *(recomendado)*, ou manter em Configurações.
4. **Lateral do desktop:** só "Carteira" *(recomendado)*, ou manter também os atalhos diretos.
5. **"Ver 6 meses":** religar a rota à página existente *(recomendado; uma linha)*, ou tirar os links.

Com o seu ok, implemento numa etapa própria, com os seletores dos testes
atualizados e a suíte de navegador rodada.

## Como ficou (implementado em 03/12/2026)

- **Rotas** (`App.tsx`):
  - `/carteira`, com as filhas `contas`, `cartoes`, `investimentos` e
    `patrimonio`; `/carteira` abre em Contas.
  - `/contas`, `/faturas`, `/investimentos`, `/investir` e `/patrimonio`
    redirecionam **preservando a query e o hash** (`Redirecionar` em
    `components/Carteira.tsx`).
  - `/orcamento` vai para `/carteira/cartoes`.
  - `/planejamento/proximos` voltou a abrir `PlanejamentoProximos`.
- **Componentes novos:**
  - `components/Carteira.tsx`: título, sub-abas no segmentado existente e
    `<Outlet/>`.
  - `components/GerenciarCartoes.tsx`: o bloco de cartões movido **sem
    mudanças** de `Settings.tsx`.
- **Cartões:**
  - "Gerenciar cartões" fica no fim de Carteira › Cartões e abre sozinho com
    `?gerenciar=1`.
  - Sem cartões, o estado vazio oferece "Cadastrar cartão", que fica escondido
    no modo somente leitura.
  - `/configuracoes?secao=cartoes` redireciona para
    `/carteira/cartoes?gerenciar=1`.
- **Configurações:** saíram o bloco de cartões e os links "Contas e saldos" e
  "Patrimônio completo".
- **Lateral do desktop:** `Meu mês · Lançamentos · A pagar · Relatórios ·
  Carteira | Planejamento · Configurações`.
- **"Ver 6 meses":**
  - Abre `/planejamento/proximos?meses=6`.
  - A escolha 3, 6 ou 12 fica na URL (`?meses=`), então volta igual ao
    recarregar ou compartilhar.
  - A página mostra a **sobra confirmada** e, quando há itens a conferir, a
    **sobra estimada** rotulada como tal (o mesmo critério do Meu mês).
- **Diferenças em relação à proposta:**
  - **`?fatura=<id>` não foi criado.** Nenhuma tela usa esse parâmetro hoje. A
    pagar leva a Carteira › Cartões, onde a fatura do mês já aparece aberta.
    Criar o parâmetro seria funcionalidade nova, fora do escopo pedido.
  - Só `?transferir=1` (Contas) e `?gerenciar=1` (Cartões) dependem da query
    preservada.
- **Links internos** trocados para `/carteira/...`: BillActions,
  QuickTransaction, Assets, ContasAPagar, Investments, Lancamentos, MeuMes,
  Organizar, Planejamento, CardPicker e Dashboard. Os endereços antigos
  continuam valendo pelo redirecionamento.
- **Testes de navegador:**
  - **Seletores atualizados:** experience:237, refino:82, reset:32 (passa pelas
    sub-abas), saldos:61 e :96, e visual:89 (rótulos da navegação).
  - **visual:282:** os rótulos agora são procurados só dentro de `main`.
  - **Dois testes novos** em `visual.spec.ts`:
    - sub-abas, endereços antigos com query, gestão de cartões e "Ver 6 meses"
      preservando `?meses`;
    - lateral do desktop só com "Carteira".
- **Defeito anterior corrigido:** o "Ver 6 meses" levava ao Meu mês (ver acima).

