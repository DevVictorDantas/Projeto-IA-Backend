-- =============================================================================
-- Empresta Aí — esquema do banco de dados (PostgreSQL 15+)
-- Fonte: espec.md, seção 8 (Modelo de dados). Comentários RNxx/Dxx apontam a regra.
--
-- Não são gravados (calculados pela aplicação):
--   status do objeto (RN10), situação do empréstimo (D05), vencimento efetivo (RN26),
--   dias faltantes (RN23), dias de atraso de empréstimo em aberto (RN28),
--   tempo emprestado (RN52), prazo próximo (RN45), feriados e pontos facultativos (RN25).
--
-- RN03 (cada conta de perfil Dono vê só os próprios dados) e RN72 (o administrador escolhe
-- a conta em que trabalha) são garantidas pela API: toda consulta filtra por conta_id.
-- O banco garante que objeto e contato pertencem a uma conta e que o empréstimo liga
-- objeto e contato da mesma conta (RN73).
-- RN67 (sempre um administrador ativo) e as permissões por perfil também são verificadas na API.
--
-- O banco (DB_NAME) já existe; este arquivo cria só os tipos, tabelas e índices que faltarem
-- (IF NOT EXISTS) e roda a cada subida da API sem mexer no que já existe nem nos dados.
-- Coluna nova numa tabela que já existe: ALTER TABLE ... ADD COLUMN IF NOT EXISTS logo após a tabela.
-- =============================================================================

BEGIN;

-- Os tipos enumerados ficam em db/tipos.sql, aplicado antes deste arquivo (valor novo de enum
-- não pode ser usado na mesma transação em que é criado).

-- -----------------------------------------------------------------------------
-- Conta (administrador ou dono)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS conta (
    id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email                   text         NOT NULL,
    username                text         NOT NULL,                -- RN74; a entrada aceita e-mail ou username (RN75)
    senha_hash              text         NOT NULL,               -- nunca a senha em texto puro (seção 10)
    perfil                  perfil_conta NOT NULL DEFAULT 'Dono', -- RN63
    ativa                   boolean      NOT NULL DEFAULT true,   -- RN66
    -- HU01 "Sair": tokens emitidos antes deste momento não valem mais (também na troca de senha).
    sessao_valida_desde     timestamptz,
    carnaval_nao_util       boolean     NOT NULL DEFAULT true,   -- RN57, RN58
    cinzas_nao_util         boolean     NOT NULL DEFAULT false,  -- RN57, RN58
    corpus_christi_nao_util boolean     NOT NULL DEFAULT true,   -- RN57, RN58
    criado_em               timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT conta_email_formato CHECK (email ~ '^[^\s@]+@[^\s@]+\.[^\s@]+$'),
    -- RN74: 3 a 30 caracteres, letras sem acento, números, ponto, hífen ou sublinhado (sem "@")
    CONSTRAINT conta_username_formato CHECK (username ~ '^[A-Za-z0-9._-]{3,30}$')
);
-- RN02: e-mail único. LACUNA (RN02): a espec não diz se maiúsculas contam; aqui não contam.
CREATE UNIQUE INDEX IF NOT EXISTS conta_email_unico ON conta (lower(email));
CREATE UNIQUE INDEX IF NOT EXISTS conta_username_unico ON conta (lower(username));   -- RN74: sem diferenciar maiúsculas

-- -----------------------------------------------------------------------------
-- Permissões por perfil e módulo — FORA DA ESPEC (pedido do dono; substitui RN68–RN70).
-- O administrador marca, para cada perfil e módulo, o que o perfil pode fazer. Gerenciar contas
-- e permissões é sempre exclusivo do perfil Administrador e não depende desta tabela.
--   cadastrar/consultar/editar/excluir: operações no módulo. Em empréstimos, registrar = cadastrar;
--     renovar, registrar devolução e registrar não devolução = editar. Em pontos_facultativos só
--     consultar e editar fazem sentido.
--   exclusivo_dono: MARCADO = também vê (e opera, conforme as outras marcas) os dados das outras
--     contas; DESMARCADO = só os dados da própria conta.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS permissao_perfil (
    perfil         perfil_conta     NOT NULL,
    modulo         modulo_permissao NOT NULL,
    cadastrar      boolean          NOT NULL DEFAULT true,
    consultar      boolean          NOT NULL DEFAULT true,
    editar         boolean          NOT NULL DEFAULT true,
    excluir        boolean          NOT NULL DEFAULT true,
    exclusivo_dono boolean          NOT NULL DEFAULT false,
    PRIMARY KEY (perfil, modulo)
);
-- Padrão = comportamento da espec: o dono faz tudo só na própria conta (RN03); o administrador
-- faz tudo em qualquer conta (RN72).
-- Contato (quem pegou emprestado) só tem a área "Peguei emprestado" (ver e usar código/informar
-- devolução); o Dono também a tem. Editar e excluir não têm uso nesse módulo.
INSERT INTO permissao_perfil (perfil, modulo, cadastrar, consultar, editar, excluir, exclusivo_dono)
SELECT p, m,
       p <> 'Contato' OR m = 'peguei_emprestado',
       p <> 'Contato' OR m = 'peguei_emprestado',
       p = 'Administrador' OR (p = 'Dono' AND m <> 'peguei_emprestado'),
       p = 'Administrador' OR (p = 'Dono' AND m <> 'peguei_emprestado'),
       p = 'Administrador'
FROM unnest(enum_range(NULL::perfil_conta)) AS p, unnest(enum_range(NULL::modulo_permissao)) AS m
ON CONFLICT (perfil, modulo) DO NOTHING;  -- não desfaz o que o administrador já marcou

-- -----------------------------------------------------------------------------
-- Objeto
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS objeto (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    conta_id           uuid               NOT NULL REFERENCES conta (id) ON DELETE CASCADE,
    nome               text               NOT NULL,
    categoria          categoria_objeto   NOT NULL,              -- RN07
    estado_conservacao estado_conservacao NOT NULL,              -- RN08; atualizado na devolução (RN35)
    criado_em          timestamptz        NOT NULL DEFAULT now(),
    atualizado_em      timestamptz        NOT NULL DEFAULT now(),
    -- RN06: 1 a 100 caracteres, desconsiderando espaços nas pontas
    CONSTRAINT objeto_nome_tamanho CHECK (char_length(btrim(nome)) BETWEEN 1 AND 100),
    CONSTRAINT objeto_id_conta_unico UNIQUE (id, conta_id)   -- alvo da FK composta do empréstimo (RN73)
);
CREATE INDEX IF NOT EXISTS objeto_conta_idx ON objeto (conta_id);
-- Observação do objeto (detalhes técnicos), acrescentada depois: bancos antigos ganham a coluna aqui.
ALTER TABLE objeto ADD COLUMN IF NOT EXISTS observacao text
    CONSTRAINT objeto_obs_tamanho CHECK (observacao IS NULL OR char_length(observacao) <= 500);

-- RN79: foto opcional do objeto, cadastrada pelo dono para mostrar o estado dele. Uma por objeto
-- agora; fica numa tabela própria para permitir outras fotos no futuro. A API grava a foto já
-- tratada (WebP, até 1024 px, sem metadados). A separação por conta vem do objeto (RN03).
CREATE TABLE IF NOT EXISTS objeto_foto (
    objeto_id     uuid PRIMARY KEY REFERENCES objeto (id) ON DELETE CASCADE,
    conteudo      bytea       NOT NULL,
    largura       integer     NOT NULL,
    altura        integer     NOT NULL,
    atualizada_em timestamptz NOT NULL DEFAULT now()
);

