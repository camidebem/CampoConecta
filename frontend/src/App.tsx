import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { gsap } from 'gsap';
import {
  clearToken,
  decodeToken,
  getApi,
  getToken,
  issueDevelopmentToken,
  mutateApi,
  type ApiResult,
  type TokenClaims,
} from './api';

type Page<T> = {
  items: T[];
  paginacao?: { pagina: number; tamanho: number; total: number; totalPaginas: number };
};
type Edital = {
  id: string;
  titulo: string;
  status: string;
  prazoEntrega: string;
  prefeituraId?: string;
  versao?: number;
  itens?: Array<{ id: string; escolaId: string; produto: string; quantidade: { valor: string; unidade: string } }>;
};
type Escola = { id: string; nome: string; ativo: boolean };
type Proposta = {
  id: string;
  editalId: string;
  ofertaId?: string;
  produtorId?: string;
  produto?: string;
  status: string;
  quantidade: { valor: string; unidade: string };
  precoUnitario?: { valor: string; moeda: string };
  snapshot?: { produtorNome?: string; editalTitulo?: string; escolaNome?: string };
};
type Oferta = {
  id: string;
  produtorId: string;
  produto: string;
  quantidadeDisponivel: { valor: string; unidade: string };
  ativa: boolean;
};
type Capacidade = {
  id: string;
  escolaId: string;
  janela: { inicio: string; fim: string };
  capacidadeKg: string;
  reservadoKg: string;
};
type Notice = { tone: 'success' | 'error' | 'info'; text: string };

function useRemote<T>(path: string, refresh = 0) {
  const [result, setResult] = useState<ApiResult<T> | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    getApi<T>(path)
      .then((response) => {
        if (active) setResult(response);
      })
      .catch((cause: unknown) => {
        if (active) setError(cause instanceof Error ? cause.message : 'Falha ao carregar os dados.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [path, refresh]);
  return { result, loading, error };
}

function useRoute() {
  const [path, setPath] = useState(window.location.pathname);
  useEffect(() => {
    const update = () => setPath(window.location.pathname);
    window.addEventListener('popstate', update);
    return () => window.removeEventListener('popstate', update);
  }, []);
  const navigate = useCallback((next: string) => {
    window.history.pushState({}, '', next);
    setPath(next);
  }, []);
  return { path, navigate };
}

function App() {
  const { path, navigate } = useRoute();
  const [token, setToken] = useState(getToken());
  const [notice, setNotice] = useState<Notice | null>(null);
  const claims = useMemo(() => token ? decodeToken(token) : null, [token]);
  useEffect(() => {
    const expire = () => {
      setToken(null);
      navigate('/');
    };
    window.addEventListener('campoconecta:unauthorized', expire);
    return () => window.removeEventListener('campoconecta:unauthorized', expire);
  }, [navigate]);
  const logout = () => {
    clearToken();
    setToken(null);
    navigate('/');
  };

  if (!token || !claims) {
    return <Login onLogin={(nextToken) => {
      setToken(nextToken);
      const nextClaims = decodeToken(nextToken);
      navigate(nextClaims?.papel === 'produtor' ? '/produtor' : '/prefeitura');
    }} />;
  }

  const page = path === '/' ? (claims.papel === 'produtor' ? 'produtor' : 'prefeitura') : path.slice(1);
  const knownPage = ['prefeitura', 'produtor', 'demo'].includes(page);
  const allowed = page === 'produtor'
    ? claims.papel === 'produtor'
    : page === 'demo'
      ? claims.papel === 'gestor'
      : claims.papel !== 'produtor';
  return (
    <Shell
      claims={claims}
      activePage={page}
      navigate={navigate}
      onLogout={logout}
    >
      {notice && <Toast notice={notice} onClose={() => setNotice(null)} />}
      {!knownPage
        ? <section className="content-panel"><h1>Rota não encontrada</h1><p className="muted">O endereço solicitado não corresponde a uma área disponível.</p><button className="button button-secondary" type="button" onClick={() => navigate('/')}>Voltar ao início</button></section>
        : !allowed
          ? <section className="content-panel"><h1>Perfil sem acesso</h1><p className="muted">Esta área não está disponível para o perfil atual. Troque de perfil para continuar.</p></section>
          : page === 'prefeitura'
            ? <PrefeituraPage claims={claims} notify={setNotice} />
            : page === 'produtor'
              ? <ProdutorPage claims={claims} notify={setNotice} />
              : <DemoPage />}
    </Shell>
  );
}

function Login({ onLogin }: { onLogin: (token: string) => void }) {
  const [role, setRole] = useState<TokenClaims['papel']>('gestor');
  const [identityId, setIdentityId] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const illustration = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const prefersReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (!prefersReducedMotion && illustration.current) {
      gsap.fromTo(illustration.current, { opacity: 0.55, y: 8 }, { opacity: 1, y: 0, duration: 0.8, ease: 'power2.out' });
    }
  }, []);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      onLogin(await issueDevelopmentToken(role, identityId.trim()));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Falha ao iniciar sessão.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="login-screen">
      <section className="login-story">
        <Brand />
        <div className="login-copy">
          <p className="eyebrow">Da roça para a mesa da escola</p>
          <h1>Uma rede local.<br /><span>Mais perto de quem produz.</span></h1>
          <p className="intro">Chamadas públicas, ofertas e entregas num mesmo fluxo de trabalho.</p>
          <div className="field-art" ref={illustration} aria-hidden="true">
            <svg viewBox="0 0 640 360" role="presentation">
              <path className="field-horizon" d="M0 198c98-58 185-61 258-18 83 49 151 36 216-9 58-40 111-45 166-17v206H0z" />
              <path className="field-line" d="M76 360c53-74 100-126 151-155M188 360c46-76 85-130 126-160M303 360c32-78 59-136 83-169M423 360c15-76 26-137 36-173M530 360c0-71-2-132-7-177" />
              <path className="field-line field-line-light" d="M0 260c103-55 198-67 284-38s180 24 356-30M0 315c114-63 215-78 303-47s192 22 337-27" />
              <circle cx="520" cy="72" r="31" className="field-sun" />
            </svg>
            <div className="art-caption"><span className="art-dot" /> Ciclos mais curtos, relações mais fortes</div>
          </div>
        </div>
        <div className="login-foot">CampoConecta · compras públicas da agricultura familiar</div>
      </section>
      <section className="login-panel">
        <div className="login-form-wrap">
          <p className="eyebrow">Acesso de demonstração</p>
          <h2>Entre no seu espaço</h2>
          <p className="muted">Use um perfil local para navegar pelo ambiente integrado.</p>
          <form onSubmit={submit} className="form-stack">
            <label>
              Perfil
              <select value={role} onChange={(event) => setRole(event.target.value as TokenClaims['papel'])}>
                <option value="gestor">Gestor da prefeitura</option>
                <option value="escola">Escola</option>
                <option value="produtor">Produtor familiar</option>
              </select>
            </label>
            <label>
              Identificador de vínculo
              <input value={identityId} onChange={(event) => setIdentityId(event.target.value)} required minLength={36} maxLength={36} pattern="[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}" placeholder="UUID do cadastro existente" />
            </label>
            <p className="form-hint">Informe o UUID de uma prefeitura, escola ou produtor já cadastrado. O token é apenas para desenvolvimento.</p>
            {error && <p className="inline-error" role="alert">{error}</p>}
            <button className="button button-primary button-wide" type="submit" disabled={busy}>
              {busy ? 'Conectando…' : 'Entrar no CampoConecta'}
            </button>
          </form>
          <div className="login-safe"><span className="status-dot" /> Ambiente local protegido pelo gateway</div>
        </div>
      </section>
    </main>
  );
}

