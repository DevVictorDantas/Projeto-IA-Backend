# Empresta Aí — Backend

Sistema web para o dono controlar os objetos que empresta (CDs, video games, livros etc.): acervo, contatos, empréstimos, renovações, devoluções e atrasos.

Este repositório (GitHub: Projeto-IA-Backend) tem a API e os documentos do projeto; a raiz dele é a pasta `backend/`. O frontend é um repositório separado (Projeto-IA-Frontend), que no computador do dono fica ao lado, em `../frontend/`, com o próprio `CLAUDE.md` e o contrato da API que consome. Mudanças na API (rotas, campos, mensagens, cabeçalhos) devem ser refletidas no `../frontend/CLAUDE.md`.

## Referências do projeto

- `espec.md` — especificação do MVP (v1.0). É a fonte da verdade das regras: HU01–HU20, RN01–RN78, decisões D01–D42. Em caso de dúvida, vale a espec.
- `index.html` — protótipo funcional (HTML único, dados no localStorage). Serve de base para o comportamento e o visual do projeto real. Não tem os perfis Administrador/Dono (HU18–HU20); a criação de conta pelo visitante é a versão antiga (só e-mail e senha, entra direto); e as configurações ainda são as 3 marcas de pontos facultativos, sem a lista de datas não úteis editável. Nesses pontos vale a espec (RN57, RN77, RN78):
  - comentários `// RNxx` e `// HUxx` ligam cada trecho à regra da espec;
  - comentários `// LACUNA` marcam comportamentos que a espec não define (escolhas provisórias, não regras);
  - comentários `FORA DA ESPEC` marcam pedidos do dono que ainda não estão na espec (ex.: busca por nome na lista de objetos);
  - as funções puras do bloco `<script id="nucleo">` (datas, feriados, vencimento efetivo, situação, validações) e os casos de `<script id="testes">` são o ponto de partida da lógica e dos testes de aceite.
- `prompts.md` — registro dos prompts da fase de especificação. Não anexar novos prompts.
- A espec e o protótipo também têm uma cópia no repositório do frontend (`../frontend/docs/espec.md` e `../frontend/docs/prototipo.html`). A versão principal é a deste repositório: ao mudar `espec.md` ou `index.html` aqui, atualizar a cópia lá.

## Estrutura de pastas

API em Python (FastAPI), na raiz deste repositório:

- `app/main.py` — aplicação, tratamento de banco indisponível (503) e endpoint `/saude`;
- `app/db.py` — configuração e conexão com o banco: dicionário `CONFIG` com `os.getenv` + `python-dotenv`, lido de `.env` (modelo em `.env.example`; variáveis `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`, `DB_SSLMODE`, `DB_ADMIN_NAME`, ou `DATABASE_URL` (produção/Neon, tem prioridade); `API_DOCS=0` desliga `/docs` em produção; `FRONTEND_ORIGENS` libera o frontend no CORS em `main.py`), conexão psycopg2 (`conectar`) e a dependência `get_conexao` (uma conexão por requisição);
- `app/seguranca.py` — hash bcrypt, token JWT (`JWT_SECRET`, `JWT_EXPIRA_MINUTOS`) e as dependências `conta_atual`, `exigir_admin` e `exigir_permissao(modulo, operacao)`;
- `app/rotas/` — rotas da API, uma por área: `auth.py` (HU01: `POST /auth/criar-conta` (RN77, visitante, sempre perfil Dono), `POST /auth/entrar`, `GET /auth/eu`, `POST /auth/sair`), `contas.py` (HU18, só administrador; também guarda `erros_dos_dados_da_conta` e `gravar_conta`, usados pelo criar conta), `permissoes.py` (tela de permissões, FORA DA ESPEC), `objetos.py` (HU02–HU05, HU14: `/objetos`, `/objetos/{id}/historico`), `contatos.py` (HU06–HU07), `emprestimos.py` (HU08–HU12, HU17: `/emprestimos`, `/opcoes`, `/previa`, `/{id}/renovacoes`, `/{id}/devolucao`, `/{id}/nao-devolucao`), `painel.py` (HU13, HU15) e `configuracoes.py` (HU16: `/configuracoes/pontos-facultativos`, `PUT /configuracoes/pontos-facultativos/{chave}` (edição do ponto, RN57) e, pela RN78, `/configuracoes/datas-nao-uteis`);
- `app/servicos.py` — peças comuns das rotas: `momento_atual` (o "agora", substituível nos testes), `ErroRegra` (422/409 com `{"detail", "erros"}`), status do objeto (RN10), textos de prazo e `consulta()` para completar SQL base sem concatenar;
- `app/nucleo/validacoes.py` — validações puras portadas do protótipo, com as mensagens exatas da espec (LACUNAs marcadas);
- `app/nucleo/` — regras puras, sem banco nem HTTP (`datas.py`: feriados, vencimento efetivo, situação, textos de prazo);
- `db/schema.sql` — modelo do banco; `db/criar_banco.py` — no banco `DB_NAME`, que já precisa existir, aplica o `schema.sql` (cria só o que faltar) e cria o primeiro administrador (`ADMIN_EMAIL`, `ADMIN_USERNAME`, `ADMIN_SENHA`, RN65) se faltarem;
- `tests/` — pytest. Testes de aceite das HUs em `test_acervo.py`, `test_emprestimos.py` e `test_datas_nao_uteis.py` (RN57 e RN78, inclusive a separação entre contas); `test_rotas_protegidas.py` trava as únicas rotas públicas (`POST /auth/entrar`, `POST /auth/criar-conta`, `GET /saude`); com o relógio fixado pela fixture `hoje` e a conta `dono` já conectada (`conftest.py`). `conftest.py` cria um banco descartável `<DB_NAME>_teste` no PostgreSQL do `.env` (pula os testes de banco se ele estiver fora do ar).
- Documentos na raiz: `espec.md`, `prompts.md`, `CLAUDE.md`, `README.md` e o protótipo `index.html`.
- `render.yaml` — deploy da API no Render (Blueprint): build, start sem `--reload`, `/saude` como verificação, variáveis de produção. Banco no Neon, por `DATABASE_URL`; passo a passo no README.
- `venv/` (ambiente Python) e `.env` (senhas) ficam aqui, fora do Git.

