"""Segurança: hash de senha (bcrypt), token JWT e as dependências que protegem as rotas.

A cada requisição protegida, a conta é relida do banco: conta desativada (RN66), participação
suspensa ou papel alterado, comunidade desativada ou permissão retirada (RN69) valem na hora, sem
esperar o token vencer. Nas rotas de dados, o cabeçalho X-Comunidade escolhe a comunidade, e
comunidade_atual define a variável do RLS (app.comunidade_id) na transação do pedido.

Sessão por inatividade (RN76): o token vale 60 minutos, mas cada requisição autenticada
devolve um token novo, com mais 60 minutos, nos cabeçalhos X-Token e X-Token-Expira-Em.
O frontend troca o token guardado a cada resposta; sem uso por 60 minutos, o último token
vence e a sessão acaba.
"""

import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

import jwt
from fastapi import Depends, Header, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg2 import sql
from psycopg2.extensions import connection as Conexao
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from pwdlib.hashers.bcrypt import BcryptHasher

from app.db import definir_comunidade, get_conexao  # também carrega o backend/.env

JWT_SECRET = os.getenv("JWT_SECRET", "")
JWT_EXPIRA_MINUTOS = int(os.getenv("JWT_EXPIRA_MINUTOS", "60"))  # RN76
JWT_ALGORITMO = "HS256"
CABECALHO_TOKEN = "X-Token"  # token renovado (RN76)
CABECALHO_EXPIRA_EM = "X-Token-Expira-Em"  # quando ele vence, em ISO 8601 (UTC)

# Mensagens da espec
MSG_LOGIN_INVALIDO = "Usuário ou senha incorretos"  # RN04
MSG_CONTA_DESATIVADA = "Conta desativada. Fale com o administrador do sistema"  # RN66
MSG_SESSAO_EXPIRADA = "Sua sessão expirou. Entre novamente"  # RN76
MSG_SEM_PERMISSAO = "Você não tem permissão para esta ação"  # RN71
# LACUNA (RN01): a espec só diz que, sem login, a tela volta para a de entrar; não define texto.
MSG_SEM_LOGIN = "Entre para continuar"

# Senhas guardadas com bcrypt (custo 12). O argon2 fica só para conferir senhas gravadas antes da
# troca: no próximo login certo, a senha é regravada em bcrypt (senha_confere_e_atualiza).
CUSTO_BCRYPT = 12
_hash = PasswordHash((BcryptHasher(rounds=CUSTO_BCRYPT), Argon2Hasher()))
# Hash de uma senha qualquer, usado quando a conta não existe: o tempo de resposta fica igual
# ao de uma senha errada e não revela quais e-mails/usuários existem (RN04).
_HASH_FICTICIO = _hash.hash("senha-ficticia-para-tempo-constante")

# O bcrypt só aceita senhas de até 72 bytes. LACUNA: a espec (RN02) só define o mínimo; o máximo
# vem do bcrypt. Em letras sem acento, 72 bytes = 72 caracteres.
SENHA_MAXIMA_BYTES = 72
MSG_SENHA_LONGA = "A senha deve ter no máximo 72 caracteres"


def senha_cabe_no_bcrypt(senha: str) -> bool:
    return len(senha.encode("utf-8")) <= SENHA_MAXIMA_BYTES


def gerar_hash_senha(senha: str) -> str:
    return _hash.hash(senha)


def senha_confere_e_atualiza(senha: str, senha_hash: str | None) -> tuple[bool, str | None]:
    """Confere a senha. Devolve (confere, hash_novo); hash_novo vem preenchido quando a senha
    estava num formato antigo (argon2) e deve ser regravada em bcrypt."""
    if senha_hash is None or not senha_cabe_no_bcrypt(senha):
        _hash.verify("senha-ficticia-para-tempo-constante", _HASH_FICTICIO)  # mesmo tempo de resposta
        return False, None
    return _hash.verify_and_update(senha, senha_hash)



def _segredo() -> str:
    if len(JWT_SECRET) < 32:
        raise RuntimeError("Defina JWT_SECRET no backend/.env com pelo menos 32 caracteres")
    return JWT_SECRET