function Brand() {
  return (
    <div className="brand">
      <span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>
      <span>Campo<span className="brand-light">Conecta</span></span>
    </div>
  );
}

function Shell({
  claims,
  activePage,
  navigate,
  onLogout,
  children,
}: {
  claims: TokenClaims;
  activePage: string;
  navigate: (path: string) => void;
  onLogout: () => void;
  children: ReactNode;
}) {
  const menu = [
    ...(claims.papel !== 'produtor' ? [{ key: 'prefeitura', label: 'Prefeitura', path: '/prefeitura', icon: '⌂' }] : []),
    ...(claims.papel === 'produtor' ? [{ key: 'produtor', label: 'Produtor', path: '/produtor', icon: '↟' }] : []),
    ...(claims.papel === 'gestor' ? [{ key: 'demo', label: 'Demonstração', path: '/demo', icon: '◷' }] : []),
  ];
  return (
    <div className="app-shell">
      <aside className="side-rail">
        <Brand />
        <div className="rail-caption">Áreas de trabalho</div>
        <nav className="side-nav" aria-label="Navegação principal">
          {menu.map((item) => (
            <button
              className={`nav-item ${activePage === item.key ? 'active' : ''}`}
              key={item.key}
              onClick={() => navigate(item.path)}
              type="button"
            >
              <span className="nav-icon" aria-hidden="true">{item.icon}</span>
              {item.label}
            </button>
          ))}
        </nav>
        <div className="rail-bottom">
          <div className="connection-card">
            <span className="status-dot" />
            <div><strong>Gateway ativo</strong><small>Conexão local</small></div>
          </div>
          <button type="button" className="profile-button" onClick={onLogout}>
            <span className="avatar">{claims.papel.slice(0, 1).toUpperCase()}</span>
            <span className="profile-copy"><strong>{claims.papel === 'gestor' ? 'Gestor' : claims.papel === 'escola' ? 'Escola' : 'Produtor'}</strong><small>Trocar perfil</small></span>
            <span className="profile-exit" aria-hidden="true">↗</span>
          </button>
        </div>
      </aside>
      <div className="main-column">
        <header className="topbar">
          <div className="crumb"><span>CampoConecta</span><b>/</b><strong>{menu.find((item) => item.key === activePage)?.label ?? activePage}</strong></div>
          <div className="topbar-meta"><span className="topbar-live"><i /> Ambiente de desenvolvimento</span><span className="topbar-avatar">{claims.papel.slice(0, 1).toUpperCase()}</span></div>
        </header>
        <div className="page-content">{children}</div>
      </div>
    </div>
  );
}

function PageHeading({ kicker, title, description, action }: { kicker: string; title: string; description: string; action?: React.ReactNode }) {
  return (
    <div className="page-heading">
      <div><p className="eyebrow">{kicker}</p><h1>{title}</h1><p className="muted">{description}</p></div>
      {action && <div className="heading-action">{action}</div>}
    </div>
  );
}

function LoadingLine({ loading }: { loading: boolean }) {
  return loading ? <div className="loading-line" role="status">Atualizando informações…</div> : null;
}