-- -----------------------------------------------------------------------------
-- Contato
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS contato (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    conta_id    uuid NOT NULL REFERENCES conta (id) ON DELETE CASCADE,
    nome        text NOT NULL,
    telefone    text,                                            -- opcional; formato validado na API (RN12)
    email       text,                                            -- opcional (RN12)
    observacao  text,
    CONSTRAINT contato_nome_tamanho  CHECK (char_length(btrim(nome)) BETWEEN 1 AND 100),  -- RN12
    CONSTRAINT contato_email_formato CHECK (email IS NULL OR email ~ '^[^\s@]+@[^\s@]+\.[^\s@]+$'),
    CONSTRAINT contato_obs_tamanho   CHECK (observacao IS NULL OR char_length(observacao) <= 500),
    CONSTRAINT contato_id_conta_unico UNIQUE (id, conta_id)  -- alvo da FK composta do empréstimo (RN73)
);
CREATE INDEX IF NOT EXISTS contato_conta_idx ON contato (conta_id);

-- Quem pegou emprestado usa o sistema: o contato fica ligado à conta da pessoa depois que ela usa
-- o código de convite gerado pelo dono. Uma conta liga a no máximo um contato de cada dono.
ALTER TABLE contato ADD COLUMN IF NOT EXISTS conta_ligada_id uuid REFERENCES conta (id) ON DELETE SET NULL;
-- (o índice único da ligação é por comunidade: contato_ligacao_unica_comunidade, no fim do arquivo)
CREATE INDEX IF NOT EXISTS contato_conta_ligada_idx ON contato (conta_ligada_id);

-- Convite do contato: código de uso único, válido por 7 dias; gerar de novo troca o código.
CREATE TABLE IF NOT EXISTS convite_contato (
    contato_id uuid PRIMARY KEY REFERENCES contato (id) ON DELETE CASCADE,
    codigo     text        NOT NULL UNIQUE,                 -- 8 caracteres, sem hífen
    expira_em  timestamptz NOT NULL,
    criado_em  timestamptz NOT NULL DEFAULT now()
);