## Stack

- **Backend:** Python com FastAPI.
- **Banco de dados:** PostgreSQL, acessado com psycopg2 e SQL puro (sem ORM). O modelo das tabelas está em `db/schema.sql` (seção 8 da espec). O banco `DB_NAME` já existe (não é criado pela API). A cada subida, `db/criar_banco.py` aplica o `schema.sql`, que é idempotente (`IF NOT EXISTS` em tipos, tabelas e índices; a carga das permissões usa `ON CONFLICT DO NOTHING`): cria só o que falta e não mexe no que existe nem nos dados. Não há ferramenta de migrações. A permissão CREATEDB só é necessária para os testes (banco `<DB_NAME>_teste`).
  - Ao mexer no `schema.sql`, mantenha tudo idempotente (`IF NOT EXISTS`, tipos dentro de `DO $$ ... EXCEPTION WHEN duplicate_object`). Tabela nova chega sozinha aos bancos em uso; coluna nova ou alterada numa tabela que já existe não: precisa de um `ALTER` à parte ou de recriar as tabelas.
  - Testes manuais com o sistema no ar usam outro banco descartável (ex.: `empresta_ai_manual`), nunca `<DB_NAME>_teste`, que o pytest apaga ao terminar.
- **Segurança:** autenticação com token JWT (PyJWT) e senhas guardadas com hash **bcrypt** (pwdlib, custo 12; senha de 8 a 72 caracteres, pelo limite do bcrypt). Senhas antigas em argon2 ainda são aceitas e regravadas em bcrypt no próximo login. Nos testes, o bcrypt usa custo 4 (fixture `bcrypt_rapido`). Só `POST /auth/entrar`, `POST /auth/criar-conta` e `GET /saude` são públicas; toda outra rota exige token válido (RN01) e filtra pela conta: a do token, para o perfil Dono (RN03), ou a conta escolhida, para o administrador (RN72).
- **Perfis (RN63–RN73, RN77):** Administrador e Dono. O administrador cadastra contas de qualquer perfil (`exigir_admin`); o visitante só cria a própria conta, sempre Dono (`POST /auth/criar-conta`, sem campo de perfil). Conferir conta ativa, perfil e permissão a cada requisição (RN66), não só no login.
- **Permissões por perfil e módulo — FORA DA ESPEC (substituem RN68–RN70 no código; a espec não foi alterada a pedido do dono):** tela só do administrador (`/permissoes`) com, para cada perfil (inclusive Administrador) e módulo (`objetos`, `contatos`, `emprestimos`, `pontos_facultativos`), as marcas cadastrar, consultar, editar, excluir e **exclusivo dono** (marcado = também vê e opera nos dados das outras contas; desmarcado = só a própria). O botão "Salvar perfil" é um `PUT /permissoes/{perfil}` com todos os módulos, gravado de uma vez. Gerenciar contas e permissões é sempre do administrador. Toda rota de dados usa `Depends(exigir_permissao(modulo, operacao))`, que devolve um `Acesso`: `filtro_conta()` nas listagens, `pode_agir_na_conta()` antes de editar/excluir um registro e `conta_alvo` ao cadastrar; `?conta=<id>` escolhe a conta. Em empréstimos: registrar = cadastrar; renovar, devolução e não devolução = editar.
- **Sessão (RN74–RN76):** login com e-mail ou username (sem diferenciar maiúsculas). A sessão acaba após 60 minutos **sem uso**: o token JWT vale 60 minutos, e cada requisição autenticada — aceita ou recusada (422/409/403/404) — devolve um token novo nos cabeçalhos `X-Token` e `X-Token-Expira-Em` (middleware `renovar_sessao` em `main.py`). `POST /auth/sair` invalida no servidor todos os tokens já emitidos da conta (coluna `conta.sessao_valida_desde`); a redefinição de senha pelo administrador faz o mesmo. O frontend troca o token guardado a cada resposta e volta para a tela de entrar quando `X-Token-Expira-Em` passar (no CORS, expor esses dois cabeçalhos).
- **Erros da API:** sempre `{"detail": "<mensagem da espec>"}`. Regras da espec são conferidas na rota, com a mensagem exata; pedido fora do formato vira 422 `{"detail": "Dados inválidos", "campos": [...]}`.
- **SQL injection:**
  - Todo valor vindo de fora vai como parâmetro: `cur.execute("... WHERE id = %s", (valor,))`. Nunca monte o SQL com f-string, `%`, `+` ou `.format` (o teste `tests/test_sql_seguro.py` barra isso).
  - Nome de tabela ou coluna variável (ex.: ordenação) só a partir de uma lista fixa do código, com `psycopg2.sql.Identifier`.
  - Busca com `ILIKE` usa `padrao_like(texto)` de `app/db.py`, para que `%` e `_` digitados sejam texto e não curinga.
  - A entrada é validada por modelos Pydantic (tipo e tamanho) antes de chegar ao SQL.
  - Erros do banco viram `{"detail": "Erro interno"}` (500) sem detalhes para o cliente; o detalhe fica só no log.
  - Cada comando tem limite de 10 s (`statement_timeout`).