function Toast({ notice, onClose }: { notice: Notice; onClose: () => void }) {
  useEffect(() => {
    const timer = window.setTimeout(onClose, 5000);
    return () => window.clearTimeout(timer);
  }, [onClose]);
  return <div className={`toast toast-${notice.tone}`} role="status"><span>{notice.text}</span><button type="button" onClick={onClose} aria-label="Fechar mensagem">×</button></div>;
}

type PrefeituraTab = 'visao' | 'editais' | 'propostas' | 'planos' | 'compras' | 'capacidades' | 'entregas';

function PrefeituraPage({ claims, notify }: { claims: TokenClaims; notify: (notice: Notice) => void }) {
  const [tab, setTab] = useState<PrefeituraTab>('visao');
  const tabs: Array<[PrefeituraTab, string]> = claims.papel === 'gestor'
    ? [['visao', 'Visão geral'], ['editais', 'Editais'], ['propostas', 'Propostas'], ['planos', 'Planos'], ['compras', 'Compras'], ['capacidades', 'Capacidades'], ['entregas', 'Entregas']]
    : [['visao', 'Visão geral'], ['editais', 'Editais'], ['compras', 'Compras'], ['entregas', 'Entregas']];
  return (
    <>
      <PageHeading
        kicker="Espaço da prefeitura"
        title="Compras locais, em ordem."
        description="Acompanhe chamadas públicas, propostas e entregas das escolas da sua instituição."
        action={claims.papel === 'gestor' && <button className="button button-primary" type="button" onClick={() => setTab('editais')}>Criar edital <span aria-hidden="true">＋</span></button>}
      />
      <div className="tab-strip" role="tablist" aria-label="Seções da prefeitura">
        {tabs.map(([key, label]) => <button key={key} type="button" role="tab" aria-selected={tab === key} className={tab === key ? 'selected' : ''} onClick={() => setTab(key)}>{label}</button>)}
      </div>
      {tab === 'visao' && <PrefeituraOverview onSelect={setTab} isManager={claims.papel === 'gestor'} />}
      {tab === 'editais' && <EditaisView claims={claims} notify={notify} />}
      {tab === 'propostas' && <PropostasView />}
      {tab === 'planos' && <UnavailableFeature title="Planos de alocação" detail="A API de planos e o fluxo de homologação/SAGA ainda não estão implementados nos serviços disponíveis." />}
      {tab === 'compras' && <ComprasView />}
      {tab === 'capacidades' && claims.papel === 'gestor' && <CapacidadesView notify={notify} />}
      {tab === 'entregas' && <EntregasView />}
    </>
  );
}

function PrefeituraOverview({ onSelect, isManager }: { onSelect: (tab: PrefeituraTab) => void; isManager: boolean }) {
  const { result, loading, error } = useRemote<{
    dashboard: {
      editaisPublicados: number;
      compras: { status: string };
      entregas: { status: string };
    };
  }>('/prefeitura/api/v1/dashboard');
  const dashboard = result?.data.dashboard;
  return (
    <>
      {error && <InlineError text={error} />}
      <LoadingLine loading={loading} />
      <section className="welcome-band">
        <div className="welcome-copy">
          <p className="eyebrow">Visão da instituição</p>
          <h2>Do edital à entrega,<br />um fluxo mais claro.</h2>
          <p>Consulte editais publicados e a disponibilidade dos serviços integrados.</p>
          <div className="welcome-tags"><span><i /> Status consultado em tempo real</span><span>Dados da instituição autenticada</span></div>
        </div>
        <FieldArtwork />
      </section>
      <div className="stat-grid">
        <StatCard label="Editais publicados" value={dashboard ? String(dashboard.editaisPublicados) : '—'} detail="Chamadas públicas disponíveis" accent="green" />
        <StatCard label="Serviço de compras" value={dashboard?.compras.status ?? '—'} detail="Saúde do serviço" accent="yellow" />
        <StatCard label="Serviço de entregas" value={dashboard?.entregas.status ?? '—'} detail="Saúde do serviço" accent="blue" />
      </div>
      <section className="section-block">
        <div className="section-heading"><div><p className="eyebrow">Próximo passo</p><h2>O que merece atenção</h2></div><span className="section-rule" /></div>
        <div className="attention-grid">
          {isManager && <AttentionCard icon="01" title="Revise as propostas" text="Consulte as propostas recebidas nos editais da instituição." action="Ver propostas" onClick={() => onSelect('propostas')} />}
          {isManager && <AttentionCard icon="02" title="Confirme a logística" text="Confira as janelas de recebimento registradas por escola." action="Ver capacidades" onClick={() => onSelect('capacidades')} />}
          <AttentionCard icon="03" title="Acompanhe a compra" text="A camada de compras ainda não mantém operações persistidas." action="Ver situação" onClick={() => onSelect('compras')} />
        </div>
      </section>
    </>
  );
}

function FieldArtwork() {
  return (
    <div className="welcome-art" aria-hidden="true">
      <svg viewBox="0 0 440 250">
        <path d="M0 145c61-42 111-50 160-23s99 32 148 2 89-37 132-16v142H0z" fill="#20483e" />
        <path d="M15 250c49-55 89-92 128-112M92 250c42-60 76-97 112-116M180 250c28-63 52-103 77-126M276 250c14-62 26-108 39-133M371 250c-2-58-5-102-11-132" fill="none" stroke="#b8c486" strokeWidth="2" opacity=".8" />
        <path d="M0 188c71-31 137-34 201-8 71 29 142 28 239-10M0 221c82-37 153-40 216-13 68 28 135 25 224-11" fill="none" stroke="#7ea276" strokeWidth="1.5" opacity=".8" />
        <circle cx="351" cy="53" r="18" fill="#f2ca59" />
        <path d="M301 61c18-22 35-31 52-29M285 81c21-19 39-28 57-29" fill="none" stroke="#f4e3a8" strokeWidth="2" opacity=".45" />
      </svg>
      <span className="art-label"><i /> Produção local</span>
    </div>
  );
}