-- Códigos errados (limite de 10 por hora, por conta ou, no criar conta, por IP).
CREATE TABLE IF NOT EXISTS tentativa_convite (
    id       bigserial PRIMARY KEY,
    conta_id uuid REFERENCES conta (id) ON DELETE CASCADE,
    ip       text,
    em       timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS tentativa_convite_conta_idx ON tentativa_convite (conta_id, em);
CREATE INDEX IF NOT EXISTS tentativa_convite_ip_idx ON tentativa_convite (ip, em);

-- -----------------------------------------------------------------------------
-- Empréstimo
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS emprestimo (
    id                         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    conta_id                   uuid NOT NULL REFERENCES conta (id) ON DELETE CASCADE,    -- RN03, RN73
    objeto_id                  uuid NOT NULL,                                             -- FK composta abaixo
    contato_id                 uuid,                                                      -- FK composta abaixo
    data_emprestimo            date NOT NULL,                                             -- RN15, RN16 (validadas na API)
    prazo_dias                 integer NOT NULL,                                          -- prazo original (RN17)
    data_limite                date NOT NULL,                                             -- RN18; muda nas renovações (RN30)
    estado_conservacao_saida   estado_conservacao NOT NULL,                               -- RN19: cópia no momento da saída
    observacao                 text,                                                      -- RN21
    encerramento               tipo_encerramento,                                         -- NULL = em aberto
    data_devolucao             date,                                                      -- RN33, RN34
    estado_conservacao_retorno estado_conservacao,                                        -- RN33
    solicitada_pelo_dono       boolean NOT NULL DEFAULT false,                            -- RN37
    justificativa_devolucao    text,                                                      -- RN37
    data_prevista_devolucao    date,                                                      -- RN39, RN40
    motivo_nao_devolucao       text,                                                      -- RN39
    dias_atraso_devolucao      integer,                                                   -- RN36: gravado no registro (RN59, D31)
    encerrado_em               timestamptz,                                               -- momento do registro do encerramento
    -- LACUNA (seção 8, RN55): a espec não diz como lembrar quais textos foram apagados
    -- na exclusão do contato. Guarda o nome das colunas apagadas, para exibir
    -- "Texto removido junto com o contato" só onde havia texto.
    textos_removidos           text[] NOT NULL DEFAULT '{}',
    -- LACUNA (RN10, RN50): a espec não define desempate entre empréstimos da mesma data;
    -- usa-se a ordem de registro.
    criado_em                  timestamptz NOT NULL DEFAULT now(),

    -- RN73: objeto e contato da mesma conta do empréstimo.
    -- RN56: o histórico sai com o objeto. RN54: excluir o contato só apaga contato_id ("Contato removido").
    CONSTRAINT emp_objeto_mesma_conta  FOREIGN KEY (objeto_id, conta_id)
        REFERENCES objeto (id, conta_id) ON DELETE CASCADE,
    CONSTRAINT emp_contato_mesma_conta FOREIGN KEY (contato_id, conta_id)
        REFERENCES contato (id, conta_id) ON DELETE SET NULL (contato_id),

    CONSTRAINT emp_prazo_minimo      CHECK (prazo_dias >= 1),                                      -- RN17
    CONSTRAINT emp_data_limite       CHECK (data_limite >= data_emprestimo + prazo_dias),          -- RN18 + renovações (RN30)
    CONSTRAINT emp_obs_tamanho       CHECK (observacao IS NULL OR char_length(observacao) <= 500), -- RN21
    CONSTRAINT emp_justif_tamanho    CHECK (justificativa_devolucao IS NULL
                                            OR char_length(btrim(justificativa_devolucao)) BETWEEN 5 AND 500),  -- RN37
    CONSTRAINT emp_motivo_tamanho    CHECK (motivo_nao_devolucao IS NULL
                                            OR char_length(btrim(motivo_nao_devolucao)) BETWEEN 5 AND 500),     -- RN39
    CONSTRAINT emp_textos_removidos  CHECK (textos_removidos <@
                                            ARRAY['observacao', 'justificativa_devolucao', 'motivo_nao_devolucao']::text[]),
    CONSTRAINT emp_dias_atraso       CHECK (dias_atraso_devolucao IS NULL OR dias_atraso_devolucao >= 0),

    -- Campos de encerramento coerentes com o tipo de encerramento (seção 8)
    CONSTRAINT emp_em_aberto CHECK (
        encerramento IS NOT NULL OR (
            data_devolucao IS NULL AND estado_conservacao_retorno IS NULL AND NOT solicitada_pelo_dono
            AND justificativa_devolucao IS NULL AND data_prevista_devolucao IS NULL
            AND motivo_nao_devolucao IS NULL AND dias_atraso_devolucao IS NULL AND encerrado_em IS NULL)
    ),
    CONSTRAINT emp_devolvido CHECK (
        encerramento IS DISTINCT FROM 'Devolvido' OR (
            data_devolucao IS NOT NULL AND data_devolucao >= data_emprestimo                  -- RN34
            AND estado_conservacao_retorno IS NOT NULL                                         -- RN33
            AND dias_atraso_devolucao IS NOT NULL                                              -- RN36
            AND encerrado_em IS NOT NULL
            AND data_prevista_devolucao IS NULL AND motivo_nao_devolucao IS NULL
            -- RN37: justificativa obrigatória se solicitada pelo dono (salvo se apagada com o contato, RN55)
            AND (NOT solicitada_pelo_dono OR justificativa_devolucao IS NOT NULL
                 OR 'justificativa_devolucao' = ANY (textos_removidos))
            AND (solicitada_pelo_dono OR justificativa_devolucao IS NULL))
    ),
    CONSTRAINT emp_nao_devolvido CHECK (
        encerramento IS DISTINCT FROM 'Não devolvido' OR (
            data_prevista_devolucao IS NOT NULL AND data_prevista_devolucao >= data_emprestimo -- RN40
            AND (motivo_nao_devolucao IS NOT NULL                                               -- RN39
                 OR 'motivo_nao_devolucao' = ANY (textos_removidos))                            -- RN55
            AND encerrado_em IS NOT NULL
            AND data_devolucao IS NULL AND estado_conservacao_retorno IS NULL
            AND NOT solicitada_pelo_dono AND justificativa_devolucao IS NULL
            AND dias_atraso_devolucao IS NULL)
    )
);
-- Cancelamento (substitui a exclusão): o empréstimo fica salvo, mas deixa de contar para tudo.
ALTER TABLE emprestimo ADD COLUMN IF NOT EXISTS cancelado_em  timestamptz;
ALTER TABLE emprestimo ADD COLUMN IF NOT EXISTS cancelado_por uuid REFERENCES conta (id);
-- RN05: no máximo um empréstimo em aberto (nem encerrado, nem cancelado) por objeto
DROP INDEX IF EXISTS emprestimo_um_aberto_por_objeto;
CREATE UNIQUE INDEX IF NOT EXISTS emprestimo_um_aberto_por_objeto ON emprestimo (objeto_id)
    WHERE encerramento IS NULL AND cancelado_em IS NULL;
CREATE INDEX IF NOT EXISTS emprestimo_objeto_idx  ON emprestimo (objeto_id, data_emprestimo DESC);   -- histórico (RN50), RN16
CREATE INDEX IF NOT EXISTS emprestimo_contato_idx ON emprestimo (contato_id) WHERE contato_id IS NOT NULL;  -- RN11, RN20
CREATE INDEX IF NOT EXISTS emprestimo_abertos_idx ON emprestimo (conta_id, data_limite) WHERE encerramento IS NULL AND cancelado_em IS NULL;  -- painel (RN44), lista (RN43)

-- -----------------------------------------------------------------------------
-- Renovação
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS renovacao (
    id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    emprestimo_id        uuid    NOT NULL REFERENCES emprestimo (id) ON DELETE CASCADE,  -- RN60: sai com o empréstimo
    data_renovacao       date    NOT NULL,                                                -- RN31
    dias_adicionais      integer NOT NULL,                                                -- RN30
    data_limite_anterior date    NOT NULL,                                                -- RN31
    data_limite_nova     date    NOT NULL,                                                -- RN31
    CONSTRAINT ren_dias_minimo CHECK (dias_adicionais >= 1),                              -- RN30
    CONSTRAINT ren_nova_data   CHECK (data_limite_nova = data_limite_anterior + dias_adicionais)  -- RN30
);
CREATE INDEX IF NOT EXISTS renovacao_emprestimo_idx ON renovacao (emprestimo_id, data_renovacao);

-- -----------------------------------------------------------------------------
-- Devolução informada por quem pegou emprestado, com foto obrigatória (aviso até o dono confirmar
-- ou recusar). Recusado: recusado_em preenchido, para avisar quem informou. Sai com o empréstimo.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS aviso_devolucao (
    emprestimo_id  uuid PRIMARY KEY REFERENCES emprestimo (id) ON DELETE CASCADE,
    data_devolucao date        NOT NULL,
    comentario     text,
    foto           bytea,                                              -- já tratada (RN79); some ao recusar
    informado_por  uuid REFERENCES conta (id) ON DELETE SET NULL,
    informado_em   timestamptz NOT NULL,
    recusado_em    timestamptz,
    CONSTRAINT aviso_comentario_tamanho CHECK (comentario IS NULL OR char_length(comentario) <= 500)
);

-- Foto da devolução (a do aviso, na confirmação, ou a que o dono anexou ao registrar).
CREATE TABLE IF NOT EXISTS emprestimo_foto_devolucao (
    emprestimo_id uuid PRIMARY KEY REFERENCES emprestimo (id) ON DELETE CASCADE,
    conteudo      bytea       NOT NULL,
    atualizada_em timestamptz NOT NULL DEFAULT now()
);

-- -----------------------------------------------------------------------------
-- Outras datas não úteis da conta (RN78): cadastradas pelo dono, além dos feriados
-- nacionais e dos pontos facultativos marcados (RN57).
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS data_nao_util (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    conta_id      uuid    NOT NULL REFERENCES conta (id) ON DELETE CASCADE,  -- RN03, RN72
    data          date    NOT NULL,
    nome          text    NOT NULL,                                          -- RN78: 1 a 60 caracteres
    justificativa text,                                                      -- RN78: opcional, até 200
    CONSTRAINT dnu_nome_tamanho CHECK (char_length(nome) BETWEEN 1 AND 60),
    CONSTRAINT dnu_justificativa_tamanho CHECK (char_length(justificativa) <= 200)
);
-- RN78: sem data repetida — índice data_nao_util_unica_comunidade, por comunidade, no fim do arquivo.
-- Período (vários dias de feriado): data = inicial, data_fim = final (NULL = um dia só). A API impede
-- que períodos e datas da conta se sobreponham.
ALTER TABLE data_nao_util ADD COLUMN IF NOT EXISTS data_fim date
    CONSTRAINT dnu_periodo CHECK (data_fim IS NULL OR (data_fim > data AND data_fim - data < 60));

-- -----------------------------------------------------------------------------
-- Ajustes do dono nos pontos facultativos (RN57): nome e justificativa (valem todo ano) e datas
-- editadas para um ano (sem linha para o ano = datas calculadas pelo sistema, RN25).
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ponto_facultativo_ajuste (
    conta_id      uuid NOT NULL REFERENCES conta (id) ON DELETE CASCADE,
    chave         text NOT NULL,
    nome          text NOT NULL,
    justificativa text,
    PRIMARY KEY (conta_id, chave),
    CONSTRAINT pfa_chave CHECK (chave IN ('carnaval', 'cinzas', 'corpus_christi')),
    CONSTRAINT pfa_nome_tamanho CHECK (char_length(nome) BETWEEN 1 AND 60),
    CONSTRAINT pfa_justificativa_tamanho CHECK (char_length(justificativa) <= 200)
);

CREATE TABLE IF NOT EXISTS ponto_facultativo_data (
    conta_id uuid    NOT NULL REFERENCES conta (id) ON DELETE CASCADE,
    chave    text    NOT NULL,
    ano      integer NOT NULL,
    datas    date[]  NOT NULL,
    PRIMARY KEY (conta_id, chave, ano),
    CONSTRAINT pfd_chave CHECK (chave IN ('carnaval', 'cinzas', 'corpus_christi')),
    CONSTRAINT pfd_datas CHECK (cardinality(datas) BETWEEN 1 AND 2)
);

-- =============================================================================
-- Comunidades (multi-tenant). Cada conta participa de comunidades (participacao, com papel e
-- situação); todos os dados ficam numa comunidade (comunidade_id) e o PostgreSQL isola as
-- comunidades com Row-Level Security: a API define app.comunidade_id na transação do pedido e
-- cada tabela de dados só mostra e só aceita linhas dessa comunidade. conta, comunidade e
-- participacao são tabelas de plataforma, fora do RLS (filtradas no código).
-- Tudo idempotente, nesta ordem: detecção do banco antigo -> tabelas novas -> coluna da conta -> comunidade inicial e
-- participações (migração de bancos em uso) -> comunidade_id nas tabelas de dados -> FKs
-- compostas -> permissões por comunidade -> índices únicos por comunidade -> RLS por último.
-- =============================================================================

-- Banco no formato antigo (de antes das comunidades) = ainda não tem a tabela participacao e já
-- tem contas. Detectado uma vez, ANTES de criar as tabelas novas, e guardado só nesta transação.
-- Só nesse caso a migração cria a "Comunidade inicial" e as participações. Instalação nova nunca
-- cria comunidade sozinha (a plataforma cria pelo POST /comunidades), nem quando todas as
-- comunidades forem apagadas.
DO $$ BEGIN
    IF to_regclass('public.participacao') IS NULL AND EXISTS (SELECT 1 FROM conta) THEN
        PERFORM set_config('empresta.migrar_banco_antigo', 'sim', true);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS comunidade (
    id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    nome      text        NOT NULL,
    ativa     boolean     NOT NULL DEFAULT true,
    criado_em timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS comunidade_nome_unico ON comunidade (lower(nome));  -- sem diferenciar maiúsculas

-- Uso pessoal: comunidade criada automaticamente para UMA conta (a administradora e única participante),
-- para o dono controlar os próprios empréstimos sem entrar em nenhuma comunidade. Na tela chama-se
-- "Uso pessoal"; nunca aparece como comunidade (busca, pedido de participação).
ALTER TABLE comunidade ADD COLUMN IF NOT EXISTS pessoal boolean NOT NULL DEFAULT false;
ALTER TABLE comunidade ADD COLUMN IF NOT EXISTS dono_pessoal_id uuid REFERENCES conta (id) ON DELETE CASCADE;
CREATE UNIQUE INDEX IF NOT EXISTS comunidade_pessoal_unica ON comunidade (dono_pessoal_id) WHERE pessoal;  -- um por conta

-- Participação da conta numa comunidade. Os pontos facultativos (RN57) são por participação:
-- o calendário do dono é por comunidade.
CREATE TABLE IF NOT EXISTS participacao (
    id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    conta_id                uuid                  NOT NULL REFERENCES conta (id) ON DELETE CASCADE,
    comunidade_id           uuid                  NOT NULL REFERENCES comunidade (id) ON DELETE CASCADE,
    papel                   papel_comunidade      NOT NULL DEFAULT 'Membro',
    situacao                situacao_participacao NOT NULL DEFAULT 'Pendente',
    pedido_em               timestamptz           NOT NULL DEFAULT now(),
    decidido_em             timestamptz,
    decidido_por            uuid REFERENCES conta (id) ON DELETE SET NULL,
    carnaval_nao_util       boolean               NOT NULL DEFAULT true,   -- RN57, RN58
    cinzas_nao_util         boolean               NOT NULL DEFAULT false,  -- RN57, RN58
    corpus_christi_nao_util boolean               NOT NULL DEFAULT true,   -- RN57, RN58
    CONSTRAINT participacao_unica UNIQUE (conta_id, comunidade_id)
);
CREATE INDEX IF NOT EXISTS participacao_comunidade_idx ON participacao (comunidade_id, situacao);

-- Permissões por papel e módulo, por comunidade (substitui permissao_perfil, que fica sem uso).
-- Mesmas marcas da permissao_perfil (ver acima).
CREATE TABLE IF NOT EXISTS permissao_papel (
    comunidade_id  uuid             NOT NULL REFERENCES comunidade (id) ON DELETE CASCADE
                                    DEFAULT nullif(current_setting('app.comunidade_id', true), '')::uuid,
    papel          papel_comunidade NOT NULL,
    modulo         modulo_permissao NOT NULL,
    cadastrar      boolean          NOT NULL DEFAULT true,
    consultar      boolean          NOT NULL DEFAULT true,
    editar         boolean          NOT NULL DEFAULT true,
    excluir        boolean          NOT NULL DEFAULT true,
    exclusivo_dono boolean          NOT NULL DEFAULT false,
    PRIMARY KEY (comunidade_id, papel, modulo)
);

-- O perfil da conta deixa de valer; o que fica na conta é ser (ou não) administrador da plataforma.
ALTER TABLE conta ADD COLUMN IF NOT EXISTS administrador_plataforma boolean NOT NULL DEFAULT false;

-- Migração do banco no formato antigo (detectado no início desta seção): cria a
-- "Comunidade inicial" e dá a cada conta uma participação Aprovada nela (Administrador ->
-- Administrador e administrador da plataforma; Dono e Contato -> Membro), com os pontos
-- facultativos da conta. Roda uma vez só: depois disso a tabela participacao existe, e uma conta
-- sem participação (pedido recusado) nunca é aprovada sozinha numa nova subida da API.
DO $$
DECLARE
    v_inicial uuid;
BEGIN
    IF current_setting('empresta.migrar_banco_antigo', true) = 'sim' THEN
        INSERT INTO comunidade (nome) VALUES ('Comunidade inicial') RETURNING id INTO v_inicial;
        INSERT INTO participacao (conta_id, comunidade_id, papel, situacao, decidido_em,
                                  carnaval_nao_util, cinzas_nao_util, corpus_christi_nao_util)
        SELECT id, v_inicial,
               CASE WHEN perfil = 'Administrador' THEN 'Administrador' ELSE 'Membro' END::papel_comunidade,
               'Aprovada', now(), carnaval_nao_util, cinzas_nao_util, corpus_christi_nao_util
        FROM conta
        ON CONFLICT (conta_id, comunidade_id) DO NOTHING;
        UPDATE conta SET administrador_plataforma = true WHERE perfil = 'Administrador';
        -- lido adiante (cópia das permissões); vale só nesta transação
        PERFORM set_config('empresta.comunidade_inicial_criada', v_inicial::text, true);
    END IF;
END $$;

-- comunidade_id em todas as tabelas de dados (inclusive nas filhas, para que a política de cada
-- tabela não dependa de junção). Linhas antigas vão para a comunidade inicial (criada na migração);
-- depois NOT NULL e o padrão = comunidade do pedido (app.comunidade_id).
DO $$
DECLARE
    t         text;
    v_inicial uuid := nullif(current_setting('empresta.comunidade_inicial_criada', true), '')::uuid;
BEGIN
    FOREACH t IN ARRAY ARRAY['objeto', 'objeto_foto', 'contato', 'convite_contato', 'emprestimo', 'renovacao',
                             'aviso_devolucao', 'emprestimo_foto_devolucao', 'data_nao_util',
                             'ponto_facultativo_ajuste', 'ponto_facultativo_data', 'tentativa_convite'] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_attribute
                       WHERE attrelid = t::regclass AND attname = 'comunidade_id' AND NOT attisdropped) THEN
            EXECUTE format('ALTER TABLE %I ADD COLUMN comunidade_id uuid'
                           ' REFERENCES comunidade (id) ON DELETE CASCADE', t);
        END IF;
        IF EXISTS (SELECT 1 FROM pg_attribute
                   WHERE attrelid = t::regclass AND attname = 'comunidade_id' AND NOT attnotnull) THEN
            EXECUTE format('UPDATE %I SET comunidade_id = $1 WHERE comunidade_id IS NULL', t) USING v_inicial;
            IF t = 'tentativa_convite' THEN
                -- tentativas sem conta (por IP) num banco sem nenhuma conta: registro de 1 hora, descartável
                DELETE FROM tentativa_convite WHERE comunidade_id IS NULL;
            END IF;
            EXECUTE format('ALTER TABLE %I ALTER COLUMN comunidade_id SET NOT NULL', t);
            EXECUTE format('ALTER TABLE %I ALTER COLUMN comunidade_id'
                           ' SET DEFAULT nullif(current_setting(''app.comunidade_id'', true), '''')::uuid', t);
        END IF;
        EXECUTE format('CREATE INDEX IF NOT EXISTS %I ON %I (comunidade_id)', t || '_comunidade_idx', t);
    END LOOP;
END $$;

-- FKs compostas (padrão de contato_id_conta_unico, RN73): o filho fica na mesma comunidade do pai.
-- Cada uma só é criada se faltar em pg_constraint (sem ALTER TABLE, e sem o bloqueio dele, a cada subida).
DO $$
DECLARE
    r record;
BEGIN
    FOR r IN SELECT * FROM (VALUES
        ('objeto', 'objeto_id_comunidade_unico', 'UNIQUE (id, comunidade_id)'),
        ('contato', 'contato_id_comunidade_unico', 'UNIQUE (id, comunidade_id)'),
        ('emprestimo', 'emprestimo_id_comunidade_unico', 'UNIQUE (id, comunidade_id)'),
        ('emprestimo', 'emp_objeto_mesma_comunidade',
         'FOREIGN KEY (objeto_id, comunidade_id) REFERENCES objeto (id, comunidade_id) ON DELETE CASCADE'),
        ('emprestimo', 'emp_contato_mesma_comunidade',
         'FOREIGN KEY (contato_id, comunidade_id) REFERENCES contato (id, comunidade_id) ON DELETE SET NULL (contato_id)'),
        ('objeto_foto', 'foto_objeto_mesma_comunidade',
         'FOREIGN KEY (objeto_id, comunidade_id) REFERENCES objeto (id, comunidade_id) ON DELETE CASCADE'),
        ('renovacao', 'ren_emprestimo_mesma_comunidade',
         'FOREIGN KEY (emprestimo_id, comunidade_id) REFERENCES emprestimo (id, comunidade_id) ON DELETE CASCADE'),
        ('aviso_devolucao', 'aviso_emprestimo_mesma_comunidade',
         'FOREIGN KEY (emprestimo_id, comunidade_id) REFERENCES emprestimo (id, comunidade_id) ON DELETE CASCADE'),
        ('emprestimo_foto_devolucao', 'fotodev_emprestimo_mesma_comunidade',
         'FOREIGN KEY (emprestimo_id, comunidade_id) REFERENCES emprestimo (id, comunidade_id) ON DELETE CASCADE'),
        ('convite_contato', 'convite_contato_mesma_comunidade',
         'FOREIGN KEY (contato_id, comunidade_id) REFERENCES contato (id, comunidade_id) ON DELETE CASCADE')
    ) AS c (tabela, nome, definicao) LOOP  -- na ordem: os únicos antes das FKs que os usam
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = r.tabela::regclass AND conname = r.nome) THEN
            EXECUTE format('ALTER TABLE %I ADD CONSTRAINT %I ', r.tabela, r.nome) || r.definicao;
        END IF;
    END LOOP;
END $$;

-- Pedidos "Quero pegar": um membro pede um objeto de outro; o dono aprova ou recusa (não cria empréstimo).
-- Tabela nova, já com comunidade_id (e FK composta: o pedido fica na mesma comunidade do objeto).
CREATE TABLE IF NOT EXISTS pedido_emprestimo (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    comunidade_id uuid            NOT NULL REFERENCES comunidade (id) ON DELETE CASCADE
                                  DEFAULT nullif(current_setting('app.comunidade_id', true), '')::uuid,
    objeto_id     uuid            NOT NULL,
    conta_id      uuid            NOT NULL REFERENCES conta (id) ON DELETE CASCADE,  -- quem pede
    situacao      situacao_pedido NOT NULL DEFAULT 'Pendente',
    pedido_em     timestamptz     NOT NULL DEFAULT now(),
    respondido_em timestamptz,
    CONSTRAINT pedido_objeto_mesma_comunidade FOREIGN KEY (objeto_id, comunidade_id)
        REFERENCES objeto (id, comunidade_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX IF NOT EXISTS pedido_pendente_unico ON pedido_emprestimo (objeto_id, conta_id) WHERE situacao = 'Pendente';
CREATE INDEX IF NOT EXISTS pedido_objeto_idx ON pedido_emprestimo (objeto_id, pedido_em);
CREATE INDEX IF NOT EXISTS pedido_conta_idx ON pedido_emprestimo (conta_id, pedido_em DESC);
CREATE INDEX IF NOT EXISTS pedido_emprestimo_comunidade_idx ON pedido_emprestimo (comunidade_id);
-- RN112 revista: por quantos dias quem pede quer usar (1 a 365, obrigatório em pedido novo, conferido
-- na API) e recado opcional ao dono (até 200, sem espaços nas pontas). Pedidos antigos ficam nulos.
ALTER TABLE pedido_emprestimo ADD COLUMN IF NOT EXISTS dias integer
    CONSTRAINT pedido_dias_faixa CHECK (dias IS NULL OR dias BETWEEN 1 AND 365);
ALTER TABLE pedido_emprestimo ADD COLUMN IF NOT EXISTS recado text
    CONSTRAINT pedido_recado_tamanho CHECK (recado IS NULL OR char_length(recado) <= 200);
-- FORA DA ESPEC (facilidade de uso, 22/12): empréstimo registrado a partir do pedido aprovado
-- (POST /pedidos/{id}/emprestimo). Nulo = ainda não virou empréstimo; o empréstimo ligado cancelado
-- conta como "não virou" e pode ser trocado. FK composta: o empréstimo é da mesma comunidade do pedido.
ALTER TABLE pedido_emprestimo ADD COLUMN IF NOT EXISTS emprestimo_id uuid;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'pedido_emprestimo'::regclass
                   AND conname = 'pedido_emprestimo_mesma_comunidade') THEN
        ALTER TABLE pedido_emprestimo ADD CONSTRAINT pedido_emprestimo_mesma_comunidade
            FOREIGN KEY (emprestimo_id, comunidade_id) REFERENCES emprestimo (id, comunidade_id)
            ON DELETE SET NULL (emprestimo_id);
    END IF;
END $$;

-- Convidado (quem pegou emprestado, ligado a um contato por código): acesso só à área "Peguei emprestado"
-- da comunidade do contato. `contato` e `convite_contato` ficam sob RLS e a comunidade só é conhecida
-- depois de achar a ligação/o código; por isso estas duas tabelas ficam FORA do RLS e guardam só ids
-- e o código (nenhum dado do dono). Todo dado continua sendo lido com app.comunidade_id definido e
-- filtrado por comunidade no código. São mantidas por gatilhos nas tabelas de origem (cobrem a
-- ligação, o "Desfazer ligação", a exclusão do contato e as exclusões em cascata) e preenchidas
-- para os dados já existentes no fim deste arquivo.
CREATE TABLE IF NOT EXISTS ligacao_convidado (
    contato_id    uuid PRIMARY KEY,
    conta_id      uuid        NOT NULL REFERENCES conta (id) ON DELETE CASCADE,
    comunidade_id uuid        NOT NULL REFERENCES comunidade (id) ON DELETE CASCADE,
    ligado_em     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ligacao_convidado_conta_idx ON ligacao_convidado (conta_id, comunidade_id);

CREATE TABLE IF NOT EXISTS convite_indice (
    codigo        text PRIMARY KEY,
    comunidade_id uuid NOT NULL REFERENCES comunidade (id) ON DELETE CASCADE,
    contato_id    uuid NOT NULL UNIQUE
);

-- Tentativas de código de convite sem comunidade conhecida (POST /convites/usar e criar conta com
-- código): limite de 10 por hora por conta ou por IP (RN85). Só conta, IP e hora.
CREATE TABLE IF NOT EXISTS tentativa_codigo (
    id       bigserial PRIMARY KEY,
    conta_id uuid REFERENCES conta (id) ON DELETE CASCADE,
    ip       text,
    em       timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS tentativa_codigo_conta_idx ON tentativa_codigo (conta_id, em);
CREATE INDEX IF NOT EXISTS tentativa_codigo_ip_idx ON tentativa_codigo (ip, em);

CREATE OR REPLACE FUNCTION espelhar_ligacao() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        DELETE FROM ligacao_convidado WHERE contato_id = OLD.id;
        RETURN OLD;
    END IF;
    IF NEW.conta_ligada_id IS NULL THEN
        DELETE FROM ligacao_convidado WHERE contato_id = NEW.id;
    ELSE
        INSERT INTO ligacao_convidado (contato_id, conta_id, comunidade_id)
        VALUES (NEW.id, NEW.conta_ligada_id, NEW.comunidade_id)
        ON CONFLICT (contato_id) DO UPDATE SET conta_id = EXCLUDED.conta_id, comunidade_id = EXCLUDED.comunidade_id;
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION espelhar_convite() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        DELETE FROM convite_indice WHERE contato_id = OLD.contato_id;
        RETURN OLD;
    END IF;
    DELETE FROM convite_indice WHERE contato_id = NEW.contato_id;
    INSERT INTO convite_indice (codigo, comunidade_id, contato_id) VALUES (NEW.codigo, NEW.comunidade_id, NEW.contato_id);
    RETURN NEW;
END $$;

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'contato_espelha_ligacao' AND tgrelid = 'contato'::regclass) THEN
        CREATE TRIGGER contato_espelha_ligacao AFTER INSERT OR UPDATE OF conta_ligada_id, comunidade_id OR DELETE
            ON contato FOR EACH ROW EXECUTE FUNCTION espelhar_ligacao();
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'convite_espelha_indice' AND tgrelid = 'convite_contato'::regclass) THEN
        CREATE TRIGGER convite_espelha_indice AFTER INSERT OR UPDATE OR DELETE
            ON convite_contato FOR EACH ROW EXECUTE FUNCTION espelhar_convite();
    END IF;
END $$;

-- -----------------------------------------------------------------------------
-- Avisos e menu pelo WhatsApp (WAHA + simulador). Tabelas de plataforma, FORA do RLS: só o
-- backend lê (envio em segundo plano, webhook e simulador, que não têm comunidade).
-- -----------------------------------------------------------------------------
-- Telefone da conta: só dígitos, com DDI (ex.: 5511987654321); único quando preenchido, para o
-- menu saber quem escreve. avisos_whatsapp: só recebe avisos se a pessoa ligar.
ALTER TABLE conta ADD COLUMN IF NOT EXISTS telefone text;
ALTER TABLE conta ADD COLUMN IF NOT EXISTS avisos_whatsapp boolean NOT NULL DEFAULT false;
CREATE UNIQUE INDEX IF NOT EXISTS conta_telefone_unico ON conta (telefone) WHERE telefone IS NOT NULL;
-- Opção do dono no contato ("Avisar este contato pelo WhatsApp"). Contato ligado a uma conta usa o
-- telefone e a escolha da conta.
ALTER TABLE contato ADD COLUMN IF NOT EXISTS avisar_whatsapp boolean NOT NULL DEFAULT true;

-- Fila de mensagens: os eventos inserem na mesma transação da ação; o envio em segundo plano entrega.
-- direcao 'entrada' = palavra-chave recebida (situacao 'Recebida', nunca enviada).
CREATE TABLE IF NOT EXISTS mensagem_whatsapp (
    id          bigserial PRIMARY KEY,
    telefone    text        NOT NULL,
    texto       text        NOT NULL,
    direcao     text        NOT NULL DEFAULT 'saida',
    evento      text        NOT NULL,
    situacao    text        NOT NULL DEFAULT 'Pendente',
    tentativas  integer     NOT NULL DEFAULT 0,
    erro        text,
    criada_em   timestamptz NOT NULL DEFAULT clock_timestamp(),
    enviada_em  timestamptz,
    CONSTRAINT mensagem_whatsapp_direcao CHECK (direcao IN ('saida', 'entrada')),
    CONSTRAINT mensagem_whatsapp_situacao CHECK (situacao IN ('Pendente', 'Enviada', 'Falhou', 'Recebida'))
);
CREATE INDEX IF NOT EXISTS mensagem_whatsapp_pendente_idx ON mensagem_whatsapp (id) WHERE situacao = 'Pendente';
CREATE INDEX IF NOT EXISTS mensagem_whatsapp_telefone_idx ON mensagem_whatsapp (telefone, criada_em);

-- SAIR: o número não recebe mais nada, seja qual for a configuração da conta ou do contato. Só o
-- VOLTAR, enviado pelo próprio número, apaga a linha.
CREATE TABLE IF NOT EXISTS whatsapp_descadastro (
    telefone text PRIMARY KEY,
    em       timestamptz NOT NULL DEFAULT now()
);

-- Lembretes já gerados: nunca repetir o mesmo (RN147). Fora do RLS, só ids.
CREATE TABLE IF NOT EXISTS aviso_prazo (
    emprestimo_id uuid NOT NULL,
    tipo          text NOT NULL,          -- 'prazo_proximo' | 'atraso'
    data_limite   date NOT NULL,          -- a data limite vigente quando foi gerado (renovar → novo lembrete)
    numero        integer NOT NULL,       -- prazo_proximo: 1; atraso: 1, 2 ou 3
    gerado_em     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (emprestimo_id, tipo, data_limite, numero),
    CONSTRAINT aviso_prazo_tipo CHECK (tipo IN ('prazo_proximo', 'atraso'))
);
-- Empréstimo e papel de quem recebe cada aviso (rota GET /emprestimos/{id}/avisos-whatsapp).
ALTER TABLE mensagem_whatsapp ADD COLUMN IF NOT EXISTS emprestimo_id uuid;   -- sem FK (fora do RLS)
ALTER TABLE mensagem_whatsapp ADD COLUMN IF NOT EXISTS papel text;           -- 'dono' | 'quem_pegou' | 'quem_pediu' | NULL (menu)
CREATE INDEX IF NOT EXISTS mensagem_whatsapp_emprestimo_idx ON mensagem_whatsapp (emprestimo_id, criada_em) WHERE emprestimo_id IS NOT NULL;
ALTER TABLE contato ALTER COLUMN avisar_whatsapp SET DEFAULT false;            -- RN152 (contatos antigos não mudam)

-- Telefone normalizado como em app/whatsapp/telefone.py: só dígitos; com 10 ou 11 dígitos (DDD +
-- número), acrescenta o DDI 55; vazio = NULL.
CREATE OR REPLACE FUNCTION normalizar_telefone(t text) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN d = '' THEN NULL
        WHEN length(d) IN (10, 11) THEN '55' || d
        ELSE d
    END
    FROM (SELECT regexp_replace(coalesce(t, ''), '\D', '', 'g') AS d) AS x
$$;

-- Índice do telefone dos contatos, FORA do RLS (como ligacao_convidado): o menu e o simulador
-- precisam achar o contato pelo número sem saber a comunidade. Só ids e o número normalizado; o
-- resto do contato continua sendo lido com app.comunidade_id definido. Mantido por gatilho em contato.
CREATE TABLE IF NOT EXISTS telefone_contato (
    contato_id    uuid PRIMARY KEY,
    comunidade_id uuid NOT NULL REFERENCES comunidade (id) ON DELETE CASCADE,
    conta_id      uuid NOT NULL REFERENCES conta (id) ON DELETE CASCADE,
    telefone      text NOT NULL
);
CREATE INDEX IF NOT EXISTS telefone_contato_telefone_idx ON telefone_contato (telefone);

CREATE OR REPLACE FUNCTION espelhar_telefone_contato() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        DELETE FROM telefone_contato WHERE contato_id = OLD.id;
        RETURN OLD;
    END IF;
    IF normalizar_telefone(NEW.telefone) IS NULL THEN
        DELETE FROM telefone_contato WHERE contato_id = NEW.id;
    ELSE
        INSERT INTO telefone_contato (contato_id, comunidade_id, conta_id, telefone)
        VALUES (NEW.id, NEW.comunidade_id, NEW.conta_id, normalizar_telefone(NEW.telefone))
        ON CONFLICT (contato_id) DO UPDATE SET comunidade_id = EXCLUDED.comunidade_id, conta_id = EXCLUDED.conta_id,
            telefone = EXCLUDED.telefone;
    END IF;
    RETURN NEW;
END $$;

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'contato_espelha_telefone' AND tgrelid = 'contato'::regclass) THEN
        CREATE TRIGGER contato_espelha_telefone AFTER INSERT OR UPDATE OF telefone, comunidade_id, conta_id OR DELETE
            ON contato FOR EACH ROW EXECUTE FUNCTION espelhar_telefone_contato();
    END IF;
END $$;

-- -----------------------------------------------------------------------------
-- Dados pessoais da conta (RN141, RN143): nome completo, apelido e CPF, editados só pela própria
-- conta. Nome e apelido gravados sem espaços nas pontas; CPF só com os 11 dígitos, único quando
-- preenchido. Contas antigas ficam sem nome completo até preencher em "Minha conta".
-- -----------------------------------------------------------------------------
ALTER TABLE conta ADD COLUMN IF NOT EXISTS nome_completo text
    CONSTRAINT conta_nome_completo_tamanho CHECK (nome_completo IS NULL OR char_length(btrim(nome_completo)) BETWEEN 3 AND 100);
ALTER TABLE conta ADD COLUMN IF NOT EXISTS apelido text
    CONSTRAINT conta_apelido_tamanho CHECK (apelido IS NULL OR char_length(btrim(apelido)) BETWEEN 1 AND 30);
ALTER TABLE conta ADD COLUMN IF NOT EXISTS cpf text
    CONSTRAINT conta_cpf_formato CHECK (cpf IS NULL OR cpf ~ '^[0-9]{11}$');
CREATE UNIQUE INDEX IF NOT EXISTS conta_cpf_unico ON conta (cpf) WHERE cpf IS NOT NULL;

-- RN141: apelido efetivo da conta = o apelido, ou a primeira palavra do nome completo; NULL se a
-- conta não tem nome completo (ou não existe).
CREATE OR REPLACE FUNCTION apelido_efetivo(p_conta uuid) RETURNS text LANGUAGE sql STABLE AS $$
    SELECT coalesce(apelido, (regexp_split_to_array(btrim(nome_completo), '\s+'))[1])
    FROM conta WHERE id = p_conta AND nome_completo IS NOT NULL
$$;

-- RN142: nome do contato nas telas do dono. Ligado a uma conta com nome completo = o apelido
-- efetivo da conta; senão o nome que o dono digitou (que nunca é sobrescrito). Só o nome: e-mail,
-- telefone e CPF da conta nunca saem daqui.
CREATE OR REPLACE FUNCTION nome_exibido_contato(p_nome text, p_conta_ligada uuid) RETURNS text LANGUAGE sql STABLE AS $$
    SELECT coalesce(apelido_efetivo(p_conta_ligada), p_nome)
$$;

-- RN142: nome completo da conta ligada ao contato (NULL sem ligação ou sem nome completo).
CREATE OR REPLACE FUNCTION nome_completo_ligado(p_conta_ligada uuid) RETURNS text LANGUAGE sql STABLE AS $$
    SELECT nome_completo FROM conta WHERE id = p_conta_ligada
$$;

-- Permissões padrão de uma comunidade (gravadas só se a linha faltar). Administrador: tudo, com
-- exclusivo dono. Membro: os 4 módulos do dono como o antigo perfil Dono (só os próprios dados) e
-- "Peguei emprestado" com cadastrar e consultar. Com o RLS forçado, a gravação só passa na
-- comunidade da variável: a função define app.comunidade_id para p_comunidade e volta ao valor
-- anterior (só grava padrões que faltam; não lê nem altera dados de outra comunidade).
CREATE OR REPLACE FUNCTION criar_permissoes_padrao(p_comunidade uuid) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    anterior text := current_setting('app.comunidade_id', true);
BEGIN
    PERFORM set_config('app.comunidade_id', p_comunidade::text, true);
    INSERT INTO permissao_papel (comunidade_id, papel, modulo, cadastrar, consultar, editar, excluir, exclusivo_dono)
    SELECT p_comunidade, p, m,
           true,
           true,
           p = 'Administrador' OR m <> 'peguei_emprestado',
           p = 'Administrador' OR m <> 'peguei_emprestado',
           p = 'Administrador'
    FROM unnest(enum_range(NULL::papel_comunidade)) AS p, unnest(enum_range(NULL::modulo_permissao)) AS m
    ON CONFLICT (comunidade_id, papel, modulo) DO NOTHING;
    PERFORM set_config('app.comunidade_id', coalesce(anterior, ''), true);
END $$;

-- Na migração, a comunidade inicial herda as permissões que o administrador marcou
-- (Administrador -> Administrador, Dono -> Membro); o perfil Contato não tem equivalente.
DO $$
DECLARE
    v_inicial uuid := nullif(current_setting('empresta.comunidade_inicial_criada', true), '')::uuid;
    anterior  text := current_setting('app.comunidade_id', true);
BEGIN
    IF v_inicial IS NOT NULL THEN
        PERFORM set_config('app.comunidade_id', v_inicial::text, true);
        INSERT INTO permissao_papel (comunidade_id, papel, modulo, cadastrar, consultar, editar, excluir, exclusivo_dono)
        SELECT v_inicial,
               CASE WHEN perfil = 'Administrador' THEN 'Administrador' ELSE 'Membro' END::papel_comunidade,
               modulo, cadastrar, consultar, editar, excluir, exclusivo_dono
        FROM permissao_perfil
        WHERE perfil IN ('Administrador', 'Dono')
        ON CONFLICT (comunidade_id, papel, modulo) DO NOTHING;
        PERFORM set_config('app.comunidade_id', coalesce(anterior, ''), true);
    END IF;
END $$;

DO $$
DECLARE
    c uuid;
BEGIN
    FOR c IN SELECT id FROM comunidade LOOP
        PERFORM criar_permissoes_padrao(c);
    END LOOP;
END $$;

-- Unicidade que era por conta passa a ser por comunidade (o calendário e as ligações do dono são
-- por comunidade).
DROP INDEX IF EXISTS data_nao_util_unica;
CREATE UNIQUE INDEX IF NOT EXISTS data_nao_util_unica_comunidade ON data_nao_util (comunidade_id, conta_id, data);  -- RN78
DROP INDEX IF EXISTS contato_ligacao_unica;
CREATE UNIQUE INDEX IF NOT EXISTS contato_ligacao_unica_comunidade ON contato (comunidade_id, conta_id, conta_ligada_id)
    WHERE conta_ligada_id IS NOT NULL;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY (i.indkey)
                   WHERE i.indrelid = 'ponto_facultativo_ajuste'::regclass AND i.indisprimary AND a.attname = 'comunidade_id') THEN
        ALTER TABLE ponto_facultativo_ajuste DROP CONSTRAINT IF EXISTS ponto_facultativo_ajuste_pkey,
            ADD CONSTRAINT ponto_facultativo_ajuste_pkey PRIMARY KEY (comunidade_id, conta_id, chave);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY (i.indkey)
                   WHERE i.indrelid = 'ponto_facultativo_data'::regclass AND i.indisprimary AND a.attname = 'comunidade_id') THEN
        ALTER TABLE ponto_facultativo_data DROP CONSTRAINT IF EXISTS ponto_facultativo_data_pkey,
            ADD CONSTRAINT ponto_facultativo_data_pkey PRIMARY KEY (comunidade_id, conta_id, chave, ano);
    END IF;
END $$;

-- Por último, o RLS: ENABLE e FORCE (a API conecta como dona das tabelas, que sem FORCE ignora as
-- políticas). Uma política por tabela, para leitura e escrita; sem a variável, nenhuma linha
-- aparece e nenhuma gravação passa. Ações referenciais (ON DELETE CASCADE) não passam pelo RLS.
DO $$
DECLARE
    t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['objeto', 'objeto_foto', 'contato', 'convite_contato', 'emprestimo', 'renovacao',
                             'aviso_devolucao', 'emprestimo_foto_devolucao', 'data_nao_util',
                             'ponto_facultativo_ajuste', 'ponto_facultativo_data', 'tentativa_convite',
                             'permissao_papel', 'pedido_emprestimo'] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_class WHERE oid = t::regclass AND relrowsecurity AND relforcerowsecurity) THEN
            EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
            EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        END IF;
        IF NOT EXISTS (SELECT 1 FROM pg_policies
                       WHERE schemaname = current_schema() AND tablename = t AND policyname = 'isolamento_comunidade') THEN
            EXECUTE format('CREATE POLICY isolamento_comunidade ON %I'
                           ' USING (comunidade_id = nullif(current_setting(''app.comunidade_id'', true), '''')::uuid)'
                           ' WITH CHECK (comunidade_id = nullif(current_setting(''app.comunidade_id'', true), '''')::uuid)', t);
        END IF;
    END LOOP;
END $$;

-- Preenche as tabelas fora do RLS com o que já existe (ligações, convites e telefones de antes dos gatilhos).
-- Com o RLS forçado, a leitura só passa com a comunidade definida: percorre as comunidades e volta
-- ao valor anterior. Idempotente (ON CONFLICT DO NOTHING).
DO $$
DECLARE
    c        uuid;
    anterior text := current_setting('app.comunidade_id', true);
BEGIN
    FOR c IN SELECT id FROM comunidade LOOP
        PERFORM set_config('app.comunidade_id', c::text, true);
        INSERT INTO ligacao_convidado (contato_id, conta_id, comunidade_id)
        SELECT id, conta_ligada_id, comunidade_id FROM contato
        WHERE conta_ligada_id IS NOT NULL AND comunidade_id = c
        ON CONFLICT DO NOTHING;
        INSERT INTO convite_indice (codigo, comunidade_id, contato_id)
        SELECT codigo, comunidade_id, contato_id FROM convite_contato WHERE comunidade_id = c
        ON CONFLICT DO NOTHING;
        INSERT INTO telefone_contato (contato_id, comunidade_id, conta_id, telefone)
        SELECT id, comunidade_id, conta_id, normalizar_telefone(telefone) FROM contato
        WHERE comunidade_id = c AND normalizar_telefone(telefone) IS NOT NULL
        ON CONFLICT DO NOTHING;
    END LOOP;
    PERFORM set_config('app.comunidade_id', coalesce(anterior, ''), true);
END $$;

-- WhatsApp: travas de envio, situação do canal e mensagens recebidas já tratadas (RN138, RN148, RN153).
-- Fila: a mensagem só sai depois de proxima_tentativa_em (esperas entre tentativas e limite por número).
ALTER TABLE mensagem_whatsapp ADD COLUMN IF NOT EXISTS proxima_tentativa_em timestamptz NOT NULL DEFAULT now();
-- Situação do canal (uma linha só, id = 1)
CREATE TABLE IF NOT EXISTS whatsapp_canal (
    id            integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    situacao      text NOT NULL DEFAULT 'desconhecida',  -- status do WAHA: WORKING, STOPPED, FAILED, SCAN_QR_CODE, STARTING...
    pausado_ate   timestamptz,                           -- bloqueio do WhatsApp (429/463/475): não envia até lá
    atualizado_em timestamptz NOT NULL DEFAULT now()
);
-- Mensagens recebidas já tratadas (o WAHA pode reenviar o webhook): RN153. Apagadas depois de 7 dias.
CREATE TABLE IF NOT EXISTS whatsapp_entrada_vista (
    id text PRIMARY KEY,
    em timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS whatsapp_entrada_vista_em_idx ON whatsapp_entrada_vista (em);

COMMIT;