def criar_token(conta_id: UUID | str, agora: datetime) -> tuple[str, datetime]:
    """Gera o token da sessão. Devolve o token e o momento em que expira (RN76)."""
    expira_em = agora + timedelta(minutes=JWT_EXPIRA_MINUTOS)
    # "emitido": o mesmo instante do iat, com microssegundos. O iat do JWT é em segundos inteiros, e a
    # troca de senha encerra as outras sessões mas mantém a de quem trocou, emitindo um token novo
    # logo depois: no mesmo segundo, só a fração separa o token antigo do novo.
    carga = {"sub": str(conta_id), "iat": agora, "exp": expira_em, "emitido": agora.timestamp()}
    return jwt.encode(carga, _segredo(), algorithm=JWT_ALGORITMO), expira_em


def ler_token(token: str) -> dict[str, Any]:
    """Valida assinatura e validade. Levanta HTTP 401 com a mensagem da espec."""
    try:
        return jwt.decode(token, _segredo(), algorithms=[JWT_ALGORITMO], options={"require": ["sub", "exp", "iat"]})
    except jwt.ExpiredSignatureError:
        raise _nao_autorizado(MSG_SESSAO_EXPIRADA) from None
    except jwt.InvalidTokenError:
        raise _nao_autorizado(MSG_SEM_LOGIN) from None


def _nao_autorizado(mensagem: str) -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, mensagem, headers={"WWW-Authenticate": "Bearer"})


def buscar_conta_para_login(conexao: Conexao, login: str) -> dict | None:
    """Conta pelo e-mail ou pelo nome de usuário, sem diferenciar maiúsculas (RN75)."""
    with conexao.cursor() as cur:
        cur.execute(
            "SELECT id, email, username, senha_hash, perfil, ativa FROM conta"
            " WHERE lower(email) = lower(%s) OR lower(username) = lower(%s)",
            (login, login),
        )
        return cur.fetchone()


_bearer = HTTPBearer(auto_error=False)


def conta_atual(
    credenciais: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    conexao: Annotated[Conexao, Depends(get_conexao)],
    request: Request,
) -> dict:
    """Dependência das rotas protegidas: exige token válido (RN01, RN76) e conta ativa (RN66).

    Renova a sessão (RN76): guarda um token novo, válido por mais 60 minutos, que o middleware
    renovar_sessao (main.py) põe nos cabeçalhos de QUALQUER resposta deste pedido — inclusive
    as de erro (422, 409, 403), porque um pedido recusado também é uma ação do usuário.
    Tokens emitidos antes de "Sair" (sessao_valida_desde) não valem mais (HU01).
    """
    if credenciais is None:
        raise _nao_autorizado(MSG_SEM_LOGIN)
    carga = ler_token(credenciais.credentials)
    try:
        conta_id = UUID(carga["sub"])
    except ValueError:
        raise _nao_autorizado(MSG_SEM_LOGIN) from None
    with conexao.cursor() as cur:
        cur.execute(
            "SELECT id, email, username, perfil, administrador_plataforma, ativa, sessao_valida_desde"
            " FROM conta WHERE id = %s", (conta_id,)
        )
        conta = cur.fetchone()
    if conta is None:
        raise _nao_autorizado(MSG_SEM_LOGIN)
    desde = conta.pop("sessao_valida_desde")
    if desde is not None and _emitido(carga) <= desde.timestamp():
        raise _nao_autorizado(MSG_SEM_LOGIN)  # token de antes do "Sair" ou da troca de senha
    if not conta["ativa"]:
        raise _nao_autorizado(MSG_CONTA_DESATIVADA)
    request.state.token_renovado = criar_token(conta["id"], datetime.now(UTC))
    return conta


def _emitido(carga: dict[str, Any]) -> float:
    """Instante de emissão do token. Token sem "emitido" (de antes desta versão): o iat, que é em
    segundos inteiros, conta como o fim daquele segundo, para continuar recusado se saiu no mesmo
    segundo do "Sair"."""
    emitido = carga.get("emitido")
    if isinstance(emitido, (int, float)) and not isinstance(emitido, bool):
        return float(emitido)
    return float(carga["iat"]) + 0.999999


def encerrar_sessoes(cur, conta_id: UUID) -> datetime:
    """Invalida todos os tokens já emitidos para a conta ("Sair", troca de senha). Devolve o instante
    a partir do qual os tokens voltam a valer."""
    agora = datetime.now(UTC)
    cur.execute("UPDATE conta SET sessao_valida_desde = %s WHERE id = %s", (agora, conta_id))
    return agora


ContaAtual = Annotated[dict, Depends(conta_atual)]