function StatCard({ label, value, detail, accent }: { label: string; value: string; detail: string; accent: string }) {
  return <article className={`stat-card stat-${accent}`}><span className="stat-mark" /><p>{label}</p><strong>{value}</strong><small>{detail}</small></article>;
}

function AttentionCard({ icon, title, text, action, onClick }: { icon: string; title: string; text: string; action: string; onClick: () => void }) {
  return <article className="attention-card"><span className="attention-number">{icon}</span><div><h3>{title}</h3><p>{text}</p></div><button type="button" className="text-button" onClick={onClick}>{action}<span aria-hidden="true"> ↗</span></button></article>;
}

function UnavailableFeature({ title, detail }: { title: string; detail: string }) {
  return <section className="content-panel"><p className="eyebrow">Funcionalidade não disponível</p><h2>{title}</h2><p className="muted">{detail}</p></section>;
}

function EditaisView({ claims, notify }: { claims: TokenClaims; notify: (notice: Notice) => void }) {
  const [refresh, setRefresh] = useState(0);
  const { result, loading, error } = useRemote<Page<Edital>>('/prefeitura/api/v1/editais?pagina=1&tamanho=50', refresh);
  const { result: schools, loading: schoolsLoading, error: schoolsError } = useRemote<Page<Escola>>('/prefeitura/api/v1/escolas?ativo=true&pagina=1&tamanho=50');
  const [busy, setBusy] = useState(false);
  const [formOpen, setFormOpen] = useState(false);
  const [title, setTitle] = useState('');
  const [schoolId, setSchoolId] = useState('');
  const [product, setProduct] = useState('Arroz');
  const [quantity, setQuantity] = useState('100.00');
  const [due, setDue] = useState('');
  const items = result?.data.items ?? [];

  const create = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    try {
      await mutateApi('POST', '/prefeitura/api/v1/editais', {
        prefeituraId: claims.instituicaoId,
        titulo: title,
        prazoEntrega: new Date(due).toISOString(),
        criterios: [{ codigo: 'ORDEM_ENVIO', ordem: 'ASC', parametros: {} }],
        itens: [{ escolaId: schoolId, produto: product, quantidade: { valor: quantity, unidade: 'kg' } }],
      });
      notify({ tone: 'success', text: 'Rascunho do edital criado.' });
      setFormOpen(false);
      setRefresh((value) => value + 1);
    } catch (cause) {
      notify({ tone: 'error', text: cause instanceof Error ? cause.message : 'Não foi possível criar o edital.' });
    } finally {
      setBusy(false);
    }
  };

  const publish = async (edital: Edital) => {
    try {
      await mutateApi('POST', `/prefeitura/api/v1/editais/${edital.id}/publicacoes`, { versao: edital.versao ?? 1 });
      notify({ tone: 'success', text: 'Edital publicado.' });
      setRefresh((value) => value + 1);
    } catch (cause) {
      notify({ tone: 'error', text: cause instanceof Error ? cause.message : 'Não foi possível publicar o edital.' });
    }
  };

  return (
    <section className="content-panel">
      <div className="panel-heading"><div><p className="eyebrow">Chamadas públicas</p><h2>Editais</h2><p>Consulte chamadas e, no perfil gestor, crie rascunhos para publicação.</p></div>{claims.papel === 'gestor' && <button type="button" className="button button-secondary" onClick={() => setFormOpen(!formOpen)}>{formOpen ? 'Fechar' : 'Novo edital'}</button>}</div>
      {formOpen && claims.papel === 'gestor' && <form className="editor-form" onSubmit={create}>
        <label>Título<input value={title} onChange={(event) => setTitle(event.target.value)} required maxLength={200} /></label>
        <div className="form-row"><label>Escola vinculada<select value={schoolId} onChange={(event) => setSchoolId(event.target.value)} required disabled={schoolsLoading || !schools?.data.items.length}><option value="">Selecione uma escola</option>{schools?.data.items.map((school) => <option key={school.id} value={school.id}>{school.nome}</option>)}</select></label><label>Prazo de entrega<input type="datetime-local" value={due} onChange={(event) => setDue(event.target.value)} required /></label></div>
        {schoolsError && <InlineError text={`Falha ao carregar escolas: ${schoolsError}`} />}
        {schools && schools.data.items.length === 0 && <p className="hint-panel">Cadastre uma escola antes de criar um edital.</p>}
        <div className="form-row"><label>Produto<input value={product} onChange={(event) => setProduct(event.target.value)} required /></label><label>Quantidade (kg)<input value={quantity} onChange={(event) => setQuantity(event.target.value)} pattern="[0-9]+[.][0-9]{2}" required /></label></div>
        <button className="button button-primary" disabled={busy || !schools?.data.items.length}>{busy ? 'Salvando…' : 'Salvar rascunho'}</button>
      </form>}
      <LoadingLine loading={loading} />{error && <InlineError text={error} />}
      {result && result.data.items.length === 0 && <p className="empty-state">Nenhum edital encontrado para esta instituição.</p>}
      <div className="list-stack">{items.map((edital) => <article className="list-row" key={edital.id}>
        <span className="row-icon row-icon-field">E</span><div className="row-main"><strong>{edital.titulo}</strong><small>{edital.itens?.[0]?.produto ?? 'Itens do edital'} · entrega até {formatDate(edital.prazoEntrega)}</small></div>
        <StatusPill value={edital.status} />
        {edital.status === 'RASCUNHO' && <button className="button button-small button-secondary" onClick={() => void publish(edital)} type="button">Publicar</button>}
      </article>)}</div>
    </section>
  );
}