- **Frontend (outro repositório):** React + Vite em TypeScript, em `http://localhost:5173` (origem liberada no CORS por `FRONTEND_ORIGENS`).

### Ambiente e ferramentas

- **Python:** ambiente virtual em `venv/` (Python 3.14), com pip. Ativar com `source venv/bin/activate`. Dependências em `requirements.txt` (`pip install -r requirements.txt`). Um venv não pode ser movido ou renomeado; se mudar de lugar, recriar.
- **Criar as tabelas à mão (opcional):** `python -m db.criar_banco` (o banco `DB_NAME` já precisa existir).
- **Rodar a API:** com o venv ativo, `uvicorn app.main:app --reload`; documentação em `http://localhost:8000/docs`.
- **Rodar os testes:** `python -m pytest`.
- **Testes do backend:** pytest (padrão do FastAPI).
- **Frontend:** comandos e ferramentas (npm, Vitest) estão no `../frontend/CLAUDE.md`.

## Regras que o código deve respeitar (resumo da espec)

- "Hoje", vencimentos e atrasos usam o horário de Brasília (America/Sao_Paulo), nunca o fuso do computador (RN22, RN24).
- Feriados nacionais e pontos facultativos (Carnaval, Cinzas, Corpus Christi) são calculados para qualquer ano, sem tabela manual (RN25). As outras datas não úteis que o dono cadastra (RN78, tabela `data_nao_util`) e as datas de ponto editadas para um ano (RN57, tabela `ponto_facultativo_data`; nome e justificativa em `ponto_facultativo_ajuste`) entram no mesmo cálculo de dia útil, via `confs_das_contas`. Tudo é por conta (RN03).
- Os cálculos de data recebem o momento atual como entrada, nunca leem o relógio direto (seção 10, Testabilidade).
- Status do objeto e situação do empréstimo são calculados, não gravados (D05).
- Mensagens de erro e validação seguem exatamente os critérios de aceite da espec.
- Interface em português do Brasil; datas no formato DD/MM/AAAA.
- FORA DA ESPEC (decisões do dono): a data limite de um empréstimo, inclusive depois de renovações, vai no máximo até 31/12/2100 ("O prazo é longo demais: a data limite passaria do ano 2100"); `GET /emprestimos` sem filtro, ou com `?situacao=` vazio, traz todos os empréstimos. A tela de empréstimos abre sem filtro (mostrando tudo) no primeiro acesso e depois mantém as situações que o usuário marcou (substitui a RN43, que abria em Vigente e Atrasado).

## Convenções

- Commits e push são feitos exclusivamente pelo dono (na branch `main`). Não commitar nem fazer push.
- Dois repositórios Git lado a lado na pasta de trabalho `Projeto-IA/`: `backend/` (este; `origin` = Projeto-IA-Backend, antigo Projeto-IA-Curso) e `frontend/` (`origin` = Projeto-IA-Frontend). Commits de cada um são feitos dentro da própria pasta.