def exigir_plataforma(conta: ContaAtual) -> dict:
    """Só o administrador da plataforma: contas (HU18) e comunidades (HU27)."""
    if not conta["administrador_plataforma"]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, MSG_SEM_PERMISSAO)
    return conta


# -----------------------------------------------------------------------------
# Comunidade do pedido (RN96–RN99): cabeçalho X-Comunidade + variável do RLS.
# -----------------------------------------------------------------------------
PAPEL_ADMIN = "Administrador"
PAPEL_MEMBRO = "Membro"
PAPEL_CONVIDADO = "Convidado"  # quem pegou emprestado: só a área "Peguei emprestado" da comunidade do contato
CABECALHO_COMUNIDADE = "X-Comunidade"
SITUACAO_APROVADA = "Aprovada"


@dataclass(frozen=True)
class Comunidade:
    """Comunidade em que o pedido trabalha.

    papel = papel da participação Aprovada; para o administrador da plataforma, sempre
    "Administrador" (permissões do papel Administrador da comunidade), participe ou não, e com
    qualquer papel. participa = tem participação Aprovada. Convidado: conta ligada a um contato da
    comunidade (ligacao_convidado) sem participação Aprovada; papel "Convidado", participa False.
    """

    id: UUID
    nome: str
    papel: str
    participa: bool
    pessoal: bool = False  # uso pessoal (comunidade de uma conta só)
    convidado: bool = False  # acesso só de convidado (papel "Convidado", sem participação Aprovada)


def comunidade_atual(
    conta: ContaAtual,
    conexao: Annotated[Conexao, Depends(get_conexao)],
    x_comunidade: Annotated[
        str | None, Header(alias=CABECALHO_COMUNIDADE, description="Comunidade em que se está trabalhando")
    ] = None,
) -> Comunidade:
    """Dependência das rotas de dados: confere o X-Comunidade e define a variável do RLS.

    Aceita só comunidade ativa em que a conta tem participação Aprovada, ou qualquer comunidade
    ativa para o administrador da plataforma. Qualquer outro caso (sem cabeçalho, texto que não é
    uuid, comunidade inexistente, desativada, participação Pendente ou Suspensa, sem participação)
    dá o mesmo 403, que não revela se a comunidade existe.

    Também aceita o convidado (ligado a um contato da comunidade, sem participação Aprovada): só
    exigir_permissao o deixa passar (e só no "Peguei emprestado"); as demais rotas usam
    ComunidadeAtual, que recusa o convidado. A plataforma não entra no uso pessoal de outra conta
    por ser da plataforma (só como participante ou convidado, como qualquer um).
    """
    proibido = HTTPException(status.HTTP_403_FORBIDDEN, MSG_SEM_PERMISSAO)
    try:
        comunidade_id = UUID((x_comunidade or "").strip())
    except ValueError:
        raise proibido from None
    with conexao.cursor() as cur:
        cur.execute(
            "SELECT c.id, c.nome, c.pessoal, c.dono_pessoal_id, p.papel::text AS papel, p.situacao::text AS situacao,"
            " EXISTS (SELECT 1 FROM ligacao_convidado l WHERE l.conta_id = %s AND l.comunidade_id = c.id) AS ligada"
            " FROM comunidade c"
            " LEFT JOIN participacao p ON p.comunidade_id = c.id AND p.conta_id = %s"
            " WHERE c.id = %s AND c.ativa",
            (conta["id"], conta["id"], comunidade_id),
        )
        linha = cur.fetchone()
    if linha is None:
        raise proibido
    participa = linha["situacao"] == SITUACAO_APROVADA
    pessoal = linha["pessoal"]
    convidado = False
    if conta["administrador_plataforma"] and (not pessoal or linha["dono_pessoal_id"] == conta["id"]):
        # A plataforma é Administrador em qualquer comunidade, mesmo onde participa como Membro
        # (menos no uso pessoal de outra conta).
        papel = PAPEL_ADMIN
    elif participa:
        papel = linha["papel"]
    elif linha["ligada"]:
        papel, convidado = PAPEL_CONVIDADO, True
    else:
        raise proibido
    comunidade = Comunidade(linha["id"], linha["nome"], papel, participa=participa, pessoal=pessoal, convidado=convidado)
    definir_comunidade(conexao, comunidade.id)
    return comunidade