function PropostasView() {
  const { result, loading, error } = useRemote<Page<Proposta>>('/prefeitura/api/v1/propostas?pagina=1&tamanho=50');
  return (
    <section className="content-panel">
      <PanelTitle eyebrow="Recebidas pela instituição" title="Propostas" description="Consulte as propostas recebidas nos editais da sua prefeitura." />
      <LoadingLine loading={loading} />{error && <InlineError text={error} />}
      {result && result.data.items.length === 0 && <p className="empty-state">Nenhuma proposta recebida até o momento.</p>}
      <div className="list-stack">{(result?.data.items ?? []).map((item) => <article className="list-row" key={item.id}>
        <span className="row-icon row-icon-sun">P</span><div className="row-main"><strong>{item.snapshot?.produtorNome ?? 'Produtor familiar'}</strong><small>{item.snapshot?.editalTitulo ?? item.editalId} · {item.quantidade.valor} {item.quantidade.unidade}</small></div>
        <StatusPill value={item.status} /><span className="row-price">{item.precoUnitario ? money(item.precoUnitario.valor, item.precoUnitario.moeda) : '—'}</span>
      </article>)}</div>
    </section>
  );
}

function ComprasView() {
  return <UnavailableFeature title="Compras" detail="O serviço atual persiste propostas, mas ainda não possui modelo/rotas para compras, acompanhamento ou SAGA. Nenhum dado de exemplo será apresentado como operação real." />;
}

function CapacidadesView({ notify }: { notify: (notice: Notice) => void }) {
  const [refresh, setRefresh] = useState(0);
  const { result, loading, error } = useRemote<Page<Capacidade>>('/prefeitura/api/v1/capacidades?pagina=1&tamanho=50', refresh);
  const { result: schools, error: schoolsError } = useRemote<Page<Escola>>('/prefeitura/api/v1/escolas?ativo=true&pagina=1&tamanho=50');
  const [busy, setBusy] = useState(false);
  const [schoolId, setSchoolId] = useState('');
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const [capacity, setCapacity] = useState('500.00');
  const create = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    try {
      await mutateApi('POST', '/prefeitura/api/v1/capacidades', {
        escolaId: schoolId,
        janela: { inicio: new Date(start).toISOString(), fim: new Date(end).toISOString() },
        capacidadeKg: capacity,
      });
      notify({ tone: 'success', text: 'Capacidade logística cadastrada.' });
      setRefresh((value) => value + 1);
    } catch (cause) {
      notify({ tone: 'error', text: cause instanceof Error ? cause.message : 'Não foi possível salvar a capacidade.' });
    } finally {
      setBusy(false);
    }
  };
  return <section className="content-panel"><PanelTitle eyebrow="Planejamento de recebimento" title="Capacidades logísticas" description="Registre janelas de recebimento para as escolas da instituição." />
    <form className="editor-form compact-form" onSubmit={create}><div className="form-row"><label>Escola<select value={schoolId} onChange={(event) => setSchoolId(event.target.value)} required disabled={!schools?.data.items.length}><option value="">Selecione uma escola</option>{schools?.data.items.map((school) => <option key={school.id} value={school.id}>{school.nome}</option>)}</select></label><label>Limite (kg)<input value={capacity} onChange={(event) => setCapacity(event.target.value)} pattern="[0-9]+[.][0-9]{2}" required /></label></div><div className="form-row"><label>Início<input type="datetime-local" value={start} onChange={(event) => setStart(event.target.value)} required /></label><label>Fim<input type="datetime-local" value={end} onChange={(event) => setEnd(event.target.value)} required /></label></div><button className="button button-primary" disabled={busy || !schools?.data.items.length}>{busy ? 'Salvando…' : 'Cadastrar janela'}</button></form>
    <LoadingLine loading={loading} />{error && <InlineError text={error} />}{schoolsError && <InlineError text={`Falha ao carregar escolas: ${schoolsError}`} />}
    {result && result.data.items.length === 0 && <p className="empty-state">Nenhuma janela logística cadastrada.</p>}
    <div className="list-stack">{(result?.data.items ?? []).map((item) => <article className="list-row" key={item.id}><span className="row-icon row-icon-blue">L</span><div className="row-main"><strong>Escola {shortId(item.escolaId)}</strong><small>{formatDate(item.janela.inicio)} — {formatDate(item.janela.fim)}</small></div><span className="row-price">{item.reservadoKg} / {item.capacidadeKg} kg</span></article>)}</div>
  </section>;
}

function EntregasView() {
  return <UnavailableFeature title="Entregas" detail="O serviço de entregas mantém capacidades logísticas, mas ainda não implementa registros de entrega, agendamento ou confirmação de recebimento." />;
}

