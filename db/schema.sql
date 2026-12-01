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
CREATE UNIQUE INDEX IF NOT EXISTS contato_ligacao_unica ON contato (conta_id, conta_ligada_id)
    WHERE conta_ligada_id IS NOT NULL;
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
-- RN05: no máximo um empréstimo em aberto por objeto
CREATE UNIQUE INDEX IF NOT EXISTS emprestimo_um_aberto_por_objeto ON emprestimo (objeto_id) WHERE encerramento IS NULL;
CREATE INDEX IF NOT EXISTS emprestimo_objeto_idx  ON emprestimo (objeto_id, data_emprestimo DESC);   -- histórico (RN50), RN16
CREATE INDEX IF NOT EXISTS emprestimo_contato_idx ON emprestimo (contato_id) WHERE contato_id IS NOT NULL;  -- RN11, RN20
CREATE INDEX IF NOT EXISTS emprestimo_abertos_idx ON emprestimo (conta_id, data_limite) WHERE encerramento IS NULL;  -- painel (RN44), lista (RN43)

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
CREATE UNIQUE INDEX IF NOT EXISTS data_nao_util_unica ON data_nao_util (conta_id, data);   -- RN78: sem data repetida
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

COMMIT;
