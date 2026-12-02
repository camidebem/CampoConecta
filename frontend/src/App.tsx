import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { gsap } from 'gsap';
import {
  ApiError,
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
type PlanoItem = {
  id: string;
  propostaId: string;
  quantidade: { valor: string; unidade: string };
  status: string;
  compraId?: string;
  compraStatus?: string;
};
type PlanoAlocacao = {
  id: string;
  editalId: string;
  status: string;
  versao: number;
  snapshotAt: string;
  itens: PlanoItem[];
};
type PassoSaga = {
  ordem: number;
  comando: string;
  servico: string;
  tipo: 'EXECUCAO' | 'COMPENSACAO';
  estado: 'PENDENTE' | 'CONCLUIDO' | 'REJEITADO' | 'DESCONHECIDO';
  atualizadoEm: string;
};
type LinhaTempoSaga = {
  compraId: string;
  sagaId: string;
  estado: 'EM_ANDAMENTO' | 'COMPENSANDO' | 'CONCLUIDA' | 'CANCELADA';
  motivoFalha: string | null;
  passos: PassoSaga[];
};
type Compra = {
  id: string;
  status: string;
  estadoSaga: string;
  quantidade: { valor: string; unidade: string };
  valorTotal: { valor: string; moeda: string };
  snapshot?: { editalTitulo?: string; escolaNome?: string; produtorNome?: string; produto?: string };
};
type Acompanhamento = {
  compraId: string;
  editalTitulo: string;
  produtorNome: string;
  escolaNome: string;
  produto: string;
  quantidade: { valor: string; unidade: string };
  status: string;
  etapaSaga: string;
  entrega?: { id?: string; status: string; data?: string };
  pagamento: { status: string };
  updatedAt: string;
  versao: number;
};
type Entrega = {
  id: string;
  compraId: string;
  escolaId: string;
  janela: { inicio: string; fim: string };
  status: string;
  recebidoEm?: string;
};
type FonteRag = { indice: number; documento: string; fonte: string; similaridade: number; trecho: string };
type EditalAberto = {
  editalId: string;
  titulo: string;
  prazoEntrega: string;
  itens: Array<{ produto: string; saldo: { valor: string; unidade: string }; escola: string }>;
};
type RespostaAssistente = {
  resposta: string;
  rota: 'rag' | 'ferramenta' | 'sem_recuperacao';
  fontes: FonteRag[];
  editais: EditalAberto[];
  usouCache: boolean;
  usouFallback: boolean;
  motivoFallback: string | null;
  latenciaMs: number;
};
type MetricasAssistente = {
  perguntas: number;
  porRota: Record<string, number>;
  cache: { acertos: number; taxaAcerto: number };
  fallback: { respostas: number; taxa: number };
  latenciaModeloMs: { media: number | null; p50: number | null; p95: number | null };
  circuitoLlm: { estado: string };
  baseConhecimento: { documentos: number; trechos: number };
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
            ? <PrefeituraPage claims={claims} notify={setNotice} onOpenDemo={() => navigate('/demo')} />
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

function PrefeituraPage({ claims, notify, onOpenDemo }: { claims: TokenClaims; notify: (notice: Notice) => void; onOpenDemo: () => void }) {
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
      {tab === 'planos' && <PlanosView notify={notify} onOpenDemo={onOpenDemo} />}
      {tab === 'compras' && <ComprasView base="/prefeitura" />}
      {tab === 'capacidades' && claims.papel === 'gestor' && <CapacidadesView notify={notify} />}
      {tab === 'entregas' && <EntregasView papel={claims.papel} notify={notify} />}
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
          <AttentionCard icon="03" title="Acompanhe a compra" text="Veja cada compra homologada mudar de etapa em tempo real." action="Ver compras" onClick={() => onSelect('compras')} />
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

function PlanosView({ notify, onOpenDemo }: { notify: (notice: Notice) => void; onOpenDemo: () => void }) {
  const [refresh, setRefresh] = useState(0);
  const { result, loading, error } = useRemote<Page<PlanoAlocacao>>('/prefeitura/api/v1/planos-alocacao?pagina=1&tamanho=50', refresh);
  const { result: editais, error: editaisError } = useRemote<Page<Edital>>('/prefeitura/api/v1/editais?pagina=1&tamanho=50&status=PUBLICADO');
  const [editalId, setEditalId] = useState('');
  const [busyCreate, setBusyCreate] = useState(false);
  const [busyHomologar, setBusyHomologar] = useState<string | null>(null);

  useEffect(() => {
    if (!editalId && editais?.data.items[0]) setEditalId(editais.data.items[0].id);
  }, [editalId, editais]);

  const editalTitleById = useMemo(() => {
    const map = new Map<string, string>();
    for (const e of editais?.data.items ?? []) map.set(e.id, e.titulo);
    return map;
  }, [editais]);

  const gerarPlano = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!editalId) return;
    setBusyCreate(true);
    try {
      await mutateApi<PlanoAlocacao>('POST', '/prefeitura/api/v1/planos-alocacao', { editalId });
      notify({ tone: 'success', text: 'Plano de alocação sugerido gerado.' });
      setRefresh((value) => value + 1);
    } catch (cause) {
      notify({ tone: 'error', text: cause instanceof Error ? cause.message : 'Não foi possível gerar o plano.' });
    } finally {
      setBusyCreate(false);
    }
  };

  const homologar = async (plano: PlanoAlocacao) => {
    setBusyHomologar(plano.id);
    try {
      const atualizado = await mutateApi<PlanoAlocacao>(
        'POST',
        `/prefeitura/api/v1/planos-alocacao/${plano.id}/homologacoes`,
        { versao: plano.versao },
      );
      const qtdCompras = atualizado.itens?.filter((item) => item.compraId).length ?? 0;
      notify({
        tone: 'success',
        text: `Plano homologado (202): ${qtdCompras} compra(s) enviada(s) para a SAGA.`,
      });
      setRefresh((value) => value + 1);
    } catch (cause) {
      notify({ tone: 'error', text: cause instanceof Error ? cause.message : 'Não foi possível homologar o plano.' });
    } finally {
      setBusyHomologar(null);
    }
  };

  const planos = result?.data.items ?? [];
  return (
    <section className="content-panel">
      <div className="panel-heading">
        <div>
          <p className="eyebrow">Alocação e homologação (SAGA)</p>
          <h2>Planos de alocação</h2>
          <p>Gere a sugestão determinística de um edital publicado e homologue para disparar a SAGA.</p>
        </div>
        <button className="button button-secondary" type="button" onClick={onOpenDemo}>
          Abrir painel /demo ↗
        </button>
      </div>
      <form className="inline-form" onSubmit={gerarPlano}>
        <label>
          Edital publicado
          <select value={editalId} onChange={(event) => setEditalId(event.target.value)} required disabled={!editais?.data.items.length}>
            <option value="">Selecione um edital</option>
            {(editais?.data.items ?? []).map((edital) => (
              <option key={edital.id} value={edital.id}>{edital.titulo}</option>
            ))}
          </select>
        </label>
        <button className="button button-primary" disabled={busyCreate || !editalId}>
          {busyCreate ? 'Gerando…' : 'Gerar plano sugerido'}
        </button>
      </form>
      <LoadingLine loading={loading} />
      {error && <InlineError text={error} />}
      {editaisError && <InlineError text={`Falha ao carregar editais: ${editaisError}`} />}
      {result && planos.length === 0 && <p className="empty-state">Nenhum plano de alocação registrado para esta prefeitura.</p>}
      <div className="list-stack">
        {planos.map((plano) => (
          <div className="purchase-row" key={plano.id}>
            <div className="list-row">
              <span className="row-icon row-icon-field">A</span>
              <div className="row-main">
                <strong>{editalTitleById.get(plano.editalId) ?? `Edital ${shortId(plano.editalId)}`}</strong>
                <small>Plano {shortId(plano.id)} · v{plano.versao} · {plano.itens.length} item(ns)</small>
              </div>
              <StatusPill value={plano.status} />
              {plano.status === 'SUGERIDO' ? (
                <button
                  className="button button-small button-primary"
                  type="button"
                  disabled={busyHomologar === plano.id || plano.itens.length === 0}
                  onClick={() => void homologar(plano)}
                >
                  {busyHomologar === plano.id ? 'Homologando…' : 'Homologar'}
                </button>
              ) : (
                <button className="button button-small button-secondary" type="button" onClick={onOpenDemo}>
                  Ver SAGA
                </button>
              )}
            </div>
            {plano.itens.length > 0 && (
              <div className="purchase-detail">
                {plano.itens.map((item) => (
                  <p key={item.id}>
                    <span>Item {shortId(item.id)}:</span> {item.quantidade.valor} {item.quantidade.unidade} · {item.status}
                    {item.compraId ? ` · Compra ${shortId(item.compraId)} (${item.compraStatus ?? 'PENDENTE'})` : ''}
                  </p>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>
    </section>
  );
}

// Compras homologadas e o acompanhamento de cada uma. A lista vem do modelo de ESCRITA
// (GET /compras); o detalhe vem do modelo de LEITURA do CQRS (GET /compras/{id}/acompanhamento),
// atualizado pelos eventos da SAGA. Enquanto a compra está em andamento, o detalhe se atualiza sozinho.
function ComprasView({ base }: { base: '/prefeitura' | '/produtor' }) {
  const [refresh, setRefresh] = useState(0);
  const { result, loading, error } = useRemote<Page<Compra>>(`${base}/api/v1/compras?pagina=1&tamanho=50`, refresh);
  const compras = result?.data.items ?? [];
  const [selecionada, setSelecionada] = useState('');
  useEffect(() => {
    if (compras.length && !compras.some((c) => c.id === selecionada)) setSelecionada(compras[compras.length - 1].id);
  }, [compras, selecionada]);
  return (
    <section className="content-panel">
      <div className="panel-heading">
        <div>
          <p className="eyebrow">Compras homologadas</p>
          <h2>Compras e acompanhamento</h2>
          <p>Selecione uma compra para ver o acompanhamento, lido do modelo de leitura (CQRS).</p>
        </div>
        <button className="button button-secondary" type="button" onClick={() => setRefresh((v) => v + 1)}>Atualizar lista</button>
      </div>
      <LoadingLine loading={loading} />{error && <InlineError text={error} />}
      {result && compras.length === 0 && <p className="empty-state">Nenhuma compra homologada ainda. As compras nascem na homologação de um plano.</p>}
      <div className="list-stack">{compras.map((c) => (
        <article className={`list-row selectable-row ${c.id === selecionada ? 'row-selected' : ''}`} key={c.id} onClick={() => setSelecionada(c.id)}>
          <span className="row-icon row-icon-field">C</span>
          <div className="row-main"><strong>{c.snapshot?.produto ?? 'Compra'} · {c.snapshot?.escolaNome ?? 'Escola'}</strong><small>{c.snapshot?.editalTitulo ?? '—'} · {c.quantidade.valor} {c.quantidade.unidade} · {c.snapshot?.produtorNome ?? ''}</small></div>
          <StatusPill value={c.status} /><span className="row-price">{money(c.valorTotal.valor, c.valorTotal.moeda)}</span>
        </article>
      ))}</div>
      {selecionada && <AcompanhamentoPainel base={base} compraId={selecionada} />}
    </section>
  );
}

function AcompanhamentoPainel({ base, compraId }: { base: string; compraId: string }) {
  const [dados, setDados] = useState<Acompanhamento | null>(null);
  const [aviso, setAviso] = useState<string | null>(null);
  const [erro, setErro] = useState<string | null>(null);
  const carregar = useCallback(async () => {
    try {
      const resp = await getApi<Acompanhamento>(`${base}/api/v1/compras/${compraId}/acompanhamento`);
      setDados(resp.data);
      setAviso(null);
      setErro(null);
    } catch (cause) {
      // 503: a compra existe, mas o evento que cria a projeção ainda está a caminho.
      if (cause instanceof ApiError && cause.status === 503) {
        setAviso('Acompanhamento sendo atualizado pelos eventos da compra…');
      } else {
        setErro(cause instanceof Error ? cause.message : 'Falha ao carregar o acompanhamento.');
      }
    }
  }, [base, compraId]);
  useEffect(() => { setDados(null); void carregar(); }, [carregar]);
  // Atualiza sozinho até a compra chegar a um estado final (cancelada, ou recebida com pagamento
  // liberado). Assim a tela muda quando a escola confirma o recebimento em outra aba.
  const emAndamento = !dados || (dados.status !== 'CANCELADA'
    && !(dados.status === 'RECEBIDA' && dados.pagamento.status === 'LIBERADO'));
  useEffect(() => {
    if (!emAndamento) return;
    const timer = window.setInterval(() => void carregar(), 2000);
    return () => window.clearInterval(timer);
  }, [emAndamento, carregar]);
  return (
    <div className="cqrs-panel">
      <div className="saga-caption">
        <strong>Acompanhamento da compra {shortId(compraId)}</strong>
        {emAndamento && <span className="live-refresh"><i /> Atualizando automaticamente</span>}
      </div>
      {aviso && <p className="hint-panel">{aviso}</p>}
      {erro && <InlineError text={erro} />}
      {dados && (
        <>
          <div className="cqrs-grid">
            <div><span>Edital</span><strong>{dados.editalTitulo}</strong></div>
            <div><span>Escola</span><strong>{dados.escolaNome}</strong></div>
            <div><span>Produtor</span><strong>{dados.produtorNome}</strong></div>
            <div><span>Produto</span><strong>{dados.produto} · {dados.quantidade.valor} {dados.quantidade.unidade}</strong></div>
            <div><span>Status da compra</span><StatusPill value={dados.status} /></div>
            <div><span>Etapa da SAGA</span><StatusPill value={dados.etapaSaga} /></div>
            <div><span>Entrega</span>{dados.entrega ? <span><StatusPill value={dados.entrega.status} /> {dados.entrega.data ? formatDate(dados.entrega.data) : ''}</span> : <strong>Aguardando agendamento</strong>}</div>
            <div><span>Pagamento</span><StatusPill value={dados.pagamento.status} /></div>
          </div>
          <p className="cqrs-foot">Modelo de leitura (CQRS) · versão {dados.versao} · atualizado às {formatDateTime(dados.updatedAt)}</p>
        </>
      )}
    </div>
  );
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

// Entregas agendadas pela SAGA. A escola confirma o recebimento, o que libera o pagamento ao produtor.
function EntregasView({ papel, notify }: { papel: TokenClaims['papel']; notify: (notice: Notice) => void }) {
  const [refresh, setRefresh] = useState(0);
  const { result, loading, error } = useRemote<Page<Entrega>>('/prefeitura/api/v1/entregas?pagina=1&tamanho=50', refresh);
  const [busy, setBusy] = useState<string | null>(null);
  const confirmar = async (entrega: Entrega) => {
    setBusy(entrega.id);
    try {
      await mutateApi('POST', `/prefeitura/api/v1/entregas/${entrega.id}/recebimentos`, {});
      notify({ tone: 'success', text: 'Recebimento confirmado. O pagamento ao produtor será liberado.' });
      setRefresh((v) => v + 1);
    } catch (cause) {
      notify({ tone: 'error', text: cause instanceof Error ? cause.message : 'Não foi possível confirmar o recebimento.' });
    } finally {
      setBusy(null);
    }
  };
  return (
    <section className="content-panel">
      <PanelTitle eyebrow="Logística das escolas" title="Entregas" description="Entregas agendadas pela confirmação das compras. A escola confirma o recebimento na chegada dos alimentos." />
      {papel !== 'escola' && <p className="hint-panel">A confirmação de recebimento é feita pela escola: entre com o perfil Escola para confirmar.</p>}
      <LoadingLine loading={loading} />{error && <InlineError text={error} />}
      {result && result.data.items.length === 0 && <p className="empty-state">Nenhuma entrega agendada até o momento.</p>}
      <div className="list-stack">{(result?.data.items ?? []).map((e) => (
        <article className="list-row" key={e.id}>
          <span className="row-icon row-icon-blue">E</span>
          <div className="row-main"><strong>Entrega {shortId(e.id)} · compra {shortId(e.compraId)}</strong><small>Janela {formatDate(e.janela.inicio)} — {formatDate(e.janela.fim)}{e.recebidoEm ? ` · recebida ${formatDate(e.recebidoEm)}` : ''}</small></div>
          <StatusPill value={e.status} />
          {papel === 'escola' && e.status === 'AGENDADA' && (
            <button className="button button-small button-primary" type="button" disabled={busy === e.id} onClick={() => void confirmar(e)}>
              {busy === e.id ? 'Confirmando…' : 'Confirmar recebimento'}
            </button>
          )}
        </article>
      ))}</div>
    </section>
  );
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
    {tab === 'compras' && <ComprasView base="/produtor" />}
    {tab === 'assistente' && <AssistenteView />}
  </>;
}

function ProdutorOverview({ onSelect }: { onSelect: (tab: string) => void }) {
  const { result: ofertas, loading: ofertasLoading, error: ofertasError } = useRemote<Page<Oferta>>('/produtor/api/v1/ofertas?ativa=true');
  const { result: editais, loading: editaisLoading, error: editaisError } = useRemote<Page<Edital>>('/produtor/api/v1/editais?status=PUBLICADO');
  return <>
    <LoadingLine loading={ofertasLoading || editaisLoading} />{ofertasError && <InlineError text={`Falha ao carregar ofertas: ${ofertasError}`} />}{editaisError && <InlineError text={`Falha ao carregar editais: ${editaisError}`} />}
    <div className="producer-hero"><div><p className="eyebrow">Painel de produção</p><h2>O próximo contrato<br />pode começar aqui.</h2><p>Veja editais abertos e mantenha suas ofertas atualizadas.</p></div><div className="producer-hero-mark" aria-hidden="true"><span>CC</span><i /><i /><i /></div></div>
    <div className="stat-grid stat-grid-compact"><StatCard label="Editais abertos" value={editais ? String(editais.data.items.length) : '—'} detail="Oportunidades para conferir" accent="green" /><StatCard label="Ofertas ativas" value={ofertas ? String(ofertas.data.items.length) : '—'} detail="Sua produção disponível" accent="yellow" /><StatCard label="Assistente" value="Disponível" detail="Dúvidas do PNAE e editais abertos" accent="blue" /></div>
    <div className="section-heading"><div><p className="eyebrow">Para começar</p><h2>Escolha seu próximo passo</h2></div><span className="section-rule" /></div>
    <div className="attention-grid"><AttentionCard icon="01" title="Revise os editais" text="Confira produto, escola, quantidade e prazo de entrega." action="Explorar editais" onClick={() => onSelect('editais')} /><AttentionCard icon="02" title="Atualize sua oferta" text="Mantenha disponibilidade e unidade em dia." action="Gerenciar oferta" onClick={() => onSelect('ofertas')} /><AttentionCard icon="03" title="Tire uma dúvida" text="Pergunte sobre as regras do PNAE ou sobre editais abertos para o que você produz." action="Abrir assistente" onClick={() => onSelect('assistente')} /></div>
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

const SUGESTOES_ASSISTENTE = [
  'Qual o percentual mínimo da agricultura familiar no PNAE?',
  'Qual o limite de venda por agricultor familiar por ano?',
  'Quais editais estão abertos para mim?',
  'Tem edital aberto para arroz?',
];

// Assistente do produtor: RAG sobre os documentos do PNAE ou tool de editais abertos (dados reais).
function AssistenteView() {
  const [historico, setHistorico] = useState<Array<{ pergunta: string; resposta?: RespostaAssistente; erro?: string }>>([]);
  const [pergunta, setPergunta] = useState('');
  const [busy, setBusy] = useState(false);
  const enviar = async (texto: string) => {
    const limpa = texto.trim();
    if (limpa.length < 3 || busy) return;
    setBusy(true);
    setPergunta('');
    setHistorico((h) => [...h, { pergunta: limpa }]);
    try {
      const resposta = await mutateApi<RespostaAssistente>('POST', '/produtor/api/v1/assistente/perguntas', { pergunta: limpa });
      setHistorico((h) => h.map((item, i) => (i === h.length - 1 ? { ...item, resposta } : item)));
    } catch (cause) {
      const erro = cause instanceof Error ? cause.message : 'O assistente não respondeu.';
      setHistorico((h) => h.map((item, i) => (i === h.length - 1 ? { ...item, erro } : item)));
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="content-panel">
      <PanelTitle eyebrow="Assistente com IA" title="Tire suas dúvidas" description="Respostas com base na legislação do PNAE e nos editais abertos no CampoConecta. O modelo roda localmente." />
      <div className="chip-row">{SUGESTOES_ASSISTENTE.map((s) => <button key={s} type="button" className="chip" disabled={busy} onClick={() => void enviar(s)}>{s}</button>)}</div>
      <div className="assistant-thread">
        {historico.length === 0 && <p className="empty-state">Faça uma pergunta ou escolha uma das sugestões acima.</p>}
        {historico.map((item, i) => (
          <div key={i} className="assistant-turn">
            <p className="assistant-question">{item.pergunta}</p>
            {!item.resposta && !item.erro && <p className="loading-line">Consultando…</p>}
            {item.erro && <InlineError text={item.erro} />}
            {item.resposta && <RespostaCard resposta={item.resposta} />}
          </div>
        ))}
      </div>
      <form className="inline-form" onSubmit={(event) => { event.preventDefault(); void enviar(pergunta); }}>
        <label>Sua pergunta<input value={pergunta} onChange={(event) => setPergunta(event.target.value)} minLength={3} maxLength={500} placeholder="Ex.: Que documentos preciso para participar?" /></label>
        <button className="button button-primary" disabled={busy || pergunta.trim().length < 3}>{busy ? 'Consultando…' : 'Perguntar'}</button>
      </form>
    </section>
  );
}

function RespostaCard({ resposta }: { resposta: RespostaAssistente }) {
  return (
    <div className="assistant-answer">
      <div className="badge-row">
        <span className="badge">{resposta.rota === 'ferramenta' ? 'Editais do sistema (tool)' : 'Documentos do PNAE (RAG)'}</span>
        {resposta.usouCache && <span className="badge badge-cache">Do cache</span>}
        {resposta.usouFallback && <span className="badge badge-fallback" title={resposta.motivoFallback ?? ''}>Sem o modelo (fallback)</span>}
        <span className="badge badge-muted">{(resposta.latenciaMs / 1000).toFixed(1)} s</span>
      </div>
      <p className="assistant-text">{resposta.resposta}</p>
      {resposta.editais.length > 0 && (
        <div className="source-list">{resposta.editais.map((e) => (
          <div className="source-card" key={e.editalId}>
            <strong>{e.titulo}</strong>
            <small>Entrega até {formatDate(e.prazoEntrega)}</small>
            {e.itens.map((i, n) => <small key={n}>{i.produto}: faltam {i.saldo.valor} {i.saldo.unidade} · {i.escola}</small>)}
          </div>
        ))}</div>
      )}
      {resposta.fontes.length > 0 && (
        <details className="source-details">
          <summary>Fontes consultadas ({resposta.fontes.length})</summary>
          <div className="source-list">{resposta.fontes.map((f) => (
            <div className="source-card" key={f.indice}>
              <strong>[{f.indice}] <a href={f.fonte} target="_blank" rel="noreferrer">{f.documento}</a></strong>
              <small>{f.trecho}</small>
            </div>
          ))}</div>
        </details>
      )}
    </div>
  );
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
  const { result: planos, error: planosError } = useRemote<Page<PlanoAlocacao>>('/prefeitura/api/v1/planos-alocacao?pagina=1&tamanho=50', refresh);

  const comprasDosPlanos = useMemo(() => {
    const lista: Array<{ compraId: string; status: string; planoId: string }> = [];
    const vistos = new Set<string>();
    for (const plano of [...(planos?.data.items ?? [])].reverse()) {
      for (const item of plano.itens) {
        if (item.compraId && !vistos.has(item.compraId)) {
          vistos.add(item.compraId);
          lista.push({
            compraId: item.compraId,
            status: item.compraStatus ?? 'PENDENTE',
            planoId: plano.id,
          });
        }
      }
    }
    return lista;
  }, [planos]);

  const [selectedCompraId, setSelectedCompraId] = useState('');
  const [saga, setSaga] = useState<LinhaTempoSaga | null>(null);
  const [sagaLoading, setSagaLoading] = useState(false);
  const [sagaError, setSagaError] = useState<string | null>(null);

  useEffect(() => {
    if (comprasDosPlanos.length > 0 && !comprasDosPlanos.some((c) => c.compraId === selectedCompraId)) {
      setSelectedCompraId(comprasDosPlanos[0].compraId);
    }
  }, [comprasDosPlanos, selectedCompraId]);

  const carregarSaga = useCallback(async (compraId: string) => {
    if (!compraId) {
      setSaga(null);
      return;
    }
    setSagaLoading(true);
    setSagaError(null);
    try {
      const resp = await getApi<LinhaTempoSaga>(`/prefeitura/api/v1/compras/${compraId}/saga`);
      setSaga(resp.data);
    } catch (cause) {
      setSagaError(cause instanceof Error ? cause.message : 'Falha ao consultar linha do tempo da SAGA.');
    } finally {
      setSagaLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!selectedCompraId) return;
    void carregarSaga(selectedCompraId);
  }, [selectedCompraId, refresh, carregarSaga]);

  useEffect(() => {
    if (!selectedCompraId || !saga) return;
    if (saga.estado !== 'EM_ANDAMENTO' && saga.estado !== 'COMPENSANDO') return;
    const timer = window.setInterval(() => {
      void carregarSaga(selectedCompraId);
    }, 2000);
    return () => window.clearInterval(timer);
  }, [selectedCompraId, saga, carregarSaga]);

  const confirmadas = comprasDosPlanos.filter((c) => c.status === 'CONFIRMADA' || c.status === 'RECEBIDA').length;
  const canceladas = comprasDosPlanos.filter((c) => c.status === 'CANCELADA').length;

  return <>
    <PageHeading
      kicker="Verificação integrada"
      title="Linha do tempo da SAGA e serviços."
      description="Acompanhe em tempo real cada passo executado ou compensado nas homologações da prefeitura."
      action={<button className="button button-secondary" type="button" onClick={() => setRefresh((value) => value + 1)}>Atualizar status</button>}
    />
    <LoadingLine loading={loading || sagaLoading} />
    {error && <InlineError text={error} />}
    {proposalsError && <InlineError text={`Falha ao consultar propostas: ${proposalsError}`} />}
    {capabilitiesError && <InlineError text={`Falha ao consultar capacidades: ${capabilitiesError}`} />}
    {planosError && <InlineError text={`Falha ao consultar planos: ${planosError}`} />}
    <div className="demo-overview">
      <article><span>Editais publicados</span><strong>{dashboard ? dashboard.data.dashboard.editaisPublicados : '—'}</strong><small>Quantidade informada pelo BFF</small></article>
      <article><span>Propostas persistidas</span><strong>{proposals ? proposals.data.paginacao?.total ?? proposals.data.items.length : '—'}</strong><small>Consulta ao serviço de compras</small></article>
      <article><span>Compras homologadas</span><strong>{comprasDosPlanos.length}</strong><small>{confirmadas} confirmada(s) · {canceladas} cancelada(s)</small></article>
    </div>
    <div className="demo-grid">
      <section className="content-panel demo-saga">
        <div className="panel-heading">
          <div>
            <p className="eyebrow">Orquestração SAGA</p>
            <h2>Linha do tempo por compra</h2>
          </div>
          {comprasDosPlanos.length > 0 && (
            <select
              aria-label="Selecionar compra para ver a SAGA"
              value={selectedCompraId}
              onChange={(event) => setSelectedCompraId(event.target.value)}
            >
              {comprasDosPlanos.map((c) => (
                <option key={c.compraId} value={c.compraId}>
                  Compra {shortId(c.compraId)} · {c.status}
                </option>
              ))}
            </select>
          )}
        </div>
        {sagaError && <InlineError text={sagaError} />}
        {comprasDosPlanos.length === 0 ? (
          <p className="empty-state">Nenhuma compra homologada encontrada. Gere e homologue um plano na aba Planos para iniciar uma SAGA.</p>
        ) : saga && (
          <>
            <div className="saga-caption">
              <StatusPill value={saga.estado} />
              <span>Compra {shortId(saga.compraId)} · SAGA {shortId(saga.sagaId)}</span>
              {(saga.estado === 'EM_ANDAMENTO' || saga.estado === 'COMPENSANDO') && (
                <span className="live-refresh"><i /> Atualizando automaticamente</span>
              )}
            </div>
            {saga.motivoFalha && (
              <div className="failure-callout" role="status">
                <strong>Falha detectada na SAGA — compensação acionada</strong>
                <span>{saga.motivoFalha}</span>
              </div>
            )}
            <ol className="timeline">
              {saga.passos.map((passo) => {
                const isFailed = passo.estado === 'REJEITADO';
                const isComp = passo.tipo === 'COMPENSACAO';
                const itemClass = isFailed ? 'step-failed' : isComp ? 'step-compensation' : '';
                const mark = isFailed ? '✗' : isComp ? '↺' : passo.estado === 'CONCLUIDO' ? '✓' : '…';
                return (
                  <li key={passo.ordem} className={itemClass}>
                    <span className="timeline-mark" aria-hidden="true">{mark}</span>
                    <div>
                      <strong>{passo.ordem}. {passo.comando}</strong>
                      <small>{passo.servico} · {passo.tipo === 'COMPENSACAO' ? 'Compensação' : 'Execução'} · {formatDateTime(passo.atualizadoEm)}</small>
                    </div>
                    <span className="step-status">{passo.estado}</span>
                  </li>
                );
              })}
            </ol>
          </>
        )}
      </section>
      <section className="content-panel">
        <p className="eyebrow">Saúde dos serviços</p><h2>Disponibilidade consultada</h2>
        <div className="list-stack">
          <div className="list-row"><span className="row-icon row-icon-field">C</span><div className="row-main"><strong>Compras</strong><small>Healthcheck do serviço</small></div><StatusPill value={dashboard?.data.dashboard.compras.status ?? 'DESCONHECIDO'} /></div>
          <div className="list-row"><span className="row-icon row-icon-blue">E</span><div className="row-main"><strong>Entregas</strong><small>Healthcheck do serviço</small></div><StatusPill value={dashboard?.data.dashboard.entregas.status ?? 'DESCONHECIDO'} /></div>
          <div className="list-row"><span className="row-icon row-icon-sun">L</span><div className="row-main"><strong>Capacidades logísticas</strong><small>Janelas cadastradas</small></div><span className="row-price">{capabilities ? capabilities.data.paginacao?.total ?? capabilities.data.items.length : '—'}</span></div>
        </div>
      </section>
    </div>
    <MetricasAssistentePainel refresh={refresh} />
  </>;
}

// Indicadores do assistente (LLM como dependência falível): cache, fallback, latência e circuito.
function MetricasAssistentePainel({ refresh }: { refresh: number }) {
  const [auto, setAuto] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(() => setAuto((v) => v + 1), 3000);
    return () => window.clearInterval(timer);
  }, []);
  const { result, error } = useRemote<MetricasAssistente>('/prefeitura/api/v1/assistente/metricas', refresh + auto);
  const m = result?.data;
  const pct = (valor: number) => `${Math.round(valor * 100)}%`;
  const ms = (valor: number | null) => (valor === null ? '—' : `${(valor / 1000).toFixed(1)} s`);
  return (
    <section className="content-panel">
      <div className="panel-heading">
        <div><p className="eyebrow">Assistente com IA (modelo local)</p><h2>Resiliência e desempenho do LLM</h2></div>
        {m && <span className="metric-circuit">Circuito do LLM <StatusPill value={m.circuitoLlm.estado} /></span>}
      </div>
      {error && <InlineError text={error} />}
      {m && (
        <div className="demo-overview">
          <article><span>Perguntas respondidas</span><strong>{m.perguntas}</strong><small>{m.porRota.rag ?? 0} pelo RAG · {m.porRota.ferramenta ?? 0} pela tool</small></article>
          <article><span>Respostas do cache</span><strong>{m.cache.acertos}</strong><small>{pct(m.cache.taxaAcerto)} das perguntas</small></article>
          <article><span>Respostas sem o modelo (fallback)</span><strong>{m.fallback.respostas}</strong><small>{pct(m.fallback.taxa)} das perguntas</small></article>
          <article><span>Latência com o modelo</span><strong>{ms(m.latenciaModeloMs.p50)}</strong><small>p95 {ms(m.latenciaModeloMs.p95)} · base com {m.baseConhecimento.trechos} trechos</small></article>
        </div>
      )}
    </section>
  );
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
  // Data sem horário ("2026-12-01") é lida pelo JavaScript como meia-noite em UTC, o que no
  // fuso de Brasília vira o dia anterior. Meio-dia local evita essa troca de dia.
  const date = new Date(/^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T12:00:00` : value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString('pt-BR', { day: '2-digit', month: 'short' });
}

function formatDateTime(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function money(value: string, currency: string) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? new Intl.NumberFormat('pt-BR', { style: 'currency', currency }).format(parsed) : `${value} ${currency}`;
}

function shortId(value: string) {
  return value ? value.slice(0, 8) : '—';
}

export default App;