function ProdutorPage({ claims, notify }: { claims: TokenClaims; notify: (notice: Notice) => void }) {
  const [tab, setTab] = useState('inicio');
  const tabs: Array<[string, string]> = [['inicio', 'Resumo'], ['editais', 'Editais'], ['ofertas', 'Minhas ofertas'], ['propostas', 'Propostas'], ['compras', 'Compras'], ['assistente', 'Assistente']];
  return <>
    <PageHeading kicker="Aplicativo do produtor" title="Sua produção tem caminho." description="Encontre chamadas públicas compatíveis e acompanhe cada proposta até a entrega." action={<span className="identity-chip">Produtor {shortId(claims.produtorId ?? '')}</span>} />
    <div className="tab-strip" role="tablist" aria-label="Seções do produtor">{tabs.map(([key, label]) => <button key={key} type="button" role="tab" aria-selected={tab === key} className={tab === key ? 'selected' : ''} onClick={() => setTab(key)}>{label}</button>)}</div>
    {tab === 'inicio' && <ProdutorOverview onSelect={setTab} />}
    {tab === 'editais' && <ProducerEditals />}
    {tab === 'ofertas' && <ProducerOffers claims={claims} notify={notify} />}
    {tab === 'propostas' && <ProducerProposals claims={claims} notify={notify} />}
    {tab === 'compras' && <ProducerPurchases />}
    {tab === 'assistente' && <UnavailableFeature title="Assistente do produtor" detail="O serviço de assistente/RAG não está incluído na composição atual. A aplicação não gera respostas de exemplo nem afirma que a integração está disponível." />}
  </>;
}

function ProdutorOverview({ onSelect }: { onSelect: (tab: string) => void }) {
  const { result: ofertas, loading: ofertasLoading, error: ofertasError } = useRemote<Page<Oferta>>('/produtor/api/v1/ofertas?ativa=true');
  const { result: editais, loading: editaisLoading, error: editaisError } = useRemote<Page<Edital>>('/produtor/api/v1/editais?status=PUBLICADO');
  return <>
    <LoadingLine loading={ofertasLoading || editaisLoading} />{ofertasError && <InlineError text={`Falha ao carregar ofertas: ${ofertasError}`} />}{editaisError && <InlineError text={`Falha ao carregar editais: ${editaisError}`} />}
    <div className="producer-hero"><div><p className="eyebrow">Painel de produção</p><h2>O próximo contrato<br />pode começar aqui.</h2><p>Veja editais abertos e mantenha suas ofertas atualizadas.</p></div><div className="producer-hero-mark" aria-hidden="true"><span>CC</span><i /><i /><i /></div></div>
    <div className="stat-grid stat-grid-compact"><StatCard label="Editais abertos" value={editais ? String(editais.data.items.length) : '—'} detail="Oportunidades para conferir" accent="green" /><StatCard label="Ofertas ativas" value={ofertas ? String(ofertas.data.items.length) : '—'} detail="Sua produção disponível" accent="yellow" /><StatCard label="Assistente" value="Indisponível" detail="Serviço não configurado" accent="blue" /></div>
    <div className="section-heading"><div><p className="eyebrow">Para começar</p><h2>Escolha seu próximo passo</h2></div><span className="section-rule" /></div>
    <div className="attention-grid"><AttentionCard icon="01" title="Revise os editais" text="Confira produto, escola, quantidade e prazo de entrega." action="Explorar editais" onClick={() => onSelect('editais')} /><AttentionCard icon="02" title="Atualize sua oferta" text="Mantenha disponibilidade e unidade em dia." action="Gerenciar oferta" onClick={() => onSelect('ofertas')} /><AttentionCard icon="03" title="Tire uma dúvida" text="O assistente não está configurado neste ambiente." action="Ver situação" onClick={() => onSelect('assistente')} /></div>
  </>;
}

function ProducerEditals() {
  const { result, loading, error } = useRemote<Page<Edital>>('/produtor/api/v1/editais?status=PUBLICADO');
  return <section className="content-panel"><PanelTitle eyebrow="Oportunidades abertas" title="Editais disponíveis" description="Confira produto, escola, quantidade e prazo antes de enviar uma proposta." /><LoadingLine loading={loading} />{error && <InlineError text={error} />}{result && result.data.items.length === 0 && <p className="empty-state">Nenhum edital publicado disponível.</p>}<div className="list-stack">{(result?.data.items ?? []).map((item) => <article className="list-row" key={item.id}><span className="row-icon row-icon-field">E</span><div className="row-main"><strong>{item.titulo}</strong><small>{item.itens?.map((row) => row.produto).join(', ') || 'Confira os itens'} · prazo {formatDate(item.prazoEntrega)}</small></div><StatusPill value={item.status} /></article>)}</div></section>;
}