def comunidade_de_membro(comunidade: Annotated[Comunidade, Depends(comunidade_atual)]) -> Comunidade:
    """Como comunidade_atual, mas o convidado recebe 403 (vitrine, pedidos, participações, permissões)."""
    if comunidade.convidado:
        raise HTTPException(status.HTTP_403_FORBIDDEN, MSG_SEM_PERMISSAO)
    return comunidade


ComunidadeAtual = Annotated[Comunidade, Depends(comunidade_de_membro)]


def exigir_admin_comunidade(conta: ContaAtual, comunidade: ComunidadeAtual) -> Comunidade:
    """Administrador da comunidade do X-Comunidade, ou da plataforma: participações e permissões."""
    if comunidade.papel != PAPEL_ADMIN and not conta["administrador_plataforma"]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, MSG_SEM_PERMISSAO)
    return comunidade


# -----------------------------------------------------------------------------
# Permissões por papel, módulo e comunidade — FORA DA ESPEC (pedido do dono; RN68–RN70).
# O administrador marca, por papel e módulo: cadastrar, consultar, editar, excluir e
# "exclusivo dono". "Exclusivo dono" MARCADO = também vê e opera nos dados das outras contas da
# comunidade; DESMARCADO = só nos da própria conta.
# -----------------------------------------------------------------------------
MODULOS = ("objetos", "contatos", "emprestimos", "pontos_facultativos", "peguei_emprestado")
OPERACOES = ("cadastrar", "consultar", "editar", "excluir")
# LACUNA: a espec não define mensagem para conta inexistente.
MSG_CONTA_NAO_ENCONTRADA = "Conta não encontrada"
MSG_ESCOLHA_CONTA = "Escolha a conta em que vai trabalhar"
PERMISSOES_DO_CONVIDADO = ("consultar", "cadastrar")  # no módulo peguei_emprestado (ver, usar código, informar devolução)


@dataclass(frozen=True)
class Acesso:
    """Resultado de exigir_permissao: quem pede, em qual comunidade e em quais contas pode agir."""

    conta: dict  # conta da sessão
    comunidade: Comunidade  # a do X-Comunidade (variável do RLS já definida)
    modulo: str
    outras_contas: bool  # marca "exclusivo dono" do papel neste módulo
    conta_escolhida: UUID | None  # ?conta=<id> na URL; None = sem escolha

    @property
    def admin(self) -> bool:
        """Administrador da comunidade ou da plataforma (substitui o antigo perfil Administrador)."""
        if self.comunidade.convidado:
            return False
        return self.comunidade.papel == PAPEL_ADMIN or bool(self.conta["administrador_plataforma"])

    @property
    def conta_alvo(self) -> UUID:
        """Conta em que um cadastro novo é gravado: a escolhida ou a própria.

        A plataforma numa comunidade em que não participa não tem dados próprios ali: sem ?conta=,
        422 "Escolha a conta em que vai trabalhar".
        """
        if self.conta_escolhida is not None:
            return self.conta_escolhida
        if not self.comunidade.participa and not self.comunidade.convidado:
            from app.servicos import ErroRegra  # servicos importa seguranca; aqui, só na hora

            raise ErroRegra(MSG_ESCOLHA_CONTA)
        return self.conta["id"]

    def pode_agir_na_conta(self, conta_id: UUID) -> bool:
        """Para editar/excluir/detalhar um registro: a conta dele está ao alcance?"""
        if self.conta_escolhida is not None:
            return conta_id == self.conta_escolhida
        return self.outras_contas or conta_id == self.conta["id"]

    def filtro_conta(self, coluna: str = "conta_id") -> tuple[sql.Composable, tuple]:
        """Condição WHERE para listagens, com a conta e a comunidade do pedido.

        Ex.: cond, params = acesso.filtro_conta("o.conta_id") → o.conta_id = %s AND o.comunidade_id = %s.
        A coluna da comunidade usa o mesmo prefixo da coluna da conta (sem prefixo: comunidade_id).
        """
        partes = coluna.split(".")
        identificador = sql.Identifier(*partes)
        da_comunidade = sql.SQL("{} = %s").format(sql.Identifier(*partes[:-1], "comunidade_id"))
        comunidade = (self.comunidade.id,)
        if self.conta_escolhida is not None:
            conta = (self.conta_escolhida,)
        elif self.outras_contas:
            return da_comunidade, comunidade
        else:
            conta = (self.conta["id"],)
        return sql.SQL("{} = %s AND {}").format(identificador, da_comunidade), (*conta, *comunidade)


