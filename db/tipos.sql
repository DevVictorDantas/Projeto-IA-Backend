-- =============================================================================
-- Empresta Aí — tipos enumerados. Aplicado a cada subida da API, ANTES do schema.sql e em
-- execução separada: o PostgreSQL não deixa usar um valor novo de enum na mesma transação em
-- que ele foi acrescentado, e o schema.sql usa esses valores (ex.: permissões padrão).
-- Idempotente: cria o tipo se faltar e acrescenta os valores que bancos antigos não têm.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- Tipos enumerados
-- -----------------------------------------------------------------------------
DO $$ BEGIN
    CREATE TYPE categoria_objeto AS ENUM (            -- RN07
    'CD', 'DVD/Blu-ray', 'Video game', 'Livro', 'Jogo de tabuleiro', 'Ferramentas', 'Outros'
);
EXCEPTION WHEN duplicate_object THEN NULL;  -- já existe
END $$;

DO $$ BEGIN
    CREATE TYPE estado_conservacao AS ENUM (          -- RN08 (ordem do melhor para o pior)
    'Novo', 'Ótimo', 'Bom', 'Regular', 'Danificado'
);
EXCEPTION WHEN duplicate_object THEN NULL;  -- já existe
END $$;

DO $$ BEGIN
    CREATE TYPE tipo_encerramento AS ENUM (           -- seção 8, D10
    'Devolvido', 'Não devolvido'
);
EXCEPTION WHEN duplicate_object THEN NULL;  -- já existe
END $$;

DO $$ BEGIN
    CREATE TYPE perfil_conta AS ENUM (                -- RN63
    'Administrador', 'Dono', 'Contato'
);
EXCEPTION WHEN duplicate_object THEN NULL;  -- já existe
END $$;

-- FORA DA ESPEC: permissões por perfil e por módulo, configuradas pelo administrador
-- (substituem a lista de ações da RN68).
DO $$ BEGIN
    CREATE TYPE modulo_permissao AS ENUM (
    'objetos', 'contatos', 'emprestimos', 'pontos_facultativos', 'peguei_emprestado'
);
EXCEPTION WHEN duplicate_object THEN NULL;  -- já existe
END $$;

-- Comunidades: papel de quem participa e situação da participação (pedido, aprovada, suspensa).
DO $$ BEGIN
    CREATE TYPE papel_comunidade AS ENUM (
    'Administrador', 'Membro'
);
EXCEPTION WHEN duplicate_object THEN NULL;  -- já existe
END $$;

DO $$ BEGIN
    CREATE TYPE situacao_participacao AS ENUM (
    'Pendente', 'Aprovada', 'Suspensa'
);
EXCEPTION WHEN duplicate_object THEN NULL;  -- já existe
END $$;

-- Pedidos "Quero pegar" (vitrine da comunidade).
DO $$ BEGIN
    CREATE TYPE situacao_pedido AS ENUM (
    'Pendente', 'Aprovado', 'Recusado', 'Cancelado'
);
EXCEPTION WHEN duplicate_object THEN NULL;  -- já existe
END $$;

-- Valores acrescentados depois (bancos criados antes recebem aqui, uma vez só):
ALTER TYPE categoria_objeto ADD VALUE IF NOT EXISTS 'Ferramentas' BEFORE 'Outros';      -- RN07
ALTER TYPE perfil_conta ADD VALUE IF NOT EXISTS 'Contato';                              -- quem pegou emprestado
ALTER TYPE modulo_permissao ADD VALUE IF NOT EXISTS 'peguei_emprestado';                -- área "Peguei emprestado"