function ProducerOffers({ claims, notify }: { claims: TokenClaims; notify: (notice: Notice) => void }) {
  const [refresh, setRefresh] = useState(0);
  const { result, loading, error } = useRemote<Page<Oferta>>('/produtor/api/v1/ofertas?ativa=true', refresh);
  const [product, setProduct] = useState('Arroz');
  const [amount, setAmount] = useState('100.00');
  const [busy, setBusy] = useState(false);
  const create = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    try {
      await mutateApi('POST', '/produtor/api/v1/ofertas', {
        produtorId: claims.produtorId,
        produto: product,
        quantidadeDisponivel: { valor: amount, unidade: 'kg' },
      });
      notify({ tone: 'success', text: 'Oferta cadastrada.' });
      setRefresh((value) => value + 1);
    } catch (cause) {
      notify({ tone: 'error', text: cause instanceof Error ? cause.message : 'Não foi possível salvar a oferta.' });
    } finally {
      setBusy(false);
    }
  };
  return <section className="content-panel"><PanelTitle eyebrow="Disponibilidade da produção" title="Minhas ofertas" description="Cadastre a quantidade que pode ser fornecida. O vínculo do produtor é aplicado pelo BFF." /><form className="inline-form" onSubmit={create}><label>Produto<input value={product} onChange={(event) => setProduct(event.target.value)} required /></label><label>Quantidade (kg)<input value={amount} onChange={(event) => setAmount(event.target.value)} pattern="[0-9]+[.][0-9]{2}" required /></label><button className="button button-primary" disabled={busy}>{busy ? 'Salvando…' : 'Adicionar oferta'}</button></form><LoadingLine loading={loading} />{error && <InlineError text={error} />}{result && result.data.items.length === 0 && <p className="empty-state">Você ainda não possui ofertas ativas.</p>}<div className="list-stack">{(result?.data.items ?? []).map((item) => <article className="list-row" key={item.id}><span className="row-icon row-icon-sun">O</span><div className="row-main"><strong>{item.produto}</strong><small>{item.quantidadeDisponivel.valor} {item.quantidadeDisponivel.unidade} disponíveis</small></div><StatusPill value={item.ativa ? 'ATIVA' : 'INATIVA'} /></article>)}</div></section>;
}

function ProducerProposals({ claims, notify }: { claims: TokenClaims; notify: (notice: Notice) => void }) {
  const [refresh, setRefresh] = useState(0);
  const { result, loading, error } = useRemote<Page<Proposta>>('/produtor/api/v1/propostas?pagina=1&tamanho=50', refresh);
  const { result: editais, error: editaisError } = useRemote<Page<Edital>>('/produtor/api/v1/editais?status=PUBLICADO');
  const { result: offers, error: offersError } = useRemote<Page<Oferta>>('/produtor/api/v1/ofertas?ativa=true');
  const [editalId, setEditalId] = useState('');
  const [itemId, setItemId] = useState('');
  const [offerId, setOfferId] = useState('');
  const [amount, setAmount] = useState('50.00');
  const [price, setPrice] = useState('5.00');
  const [busy, setBusy] = useState(false);
  const selectedEdital = editais?.data.items.find((item) => item.id === editalId);
  const selectedItem = selectedEdital?.itens?.find((item) => item.id === itemId);
  const compatibleOffers = (offers?.data.items ?? []).filter((offer) =>
    offer.ativa && selectedItem && offer.produto === selectedItem.produto &&
    offer.quantidadeDisponivel.unidade === selectedItem.quantidade.unidade,
  );
  useEffect(() => {
    if (!editalId && editais?.data.items[0]) setEditalId(editais.data.items[0].id);
  }, [editalId, editais]);
  useEffect(() => {
    if (selectedEdital && !selectedEdital.itens?.some((item) => item.id === itemId)) {
      setItemId(selectedEdital.itens?.[0]?.id ?? '');
    }
  }, [itemId, selectedEdital]);
  useEffect(() => {
    if (!compatibleOffers.some((offer) => offer.id === offerId)) {
      setOfferId(compatibleOffers[0]?.id ?? '');
    }
  }, [compatibleOffers, offerId]);
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    try {
      await mutateApi('POST', '/produtor/api/v1/propostas', {
        editalId,
        itemEditalId: itemId,
        ofertaId: offerId,
        quantidade: { valor: amount, unidade: selectedItem?.quantidade.unidade ?? 'kg' },
        precoUnitario: { valor: price, moeda: 'BRL' },
      });
      notify({ tone: 'success', text: 'Proposta enviada ao edital.' });
      setRefresh((value) => value + 1);
    } catch (cause) {
      notify({ tone: 'error', text: cause instanceof Error ? cause.message : 'Não foi possível enviar a proposta.' });
    } finally {
      setBusy(false);
    }
  };
  return <section className="content-panel"><PanelTitle eyebrow="Participação em chamadas públicas" title="Propostas" description="Selecione um edital publicado e uma oferta ativa compatível com o item." />{editaisError && <InlineError text={`Falha ao carregar editais: ${editaisError}`} />}{offersError && <InlineError text={`Falha ao carregar ofertas: ${offersError}`} />}<form className="editor-form compact-form" onSubmit={submit}><div className="form-row"><label>Edital<select value={editalId} onChange={(event) => setEditalId(event.target.value)} required disabled={!editais?.data.items.length}><option value="">Selecione um edital</option>{editais?.data.items.map((item) => <option key={item.id} value={item.id}>{item.titulo}</option>)}</select></label><label>Item do edital<select value={itemId} onChange={(event) => setItemId(event.target.value)} required disabled={!selectedEdital?.itens?.length}><option value="">Selecione um item</option>{selectedEdital?.itens?.map((item) => <option key={item.id} value={item.id}>{item.produto} — {item.quantidade.valor} {item.quantidade.unidade}</option>)}</select></label></div><div className="form-row"><label>Sua oferta<select value={offerId} onChange={(event) => setOfferId(event.target.value)} required disabled={!compatibleOffers.length}><option value="">Selecione uma oferta compatível</option>{compatibleOffers.map((offer) => <option key={offer.id} value={offer.id}>{offer.produto} — {offer.quantidadeDisponivel.valor} {offer.quantidadeDisponivel.unidade}</option>)}</select></label><label>Quantidade ({selectedItem?.quantidade.unidade ?? 'kg'})<input value={amount} onChange={(event) => setAmount(event.target.value)} pattern="[0-9]+[.][0-9]{2}" required /></label></div><label>Preço unitário (R$)<input value={price} onChange={(event) => setPrice(event.target.value)} pattern="[0-9]+[.][0-9]{2}" required /></label><button className="button button-primary" disabled={busy || !selectedItem || !offerId || Boolean(editaisError || offersError)}>{busy ? 'Enviando…' : 'Enviar proposta'}</button></form>{!compatibleOffers.length && selectedItem && <p className="hint-panel">Nenhuma oferta ativa corresponde ao produto e à unidade deste item.</p>}<LoadingLine loading={loading} />{error && <InlineError text={error} />}{result && result.data.items.length === 0 && <p className="empty-state">Você ainda não enviou propostas.</p>}<div className="list-stack">{(result?.data.items ?? []).map((item) => <article className="list-row" key={item.id}><span className="row-icon row-icon-blue">P</span><div className="row-main"><strong>{item.snapshot?.editalTitulo ?? `Edital ${shortId(item.editalId)}`}</strong><small>{item.quantidade.valor} {item.quantidade.unidade} · produtor {shortId(claims.produtorId ?? '')}</small></div><StatusPill value={item.status} /></article>)}</div></section>;
}

