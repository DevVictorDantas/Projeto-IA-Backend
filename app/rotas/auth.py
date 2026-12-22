"""Entrada no sistema (HU01): criar conta escolhendo a comunidade (RN77), login com e-mail ou nome
de usuário, token de 60 minutos e a conta da sessão com as comunidades (RN97, RN102)."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

import psycopg2
from fastapi import APIRouter, Depends, HTTPException, Request, status
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel, ConfigDict, Field

from app.db import get_conexao
from app.nucleo.validacoes import (
    RE_TELEFONE,
    normalizar_cpf,
    texto,
    validar_apelido,
    validar_cpf,
    validar_nome_completo,
)
from app.whatsapp.telefone import normalizar as normalizar_telefone
from app.whatsapp.telefone import valido as telefone_valido
from app.whatsapp.telefone import variantes as variantes_telefone
from app.rotas.contas import (
    MSG_SENHA_CURTA,
    MSG_SENHAS_DIFERENTES,
    SENHA_MINIMA,
    erros_dos_dados_da_conta,
)
from app.seguranca import (
    MSG_CONTA_DESATIVADA,
    MSG_LOGIN_INVALIDO,
    PAPEL_ADMIN,
    PAPEL_CONVIDADO,
    PAPEL_MEMBRO,
    ContaAtual,
    buscar_conta_para_login,
    criar_token,
    MSG_SENHA_LONGA,
    encerrar_sessoes,
    gerar_hash_senha,
    modulos_do_papel,
    senha_cabe_no_bcrypt,
    senha_confere_e_atualiza,
)
from app.rotas.peguei_emprestado import conferir_codigo, ip_de, ligar
from app.servicos import (
    ErroRegra,
    momento_atual,
    MSG_CPF_USADO,
    MSG_EMAIL_USADO,
    MSG_USERNAME_USADO,
    NOME_USO_PESSOAL,
    criar_uso_pessoal,
    gravar_conta,
    gravar_participacao,
    recusar_se,
)

router = APIRouter(prefix="/auth", tags=["autenticação"])

MSG_AGUARDANDO_APROVACAO = "Seu cadastro ainda está aguardando aprovação"  # RN77, RN100
MSG_ESCOLHA_COMUNIDADE = "Escolha a comunidade"  # RN77, RN103
MSG_TELEFONE_INVALIDO = "Telefone inválido"  # mesma mensagem do contato (RN12)
MSG_AVISOS_SEM_TELEFONE = "Informe o telefone para receber avisos pelo WhatsApp"
MSG_TELEFONE_EM_USO = "Este telefone já está em uso por outra conta"


# ---------- comunidade escolhida (criar conta e pedir participação) ----------


def comunidade_escolhida(conexao: Conexao, texto: str | None) -> dict | None:
    """Comunidade ativa com o id informado, ou None (vazio, texto que não é uuid, inexistente ou
    desativada: todos viram "Escolha a comunidade", sem revelar qual foi o caso)."""
    try:
        comunidade_id = UUID((texto or "").strip())
    except ValueError:
        return None
    with conexao.cursor() as cur:
        # O uso pessoal não é uma comunidade que se escolhe: nunca pode ser pedida.
        cur.execute("SELECT id, nome FROM comunidade WHERE id = %s AND ativa AND NOT pessoal", (comunidade_id,))
        return cur.fetchone()


# ---------- conta da sessão ----------


class ComunidadeResumo(BaseModel):
    id: UUID
    nome: str


class ComunidadeDaSessao(ComunidadeResumo):
    papel: Literal["Administrador", "Membro", "Convidado"]
    # Módulos que o papel pode consultar nesta comunidade (o frontend monta o menu com eles).
    modulos: list[str]
    pessoal: bool  # uso pessoal (nome "Uso pessoal")
    convidado: bool  # só tem acesso a "Peguei emprestado", por estar ligado a um contato


class ContaDaSessao(BaseModel):
    id: UUID
    email: str
    username: str
    administrador_plataforma: bool
    comunidades: list[ComunidadeDaSessao]
    pendentes: list[ComunidadeResumo]
    telefone: str | None  # só dígitos, com DDI (ex.: "5511987654321"); "Minha conta"
    avisos_whatsapp: bool  # quer receber avisos pelo WhatsApp
    # Dados pessoais (RN141, RN143), só da própria conta. apelido = o gravado (não o efetivo);
    # cpf com os 11 dígitos. Nunca aparecem para outra pessoa.
    nome_completo: str | None
    apelido: str | None
    cpf: str | None


def nome_na_sessao(nome: str, pessoal: bool, dono_pessoal_id: UUID | None, dono_username: str | None, conta_id: UUID) -> str:
    """Nome que a pessoa vê: "Uso pessoal" no dela; "Empréstimos de <dono>" no uso pessoal de outro
    (convidado); o nome da comunidade nas demais."""
    if not pessoal:
        return nome
    return NOME_USO_PESSOAL if dono_pessoal_id == conta_id else f"Empréstimos de {dono_username}"


def comunidade_da_sessao(conexao: Conexao, comunidade_id: UUID, conta_id: UUID) -> dict:
    """{id, nome} de uma comunidade ativa, com o nome como na sessão da conta."""
    with conexao.cursor() as cur:
        cur.execute(
            "SELECT c.id, c.nome, c.pessoal, c.dono_pessoal_id, d.username AS dono_username FROM comunidade c"
            " LEFT JOIN conta d ON d.id = c.dono_pessoal_id WHERE c.id = %s",
            (comunidade_id,),
        )
        c = cur.fetchone()
    return {"id": c["id"], "nome": nome_na_sessao(c["nome"], c["pessoal"], c["dono_pessoal_id"], c["dono_username"], conta_id)}


def resumo_da_sessao(conexao: Conexao, conta: dict) -> dict:
    """Conta da sessão (contrato): comunidades em que trabalha e pedidos pendentes.

    comunidades = participações Aprovadas em comunidades ativas; para a plataforma, todas as
    comunidades ativas, sempre com papel Administrador (RN98, RN105), menos o uso pessoal dos
    outros; mais as comunidades em que a conta é só convidada (papel "Convidado", módulo
    peguei_emprestado). Ordem: uso pessoal, depois as comunidades por nome, depois as de
    convidado. pendentes = participações Pendentes em comunidades ativas. Nunca traz nada das
    outras contas.
    """
    plataforma = bool(conta["administrador_plataforma"])
    with conexao.cursor() as cur:
        if plataforma:
            cur.execute(
                "SELECT c.id, c.nome, c.pessoal, c.dono_pessoal_id, NULL AS dono_username, %s AS papel FROM comunidade c"
                " WHERE c.ativa AND (NOT c.pessoal OR c.dono_pessoal_id = %s)",
                (PAPEL_ADMIN, conta["id"]),
            )
        else:
            cur.execute(
                "SELECT c.id, c.nome, c.pessoal, c.dono_pessoal_id, NULL AS dono_username, p.papel::text AS papel"
                " FROM participacao p JOIN comunidade c ON c.id = p.comunidade_id"
                " WHERE p.conta_id = %s AND p.situacao = 'Aprovada' AND c.ativa",
                (conta["id"],),
            )
        aprovadas = cur.fetchall()
        cur.execute(
            "SELECT c.id, c.nome FROM participacao p JOIN comunidade c ON c.id = p.comunidade_id"
            " WHERE p.conta_id = %s AND p.situacao = 'Pendente' AND c.ativa ORDER BY lower(c.nome), c.nome",
            (conta["id"],),
        )
        pendentes = cur.fetchall()
        # Convidado: ligada a um contato da comunidade e sem participação Aprovada nela.
        cur.execute(
            "SELECT DISTINCT c.id, c.nome, c.pessoal, c.dono_pessoal_id, d.username AS dono_username"
            " FROM ligacao_convidado l JOIN comunidade c ON c.id = l.comunidade_id"
            " LEFT JOIN conta d ON d.id = c.dono_pessoal_id"
            " WHERE l.conta_id = %s AND c.ativa AND NOT EXISTS ("
            "  SELECT 1 FROM participacao p WHERE p.conta_id = l.conta_id AND p.comunidade_id = c.id AND p.situacao = 'Aprovada')",
            (conta["id"],),
        )
        convidadas = cur.fetchall()
        cur.execute(
            "SELECT telefone, avisos_whatsapp, nome_completo, apelido, cpf FROM conta WHERE id = %s", (conta["id"],)
        )
        dados = cur.fetchone()
    ja_listadas = {c["id"] for c in aprovadas}
    membro = [
        {
            "id": c["id"],
            "nome": nome_na_sessao(c["nome"], c["pessoal"], c["dono_pessoal_id"], c["dono_username"], conta["id"]),
            "papel": c["papel"],
            "modulos": modulos_do_papel(conexao, c["id"], c["papel"]),
            "pessoal": c["pessoal"],
            "convidado": False,
            "_ordem": (not c["pessoal"], c["nome"].lower(), c["nome"]),
        }
        for c in aprovadas
    ]
    convidado = [
        {
            "id": c["id"],
            "nome": nome_na_sessao(c["nome"], c["pessoal"], c["dono_pessoal_id"], c["dono_username"], conta["id"]),
            "papel": PAPEL_CONVIDADO,
            "modulos": ["peguei_emprestado"],
            "pessoal": c["pessoal"],
            "convidado": True,
        }
        for c in sorted(convidadas, key=lambda c: (c["nome"].lower(), c["nome"]))
        if c["id"] not in ja_listadas  # a plataforma já entra como Administrador nas comunidades comuns
    ]
    convidado.sort(key=lambda c: (c["nome"].lower(), c["nome"]))
    membro.sort(key=lambda c: c.pop("_ordem"))
    return {
        "id": conta["id"],
        "email": conta["email"],
        "username": conta["username"],
        "administrador_plataforma": plataforma,
        "comunidades": membro + convidado,
        "pendentes": [{"id": c["id"], "nome": c["nome"]} for c in pendentes],
        "telefone": dados["telefone"],
        "avisos_whatsapp": dados["avisos_whatsapp"],
        "nome_completo": dados["nome_completo"],
        "apelido": dados["apelido"],
        "cpf": dados["cpf"],
    }


# ---------- entrar ----------


class PedidoEntrar(BaseModel):
    login: str = Field(min_length=1, max_length=254, description="E-mail ou nome de usuário (RN75)")
    senha: str = Field(min_length=1, max_length=128)


class RespostaEntrar(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expira_em: datetime  # RN76: o frontend volta para a tela de entrar nesse momento
    conta: ContaDaSessao


@router.post("/entrar", response_model=RespostaEntrar)
def entrar(pedido: PedidoEntrar, conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict:
    """HU01 "Entrar" (RN04, RN66, RN75, RN77, RN102, RN103)."""
    conta = buscar_conta_para_login(conexao, pedido.login.strip())
    confere, hash_novo = senha_confere_e_atualiza(pedido.senha, conta["senha_hash"] if conta else None)
    if not confere:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, MSG_LOGIN_INVALIDO)  # RN04
    if hash_novo is not None:  # senha antiga (argon2): passa a ser guardada em bcrypt
        with conexao.cursor() as cur:
            cur.execute("UPDATE conta SET senha_hash = %s WHERE id = %s", (hash_novo, conta["id"]))
    if not conta["ativa"]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, MSG_CONTA_DESATIVADA)  # RN66 (403, como antes das comunidades)
    with conexao.cursor() as cur:
        cur.execute("SELECT administrador_plataforma FROM conta WHERE id = %s", (conta["id"],))
        conta = {**conta, **cur.fetchone()}
    sessao = resumo_da_sessao(conexao, conta)
    if not sessao["comunidades"] and sessao["pendentes"] and not sessao["administrador_plataforma"]:
        # Só com cadastros pendentes: não entra. Sem nenhuma participação ativa nem pendente, entra
        # só na tela "Participar de uma comunidade" (comunidades: [], RN103).
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, MSG_AGUARDANDO_APROVACAO)
    token, expira_em = criar_token(conta["id"], datetime.now(UTC))
    return {"access_token": token, "expira_em": expira_em, "conta": sessao}


@router.get("/eu", response_model=ContaDaSessao)
def eu(conta: ContaAtual, conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict:
    """Conta da sessão atual. Serve para o frontend confirmar que a sessão continua válida e
    atualizar as comunidades (participação aprovada, suspensa, comunidade desativada)."""
    return resumo_da_sessao(conexao, conta)


class AlteracaoMinhaConta(BaseModel):
    """PATCH /auth/eu: só os campos enviados mudam."""

    model_config = ConfigDict(extra="forbid")

    telefone: str | None = Field(default=None, max_length=40)
    avisos_whatsapp: bool | None = None
    # Dados pessoais (RN141, RN143). O limite só barra abuso; o tamanho da espec é conferido no código.
    nome_completo: str | None = Field(default=None, max_length=1000)
    apelido: str | None = Field(default=None, max_length=1000)
    cpf: str | None = Field(default=None, max_length=40)


@router.patch("/eu", response_model=ContaDaSessao)
def alterar_minha_conta(
    pedido: AlteracaoMinhaConta, conta: ContaAtual, conexao: Annotated[Conexao, Depends(get_conexao)]
) -> dict:
    """"Minha conta": dados pessoais, telefone e avisos pelo WhatsApp (logado, sem X-Comunidade).

    Dados pessoais (RN141, RN143): nome completo enviado vazio → "Informe o nome completo" (não dá
    para apagar); apelido ou CPF vazio = apagar. CPF com ou sem pontuação, gravado com os 11 dígitos;
    de outra conta → 409 "Este CPF já está em uso por outra conta".

    O telefone chega como a pessoa digitou (formatos da RN12, com ou sem DDI) e é gravado só com
    dígitos e o DDI 55 (ex.: "5511987654321"). Vazio = sem telefone, e os avisos são desligados.
    Erros 422 juntos: "Telefone inválido" e "Informe o telefone para receber avisos pelo WhatsApp"
    (avisos ligados sem telefone); telefone de outra conta (com ou sem o 9º dígito) → 409.
    """
    enviados = pedido.model_fields_set
    with conexao.cursor() as cur:
        cur.execute(
            "SELECT telefone, avisos_whatsapp, nome_completo, apelido, cpf FROM conta WHERE id = %s FOR UPDATE",
            (conta["id"],),
        )
        atual = cur.fetchone()
    telefone, avisos = atual["telefone"], atual["avisos_whatsapp"]
    nome_completo, apelido, cpf = atual["nome_completo"], atual["apelido"], atual["cpf"]
    erros = []
    if "nome_completo" in enviados:
        erros += validar_nome_completo(pedido.nome_completo)
        nome_completo = texto(pedido.nome_completo)
    if "apelido" in enviados:
        erros += validar_apelido(pedido.apelido)
        apelido = texto(pedido.apelido) or None
    if "cpf" in enviados:
        erros += validar_cpf(pedido.cpf)
        cpf = normalizar_cpf(pedido.cpf)
    if "telefone" in enviados:
        digitado = texto(pedido.telefone)
        if not digitado:
            telefone = None
            avisos = False
        else:
            telefone = normalizar_telefone(digitado)
            if not (RE_TELEFONE.match(digitado) and telefone_valido(telefone)):
                erros.append(MSG_TELEFONE_INVALIDO)
    if "avisos_whatsapp" in enviados and pedido.avisos_whatsapp is not None:
        avisos = pedido.avisos_whatsapp
    if avisos and telefone is None:
        erros.append(MSG_AVISOS_SEM_TELEFONE)
    recusar_se(erros)
    em_uso = []
    with conexao.cursor() as cur:
        if cpf is not None:
            cur.execute("SELECT 1 FROM conta WHERE cpf = %s AND id <> %s", (cpf, conta["id"]))
            if cur.fetchone():
                em_uso.append(MSG_CPF_USADO)
        if telefone is not None:
            cur.execute(
                "SELECT 1 FROM conta WHERE telefone = ANY(%s) AND id <> %s", (variantes_telefone(telefone), conta["id"])
            )
            if cur.fetchone():
                em_uso.append(MSG_TELEFONE_EM_USO)
    recusar_se(em_uso, status.HTTP_409_CONFLICT)
    with conexao.cursor() as cur:
        try:
            cur.execute("SAVEPOINT minha_conta")
            cur.execute(
                "UPDATE conta SET telefone = %s, avisos_whatsapp = %s, nome_completo = %s, apelido = %s, cpf = %s"
                " WHERE id = %s",
                (telefone, avisos, nome_completo, apelido, cpf, conta["id"]),
            )
        except psycopg2.errors.UniqueViolation as erro:  # índice único: garantia final com pedidos simultâneos
            cur.execute("ROLLBACK TO SAVEPOINT minha_conta")
            mensagem = MSG_CPF_USADO if erro.diag.constraint_name == "conta_cpf_unico" else MSG_TELEFONE_EM_USO
            raise ErroRegra(mensagem, status.HTTP_409_CONFLICT) from None
    return resumo_da_sessao(conexao, conta)


LIMITE_AVISOS_DA_CONTA = 20


@router.get("/eu/avisos-whatsapp")
def meus_avisos_whatsapp(conta: ContaAtual, conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict:
    """"Minha conta": as últimas mensagens de saída do WhatsApp para o telefone da conta (com ou sem
    o 9º dígito), mais novas primeiro, até 20 (logado, sem X-Comunidade). Sem telefone → itens [].
    Nunca devolve o telefone."""
    with conexao.cursor() as cur:
        cur.execute("SELECT telefone FROM conta WHERE id = %s", (conta["id"],))
        telefone = cur.fetchone()["telefone"]
        if not telefone:
            return {"itens": []}
        cur.execute(
            "SELECT id, evento, texto, situacao, criada_em, enviada_em, erro FROM mensagem_whatsapp"
            " WHERE direcao = 'saida' AND telefone = ANY(%s) ORDER BY criada_em DESC, id DESC LIMIT %s",
            (variantes_telefone(telefone), LIMITE_AVISOS_DA_CONTA),
        )
        return {"itens": cur.fetchall()}


# ---------- alterar a própria senha (RN140) ----------

MSG_INFORME_SENHA_ATUAL = "Informe a senha atual"
MSG_SENHA_ATUAL_INCORRETA = "Senha atual incorreta"
MSG_SENHA_IGUAL = "A nova senha deve ser diferente da atual"


class PedidoAlterarSenha(BaseModel):
    model_config = ConfigDict(extra="forbid")

    senha_atual: str = Field(max_length=128)
    nova_senha: str = Field(max_length=128)
    confirmacao_senha: str = Field(max_length=128)


@router.post("/senha", status_code=status.HTTP_204_NO_CONTENT)
def alterar_senha(
    pedido: PedidoAlterarSenha, conta: ContaAtual, conexao: Annotated[Conexao, Depends(get_conexao)], request: Request
) -> None:
    """HU40 "Alterar a minha senha" (RN140), em "Minha conta" (logado, sem X-Comunidade).

    Exige a senha atual. Erros 422 juntos, na ordem do formulário: "Informe a senha atual" ou
    "Senha atual incorreta"; nova senha curta ou longa (RN02); "As senhas não conferem"; "A nova
    senha deve ser diferente da atual". Trocada a senha, as outras sessões da conta acabam (os tokens
    emitidos antes deixam de valer) e esta continua: a resposta traz um token novo em X-Token.
    """
    with conexao.cursor() as cur:
        cur.execute("SELECT senha_hash FROM conta WHERE id = %s FOR UPDATE", (conta["id"],))
        senha_hash = cur.fetchone()["senha_hash"]
    erros = []
    atual_confere = False
    if not pedido.senha_atual:
        erros.append(MSG_INFORME_SENHA_ATUAL)
    else:
        atual_confere, _ = senha_confere_e_atualiza(pedido.senha_atual, senha_hash)
        if not atual_confere:
            erros.append(MSG_SENHA_ATUAL_INCORRETA)
    if len(pedido.nova_senha) < SENHA_MINIMA:
        erros.append(MSG_SENHA_CURTA)
    elif not senha_cabe_no_bcrypt(pedido.nova_senha):
        erros.append(MSG_SENHA_LONGA)
    if pedido.nova_senha != pedido.confirmacao_senha:
        erros.append(MSG_SENHAS_DIFERENTES)
    if atual_confere and pedido.nova_senha and pedido.nova_senha == pedido.senha_atual:
        erros.append(MSG_SENHA_IGUAL)
    recusar_se(erros)
    with conexao.cursor() as cur:
        cur.execute("UPDATE conta SET senha_hash = %s WHERE id = %s", (gerar_hash_senha(pedido.nova_senha), conta["id"]))
        encerrar_sessoes(cur, conta["id"])
    # Token emitido depois do encerramento: só esta sessão continua (RN140).
    request.state.token_renovado = criar_token(conta["id"], datetime.now(UTC))


# ---------- criar conta (RN77) ----------


class PedidoCriarConta(BaseModel):
    """RN77: e-mail, nome de usuário, senha e confirmação, mais o `modo`:
    "comunidade" (padrão: comunidade_id, participação Pendente), "pessoal" (cria o uso pessoal) ou
    "convite" (codigo_convite: liga a conta ao contato). Campos do outro modo são ignorados; `modo`
    desconhecido dá 422 "Dados inválidos". Os campos antigos tipo e perfil não existem (extra="forbid")."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=254)
    username: str = Field(max_length=254)
    # RN141, RN143: nome completo obrigatório (conferido no código, para a mensagem da espec entrar
    # na lista de erros), apelido e CPF opcionais.
    nome_completo: str | None = Field(default=None, max_length=1000)
    apelido: str | None = Field(default=None, max_length=1000)
    cpf: str | None = Field(default=None, max_length=40)
    senha: str = Field(max_length=128)
    confirmacao_senha: str = Field(max_length=128)
    modo: Literal["comunidade", "pessoal", "convite"] = "comunidade"
    # Texto (não UUID) para que vazio ou inválido vire "Escolha a comunidade", junto dos outros erros.
    comunidade_id: str | None = Field(default=None, max_length=64)
    codigo_convite: str | None = Field(default=None, max_length=64)


