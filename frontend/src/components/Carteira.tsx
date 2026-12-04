import { Navigate, NavLink, Outlet, useLocation } from "react-router-dom";

/* Carteira: o dinheiro "parado" num lugar só (docs/proposta-navegacao-carteira.md).
 * Não tem tela-resumo nem número próprio: o cabeçalho e as sub-abas, e embaixo
 * a página que já existia (Contas, Cartões e faturas, Investimentos, Patrimônio). */

const SECOES = [
  { to: "/carteira/contas", rotulo: "Contas" },
  { to: "/carteira/cartoes", rotulo: "Cartões" },
  { to: "/carteira/investimentos", rotulo: "Investimentos" },
  { to: "/carteira/patrimonio", rotulo: "Patrimônio" },
];

export default function Carteira() {
  return (
    <>
      <h1 className="pagina-titulo">Carteira</h1>
      {/* O mesmo controle segmentado do resto do app, com links: trocar de
          seção é navegar, então o endereço e o "voltar" do navegador acompanham. */}
      <nav className="segmented largo carteira-secoes" aria-label="Seções da carteira">
        {SECOES.map((s) => (
          <NavLink key={s.to} to={s.to} className={({ isActive }) => (isActive ? "on" : "")}>
            {s.rotulo}
          </NavLink>
        ))}
      </nav>
      <Outlet />
    </>
  );
}

/** Redireciona mantendo a query e o hash: `/contas?transferir=1` chega em
 *  `/carteira/contas?transferir=1`. O `<Navigate>` puro descarta os dois. */
export function Redirecionar({ para }: { para: string }) {
  const { search, hash } = useLocation();
  return <Navigate to={`${para}${search}${hash}`} replace />;
}