function ProducerPurchases() {
  return <UnavailableFeature title="Minhas compras" detail="O serviço de compras ainda não implementa a criação e consulta de compras; hoje são persistidas propostas. Esta tela será habilitada quando o fluxo de compras for integrado." />;
}

function DemoPage() {
  const [refresh, setRefresh] = useState(0);
  const { result: dashboard, loading, error } = useRemote<{
    dashboard: {
      editaisPublicados: number;
      compras: { status: string };
      entregas: { status: string };
    };
  }>('/prefeitura/api/v1/dashboard', refresh);
  const { result: proposals, error: proposalsError } = useRemote<Page<Proposta>>('/prefeitura/api/v1/propostas?pagina=1&tamanho=50', refresh);
  const { result: capabilities, error: capabilitiesError } = useRemote<Page<Capacidade>>('/prefeitura/api/v1/capacidades?pagina=1&tamanho=50', refresh);
  return <>
    <PageHeading kicker="Verificação integrada" title="Estado real dos serviços." description="Este painel consulta as APIs disponíveis. Recursos sem backend aparecem como pendentes, sem dados ilustrativos." action={<button className="button button-secondary" type="button" onClick={() => setRefresh((value) => value + 1)}>Atualizar status</button>} />
    <LoadingLine loading={loading} />{error && <InlineError text={error} />}{proposalsError && <InlineError text={`Falha ao consultar propostas: ${proposalsError}`} />}{capabilitiesError && <InlineError text={`Falha ao consultar capacidades: ${capabilitiesError}`} />}
    <div className="demo-overview">
      <article><span>Editais publicados</span><strong>{dashboard ? dashboard.data.dashboard.editaisPublicados : '—'}</strong><small>Quantidade informada pelo BFF</small></article>
      <article><span>Propostas persistidas</span><strong>{proposals ? proposals.data.paginacao?.total ?? proposals.data.items.length : '—'}</strong><small>Consulta ao serviço de compras</small></article>
      <article><span>Capacidades logísticas</span><strong>{capabilities ? capabilities.data.paginacao?.total ?? capabilities.data.items.length : '—'}</strong><small>Consulta ao serviço de entregas</small></article>
    </div>
    <div className="demo-grid">
      <section className="content-panel">
        <p className="eyebrow">Saúde dos serviços</p><h2>Disponibilidade consultada</h2>
        <div className="list-stack">
          <div className="list-row"><span className="row-icon row-icon-field">C</span><div className="row-main"><strong>Compras</strong><small>Healthcheck do serviço</small></div><StatusPill value={dashboard?.data.dashboard.compras.status ?? 'DESCONHECIDO'} /></div>
          <div className="list-row"><span className="row-icon row-icon-blue">E</span><div className="row-main"><strong>Entregas</strong><small>Healthcheck do serviço</small></div><StatusPill value={dashboard?.data.dashboard.entregas.status ?? 'DESCONHECIDO'} /></div>
        </div>
      </section>
      <section className="content-panel cqrs-panel"><p className="eyebrow">Limite conhecido</p><h2>Compra e SAGA não implementadas</h2><p>As APIs disponíveis persistem propostas e capacidades logísticas. Não existem registros reais de compra, eventos SAGA, projeção CQRS ou métricas do assistente para demonstrar.</p></section>
    </div>
  </>;
}

function PanelTitle({ eyebrow, title, description }: { eyebrow: string; title: string; description: string }) {
  return <div className="panel-heading"><div><p className="eyebrow">{eyebrow}</p><h2>{title}</h2><p>{description}</p></div></div>;
}

function StatusPill({ value }: { value?: string | null }) {
  const state = (value ?? 'PENDENTE').toLowerCase();
  return <span className={`status-pill status-${state.replace(/[^a-z0-9-]/g, '-')}`}>{(value ?? 'PENDENTE').replaceAll('_', ' ')}</span>;
}

function InlineError({ text }: { text: string }) {
  return <div className="inline-error" role="alert">{text}</div>;
}

function formatDate(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString('pt-BR', { day: '2-digit', month: 'short' });
}

function money(value: string, currency: string) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? new Intl.NumberFormat('pt-BR', { style: 'currency', currency }).format(parsed) : `${value} ${currency}`;
}

function shortId(value: string) {
  return value ? value.slice(0, 8) : '—';
}

export default App;