class DonoDoConvite(BaseModel):
    username: str


class ContaCriada(BaseModel):
    id: UUID
    email: str
    username: str
    modo: Literal["pessoal", "convite"] | None = None  # ausente no modo "comunidade"
    comunidade: ComunidadeResumo
    dono: DonoDoConvite | None = None  # só no modo "convite"


@router.post("/criar-conta", response_model=ContaCriada, response_model_exclude_none=True, status_code=status.HTTP_201_CREATED)
def criar_conta(
    request: Request,
    pedido: PedidoCriarConta,
    conexao: Annotated[Conexao, Depends(get_conexao)],
    agora: Annotated[datetime, Depends(momento_atual)],
) -> dict:
    """HU01 "Criar conta" (RN02, RN74, RN77), em três modos.

    comunidade: a conta nasce ativa, com participação Pendente e papel Membro na comunidade
    escolhida; não entra: espera a aprovação (RN100). pessoal: cria também o uso pessoal da conta.
    convite: cria a conta e já a liga ao contato do código (mesmas regras de "Tenho um código",
    limite de tentativas por IP, RN85). Nos dois últimos a tela entra logo em seguida."""
    email = pedido.email.strip()
    username = pedido.username.strip()
    dados_pessoais = [
        *validar_nome_completo(pedido.nome_completo),
        *validar_apelido(pedido.apelido),
        *validar_cpf(pedido.cpf),
    ]
    erros = erros_dos_dados_da_conta(email, username, pedido.senha, dados_pessoais)
    cpf = normalizar_cpf(pedido.cpf)
    if pedido.senha != pedido.confirmacao_senha:
        erros.append(MSG_SENHAS_DIFERENTES)
    comunidade = convite = None
    if pedido.modo == "comunidade":
        comunidade = comunidade_escolhida(conexao, pedido.comunidade_id)
        if comunidade is None:
            erros.append(MSG_ESCOLHA_COMUNIDADE)
    elif pedido.modo == "convite":
        try:  # 429 sobe direto; código inválido entra na lista de erros, junto com os outros
            with conexao.cursor() as cur:
                convite = conferir_codigo(cur, pedido.codigo_convite, agora, ip=ip_de(request))
        except ErroRegra as erro_codigo:
            if erro_codigo.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
                raise
            erros += erro_codigo.erros
    recusar_se(erros)
    with conexao.cursor() as cur:
        # Confere os dois antes de gravar para mostrar os dois erros juntos; o índice único segue como garantia final.
        cur.execute(
            "SELECT bool_or(lower(email) = lower(%s)) AS email_usado, bool_or(lower(username) = lower(%s)) AS username_usado,"
            " bool_or(cpf = %s) AS cpf_usado"
            " FROM conta WHERE lower(email) = lower(%s) OR lower(username) = lower(%s) OR cpf = %s",
            (email, username, cpf, email, username, cpf),
        )
        usados = cur.fetchone()
    recusar_se(
        [
            m
            for usado, m in (
                (usados["email_usado"], MSG_EMAIL_USADO),
                (usados["username_usado"], MSG_USERNAME_USADO),
                (usados["cpf_usado"], MSG_CPF_USADO),  # RN143
            )
            if usado
        ],
        status.HTTP_409_CONFLICT,
    )
    conta = gravar_conta(
        conexao, email, username, pedido.senha, texto(pedido.nome_completo), texto(pedido.apelido) or None, cpf
    )
    if pedido.modo == "pessoal":
        uso = criar_uso_pessoal(conexao, conta["id"], conta["username"])
        return {**conta, "modo": "pessoal", "comunidade": {"id": uso["id"], "nome": NOME_USO_PESSOAL}}
    if pedido.modo == "convite":
        with conexao.cursor() as cur:  # a comunidade do código já está definida na conexão (RLS)
            ligar(cur, convite, conta["id"])
        destino = comunidade_da_sessao(conexao, convite["comunidade_id"], conta["id"])
        return {**conta, "modo": "convite", "comunidade": destino, "dono": {"username": convite["dono_username"]}}
    gravar_participacao(conexao, conta["id"], comunidade["id"], PAPEL_MEMBRO, "Pendente")  # mesma transação
    return {**conta, "comunidade": comunidade}


# ---------- sair ----------


@router.post("/sair", status_code=status.HTTP_204_NO_CONTENT)
def sair(conta: ContaAtual, conexao: Annotated[Conexao, Depends(get_conexao)], request: Request) -> None:
    """HU01 "Sair": invalida no servidor todos os tokens já emitidos para a conta.

    Sem isso, uma cópia do token continuaria valendo até vencer. O frontend também apaga o token
    guardado e volta para a tela de entrar.
    """
    with conexao.cursor() as cur:
        encerrar_sessoes(cur, conta["id"])
    request.state.token_renovado = None  # a resposta do "Sair" não leva token novo