def ler_permissoes(conexao: Conexao, comunidade_id: UUID, papel: str, modulo: str) -> dict | None:
    """Marcas do papel no módulo, na comunidade (a variável do RLS precisa ser essa comunidade)."""
    with conexao.cursor() as cur:
        cur.execute(
            "SELECT cadastrar, consultar, editar, excluir, exclusivo_dono FROM permissao_papel"
            " WHERE comunidade_id = %s AND papel = %s AND modulo = %s",
            (comunidade_id, papel, modulo),
        )
        return cur.fetchone()


def modulos_do_papel(conexao: Conexao, comunidade_id: UUID, papel: str) -> list[str]:
    """Módulos que o papel pode consultar na comunidade, na ordem de MODULOS (menu do frontend).

    Serve também fora de um pedido de dados (login, /auth/eu, várias comunidades seguidas): define
    a variável do RLS para essa comunidade só durante a leitura e devolve o valor anterior.
    """
    with conexao.cursor() as cur:
        cur.execute("SELECT current_setting('app.comunidade_id', true) AS anterior")
        anterior = cur.fetchone()["anterior"] or ""
        definir_comunidade(conexao, comunidade_id)
        cur.execute(
            "SELECT modulo::text AS modulo FROM permissao_papel"
            " WHERE comunidade_id = %s AND papel = %s AND consultar",
            (comunidade_id, papel),
        )
        marcados = {linha["modulo"] for linha in cur.fetchall()}
        # Só no sucesso: com erro, a transação já está abortada e o pedido falha (sem mascarar o erro).
        cur.execute("SELECT set_config('app.comunidade_id', %s, true)", (anterior,))
    return [m for m in MODULOS if m in marcados]


def exigir_permissao(modulo: str, operacao: str):
    """Dependência das rotas de dados. Devolve um Acesso com a comunidade e o alcance de contas.

    Uso:
        @router.get("/objetos")
        def listar(acesso: Annotated[Acesso, Depends(exigir_permissao("objetos", "consultar"))], ...):
            cond, params = acesso.filtro_conta("o.conta_id")

    Confere o X-Comunidade (comunidade_atual, que também define a variável do RLS) e lê as marcas
    do papel na comunidade. Aceita ?conta=<id> para trabalhar numa conta específica (RN72): exige
    a marca "exclusivo dono" no módulo e participação Aprovada da conta nessa comunidade
    (senão 404 "Conta não encontrada", sem revelar contas de outras comunidades).
    """
    if modulo not in MODULOS or operacao not in OPERACOES:
        raise ValueError(f"Permissão desconhecida: {modulo}.{operacao}")

    def verificar(
        conta: ContaAtual,
        comunidade: Annotated[Comunidade, Depends(comunidade_atual)],
        conexao: Annotated[Conexao, Depends(get_conexao)],
        conta_escolhida: Annotated[
            UUID | None, Query(alias="conta", description="Conta em que trabalhar (padrão: a própria)")
        ] = None,
    ) -> Acesso:
        if comunidade.convidado:
            # Convidado: só "Peguei emprestado" (consultar e cadastrar), sempre na própria conta.
            if modulo != "peguei_emprestado" or operacao not in PERMISSOES_DO_CONVIDADO or conta_escolhida is not None:
                raise HTTPException(status.HTTP_403_FORBIDDEN, MSG_SEM_PERMISSAO)
            return Acesso(conta, comunidade, modulo, False, None)
        permissoes = ler_permissoes(conexao, comunidade.id, comunidade.papel, modulo)
        if permissoes is None or not permissoes[operacao]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, MSG_SEM_PERMISSAO)
        if conta_escolhida == conta["id"] and comunidade.participa:
            conta_escolhida = None
        if conta_escolhida is not None:
            if not permissoes["exclusivo_dono"]:
                raise HTTPException(status.HTTP_403_FORBIDDEN, MSG_SEM_PERMISSAO)
            with conexao.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM participacao WHERE conta_id = %s AND comunidade_id = %s AND situacao = 'Aprovada'",
                    (conta_escolhida, comunidade.id),
                )
                if cur.fetchone() is None:
                    raise HTTPException(status.HTTP_404_NOT_FOUND, MSG_CONTA_NAO_ENCONTRADA)
        return Acesso(conta, comunidade, modulo, permissoes["exclusivo_dono"], conta_escolhida)

    return verificar
